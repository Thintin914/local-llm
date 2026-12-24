#!/usr/bin/env python3
"""In-process Transformers backend for the local GGUF model."""

from __future__ import annotations

import json
import re
import threading
import uuid
from pathlib import Path


TOOL_CALL_RE = re.compile(
    r"<tool_call>\s*<function=([^>\s]+)>(.*?)</function>\s*</tool_call>",
    re.DOTALL,
)
PARAM_RE = re.compile(
    r"<parameter=([^>\s]+)>\s*(.*?)\s*</parameter>",
    re.DOTALL,
)
THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


class PythonEngine:
    def __init__(self, config, logger):
        self.config = config
        self.logger = logger
        self.model = None
        self.tokenizer = None
        self.lock = threading.Lock()
        self.device = None

    def load(self):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        model_path = Path(self.config.model_path)
        if not model_path.is_file():
            raise SystemExit("model file not found: %s" % model_path)

        self.logger.write("loading Python model from %s" % model_path)
        load_kwargs = {
            "gguf_file": model_path.name,
            "device_map": {"": 0} if torch.cuda.is_available() else "cpu",
        }
        dtype_name = str(getattr(self.config, "dtype", "bfloat16")).lower()
        if dtype_name in ("bfloat16", "bf16"):
            load_kwargs["dtype"] = torch.bfloat16
        elif dtype_name in ("float16", "fp16"):
            load_kwargs["dtype"] = torch.float16

        self.tokenizer = AutoTokenizer.from_pretrained(
            str(model_path.parent),
            gguf_file=model_path.name,
            trust_remote_code=True,
        )
        self.model = AutoModelForCausalLM.from_pretrained(
            str(model_path.parent),
            trust_remote_code=True,
            **load_kwargs,
        )
        self.model.eval()
        self.device = next(self.model.parameters()).device
        self.logger.write("Python model ready on %s" % self.device)

    def unload(self):
        self.model = None
        self.tokenizer = None
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def healthy(self):
        return self.model is not None and self.tokenizer is not None

    def complete(self, messages, parameters, stream=False):
        if not self.healthy():
            raise RuntimeError("model is not loaded")
        with self.lock:
            result = self._generate(messages, parameters)
        if stream:
            return _StreamResponse(result)
        return _JsonResponse(result)

    def _generate(self, messages, parameters):
        import torch

        tools = parameters.get("tools")
        prompt = self._render(messages, tools)
        inputs = self.tokenizer(prompt, return_tensors="pt")
        inputs = {key: value.to(self.device) for key, value in inputs.items()}
        prompt_tokens = int(inputs["input_ids"].shape[-1])
        max_tokens = int(
            parameters.get("max_tokens", parameters.get("max_completion_tokens", self.config.max_tokens))
        )
        temperature = float(parameters.get("temperature", self.config.temperature))
        generate_kwargs = {
            "max_new_tokens": max_tokens,
            "pad_token_id": self.tokenizer.pad_token_id or self.tokenizer.eos_token_id,
            "eos_token_id": self.tokenizer.eos_token_id,
        }
        if temperature and temperature > 0:
            generate_kwargs["do_sample"] = True
            generate_kwargs["temperature"] = temperature
            if parameters.get("top_p") is not None:
                generate_kwargs["top_p"] = float(parameters["top_p"])
        else:
            generate_kwargs["do_sample"] = False

        with torch.inference_mode():
            output = self.model.generate(**inputs, **generate_kwargs)
        new_tokens = output[0][prompt_tokens:]
        text = self.tokenizer.decode(new_tokens, skip_special_tokens=False)
        text = text.replace("<|im_end|>", "").replace("<|endoftext|>", "").strip()
        message, finish = parse_assistant(text)
        completion_tokens = int(new_tokens.shape[-1])
        return {
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish,
                    "message": message,
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }

    def _render(self, messages, tools):
        prepared = [prepare_message(item) for item in messages]
        kwargs = {
            "tokenize": False,
            "add_generation_prompt": True,
            "enable_thinking": False,
        }
        extra = self.config.extra_body.get("chat_template_kwargs") or {}
        if "enable_thinking" in extra:
            kwargs["enable_thinking"] = bool(extra["enable_thinking"])
        if tools:
            kwargs["tools"] = tools
        try:
            return self.tokenizer.apply_chat_template(prepared, **kwargs)
        except TypeError:
            kwargs.pop("enable_thinking", None)
            return self.tokenizer.apply_chat_template(prepared, **kwargs)


def prepare_message(item):
    message = {
        "role": item.get("role", "user"),
        "content": item.get("content") or "",
    }
    if item.get("tool_calls"):
        calls = []
        for call in item["tool_calls"]:
            function = call.get("function") or call
            arguments = function.get("arguments", {})
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    arguments = {"value": arguments}
            calls.append(
                {
                    "id": call.get("id"),
                    "type": call.get("type", "function"),
                    "function": {
                        "name": function.get("name"),
                        "arguments": arguments,
                    },
                }
            )
        message["tool_calls"] = calls
    if item.get("tool_call_id"):
        message["tool_call_id"] = item["tool_call_id"]
    if item.get("name"):
        message["name"] = item["name"]
    return message


def parse_assistant(text):
    cleaned = THINK_RE.sub("", text).strip()
    tool_calls = []
    for match in TOOL_CALL_RE.finditer(cleaned):
        arguments = {}
        for param in PARAM_RE.finditer(match.group(2)):
            raw = param.group(2).strip()
            try:
                arguments[param.group(1)] = json.loads(raw)
            except json.JSONDecodeError:
                arguments[param.group(1)] = raw
        tool_calls.append(
            {
                "id": "call_%s" % uuid.uuid4().hex[:24],
                "type": "function",
                "function": {
                    "name": match.group(1).strip(),
                    "arguments": json.dumps(arguments, ensure_ascii=False),
                },
            }
        )
    if tool_calls:
        content = TOOL_CALL_RE.sub("", cleaned).strip()
        return {
            "role": "assistant",
            "content": content,
            "tool_calls": tool_calls,
        }, "tool_calls"
    return {"role": "assistant", "content": cleaned}, "stop"


class _JsonResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def close(self):
        return None

    def __iter__(self):
        yield from ()


class _StreamResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def close(self):
        return None

    def __iter__(self):
        choice = self.payload["choices"][0]
        message = choice.get("message") or {}
        delta = {"role": "assistant"}
        if message.get("content"):
            delta["content"] = message["content"]
        if message.get("tool_calls"):
            delta["tool_calls"] = message["tool_calls"]
        chunk = {
            "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
        }
        yield ("data: %s\n" % json.dumps(chunk, ensure_ascii=False)).encode()
        final = {
            "choices": [
                {
                    "index": 0,
                    "delta": {},
                    "finish_reason": choice.get("finish_reason") or "stop",
                }
            ],
            "usage": self.payload.get("usage") or {},
        }
        yield ("data: %s\n" % json.dumps(final, ensure_ascii=False)).encode()
        yield b"data: [DONE]\n"

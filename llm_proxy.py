#!/usr/bin/env python3
"""Generic LogEase gateway for a local or OpenAI-compatible model."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

try:
    import yaml
except ImportError as exc:
    raise SystemExit("PyYAML is required: python3 -m pip install pyyaml") from exc


ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG = ROOT / "config.yaml"
CHAT_PATHS = {
    "/api/v1/services/aigc/text-generation/generation",
    "/api/v1/services/aigc/text-generation/generation/chat/completions",
    "/api/v1/services/aigc/multimodal-generation/generation",
    "/v1/chat/completions",
    "/chat/completions",
    "/compatible-mode/v1/chat/completions",
}
OPENAI_PATHS = {
    "/api/v1/services/aigc/text-generation/generation/chat/completions",
    "/v1/chat/completions",
    "/chat/completions",
    "/compatible-mode/v1/chat/completions",
}
MODEL_PATHS = {
    "/models",
    "/v1/models",
    "/api/v1/services/aigc/text-generation/generation/models",
}
GLASSES_PATHS = {
    "/glasses-agent",
    "/glasses-agent/chat/completions",
    "/glasses-agent/v1/chat/completions",
}
WEBSITE_CHAT_PATHS = {
    "/website-chat",
    "/website-chat/v1/chat/completions",
}
GLASSES_MODEL_PATHS = {
    "/glasses-agent/models",
    "/glasses-agent/v1/models",
}


def load_config(path):
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise SystemExit("config file not found: %s" % path)
    with path.open() as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise SystemExit("config.yaml must contain a mapping")
    config = Config(path, data)
    overlay_model_settings(config, data)
    return config


def overlay_model_settings(config, data):
    logging_server = as_dict(data.get("logging_server"))
    raw = str(logging_server.get("db_path") or "data/glasses_memory.db")
    db_path = Path(raw).expanduser()
    if not db_path.is_absolute():
        db_path = config.root / db_path
    if not db_path.is_file():
        return
    import sqlite3

    try:
        conn = sqlite3.connect(db_path)
        rows = {
            key: value
            for key, value in conn.execute("SELECT key, value FROM settings").fetchall()
        }
        conn.close()
    except sqlite3.Error:
        return
    if rows.get("model_id"):
        config.model_id = str(rows["model_id"]).strip() or config.model_id
    if rows.get("model_aliases"):
        aliases = [part.strip() for part in str(rows["model_aliases"]).split(",") if part.strip()]
        if config.model_id not in aliases:
            aliases.insert(0, config.model_id)
        if aliases:
            config.aliases = tuple(dict.fromkeys(aliases))
    if rows.get("model_path"):
        config.model_path = str(rows["model_path"]).strip() or config.model_path
    if rows.get("model_dtype"):
        config.dtype = str(rows["model_dtype"]).strip() or config.dtype
    if rows.get("model_context_size"):
        try:
            config.context_size = int(rows["model_context_size"])
        except ValueError:
            pass
    if rows.get("model_gateway_temperature"):
        try:
            config.temperature = float(rows["model_gateway_temperature"])
        except ValueError:
            pass
    if rows.get("model_gateway_max_tokens"):
        try:
            config.max_tokens = int(rows["model_gateway_max_tokens"])
        except ValueError:
            pass
    if "model_enable_thinking" in rows:
        extra = dict(config.extra_body or {})
        kwargs = dict(extra.get("chat_template_kwargs") or {})
        kwargs["enable_thinking"] = rows.get("model_enable_thinking") == "1"
        extra["chat_template_kwargs"] = kwargs
        config.extra_body = extra


def as_dict(value):
    return value if isinstance(value, dict) else {}


def as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


class Config:
    def __init__(self, path, data):
        self.path = path
        self.root = path.parent
        server = as_dict(data.get("server"))
        models = as_dict(data.get("models"))
        backend = as_dict(data.get("backend"))
        generation = as_dict(data.get("generation"))
        logs = as_dict(data.get("logs"))
        service = as_dict(data.get("service"))
        self.glasses = as_dict(data.get("glasses"))

        self.listen_host = str(server.get("host", "0.0.0.0"))
        self.listen_port = int(server.get("port", 8000))
        self.api_key = str(server.get("api_key") or "")
        secret_path = str(server.get("gateway_secret_path") or "data/gateway.secret")
        self.gateway_secret_path = Path(secret_path)
        if not self.gateway_secret_path.is_absolute():
            self.gateway_secret_path = self.root / self.gateway_secret_path
        self.request_timeout = int(server.get("request_timeout_sec", 600))

        self.model_id = str(models.get("id") or backend.get("alias") or "local-model")
        aliases = [str(item) for item in as_list(models.get("aliases")) if item]
        if self.model_id not in aliases:
            aliases.insert(0, self.model_id)
        self.aliases = tuple(dict.fromkeys(aliases))

        self.backend_type = str(backend.get("type", "python")).strip().lower()
        self.manage_backend = bool(
            backend.get("manage", self.backend_type in ("python", "llama_cpp"))
        )
        self.llama_server = str(backend.get("llama_server") or "")
        self.dtype = str(backend.get("dtype", "bfloat16"))
        self.backend_host = str(backend.get("host", "127.0.0.1"))
        self.backend_port = int(backend.get("port", 8080))
        self.model_path = str(backend.get("model_path", ""))
        self.n_gpu_layers = backend.get("n_gpu_layers", 999)
        self.context_size = backend.get("context_size", 8192)
        self.parallel = backend.get("parallel")
        self.extra_args = [str(item) for item in as_list(backend.get("extra_args"))]
        self.health_path = str(backend.get("health_path", "/health"))
        self.startup_timeout = int(backend.get("startup_timeout_sec", 300))
        self.restart_on_exit = bool(backend.get("restart_on_exit", True))
        self.restart_delay = float(backend.get("restart_delay_sec", 5))
        self.backend_api_key = str(backend.get("api_key") or "")
        base_url = str(backend.get("base_url") or "").rstrip("/")
        if not base_url:
            base_url = "http://%s:%s/v1" % (self.backend_host, self.backend_port)
        self.base_url = base_url
        self.chat_url = self.base_url + "/chat/completions"
        origin = self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url
        self.health_url = origin.rstrip("/") + self.health_path

        self.temperature = generation.get("temperature", 0.2)
        self.max_tokens = generation.get("max_tokens", 2000)
        self.extra_body = as_dict(generation.get("extra_body"))

        self.proxy_log = Path(logs.get("proxy") or (self.root / "logs" / "proxy.log"))
        self.backend_log = Path(logs.get("backend") or (self.root / "logs" / "backend.log"))
        self.log_max_files = max(1, int(logs.get("max_files", 5)))
        self.log_max_bytes = max(1024, int(logs.get("max_bytes", 10 * 1024 * 1024)))
        self.service_name = str(service.get("name", "llm-gateway"))
        self.service_restart_sec = int(service.get("restart_sec", 5))
        self.pid_file = self.root / "llm-gateway.pid"

    def advertised_models(self):
        return {
            "object": "list",
            "data": [
                {"id": model_id, "object": "model", "owned_by": "local"}
                for model_id in self.aliases
            ],
        }

    def resolve_model(self, requested):
        if requested and str(requested) in self.aliases:
            return str(requested)
        return self.model_id


class RotatingLogger:
    def __init__(self, path, max_bytes, max_files, echo=False, stamp=True):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.echo = echo
        self.stamp = stamp
        self.lock = threading.Lock()
        handler = RotatingFileHandler(
            self.path,
            maxBytes=max_bytes,
            backupCount=max(0, max_files - 1),
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger = logging.getLogger("llm-gateway.%s" % self.path.resolve())
        logger.handlers.clear()
        logger.setLevel(logging.INFO)
        logger.propagate = False
        logger.addHandler(handler)
        self.logger = logger
        if self.path.exists() and self.path.stat().st_size >= max_bytes:
            handler.doRollover()

    def write(self, message):
        line = message if not self.stamp else "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
        with self.lock:
            if self.echo:
                print(line, flush=True)
            self.logger.info(line)

    def write_raw(self, text):
        line = text.rstrip("\n")
        if not line:
            return
        with self.lock:
            self.logger.info(line)


class Backend:
    def __init__(self, config, logger, backend_logger):
        self.config = config
        self.logger = logger
        self.backend_logger = backend_logger
        self.process = None
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.ready = threading.Event()
        self.watch_thread = None
        self.pump_thread = None
        self.engine = None

    def start(self):
        if self.config.backend_type == "python":
            from python_engine import PythonEngine

            self.engine = PythonEngine(self.config, self.logger)
            self.engine.load()
            self.ready.set()
            return
        if self.config.manage_backend:
            self._spawn()
        self._wait_until_ready()
        self.ready.set()
        if self.config.manage_backend and self.config.restart_on_exit:
            self.watch_thread = threading.Thread(target=self._watch, daemon=True)
            self.watch_thread.start()

    def stop(self):
        self.stopping.set()
        self.ready.clear()
        if self.engine is not None:
            self.engine.unload()
            self.engine = None
            return
        with self.lock:
            self._terminate_locked()

    def complete(self, messages, parameters, stream):
        if self.engine is not None:
            return self.engine.complete(messages, parameters, stream)
        return call_upstream(self.config, messages, parameters, stream)

    def healthy(self):
        if self.engine is not None:
            return self.engine.healthy()
        try:
            with urlopen(self.config.health_url, timeout=3) as response:
                return 200 <= response.status < 300
        except Exception:
            if self.config.backend_type == "openai":
                try:
                    req = Request(self.config.base_url + "/models", method="GET")
                    if self.config.backend_api_key:
                        req.add_header("Authorization", "Bearer " + self.config.backend_api_key)
                    with urlopen(req, timeout=3) as response:
                        return 200 <= response.status < 300
                except Exception:
                    return False
            return False

    def _spawn(self):
        if self.config.backend_type != "llama_cpp":
            raise SystemExit("manage=true is only supported for backend.type=llama_cpp")
        if not self.config.model_path or not Path(self.config.model_path).is_file():
            raise SystemExit("model file not found: %s" % self.config.model_path)
        if not Path(self.config.llama_server).is_file():
            raise SystemExit("llama-server not found: %s" % self.config.llama_server)

        command = [
            self.config.llama_server,
            "-m",
            self.config.model_path,
            "--alias",
            self.config.model_id,
            "--host",
            self.config.backend_host,
            "--port",
            str(self.config.backend_port),
            "-ngl",
            str(self.config.n_gpu_layers),
            "-c",
            str(self.config.context_size),
        ]
        if self.config.parallel:
            command.extend(["-np", str(self.config.parallel), "--kv-unified"])
        command.extend(self.config.extra_args)

        self.logger.write("starting backend: %s" % " ".join(command))
        self.process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=str(self.config.root),
        )
        self.pump_thread = threading.Thread(
            target=self._pump_logs, args=(self.process,), daemon=True
        )
        self.pump_thread.start()

    def _pump_logs(self, process):
        if process.stdout is None:
            return
        for raw in process.stdout:
            self.backend_logger.write_raw(raw.decode(errors="replace"))
        process.stdout.close()

    def _wait_until_ready(self):
        deadline = time.time() + self.config.startup_timeout
        while time.time() < deadline and not self.stopping.is_set():
            if self.process is not None and self.process.poll() is not None:
                raise SystemExit(
                    "backend exited during startup with code %s" % self.process.returncode
                )
            if self.healthy():
                self.logger.write("backend is ready at %s" % self.config.health_url)
                return
            time.sleep(1)
        raise SystemExit("backend did not become ready: %s" % self.config.health_url)

    def _watch(self):
        while not self.stopping.wait(self.config.restart_delay):
            process = self.process
            if process is None or process.poll() is None:
                continue
            self.ready.clear()
            self.logger.write(
                "backend exited with code %s; restarting" % process.returncode
            )
            with self.lock:
                if self.stopping.is_set():
                    return
                self._terminate_locked()
                try:
                    self._spawn()
                except Exception as exc:
                    self.logger.write("backend restart failed: %s" % exc)
                    continue
            try:
                self._wait_until_ready()
                self.ready.set()
            except SystemExit as exc:
                self.logger.write(str(exc))

    def _terminate_locked(self):
        process = self.process
        self.process = None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        elif process is not None:
            process.wait(timeout=5)
        pump = self.pump_thread
        self.pump_thread = None
        if pump is not None and pump.is_alive():
            pump.join(timeout=5)


def request_path(raw):
    return raw.split("?", 1)[0].rstrip("/") or "/"


def current_api_key(config):
    secret_path = getattr(config, "gateway_secret_path", None)
    if secret_path and Path(secret_path).is_file():
        value = Path(secret_path).read_text().strip()
        if value:
            return value
    return str(getattr(config, "api_key", "") or "")


def authorized(config, header):
    expected = current_api_key(config)
    if not header or not expected:
        return False
    kind, _, token = header.partition(" ")
    return kind.lower() == "bearer" and token.strip() == expected


def openai_request(body):
    incoming = body.get("input", {}).get("messages") if isinstance(body.get("input"), dict) else None
    return incoming is None and isinstance(body.get("messages"), list)


def messages_from(body):
    incoming = body.get("input", {}).get("messages") if isinstance(body.get("input"), dict) else None
    if incoming is None:
        incoming = body.get("messages")
    if not isinstance(incoming, list) or not incoming:
        raise ValueError("messages are required")
    messages = []
    for item in incoming:
        role = item.get("role", "user")
        content = item.get("content", "")
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, str):
                    parts.append(part)
                elif isinstance(part, dict) and part.get("text"):
                    parts.append(part["text"])
            content = "".join(parts)
        message = {"role": role, "content": content}
        if item.get("tool_calls"):
            message["tool_calls"] = item["tool_calls"]
        if item.get("tool_call_id"):
            message["tool_call_id"] = item["tool_call_id"]
        if item.get("name"):
            message["name"] = item["name"]
        messages.append(message)
    return messages


def openai_message(message):
    message = message or {}
    out = {
        "role": message.get("role") or "assistant",
        "content": message.get("content"),
    }
    if message.get("tool_calls"):
        out["tool_calls"] = message["tool_calls"]
        if out["content"] is None:
            out["content"] = ""
    elif out["content"] is None:
        out["content"] = ""
    return out


def openai_body(model, message, finish, usage, request_id):
    usage = usage or {}
    prompt = usage.get("prompt_tokens", 0)
    completion = usage.get("completion_tokens", 0)
    return {
        "id": request_id,
        "object": "chat.completion",
        "model": model,
        "choices": [
            {
                "index": 0,
                "finish_reason": finish,
                "message": openai_message(message),
            }
        ],
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
        },
    }


def dashscope_body(text, finish, usage, request_id, result_format):
    usage = usage or {}
    prompt = usage.get("prompt_tokens", 0)
    completion = usage.get("completion_tokens", 0)
    body = {
        "request_id": request_id,
        "usage": {
            "input_tokens": prompt,
            "output_tokens": completion,
            "total_tokens": prompt + completion,
        },
    }
    if result_format == "text":
        body["output"] = {"text": text, "finish_reason": finish}
    else:
        body["output"] = {
            "choices": [
                {
                    "finish_reason": finish,
                    "message": {"role": "assistant", "content": text},
                }
            ]
        }
    return body


def make_handler(config, backend, logger, agent=None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            logger.write("%s - %s" % (self.address_string(), fmt % args))

        def send_json(self, code, payload):
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = request_path(self.path)
            if path in ("/", "/health"):
                status = "ok" if backend.ready.is_set() and backend.healthy() else "starting"
                code = 200 if status == "ok" else 503
                self.send_json(
                    code,
                    {
                        "status": status,
                        "model": config.model_id,
                        "aliases": list(config.aliases),
                    },
                )
                return
            if path in MODEL_PATHS or path in GLASSES_MODEL_PATHS:
                header = self.headers.get("Authorization")
                if header and not authorized(config, header):
                    self.send_json(401, {"code": "InvalidApiKey", "message": "invalid api key"})
                    return
                self.send_json(200, config.advertised_models())
                return
            if path == "/glasses-agent":
                self.send_json(
                    200,
                    {
                        "status": "ok" if backend.ready.is_set() and backend.healthy() else "starting",
                        "endpoint": "/glasses-agent",
                        "model": config.model_id,
                    },
                )
                return
            self.send_json(404, {"code": "NotFound", "message": self.path})

        def do_POST(self):
            path = request_path(self.path)
            glasses_request = path in GLASSES_PATHS
            website_request = path in WEBSITE_CHAT_PATHS
            if path not in CHAT_PATHS and not glasses_request and not website_request:
                self.send_json(404, {"code": "InvalidParameter", "message": "unknown path"})
                return
            if not authorized(config, self.headers.get("Authorization")):
                self.send_json(401, {"code": "InvalidApiKey", "message": "invalid api key"})
                return
            if not backend.ready.is_set():
                self.send_json(503, {"code": "Unavailable", "message": "model is starting"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                messages = messages_from(body)
            except (ValueError, json.JSONDecodeError) as exc:
                self.send_json(400, {"code": "InvalidParameter", "message": str(exc)})
                return

            parameters = body.get("parameters") or {}
            openai = openai_request(body) or path in OPENAI_PATHS
            result_format = parameters.get("result_format", "message")
            request_id = str(uuid.uuid4())
            stream = (
                body.get("stream") is True
                or self.headers.get("X-DashScope-SSE", "").lower() == "enable"
                or parameters.get("incremental_output") is True
            )
            if openai:
                parameters = {
                    "temperature": body.get("temperature", parameters.get("temperature")),
                    "max_tokens": body.get(
                        "max_tokens",
                        body.get("max_completion_tokens", parameters.get("max_tokens")),
                    ),
                    "top_p": body.get("top_p", parameters.get("top_p")),
                    "tools": body.get("tools", parameters.get("tools")),
                    "tool_choice": body.get("tool_choice", parameters.get("tool_choice")),
                }
                parameters = {k: v for k, v in parameters.items() if v is not None}

            model = config.resolve_model(body.get("model") or parameters.get("model"))
            if glasses_request or website_request:
                if agent is None or not agent.enabled:
                    self.send_json(503, {"code": "Unavailable", "message": "glasses agent is disabled"})
                    return
                try:
                    text = agent.handle(messages, channel="website" if website_request else "glasses")
                except Exception as exc:
                    self.send_json(502, {"code": "UpstreamError", "message": str(exc)})
                    return
                message = {"role": "assistant", "content": text}
                self.send_json(
                    200,
                    openai_body(body.get("model") or model, message, "stop", {}, request_id),
                )
                return
            try:
                upstream = backend.complete(messages, parameters, stream)
            except HTTPError as exc:
                detail = exc.read().decode(errors="replace")
                self.send_json(502, {"code": "UpstreamError", "message": detail})
                return
            except URLError as exc:
                self.send_json(502, {"code": "UpstreamError", "message": str(exc.reason)})
                return
            except Exception as exc:
                self.send_json(502, {"code": "UpstreamError", "message": str(exc)})
                return

            if not stream:
                raw = json.loads(upstream.read().decode())
                choice = raw["choices"][0]
                message = choice.get("message") or {}
                text = message.get("content") or ""
                finish = choice.get("finish_reason") or "stop"
                if openai:
                    self.send_json(200, openai_body(model, message, finish, raw.get("usage"), request_id))
                else:
                    self.send_json(
                        200,
                        dashscope_body(text, finish, raw.get("usage"), request_id, result_format),
                    )
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            usage = {}
            event_id = 0
            try:
                for line in upstream:
                    line = line.decode(errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    if chunk.get("usage"):
                        usage = chunk["usage"]
                    choice = (chunk.get("choices") or [{}])[0]
                    delta = choice.get("delta") or {}
                    text = delta.get("content") or ""
                    tool_calls = delta.get("tool_calls")
                    finish = choice.get("finish_reason")
                    if not text and not tool_calls and not finish:
                        continue
                    event_id += 1
                    if openai:
                        delta_out = {}
                        if text:
                            delta_out["content"] = text
                        if tool_calls:
                            delta_out["tool_calls"] = tool_calls
                        payload = {
                            "id": request_id,
                            "object": "chat.completion.chunk",
                            "model": model,
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": delta_out,
                                    "finish_reason": finish,
                                }
                            ],
                        }
                        frame = "data: %s\n\n" % json.dumps(payload, ensure_ascii=False)
                    else:
                        payload = dashscope_body(
                            text, finish or "null", usage, request_id, result_format
                        )
                        frame = "id:%s\nevent:result\n:HTTP_STATUS/200\ndata:%s\n\n" % (
                            event_id,
                            json.dumps(payload, ensure_ascii=False),
                        )
                    self.wfile.write(frame.encode())
                    self.wfile.flush()
                if openai:
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
            finally:
                upstream.close()

    return Handler


def call_upstream(config, messages, parameters, stream):
    payload = {
        "model": config.model_id,
        "messages": messages,
        "temperature": parameters.get("temperature", config.temperature),
        "max_tokens": parameters.get(
            "max_tokens", parameters.get("max_completion_tokens", config.max_tokens)
        ),
        "stream": stream,
    }
    if "top_p" in parameters:
        payload["top_p"] = parameters["top_p"]
    if parameters.get("tools"):
        payload["tools"] = parameters["tools"]
    if "tool_choice" in parameters:
        payload["tool_choice"] = parameters["tool_choice"]
    payload.update(config.extra_body)
    headers = {"Content-Type": "application/json"}
    if config.backend_api_key:
        headers["Authorization"] = "Bearer " + config.backend_api_key
    req = Request(
        config.chat_url,
        data=json.dumps(payload).encode(),
        headers=headers,
        method="POST",
    )
    return urlopen(req, timeout=config.request_timeout)


def serve(config):
    logger = RotatingLogger(
        config.proxy_log, config.log_max_bytes, config.log_max_files, echo=True
    )
    backend_logger = RotatingLogger(
        config.backend_log,
        config.log_max_bytes,
        config.log_max_files,
        echo=False,
        stamp=False,
    )
    backend = Backend(config, logger, backend_logger)
    from glasses_agent import GlassesAgent

    agent = GlassesAgent(config, backend, logger)
    server = None

    def shutdown(signum, _frame):
        logger.write("received signal %s; stopping" % signum)
        backend.stop()
        if server is not None:
            threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    config.pid_file.write_text(str(os.getpid()))
    try:
        backend.start()
        handler = make_handler(config, backend, logger, agent)
        server = ThreadingHTTPServer((config.listen_host, config.listen_port), handler)
        logger.write(
            "listening on %s:%s model=%s aliases=%s"
            % (config.listen_host, config.listen_port, config.model_id, ",".join(config.aliases))
        )
        server.serve_forever()
    finally:
        backend.stop()
        if config.pid_file.exists():
            config.pid_file.unlink()
        logger.write("stopped")


def systemd_env():
    env = os.environ.copy()
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/%s" % os.getuid())
    return env


def systemctl(*args, check=True):
    command = ["systemctl", "--user", *args]
    return subprocess.run(command, env=systemd_env(), check=check, text=True, capture_output=True)


def unit_path(config):
    return Path.home() / ".config" / "systemd" / "user" / ("%s.service" % config.service_name)


def install_service(config):
    unit = unit_path(config)
    unit.parent.mkdir(parents=True, exist_ok=True)
    venv_python = config.root / "venv" / "bin" / "python"
    python = str(venv_python if venv_python.is_file() else sys.executable)
    script = Path(__file__).resolve()
    unit.write_text(
        "\n".join(
            [
                "[Unit]",
                "Description=Local LLM gateway for LogEase",
                "After=network-online.target glasses-memory.service",
                "Wants=glasses-memory.service",
                "",
                "[Service]",
                "Type=simple",
                'WorkingDirectory=%s' % config.root,
                'ExecStart="%s" -u "%s" serve --config "%s"' % (python, script, config.path),
                "Restart=always",
                "RestartSec=%s" % config.service_restart_sec,
                "TimeoutStartSec=0",
                "KillMode=control-group",
                "StandardOutput=journal",
                "StandardError=journal",
                "",
                "[Install]",
                "WantedBy=default.target",
                "",
            ]
        )
    )
    systemctl("daemon-reload")
    for old in ("qwen-proxy.service", "qwen-llama.service"):
        systemctl("disable", "--now", old, check=False)
    systemctl("enable", "--now", config.service_name + ".service")
    print("installed and started %s.service" % config.service_name)


def service_action(config, action):
    unit = config.service_name + ".service"
    if action == "status":
        result = systemctl("--no-pager", "--full", "status", unit, check=False)
        sys.stdout.write(result.stdout or result.stderr)
        health = "down"
        try:
            with urlopen("http://127.0.0.1:%s/health" % config.listen_port, timeout=3) as response:
                health = response.read().decode()
        except Exception as exc:
            health = str(exc)
        print("health: %s" % health)
        return result.returncode
    if action == "start":
        systemctl("start", unit)
    elif action == "stop":
        systemctl("stop", unit)
    elif action == "restart":
        systemctl("restart", unit)
    print("%s %s" % (action, unit))
    return 0


def parse_args():
    parser = argparse.ArgumentParser(description="Local LLM gateway for LogEase")
    parser.add_argument(
        "command",
        nargs="?",
        default="serve",
        choices=("serve", "start", "stop", "restart", "status", "install"),
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    return parser.parse_args()


def main():
    args = parse_args()
    config = load_config(args.config)
    if args.command == "serve":
        serve(config)
        return 0
    if args.command == "install":
        install_service(config)
        return 0
    return service_action(config, args.command)


if __name__ == "__main__":
    sys.exit(main())

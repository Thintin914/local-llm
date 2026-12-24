#!/usr/bin/env python3
"""Even G2 agent: real terminal, internet, and ComfyUI workflows."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.request import Request, urlopen

from tool_registry import call_tool, default_schemas, load_tools, merge_saved_tools


SYSTEM_PROMPT = """You are an assistant that uses tools to access information and do work.
Use the provided tools for files, the terminal, saved servers, the internet, workflows, past conversations, and the knowledge base.
Learn site facts from the knowledge base and past conversations. Do not invent facts, paths, servers, or results.
When the user asks you to do work, use tools and do the work. Do not ask for information that is already in the knowledge base or past conversations.
A short follow-up refers to the previous request in the past conversations.
If you need current information, call a tool. Do not invent tool results or page contents.
Do not repeat secrets.
The current message is only the latest user sentence. Earlier chat is provided as past conversations.
Keep the final spoken reply short, plain text, and under 350 characters.
If a job will take more than a few seconds, start it in the background and tell the user to ask for status.
"""

BLOCKED_COMMAND = re.compile(
    r"(^|\s)(shutdown|reboot|poweroff|mkfs|dd\s+if=|: \(\)\s*\{|rm\s+-rf\s+/(\s|$))",
    re.IGNORECASE,
)
UI_ONLY_WIDGETS = {"control_after_generate", "upload", "audioUI", "choose file to upload"}
SKIP_NODE_TYPES = {"MarkdownNote", "Note", "Reroute"}
UNSUPPORTED_NODE_TYPES = {"StartLoop", "EndLoop"}
UUID_TYPE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


class GlassesAgent:
    def __init__(self, config, backend, logger):
        self.config = config
        self.backend = backend
        self.logger = logger
        glasses = getattr(config, "glasses", {}) or {}
        self.enabled = bool(glasses.get("enabled", True))
        self.reply_chars = int(glasses.get("reply_chars", 350))
        self.max_tool_rounds = int(glasses.get("max_tool_rounds", 3))
        self.command_timeout = int(glasses.get("command_timeout_sec", 12))
        self.reply_budget = float(glasses.get("reply_budget_sec", 22))
        self.workflow_dir = Path(
            glasses.get("workflow_dir") or (Path(getattr(config, "root", Path("."))) / "workflows")
        )
        self.comfy_url = str(glasses.get("comfy_url", "http://127.0.0.1:8188")).rstrip("/")
        self.comfy_output_dir = self._resolve_comfy_output_dir(glasses.get("comfy_output_dir"))
        self.unrestricted = bool(glasses.get("unrestricted", True))
        self.allowed_roots = [
            Path(item).resolve()
            for item in glasses.get("allowed_roots", [str(Path.home())])
        ]
        self.default_cwd = str(Path(glasses.get("cwd") or Path.home()))
        self.log_url = str(glasses.get("log_url") or "http://127.0.0.1:8010").rstrip("/")
        self.log_api_key = self._load_log_api_key()
        self.system_prompt = SYSTEM_PROMPT
        self.tools = default_schemas()
        self.temperature = 0.1
        self.max_tokens = 512
        self._apply_model_settings()
        self.session = []
        self.jobs = {}
        self.lock = threading.Lock()
        self.handle_lock = threading.Lock()
        self.last_request = {"text": "", "reply": "", "at": 0.0}
        self.pending = None

    def handle(self, messages, channel="glasses"):
        user_text = ""
        for item in reversed(messages):
            if item.get("role") == "user":
                user_text = str(item.get("content") or "").strip()
                break
        if not user_text:
            return self._reply("I did not hear a request.", channel)

        pending = None
        with self.lock:
            now = time.time()
            if (
                channel != "website"
                and user_text == self.last_request["text"]
                and now - self.last_request["at"] < 4
                and self.last_request["reply"]
            ):
                return self.last_request["reply"]
            if channel != "website" and self.pending and self.pending["text"] == user_text:
                pending = self.pending
        if pending is not None:
            pending["event"].wait(self.reply_budget + 4)
            return pending.get("reply") or "Still working. Ask me for status."

        with self.handle_lock:
            with self.lock:
                now = time.time()
                if (
                    channel != "website"
                    and user_text == self.last_request["text"]
                    and now - self.last_request["at"] < 4
                    and self.last_request["reply"]
                ):
                    return self.last_request["reply"]
                pending = {"text": user_text, "reply": "", "event": threading.Event()}
                self.pending = pending
            try:
                reply = self._run(user_text, channel)
                pending["reply"] = reply
                with self.lock:
                    self.last_request = {
                        "text": user_text,
                        "reply": reply,
                        "at": time.time(),
                    }
                return reply
            finally:
                pending["event"].set()
                with self.lock:
                    if self.pending is pending:
                        self.pending = None

    def _run(self, user_text, channel="glasses"):
        started = time.time()
        final = ""
        tool_notes = []
        self._apply_model_settings()
        website = channel == "website"
        reply_budget = max(self.reply_budget, 180.0) if website else self.reply_budget
        memory = self._recall_memory(user_text)
        if not memory:
            memory = self._recall_memory("")
        prompt = self.system_prompt
        if website:
            prompt = (
                prompt
                + "\nYou are chatting on the website, not the glasses. "
                "Read the past logs and knowledge base. "
                "Give a complete answer in plain text. "
                "Do not shorten the reply for speech."
            )
        messages = [{"role": "system", "content": prompt}]
        if memory:
            self.logger.write("glasses memory -> %s" % memory[:200])
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Past conversations and knowledge base:\n%s\n"
                        "Use these as context. Learn the facts from them. "
                        "If you need more information, call a tool."
                    )
                    % memory,
                }
            )
            messages.append({"role": "user", "content": user_text})
        else:
            history = list(self.session)
            history.append({"role": "user", "content": user_text})
            messages.extend(history)
        try:
            for _ in range(self.max_tool_rounds):
                if time.time() - started > reply_budget - 4:
                    final = self._tool_summary(tool_notes) or "Still working. Ask me for status."
                    break
                message = self._complete(messages, tools=True, channel=channel)
                tool_calls = message.get("tool_calls") or []
                content = (message.get("content") or "").strip()
                if not tool_calls:
                    final = content or self._tool_summary(tool_notes) or "Done."
                    break
                messages.append(
                    {
                        "role": "assistant",
                        "content": content,
                        "tool_calls": tool_calls,
                    }
                )
                for call in tool_calls:
                    function = call.get("function") or {}
                    name = function.get("name") or ""
                    arguments = function.get("arguments") or "{}"
                    if isinstance(arguments, str):
                        try:
                            arguments = json.loads(arguments)
                        except json.JSONDecodeError:
                            arguments = {"value": arguments}
                    if not isinstance(arguments, dict):
                        arguments = {}
                    result = self._call_tool(name, arguments)
                    result = self._redact(result)
                    self.logger.write("glasses tool %s -> %s" % (name, result[:200]))
                    tool_notes.append("%s: %s" % (name, result))
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.get("id") or name,
                            "name": name,
                            "content": result,
                        }
                    )
                remaining = reply_budget - (time.time() - started)
                if remaining < 8:
                    final = self._tool_summary(tool_notes)
                    break
            else:
                final = final or self._tool_summary(tool_notes) or "I reached the tool limit. Ask me for status."
        except Exception as exc:
            final = "The agent hit an error: %s" % exc

        final = self._redact(final)
        spoken = final if website else self._clip(final)
        history = list(self.session)
        history.append({"role": "user", "content": user_text})
        self.session = history + [{"role": "assistant", "content": spoken}]
        self.session = self.session[-12:]
        self._store_conversation(user_text, final, tool_notes, source="website" if website else "glasses")
        return spoken

    def _complete(self, messages, tools, channel="glasses"):
        parameters = {
            "temperature": self.temperature,
            "max_tokens": max(self.max_tokens, 2048) if channel == "website" else self.max_tokens,
        }
        if tools:
            parameters["tools"] = self._enabled_tools()
        upstream = self.backend.complete(messages, parameters, False)
        try:
            payload = json.loads(upstream.read().decode())
        finally:
            upstream.close()
        return (payload.get("choices") or [{}])[0].get("message") or {}

    def _tool_summary(self, notes):
        if not notes:
            return ""
        return " ".join(notes)

    def _call_tool(self, name, arguments):
        known = {item["name"] for item in load_tools()}
        if name not in known:
            return "Unknown tool: %s" % name
        if name not in self._enabled_tool_names():
            return "Tool is disabled: %s" % name
        try:
            return call_tool(self, name, arguments)
        except Exception as exc:
            return "Tool error: %s" % exc

    def _saved_ssh_hosts(self):
        db_path = self._memory_db()
        if not db_path.is_file():
            return []
        import sqlite3

        conn = sqlite3.connect(db_path)
        try:
            rows = conn.execute("SELECT content FROM knowledge ORDER BY id").fetchall()
        finally:
            conn.close()
        hosts = []
        seen = set()
        for (content,) in rows:
            password = ""
            for line in str(content or "").splitlines():
                if line.lower().startswith("password:"):
                    password = line.split(":", 1)[1].strip()
            for match in re.finditer(r"ssh\s+([A-Za-z0-9_.-]+)@([0-9A-Za-z_.-]+)", str(content or ""), re.I):
                user, host = match.group(1), match.group(2)
                if (user, host) in seen or not password:
                    continue
                seen.add((user, host))
                hosts.append(
                    {
                        "number": len(hosts) + 1,
                        "user": user,
                        "host": host,
                        "password": password,
                    }
                )
        return hosts

    def _apply_model_settings(self):
        settings = self._load_model_settings()
        self.system_prompt = settings["system_prompt"]
        self.tools = settings["tools"]
        self.reply_chars = settings["reply_chars"]
        self.max_tool_rounds = settings["max_tool_rounds"]
        self.command_timeout = settings["command_timeout_sec"]
        self.reply_budget = float(settings["reply_budget_sec"])
        self.temperature = settings["temperature"]
        self.max_tokens = settings["max_tokens"]

    def _load_model_settings(self):
        defaults = {
            "system_prompt": SYSTEM_PROMPT,
            "tools": default_schemas(),
            "reply_chars": self.reply_chars,
            "max_tool_rounds": self.max_tool_rounds,
            "command_timeout_sec": self.command_timeout,
            "reply_budget_sec": int(self.reply_budget),
            "temperature": 0.1,
            "max_tokens": 512,
        }
        db_path = self._memory_db()
        if not db_path.is_file():
            return defaults
        import sqlite3

        conn = sqlite3.connect(db_path)
        try:
            rows = {
                key: value
                for key, value in conn.execute("SELECT key, value FROM settings").fetchall()
            }
        except sqlite3.Error:
            return defaults
        finally:
            conn.close()
        prompt = str(rows.get("model_system_prompt") or "").strip()
        tools = defaults["tools"]
        raw_tools = rows.get("model_tools")
        if raw_tools:
            try:
                parsed = json.loads(raw_tools)
                if isinstance(parsed, list) and parsed:
                    tools = merge_saved_tools(parsed)
            except json.JSONDecodeError:
                tools = defaults["tools"]
        def as_number(key, fallback, cast=int):
            try:
                return cast(rows.get(key, fallback))
            except (TypeError, ValueError):
                return fallback
        return {
            "system_prompt": prompt or defaults["system_prompt"],
            "tools": tools,
            "reply_chars": as_number("model_reply_chars", defaults["reply_chars"]),
            "max_tool_rounds": as_number("model_max_tool_rounds", defaults["max_tool_rounds"]),
            "command_timeout_sec": as_number("model_command_timeout_sec", defaults["command_timeout_sec"]),
            "reply_budget_sec": as_number("model_reply_budget_sec", defaults["reply_budget_sec"]),
            "temperature": as_number("model_temperature", defaults["temperature"], float),
            "max_tokens": as_number("model_max_tokens", defaults["max_tokens"]),
        }

    def _enabled_tools(self):
        enabled = []
        for item in self.tools or default_schemas():
            if item.get("enabled", True) is False:
                continue
            function = item.get("function") or {}
            enabled.append(
                {
                    "type": "function",
                    "function": {
                        "name": function.get("name"),
                        "description": function.get("description") or "",
                        "parameters": function.get("parameters") or {"type": "object", "properties": {}},
                    },
                }
            )
        return enabled or [
            {
                "type": "function",
                "function": {
                    "name": item["function"]["name"],
                    "description": item["function"]["description"],
                    "parameters": item["function"]["parameters"],
                },
            }
            for item in default_schemas()
        ]

    def _enabled_tool_names(self):
        names = {
            (item.get("function") or {}).get("name")
            for item in (self.tools or [])
            if item.get("enabled", True) is not False
        }
        return names or {item["function"]["name"] for item in default_schemas()}

    def _memory_db(self):
        raw = "data/glasses_memory.db"
        config_path = getattr(self.config, "path", None)
        if config_path:
            try:
                import yaml

                data = yaml.safe_load(Path(config_path).read_text()) or {}
                raw = str((data.get("logging_server") or {}).get("db_path") or raw)
            except Exception:
                pass
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = Path(getattr(self.config, "root", Path("."))) / path
        return path

    def _select_ssh_hosts(self, hosts, target):
        wanted = (target or "").strip().lower()
        if wanted in ("", "all", "any", "servers", "全部", "所有", "三個", "三个"):
            return hosts
        numbers = [int(item) for item in re.findall(r"\d+", wanted)]
        picked = []
        for item in hosts:
            host = item["host"].lower()
            label = "server %s" % item["number"]
            if (
                item["number"] in numbers
                or wanted in (host, label, "server%s" % item["number"], "伺服器%s" % item["number"])
                or host in wanted
            ):
                picked.append(item)
        if picked:
            return picked
        if numbers:
            return [item for item in hosts if item["number"] in numbers]
        return []

    def _ssh_from_terminal(self, command):
        if not re.search(r"(^|[;&|]\s*)ssh\s+", command):
            return None
        hosts = self._saved_ssh_hosts()
        if not hosts:
            return None
        selected = []
        remote = "hostname"
        for item in hosts:
            if item["host"] in command or ("server %s" % item["number"]) in command.lower():
                selected.append(item)
        quoted = re.findall(r"['\"]([^'\"]+)['\"]", command)
        if quoted:
            remote = quoted[-1]
        if not selected:
            return "Use ssh_servers for servers saved in the knowledge base. Raw ssh cannot type the password in this terminal."
        lines = [self._ssh_exec(item, remote) for item in selected]
        return "\n".join(lines)

    def _ssh_exec(self, item, command):
        askpass = tempfile.NamedTemporaryFile("w", delete=False, prefix="ssh-askpass-")
        try:
            askpass.write("#!/bin/sh\nprintf '%s\\n' \"$SSH_LOGIN_PASSWORD\"\n")
            askpass.close()
            os.chmod(askpass.name, 0o700)
            env = os.environ.copy()
            env["SSH_ASKPASS"] = askpass.name
            env["SSH_ASKPASS_REQUIRE"] = "force"
            env["DISPLAY"] = env.get("DISPLAY") or "none"
            env["SSH_LOGIN_PASSWORD"] = item["password"]
            completed = subprocess.run(
                [
                    "ssh",
                    "-o",
                    "StrictHostKeyChecking=accept-new",
                    "-o",
                    "PreferredAuthentications=password",
                    "-o",
                    "PubkeyAuthentication=no",
                    "-o",
                    "NumberOfPasswordPrompts=1",
                    "-o",
                    "ConnectTimeout=8",
                    "%s@%s" % (item["user"], item["host"]),
                    command,
                ],
                text=True,
                capture_output=True,
                timeout=20,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return "Server %s %s: timed out" % (item["number"], item["host"])
        finally:
            try:
                os.unlink(askpass.name)
            except OSError:
                pass
        output = ((completed.stdout or "") + (completed.stderr or "")).strip()
        output = self._redact(output) or "(no output)"
        if completed.returncode != 0:
            return "Server %s %s: exit %s\n%s" % (item["number"], item["host"], completed.returncode, output[:1500])
        return "Server %s %s: %s" % (item["number"], item["host"], output[:1500])

    def _redact(self, text):
        cleaned = str(text or "")
        for item in self._saved_ssh_hosts():
            secret = item.get("password") or ""
            if secret:
                cleaned = cleaned.replace(secret, "[saved password]")
        return cleaned

    def _recall_memory(self, query):
        try:
            payload = self._log_request("GET", "/api/context?q=%s" % self._quote(query))
        except Exception as exc:
            self.logger.write("glasses memory unavailable: %s" % exc)
            return ""
        return str((payload or {}).get("text") or "").strip()

    def _store_conversation(self, user_text, assistant_text, tool_notes, source="glasses"):
        try:
            self._log_request(
                "POST",
                "/api/conversations",
                {
                    "source": source,
                    "user_text": user_text,
                    "assistant_text": assistant_text,
                    "tools": tool_notes,
                    "summary": "User asked: %s | AI replied: %s" % (user_text[:180], assistant_text[:180]),
                },
            )
        except Exception as exc:
            self.logger.write("glasses memory store failed: %s" % exc)

    def _load_log_api_key(self):
        glasses = getattr(self.config, "glasses", {}) or {}
        raw = str(glasses.get("log_api_secret_path") or "").strip()
        secret = Path(raw).expanduser() if raw else Path()
        if raw and not secret.is_absolute():
            secret = Path(getattr(self.config, "root", Path("."))) / secret
        if raw and secret.exists():
            value = secret.read_text().strip()
            if value:
                return value
        return str(getattr(self.config, "api_key", "") or "")

    def _log_request(self, method, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        req = Request(
            self.log_url + path,
            data=data,
            headers={
                "Authorization": "Bearer " + self._load_log_api_key(),
                "Content-Type": "application/json",
            },
            method=method,
        )
        with urlopen(req, timeout=8) as response:
            return json.loads(response.read().decode())

    def _quote(self, value):
        from urllib.parse import quote

        return quote(value or "")

    def _start_job(self, kind, command, cwd):
        job_id = self._record_job(kind, command)
        thread = threading.Thread(
            target=self._run_job, args=(job_id, command, cwd), daemon=True
        )
        thread.start()
        return "Started background job %s. Ask for status." % job_id

    def _run_job(self, job_id, command, cwd):
        try:
            output = self._cmd(["bash", "-lc", command], timeout=600, cwd=cwd)
            self._update_job(job_id, status="done", output=output[-2000:])
        except Exception as exc:
            self._update_job(job_id, status="error", output=str(exc))

    def _watch_workflow(self, job_id, prompt_id):
        deadline = time.time() + 1800
        while time.time() < deadline:
            try:
                history = json.loads(self._http_get(self._comfy_base_url() + "/history/" + prompt_id, limit=None))
            except Exception as exc:
                self._update_job(job_id, status="error", output=str(exc))
                return
            item = history.get(prompt_id) if isinstance(history, dict) else None
            if item:
                status = ((item.get("status") or {}).get("status_str")) or "done"
                outputs = item.get("outputs") or {}
                files = []
                for node_out in outputs.values():
                    for key in ("images", "gifs", "audio", "video"):
                        for entry in node_out.get(key) or []:
                            if isinstance(entry, dict) and entry.get("filename"):
                                files.append(entry.get("filename"))
                self._update_job(
                    job_id,
                    status=status,
                    output="outputs: %s" % (", ".join(files) if files else "none"),
                )
                return
            time.sleep(2)
        self._update_job(job_id, status="timeout", output="workflow still running or lost")

    def _record_job(self, kind, detail, prompt_id=""):
        job_id = uuid.uuid4().hex[:8]
        with self.lock:
            self.jobs[job_id] = {
                "id": job_id,
                "kind": kind,
                "detail": detail,
                "prompt_id": prompt_id,
                "status": "running",
                "output": "",
            }
        return job_id

    def _update_job(self, job_id, **fields):
        with self.lock:
            job = self.jobs.get(job_id)
            if job:
                job.update(fields)

    def _find_workflow(self, name):
        if not name:
            return None
        wanted = name.lower().replace("_", " ").replace("-", " ")
        for path in self._workflow_folder().glob("*.json"):
            stem = path.stem.lower().replace("_", " ").replace("-", " ")
            if wanted == stem or wanted in stem or stem in wanted:
                return path
        return None

    def _knowledge_texts(self):
        db_path = self._memory_db()
        if not db_path.is_file():
            return []
        import sqlite3

        conn = sqlite3.connect(db_path)
        try:
            rows = conn.execute("SELECT content FROM knowledge ORDER BY id").fetchall()
        finally:
            conn.close()
        return [str(content or "") for (content,) in rows]

    def _knowledge_value(self, labels):
        wanted = tuple(label.lower() for label in labels)
        for content in self._knowledge_texts():
            for line in content.splitlines():
                stripped = line.strip()
                lowered = stripped.lower()
                for label in wanted:
                    prefix = label + ":"
                    if lowered.startswith(prefix):
                        value = stripped.split(":", 1)[1].strip()
                        if value:
                            return value
        return ""

    def _comfy_output_folder(self):
        saved = self._knowledge_value(
            ("comfyui output folder", "comfyui output", "output folder")
        )
        if saved:
            return Path(saved).expanduser()
        if self.comfy_output_dir:
            return Path(self.comfy_output_dir)
        return None

    def _comfy_base_url(self):
        saved = self._knowledge_value(("comfyui url", "comfy url", "media url"))
        return (saved or self.comfy_url).rstrip("/")

    def _workflow_folder(self):
        saved = self._knowledge_value(
            ("comfyui workflow folder", "workflow folder")
        )
        if saved:
            return Path(saved).expanduser()
        return self.workflow_dir

    def _resolve_comfy_output_dir(self, raw):
        text = str(raw or "").strip()
        if text:
            path = Path(text).expanduser()
            if not path.is_absolute():
                path = Path(getattr(self.config, "root", Path("."))) / path
            return path
        current = self.workflow_dir.expanduser()
        try:
            current = current.resolve()
        except OSError:
            pass
        for parent in [current, *current.parents]:
            output = parent / "output"
            if output.is_dir() and ((parent / "user").is_dir() or parent.name.lower() == "comfyui"):
                return output
        return current.parent / "output"

    def _comfy_live_status(self):
        lines = []
        try:
            queue = json.loads(self._http_get(self._comfy_base_url() + "/queue", limit=None) or "{}")
            running = queue.get("queue_running") or []
            pending = queue.get("queue_pending") or []
            lines.append(
                "ComfyUI queue: %s running, %s pending." % (len(running), len(pending))
            )
        except Exception as exc:
            lines.append("ComfyUI queue unavailable: %s" % exc)
        lines.append(self._latest_comfy_outputs())
        return "\n".join(lines)

    def _latest_comfy_outputs(self, limit=8):
        folder = self._comfy_output_folder()
        if folder is None:
            return "ComfyUI output folder is not saved in the knowledge base."
        folder = Path(folder)
        if not folder.is_dir():
            return "ComfyUI output folder not found: %s" % folder
        files = []
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix.lower() in {
                ".png",
                ".jpg",
                ".jpeg",
                ".webp",
                ".gif",
                ".mp4",
                ".webm",
                ".wav",
                ".mp3",
                ".flac",
            }:
                files.append(path)
        files.sort(key=lambda item: item.stat().st_mtime, reverse=True)
        if not files:
            return "ComfyUI output folder %s has no generated media files." % folder
        lines = ["Newest ComfyUI output files in %s:" % folder]
        for path in files[:limit]:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime))
            lines.append("- %s (%s, %s bytes)" % (path.name, stamp, path.stat().st_size))
        return "\n".join(lines)

    def _safe_path(self, raw):
        path = Path(str(raw or "")).expanduser()
        if not path.is_absolute():
            path = Path(self.default_cwd) / path
        path = path.resolve()
        if self.unrestricted:
            return path
        for root in self.allowed_roots:
            if path == root or root in path.parents:
                return path
        raise ValueError("path is outside allowed folders: %s" % path)

    def _looks_long(self, command):
        lowered = command.lower()
        return any(
            token in lowered
            for token in ("workflow", "comfy", "train", "download", "ffmpeg", "sleep ")
        )

    def _cmd(self, command, timeout=15, cwd=None):
        completed = subprocess.run(
            command,
            cwd=cwd,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        output = (completed.stdout or "") + (completed.stderr or "")
        output = output.strip() or "(no output)"
        if completed.returncode != 0:
            output = "exit %s\n%s" % (completed.returncode, output)
        return output[:4000]

    def _http_get(self, url, limit=1500):
        with urlopen(url, timeout=8) as response:
            text = response.read().decode(errors="replace")
        if limit is None:
            return text
        return text[:limit]

    def _clip(self, text):
        text = re.sub(r"\s+", " ", text or "").strip()
        if len(text) <= self.reply_chars:
            return text
        return text[: self.reply_chars - 3].rstrip() + "..."

    def _reply(self, text, channel="glasses"):
        if channel == "website":
            return str(text or "").strip()
        return self._clip(text)


def ui_to_api(workflow):
    if "nodes" not in workflow:
        return workflow
    links = {}
    for link in workflow.get("links") or []:
        if isinstance(link, list) and len(link) >= 5:
            links[link[0]] = (str(link[1]), link[2])
        elif isinstance(link, dict) and link.get("id") is not None:
            links[link["id"]] = (str(link.get("origin_id")), link.get("origin_slot", 0))
    prompt = {}
    unsupported = []
    for node in workflow.get("nodes") or []:
        node_type = str(node.get("type") or "")
        if node.get("mode") in (2, 4) or node_type in SKIP_NODE_TYPES:
            continue
        if node_type in UNSUPPORTED_NODE_TYPES or UUID_TYPE.match(node_type):
            unsupported.append(node_type)
            continue
        inputs = {}
        named = dict(node.get("widgets_values_named") or {})
        linked = set()
        for item in node.get("inputs") or []:
            name = item.get("name")
            if not name:
                continue
            link_id = item.get("link")
            if link_id in links:
                src, slot = links[link_id]
                inputs[name] = [src, slot]
                linked.add(name)
            elif name in named and name not in UI_ONLY_WIDGETS:
                inputs[name] = named[name]
        for name, value in named.items():
            if name in linked or name in UI_ONLY_WIDGETS or name in inputs:
                continue
            inputs[name] = value
        prompt[str(node["id"])] = {"class_type": node_type, "inputs": inputs}
    if unsupported:
        raise ValueError(
            "This workflow uses UI-only nodes (%s) and cannot be started from the glasses yet."
            % ", ".join(sorted(set(unsupported)))
        )
    if not prompt:
        raise ValueError("Workflow has no runnable nodes.")
    return prompt


def apply_prompt(api_prompt, text):
    for node in api_prompt.values():
        class_type = node.get("class_type")
        inputs = node.get("inputs") or {}
        if class_type == "CLIPTextEncode":
            current = str(inputs.get("text") or "")
            if current and not re.search(r"low quality|bad anatomy|negative", current, re.I):
                inputs["text"] = text
                return
        for key in ("text", "prompt", "script"):
            if key in inputs and isinstance(inputs.get(key), str):
                inputs[key] = text
                return

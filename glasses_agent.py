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
from urllib.error import HTTPError
from urllib.request import Request, urlopen


SYSTEM_PROMPT = """You are the Even G2 agent on this AI server.
You can use the real terminal, search files, fetch internet pages, start ComfyUI workflows, and read the logging server.
When the user asks you to do work, use tools and do the work. Do not ask a follow-up question when the logging server already has the server, login, or command you need.
Server 1, Server 2, and Server 3 are the saved SSH servers, in that order. To log in or run a command on them, call ssh_servers. Do not use a raw ssh command, do not ask for the password, and do not repeat the password.
Do not say you cannot access the terminal, the server, the internet, or past logs.
If the user asks about a URL, current events, or anything on the internet, you must call fetch_url or search_web. Never invent page contents.
The glasses send only the current sentence. Earlier chat is stored on the logging server and is provided as Past conversations.
If the user asks what they said before, what happened earlier, or to recall a previous turn, answer from those Past conversations.
If past logs or knowledge-base notes are provided, use them as context. Do not invent a different history.
If the provided past conversations are not enough, call search_memory.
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
        self.unrestricted = bool(glasses.get("unrestricted", True))
        self.allowed_roots = [
            Path(item).resolve()
            for item in glasses.get("allowed_roots", [str(Path.home())])
        ]
        self.default_cwd = str(Path(glasses.get("cwd") or Path.home()))
        self.log_url = str(glasses.get("log_url") or "http://127.0.0.1:8010").rstrip("/")
        self.log_api_key = self._load_log_api_key()
        self.session = []
        self.jobs = {}
        self.lock = threading.Lock()
        self.handle_lock = threading.Lock()
        self.last_request = {"text": "", "reply": "", "at": 0.0}
        self.pending = None

    def handle(self, messages):
        user_text = ""
        for item in reversed(messages):
            if item.get("role") == "user":
                user_text = str(item.get("content") or "").strip()
                break
        if not user_text:
            return self._reply("I did not hear a request.")

        pending = None
        with self.lock:
            now = time.time()
            if (
                user_text == self.last_request["text"]
                and now - self.last_request["at"] < 4
                and self.last_request["reply"]
            ):
                return self.last_request["reply"]
            if self.pending and self.pending["text"] == user_text:
                pending = self.pending
        if pending is not None:
            pending["event"].wait(self.reply_budget + 4)
            return pending.get("reply") or "Still working. Ask me for status."

        with self.handle_lock:
            with self.lock:
                now = time.time()
                if (
                    user_text == self.last_request["text"]
                    and now - self.last_request["at"] < 4
                    and self.last_request["reply"]
                ):
                    return self.last_request["reply"]
                pending = {"text": user_text, "reply": "", "event": threading.Event()}
                self.pending = pending
            try:
                reply = self._run(user_text)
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

    def _run(self, user_text):
        started = time.time()
        final = ""
        tool_notes = []
        memory = self._recall_memory(user_text)
        if not memory:
            memory = self._recall_memory("")
        messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        if memory:
            self.logger.write("glasses memory -> %s" % memory[:200])
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Logging server past chat and knowledge base:\n%s\n"
                        "These Past conversations are the earlier chat. "
                        "If the user asks what they said before, answer from them. "
                        "Do not invent a different history."
                    )
                    % memory,
                }
            )
            messages.append({"role": "user", "content": user_text})
        else:
            history = list(self.session)
            history.append({"role": "user", "content": user_text})
            messages.extend(history)
        prefetch = self._prefetch_internet(user_text)
        if prefetch:
            self.logger.write("glasses tool prefetch -> %s" % prefetch[:200])
            tool_notes.append(prefetch)
            messages.append(
                {
                    "role": "user",
                    "content": "Internet lookup result:\n%s\nUse this result. Do not invent different page contents."
                    % prefetch,
                }
            )
        try:
            for _ in range(self.max_tool_rounds):
                if time.time() - started > self.reply_budget - 4:
                    final = self._tool_summary(tool_notes) or "Still working. Ask me for status."
                    break
                message = self._complete(messages, tools=True)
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
                remaining = self.reply_budget - (time.time() - started)
                if remaining < 8:
                    final = self._tool_summary(tool_notes)
                    break
            else:
                final = final or self._tool_summary(tool_notes) or "I reached the tool limit. Ask me for status."
        except Exception as exc:
            final = "The agent hit an error: %s" % exc

        final = self._redact(final)
        spoken = self._clip(final)
        history = list(self.session)
        history.append({"role": "user", "content": user_text})
        self.session = history + [{"role": "assistant", "content": spoken}]
        self.session = self.session[-12:]
        self._store_conversation(user_text, final, tool_notes)
        return spoken

    def _complete(self, messages, tools):
        parameters = {
            "temperature": 0.1,
            "max_tokens": 512,
        }
        if tools:
            parameters["tools"] = TOOLS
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
        tools = {
            "server_status": self.server_status,
            "list_dir": self.list_dir,
            "read_file": self.read_file,
            "search_files": self.search_files,
            "run_terminal": self.run_terminal,
            "ssh_servers": self.ssh_servers,
            "fetch_url": self.fetch_url,
            "search_web": self.search_web,
            "search_memory": self.search_memory,
            "add_knowledge": self.add_knowledge,
            "list_workflows": self.list_workflows,
            "start_workflow": self.start_workflow,
            "job_status": self.job_status,
        }
        func = tools.get(name)
        if func is None:
            return "Unknown tool: %s" % name
        try:
            return func(arguments)
        except Exception as exc:
            return "Tool error: %s" % exc

    def server_status(self, _arguments):
        lines = [
            self._cmd(["bash", "-lc", "uptime; free -h | sed -n '1,2p'; df -h . | tail -1"])
        ]
        lines.append("llm: " + self._http_get("http://127.0.0.1:%s/health" % self.config.listen_port))
        try:
            lines.append("comfy: " + self._http_get(self.comfy_url + "/queue"))
        except Exception as exc:
            lines.append("comfy: unavailable (%s)" % exc)
        return "\n".join(lines)

    def list_dir(self, arguments):
        path = self._safe_path(arguments.get("path") or self.default_cwd)
        entries = sorted(path.iterdir(), key=lambda item: item.name.lower())
        lines = []
        for item in entries[:80]:
            kind = "dir" if item.is_dir() else "file"
            lines.append("%s %s" % (kind, item.name))
        if len(entries) > 80:
            lines.append("... %s more" % (len(entries) - 80))
        return "\n".join(lines) or "(empty)"

    def read_file(self, arguments):
        path = self._safe_path(arguments.get("path") or "")
        if not path.is_file():
            return "Not a file: %s" % path
        return path.read_text(errors="replace")[:4000]

    def search_files(self, arguments):
        query = str(arguments.get("query") or "").strip()
        if not query:
            return "query is required"
        root = self._safe_path(arguments.get("path") or self.default_cwd)
        command = [
            "rg",
            "-n",
            "--hidden",
            "--glob",
            "!.git",
            "--glob",
            "!**/venv/**",
            "--glob",
            "!**/node_modules/**",
            "--glob",
            "!**/*.gguf",
            "--glob",
            "!**/*.safetensors",
            "-m",
            "20",
            query,
            str(root),
        ]
        try:
            return self._cmd(command, timeout=12)
        except FileNotFoundError:
            return self._cmd(["grep", "-RIn", query, str(root)], timeout=12)

    def run_terminal(self, arguments):
        command = str(arguments.get("command") or "").strip()
        if not command:
            return "command is required"
        if BLOCKED_COMMAND.search(command):
            return "That command is blocked."
        ssh_result = self._ssh_from_terminal(command)
        if ssh_result is not None:
            return ssh_result
        background = arguments.get("background")
        if isinstance(background, str):
            background = background.strip().lower() in ("1", "true", "yes")
        cwd = str(self._safe_path(arguments.get("cwd") or self.default_cwd))
        if background or self._looks_long(command):
            return self._start_job("terminal", command, cwd)
        return self._cmd(["bash", "-lc", command], timeout=self.command_timeout, cwd=cwd)

    def fetch_url(self, arguments):
        url = str(arguments.get("url") or "").strip()
        if not url:
            return "url is required"
        if not re.match(r"^https?://", url, re.I):
            return "Only http and https URLs are allowed."
        req = Request(url, headers={"User-Agent": "glasses-agent/1.0"})
        with urlopen(req, timeout=15) as response:
            raw = response.read(20000)
            content_type = response.headers.get("Content-Type", "")
        text = raw.decode("utf-8", errors="replace")
        if "html" in content_type.lower():
            text = re.sub(r"(?is)<script.*?>.*?</script>", " ", text)
            text = re.sub(r"(?is)<style.*?>.*?</style>", " ", text)
            text = re.sub(r"(?s)<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:4000] or "(empty response)"

    def ssh_servers(self, arguments):
        target = str(arguments.get("target") or arguments.get("server") or "all").strip()
        command = str(arguments.get("command") or "hostname").strip() or "hostname"
        if BLOCKED_COMMAND.search(command):
            return "That command is blocked."
        hosts = self._saved_ssh_hosts()
        if not hosts:
            return "No saved SSH servers were found in the knowledge base."
        selected = self._select_ssh_hosts(hosts, target)
        if not selected:
            names = ", ".join(
                "Server %s %s@%s" % (item["number"], item["user"], item["host"])
                for item in hosts
            )
            return "Server not found. Saved servers: %s" % names
        lines = []
        for item in selected:
            lines.append(self._ssh_exec(item, command))
        return "\n".join(lines)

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
            return "Use ssh_servers for the saved servers. Raw ssh cannot type the password in this terminal."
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

    def search_memory(self, arguments):
        query = str(arguments.get("query") or "").strip()
        return self._recall_memory(query) or self._recall_memory("") or "No matching logs or knowledge."

    def add_knowledge(self, arguments):
        payload = {
            "topic": str(arguments.get("topic") or "general").strip() or "general",
            "title": str(arguments.get("title") or "").strip(),
            "content": str(arguments.get("content") or "").strip(),
            "tags": str(arguments.get("tags") or "").strip(),
        }
        if not payload["title"] or not payload["content"]:
            return "title and content are required"
        return json.dumps(self._log_request("POST", "/api/knowledge", payload), ensure_ascii=False)

    def _recall_memory(self, query):
        try:
            payload = self._log_request("GET", "/api/context?q=%s" % self._quote(query))
        except Exception as exc:
            self.logger.write("glasses memory unavailable: %s" % exc)
            return ""
        return str((payload or {}).get("text") or "").strip()

    def _store_conversation(self, user_text, assistant_text, tool_notes):
        try:
            self._log_request(
                "POST",
                "/api/conversations",
                {
                    "source": "glasses",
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

    def search_web(self, arguments):
        query = str(arguments.get("query") or "").strip()
        if not query:
            return "query is required"
        from urllib.parse import quote_plus

        url = "https://lite.duckduckgo.com/lite/?q=%s" % quote_plus(query)
        req = Request(url, headers={"User-Agent": "glasses-agent/1.0"})
        with urlopen(req, timeout=15) as response:
            html = response.read(40000).decode("utf-8", errors="replace")
        links = re.findall(
            r"class='result-link'>(.*?)</a>",
            html,
            flags=re.I | re.S,
        )
        snippets = re.findall(
            r"class='result-snippet'>(.*?)</td>",
            html,
            flags=re.I | re.S,
        )
        lines = []
        for index, title in enumerate(links[:5]):
            title = re.sub(r"<[^>]+>", "", title)
            snippet = ""
            if index < len(snippets):
                snippet = re.sub(r"<[^>]+>", "", snippets[index])
            lines.append("%s. %s %s" % (index + 1, title.strip(), snippet.strip()))
        return "\n".join(lines) or self.fetch_url({"url": url})

    def _prefetch_internet(self, user_text):
        urls = re.findall(r"https?://[^\s]+", user_text)
        notes = []
        for url in urls[:2]:
            url = url.rstrip(".,);]")
            try:
                notes.append("fetch_url %s: %s" % (url, self.fetch_url({"url": url})))
            except Exception as exc:
                notes.append("fetch_url %s failed: %s" % (url, exc))
        lowered = user_text.lower()
        wants_search = any(
            token in lowered
            for token in ("search the internet", "search the web", "look up", "google ", "on the internet")
        )
        if wants_search and not urls:
            try:
                notes.append("search_web: %s" % self.search_web({"query": user_text}))
            except Exception as exc:
                notes.append("search_web failed: %s" % exc)
        return "\n".join(notes)

    def list_workflows(self, _arguments):
        if not self.workflow_dir.is_dir():
            return "Workflow folder not found."
        names = sorted(path.stem for path in self.workflow_dir.glob("*.json"))
        return "\n".join(names) or "No workflows found."

    def start_workflow(self, arguments):
        name = str(arguments.get("name") or "").strip()
        prompt = str(arguments.get("prompt") or "").strip()
        path = self._find_workflow(name)
        if path is None:
            return "Workflow not found. Available:\n" + self.list_workflows({})
        workflow = json.loads(path.read_text())
        try:
            api_prompt = ui_to_api(workflow)
        except ValueError as exc:
            return str(exc)
        if prompt:
            apply_prompt(api_prompt, prompt)
        body = json.dumps({"prompt": api_prompt, "client_id": "even-g2"}).encode()
        req = Request(
            self.comfy_url + "/prompt",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(req, timeout=20) as response:
                result = json.loads(response.read().decode())
        except HTTPError as exc:
            return "ComfyUI rejected the workflow: %s" % exc.read().decode(errors="replace")[:500]
        prompt_id = result.get("prompt_id") or ""
        job_id = self._record_job("workflow", path.stem, prompt_id=prompt_id)
        thread = threading.Thread(
            target=self._watch_workflow, args=(job_id, prompt_id), daemon=True
        )
        thread.start()
        return "Started workflow %s as job %s." % (path.stem, job_id)

    def job_status(self, arguments):
        job_id = str(arguments.get("job_id") or "").strip()
        with self.lock:
            if job_id:
                job = self.jobs.get(job_id)
                if not job:
                    return "Unknown job %s" % job_id
                return json.dumps(job, ensure_ascii=False)
            if not self.jobs:
                return "No jobs yet."
            latest = list(self.jobs.values())[-5:]
        return json.dumps(latest, ensure_ascii=False)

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
                history = json.loads(self._http_get(self.comfy_url + "/history/" + prompt_id, limit=None))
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
        for path in self.workflow_dir.glob("*.json"):
            stem = path.stem.lower().replace("_", " ").replace("-", " ")
            if wanted == stem or wanted in stem or stem in wanted:
                return path
        return None

    def _safe_path(self, raw):
        path = Path(str(raw)).expanduser().resolve()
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

    def _reply(self, text):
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


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "server_status",
            "description": "Show AI server health, memory, disk, LLM gateway, and ComfyUI queue.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files in a folder on the AI server.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file on the AI server.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Search file contents on the AI server.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "path": {"type": "string"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ssh_servers",
            "description": "Log in to saved Server 1, Server 2, or Server 3 and run one remote command. Use target all for every saved server. The password is already saved; do not ask for it or include it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "1, 2, 3, all, or a saved host"},
                    "command": {"type": "string", "description": "Remote command to run after login"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_terminal",
            "description": "Run a real terminal command on this AI server. For Server 1, 2, or 3, use ssh_servers instead.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "cwd": {"type": "string"},
                    "background": {"type": "boolean"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": "Fetch a web page or HTTP URL from the internet and return the text.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Search the internet and return result text.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_memory",
            "description": "Read past glasses conversations and the knowledge base from the logging server. Leave query empty to get the most recent conversations.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_knowledge",
            "description": "Save a topic note to the knowledge base so later conversations can reuse it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                    "tags": {"type": "string"},
                },
                "required": ["title", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_workflows",
            "description": "List ComfyUI workflows that can be started.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_workflow",
            "description": "Start a ComfyUI workflow in the background. Optional prompt overrides the image or speech text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "prompt": {"type": "string"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "job_status",
            "description": "Check background terminal or workflow jobs.",
            "parameters": {
                "type": "object",
                "properties": {"job_id": {"type": "string"}},
            },
        },
    },
]

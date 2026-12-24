"""Load glasses-agent tools from one folder per tool."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
TOOLS_DIR = ROOT / "tools"
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
PREFERRED_ORDER = (
    "server_status",
    "list_dir",
    "read_file",
    "search_files",
    "ssh_servers",
    "run_terminal",
    "fetch_url",
    "search_web",
    "search_memory",
    "add_knowledge",
    "list_workflows",
    "start_workflow",
    "job_status",
)
_CACHE = {"mtime": None, "tools": []}
MAX_ZIP_BYTES = 8 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 16 * 1024 * 1024
MAX_ZIP_FILES = 200


def tools_dir():
    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    return TOOLS_DIR


def valid_tool_name(name):
    return bool(NAME_RE.match(str(name or "").strip()))


def display_folder(folder):
    path = Path(folder)
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def _folder_stamp():
    folder = tools_dir()
    latest = folder.stat().st_mtime
    for path in folder.iterdir():
        latest = max(latest, path.stat().st_mtime)
        if path.is_dir():
            for child in path.iterdir():
                latest = max(latest, child.stat().st_mtime)
    return latest


def load_tools(force=False):
    stamp = _folder_stamp()
    if not force and _CACHE["mtime"] == stamp and _CACHE["tools"]:
        return list(_CACHE["tools"])
    loaded = []
    folders = [
        folder
        for folder in tools_dir().iterdir()
        if folder.is_dir() and not folder.name.startswith(".")
    ]
    folders.sort(key=_tool_sort_key)
    for folder in folders:
        item = _load_one(folder)
        if item:
            loaded.append(item)
    _CACHE["mtime"] = stamp
    _CACHE["tools"] = loaded
    return list(loaded)


def default_schemas():
    return [json.loads(json.dumps(item["schema"])) for item in load_tools()]


def merge_saved_tools(saved):
    discovered = {item["name"]: item["schema"] for item in load_tools()}
    merged = []
    seen = set()
    if isinstance(saved, list):
        for raw in saved:
            if not isinstance(raw, dict):
                continue
            function = raw.get("function") if isinstance(raw.get("function"), dict) else raw
            name = str(function.get("name") or "").strip()
            if name not in discovered or name in seen:
                continue
            base = json.loads(json.dumps(discovered[name]))
            parameters = function.get("parameters")
            if isinstance(parameters, str):
                try:
                    parameters = json.loads(parameters)
                except json.JSONDecodeError:
                    parameters = base["function"]["parameters"]
            if not isinstance(parameters, dict):
                parameters = base["function"]["parameters"]
            base["enabled"] = bool(raw.get("enabled", True))
            base["function"]["description"] = str(
                function.get("description") or base["function"]["description"]
            ).strip()
            base["function"]["parameters"] = parameters
            merged.append(base)
            seen.add(name)
    for name, schema in discovered.items():
        if name not in seen:
            merged.append(json.loads(json.dumps(schema)))
    return merged


def call_tool(agent, name, arguments):
    for item in load_tools():
        if item["name"] == name:
            result = item["module"].run(agent, arguments or {})
            return "" if result is None else str(result)
    return "Unknown tool: %s" % name


def import_tool_zip(data, filename=""):
    raw = data or b""
    if not raw:
        raise ValueError("zip file is empty")
    if len(raw) > MAX_ZIP_BYTES:
        raise ValueError("zip file is too large")
    name = str(filename or "").strip().lower()
    if name and not name.endswith(".zip"):
        raise ValueError("select a .zip file")
    with tempfile.TemporaryDirectory(prefix="tool-zip-") as tmp:
        tmp_path = Path(tmp)
        zip_path = tmp_path / "upload.zip"
        zip_path.write_bytes(raw)
        extract_dir = tmp_path / "extract"
        extract_dir.mkdir()
        try:
            with zipfile.ZipFile(zip_path) as archive:
                _safe_extract(archive, extract_dir)
        except zipfile.BadZipFile as exc:
            raise ValueError("file is not a valid zip") from exc
        fallback = Path(str(filename or "tool")).stem
        return import_tool(_find_tool_root(extract_dir), fallback_name=fallback)


def remove_tool(name):
    name = str(name or "").strip()
    if not valid_tool_name(name):
        raise ValueError("invalid tool name")
    folder = tools_dir() / name
    if not folder.is_dir():
        raise ValueError("tool not found")
    shutil.rmtree(folder)
    load_tools(force=True)
    return {"status": "deleted", "name": name}


def import_tool(source, fallback_name=""):
    raw = str(source or "").strip()
    if not raw:
        raise ValueError("tool folder path is required")
    src = Path(raw).expanduser()
    if not src.is_absolute():
        src = ROOT / src
    src = src.resolve()
    if not src.is_dir():
        raise ValueError("tool folder not found")
    spec_path = src / "tool.json"
    code_path = src / "tool.py"
    if not spec_path.is_file() or not code_path.is_file():
        raise ValueError("tool folder must contain tool.json and tool.py")
    try:
        spec = json.loads(spec_path.read_text())
    except json.JSONDecodeError as exc:
        raise ValueError("tool.json is not valid JSON") from exc
    if not isinstance(spec, dict):
        raise ValueError("tool.json must be an object")
    name = str(spec.get("name") or "").strip() or str(fallback_name or src.name).strip()
    if not valid_tool_name(name):
        raise ValueError("tool name must start with a letter and use only lowercase letters, numbers, and underscores")
    dest = tools_dir() / name
    if src != dest:
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(
            src,
            dest,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"),
        )
    spec["name"] = name
    if not str(spec.get("description") or "").strip():
        spec["description"] = "Describe what this tool does."
    if not isinstance(spec.get("parameters"), dict):
        spec["parameters"] = {"type": "object", "properties": {}}
    spec["enabled"] = bool(spec.get("enabled", True))
    _write_spec(dest, spec)
    loaded = _load_one(dest)
    if not loaded:
        if src != dest and dest.exists():
            shutil.rmtree(dest)
        raise ValueError("imported tool could not be loaded; tool.py must define run(agent, arguments)")
    load_tools(force=True)
    return loaded["schema"]


def _safe_extract(archive, dest):
    dest = dest.resolve()
    total = 0
    files = 0
    for info in archive.infolist():
        name = str(info.filename or "").replace("\\", "/")
        if not name or name.endswith("/"):
            continue
        files += 1
        if files > MAX_ZIP_FILES:
            raise ValueError("zip has too many files")
        parts = Path(name).parts
        if name.startswith("/") or ".." in parts:
            raise ValueError("zip contains an unsafe path")
        mode = (info.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            raise ValueError("zip cannot contain links")
        total += int(info.file_size or 0)
        if total > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("zip is too large after unzip")
        target = (dest / name).resolve()
        if dest != target and dest not in target.parents:
            raise ValueError("zip contains an unsafe path")
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info) as source, open(target, "wb") as output:
            shutil.copyfileobj(source, output)


def _find_tool_root(extract_dir):
    extract_dir = Path(extract_dir)
    if (extract_dir / "tool.json").is_file() and (extract_dir / "tool.py").is_file():
        return extract_dir
    candidates = []
    for spec in extract_dir.rglob("tool.json"):
        folder = spec.parent
        if "__MACOSX" in folder.parts:
            continue
        if (folder / "tool.py").is_file():
            candidates.append(folder)
    unique = []
    for folder in candidates:
        if folder not in unique:
            unique.append(folder)
    if not unique:
        raise ValueError("zip must contain a tool folder with tool.json and tool.py")
    if len(unique) > 1:
        raise ValueError("zip contains more than one tool folder")
    return unique[0]


def _tool_sort_key(folder):
    name = folder.name
    if name in PREFERRED_ORDER:
        return (0, PREFERRED_ORDER.index(name), name)
    return (1, 0, name)


def _load_one(folder):
    spec_path = folder / "tool.json"
    code_path = folder / "tool.py"
    if not spec_path.is_file() or not code_path.is_file():
        return None
    try:
        spec = json.loads(spec_path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(spec, dict):
        return None
    name = str(spec.get("name") or folder.name).strip()
    if not valid_tool_name(name) or name != folder.name:
        return None
    try:
        module = _import_module(name, code_path)
    except Exception:
        return None
    if not callable(getattr(module, "run", None)):
        return None
    schema = _schema_from_spec(spec, folder)
    return {
        "name": name,
        "folder": str(folder),
        "schema": schema,
        "module": module,
    }


def _schema_from_spec(spec, folder):
    parameters = spec.get("parameters")
    if not isinstance(parameters, dict):
        parameters = {"type": "object", "properties": {}}
    return {
        "type": "function",
        "enabled": bool(spec.get("enabled", True)),
        "folder": display_folder(folder),
        "function": {
            "name": str(spec.get("name") or folder.name),
            "description": str(spec.get("description") or "").strip(),
            "parameters": parameters,
        },
    }


def _write_spec(folder, spec):
    (folder / "tool.json").write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n")


def _import_module(name, code_path):
    module_name = "glasses_tool_%s" % name
    spec = importlib.util.spec_from_file_location(module_name, code_path)
    if spec is None or spec.loader is None:
        raise ImportError("could not import %s" % code_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

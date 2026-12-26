#!/usr/bin/env python3
"""Manage isolated project-scoped four-party collaboration rooms."""

from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path


if os.name != "posix":
    raise SystemExit("Project chat requires macOS or Linux. Native Windows is unsupported.")

import fcntl
import importlib.util

sys.dont_write_bytecode = True
SKILL_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = SKILL_ROOT / "assets" / "room-template"
ROOM_DIR_NAME = ".four-party-chat"
AGENTS = ("codex", "hermes", "claude-code", "antigravity")
OPEN_STATUSES = {"todo", "doing", "blocked"}


# Neither credentials nor room messages may follow an HTTP redirect.
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


LOCAL_HTTP_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
# Load from the skill even with isolated Python. Never import a project's upgrade code.
_spec = importlib.util.spec_from_file_location("context_upgrade", SKILL_ROOT/"scripts/context_upgrade.py")
upgrade = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(upgrade)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def compact_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:48] or "project"


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_text(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, mode)
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def atomic_write_json(path: Path, value: dict) -> None:
    atomic_write_text(
        path,
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
    )


def read_json(path: Path, default: dict | None = None) -> dict:
    if not path.exists():
        return dict(default or {})
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError(f"Expected JSON object: {path}")
    return value


def read_jsonl_bytes(raw: bytes, label: str) -> list[dict]:
    items: list[dict] = []
    for line_number, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"{label}:{line_number}: invalid JSON: {exc}") from exc
        if not isinstance(item, dict):
            raise RuntimeError(f"{label}:{line_number}: expected JSON object")
        items.append(item)
    return items


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return read_jsonl_bytes(path.read_bytes(), str(path))


def append_jsonl(path: Path, item: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(item, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


@contextlib.contextmanager
def room_lock(room: Path):
    lock_path = room / "data" / ".lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def check_classic_idle(room):
    """Called under room_lock, so a new call cannot append its question during rotation."""
    path = upgrade.safe(room, "data/.classic-call.lock")
    if path.exists():
        with path.open("rb") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("经典版直连仍在进行，暂不切换或归档") from exc


def discover_project(explicit: str | None, require_room: bool = True) -> tuple[Path, Path]:
    if explicit:
        given = Path(explicit).expanduser()
        if given.name == ROOM_DIR_NAME and given.is_symlink():
            raise RuntimeError("Refusing a redirected room directory")
        candidate = given.resolve()
        if candidate.name == ROOM_DIR_NAME:
            project = candidate.parent
            room = candidate
        else:
            project = candidate
            room = project / ROOM_DIR_NAME
    else:
        project = Path.cwd().resolve()
        room = project / ROOM_DIR_NAME
        for current in (project, *project.parents):
            candidate = current / ROOM_DIR_NAME
            if (candidate / "config.json").exists():
                project, room = current, candidate
                break
    if not project.is_dir():
        raise RuntimeError(f"Project directory does not exist: {project}")
    if require_room and not (room / "config.json").exists():
        raise RuntimeError(
            f"No {ROOM_DIR_NAME} room found for {project}. Run init first."
        )
    if room.resolve() != room or room.is_symlink():
        raise RuntimeError("Refusing a redirected room directory")
    if require_room:
        for path in (*room_paths(room).values(), room/"live-bindings.json", room/"data/.lock"):
            if path.is_symlink() or path.resolve() != path:
                raise RuntimeError("Refusing a redirected room path")
        room_config(room)
    return project, room


def project_identity(project: Path, name: str) -> str:
    path_hash = hashlib.sha256(str(project).encode("utf-8")).hexdigest()[:8]
    return f"{slugify(name)}-{path_hash}"


def port_is_free(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def choose_port(host: str, requested: str, project_id: str) -> int:
    if requested != "auto":
        try:
            port = int(requested)
        except ValueError as exc:
            raise RuntimeError("Port must be auto or an integer") from exc
        if not 1024 <= port <= 65535:
            raise RuntimeError("Port must be between 1024 and 65535")
        if not port_is_free(host, port):
            raise RuntimeError(f"Port is already in use: {host}:{port}")
        return port
    # Derive the first candidate from the project identity so rooms initialized
    # before either server starts do not all reserve the same nominal port.
    port_floor = 18787
    port_count = 30000
    start = port_floor + (int(hashlib.sha256(project_id.encode()).hexdigest()[:8], 16) % port_count)
    for offset in range(port_count):
        port = port_floor + ((start - port_floor + offset) % port_count)
        if port_is_free(host, port):
            return port
    raise RuntimeError("No free project port found in 18787-48786")


def room_paths(room: Path) -> dict[str, Path]:
    data = room / "data"
    return {
        "config": room / "config.json",
        "server": room / "server.py",
        "app": room / "app",
        "data": data,
        "session": data / "session.json",
        "messages": data / "messages.jsonl",
        "journal": data / "room-live.v1.jsonl",
        "tasks": data / "tasks.jsonl",
        "workspace": data / "workspace.md",
        "context": data / "context.json",
        "cursors": data / "cursors",
        "archives": data / "archives",
        "pid": room / "run" / "server.pid",
        "log": room / "logs" / "server.log",
    }


def emit(value: object, json_mode: bool, text: str | None = None) -> None:
    if json_mode:
        print(json.dumps(value, ensure_ascii=False, indent=2))
    elif text is not None:
        print(text)
    elif isinstance(value, str):
        print(value)
    else:
        print(json.dumps(value, ensure_ascii=False, indent=2))


def initialize_room(args: argparse.Namespace) -> dict:
    project, room = discover_project(args.project, require_room=False)
    if room.exists():
        raise RuntimeError(f"Refusing to overwrite existing room: {room}")
    if args.roster == 'antigravity' and args.enable_hermes:
        raise RuntimeError("This roster has no Hermes seat")
    agents = ["codex"]
    if args.roster != "antigravity":
        agents.append("hermes")
    agents.append("claude-code")
    if args.roster != "hermes":
        agents.append("antigravity")
    group = "五方" if len(agents) == 4 else "四方"
    name = args.name or project.name
    host = "127.0.0.1"
    project_id = project_identity(project, name)
    port = choose_port(host, args.port, project_id)
    expected = upgrade.runtime_hashes(TEMPLATE_ROOT)
    room.mkdir(mode=0o700)  # Only remove the directory we created if initialization fails.
    try:
        atomic_write_text(room/".gitignore", "*\n")
        (room/"app").mkdir(mode=0o700)
        for rel in upgrade.LIVE:
            shutil.copy2(TEMPLATE_ROOT/rel, room/rel)
        if upgrade.runtime_hashes(room) != expected:
            raise RuntimeError("Runtime template changed while creating this room")
        paths = room_paths(room)
        for directory in (
            paths["data"],
            paths["cursors"],
            paths["archives"],
            paths["pid"].parent,
            paths["log"].parent,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        config = {
            "schema_version": 1,
            "room_ui": "live",
            "runtime_version": upgrade.VERSION,
            "runtime_sha256": expected,
            "project_id": project_id,
            "project_root": str(project),
            "host": host,
            "port": port,
            "enable_hermes": bool(args.enable_hermes),
            "hermes_timeout": 45,
            "created_at": now_iso(),
        }
        session = {
            "project_id": project_id,
            "project_name": name,
            "room_name": name if group in name else f"{name} · {group}协作",
            "brand_label": "SIFANG / PROJECT ROOM",
            "phase": "本地协作控制面",
            "created_at": now_iso(),
            "participants": ["user", *agents],
            "display_names": {
                "user": args.user_name,
                "codex": "Codex",
                **({"hermes": "Hermes"} if "hermes" in agents else {}),
                **({"antigravity": "Antigravity"} if "antigravity" in agents else {}),
                "claude-code": "Claude Code",
                "system": "系统",
                "all": group,
            },
        }
        context = {
            "active_after_message_id": None,
            "active_after_timestamp": None,
            "task_after_event_id": None,
            "task_after_timestamp": None,
            "archive_index": None,
        }
        atomic_write_json(paths["config"], config)
        atomic_write_json(paths["session"], session)
        # Compute a fresh binding before any service starts. No prior project state is copied.
        bound = subprocess.run([sys.executable, "-I", "-B", "-c",
            "import sys,json,pathlib;sys.path.insert(0,sys.argv[1]);"
            "from room_live import binding;root=pathlib.Path(sys.argv[1]);"
            "print(json.dumps(dict(identity=binding(root),legacy={})))",str(room)],
            check=True, capture_output=True, text=True)
        atomic_write_json(room / "live-bindings.json", json.loads(bound.stdout))
        atomic_write_json(paths["context"], context)
        atomic_write_text(
            paths["workspace"],
            f"# {name} 当前状态\n\n{group}协作空间已创建，等待确认本项目分工。\n",
        )
        atomic_write_text(paths["messages"], "")
        atomic_write_text(paths["tasks"], "")
        for agent in agents:
            atomic_write_json(paths["cursors"] / f"{agent}.json", {"last_id": None})
        append_jsonl(
            paths["messages"],
            {
                "v": 1,
                "id": f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}-system",
                "timestamp": now_iso(),
                "project_id": project_id,
                "speaker": "system",
                "audience": "all",
                "kind": "room_created",
                "text": f"{name} 的独立{group}协作空间已创建。",
                "source": "fourchat-cli",
                "delivery": "recorded",
            },
        )
    except Exception:
        if room.exists():
            shutil.rmtree(room)
        raise
    return {
        "ok": True,
        "project_id": project_id,
        "project": str(project),
        "room": str(room),
        "url": f"http://{host}:{port}",
        "port": port,
    }


def room_config(room: Path) -> dict:
    config = read_json(room / "config.json")
    if str(config.get("project_root") or "") != str(room.parent.resolve()):
        raise RuntimeError("Room project_root does not match its current project path")
    if (config.get("host") != "127.0.0.1" or type(config.get("port")) is not int
            or not 1024 <= config["port"] <= 65535 or not config.get("project_id")
            or config["project_id"] != read_json(room / "data/session.json").get("project_id")):
        raise RuntimeError("Room host, port or project identity is invalid")
    return config


def room_url(config: dict) -> str:
    return f"http://{config.get('host', '127.0.0.1')}:{int(config['port'])}"


def http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    timeout: float = 3.0,
) -> tuple[int, dict]:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    token = os.environ.get("FOURCHAT_BRIDGE_TOKEN", "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        # Rooms are loopback-only by default. Explicitly bypass system proxy or
        # PAC settings so health checks cannot be routed away from localhost.
        with LOCAL_HTTP_OPENER.open(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
            return response.status, body if isinstance(body, dict) else {}
    except urllib.error.HTTPError as exc:
        body = json.loads(exc.read().decode("utf-8") or "{}")
        return exc.code, body if isinstance(body, dict) else {}


def probe_health(room: Path, config: dict, timeout: float = 1.0) -> dict | None:
    try:
        status, health = http_json(
            f"{room_url(config)}/api/health",
            timeout=timeout,
        )
    except (OSError, urllib.error.URLError, json.JSONDecodeError):
        return None
    if status != 200:
        return None
    if health.get("project_id") != config.get("project_id"):
        raise RuntimeError(
            f"Port {config['port']} belongs to another service or project"
        )
    if Path(str(health.get("room_root") or "")).resolve() != room.resolve():
        raise RuntimeError("Health response room_root does not match this project")
    return health


def server_command(room: Path, config: dict) -> list[str]:
    command = [
        sys.executable, "-E", "-s", "-B",
        str(room / "server.py"),
        "--host",
        str(config.get("host") or "127.0.0.1"),
        "--port",
        str(config["port"]),
    ]
    if config.get("enable_hermes"):
        command.append("--enable-hermes")
    return command


def start_room(args: argparse.Namespace) -> dict:
    _, room = discover_project(args.project)
    config = room_config(room)
    paths = room_paths(room)
    health = probe_health(room, config)
    if health:
        return {"ok": True, "already_running": True, "health": health, "url": room_url(config)}
    if not port_is_free(str(config.get("host") or "127.0.0.1"), int(config["port"])):
        raise RuntimeError(f"Port {config['port']} is occupied by an unknown process")
    paths["pid"].parent.mkdir(parents=True, exist_ok=True)
    paths["log"].parent.mkdir(parents=True, exist_ok=True)
    command = server_command(room, config)
    # A partially reachable new server may already be processing a request.
    def records():
        return tuple(sha256_file(room/'data'/item) if (room/'data'/item).exists() else None
                     for item in ('messages.jsonl','room-live.v1.jsonl','tasks.jsonl'))
    starting=records()
    log_handle = paths["log"].open("ab")
    try:
        process = subprocess.Popen(
            command,
            cwd=room,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    finally:
        log_handle.close()
    args.launched=process
    atomic_write_text(paths["pid"], f"{process.pid}\n")
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        health = probe_health(room, config)
        if health:
            if process.pid!=health.get('pid'):
                raise RuntimeError('启动进程和服务不一致，未停止其他进程')
            return {"ok": True, "health": health, "url": room_url(config)}
        if process.poll() is not None:
            break
        time.sleep(0.15)
    if process.poll() is None:
        with room_lock(room):
            if records()!=starting:
                (room/'.context-paused').mkdir(mode=0o700,exist_ok=True)
                raise RuntimeError('健康检查超时且记录已变，保留本进程并暂停引用，请核对本群')
            process.terminate()
            process.wait(timeout=5)
    raise RuntimeError(f"Room failed to start; inspect {paths['log']}")


def stop_room(args: argparse.Namespace) -> dict:
    _, room = discover_project(args.project)
    config = room_config(room)
    paths = room_paths(room)
    health = probe_health(room, config)
    if not health:
        if not port_is_free(config['host'],int(config['port'])):
            raise RuntimeError('健康检查失败且端口仍占用，未删除进程登记')
        paths["pid"].unlink(missing_ok=True)
        return {"ok": True, "already_stopped": True}
    pid = int(health["pid"])
    if not paths["pid"].is_file() or int(paths["pid"].read_text(encoding="utf-8").strip()) != pid:
        raise RuntimeError("Room PID file missing or inconsistent. Refusing to stop.")
    if pid<=1:raise RuntimeError('服务进程号异常')
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        if probe_health(room, config) is None and port_is_free(config["host"],int(config["port"])):
            paths["pid"].unlink(missing_ok=True)
            return {"ok": True, "stopped_pid": pid}
        time.sleep(0.15)
    raise RuntimeError(f"Server PID {pid} did not stop")


def status_room(args: argparse.Namespace) -> dict:
    _, room = discover_project(args.project)
    config = room_config(room)
    health = probe_health(room, config)
    return {
        "ok": bool(health),
        "running": bool(health),
        "project_id": config.get("project_id"),
        "room": str(room),
        "url": room_url(config),
        "health": health,
    }


def ensure_context(args: argparse.Namespace) -> dict:
    """Start/restart one room, or prepare its offline runtime for an external manager."""
    project, room = discover_project(args.project)
    config = room_config(room)
    if config.get('host') != '127.0.0.1' or room.resolve() != room:
        raise RuntimeError('只支持本机原项目目录，未更改服务')
    for rel in ('data/.lock','data/session.json','data/context.json','data/messages.jsonl',
                'data/tasks.jsonl','data/room-live.v1.jsonl','run/server.pid','logs/server.log'):
        upgrade.safe(room, rel)
    prepare = args.command == 'prepare-context'
    dry = prepare and args.dry_run
    health = probe_health(room,config)
    if health and args.command == 'start':
        if health.get('runtime_version') != upgrade.VERSION or upgrade.plan(room, TEMPLATE_ROOT):
            raise RuntimeError('已在运行的群需要更新，请先使用 prepare-context --dry-run 核对，再用 restart 更新')
        verify_live(args)
        return dict(ok=True,already_running=True,health=health,url=room_url(config))
    if not health and not port_is_free(config['host'],int(config['port'])):
        raise RuntimeError('原服务未确认或端口被占用，未停止进程')
    if prepare and health and not dry:
        raise RuntimeError('请先由原管理器停止此群，再离线准备')
    changes=upgrade.plan(room,TEMPLATE_ROOT)
    if dry:
        return dict(ok=True, dry_run=True, running=bool(health), files=sorted(changes))
    # Check before stop, then exclude any intervening send or reply under the shared writer lock.
    def stamp():
        return tuple(sha256_file(room/n) if (room/n).is_file() else None
                     for n in ('data/messages.jsonl','data/room-live.v1.jsonl','data/context.json',
                               'config.json','data/session.json','live-bindings.json','.gitignore',*upgrade.LIVE))
    before=stamp()
    if health:
        pid=room_paths(room)['pid']
        if not pid.is_file() or int(pid.read_text().strip())!=health.get('pid'):
            raise RuntimeError('进程登记不一致，请使用原管理器')
        if (room/'room_live.py').exists():
            report=verify_live(args)
            if report['live_pending']:
                raise RuntimeError('仍有独立咨询进行中，未停止或更新')
        if config.get('enable_hermes') and health.get("runtime_version") != upgrade.VERSION:
            # The classic client did not correlate calls. Webhooks and live replies use the
            # same source label and can never prove that a direct invocation finished.
            if any(m.get('delivery')=='calling' for m in read_jsonl(room_paths(room)['messages'])):
                raise RuntimeError('直连记录无关联编号，请核实无在途调用后按原管理方式停妥再 start')
        if (config.get('antigravity_auto') or {}).get('enabled'):
            raise RuntimeError('专属自动通道须由原管理器确认在途任务并离线 prepare-context')
    root=None
    was_stopped=False
    launched_pid=None
    pause=room/'.context-paused'
    if pause.is_symlink() or (pause.exists() and not pause.is_dir()):
        raise RuntimeError('暂停标记异常，未自动解除')
    paused=pause.is_dir()
    start_args = argparse.Namespace(project=str(project),foreground=getattr(args,'foreground',False))
    try:
        with room_lock(room):
            check_classic_idle(room)
            if before!=stamp() or changes!=upgrade.plan(room,TEMPLATE_ROOT):
                raise RuntimeError('切换前程序或记录已变，未改动，请重新核对')
            if changes:
                root=upgrade.backup(room,changes)
            if health:
                stop_room(args)
                was_stopped=True
            elif not port_is_free(config['host'],int(config['port'])):
                raise RuntimeError('服务已启动，请重新核对')
            if changes:
                upgrade.apply(room,changes,root)
        if prepare:
            result=dict(ok=True, prepared=True, project_id=config['project_id'])
        else:
            result=start_room(start_args)
            if not result.get('already_running'):
                launched_pid=result['health']['pid']
            info=verify_live(args)
            if info['runtime_version'] != upgrade.VERSION:
                raise RuntimeError('服务版本不符')
            if not info['context_supported'] or info['context_paused']!=paused:
                raise RuntimeError('未检测到预期的群聊上下文状态')
            result.update(context_default=info['context_default'],context_paused=paused)
            if root: upgrade.check_prefix(room,root)
        result['context_updated']=sorted(changes)
        if root:result['context_backup']=str(root)
        if start_args.foreground and launched_pid:
            # Verify first. The recorded PID stays the actual server's, not this supervising CLI's.
            proc=start_args.launched
            def forward(sig,frame):
                if proc.poll() is None:proc.send_signal(sig)
            signal.signal(signal.SIGTERM,forward)
            signal.signal(signal.SIGINT,forward)
            result['returncode']=proc.wait()
        return result
    except Exception as error:
        if not launched_pid and hasattr(start_args,'launched'):
            launched_pid=start_args.launched.pid
        if launched_pid and not root and not prepare:
            current=probe_health(room,room_config(room))
            if current and current.get('pid')==launched_pid:
                pause.mkdir(mode=0o700,exist_ok=True)
                raise RuntimeError('原程序功能验收失败，保留进程和记录，已设置暂停标记，请核实') from error
        if root and not prepare:
            # Restore only our launch, under the writer lock and only if nothing new was recorded.
            with room_lock(room):
                current=probe_health(room,room_config(room))
                if current and (not launched_pid or current.get('pid')!=launched_pid):
                    raise RuntimeError('出现其他进程，未触动。核对备份 '+str(root)) from error
                upgrade.check_prefix(room,root)
                logs=json.loads((root/'upgrade.json').read_bytes())['history']
                if any(((room/'data'/n).stat().st_size if (room/'data'/n).exists() else 0)!=h['length']
                       for n,h in logs.items()):
                    pause.mkdir(mode=0o700,exist_ok=True)
                    raise RuntimeError('验收失败且已有新记录，保留兼容后端及全部记录，暂停新引用。备份 '+str(root)) from error
                if current:
                    stop_room(args)
                if not port_is_free(config['host'],int(config['port'])):
                    raise RuntimeError('端口未释放，请核对原群。备份 '+str(root)) from error
                upgrade.restore(room,root)
            if was_stopped:start_room(argparse.Namespace(project=str(project),foreground=False))
        raise


def verify_live(args: argparse.Namespace) -> dict:
    """Read-only live UI check for both managed and standalone project rooms."""
    project, room = discover_project(args.project)
    config = room_config(room)
    paths = room_paths(room)
    session = read_json(paths["session"])
    if config.get("host") != "127.0.0.1" or room.resolve() != room:
        raise RuntimeError("Expected a project-local room on 127.0.0.1")
    port = int(config["port"])
    project_id = config.get("project_id")
    if not project_id or session.get("project_id") != project_id:
        raise RuntimeError("Project and session identity disagree")

    def get(path: str) -> str:
        # No proxies or redirects. Never print or persist the live snapshot or tokens.
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=6)
        headers = {}
        token = os.environ.get("FOURCHAT_BRIDGE_TOKEN")
        if token and path.startswith("/api/"):
            headers["Authorization"] = f"Bearer {token}"
        try:
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f"{path} returned HTTP {response.status}")
            return response.read().decode("utf-8")
        finally:
            conn.close()

    health = json.loads(get("/api/health"))
    pid = int(paths["pid"].read_text().strip())
    expected = dict(project_id=project_id, room_root=str(room), host=config["host"], port=port, pid=pid)
    if not isinstance(health, dict) or not health.get("ok") or pid <= 0 or any(
        health.get(k) != v for k, v in expected.items()
    ):
        raise RuntimeError("Room health, process and project identity disagree")
    live = json.loads(get("/api/live"))
    pins = read_json(room / "live-bindings.json").get("identity")
    if not isinstance(pins, dict) or not isinstance(live, dict) or not pins.get("room_id"):
        raise RuntimeError("Missing live room registration or snapshot")
    identity = dict(project_id=project_id, project_root=str(project), room_id=pins["room_id"],
                    room_name=session.get("room_name"), host=config["host"], port=port)
    if any(pins.get(k) != v or live.get(k) != v for k, v in identity.items()):
        raise RuntimeError("Live room registration does not match this project")
    participants = session.get("participants", [])
    seats = live.get("seats")
    if not (isinstance(participants, list) and isinstance(seats, list) and seats
            and all(isinstance(s, str) for s in participants + seats)
            and sorted(participants) == sorted(["user", "codex", *seats])
            and len(set(participants)) == len(participants)):
        raise RuntimeError("Live seats do not match this room's roster")
    if not live.get("token") or live.get("accepting") is not True or not all(
        isinstance(live.get(k), list) for k in ("messages", "requests")
    ):
        raise RuntimeError("Live snapshot is incomplete or the room is stopping")
    page = get("/")
    if not re.search(r"""<script\b[^>]*\bsrc=["']/live\.js(?:\?[^"']*)?["']""", page, re.I):
        raise RuntimeError("The default homepage does not load the live UI")
    navigation = ["项目群聊", "找回窗口", "原话影子", "双窗接手"]
    script = get("/live.js")
    if not all(label in script for label in navigation):
        raise RuntimeError("Live UI navigation is incomplete")
    pending = 0
    for request in live["requests"]:
        jobs = request.get("jobs") if isinstance(request, dict) else None
        if not isinstance(jobs, dict):
            raise RuntimeError("Invalid consultation request in live snapshot")
        for job in jobs.values():
            if not isinstance(job, dict) or not isinstance(job.get("status"), str):
                raise RuntimeError("Missing consultation status in live snapshot")
            pending += job["status"] in {"queued", "running"}
    context_supported = (isinstance(live.get('context_offer'),list) and 'let attachChat=true' in script and
                       'fields.context_ids=' in script and 'id="attachChat"' in script and '附本群上下文' in script)
    default_context=context_supported and not live.get('context_paused')
    if getattr(args,'require_context',False) and not default_context:
        raise RuntimeError('当前服务不带默认项目群聊上下文，请在原群按更新流程重启')
    version = health.get('runtime_version')
    if version != live.get('runtime_version') or version != config.get('runtime_version'):
        raise RuntimeError("Live service and room runtime version disagree")
    if version and upgrade.plan(room, TEMPLATE_ROOT):
        raise RuntimeError("Room runtime upgrade required")
    return dict(ok=True, runtime_version=version, context_supported=context_supported, context_paused=bool(live.get('context_paused')), context_default=default_context, context_count=len(live.get('context_offer') or []), ui="live", url=room_url(config) + "/", pid=pid, **identity,
                participants=participants, active_messages=len(live["messages"]),
                live_pending=pending, navigation=navigation)


def resume_context(args: argparse.Namespace) -> dict:
    # Repair and restart with the marker in place. Re-enable only on the same verified process.
    project,room=discover_project(args.project)
    flag=room/'.context-paused'
    def stamp():
        if not flag.is_dir() or flag.is_symlink() or flag.resolve()!=flag:
            raise RuntimeError('暂停标记缺失或异常，未恢复')
        return (flag.stat().st_ino,tuple(sha256_file(room/n) if (room/n).is_file() else None
                for n in ('config.json','live-bindings.json','run/server.pid','data/session.json',
                          'data/context.json','data/messages.jsonl','data/room-live.v1.jsonl',
                          'room_live.py','app/index.html','app/live.js')))
    initial=stamp()
    before=verify_live(args)
    if not (before['context_supported'] and before['context_paused'] and not before['live_pending']):
        raise RuntimeError('只在原群通过带暂停标记的检查且无在途咨询时恢复')
    # Both HTTP snapshots need the writer lock, so keep the pause in effect throughout them.
    # Only the final commit removes it. A failed check never creates a dispatch window.
    final=verify_live(args)
    if (not final['context_supported'] or not final['context_paused'] or final['live_pending']
            or final['pid']!=before['pid'] or final['room_id']!=before['room_id']):
        raise RuntimeError('恢复检查不一致，仍暂停引用')
    result=dict(ok=True,resumed=True,pid=final['pid'],room_id=final['room_id'],
                note='已解除暂停，请独立执行 verify-live --require-context 并检查页面')
    with room_lock(room):
        state=probe_health(room,room_config(room))
        if not state or state['pid']!=final['pid'] or stamp()!=initial:
            raise RuntimeError('房间进程、记录或配置已变化，未解除暂停')
        flag.rmdir()
    return result


def send_message(args: argparse.Namespace) -> dict:
    _, room = discover_project(args.project)
    config = room_config(room)
    speaker = args.speaker
    participants = read_json(room_paths(room)["session"]).get("participants", [])
    if speaker not in AGENTS or speaker not in participants:
        raise RuntimeError("Use an explicit agent seat registered in this room")
    health = probe_health(room, config)
    if not health or health.get("runtime_version") != upgrade.VERSION:
        raise RuntimeError("Start or restart this project's V6 room before sending")
    status, result = http_json(
        f"{room_url(config)}/api/messages",
        method="POST",
        payload={
            "project_id": config["project_id"],
            "speaker": speaker,
            "audience": args.to,
            "kind": args.kind,
            "text": args.text,
        },
        timeout=8.0,
    )
    if status not in {200, 202}:
        raise RuntimeError(result.get("error") or f"HTTP {status}")
    return {"ok": True, "status": status, **result}


def apply_cutoff(items: list[dict], cutoff_id: object, cutoff_time: object) -> list[dict]:
    cutoff_id_text = str(cutoff_id or "")
    if cutoff_id_text:
        for index, item in enumerate(items):
            if str(item.get("id") or "") == cutoff_id_text:
                return items[index + 1 :]
    cutoff_time_text = str(cutoff_time or "")
    if cutoff_time_text:
        return [
            item
            for item in items
            if str(item.get("timestamp") or "") > cutoff_time_text
        ]
    return items


def visible_messages(room: Path) -> list[dict]:
    paths = room_paths(room)
    context = read_json(paths["context"])
    return apply_cutoff(
        read_jsonl(paths["messages"]),
        context.get("active_after_message_id"),
        context.get("active_after_timestamp"),
    )


def inbox_messages(args: argparse.Namespace) -> dict:
    _, room = discover_project(args.project)
    paths = room_paths(room)
    if args.agent not in AGENTS or args.agent not in read_json(paths["session"])["participants"]:
        raise RuntimeError("Agent not seated in this room")
    with room_lock(room):
        return read_inbox_page(args, room, paths)


def read_inbox_page(args, room, paths):
    cursor_path = upgrade.safe(room, f"data/cursors/{args.agent}.json")
    cursor = read_json(cursor_path, {"last_id": None})
    live = read_json(paths["config"]).get("room_ui") == "live"
    incoming = [
        item
        for item in visible_messages(room)
        if item.get("speaker") != args.agent
        and item.get("audience") in {"all", args.agent}
        and (not live or not item.get("room_live") or args.agent == "codex" or item.get("main_seat") == args.agent)
    ]
    items = incoming
    after = args.after or cursor.get("last_id")
    if after:
        for index, item in enumerate(items):
            if item.get("id") == after:
                items = items[index + 1 :]
                break
    limit = min(max(args.limit, 1), 200)
    remaining = max(0, len(items) - limit)
    items = items[:limit]
    if args.ack and args.ack_through:
        raise RuntimeError("Use either --ack or --ack-through")
    acknowledge_id = args.ack_through or (items[-1].get("id") if args.ack and items else None)
    if acknowledge_id:
        ids = [str(item.get("id") or "") for item in incoming]
        if str(acknowledge_id) not in {str(item.get("id")) for item in items}:
            raise RuntimeError("Only acknowledge a message in the current page")
        current_id = str(cursor.get("last_id") or "")
        if current_id in ids and ids.index(str(acknowledge_id)) < ids.index(current_id):
            raise RuntimeError("Refusing to move the inbox cursor backwards")
        if args.after and args.after != current_id:
            raise RuntimeError("Cannot skip unread messages with --after while acknowledging")
        atomic_write_json(cursor_path, {"last_id": acknowledge_id, "acknowledged_at": now_iso()})
    return {
        "ok": True,
        "agent": args.agent,
        "count": len(items),
        "messages": items,
        "remaining": remaining,
        "next_after": items[-1]["id"] if items and remaining else None,
        "acknowledged": bool(acknowledge_id),
        "acknowledged_through": acknowledge_id,
    }


def visible_task_events(room: Path) -> list[dict]:
    paths = room_paths(room)
    context = read_json(paths["context"])
    return apply_cutoff(
        read_jsonl(paths["tasks"]),
        context.get("task_after_event_id"),
        context.get("task_after_timestamp"),
    )


def materialize_tasks(events: list[dict]) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for event in events:
        task_id = str(event.get("task_id") or "")
        if task_id:
            latest[task_id] = event
    return latest


def task_add(args: argparse.Namespace) -> dict:
    _, room = discover_project(args.project)
    paths = room_paths(room)
    task_id = args.task_id or f"task-{uuid.uuid4().hex[:10]}"
    event = {
        "v": 1,
        "id": f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}-task",
        "timestamp": now_iso(),
        "event": "upsert",
        "task_id": task_id,
        "title": args.title,
        "status": args.status,
        "owner": args.owner,
        "note": args.note or "",
    }
    with room_lock(room):
        append_jsonl(paths["tasks"], event)
    return {"ok": True, "task": event}


def task_list(args: argparse.Namespace) -> dict:
    _, room = discover_project(args.project)
    tasks = list(materialize_tasks(visible_task_events(room)).values())
    if not args.all:
        tasks = [item for item in tasks if item.get("status") in OPEN_STATUSES]
    tasks.sort(key=lambda item: (str(item.get("status")), str(item.get("timestamp"))))
    return {"ok": True, "count": len(tasks), "tasks": tasks}


def task_update(args: argparse.Namespace) -> dict:
    _, room = discover_project(args.project)
    paths = room_paths(room)
    with room_lock(room):
        tasks = materialize_tasks(visible_task_events(room))
        current = tasks.get(args.task_id)
        if not current:
            raise RuntimeError(f"Unknown active task: {args.task_id}")
        event = {
            **current,
            "id": f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}-task",
            "timestamp": now_iso(),
            "event": "upsert",
            "status": args.status or current.get("status"),
            "owner": args.owner or current.get("owner"),
            "note": args.note if args.note is not None else current.get("note", ""),
        }
        append_jsonl(paths["tasks"], event)
    return {"ok": True, "task": event}


def state_command(args: argparse.Namespace) -> dict:
    _, room = discover_project(args.project)
    path = room_paths(room)["workspace"]
    if args.file and args.text is not None:
        raise RuntimeError("Use either --file or --text")
    with room_lock(room):
        if args.file:
            value = Path(args.file).expanduser().read_text(encoding="utf-8")
            atomic_write_text(path, value if value.endswith("\n") else value + "\n")
        elif args.text is not None:
            atomic_write_text(path, args.text if args.text.endswith("\n") else args.text + "\n")
    return {"ok": True, "path": str(path), "state": path.read_text(encoding="utf-8")}


def snapshot_bytes(path: Path, label: str) -> tuple[bytes, list[dict]]:
    raw = path.read_bytes() if path.exists() else b""
    return raw, read_jsonl_bytes(raw, label)


def encode_jsonl(items: list[dict]) -> bytes:
    if not items:
        return b""
    text = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items)
    return text.encode("utf-8")


def archive_consultations(paths, messages):
    """Replay the active journal under the same lock as the room's writers."""
    active_ids = {m["id"] for m in messages}
    events = [e for e in read_jsonl(paths["journal"]) if e["id"] in active_ids]
    pending = {(m["id"], seat) for m in messages if m.get("room_live") and m["speaker"] == "user"
               for seat in m.get("seats", [])}
    for e in events:
        key = (e["id"], e.get("seat"))
        if e["event"] in ("retry", "running"):
            pending.add(key)
        elif e["event"] in ("late", "error"):
            pending.discard(key)
        elif e["event"] == "close":
            pending = {k for k in pending if k[0] != e["id"]}
    for m in messages:
        if m.get("room_live") and m.get("delivery") == "replied":
            pending.discard((m["in_reply_to"], m["speaker"]))
    if pending:
        raise RuntimeError("仍有咨询进行中或结果未确认，请等候回复或在本群明确关闭后再归档")
    return events


def archive_room(args: argparse.Namespace) -> dict:
    _, room = discover_project(args.project)
    paths = room_paths(room)
    archive_id = (
        f"{compact_stamp()}-{slugify(args.label or 'context')}-{uuid.uuid4().hex[:6]}"
    )
    final_dir = paths["archives"] / archive_id
    temp_dir = paths["archives"] / f".{archive_id}.tmp"
    if final_dir.exists() or temp_dir.exists():
        raise RuntimeError(f"Archive already exists: {archive_id}")
    with room_lock(room):
        check_classic_idle(room)
        # Validate the append-only logs, but archive only the current active
        # epoch so repeated rotations do not duplicate every older archive.
        snapshot_bytes(paths["messages"], "messages")
        snapshot_bytes(paths["tasks"], "tasks")
        messages = visible_messages(room)
        config = room_config(room)
        if (config.get("enable_hermes") and config.get("runtime_version") != upgrade.VERSION
                and any(m.get("delivery") == "calling" for m in messages)
                and not port_is_free(config["host"], config["port"])):
            raise RuntimeError("旧群直连状态未确认，请先核对并停妥原服务")
        consultations = archive_consultations(paths, messages)
        journal_raw = encode_jsonl(consultations)
        task_items = visible_task_events(room)
        message_raw = encode_jsonl(messages)
        task_raw = encode_jsonl(task_items)
        current_tasks = materialize_tasks(task_items)
        temp_dir.mkdir(parents=True)
        try:
            with gzip.open(temp_dir / "messages.jsonl.gz", "wb", compresslevel=9) as handle:
                handle.write(message_raw)
            with gzip.open(temp_dir / "tasks.jsonl.gz", "wb", compresslevel=9) as handle:
                handle.write(task_raw)
            with gzip.open(temp_dir / "room-live.v1.jsonl.gz", "wb", compresslevel=9) as handle:
                handle.write(journal_raw)
            for source_name in ("session", "context", "workspace", "config"):
                source = paths[source_name]
                if source.exists():
                    shutil.copy2(source, temp_dir / source.name)
            cursor_copy = temp_dir / "cursors"
            shutil.copytree(paths["cursors"], cursor_copy)
            last_message = messages[-1] if messages else {}
            last_task = task_items[-1] if task_items else {}
            manifest = {
                "schema_version": 1,
                "archive_id": archive_id,
                "label": args.label,
                "created_at": now_iso(),
                "project_id": room_config(room).get("project_id"),
                "message_count": len(messages),
                "message_first_id": messages[0].get("id") if messages else None,
                "message_last_id": last_message.get("id"),
                "message_last_timestamp": last_message.get("timestamp"),
                "messages_raw_sha256": sha256_bytes(message_raw),
                "consultation_event_count": len(consultations),
                "journal_raw_sha256": sha256_bytes(journal_raw),
                "task_event_count": len(task_items),
                "task_last_event_id": last_task.get("id"),
                "task_last_timestamp": last_task.get("timestamp"),
                "tasks_raw_sha256": sha256_bytes(task_raw),
                "carry": args.carry,
                "scope": "active_context_only",
                "live_messages_untouched": True,
                "live_tasks_untouched": True,
                "runtime_sha256": {k: sha256_file(room/k) for k in upgrade.LIVE if (room/k).is_file()},
            }
            atomic_write_json(temp_dir / "MANIFEST.json", manifest)
            checksum_lines: list[str] = []
            for file_path in sorted(path for path in temp_dir.rglob("*") if path.is_file()):
                relative = file_path.relative_to(temp_dir)
                checksum_lines.append(f"{sha256_file(file_path)}  {relative}")
            atomic_write_text(
                temp_dir / "SHA256SUMS",
                "\n".join(checksum_lines) + "\n",
            )
            for line in checksum_lines:
                expected, relative = line.split("  ", 1)
                if sha256_file(temp_dir / relative) != expected:
                    raise RuntimeError(f"Checksum failed: {relative}")
            os.replace(temp_dir, final_dir)
        except Exception:
            if temp_dir.exists():
                shutil.rmtree(temp_dir)
            raise
        context = read_json(paths["context"])
        if last_message:
            context["active_after_message_id"] = last_message.get("id")
            context["active_after_timestamp"] = last_message.get("timestamp")
        if last_task:
            context["task_after_event_id"] = last_task.get("id")
            context["task_after_timestamp"] = last_task.get("timestamp")
        context["archive_index"] = str(final_dir)
        context["archived_at"] = now_iso()
        atomic_write_json(paths["context"], context)
        if not args.keep_state:
            atomic_write_text(
                paths["workspace"],
                "# 当前工作区\n\n旧上下文已归档；从这里记录本项目的新状态。\n",
            )
        if args.carry == "open":
            for task in current_tasks.values():
                if task.get("status") not in OPEN_STATUSES:
                    continue
                append_jsonl(
                    paths["tasks"],
                    {
                        **task,
                        "id": f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}-task",
                        "timestamp": now_iso(),
                        "event": "carry",
                        "carried_from": archive_id,
                    },
                )
        append_jsonl(
            paths["messages"],
            {
                "v": 1,
                "id": f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}-system",
                "timestamp": now_iso(),
                "project_id": room_config(room).get("project_id"),
                "speaker": "system",
                "audience": "all",
                "kind": "archive_notice",
                "text": f"旧上下文已归档到 {archive_id}；新消息从此处开始。",
                "source": "fourchat-cli",
                "delivery": "recorded",
            },
        )
    return {
        "ok": True,
        "archive_id": archive_id,
        "archive": str(final_dir),
        "message_count": len(messages),
        "task_event_count": len(task_items),
        "carry": args.carry,
    }


def list_archives(args: argparse.Namespace) -> dict:
    _, room = discover_project(args.project)
    archives: list[dict] = []
    for directory in sorted(room_paths(room)["archives"].iterdir(), reverse=True):
        if directory.name.startswith(".") or not directory.is_dir():
            continue
        manifest_path = directory / "MANIFEST.json"
        if manifest_path.exists():
            archives.append(read_json(manifest_path))
    return {"ok": True, "count": len(archives), "archives": archives}


def search_archives(args: argparse.Namespace) -> dict:
    _, room = discover_project(args.project)
    query = args.query.casefold()
    matches: list[dict] = []
    for directory in sorted(room_paths(room)["archives"].iterdir(), reverse=True):
        if directory.name.startswith(".") or not directory.is_dir():
            continue
        if args.archive and directory.name != args.archive:
            continue
        candidates: list[tuple[str, bytes]] = []
        for name in ("MANIFEST.json", "workspace.md", "session.json", "context.json"):
            path = directory / name
            if path.exists():
                candidates.append((name, path.read_bytes()))
        for name in ("messages.jsonl.gz", "tasks.jsonl.gz", "room-live.v1.jsonl.gz"):
            path = directory / name
            if path.exists():
                with gzip.open(path, "rb") as handle:
                    candidates.append((name, handle.read()))
        for name, raw in candidates:
            text = raw.decode("utf-8", errors="replace")
            for line_number, line in enumerate(text.splitlines(), start=1):
                if query in line.casefold():
                    matches.append(
                        {
                            "archive_id": directory.name,
                            "file": name,
                            "line": line_number,
                            "text": line[:1200],
                        }
                    )
                    if len(matches) >= args.limit:
                        return {"ok": True, "count": len(matches), "matches": matches}
    return {"ok": True, "count": len(matches), "matches": matches}


def common_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--project", help="Project path or .four-party-chat path")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    return parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    common = common_parser()

    init = sub.add_parser("init", parents=[common], help="Create an isolated room")
    init.add_argument("--name", help="Project display name")
    init.add_argument("--user-name", default="用户")
    init.add_argument("--port", default="auto")
    init.add_argument("--enable-hermes", action="store_true")
    init.add_argument("--roster", choices=("hermes", "antigravity", "both"), default="hermes",
                      help="Seats joining the user, Codex and Claude Code")

    start = sub.add_parser("start", parents=[common], help="Start the room")
    start.add_argument("--foreground", action="store_true")

    sub.add_parser("stop", parents=[common], help="Stop only this project's room")
    sub.add_parser("restart", parents=[common], help="Upgrade the selected room in place and restart")
    prepare=sub.add_parser("prepare-context", parents=[common], help="Prepare a stopped managed room without starting it")
    prepare.add_argument("--dry-run",action="store_true",help="Read-only plan, also works on running rooms")
    sub.add_parser("resume-context", parents=[common], help="Resume a repaired room only after its paused restart and checks")
    verify=sub.add_parser("verify-live", parents=[common], help="Check running room and homepage without posting")
    verify.add_argument("--require-context",action="store_true",help="Require default project-context support")
    sub.add_parser("status", parents=[common], help="Show health and URL")
    sub.add_parser("url", parents=[common], help="Print the room URL")

    send = sub.add_parser("send", parents=[common], help="Queue or record a message")
    send.add_argument("--speaker", choices=AGENTS, required=True)
    send.add_argument("--to", choices=("all", *AGENTS, "user"), default="all")
    send.add_argument("--kind", default="message")
    send.add_argument("--text", required=True)

    inbox = sub.add_parser("inbox", parents=[common], help="Read a seat inbox")
    inbox.add_argument("--agent", choices=AGENTS, required=True)
    inbox.add_argument("--after")
    inbox.add_argument("--limit", type=int, default=50)
    inbox.add_argument("--ack", action="store_true")
    inbox.add_argument("--ack-through", metavar="MESSAGE_ID")

    task_add_parser = sub.add_parser("task-add", parents=[common])
    task_add_parser.add_argument("--title", required=True)
    task_add_parser.add_argument("--task-id")
    task_add_parser.add_argument("--owner", choices=("root", *AGENTS), default="codex")
    task_add_parser.add_argument("--status", choices=("todo", "doing", "blocked"), default="todo")
    task_add_parser.add_argument("--note")

    task_list_parser = sub.add_parser("task-list", parents=[common])
    task_list_parser.add_argument("--all", action="store_true")

    task_update_parser = sub.add_parser("task-update", parents=[common])
    task_update_parser.add_argument("task_id")
    task_update_parser.add_argument("--status", choices=("todo", "doing", "blocked", "done", "cancelled"))
    task_update_parser.add_argument("--owner", choices=("root", *AGENTS))
    task_update_parser.add_argument("--note")

    state_parser = sub.add_parser("state", parents=[common])
    state_parser.add_argument("--text")
    state_parser.add_argument("--file")

    archive_parser = sub.add_parser("archive", parents=[common])
    archive_parser.add_argument("--label", default="context")
    archive_parser.add_argument("--carry", choices=("open", "none"), default="open")
    archive_parser.add_argument("--keep-state", action="store_true")

    sub.add_parser("archives", parents=[common])

    search_parser = sub.add_parser("search", parents=[common])
    search_parser.add_argument("query")
    search_parser.add_argument("--archive")
    search_parser.add_argument("--limit", type=int, default=100)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.command == "init":
            result = initialize_room(args)
        elif args.command in {"start","restart","prepare-context"}:
            result = ensure_context(args)
        elif args.command == "stop":
            result = stop_room(args)
        elif args.command == "status":
            result = status_room(args)
        elif args.command == "resume-context":
            result = resume_context(args)
        elif args.command == "verify-live":
            result = verify_live(args)
        elif args.command == "url":
            _, room = discover_project(args.project)
            result = {"ok": True, "url": room_url(room_config(room))}
        elif args.command == "send":
            result = send_message(args)
        elif args.command == "inbox":
            result = inbox_messages(args)
        elif args.command == "task-add":
            result = task_add(args)
        elif args.command == "task-list":
            result = task_list(args)
        elif args.command == "task-update":
            result = task_update(args)
        elif args.command == "state":
            result = state_command(args)
        elif args.command == "archive":
            result = archive_room(args)
        elif args.command == "archives":
            result = list_archives(args)
        elif args.command == "search":
            result = search_archives(args)
        else:
            raise RuntimeError(f"Unsupported command: {args.command}")
        if args.json:
            emit(result, True)
        elif args.command == "inbox":
            if not result["messages"]:
                print("No pending messages.")
            else:
                for item in result["messages"]:
                    print(
                        f"{item.get('timestamp')}  {item.get('speaker')} -> "
                        f"{item.get('audience')}  {item.get('id')}\n{item.get('text')}\n"
                    )
                if result["remaining"]:
                    print(f'{result["remaining"]} more. Next page: --after {result["next_after"]}')
        elif args.command == "task-list":
            if not result["tasks"]:
                print("No active tasks.")
            else:
                for item in result["tasks"]:
                    print(
                        f"{item.get('task_id')}  {item.get('status')}  "
                        f"{item.get('owner')}  {item.get('title')}"
                    )
        elif args.command == "search":
            if not result["matches"]:
                print("No archive matches.")
            else:
                for item in result["matches"]:
                    print(
                        f"{item['archive_id']}/{item['file']}:{item['line']}:"
                        f"{item['text']}"
                    )
        else:
            emit(result, False)
        if getattr(args,'foreground',False) and 'returncode' in result:
            code=result['returncode']
            if code not in (0,-signal.SIGTERM):
                return code if code>0 else 128-code
        return 0
    except (RuntimeError, OSError, ValueError, KeyError, SyntaxError, StopIteration, urllib.error.URLError, http.client.HTTPException) as exc:
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"fourchat: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

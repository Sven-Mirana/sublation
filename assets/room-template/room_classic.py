#!/usr/bin/env python3
"""Project-scoped local four-party collaboration server."""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import secrets
import socketserver
import re
import seat_clients
import subprocess
import time
import uuid
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
try:  # Antigravity 主窗口发帖入口（2026-12-15）；缺模块时不开入口，其余照旧
    import antigravity_main as _AG_MAIN
except ImportError:
    _AG_MAIN = None


ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"
DATA = ROOT / "data"
CONFIG = ROOT / "config.json"
MESSAGES = DATA / "messages.jsonl"
TASKS = DATA / "tasks.jsonl"
STATE = DATA / "workspace.md"
CONTEXT = DATA / "context.json"
SESSION = DATA / "session.json"
LOG = DATA / "server.log"
CURSORS = DATA / "cursors"
LOCK = DATA / ".lock"
START_TIME = time.time()
STARTED_AT = datetime.now(timezone.utc).isoformat()
PARTICIPANTS = json.loads(SESSION.read_text(encoding="utf-8"))["participants"]
SEATS = [s for s in PARTICIPANTS if s != "user"]
DISPLAY_NAMES = {
    "user": "用户",
    "codex": "Codex",
    "hermes": "Hermes",
    "antigravity": "Antigravity",
    "claude-code": "Claude Code",
    "system": "系统",
    "all": "四方",
}
ALLOWED_SPEAKERS = set(SEATS)
CLAUDE_AUTH_CACHE: dict[str, object] = {
    "checked_at": 0.0,
    "state": "unknown",
    "auth_method": "none",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_json(path: Path, default: dict | None = None) -> dict:
    if not path.exists():
        return dict(default or {})
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return dict(default or {})
    return value if isinstance(value, dict) else dict(default or {})


def read_text(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def ensure_data() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    CURSORS.mkdir(parents=True, exist_ok=True)
    for path in (MESSAGES, TASKS, LOG):
        if not path.exists():
            path.write_text("", encoding="utf-8")
    if not STATE.exists():
        STATE.write_text(
            "# 当前工作区\n\n四方协作空间已就绪。仅记录本项目当前状态。\n",
            encoding="utf-8",
        )
    if not CONTEXT.exists():
        CONTEXT.write_text(
            json.dumps(
                {
                    "active_after_message_id": None,
                    "active_after_timestamp": None,
                    "task_after_event_id": None,
                    "task_after_timestamp": None,
                    "archive_index": None,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    if not SESSION.exists():
        SESSION.write_text(
            json.dumps(
                {
                    "project_id": ROOT.parent.name,
                    "project_name": ROOT.parent.name,
                    "room_name": f"{ROOT.parent.name} · 四方协作",
                    "brand_label": "SIFANG / PROJECT ROOM",
                    "phase": "本地协作控制面",
                    "created_at": now_iso(),
                    "participants": PARTICIPANTS,
                    "display_names": DISPLAY_NAMES,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


def log_event(event: str, **fields: object) -> None:
    item = {
        "timestamp": now_iso(),
        "event": event,
        "pid": os.getpid(),
        "project_id": read_json(SESSION).get("project_id"),
    }
    item.update(fields)
    try:
        with LOG.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    except OSError:
        pass


@contextlib.contextmanager
def data_lock():
    DATA.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def read_json_body(handler: SimpleHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length", "0"))
    if length < 1 or length > 131072 or handler.headers.get_content_type() != "application/json":
        raise ValueError("expected JSON body up to 128 KiB")
    raw = handler.rfile.read(length)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("JSON body must be an object")
    return payload


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    items: list[dict] = []
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                items.append(item)
    return items


def read_recent_jsonl(path: Path, limit: int) -> list[dict]:
    if limit <= 0 or not path.exists():
        return []
    chunks: list[bytes] = []
    newline_count = 0
    target_newlines = max(limit * 2, limit + 16)
    with path.open("rb") as handle:
        position = handle.seek(0, os.SEEK_END)
        while position > 0 and newline_count < target_newlines:
            read_size = min(64 * 1024, position)
            position -= read_size
            handle.seek(position)
            chunk = handle.read(read_size)
            chunks.append(chunk)
            newline_count += chunk.count(b"\n")
    items: list[dict] = []
    for raw_line in b"".join(reversed(chunks)).splitlines():
        if not raw_line.strip():
            continue
        try:
            item = json.loads(raw_line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(item, dict):
            items.append(item)
    return items[-limit:]


def filter_after(
    items: list[dict],
    cutoff_id: object,
    cutoff_timestamp: object,
    *,
    id_field: str = "id",
    timestamp_field: str = "timestamp",
) -> list[dict]:
    cutoff_id_text = str(cutoff_id or "")
    if cutoff_id_text:
        for index, item in enumerate(items):
            if str(item.get(id_field) or "") == cutoff_id_text:
                return items[index + 1 :]
    cutoff_text = str(cutoff_timestamp or "")
    if not cutoff_text:
        return items
    return [
        item
        for item in items
        if str(item.get(timestamp_field) or "") > cutoff_text
    ]


def read_messages(limit: int = 200, visible: bool = True) -> list[dict]:
    items = read_recent_jsonl(MESSAGES, limit)
    if not visible:
        return items
    context = read_json(CONTEXT)
    return filter_after(
        items,
        context.get("active_after_message_id"),
        context.get("active_after_timestamp"),
    )


def count_lines(path: Path) -> int:
    if not path.exists():
        return 0
    count = 0
    last_byte = b""
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            count += chunk.count(b"\n")
            last_byte = chunk[-1:]
    return count + (1 if last_byte and last_byte != b"\n" else 0)


def payload_text(payload: dict) -> str:
    return str(
        payload.get("text")
        or payload.get("message")
        or payload.get("content")
        or payload.get("body")
        or ""
    ).strip()


def previous_report(item: dict) -> dict | None:
    """Called under data_lock. The append-only log covers every archived epoch."""
    if item.get("kind") != "report":
        return None
    marker = item["text"].partition("\n")[0]
    if not re.fullmatch(r"\[sublation-delivery:[^\s\[\]]+\]", marker):
        return None
    previous = None
    # Do not skip unreadable rows and accidentally duplicate a recorded report.
    with MESSAGES.open("rb") as handle:
        for raw in handle:
            if not raw.endswith(b"\n"):
                raise ValueError("incomplete delivery history")
            if not raw.strip():
                continue
            row = json.loads(raw)
            if not isinstance(row, dict):
                raise ValueError("invalid delivery history")
            if (row.get("project_id") != item["project_id"] or row.get("kind") != "report"
                    or str(row.get("text", "")).partition("\n")[0] != marker):
                continue
            if previous is not None or any(row.get(k) != item[k] for k in ("speaker", "audience", "text")):
                raise ValueError("report marker conflicts with an earlier delivery")
            previous = row
    return previous


def append_message(
    speaker: str,
    text: str,
    audience: str = "all",
    kind: str = "message",
    extra: dict | None = None,
) -> dict:
    session = read_json(SESSION)
    item = {
        "v": 1,
        "id": f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}-{speaker}",
        "timestamp": now_iso(),
        "project_id": session.get("project_id"),
        "speaker": speaker,
        "audience": audience,
        "kind": kind,
        "text": text if kind == "report" else text.strip(),
    }
    if extra:
        item.update(extra)
    with data_lock():
        prior = previous_report(item)
        if prior is not None:
            return prior
        if _AG_MAIN is not None and item.get("source") == _AG_MAIN.SOURCE:
            _ag_previous = _AG_MAIN.admit(item, read_jsonl(MESSAGES))
            if _ag_previous is not None:
                return _ag_previous
        with MESSAGES.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    log_event(
        "message_appended",
        speaker=speaker,
        audience=audience,
        kind=kind,
        message_id=item["id"],
    )
    return item


def task_events(visible: bool = True) -> list[dict]:
    items = read_jsonl(TASKS)
    if not visible:
        return items
    context = read_json(CONTEXT)
    return filter_after(
        items,
        context.get("task_after_event_id"),
        context.get("task_after_timestamp"),
    )


def materialize_tasks(items: list[dict] | None = None) -> list[dict]:
    latest: dict[str, dict] = {}
    for event in items if items is not None else task_events():
        task_id = str(event.get("task_id") or "")
        if task_id:
            latest[task_id] = event
    return sorted(
        latest.values(),
        key=lambda item: (str(item.get("status") or ""), str(item.get("timestamp") or "")),
    )


def render_tasks_markdown() -> str:
    tasks = [
        item
        for item in materialize_tasks()
        if item.get("status") in {"todo", "doing", "blocked"}
    ]
    if not tasks:
        return "# 决策与待办\n\n当前队列已清。\n"
    lines = ["# 决策与待办", ""]
    for item in tasks:
        title = str(item.get("title") or item.get("task_id") or "未命名事项")
        owner = str(item.get("owner") or "unassigned")
        status = str(item.get("status") or "todo")
        lines.append(
            f"- [ ] **{title}** · {status} · {owner} · ({item.get('task_id')})"
        )
    lines.append("")
    return "\n".join(lines)


def read_cursor(agent: str) -> str:
    return str(read_json(CURSORS / f"{agent}.json").get("last_id") or "")


def agent_visible(item: dict, agent: str) -> bool:
    if item.get("room_live") and agent != "codex" and item.get("main_seat") != agent:
        return False
    return item.get("speaker") != agent and item.get("audience") in {"all", agent}


def unread_messages(agent: str) -> list[dict]:
    context = read_json(CONTEXT)
    active = filter_after(read_jsonl(MESSAGES), context.get("active_after_message_id"),
                          context.get("active_after_timestamp"))
    items = [item for item in active if agent_visible(item, agent)]
    last_id = read_cursor(agent)
    if not last_id:
        return items
    for index, item in enumerate(items):
        if item.get("id") == last_id:
            return items[index + 1 :]
    return items


def delivery_states() -> dict:
    return {
        agent: {
            "adapter": (
                "queue-only"
                if agent != "hermes"
                else ("callable" if Handler.enable_hermes else "queue-only")
            ),
            "pending": len(unread_messages(agent)),
        }
        for agent in SEATS
    }


def parse_limit(query: dict[str, list[str]], default: int = 50) -> int:
    try:
        return min(max(int(query.get("limit", [str(default)])[0]), 1), 200)
    except ValueError:
        return default


def run_hermes(prompt: str, timeout: int) -> dict:
    # This legacy route is user-initiated and disabled by default. Avoid exposing
    # prompts on argv or leaking process output to other participants.
    try:
        reply = seat_clients.run("hermes", prompt, timeout=max(1, min(timeout, 155)))
        return {"exit_code": 0, "stdout": reply["text"], "stderr": ""}
    except seat_clients.SeatError as error:
        return {"exit_code": 1, "stdout": "", "stderr": error.message}


class Handler(SimpleHTTPRequestHandler):
    enable_hermes = False
    hermes_timeout = 45
    bridge_token = ""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(APP), **kwargs)

    def log_message(self, format: str, *args) -> None:
        return

    def send_json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def bridge_authorized(self) -> bool:
        if not self.bridge_token:
            return True
        auth = self.headers.get("Authorization", "")
        token = self.headers.get("X-Fourchat-Token", "")
        expected = self.bridge_token.encode()
        return (secrets.compare_digest(auth.encode(), b"Bearer " + expected) or
                secrets.compare_digest(token.encode(), expected))

    def send_unauthorized(self) -> None:
        self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "bridge token required"})

    def inbox_payload(self, agent: str, limit: int) -> dict:
        unread = unread_messages(agent)
        return {
            "room": read_json(SESSION),
            "messages": unread[:limit],
            "remaining": max(0, len(unread)-limit),
            "state_md": read_text(STATE),
            "decision_queue_md": render_tasks_markdown(),
            "reply_endpoint": {
                "codex": "/api/messages",
                "antigravity": "/api/antigravity-webhook",
                "hermes": "/api/hermes-webhook",
                "claude-code": "/api/claude-code-webhook",
            }[agent],
            "delivery_note": (
                "Codex is task-polled, not a persistent background listener."
                if agent == "codex"
                else "Messages are queued until the local adapter reads them."
            ),
        }

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/") and not self.bridge_authorized():
            self.send_unauthorized()
            return
        if path == "/api/snapshot":
            self.send_json(
                HTTPStatus.OK,
                {
                    "session": read_json(SESSION),
                    "messages": read_messages(),
                    "state_md": read_text(STATE),
                    "decision_queue_md": render_tasks_markdown(),
                    "context": read_json(CONTEXT),
                    "delivery_states": delivery_states(),
                    "hermes_enabled": self.enable_hermes,
                    "claude_code_auth": CLAUDE_AUTH_CACHE,
                    "token": self.live.token,
                    "bridge_enabled": True,
                },
            )
            return
        if path == "/api/health":
            session = read_json(SESSION)
            self.send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "pid": os.getpid(),
                    "project_id": session.get("project_id"),
                    "room_root": str(ROOT),
                    "started_at": STARTED_AT,
                    "uptime_seconds": round(time.time() - START_TIME, 3),
                    "host": self.server.server_address[0],
                    "port": self.server.server_address[1],
                    "messages_count": count_lines(MESSAGES),
                    "active_messages_count": len(read_messages()),
                    "tasks_count": len(materialize_tasks()),
                    "hermes_enabled": self.enable_hermes,
                    "claude_code_auth": CLAUDE_AUTH_CACHE,
                    "runtime_version": "6.0.0",
                    "main_windows": _AG_MAIN.advertise() if _AG_MAIN is not None and "antigravity" in SEATS else {},
                    "bridge_token_required": bool(self.bridge_token),
                },
            )
            return
        if path == "/api/messages":
            self.send_json(HTTPStatus.OK, {"messages": read_messages()})
            return
        if path in {
            "/api/inbox",
            "/api/codex-inbox",
            "/api/antigravity-inbox",
            "/api/hermes-inbox",
            "/api/claude-code-inbox",
        }:
            query = parse_qs(parsed.query)
            default_agent = {
                "/api/codex-inbox": "codex",
                "/api/antigravity-inbox": "antigravity",
                "/api/hermes-inbox": "hermes",
                "/api/claude-code-inbox": "claude-code",
            }.get(path, "codex")
            agent = str(query.get("agent", [default_agent])[0])
            if agent not in SEATS:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid agent"})
                return
            self.send_json(
                HTTPStatus.OK,
                self.inbox_payload(agent, parse_limit(query)),
            )
            return
        return super().do_GET()

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if _AG_MAIN is not None:
            _ag_cross = _AG_MAIN.cross_site_reason(self)
            if _ag_cross:
                log_event("request_refused", path=path, reason=_ag_cross)
                self.send_json(HTTPStatus.FORBIDDEN, {"error": _ag_cross})
                return
        try:
            if not self.bridge_authorized():
                self.send_unauthorized()
                return
            payload = read_json_body(self)
            if _AG_MAIN is not None and "antigravity" in SEATS and path == _AG_MAIN.ROUTE:
                _ag_reason = _AG_MAIN.refuse_reason(self)
                if _ag_reason:
                    log_event("request_refused", path=path, reason=_ag_reason)
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": _ag_reason})
                    return
                _ag_text, _ag_audience, _ag_kind, _ag_extra = _AG_MAIN.build(
                    payload, read_json(SESSION).get("project_id"), PARTICIPANTS
                )
                _ag_message = append_message("antigravity", _ag_text, _ag_audience, _ag_kind, extra=_ag_extra)
                self.send_json(HTTPStatus.OK, {"message": _ag_message, "delivery": _ag_message.get("delivery")})
                return
            if path in {"/api/classic/send", "/api/hermes"}:
                if not secrets.compare_digest(self.headers.get("X-Room-Token", "").encode(), self.live.token.encode()):
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": "刷新群页面后重试"})
                    return
            if path in {"/api/messages", "/api/classic/send"}:
                from_ui = path == "/api/classic/send"
                speaker = "user" if from_ui else str(payload.get("speaker") or "")
                if not from_ui and any(self.headers.get(k) is not None for k in ("Origin","Referer","Sec-Fetch-Mode")):
                    raise ValueError("请从群页面发言")
                if "project_id" in payload and payload["project_id"] != self.live.project:
                    raise ValueError("project_id 与本群不符")
                audience = str(payload.get("audience") or "all")
                kind = "message" if from_ui else str(payload.get("kind") or "message")
                text = payload_text(payload)
                if kind == "report":
                    raw = payload.get("text")
                    if not isinstance(raw, str) or not raw.strip():
                        raise ValueError("expected report text")
                    text = raw
                if not from_ui and speaker not in ALLOWED_SPEAKERS:
                    raise ValueError(
                        "speaker is not a room participant"
                    )
                if audience != "all" and audience not in PARTICIPANTS:
                    raise ValueError("invalid audience")
                if not text:
                    raise ValueError("text, message, content, or body is required")
                delivery = (
                    "queued"
                    if audience in SEATS
                    else "recorded"
                )
                message = append_message(
                    speaker,
                    text,
                    audience,
                    kind,
                    extra={"source": "web" if from_ui else "local-agent", "delivery": delivery},
                )
                status = (
                    HTTPStatus.ACCEPTED
                    if delivery == "queued"
                    else HTTPStatus.OK
                )
                self.send_json(status, {"message": message, "delivery": delivery})
                return
            if path == "/api/hermes":
                if not self.enable_hermes or "hermes" not in SEATS:
                    self.send_json(
                        HTTPStatus.FORBIDDEN,
                        {"error": "Hermes adapter is disabled; message was not sent."},
                    )
                    return
                text = payload_text(payload)
                if not text:
                    raise ValueError("text is required")
                # The archiver checks this lock without blocking while holding data_lock.
                with (DATA / ".classic-call.lock").open("a+") as active:
                    fcntl.flock(active.fileno(), fcntl.LOCK_SH)
                    append_message(
                        "user",
                        text,
                        "hermes",
                        "message",
                        extra={"source": "web", "delivery": "calling"},
                    )
                    result = run_hermes(text, self.hermes_timeout)
                    if result["exit_code"]:
                        self.send_json(HTTPStatus.BAD_GATEWAY, {"error":result["stderr"]})
                        return
                    reply = result["stdout"]
                    message = append_message(
                        "hermes",
                        reply,
                        "all",
                        "reply",
                        extra={"source": "hermes-cli", "delivery": "replied"},
                    )
                    self.send_json(
                        HTTPStatus.OK,
                        {"message": message, "hermes": result},
                    )
                return
            if path in {f"/api/{s}-webhook" for s in SEATS if s != "codex"}:
                text = payload_text(payload)
                if not text:
                    raise ValueError("text, message, content, or body is required")
                speaker = path[len("/api/"):-len("-webhook")]
                if any(self.headers.get(k) is not None for k in ("Origin","Referer","Sec-Fetch-Mode")):
                    raise ValueError("本地客户端专用")
                message = append_message(
                    speaker,
                    text,
                    str(payload.get("audience") or "all"),
                    str(payload.get("kind") or "reply"),
                    extra={
                        "source": f"{speaker}-cli",
                        "delivery": "replied",
                    },
                )
                self.send_json(HTTPStatus.OK, {"message": message})
                return
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        except ValueError as exc:
            log_event("bad_request", path=path, error=str(exc))
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except subprocess.TimeoutExpired:
            log_event("adapter_timeout", path=path)
            self.send_json(HTTPStatus.GATEWAY_TIMEOUT, {"error": "adapter timed out"})
        except OSError as exc:
            log_event("io_error", path=path, error=str(exc))
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "local I/O error"})


class ProjectHTTPServer(ThreadingHTTPServer):
    """Use the bound loopback address directly, without reverse DNS at startup."""
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def main() -> int:
    ensure_data()
    config = read_json(CONFIG)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=str(config.get("host") or "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(config.get("port") or 8787))
    parser.add_argument(
        "--enable-hermes",
        action="store_true",
        default=bool(config.get("enable_hermes")),
    )
    parser.add_argument(
        "--hermes-timeout",
        type=int,
        default=int(config.get("hermes_timeout") or 45),
    )
    parser.add_argument(
        "--bridge-token",
        default=os.environ.get("FOURCHAT_BRIDGE_TOKEN", ""),
    )
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "::1", "localhost"} and not args.bridge_token:
        parser.error("non-loopback binding requires FOURCHAT_BRIDGE_TOKEN")
    Handler.enable_hermes = args.enable_hermes
    Handler.hermes_timeout = args.hermes_timeout
    Handler.bridge_token = args.bridge_token
    server = ProjectHTTPServer((args.host, args.port), Handler)
    session = read_json(SESSION)
    log_event(
        "server_started",
        host=args.host,
        port=args.port,
        hermes_enabled=args.enable_hermes,
        bridge_token_required=bool(args.bridge_token),
    )
    print(
        f"Four-party chat [{session.get('project_id')}]: "
        f"http://{args.host}:{args.port}",
        flush=True,
    )
    print(
        f"Hermes adapter: {'enabled' if args.enable_hermes else 'queue-only'}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        log_event("server_stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit("请通过 server.py 启动本群。")

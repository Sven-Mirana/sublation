"""Independent, single-turn consultation. History inspection never starts a CLI."""
from __future__ import annotations

import json
import os
import re
import signal
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

_BINS = {"claude-code": "claude", "antigravity": "agy", "hermes": "hermes"}
_PROJECT = Path(__file__).resolve().parents[1]
_ENV_KEYS = {"HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TERM",
             "TZ", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME",
             "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "SSL_CERT_FILE", "SSL_CERT_DIR"}


def external_path(path):
    # Do not accept relative PATH entries, project-local launchers or symlinks to them.
    return path.is_absolute() and not path.is_relative_to(_PROJECT) and not path.resolve().is_relative_to(_PROJECT)


def search_dirs():
    entries = [Path.home() / ".local/bin", *(Path(s) for s in os.environ.get("PATH", os.defpath).split(os.pathsep))]
    return [entry for entry in entries if external_path(entry) and entry.is_dir()]


def executable(seat):
    name = _BINS[seat]
    override = os.environ.get("FOURCHAT_" + name.upper() + "_BIN")
    candidates = [Path(override)] if override else [folder / name for folder in search_dirs()]
    for candidate in candidates:
        if external_path(candidate) and candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    raise SeatError("unavailable", "未找到项目目录外可信的本机咨询程序。")


def child_env(cwd):
    # Each CLI authenticates via its own local profile. Never relay unrelated host secrets.
    safe = {key: os.environ[key] for key in _ENV_KEYS if key in os.environ}
    safe.update(PWD=str(cwd), PATH=os.pathsep.join(str(p) for p in search_dirs()))
    return safe

_TIMEOUT = 155
_UUID = re.compile(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")
_HERMES_ID = re.compile(r"local-[a-f0-9]{64}")
_LIMIT = re.compile(r"\b429\b|quota|rate[_ -]?limit|usage limit|too many requests|额度|限额|限流", re.I)


class SeatError(Exception):
    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


def _valid(seat, sid):
    pattern = _HERMES_ID if seat == "hermes" else _UUID
    return seat in _BINS and isinstance(sid, str) and bool(pattern.fullmatch(sid))


def _command(seat, prompt, cwd):
    exe = executable(seat)
    if seat == "claude-code":
        return [exe, "--safe-mode", "-p", "--tools", "", "--strict-mcp-config",
                "--permission-mode", "dontAsk", "--max-turns", "1",
                "--output-format", "json", "--no-chrome"], prompt
    if seat == "hermes":
        return [exe, "chat", "--in", cwd, "--query-file", "-", "--oneshot",
                "--format", "stream-json", "--max-turns", "1", "--ignore-rules",
                "-t", "context_engine"], prompt
    limits = {"toolPermission": "strict", "agentMode": "", "permissions": {"deny": [
        "command(*)", "read_file(*)", "write_file(*)", "mcp(*)",
        "execute_url(*)", "read_url(*)", "download_url(*)"]}}
    model = os.environ.get("FOURCHAT_AGY_MODEL", "").strip()
    return [exe, "--print", "", "--input-format", "text", *(["--model", model] if model else []), "--mode", "plan",
            "--disable-slash-commands", "--output-format", "json",
            "--print-timeout", "135s", "--sandbox", "--settings", json.dumps(limits)], prompt


def _reap(proc):
    # Keep the leader unreaped until both signals have been sent to its own group.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            break
        if sig == signal.SIGTERM:
            time.sleep(0.25)
    for pipe in (proc.stdin, proc.stdout, proc.stderr):
        if pipe:
            try:
                pipe.close()
            except OSError:
                pass
    proc.wait(timeout=3)


def _failed(diagnostics, uncertain=False):
    if _LIMIT.search(diagnostics):
        raise SeatError("limit", "当前席位额度受限，请核对后再试。")
    if re.search(r"timed?[_ -]?out|超时", diagnostics, re.I):
        raise SeatError("timeout", "调用超时，结果待核。")
    if re.search(r"not logged in|login required|not authenticated|未登录", diagnostics, re.I):
        raise SeatError("unavailable", "本机程序未登录。")
    if uncertain:
        raise SeatError("unknown", "回执不完整，结果待核。")
    raise SeatError("failed", "本机程序未能完成本次咨询。")


def _decode(seat, rc, raw, err):
    if rc:
        _failed(err + "\n" + raw, uncertain=rc < 0)
    if seat == "hermes":
        results = []
        for line in raw.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "result":
                results.append(event)
        if len(results) != 1:
            _failed(err, True)
        row = results[0]
        if row.get("failed") or row.get("error") or row.get("is_error"):
            _failed(err + str(row))
        text, sid, model = row.get("text"), row.get("session_id"), row.get("model")
    else:
        try:
            row = json.loads(raw)
        except ValueError:
            _failed(err + raw, True)
        if not isinstance(row, dict):
            _failed(err, True)
        if seat == "claude-code":
            if row.get("is_error") is not False or row.get("error"):
                _failed(err + raw, "is_error" not in row)
            text, sid = row.get("result"), row.get("session_id")
            usage = row.get("modelUsage")
            model = row.get("model") or (", ".join(usage) if isinstance(usage, dict) else "")
        else:
            if row.get("status") != "SUCCESS" or row.get("error"):
                _failed(err + raw, "status" not in row)
            text, sid = row.get("response"), row.get("conversation_id")
            model = row.get("model") or os.environ.get("FOURCHAT_AGY_MODEL", "")
    if not _valid(seat, sid) or not isinstance(text, str) or not text.strip():
        _failed(err, True)
    return {"text": text.strip(), "session": sid, "model": model if isinstance(model, str) else "",
            "returncode": 0}


def run(seat: str, prompt: str, timeout: int = _TIMEOUT) -> dict:
    if seat not in _BINS:
        raise SeatError("unavailable", "未登记的咨询席位。")
    if not isinstance(prompt, str) or not prompt.strip() or "\x00" in prompt:
        raise SeatError("failed", "咨询内容无效。")
    try:
        with tempfile.TemporaryDirectory(prefix="orca-consult-") as cwd:
            args, data = _command(seat, prompt, cwd)
            env = child_env(cwd)
            proc = subprocess.Popen(args, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=env, start_new_session=True,
                                    umask=0o077, encoding="utf-8", errors="strict")
            try:
                raw, err = proc.communicate(input=data, timeout=timeout)
            except subprocess.TimeoutExpired:
                _reap(proc)
                raise SeatError("timeout", "调用超时，结果待核。") from None
            except BaseException:
                if proc.returncode is None:
                    _reap(proc)
                raise
            return _decode(seat, proc.returncode, raw, err)
    except SeatError:
        raise
    except (FileNotFoundError, PermissionError):
        raise SeatError("unavailable", "本机咨询程序不可用。") from None
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError):
        raise SeatError("unknown", "未能核实本次调用结果。") from None


def _db(path):
    if not path.is_file() or path.is_symlink():
        raise FileNotFoundError
    # Never use immutable on a live WAL, which could silently hide a recent answer.
    wal = Path(str(path) + "-wal")
    if wal.exists() and not Path(str(path) + "-shm").is_file():
        raise OSError
    opts = "?mode=ro" if wal.exists() else "?mode=ro&immutable=1"
    return closing(sqlite3.connect(path.as_uri() + opts, uri=True, timeout=1))


def _hermes(sid):
    with _db(Path.home() / ".hermes/state.db") as db:
        db.execute("PRAGMA query_only=ON")
        query = """SELECT role,content,timestamp FROM messages
                   WHERE session_id=? AND role IN ('user','assistant') AND active=1
                   AND EXISTS (SELECT 1 FROM sessions WHERE id=? AND source='oneshot')
                   ORDER BY id"""
        for role, body, ts in db.execute(query, (sid, sid)):
            stamp = datetime.fromtimestamp(ts, timezone.utc).isoformat() if isinstance(ts, (int,float)) else ""
            yield role, body if isinstance(body, str) else "", stamp


def _claude(sid):
    root = Path.home() / ".claude/projects"
    matches = list(root.glob("*/" + sid + ".jsonl"))
    if len(matches) != 1 or matches[0].is_symlink() or matches[0].parent.is_symlink():
        raise ValueError
    with matches[0].open(encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            item = json.loads(line)
            if item.get("sessionId") != sid or item.get("isSidechain"):
                continue
            role = item.get("type")
            if role not in ("user", "assistant"):
                continue
            msg = item.get("message") or {}
            body = msg.get("content")
            if msg.get("role", role) != role:
                raise ValueError
            if isinstance(body, list):
                # Do not stringify thinking, tool input, or tool output blocks.
                body = "\n".join(z["text"] for z in body if isinstance(z, dict)
                                  and z.get("type") == "text" and isinstance(z.get("text"), str))
            yield role, body if isinstance(body, str) else "", item.get("timestamp")


def _varint(buf, offset):
    val = 0
    for shift in range(0, 64, 7):
        n = buf[offset]
        offset += 1
        val |= (n & 127) << shift
        if n < 128:
            return val, offset
    raise ValueError


def _field(buf, wanted):
    """Read a single length-delimited protobuf field. Reject unknown encodings."""
    i, result = 0, None
    while i < len(buf):
        key, i = _varint(buf, i)
        wire = key & 7
        if wire == 0:
            _, i = _varint(buf, i)
        elif wire in (1, 5):
            i += 8 if wire == 1 else 4
        elif wire == 2:
            size, i = _varint(buf, i)
            if key >> 3 == wanted:
                if result is not None:
                    raise ValueError
                result = buf[i:i + size]
            i += size
        else:
            raise ValueError
        if i > len(buf):
            raise ValueError
    if result is None:
        raise ValueError
    return result


def _agy(sid):
    # Only the CLI schema verified on this machine. Never decode arbitrary steps as replies.
    path = Path.home() / ".gemini/antigravity-cli/conversations" / (sid + ".db")
    with _db(path) as db:
        db.execute("PRAGMA query_only=ON")
        for kind, blob in db.execute("SELECT step_type,step_payload FROM steps ORDER BY idx"):
            if kind == 14:
                yield "user", _field(_field(blob, 19), 2).decode("utf-8"), ""
            elif kind == 15:
                msg = _field(blob, 20)
                raw = _field(msg, 1)
                if _field(msg, 8) != raw:
                    raise ValueError
                yield "assistant", raw.decode("utf-8"), ""
            elif kind == 101:
                # A resumed CLI turn can record 14,101,15. Never decode the middle
                # payload or authorize a mismatch across this non-message step.
                yield "marker101", "", ""
            else:
                yield "boundary", "", ""


def _empty(note, question_found=False):
    return dict(question_found=question_found, answer_found=False, text="", note=note)


def inspect_native(seat: str, session: str, question: str, answer: str) -> dict:
    if not _valid(seat, session) or not isinstance(question, str) or not question.strip():
        return _empty("缺少可核实的会话或原问题。")
    try:
        reader = {"claude-code": _claude, "hermes": _hermes, "antigravity": _agy}[seat]
        rows = list(reader(session))
        # New calls keep the full prompt. Historical invitations occupy their own lines.
        q = question.strip()
        indices = [i for i, (role, text, _) in enumerate(rows)
                   if role == "user" and ("\n" + q + "\n") in ("\n" + text.strip() + "\n")]
        if not indices:
            return _empty("此会话未找到原问题。")
        if len(indices) > 1:
            return _empty("同一问题出现多次，无法确认是哪一轮。", True)
        replies = []
        following = rows[indices[0] + 1:]
        if seat == "antigravity" and following and following[0][0] == "marker101":
            turn = []
            for event in following[1:]:
                if event[0] == "user":
                    break
                turn.append(event)
            if (len(turn) != 1 or turn[0][0] != "assistant" or
                    turn[0][1].strip() != answer or not answer):
                return _empty("续接记录未能唯一核实原答复。", True)
            following = turn
        for role, text, timestamp in following:
            if role != "assistant":
                break
            if text.strip():
                replies.append((text.strip(), timestamp))
        if len(replies) != 1:
            return _empty("未找到唯一对应的原生答复。", True)
        text, stamp = replies[0]
        same = text == answer
        label = "Antigravity 命令行记录" if seat == "antigravity" else "原生会话"
        result = dict(question_found=True, answer_found=same, text=text,
                      note=label + ("与群帖一致。" if same else "与群帖不同，请核对原文。"))
        if isinstance(stamp, str) and stamp:
            result["timestamp"] = stamp
        return result
    except (OSError, ValueError, sqlite3.Error, TypeError, IndexError, KeyError,
            OverflowError, AttributeError, RecursionError):
        return _empty("原生记录暂不可核实，请查看原群。")

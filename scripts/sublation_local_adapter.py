#!/usr/bin/env python3
"""Local worker, delivery, receipt, and ephemeral-config adapters for Sublation."""

from __future__ import annotations

import argparse
import fcntl
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlparse

import sublation_orchestrate
import sublation_run


RESULT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["step_status", "item_status", "evidence", "blockers"],
    "properties": {
        "step_id": {"type": "string"},
        "step_status": {"enum": ["pass", "hold", "fail", "blocked"]},
        "item_status": {"type": "string"},
        "candidate_id": {"type": "string"},
        "candidate_path": {"type": "string"},
        "summary": {"type": "string"},
        "disposition": {"enum": ["promotion", "report_only", "no_op", "blocked"]},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "blockers": {"type": "array", "items": {"type": "string"}},
    },
}


def require_local_endpoint(endpoint: str) -> str:
    if not endpoint:
        raise ValueError("supply --project or an explicit legacy --endpoint")
    parsed = urlparse(endpoint)
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.params:
        raise ValueError("unexpected quadchat endpoint fields")
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("quadchat adapters only permit a loopback HTTP endpoint")
    if parsed.path.rstrip("/") != "/api/messages":
        raise ValueError("quadchat endpoint must end with /api/messages")
    return endpoint


def executable_works(path: str) -> bool:
    candidate = Path(path).expanduser()
    if not candidate.is_file() or not os.access(candidate, os.X_OK):
        return False
    try:
        completed = subprocess.run(
            [str(candidate), "--version"],
            text=True,
            capture_output=True,
            timeout=8,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def discover_executable(engine: str, override: str | None = None) -> str:
    env_name = f"SUBLATION_{engine.upper().replace('-', '_')}_BIN"
    candidates = [override, os.environ.get(env_name), shutil.which(engine)]
    if engine == "codex":
        candidates.append("/Applications/ChatGPT.app/Contents/Resources/codex")
    for candidate in candidates:
        if candidate and executable_works(str(candidate)):
            return str(Path(str(candidate)).expanduser().resolve())
    raise RuntimeError(f"no working local executable found for {engine}")


def prompt_for_worker(
    request_path: Path,
    request: dict[str, Any],
    *,
    actor: str,
    engine: str,
    candidate_root: Path,
) -> str:
    task = request["task"]
    item = task["item"]
    safe_skill = re.sub(r"[^A-Za-z0-9._-]+", "-", str(item.get("skill_name") or item["item_id"]))
    safe_phase = re.sub(r"[^A-Za-z0-9._-]+", "-", str(task["phase"]))
    candidate_hint = candidate_root / safe_skill / (
        f"{task['run_id']}-{str(task['item_id']).lower()}-{safe_phase}-r{int(task['attempt'])}"
    )
    previous_candidate = str(item.get("candidate_path") or "none")
    builder_phase = task["phase"] in {"candidate", "candidate_rework"}
    contract = json.dumps(RESULT_SCHEMA, ensure_ascii=False, sort_keys=True)
    promotion_candidate_contract = (
        "A candidate that may be proposed for promotion must contain regular files "
        "manifest.json and routing.json at the candidate root before you return a "
        "positive builder result. PATCH.diff must be a regular nonempty file and "
        "manifest.scope.changes must be a nonempty string array. manifest.json must "
        "use schema_version=3; manifest.candidate.path must identify the candidate "
        "root, while manifest.candidate.files/tree_hash must bind the current payload "
        "with manifest.json itself excluded to avoid self-reference. It must also bind "
        "routing.json by canonical metadata_sha256. routing.json must satisfy the "
        "controlled taxonomy, use classification.status=approved, and bind its "
        "classification.evidence message ids to at least two distinct independent "
        "approve entries in manifest.validation.pre_promotion_reports. "
        "manifest.routing must also declare required_on_promotion=true, "
        "classification_status=approved, index_mode=shadow, "
        "tree_hash_algorithm=sublation-canonical-tree-v1, and a precommitted opaque "
        "attestation_key_id plus sha256 attestation_key_sha256. Never invent review "
        "evidence. If the promotion contract cannot be evidenced, return a blocked or "
        "report-only result rather than claiming a promotion-ready candidate.\n"
    )
    return (
        f"You are the configured Sublation actor {actor!r} running through engine {engine!r}.\n"
        f"Read the immutable task request at {request_path}. The formal target has been replaced by a source snapshot.\n"
        f"Complete only phase {task['phase']!r} for item {task['item_id']!r}. Never write any configured formal root.\n"
        + (
            f"For candidate construction, use this deterministic candidate path hint: {candidate_hint}.\n"
            f"The previous immutable candidate revision is {previous_candidate}. During candidate_rework, copy its read-only snapshot to the new hint and edit only the new revision.\n"
            f"{promotion_candidate_contract}"
            if builder_phase
            else f"The candidate path in the request is a read-only immutable snapshot: {previous_candidate}. Do not return candidate_path and do not modify it.\n"
        )
        + "Every positive result must name real evidence files inside the run or candidate directory. "
        "Verifier and reviewer phases must independently read the candidate evidence rather than trust prior summaries.\n"
        "Return exactly one JSON object, no prose or markdown fence, matching this schema:\n"
        f"{contract}\n"
    )


def extract_json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        if {"step_status", "item_status"} <= set(value):
            return value
        for key in ("structured_output", "output", "result", "content"):
            nested = value.get(key)
            if nested is None:
                continue
            try:
                return extract_json_object(nested)
            except ValueError:
                pass
        raise ValueError("engine JSON envelope does not contain a worker result")
    if not isinstance(value, str):
        raise ValueError("engine output is neither JSON nor text")
    text = value.strip()
    try:
        return extract_json_object(json.loads(text))
    except (json.JSONDecodeError, ValueError):
        pass
    decoder = json.JSONDecoder()
    matches: list[dict[str, Any]] = []
    for index, character in enumerate(text):
        if character != "{":
            continue
        try:
            parsed, _end = decoder.raw_decode(text[index:])
            if isinstance(parsed, dict) and {"step_status", "item_status"} <= set(parsed):
                matches.append(parsed)
        except json.JSONDecodeError:
            continue
    if len(matches) != 1:
        raise ValueError("engine output must contain exactly one worker result object")
    return matches[0]


def run_engine(
    engine: str,
    executable: str,
    prompt: str,
    *,
    work_dir: Path,
    access_root: Path,
    candidate_root: Path,
    writable: bool,
    request_path: Path,
    response_path: Path,
    timeout: int,
) -> dict[str, Any]:
    env = {
        **os.environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        "SUBLATION_REQUEST_PATH": str(request_path),
        "SUBLATION_RESPONSE_PATH": str(response_path),
        "SUBLATION_CANDIDATE_ROOT": str(candidate_root if writable else access_root),
        "SUBLATION_ACCESS_ROOT": str(access_root),
    }
    if engine == "codex":
        schema_path = response_path.with_suffix(".output-schema.json")
        output_path = response_path.with_suffix(".engine-output.json")
        sublation_run.atomic_write_json(schema_path, RESULT_SCHEMA)
        argv = [
            executable,
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "--sandbox",
            "workspace-write" if writable else "read-only",
            "-C",
            str(work_dir),
            "--add-dir",
            str(access_root),
            "--output-schema",
            str(schema_path),
            "-o",
            str(output_path),
            "--color",
            "never",
            prompt,
        ]
    elif engine == "claude":
        output_path = None
        argv = [
            executable,
            "-p",
            "--safe-mode",
            "--no-chrome",
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(RESULT_SCHEMA, ensure_ascii=False, separators=(",", ":")),
            "--permission-mode",
            "dontAsk",
            "--no-session-persistence",
            "--add-dir",
            str(access_root),
            prompt,
        ]
    elif engine == "hermes":
        output_path = None
        argv = [executable, "--safe-mode", "--oneshot", prompt]
    else:
        raise ValueError(f"unsupported local worker engine: {engine}")
    completed = subprocess.run(
        argv,
        cwd=work_dir,
        env=env,
        text=True,
        capture_output=True,
        timeout=timeout,
    )
    if completed.returncode:
        detail = (completed.stderr or completed.stdout or "engine exited nonzero").strip().splitlines()
        raise RuntimeError(f"{engine} worker exited {completed.returncode}: " + " | ".join(detail[:6]))
    raw = output_path.read_text(encoding="utf-8") if output_path else completed.stdout
    return extract_json_object(raw)


def run_worker(args: argparse.Namespace) -> int:
    request_path = Path(args.request).expanduser().resolve()
    response_path = Path(args.response).expanduser().resolve()
    request = sublation_run.read_json(request_path)
    if request.get("protocol") != "sublation-worker-v1":
        raise ValueError("unsupported worker request protocol")
    task = request.get("task")
    if not isinstance(task, dict) or task.get("assigned_actor") != args.actor:
        raise ValueError("worker request actor differs from configured adapter actor")
    if Path(str(request.get("response_path") or "")).expanduser().resolve() != response_path:
        raise ValueError("worker response path differs from the request contract")
    if request_path.parent.parent.name != "worker-io":
        raise ValueError("worker request is not inside a durable Sublation run")
    work_dir = request_path.parent
    candidate_root = Path(args.candidate_root).expanduser().absolute()
    builder_phase = task.get("phase") in {"candidate", "candidate_rework"}
    if builder_phase:
        candidate_root.mkdir(parents=True, exist_ok=True)
        access_root = candidate_root
    else:
        snapshot = request.get("candidate_snapshot")
        access_root = (
            Path(str(snapshot.get("path"))).expanduser().resolve()
            if isinstance(snapshot, dict) and snapshot.get("path")
            else work_dir
        )
    prompt = prompt_for_worker(
        request_path,
        request,
        actor=args.actor,
        engine=args.engine,
        candidate_root=candidate_root,
    )
    result = run_engine(
        args.engine,
        args.executable,
        prompt,
        work_dir=work_dir,
        access_root=access_root,
        candidate_root=candidate_root,
        writable=builder_phase,
        request_path=request_path,
        response_path=response_path,
        timeout=args.timeout,
    )
    validated = sublation_orchestrate.validate_result(task, result)
    sublation_run.atomic_write_json(response_path, validated)
    return 0


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def project_delivery(args: argparse.Namespace) -> tuple[str, str, list[str]]:
    """Resolve the selected project once. The sandbox rechecks the live identity at send time."""
    project = getattr(args, "project", None)
    actor = getattr(args, "delivery_actor", None)
    if not project:
        return require_local_endpoint(args.endpoint), actor or "hermes", []
    if args.endpoint:
        raise ValueError("select either --project or --endpoint")
    root = Path(project).expanduser().resolve(strict=True)
    room = root / ".four-party-chat"
    config = room / "config.json"
    session = room / "data/session.json"
    if any(p.resolve() != p for p in (config, session)):
        raise ValueError("room symlinks are not permitted")
    cfg, meta = map(sublation_run.read_json, (config, session))
    pid = cfg.get("project_id")
    if (not pid or pid != meta.get("project_id") or cfg.get("project_root") != str(root)
            or cfg.get("host") != "127.0.0.1" or not 0 < int(cfg["port"]) < 65536):
        raise ValueError("invalid room registration for selected project")
    seats = meta["participants"]
    actor = actor or ("hermes" if "hermes" in seats else "codex")
    if actor not in seats or actor not in {"codex", "hermes", "claude-code", "antigravity"}:
        raise ValueError("delivery actor is not an agent in this room")
    return f"http://127.0.0.1:{int(cfg['port'])}/api/messages", actor, [
        "--project-id", str(pid), "--room-root", str(room)]


def http_json(endpoint: str, *, method: str = "GET", payload: dict[str, Any] | None = None) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        endpoint,
        data=body,
        method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    token = os.environ.get("FOURCHAT_BRIDGE_TOKEN")
    if token:
        request.add_unredirected_header("Authorization", "Bearer " + token)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(request, timeout=8) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, json.JSONDecodeError, OSError, http.client.HTTPException) as error:
        raise RuntimeError(f"quadchat request failed: {error}") from error
    if not isinstance(data, dict):
        raise ValueError("quadchat response must be a JSON object")
    return data


@contextmanager
def transport_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def deliver_quadchat(args: argparse.Namespace) -> int:
    endpoint = require_local_endpoint(args.endpoint)
    pid, room = getattr(args, "project_id", None), getattr(args, "room_root", None)
    if args.actor not in {"codex", "hermes", "claude-code", "antigravity"}:
        raise ValueError("reports require an explicit agent seat")
    if pid or room:
        health = http_json(endpoint.rsplit("/", 1)[0] + "/health")
        if (not pid or not room or health.get("runtime_version") != "6.0.0"
                or (health.get("project_id"), health.get("room_root")) != (pid, room)):
            raise ValueError("live room does not match the configured project")
    request_path = Path(args.request).expanduser().resolve()
    response_path = Path(args.response).expanduser().resolve()
    report_path = Path(args.report).expanduser().resolve()
    request = sublation_run.read_json(request_path)
    if request.get("protocol") != "sublation-delivery-v1":
        raise ValueError("unsupported delivery request protocol")
    if Path(str(request.get("response_path") or "")).expanduser().resolve() != response_path:
        raise ValueError("delivery response path differs from the request contract")
    if Path(str(request.get("report_path") or "")).expanduser().resolve() != report_path:
        raise ValueError("delivery report path differs from the request contract")
    key = str(request["idempotency_key"])
    marker = f"[sublation-delivery:{key}]"
    report_bytes = report_path.read_bytes()
    report_body_hash = sublation_run.sha256(report_bytes)
    if request.get("report_body_hash") != report_body_hash:
        raise ValueError("delivery report body hash differs from the request contract")
    body = re.sub(r"SR-[A-Fa-f0-9]{8}\b", "[请在宿主查看]", report_bytes.decode("utf-8"))
    text = marker + "\n" + body
    delivery_text_hash = sublation_run.sha256(text.encode("utf-8"))
    lock_path = request_path.parent / f"{key}.transport.lock"
    with transport_lock(lock_path):
        messages = http_json(endpoint).get("messages", [])
        matches = [
            item
            for item in messages
            if isinstance(item, dict)
            and item.get("speaker") == args.actor
            and item.get("kind") == "report"
            and str(item.get("text") or "").startswith(marker)
        ]
        if len(matches) > 1:
            raise RuntimeError("quadchat contains duplicate messages for one delivery idempotency key")
        if matches:
            message = matches[0]
            if str(message.get("text") or "") != text:
                raise RuntimeError(
                    "quadchat idempotency marker already exists with different report text"
                )
        else:
            posted = http_json(
                endpoint,
                method="POST",
                payload={"speaker": args.actor, "audience": "all", "kind": "report", "text": text,
                         **({"project_id": pid} if pid else {})},
            )
            message = posted.get("message")
            if not isinstance(message, dict):
                raise ValueError("quadchat delivery response lacks a message object")
        if (message.get("speaker") != args.actor or message.get("text") != text
                or message.get("kind") != "report" or message.get("audience") != "all"
                or (pid and message.get("project_id") != pid)):
            raise ValueError("delivered message differs from the bound report or project")
        message_ref = str(message.get("id") or "").strip()
        if not message_ref:
            raise ValueError("quadchat delivery response lacks a message id")
        sublation_run.atomic_write_json(
            response_path,
            {
                "message_ref": message_ref,
                "sender_actor": args.actor,
                "report_body_hash": report_body_hash,
                "delivery_text_hash": delivery_text_hash,
            },
        )
    return 0


def attest_quadchat_receipt(args: argparse.Namespace) -> int:
    # Keep the old entry point so upgrades fail explicitly instead of silently accepting an event.
    raise ValueError("room messages cannot authorize promotion; use an authenticated host receipt")


def build_config(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()
    if not sublation_run.path_is_inside(output, run_dir):
        raise ValueError("ephemeral worker config must be written inside the run directory")
    candidate_root = Path(args.candidate_root).expanduser().resolve()
    candidate_root.mkdir(parents=True, exist_ok=True)
    script = sublation_orchestrate.builtin_runtime(run_dir, create=True)
    python = Path(sys.executable).resolve()
    executables = {
        "codex": discover_executable("codex", args.codex_bin),
        "claude-code": discover_executable("claude", args.claude_bin),
        "hermes": discover_executable("hermes", args.hermes_bin),
    }
    engines = {"codex": "codex", "claude-code": "claude", "hermes": "hermes"}
    run = sublation_run.load_run(run_dir)
    builder_actor = str(run["review_policy"]["roles"]["builder"])
    if builder_actor not in executables:
        raise ValueError(f"no local engine mapping for configured builder actor: {builder_actor}")
    workers: dict[str, Any] = {}
    for actor, executable in executables.items():
        workers[actor] = {
            "principal_id": f"{engines[actor]}:{Path(executable).resolve()}",
            "argv": [
                str(python),
                str(script),
                "worker",
                "--actor",
                actor,
                "--engine",
                engines[actor],
                "--executable",
                executable,
                "--candidate-root",
                str(candidate_root),
                "{request}",
                "{response}",
            ],
            "timeout_seconds": args.worker_timeout,
            "cwd": str(run_dir),
            "write_roots": [str(candidate_root)] if actor == builder_actor else [],
            "read_roots": [str(script.parent)],
            "network_access": True,
        }
    endpoint, sender, binding = project_delivery(args)
    config = {
        "workers": workers,
        "delivery": {
            "actor": sender,
            "channel": "quadchat",
            "authorized_reply_senders": sorted(set(args.authorized_reply_sender)),
            "argv": [
                str(python),
                str(script),
                "deliver-quadchat",
                "--actor",
                sender,
                "--endpoint", endpoint, *binding,
                "{request}",
                "{response}",
                "{report}",
            ],
            "timeout_seconds": args.delivery_timeout,
            "cwd": str(run_dir),
            "write_roots": [],
            "read_roots": [str(script.parent)],
            "network_access": True,
        },
    }
    sublation_run.atomic_write_json(output, config)
    return {"worker_config": str(output), "executables": executables}


def command_config(args: argparse.Namespace) -> int:
    print(json.dumps(build_config(args), ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    worker = sub.add_parser("worker", help="run one local model CLI against a worker request")
    worker.add_argument("--actor", required=True)
    worker.add_argument("--engine", choices=["codex", "claude", "hermes"], required=True)
    worker.add_argument("--executable", required=True)
    worker.add_argument("--candidate-root", required=True)
    worker.add_argument("--timeout", type=int, default=1800)
    worker.add_argument("request")
    worker.add_argument("response")
    worker.set_defaults(func=run_worker)

    deliver = sub.add_parser("deliver-quadchat", help="idempotently post one report to local quadchat")
    deliver.add_argument("--actor", required=True)
    deliver.add_argument("--project-id")
    deliver.add_argument("--room-root")
    deliver.add_argument("--endpoint")
    deliver.add_argument("request")
    deliver.add_argument("response")
    deliver.add_argument("report")
    deliver.set_defaults(func=deliver_quadchat)

    attest = sub.add_parser("attest-quadchat-receipt", help="removed in V6: room messages are not authorization")
    attest.add_argument("--run-dir", required=True)
    attest.add_argument("--event-id", required=True)
    attest.add_argument("--endpoint")
    attest.set_defaults(func=attest_quadchat_receipt)

    config = sub.add_parser("config", help="generate a run-local worker/delivery adapter config")
    config.add_argument("--run-dir", required=True)
    config.add_argument("--candidate-root", required=True)
    config.add_argument("--output", required=True)
    config.add_argument("--project")
    config.add_argument("--delivery-actor", choices=["codex", "hermes", "claude-code", "antigravity"])
    config.add_argument("--endpoint", help="explicit legacy loopback endpoint without project discovery")
    config.add_argument("--authorized-reply-sender", action="append", default=["user"])
    config.add_argument("--codex-bin")
    config.add_argument("--claude-bin")
    config.add_argument("--hermes-bin")
    config.add_argument("--worker-timeout", type=int, default=1800)
    config.add_argument("--delivery-timeout", type=int, default=60)
    config.set_defaults(func=command_config)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

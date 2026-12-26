#!/usr/bin/env python3
"""Start or resume a complete candidate-only Sublation run from one explicit intent."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import sublation_local_adapter
import sublation_orchestrate
import sublation_run


def default_roots() -> list[dict[str, str]]:
    candidates = (
        ("hermes", Path("~/.hermes/skills").expanduser()),
        ("codex", Path("~/.codex/skills").expanduser()),
        ("claude-code", Path("~/.claude/skills").expanduser()),
    )
    return [
        {"name": name, "path": str(path.resolve())}
        for name, path in candidates
        if path.is_dir()
    ]


def normalized_roots(roots: list[dict[str, str]]) -> list[dict[str, str]]:
    return sorted(
        [
            {"name": str(root["name"]), "path": str(Path(root["path"]).expanduser().resolve())}
            for root in roots
        ],
        key=lambda root: root["name"].casefold(),
    )


def resumable_run(
    runs_root: Path, intent: str, roots: list[dict[str, str]]
) -> Path | None:
    root = runs_root.expanduser().resolve()
    if not root.is_dir():
        return None
    expected_roots = normalized_roots(roots)
    matches: list[tuple[bool, str, Path]] = []
    for path in root.iterdir():
        if path.is_symlink() or not path.is_dir() or not (path / "run.json").is_file():
            continue
        try:
            raw = sublation_run.read_json(path / "run.json")
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if raw.get("intent") != intent:
            continue
        run = sublation_run.load_run(path)
        if normalized_roots(list(run.get("configured_roots") or [])) != expected_roots:
            continue
        # A finalized report is already an incremental baseline. Retry its existing
        # idempotent delivery before allowing a new run to consume that baseline.
        latest = run.get("latest_report")
        if not latest or not latest.get("delivery"):
            stamp = str(run.get("updated_at") or run.get("created_at") or "")
            matches.append((bool(latest), stamp, path))
    return max(matches)[2] if matches else None


def create_local_config(args: argparse.Namespace, run_dir: Path, output: Path) -> None:
    config_args = argparse.Namespace(
        run_dir=str(run_dir),
        candidate_root=str(Path(args.candidate_root).expanduser().resolve()),
        output=str(output),
        endpoint=args.endpoint,
        project=getattr(args, "project", None),
        delivery_actor=getattr(args, "delivery_actor", None),
        authorized_reply_sender=args.authorized_reply_sender,
        codex_bin=args.codex_bin,
        claude_bin=args.claude_bin,
        hermes_bin=args.hermes_bin,
        worker_timeout=args.worker_timeout,
        delivery_timeout=args.delivery_timeout,
    )
    sublation_local_adapter.build_config(config_args)


def check_legacy_destination(run_dir: Path, endpoint: str) -> None:
    """Check the previous destination before replacing the local adapter config."""
    saved = run_dir / "local-worker-config.json"
    if not saved.exists():
        if sublation_run.load_run(run_dir).get("worker_identities"):
            raise ValueError("cannot verify the original delivery endpoint for this run")
        return
    argv = sublation_run.read_json(saved).get("delivery", {}).get("argv", [])
    if (not isinstance(argv, list) or argv.count("--endpoint") != 1
            or "--project-id" in argv or "--room-root" in argv):
        raise ValueError("cannot verify the original delivery endpoint for this run")
    index = argv.index("--endpoint") + 1
    if index >= len(argv) or str(argv[index]).rstrip("/") != endpoint.rstrip("/"):
        raise ValueError("delivery endpoint differs from the original run; use the original endpoint")


def run_one_shot(args: argparse.Namespace) -> dict[str, Any]:
    runs_root = Path(args.runs_root).expanduser().resolve()
    roots = sublation_run.load_roots(args.root, args.roots_file) if (args.root or args.roots_file) else default_roots()
    if not roots:
        raise ValueError("no local skill roots were found; provide --root NAME=PATH")
    roles = None
    if getattr(args, "project", None):
        if args.worker_config:
            raise ValueError("--project uses the built-in project adapter; do not mix with --worker-config")
        endpoint, coordinator, binding = sublation_local_adapter.project_delivery(args)
        if coordinator not in {"codex", "hermes", "claude-code"}:
            raise ValueError("coordinator must be one of the configured worker engines")
        expected = dict(zip(binding[::2], binding[1::2]))
        health = sublation_local_adapter.http_json(endpoint.rsplit("/", 1)[0] + "/health")
        if (health.get("ok") is not True or health.get("runtime_version") != "6.0.0"
                or health.get("project_id") != expected["--project-id"]
                or health.get("room_root") != expected["--room-root"]):
            raise ValueError("live room identity or runtime version does not match the V6 project")
        roles = {"coordinator": coordinator}
        # Identical intents and skill roots must never resume another project's run.
        runs_root = runs_root / ("room-" + sublation_run.sha256(binding).split(":")[-1])
    elif getattr(args, "endpoint", None):
        if getattr(args, "delivery_actor", None) not in (None, "hermes"):
            raise ValueError("legacy --endpoint requires hermes as the delivery coordinator")
        if args.worker_config:
            raise ValueError("--endpoint cannot override a custom --worker-config delivery adapter")
        sublation_local_adapter.require_local_endpoint(args.endpoint)
    if args.run_id:
        run_dir = sublation_run.start_run(args.intent, runs_root, roots, args.run_id, role_actors=roles)
    else:
        run_dir = resumable_run(runs_root, args.intent, roots) or sublation_run.start_run(
            args.intent, runs_root, roots, role_actors=roles
        )
    if roles and sublation_run.load_run(run_dir)["review_policy"]["roles"]["coordinator"] != coordinator:
        raise ValueError("existing run coordinator differs from the selected project coordinator")
    if not roles and getattr(args, "endpoint", None):
        check_legacy_destination(run_dir, args.endpoint)
    config_path = Path(args.worker_config).expanduser().resolve() if args.worker_config else run_dir / "local-worker-config.json"
    if not args.worker_config or args.refresh_adapters or not config_path.is_file():
        create_local_config(args, run_dir, config_path)
    config = sublation_orchestrate.load_orchestrator_config(config_path)
    result = sublation_orchestrate.run_until_wait(
        run_dir,
        config["workers"],
        delivery=config["delivery"],
        max_steps=args.max_steps,
        lease_seconds=args.lease_seconds,
        max_releases=args.max_releases,
    )
    return {"run_dir": str(run_dir), "worker_config": str(config_path), **result}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--intent", required=True)
    parser.add_argument("--runs-root", default="~/.hermes/sublation/runs")
    parser.add_argument("--candidate-root", default="~/.hermes/sublation/candidates")
    parser.add_argument("--root", action="append", default=[])
    parser.add_argument("--roots-file")
    parser.add_argument("--run-id")
    parser.add_argument("--worker-config")
    parser.add_argument("--refresh-adapters", action="store_true")
    parser.add_argument("--project", help="project owning the delivery room")
    parser.add_argument("--delivery-actor", choices=["codex", "hermes", "claude-code"])
    parser.add_argument("--endpoint", help="explicit legacy loopback endpoint")
    parser.add_argument("--authorized-reply-sender", action="append", default=["user"])
    parser.add_argument("--codex-bin")
    parser.add_argument("--claude-bin")
    parser.add_argument("--hermes-bin")
    parser.add_argument("--worker-timeout", type=int, default=1800)
    parser.add_argument("--delivery-timeout", type=int, default=60)
    parser.add_argument("--max-steps", type=int, default=1000)
    parser.add_argument("--lease-seconds", type=int, default=2100)
    parser.add_argument("--max-releases", type=int, default=3)
    args = parser.parse_args()
    print(json.dumps(run_one_shot(args), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

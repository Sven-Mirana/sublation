"""Local fixtures only. No external agents, credentials or user rooms."""
import contextlib
import gzip
import io
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import context_upgrade as upgrade
import fourchat as cli


class ProjectRoomTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="fourchat ")
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name).resolve() / "测试 项目"
        self.project.mkdir()
        self.parser = cli.build_parser()
        self.room = Path(cli.initialize_room(self.args("init"))["room"])
        self.paths = cli.room_paths(self.room)

    def args(self, command, *args):
        return self.parser.parse_args([command, "--project", str(self.project), *args])

    def test_send_needs_agent(self):
        for extra in ([], ["--speaker", "user"], ["--speaker", "root"], ["--speaker", "system"]):
            with self.subTest(extra=extra), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.args("send", "--text", "test", *extra)
        with self.assertRaises(RuntimeError):
            cli.send_message(self.args("send", "--text", "test", "--speaker", "antigravity"))

    def test_inbox_oldest_unread_first_and_bounded_ack(self):
        messages = [dict(id=str(i), speaker="user", audience="all") for i in range(80)]
        self.paths["messages"].write_bytes(cli.encode_jsonl(messages))
        def inbox(*args):
            return cli.inbox_messages(self.args("inbox", "--agent", "codex", *args))
        first = inbox()
        self.assertEqual(first["messages"], messages[:50])
        self.assertEqual(first["remaining"], 30)
        self.assertFalse(first["acknowledged"])
        with self.assertRaises(RuntimeError):
            inbox("--ack-through", "79")
        inbox("--ack-through", "49")
        self.assertEqual(inbox("--ack")["messages"], messages[50:])
        self.assertEqual(inbox()["count"], 0)

    def test_classic_call_prevents_archive(self):
        with (self.room / "data/.classic-call.lock").open("a+") as handle:
            cli.fcntl.flock(handle.fileno(), cli.fcntl.LOCK_SH)
            with self.assertRaises(RuntimeError):
                cli.archive_room(self.args("archive"))
        self.assertTrue(cli.archive_room(self.args("archive"))["ok"])

    def test_archive_pending_and_settled_journal(self):
        question = dict(id="q1", speaker="user", room_live=1, seats=["claude-code"])
        cli.append_jsonl(self.paths["messages"], question)
        events = self.room / "data/room-live.v1.jsonl"
        for event in ("running", "error", "retry", "close"):
            cli.append_jsonl(events, dict(id="q1", seat="claude-code", event=event))
            if event in ("running", "retry"):
                with self.assertRaises(RuntimeError):
                    cli.archive_room(self.args("archive"))
                self.assertFalse(any(self.paths["archives"].iterdir()))
        for expected in (events.read_bytes(), b""):
            result = cli.archive_room(self.args("archive"))
            archived = Path(result["archive"]) / "room-live.v1.jsonl.gz"
            self.assertEqual(gzip.decompress(archived.read_bytes()), expected)
            self.assertTrue(events.read_bytes())

    def test_room_version_customizations_and_rollback(self):
        self.assertEqual((self.room / ".gitignore").read_text().strip(), "*")
        config = cli.room_config(self.room)
        self.assertEqual(config["runtime_version"], "6.0.0")
        self.assertEqual(len(config["runtime_sha256"]), len(upgrade.LIVE))
        self.assertFalse(upgrade.plan(self.room, cli.TEMPLATE_ROOT))
        history = self.paths["messages"].read_bytes()
        # Synthetic prior template differs in a file previously skipped by partial upgrades.
        seat = self.room / "seat_clients.py"
        original = seat.read_bytes()
        seat.write_bytes(original + b"\n# custom\n")
        with self.assertRaises(RuntimeError):
            upgrade.plan(self.room, cli.TEMPLATE_ROOT)
        before = seat.read_bytes()
        old = config.pop("runtime_sha256")
        config.pop("runtime_version")
        cli.atomic_write_json(self.paths["config"], config)
        old[seat.name] = cli.sha256_file(seat)
        with patch.object(upgrade, "KNOWN_LIVE", (old,)):
            changes = upgrade.plan(self.room, cli.TEMPLATE_ROOT)
            backup = upgrade.backup(self.room, changes)
            upgrade.apply(self.room, changes, backup)
            self.assertEqual(seat.read_bytes(), original)
            self.assertFalse(upgrade.plan(self.room, cli.TEMPLATE_ROOT))
            upgrade.restore(self.room, backup)
        self.assertEqual(seat.read_bytes(), before)
        self.assertEqual(self.paths["messages"].read_bytes(), history)

    def test_classic_upgrade_without_changing_messages(self):
        for rel in upgrade.LIVE:
            if rel not in ("app/index.html", "app/app.js", "app/styles.css", "server.py"):
                (self.room / rel).unlink()
        (self.room / "live-bindings.json").unlink()
        config = cli.room_config(self.room)
        for k in ("runtime_version", "runtime_sha256", "room_ui"):
            config.pop(k)
        cli.atomic_write_json(self.paths["config"], config)
        history = self.paths["messages"].read_bytes()
        with patch.object(upgrade, "KNOWN_CLASSIC", {k: cli.sha256_file(self.room/k) for k in upgrade.KNOWN_CLASSIC}):
            changes = upgrade.plan(self.room, cli.TEMPLATE_ROOT)
            backup = upgrade.backup(self.room, changes)
            upgrade.apply(self.room, changes, backup)
            self.assertFalse(upgrade.plan(self.room, cli.TEMPLATE_ROOT))
            upgrade.restore(self.room, backup)
        self.assertFalse((self.room / "room_live.py").exists())
        self.assertEqual(self.paths["messages"].read_bytes(), history)

    def test_interrupted_update_restores_exact_files(self):
        before = self.paths["config"].read_bytes()
        changes = {"config.json": before + b"\n", ".gitignore": b"# room\n*\n"}
        base = upgrade.backup(self.room, changes)
        write = upgrade.replace_file

        def interrupt(path, raw, mode):
            if path.name == ".gitignore":
                raise OSError("interrupted")
            write(path, raw, mode)

        with patch.object(upgrade, "replace_file", interrupt), self.assertRaises(OSError):
            upgrade.apply(self.room, changes, base)
        self.assertEqual(self.paths["config"].read_bytes(), before)
        self.assertEqual((self.room / ".gitignore").read_bytes(), b"*\n")

    def test_two_authenticated_projects_no_cross_delivery(self):
        # Only a queued agent note. No independent consultation or adapter calls.
        env = dict(PATH=os.defpath, HOME=str(self.project.parent),
                   FOURCHAT_BRIDGE_TOKEN="local-synthetic-bridge")

        def call(project, command, *args):
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(cli.SKILL_ROOT/"scripts/fourchat.py"),
                 command, "--project", str(project), "--json", *args], env=env,
                text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)

        other = self.project.parent / "对照 群"
        other.mkdir()
        ports = set()
        for project in (self.project, other):
            if project == other:
                call(other, "init", "--roster", "antigravity")
            self.addCleanup(call, project, "stop")
            ports.add(call(project, "start")["health"]["port"])
            v = call(project, "verify-live", "--require-context")
            self.assertEqual(v["runtime_version"], "6.0.0")
            self.assertEqual(v["navigation"], ["项目群聊", "找回窗口", "原话影子", "双窗接手"])
        self.assertEqual(len(ports), 2)
        call(self.project, "send", "--speaker", "codex", "--to", "claude-code", "--text", "test")
        self.assertFalse(call(self.project, "restart")["context_updated"])
        for project, expected in ((self.project, ["test"]), (other, [])):
            items = call(project, "inbox", "--agent", "claude-code")["messages"]
            self.assertEqual([m["text"] for m in items if m["speaker"] == "codex"], expected)

    def test_project_mismatch(self):
        config = cli.room_config(self.room)
        config["project_root"] = str(self.project.parent)
        cli.atomic_write_json(self.paths["config"], config)
        with self.assertRaises(RuntimeError):
            cli.inbox_messages(self.args("inbox", "--agent", "codex"))


if __name__ == "__main__":
    unittest.main()

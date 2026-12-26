"""End-to-end delivery uses synthetic workers, two disposable rooms and a test token."""
import json
import os
from pathlib import Path
import secrets
import unittest
from unittest.mock import patch

import fourchat
import sublation_one_shot
import sublation_run
import test_sublation_local_adapter as fixtures


class LiveDeliveryTests(unittest.TestCase):
    setUp = fixtures.SublationLocalAdapterTests.setUp
    tearDown = fixtures.SublationLocalAdapterTests.tearDown
    one_shot_args = fixtures.SublationLocalAdapterTests.one_shot_args

    def test_actual_delivery_with_token_and_no_hermes_seat(self):
        parser = fourchat.build_parser()
        with patch.dict(os.environ, {"FOURCHAT_BRIDGE_TOKEN": secrets.token_hex(24)}):
            rooms = []
            try:
                for i in range(2):
                    project = self.tmp.resolve() / f"project {i}"
                    project.mkdir()
                    common = ["--project", str(project), "--json"]
                    fourchat.initialize_room(parser.parse_args(["init", *common, "--roster", "antigravity"]))
                    start = parser.parse_args(["start", *common])
                    fourchat.start_room(start)
                    rooms.append((project, common, start.launched))
                args = self.one_shot_args("real-room-delivery")
                args.project = str(rooms[0][0])
                args.endpoint = None
                result = sublation_one_shot.run_one_shot(args)
                self.assertEqual(result["state"], "USER_DECISION_REQUIRED")
                report = sublation_run.read_json(Path(result["run_dir"]) / "report-v1.json")
                self.assertEqual(report["delivery"][0]["sender_actor"], "codex")
                for i, (project, _, process) in enumerate(rooms):
                    feed = project / ".four-party-chat/data/messages.jsonl"
                    messages = [json.loads(line) for line in feed.read_text().splitlines()]
                    posts = [m for m in messages if m["kind"] == "report"]
                    self.assertEqual(len(posts), 1 if i == 0 else 0)
                    if posts:
                        self.assertEqual(report["delivery"][0]["delivery_text_hash"],
                                         sublation_run.sha256(posts[0]["text"].encode()))
                    self.assertNotIn(report["approval_code"], feed.read_text())
                    self.assertNotIn(os.environ["FOURCHAT_BRIDGE_TOKEN"], feed.read_text())
            finally:
                for _, common, process in rooms:
                    fourchat.stop_room(parser.parse_args(["stop", *common]))
                    process.wait(timeout=5)

    def test_default_install_runtime_and_snapshot_integrity(self):
        import shutil
        import subprocess
        import sys
        import sublation_orchestrate
        home = self.tmp.resolve() / "clean home"
        install = home / ".codex/skills/fixture"
        scripts = install / "scripts"
        scripts.mkdir(parents=True)
        (install / "SKILL.md").write_text("before\n")
        taxonomy = Path("references/skill-routing-taxonomy-v1.json")
        (install / "references").mkdir()
        shutil.copyfile(Path(__file__).resolve().parents[1] / taxonomy, install / taxonomy)
        for name in (*sublation_orchestrate.BUILTIN_FILES, "sublation_one_shot.py"):
            shutil.copyfile(Path(__file__).with_name(name), scripts / name)
        command = [sys.executable, "-B", str(scripts / "sublation_one_shot.py"),
                   "--intent", "把现有技能 sublation 一下吧", "--endpoint", self.endpoint]
        for key, exe in self.executables.items():
            command.extend([f"--{key}-bin", str(exe)])
        result = subprocess.run(command, cwd=home, capture_output=True, text=True, timeout=60,
            env={"HOME": str(home), "PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        run = json.loads(result.stdout)
        self.assertEqual(run["worker_steps_executed"], 6)
        self.assertEqual(self.room_state.posts, 1)
        report = sublation_run.read_json(Path(run["run_dir"]) / "report-v1.json")
        self.assertEqual(report["items"][0]["status"], "APPROVAL_READY")
        self.assertEqual((install / "SKILL.md").read_text(), "before\n")
        root = Path(run["run_dir"])
        script = sublation_orchestrate.builtin_runtime(root)
        self.assertFalse(script.is_relative_to(install))
        script.chmod(0o600)
        script.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "snapshot differs"):
            sublation_orchestrate.builtin_runtime(root)


class InventoryTests(unittest.TestCase):
    def test_routing_examples_are_not_installed_skills(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("sublation", "other"):
                skill = root / name
                profile = skill / "fixtures/skill-routing/profiles/example"
                profile.mkdir(parents=True)
                (profile / "SKILL.md").write_text("example\n")
                (skill / "SKILL.md").write_text("actual\n")
            scripts = root / "sublation/scripts"
            scripts.mkdir()
            for filename in ("sublation_run.py", "skill_router.py"):
                (scripts / filename).touch()
            items = sublation_run.discover_skills([{"name": "installed", "path": str(root)}])
            self.assertEqual({item["relative_path"] for item in items},
                             {"sublation", "other", "other/fixtures/skill-routing/profiles/example"})

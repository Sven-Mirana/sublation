"""A failed project delivery must resume the exact report on a plain one-shot retry."""
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

import sublation_local_adapter as adapter
import sublation_one_shot as one_shot
import sublation_run as ledger
import test_sublation_local_adapter as fixtures


class DeliveryResumeTests(unittest.TestCase):
    def setUp(self):
        # The existing local adapter fixture supplies synthetic engines and a loopback room.
        fx = fixtures.SublationLocalAdapterTests()
        fx.setUp()
        def cleanup():
            # The adapter's code snapshot is deliberately read-only.
            for folder in fx.tmp.glob("runs/**/builtin-runtime-*"):
                if folder.is_dir() and not folder.is_symlink():
                    folder.chmod(0o700)
            shutil.rmtree(fx.tmp)

        self.addCleanup(cleanup)
        self.addCleanup(fx.tearDown)
        self.fx = fx
        self.args = fx.one_shot_args(None)
        self.args.project = str(fx.tmp.resolve())
        self.args.endpoint = None
        room = fx.tmp.resolve() / ".four-party-chat"
        (room / "data").mkdir(parents=True)
        ledger.atomic_write_json(room / "config.json", {
            "project_id": "test-room", "project_root": self.args.project,
            "host": "127.0.0.1", "port": fx.server.server_port})
        ledger.atomic_write_json(room / "data/session.json", {
            "project_id": "test-room", "participants": ["user", "codex", "hermes", "claude-code"]})
        self.health = {"ok": True, "runtime_version": "6.0.0", "project_id": "test-room",
                       "room_root": str(room)}

    def test_project_preflight_before_creating_a_run(self):
        with patch.object(adapter, "http_json", side_effect=RuntimeError("offline")) as get:
            with self.assertRaisesRegex(RuntimeError, "offline"):
                one_shot.run_one_shot(self.args)
            get.assert_called_once_with(self.fx.endpoint.rsplit("/", 1)[0] + "/health")
        for key, wrong in (("project_id", "other"), ("room_root", "other"),
                           ("runtime_version", "5.0.0"), ("ok", False)):
            with self.subTest(key=key), patch.object(adapter, "http_json",
                    return_value={**self.health, key: wrong}), self.assertRaises(ValueError):
                one_shot.run_one_shot(self.args)
        self.assertFalse(Path(self.args.runs_root).exists())
        self.assertEqual(self.fx.room_state.posts, 0)

    def test_legacy_endpoint_rejects_non_coordinator_before_start(self):
        self.args.project = None
        self.args.endpoint = self.fx.endpoint
        self.args.delivery_actor = "codex"
        with self.assertRaisesRegex(ValueError, "hermes"):
            one_shot.run_one_shot(self.args)
        self.assertFalse(Path(self.args.runs_root).exists())

    def test_legacy_automatic_and_explicit_retry_cannot_redirect(self):
        self.args.project = None
        self.args.endpoint = self.fx.endpoint
        self.args.run_id = "legacy-run"
        with patch.object(one_shot.sublation_orchestrate, "deliver_report",
                          side_effect=RuntimeError("delivery interrupted")):
            with self.assertRaisesRegex(RuntimeError, "delivery interrupted"):
                one_shot.run_one_shot(self.args)
        self.args.endpoint = "http://127.0.0.1:1/api/messages"
        for run_id in ("legacy-run", None):
            self.args.run_id = run_id
            with self.assertRaisesRegex(ValueError, "endpoint differs"):
                one_shot.run_one_shot(self.args)
        self.assertEqual(self.fx.room_state.posts, 0)
        self.args.endpoint = self.fx.endpoint
        result = one_shot.run_one_shot(self.args)
        self.assertEqual(Path(result["run_dir"]).name, "legacy-run")
        self.assertEqual(result["worker_steps_executed"], 0)
        self.assertEqual(self.fx.room_state.posts, 1)

    def test_retry_without_run_id_delivers_the_same_pending_approval(self):
        handler = self.fx.server.RequestHandlerClass
        get = handler.do_GET
        health = self.health

        def serve(request):
            if request.path == "/api/health":
                request.send_payload(health)
            else:
                get(request)

        with patch.object(handler, "do_GET", serve), patch.object(
                ledger, "make_run_id", side_effect=["first-run", "second-run"]):
            with patch.object(one_shot.sublation_orchestrate, "deliver_report",
                              side_effect=RuntimeError("delivery interrupted")):
                with self.assertRaisesRegex(RuntimeError, "delivery interrupted"):
                    one_shot.run_one_shot(self.args)
            report_path, = Path(self.args.runs_root).glob("room-*/*/report-v1.json")
            first = ledger.read_json(report_path)
            self.assertEqual(len(first["approval_items"]), 1)
            self.assertFalse(first["delivery"])
            result = one_shot.run_one_shot(self.args)
        self.assertEqual(Path(result["run_dir"]), report_path.parent.resolve())
        self.assertEqual(result["worker_steps_executed"], 0)
        self.assertEqual(self.fx.room_state.posts, 1)
        delivered = ledger.read_json(report_path)
        self.assertEqual(delivered["report_hash"], first["report_hash"])
        self.assertEqual(len(delivered["delivery"]), 1)
        run = ledger.load_run(report_path.parent)
        self.assertIsNone(one_shot.resumable_run(report_path.parent.parent, self.args.intent,
                                                 run["configured_roots"]))


if __name__ == "__main__":
    unittest.main()

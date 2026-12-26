"""V6 project-room contracts with synthetic history and a stub consultation backend."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid


TEMPLATE = Path(__file__).resolve().parents[1] / "assets/room-template"


@unittest.skipUnless(os.name == 'posix', 'The project room uses POSIX locks')
class V6RoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="v6 project 验收 ")
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        cls.room = root / ".four-party-chat"
        shutil.copytree(TEMPLATE, cls.room)
        data = cls.room / "data"
        data.mkdir()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cfg = dict(project_root=str(root), project_id="demo", host="127.0.0.1",
                   port=cls.port, created_at="demo")
        session = dict(project_id="demo", room_name="fixture", created_at="demo",
                       participants=["user", "codex", "claude-code", "antigravity"])
        (cls.room / "config.json").write_text(json.dumps(cfg))
        (data / "session.json").write_text(json.dumps(session))
        (data / "context.json").write_text("{}")
        cls.secret = uuid.uuid4().hex
        # No executable lookup and no native history access in this fixture.
        stub = """
import json, sys, runpy, uuid
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
import room_live
# A local-only room must start with DNS unavailable.
from unittest.mock import patch
no_dns = patch("socket.getfqdn", side_effect=AssertionError("unexpected DNS request"))
no_dns.start()
failed=[]
def fake(seat,prompt):
    if prompt.endswith("retry demo") and not failed:
        failed.append(True)
        raise room_live.clients.SeatError("failed","fixture unavailable")
    return dict(returncode=0,session=str(uuid.uuid4()),text=prompt,model='fixture')
room_live.clients.run = fake
room_live.clients.inspect_native = lambda *args: {}
Path('live-bindings.json').write_text(json.dumps(dict(identity=room_live.binding(Path.cwd()))))
runpy.run_path('server.py',run_name='__main__')
"""
        proc = subprocess.Popen([sys.executable, "-I", "-B", "-c", stub], cwd=cls.room,
                                env={"HOME": str(root), "PATH": "", "FOURCHAT_BRIDGE_TOKEN": cls.secret},
                                stdout=subprocess.DEVNULL)
        cls.addClassCleanup(proc.wait, 5)
        cls.addClassCleanup(proc.terminate)
        for _ in range(120):
            if proc.poll() is not None:
                raise AssertionError("fixture server did not start")
            try:
                status, live = cls.api("live")
            except OSError:
                time.sleep(.05)
                continue
            if status == 200:
                cls.live = live
                break
        else:
            raise AssertionError("fixture server not ready")

    @classmethod
    def api(cls, path, body=None, auth=True, **extra_headers):
        headers = {"Content-Type": "application/json", **extra_headers}
        if auth:
            headers["Authorization"] = "Bearer " + cls.secret
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=5)
        try:
            raw = json.dumps(body).encode() if body is not None else None
            conn.request("POST" if raw else "GET", "/api/" + path, raw, headers)
            res = conn.getresponse()
            return res.status, json.loads(res.read())
        finally:
            conn.close()

    def test_bridge_covers_every_read(self):
        for name in ["snapshot", "messages", "health", "live", "inbox"]:
            with self.subTest(name=name):
                self.assertEqual(self.api(name, auth=False)[0], 401)
                status, result = self.api(name)
                self.assertEqual(status, 200)
                self.assertNotIn(self.secret, json.dumps(result))
        self.assertEqual(self.api("health")[1]["runtime_version"], "6.0.0")
        self.assertEqual(self.live["runtime_version"], "6.0.0")
        self.assertEqual(self.api("live", Origin="https://example.invalid")[0], 401)

    def test_agent_commands_cannot_post_as_user(self):
        for who in [None, "user", "system", "unknown"]:
            with self.subTest(speaker=who):
                self.assertGreaterEqual(self.api("messages", dict(speaker=who, text="test"))[0], 400)
        self.assertGreaterEqual(self.api("classic/send", dict(text="no token"))[0], 400)
        self.assertEqual(self.api("classic/send", dict(text="UI"), **{"X-Room-Token":self.live["token"]})[0], 200)

    def test_first_unread_page(self):
        old = self.api("inbox")[1]["messages"]
        for i in range(4):
            self.assertEqual(self.api("messages", dict(speaker="claude-code", text=f"page-{i}"))[0], 200)
        page = self.api("inbox?limit=2")[1]
        self.assertEqual(len(page["messages"]), 2)
        self.assertEqual(page["remaining"], len(old)+2)
        self.assertEqual([m["text"] for m in page["messages"]],
                         ([m["text"] for m in old] + ["page-0", "page-1"])[:2])

    def test_context_consent_preview_and_pause(self):
        headers = {"X-Room-Token": self.live["token"]}
        for i in range(26):
            self.api("messages", dict(speaker="codex", text="public%02d" % i))
        self.api("messages", dict(speaker="codex", audience="claude-code", text="private fixture"))
        offer = self.api("live")[1]["context_offer"]
        self.assertEqual([s["text"] for s in offer], ["public%02d" % i for i in range(2,26)])
        request = dict(room_id=self.live["room_id"], project_id="demo", task="demo",
                       client_id=str(uuid.uuid4()), seats=["claude-code"], text="test ask",
                       context_ids=[s["id"] for s in offer],
                       context_hashes=[s["preview_sha256"] for s in offer])
        self.assertEqual(self.api("live/ask", request, **headers)[0], 403)
        request["context_consent"] = True
        stale = dict(request, context_hashes=["edited"]*len(offer))
        self.assertEqual(self.api("live/ask", stale, **headers)[0], 409)
        pause = self.room / '.context-paused'
        pause.mkdir()
        try:
            self.assertEqual(self.api("live/ask", request, **headers)[0], 409)
        finally:
            pause.rmdir()
        self.api("messages", dict(speaker="codex", text="after preview"))
        code, saved = self.api("live/ask", request, **headers)
        self.assertEqual(code, 200)
        self.assertTrue(self.api("live/ask", request, **headers)[1]["replayed"])
        for _ in range(100):
            rows = self.api("live")[1]["messages"]
            replies = [m["text"] for m in rows if m.get("in_reply_to") == saved["message"]["id"]]
            if replies:
                break
            time.sleep(.02)
        self.assertEqual(len(replies), 1)
        self.assertIn("public25", replies[0])
        self.assertNotIn("private fixture", replies[0])
        self.assertNotIn("after preview", replies[0])
        self.assertNotIn("public01", replies[0])

    def test_report_delivery_across_archive_and_racing_posts(self):
        payload = dict(project_id="demo", speaker="codex", audience="all", kind="report",
                       text="[sublation-delivery:demo]\nreport body\n")
        with ThreadPoolExecutor(max_workers=4) as pool:
            posted = list(pool.map(lambda _: self.api("messages", payload), range(4)))
        self.assertEqual([code for code,_ in posted], [200]*4)
        original = posted[0][1]["message"]
        self.assertEqual(len({row["message"]["id"] for _,row in posted}), 1)
        self.assertEqual(original["text"], payload["text"])
        epoch = {"active_after_message_id":original["id"]}
        (self.room / "data/context.json").write_text(json.dumps(epoch))
        self.assertEqual(self.api("messages")[1]["messages"], [])
        self.assertEqual(self.api("messages", payload)[1]["message"], original)
        for change in [dict(text=payload["text"].rstrip()), dict(speaker="claude-code"),
                       dict(audience="claude-code"), dict(project_id="other")]:
            with self.subTest(change=change):
                self.assertGreaterEqual(self.api("messages", dict(payload, **change))[0], 400)
        self.assertEqual(self.api("messages")[1]["messages"], [])

    def test_retry_preserves_original_context_and_epoch(self):
        headers = {"X-Room-Token": self.live["token"]}
        _, old = self.api("messages", dict(speaker="codex", text="archived item"))
        epoch = {"active_after_message_id": old["message"]["id"]}
        (self.room / "data/context.json").write_text(json.dumps(epoch))
        self.assertEqual(self.api("live")[1]["context_offer"], [])
        self.api("messages", dict(speaker="codex", text="keep in retry"))
        offer = self.api("live")[1]["context_offer"]
        self.assertEqual(len(offer), 1)
        ident = dict(room_id=self.live["room_id"], project_id="demo")
        request = dict(ident, task="retry", client_id=str(uuid.uuid4()), seats=["claude-code"],
                       text="retry demo", context_consent=True, context_ids=[offer[0]["id"]],
                       context_hashes=[offer[0]["preview_sha256"]])
        code, result = self.api("live/ask", request, **headers)
        self.assertEqual(code, 200)
        qid = result["message"]["id"]

        def wait_for(status):
            for _ in range(100):
                snap = self.api("live")[1]
                job = snap["requests"][0]["jobs"]["claude-code"]
                if job["status"] == status:
                    return snap
                time.sleep(.02)
            self.fail(f"failed to reach {status}")

        wait_for("failed")
        self.api("messages", dict(speaker="codex", text="exclude from retry"))
        retry = dict(ident, id=qid, seat="claude-code", version=1)
        self.assertEqual(self.api("live/retry", retry, **headers)[0], 403)
        retry["context_consent"] = True
        self.assertEqual(self.api("live/retry", retry, **headers)[0], 200)
        result = wait_for("replied")
        reply = result["messages"][-1]
        self.assertEqual(reply["attempt"], 2)
        self.assertIn("keep in retry", reply["text"])
        self.assertNotIn("archived item", reply["text"])
        self.assertNotIn("exclude from retry", reply["text"])


class V6SeatTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("room_test_clients", TEMPLATE / "seat_clients.py")
        self.clients = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.clients)

    def test_cli_uses_stdin_and_restricted_environment(self):
        env = {"PATH": "", "FOURCHAT_BRIDGE_TOKEN":"secret", "UNRELATED_KEY":"fixture",
               "FOURCHAT_AGY_MODEL":"demo", "HOME":str(Path.home())}
        for exe in ["HERMES", "CLAUDE", "AGY"]:
            env["FOURCHAT_"+exe+"_BIN"] = sys.executable
        with patch.dict(os.environ, env, clear=True):
            for seat in ("claude-code", "hermes", "antigravity"):
                with self.subTest(seat=seat):
                    args, data = self.clients._command(seat, "question fixture", "/tmp")
                    self.assertEqual(data, "question fixture")
                    self.assertNotIn(data, args)
                    if seat=="antigravity":
                        self.assertIn("demo", args)
                    safe = self.clients.child_env("/tmp")
                    self.assertNotIn("FOURCHAT_BRIDGE_TOKEN", safe)
                    self.assertNotIn("UNRELATED_KEY", safe)

    def test_project_local_launcher_is_never_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            fake = root / "claude"
            fake.write_text("not an executable")
            fake.chmod(0o700)
            with patch.object(self.clients, "_PROJECT", root), patch.dict(
                    os.environ, {"FOURCHAT_CLAUDE_BIN": str(fake)}, clear=True):
                with self.assertRaises(self.clients.SeatError) as exc:
                    self.clients.executable("claude-code")
            self.assertEqual(exc.exception.code, "unavailable")

    def test_unknown_auth_timeout_and_quota(self):
        for diagnostic, status in [("not logged in","unavailable"), ("429","limit"),
                                   ("timed out", "timeout"), ("unrecognized", "failed")]:
            with self.subTest(status=status), self.assertRaises(self.clients.SeatError) as exc:
                self.clients._failed(diagnostic)
            self.assertEqual(exc.exception.code, status)
        with patch.dict(os.environ, {"FOURCHAT_CLAUDE_BIN":"./claude"}, clear=True):
            with self.assertRaises(self.clients.SeatError) as exc:
                self.clients.run("claude-code", "demo")
            self.assertEqual(exc.exception.code, "unavailable")

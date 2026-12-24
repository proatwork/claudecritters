import hashlib
import json
import os
import shutil
import signal
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from activity import (EXCERPT_TAIL_BYTES, MAX_ACTIVITY_LENGTH, MAX_EXCERPT_LENGTH, TAIL_BYTES, SILENT_SUBAGENT_SECONDS,
                      current_activity, current_excerpt, current_excerpt_time, finished_step, last_message_time, running_subagents)
from certificate import fingerprint, new_certificate, tls_context
from chats import FRESH_SECONDS, UNREAD_SECONDS, WORKING_SECONDS, ChatTracker, poll_chats_once
from claude_cache import BLOBS_DIR, ChatFile, decompress, find_records, read_document
from conversations import (FINISHED_SECONDS, POLL_SECONDS, ConversationTracker, list_sessions, poll_forever,
                           poll_once)
from demo import (ACTIVITIES, DEMO_COMMAND, EXCERPT_TURN_SECONDS, EXCERPTS, OTHER_SESSIONS, SCENES, demo_excerpt_time,
                  demo_subagents, play_scene, show_scene)
from opener import find_app, open_chat, open_conversation
from pairing import (MAX_TRIES, PRIME, Pairing, base_for, is_pin, seal, shared_key, xor_with_pad)
from permissions import (ALLOW, ANSWER_SETTLES_SECONDS, DECIDE_KEY, DENY, HOOK_GONE_SECONDS, HOOK_KEY, NOT_WAITING_SECONDS, MAX_TEXT_LENGTH, VIEW_KEY,
                         PermissionDesk, derive_key, describe, sign_decision, sign_open, sign_receipt,
                         visible)
from seen import CLAUDE_BUNDLE_ID, is_seen
from server import (DEFAULT_HIDE_IDLE_DAYS, MAX_BODY_BYTES, SECONDS_PER_DAY, DashboardServer, add_folder_to_path, find_claude, load_access_code,
                    load_certificate, load_pin, make_handler, shell_path)
from usage import REFRESH_SECONDS, UsageRefresher, read_limits

SERVER = Path(__file__).resolve().parent / "server.py"
HOOK = Path(__file__).resolve().parent / "ask_phone.py"
CAPTURE = Path(__file__).resolve().parent.parent / "collector" / "capture.sh"


def window(used, resets):
    return {"used_percentage": used, "resets_at": resets}


class TempDirTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data_dir = Path(temp.name)
        self.limits_file = self.data_dir / "limits.json"


class CaptureTest(TempDirTest):
    def capture(self, payload):
        text = payload if isinstance(payload, str) else json.dumps(payload)
        subprocess.run(["bash", str(CAPTURE), str(self.data_dir)], input=text, text=True,
                       check=True, stderr=subprocess.DEVNULL)

    def capture_limits(self, **windows):
        self.capture({"cwd": "/secret", "rate_limits": windows})

    def saved(self):
        return json.loads(self.limits_file.read_text())["windows"]

    def assert_window(self, key, used, resets):
        saved = self.saved()[key]
        self.assertEqual((saved["used_percentage"], saved["resets_at"]), (used, resets))

    def age_saved(self):
        data = json.loads(self.limits_file.read_text())
        for value in data["windows"].values():
            value["captured_at"] = 1
        self.limits_file.write_text(json.dumps(data))

    def test_saves_only_limits(self):
        self.capture_limits(five_hour=window(12.5, 100), seven_day=window(3, 900))
        self.assert_window("five_hour", 12.5, 100)
        self.assert_window("seven_day", 3, 900)
        self.assertNotIn("secret", self.limits_file.read_text())

    def test_no_limits_or_bad_input_keeps_saved_file(self):
        self.capture_limits(five_hour=window(5, 100))
        before = self.limits_file.read_text()
        for payload in ({"cwd": "/x"}, {"rate_limits": {}}, "not json", ""):
            with self.subTest(payload=payload):
                self.capture(payload)
                self.assertEqual(self.limits_file.read_text(), before)
        self.assertEqual([p.name for p in self.data_dir.iterdir()], ["limits.json"])

    def test_missing_window_is_kept(self):
        self.capture_limits(five_hour=window(5, 100), seven_day=window(3, 900))
        self.capture_limits(five_hour=window(6, 100))
        self.assert_window("five_hour", 6, 100)
        self.assert_window("seven_day", 3, 900)

    def test_stale_reading_is_ignored_and_keeps_its_time(self):
        self.capture_limits(five_hour=window(50, 200))
        self.age_saved()
        for stale in (window(40, 200), window(99, 100)):
            with self.subTest(stale=stale):
                self.capture_limits(five_hour=stale)
                self.assert_window("five_hour", 50, 200)
                self.assertEqual(self.saved()["five_hour"]["captured_at"], 1)

    def test_unchanged_reading_refreshes_its_time(self):
        self.capture_limits(five_hour=window(50, 200))
        self.age_saved()
        self.capture_limits(five_hour=window(50, 200))
        self.assertGreater(self.saved()["five_hour"]["captured_at"], 1)

    def test_less_precise_reading_refreshes_the_time(self):
        self.capture_limits(five_hour=window(28.000000000000004, 200))
        self.age_saved()
        self.capture_limits(five_hour=window(28, 200))
        self.assertGreater(self.saved()["five_hour"]["captured_at"], 1)

    def test_new_period_replaces_higher_percentage(self):
        self.capture_limits(five_hour=window(90, 100))
        self.capture_limits(five_hour=window(1, 200))
        self.assert_window("five_hour", 1, 200)

    def test_recovers_from_corrupt_or_old_format_file(self):
        for content in ("{broken", "", '{"captured_at": 1, "rate_limits": {}}'):
            with self.subTest(content=content):
                self.limits_file.write_text(content)
                self.capture_limits(five_hour=window(5, 100))
                self.assert_window("five_hour", 5, 100)


def session(status, session_id="a", **extra):
    return {"sessionId": session_id, "cwd": "/home/me/project", "name": "Fix login", "status": status, **extra}


class ConversationTrackerTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        self.tracker = ConversationTracker(clock=lambda: self.now)

    def state_after(self, *statuses):
        for status in statuses:
            self.now += 10
            self.tracker.update([session(status)])
        return self.tracker.snapshot()[0]["state"]

    def test_unavailable_until_first_update_and_after_failure(self):
        self.assertIsNone(self.tracker.snapshot())
        self.tracker.update([])
        self.assertEqual(self.tracker.snapshot(), [])
        self.tracker.mark_unavailable()
        self.assertIsNone(self.tracker.snapshot())

    def test_waiting_conversation(self):
        self.tracker.update([session("waiting", waitingFor="input needed")])
        self.assertEqual(self.tracker.snapshot(), [{
            "id": "a", "name": "Fix login", "folder": "project", "state": "waiting",
            "reason": "input needed", "since": 1000,
        }])

    def test_blocked_background_session_is_waiting(self):
        self.tracker.update([session("idle", kind="background", state="blocked")])
        self.assertEqual(self.tracker.snapshot()[0]["state"], "waiting")

    def test_states(self):
        self.assertEqual(self.state_after("idle"), "idle")
        self.assertEqual(self.state_after("busy"), "working")
        self.assertEqual(self.state_after("idle"), "finished")
        self.assertEqual(self.state_after("busy", "waiting", "idle"), "finished")
        self.assertEqual(self.state_after("something new"), "finished")

    def test_finished_goes_idle_after_a_while(self):
        self.state_after("busy", "idle")
        finished_at = self.now
        self.now = finished_at + FINISHED_SECONDS - 1
        self.tracker.update([session("idle")])
        self.assertEqual(self.tracker.snapshot()[0]["state"], "finished")
        self.now = finished_at + FINISHED_SECONDS
        self.tracker.update([session("idle")])
        self.assertEqual(self.tracker.snapshot()[0]["state"], "idle")
        self.assertEqual(self.state_after("idle"), "idle")

    def test_since_only_moves_when_state_changes(self):
        self.state_after("busy")
        started = self.now
        self.state_after("busy", "busy")
        self.assertEqual(self.tracker.snapshot()[0]["since"], started)
        self.state_after("waiting")
        self.assertEqual(self.tracker.snapshot()[0]["since"], self.now)

    def test_closed_conversation_disappears(self):
        self.tracker.update([session("busy"), session("busy", "b")])
        self.tracker.update([session("busy", "b")])
        self.assertEqual([c["id"] for c in self.tracker.snapshot()], ["b"])

    def test_unnamed_conversation_uses_folder(self):
        self.tracker.update([{"sessionId": "a", "cwd": "/home/me/project", "status": "busy"}])
        self.assertEqual(self.tracker.snapshot()[0]["name"], "project")


class FakeClaudeTest(TempDirTest):
    def fake_claude(self, script):
        path = self.data_dir / "claude"
        path.write_text("#!/bin/sh\n" + script)
        path.chmod(0o755)
        return str(path)


class FindClaudeTest(FakeClaudeTest):
    def setUp(self):
        super().setUp()
        self.missing = self.data_dir / "missing"
        # What an app gets that is not started from a terminal.
        environment = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin", "SHELL": str(self.missing)})
        environment.start()
        self.addCleanup(environment.stop)

    def use_shell(self, script):
        shell = self.data_dir / "shell"
        shell.write_text("#!/bin/sh\n" + script)
        shell.chmod(0o755)
        os.environ["SHELL"] = str(shell)

    def test_the_path_comes_first(self):
        claude = self.fake_claude("")
        os.environ["PATH"] = str(self.data_dir)
        self.assertEqual(find_claude(self.missing), claude)

    def test_default_place_needs_no_shell(self):
        claude = self.fake_claude("")
        with mock.patch("server.shell_path") as shell:
            self.assertEqual(find_claude(Path(claude)), claude)
        shell.assert_not_called()

    def test_found_on_the_path_of_the_terminal(self):
        claude = self.fake_claude("")
        self.use_shell(f'[ "$*" = "-lic /usr/bin/env" ] && echo Welcome && echo "PATH={self.data_dir}:/bin"')
        self.assertEqual(find_claude(self.missing), claude)
        self.assertEqual(os.environ["PATH"], f"{self.data_dir}:/bin")

    def test_not_found_gives_the_default(self):
        for script in ("echo PATH=/bin", "echo oops"):
            self.use_shell(script)
            with mock.patch("builtins.print") as output:
                self.assertEqual(find_claude(self.missing), str(self.missing))
            output.assert_called_once()
            self.assertEqual(os.environ["PATH"], "/usr/bin:/bin")

    def test_command_can_use_its_neighbours(self):
        (self.data_dir / "node").symlink_to("/bin/sh")
        claude = self.data_dir / "claude"
        claude.write_text("#!/usr/bin/env node\necho '[]'")
        claude.chmod(0o755)
        with self.assertRaises(subprocess.CalledProcessError):
            list_sessions(str(claude))
        add_folder_to_path(claude)
        self.assertEqual(list_sessions(str(claude)), [])

    def test_shell_that_leaves_a_program_running(self):
        self.use_shell("sleep 3 &\necho PATH=/somewhere")
        with mock.patch("server.SHELL_TIMEOUT_SECONDS", 1):
            self.assertEqual(shell_path(), "/somewhere")

    def test_shell_that_is_missing_or_hangs(self):
        self.assertIsNone(shell_path())
        self.use_shell("exec sleep 5")
        with mock.patch("server.SHELL_TIMEOUT_SECONDS", 0.1):
            self.assertIsNone(shell_path())


class ListSessionsTest(FakeClaudeTest):
    def test_runs_the_agents_command(self):
        claude = self.fake_claude("""[ "$*" = "agents --json" ] && echo '[{"sessionId": "a"}]'""")
        self.assertEqual(list_sessions(claude), [{"sessionId": "a"}])

    def test_failures_raise(self):
        with self.assertRaises(subprocess.CalledProcessError):
            list_sessions(self.fake_claude("exit 1"))
        with self.assertRaises(ValueError):
            list_sessions(self.fake_claude("echo oops"))
        with self.assertRaises(FileNotFoundError):
            list_sessions(str(self.data_dir / "missing"))


class PollOnceTest(FakeClaudeTest):
    def test_bad_output_hides_old_conversations_until_it_recovers(self):
        tracker = ConversationTracker()
        good = """echo '[{"sessionId": "a", "cwd": "/x", "status": "busy"}]'"""
        self.assertIsNone(poll_once(tracker, self.fake_claude(good)))
        self.assertEqual(len(tracker.snapshot()), 1)
        for bad in ("exit 1", "echo oops", """echo '[{"sessionId": "a", "cwd": null}]'""", "echo 5"):
            with self.subTest(bad=bad):
                self.assertIsNotNone(poll_once(tracker, self.fake_claude(bad)))
                self.assertIsNone(tracker.snapshot())
        self.assertIsNone(poll_once(tracker, self.fake_claude(good)))
        self.assertEqual(len(tracker.snapshot()), 1)


    def test_seen_conversation_goes_idle_until_it_finishes_again(self):
        tracker = ConversationTracker(clock=lambda: 1000)
        asked = []

        def poll(status, seen):
            claude = self.fake_claude(f"""echo '[{{"sessionId": "a", "cwd": "/x", "status": "{status}"}}]'""")
            self.assertIsNone(poll_once(tracker, claude, lambda *args: asked.append(args) or seen))
            return tracker.snapshot()[0]["state"]

        self.assertEqual(poll("busy", True), "working")
        self.assertEqual(poll("waiting", True), "waiting")
        self.assertEqual(asked, [])
        self.assertEqual(poll("idle", False), "finished")
        self.assertEqual(poll("idle", True), "idle")
        self.assertEqual(poll("idle", False), "idle")
        self.assertEqual(asked, [("a", 1000)] * 2)
        poll("busy", False)
        self.assertEqual(poll("idle", False), "finished")

    def test_only_a_finished_conversation_can_be_marked_as_seen(self):
        tracker = ConversationTracker()
        tracker.update([session("waiting")])
        tracker.mark_seen("a")
        tracker.mark_seen("gone")
        self.assertEqual([c["state"] for c in tracker.snapshot()], ["waiting"])


class StopPolling(Exception):
    pass


class PollForeverTest(FakeClaudeTest):
    def test_refreshes_usage_after_each_poll_also_when_that_fails(self):
        for script in ("echo '[]'", "exit 1"):
            with self.subTest(script=script):
                calls = []
                sleep = mock.Mock(side_effect=[None, StopPolling])
                with mock.patch("conversations.time.sleep", sleep), mock.patch("builtins.print"), \
                        mock.patch("conversations.poll_once", lambda *args: calls.append("poll") or poll_once(*args)):
                    with self.assertRaises(StopPolling):
                        poll_forever(ConversationTracker(), self.fake_claude(script), lambda: calls.append("usage"))
                self.assertEqual(calls, ["poll", "usage"] * 2)


    def test_refresh_does_not_delay_the_next_poll(self):
        sleep = mock.Mock(side_effect=[None, StopPolling])
        with mock.patch("conversations.time.sleep", sleep), mock.patch("conversations.poll_once", return_value=None), \
                mock.patch("conversations.time.monotonic", side_effect=[0, 2, 10, 10 + 2 * POLL_SECONDS]):
            with self.assertRaises(StopPolling):
                poll_forever(ConversationTracker(), "claude", lambda: None)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [POLL_SECONDS - 2, 0])


def usage_answer(**limits):
    return {"type": "control_response", "response": {"subtype": "success", "response": {"rate_limits": limits}}}


def usage_window(used, resets):
    return {"utilization": used, "utilization_precise": used - 0.9, "resets_at": resets}


class UsageTest(FakeClaudeTest):
    ANSWER = usage_answer(five_hour=usage_window(6, "1970-01-01T00:01:39.700+00:00"),
                          seven_day=usage_window(4, "1970-01-01T01:15:00+01:00"), seven_day_opus=None)

    def setUp(self):
        super().setUp()
        self.now = 1000
        self.calls = self.data_dir / "calls"

    def claude_answering(self, *messages):
        lines = "\n".join(m if isinstance(m, str) else json.dumps(m) for m in messages)
        return self.fake_claude(f"cat > '{self.calls}.input'\necho x >> '{self.calls}'\ncat <<'END'\n{lines}\nEND\n")

    def refresher(self, claude):
        return UsageRefresher(claude, self.data_dir, clock=lambda: self.now)

    def call_count(self):
        return len(self.calls.read_text().splitlines())

    def test_reads_rounded_percentages_and_reset_times(self):
        claude = self.claude_answering({"type": "system"}, "", self.ANSWER)
        self.assertEqual(read_limits(claude), {"five_hour": window(6, 100), "seven_day": window(4, 900)})
        request = json.loads(Path(f"{self.calls}.input").read_text())
        self.assertEqual(request["request"], {"subtype": "get_usage"})

    def test_window_that_has_not_started_is_left_out(self):
        for idle in (None, {"utilization": 0, "resets_at": None}):
            with self.subTest(idle=idle):
                claude = self.claude_answering(
                    usage_answer(five_hour=idle, seven_day=usage_window(4, "1970-01-01T00:15:00+00:00")))
                self.assertEqual(read_limits(claude), {"seven_day": window(4, 900)})

    def test_saves_the_limits_with_the_time(self):
        started = int(time.time())
        self.refresher(self.claude_answering(self.ANSWER)).refresh_if_due()
        saved = json.loads(self.limits_file.read_text())["windows"]
        self.assertEqual({name: value["used_percentage"] for name, value in saved.items()},
                         {"five_hour": 6, "seven_day": 4})
        for value in saved.values():
            self.assertGreaterEqual(value["captured_at"], started)

    def test_asks_only_when_due(self):
        refresher = self.refresher(self.claude_answering(self.ANSWER))
        # The last step is a clock that was set back.
        for step, calls in ((0, 1), (REFRESH_SECONDS - 1, 1), (1, 2), (1, 2), (-REFRESH_SECONDS, 3)):
            self.now += step
            refresher.refresh_if_due()
            self.assertEqual(self.call_count(), calls)

    def test_failures_keep_the_saved_file(self):
        saved = '{"windows": {}}'
        self.limits_file.write_text(saved)
        error = {"type": "control_response", "response": {"subtype": "error", "error": "unknown request"}}
        no_limits = {"type": "control_response",
                     "response": {"subtype": "success", "response": {"rate_limits": None}}}
        bad_time = usage_answer(five_hour=usage_window(6, "soon"), seven_day=None)
        answers = {"error": [error], "no limits": [no_limits], "bad time": [bad_time], "other limits": [usage_answer()],
                   "no answer": [{"type": "system"}], "not an object": ["5"], "not JSON": ["oops"], "nothing": []}
        for case, messages in answers.items():
            with self.subTest(case=case), mock.patch("builtins.print") as log:
                self.refresher(self.claude_answering(*messages)).refresh_if_due()
                log.assert_called_once()
                self.assertEqual(self.limits_file.read_text(), saved)
        with self.subTest(case="cannot save"), mock.patch("builtins.print") as log:
            (self.data_dir / "bash").symlink_to("/bin/bash")
            claude = self.claude_answering(self.ANSWER)
            limits = read_limits(claude)
            # Everything the script needs except jq.
            for tool in ("dirname", "mktemp", "mkdir", "rm", "mv"):
                (self.data_dir / tool).symlink_to(shutil.which(tool))
            with mock.patch("usage.read_limits", return_value=limits), \
                    mock.patch.dict(os.environ, PATH=str(self.data_dir)):
                self.refresher(claude).refresh_if_due()
            log.assert_called_once()
            self.assertIn("jq", log.call_args.args[0])
            self.assertEqual(self.limits_file.read_text(), saved)
        for case, claude in (("exit code", self.fake_claude("exit 1")), ("missing", str(self.data_dir / "missing"))):
            with self.subTest(case=case), mock.patch("builtins.print") as log:
                self.refresher(claude).refresh_if_due()
                log.assert_called_once()
                self.assertEqual(self.limits_file.read_text(), saved)

    def test_logs_a_failure_once_until_it_recovers(self):
        refresher = self.refresher(str(self.data_dir / "claude"))
        with mock.patch("builtins.print") as log:
            for works, logged in ((False, 1), (False, 1), (True, 1), (False, 2)):
                self.claude_answering(self.ANSWER) if works else self.fake_claude("exit 1")
                self.now += REFRESH_SECONDS
                refresher.refresh_if_due()
                self.assertEqual(log.call_count, logged)
        self.assertTrue(self.limits_file.exists())


class AccessCodeTest(TempDirTest):
    def test_created_once_and_private(self):
        path = self.data_dir / "new" / "access-code"
        code = load_access_code(path)
        self.assertEqual(len(code), 16)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(load_access_code(path), code)

    def test_empty_or_old_short_code_is_replaced(self):
        path = self.data_dir / "access-code"
        for content in ("\n", "1a2b3c4d\n", "x" * 33):
            with self.subTest(content=content), mock.patch("builtins.print") as notice:
                path.write_text(content)
                path.chmod(0o644)
                self.assertEqual(len(load_access_code(path)), 16)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                notice.assert_called_once()

    def test_code_from_before_the_certificate_is_replaced(self):
        path = self.data_dir / "access-code"
        old = load_access_code(path)
        with mock.patch("builtins.print"):
            self.assertNotEqual(load_access_code(path, is_exposed=True), old)

    def test_server_replaces_the_code_only_together_with_a_new_certificate(self):
        path = self.data_dir / "access-code"
        path.write_text("test-access-code\n")
        codes = []
        for _ in range(2):
            process = subprocess.Popen(
                [sys.executable, "-u", str(SERVER), "--host", "127.0.0.1", "--port", "0", "--data-dir", str(self.data_dir),
                 "--claude", str(self.data_dir / "missing")], stdout=subprocess.PIPE, text=True)
            self.addCleanup(process.stdout.close)
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            while "Serving" not in process.stdout.readline():
                self.assertIsNone(process.poll())
            process.terminate()
            process.wait(timeout=5)
            codes.append(path.read_text())
        self.assertNotEqual(codes[0], "test-access-code\n")
        self.assertEqual(codes[0], codes[1])


class ServerCase(TempDirTest):
    CODE = "test-access-code"
    PIN = "0427"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        path = Path(temp.name) / "certificate.pem"
        cls.certificate = load_certificate(path)
        cls.tls = tls_context(path)

    def setUp(self):
        super().setUp()
        self.now = 1000
        self.tracker = ConversationTracker(clock=lambda: self.now)
        self.finished = None
        self.desk = PermissionDesk(finished_step=lambda *step: self.finished)
        self.serve()

    def serve(self, **options):
        pairing = Pairing(self.PIN, self.CODE, fingerprint(self.certificate))
        handler = make_handler(self.limits_file, self.tracker, self.desk, pairing, self.CODE, **options)
        handler.log_message = lambda *args: None
        self.server = DashboardServer(("127.0.0.1", 0), handler, self.tls)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path="/dashboard", headers=None, data=None, scheme="http"):
        headers = {"X-View-Key": derive_key(self.CODE, VIEW_KEY)} if headers is None else headers
        request = urllib.request.Request(f"{scheme}://127.0.0.1:{self.server.server_port}{path}", data, headers)
        # Only the phone checks the certificate, see Certificate.kt.
        context = ssl._create_unverified_context() if scheme == "https" else None
        try:
            with urllib.request.urlopen(request, context=context) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read())


class CertificateTest(TempDirTest):
    def test_created_once_and_private(self):
        path = self.data_dir / "certificate.pem"
        certificate = load_certificate(path)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(load_certificate(path), certificate)
        self.assertNotEqual(fingerprint(new_certificate()), fingerprint(certificate))

    def test_unusable_file_is_replaced(self):
        path = self.data_dir / "certificate.pem"
        without_key = new_certificate().partition("-----END PRIVATE KEY-----\n")[2]
        for content in ("", "nonsense", without_key):
            with self.subTest(content=content[:10]), mock.patch("builtins.print") as notice:
                path.write_text(content)
                load_certificate(path)
                tls_context(path)
                notice.assert_called_once()


class SecureServerTest(ServerCase):
    def connect(self):
        connection = socket.create_connection(("127.0.0.1", self.server.server_port), timeout=5)
        self.addCleanup(connection.close)
        return connection

    def read_all(self, connection):
        return b"".join(iter(lambda: connection.recv(4096), b""))

    def request(self):
        return f"GET /dashboard HTTP/1.0\r\nX-View-Key: {derive_key(self.CODE, VIEW_KEY)}\r\n\r\n".encode()

    def test_https_with_the_certificate_the_phone_learned(self):
        # Only the phone's own check of the certificate matters, see Certificate.kt.
        context = ssl._create_unverified_context()
        for stranger in (False, True):
            address = "192.0.2.1" if stranger else "127.0.0.1"
            with self.subTest(stranger=stranger), mock.patch("server.LOOPBACK_ADDRESS", address), \
                    context.wrap_socket(self.connect()) as connection:
                shown = connection.getpeercert(binary_form=True)
                self.assertEqual(hashlib.sha256(shown).digest(), fingerprint(self.certificate))
                connection.sendall(self.request())
                self.assertTrue(self.read_all(connection).startswith(b"HTTP/1.0 200"))

    def test_plain_http_is_only_for_this_mac(self):
        self.assertEqual(self.get()[0], 200)
        with mock.patch("server.LOOPBACK_ADDRESS", "192.0.2.1"), mock.patch("builtins.print") as notice:
            connection = self.connect()
            connection.sendall(self.request())
            try:
                reply = self.read_all(connection)
            except ConnectionResetError:
                reply = b""
            self.assertNotIn(b"HTTP", reply)
            notice.assert_called_once()

    def test_silent_connection_is_dropped_without_blocking_others(self):
        with mock.patch("server.CLIENT_TIMEOUT_SECONDS", 2), mock.patch("builtins.print"):
            silent = self.connect()
            self.assertEqual(self.get()[0], 200)
            silent.setblocking(False)
            with self.assertRaises(BlockingIOError):  # Still open, so the other request did not have to wait for it.
                silent.recv(1)
            silent.settimeout(5)
            self.assertEqual(self.read_all(silent), b"")


class ServerTest(ServerCase):
    def test_serves_limits_and_conversations(self):
        windows = {"five_hour": window(5, 100)}
        self.limits_file.write_text(json.dumps({"windows": windows}))
        self.serve(activity_of=lambda session_id: f"step of {session_id}",
                   excerpt_of=lambda session_id: f"words of {session_id}",
                   excerpt_time_of=lambda session_id: 60,
                   subagents_of=lambda session_id: [f"helper of {session_id}"])
        self.tracker.update([session("busy"), session("idle", "b")])
        status, body = self.get()
        self.assertEqual((status, body["windows"]), (200, windows))
        self.assertEqual([(c["state"], c.get("activity"), c.get("excerpt"), c.get("excerpt_at"),
                           c.get("subagents")) for c in body["conversations"]],
                         [("working", "step of a", "words of a", 60, ["helper of a"]), ("idle", None, None, None, None)])

    def shown_with_last_message(self, age, **options):
        self.serve(last_message_of=lambda session_id: None if age is None else time.time() - age, **options)
        return [c["id"] for c in self.get()[1]["conversations"]]

    def test_hides_conversations_that_are_idle_for_long(self):
        self.tracker.update([session("idle")])
        limit = DEFAULT_HIDE_IDLE_DAYS * SECONDS_PER_DAY
        for age, shown in ((limit - 60, ["a"]), (limit + 60, []), (None, ["a"])):
            with self.subTest(age=age):
                self.assertEqual(self.shown_with_last_message(age), shown)

    def test_when_idle_conversations_are_hidden_can_be_set(self):
        self.tracker.update([session("idle")])
        for days, age, shown in ((5, 5 * SECONDS_PER_DAY - 60, ["a"]), (5, 5 * SECONDS_PER_DAY + 60, []),
                                 (0, 1000 * SECONDS_PER_DAY, ["a"])):
            with self.subTest(days=days, age=age):
                self.assertEqual(self.shown_with_last_message(age, hide_idle_days=days), shown)

    def test_only_idle_conversations_are_hidden(self):
        self.tracker.update([session("busy", "finished")])
        self.tracker.update([session("idle", "finished"), session("busy", "working"), session("waiting", "waiting"),
                             session("idle", "asks"), session("idle", "idle")])
        self.desk.ask("asks", "/home/me/project", "Bash", {"command": "ls"})
        self.assertEqual(self.shown_with_last_message(DEFAULT_HIDE_IDLE_DAYS * SECONDS_PER_DAY + 60),
                         ["finished", "working", "waiting", "asks"])

    def test_nothing_captured_yet(self):
        self.assertEqual(self.get(), (200, {"windows": {}, "conversations": None, "brightness": 0}))

    def test_brightness_from_the_mac_app_is_passed_on(self):
        path = self.data_dir / "brightness"
        self.serve(brightness_file=path)
        self.assertEqual(self.get()[1]["brightness"], 0)
        for content, brightness in (("-0.4", -0.4), ("1.0\n", 1), ("7", 1), ("-7", -1), ("", 0), ("bright", 0),
                                    ("nan", 0), ("inf", 0)):
            with self.subTest(content=content):
                path.write_text(content)
                status, body = self.get()
                self.assertEqual((status, body["brightness"]), (200, brightness))

    def test_corrupt_limits_file_is_an_error(self):
        for content in ("{broken", "{}"):
            with self.subTest(content=content):
                self.limits_file.write_text(content)
                self.assertEqual(self.get()[0], 500)

    def test_access_code_is_required(self):
        for headers in ({}, {"X-View-Key": "wrong"}, {"X-View-Key": ""}, {"X-View-Key": "caf\u00e9"},
                        {"X-View-Key": self.CODE}, {"X-View-Key": derive_key(self.CODE, HOOK_KEY)}):
            for path in ("/dashboard", "/other"):
                with self.subTest(headers=headers, path=path):
                    self.assertEqual(self.get(path, headers), (401, {"error": "wrong access code"}))

    def test_other_paths_are_not_served(self):
        for path in ("/", "/limits", "/data/access-code", "/../server.py"):
            with self.subTest(path=path):
                self.assertEqual(self.get(path)[0], 404)


def step(tool, step_id="1", **details):
    block = {"type": "tool_use", "id": step_id, "name": tool, "input": details}
    return {"type": "assistant", "message": {"content": [block]}}


def says(*texts):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text} for text in texts]}}


def result(step_id="1"):
    return user([{"type": "tool_result", "tool_use_id": step_id, "content": "ok"}])


def user(content, **extra):
    return {"type": "user", "message": {"content": content}, **extra}


RESULT = result()


class ActivityTest(TempDirTest):
    def activity(self, *entries, before=""):
        folder = self.data_dir / "project"
        folder.mkdir(exist_ok=True)
        lines = [entry if isinstance(entry, str) else json.dumps(entry) for entry in entries]
        (folder / "a.jsonl").write_text(before + "\n".join(lines))
        return current_activity("a", self.data_dir)

    def test_describes_each_kind_of_step(self):
        for entry, expected in (
            (step("Bash", command="ls", description="List files"), "List files"),
            (step("Read", file_path="/a/b.py"), "Reading b.py"),
            (step("Edit", file_path="/a/b.py"), "Editing b.py"),
            (step("Write", file_path="/a/b.py"), "Editing b.py"),
            (step("Grep", pattern="x+"), "Searching for x+"),
            (step("WebSearch", query="cats"), "Searching the web for cats"),
            (step("WebFetch", url="https://example.com/a?b"), "Reading example.com"),
            (step("WebFetch", url="example.com"), None),
            (step("Read", file_path="/a/b.py", description=" "), "Reading b.py"),
            (step("TodoWrite", todos=[]), None),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(self.activity(user("go"), entry, RESULT), expected)

    def test_uses_the_latest_step_that_says_something(self):
        first, last = step("Bash", description="First"), step("Bash", "2", description="Last")
        self.assertEqual(self.activity(first, RESULT, last, result("2"), step("TodoWrite", "3"), '{"type": "assi'), "Last")
        self.assertEqual(self.activity(first, {**last, "isSidechain": True}), "First")

    def test_shows_the_running_step_of_several(self):
        steps = [step("Bash", name, description=name) for name in ("one", "two", "three")]
        self.assertEqual(self.activity(*steps), "one")
        self.assertEqual(self.activity(*steps, result("one")), "two")
        self.assertEqual(self.activity(*steps, *map(result, ("one", "two", "three"))), "three")

    def test_finds_the_result_of_exactly_one_step(self):
        def finished(*entries):
            self.activity(*entries)
            return finished_step("a", "Bash", {"command": "ls"}, self.data_dir)

        first, second = step("Bash", "1", command="ls"), step("Bash", "2", command="ls")
        self.assertIsNone(finished(user("go")))
        self.assertIsNone(finished(first))
        self.assertEqual(finished(first, result("1"), user("thanks")), "1")
        self.assertIsNone(finished(first, result("1"), second))
        self.assertIsNone(finished(first, second, result("2")))
        self.assertEqual(finished(first, second, result("2"), result("1")), "2")
        self.assertEqual(finished(first, user("stop"), second, result("2")), "2")
        self.assertIsNone(finished(step("Bash", "3", command="ls -a"), result("3")))

    def test_steps_before_the_last_message_do_not_count(self):
        done = step("Bash", description="Old")
        self.assertIsNone(self.activity(done, user("next")))
        self.assertIsNone(self.activity(done, user([{"type": "text", "text": "next"}])))
        self.assertEqual(self.activity(done, user("note", isMeta=True)), "Old")

    def test_long_and_odd_text(self):
        text = self.activity(step("Bash", description="a\n  b\u202e" + "x" * 200))
        self.assertTrue(text.startswith("a b\\u202ex"))
        self.assertEqual((len(text), text[-1]), (MAX_ACTIVITY_LENGTH, "…"))

    def test_reads_only_the_end(self):
        filler = json.dumps(step("Bash", description="Old")) + "\n" + "x" * TAIL_BYTES + "\n"
        self.assertEqual(self.activity(step("Bash", description="New"), before=filler), "New")
        self.assertIsNone(self.activity(RESULT, before=filler))

    def test_unexpected_content_shows_nothing(self):
        for entry in ("[]", "[" * 100_000, {"type": "assistant"}, {"type": "assistant", "message": {"content": [5]}},
                      step("Read"), step("Read", file_path=None), user(None)):
            with self.subTest(entry=entry):
                self.assertIsNone(self.activity(entry))
        self.assertIsNone(current_activity("missing", self.data_dir))
        self.assertIsNone(current_activity("*", self.data_dir))

    def test_time_of_the_last_message(self):
        def last_time(*entries):
            self.activity(*entries)
            return last_message_time("a", self.data_dir)

        first = user("go", timestamp="1970-01-01T00:01:00.123Z")
        last = {**says("Done"), "timestamp": "1970-01-01T00:02:00.000Z"}
        later = "1970-01-01T00:03:00.000Z"
        self.assertEqual(last_time(first), 60)
        self.assertEqual(last_time(first, last), 120)
        for note in ({"type": "system", "timestamp": later}, {"type": "cost-state"}, '{"type": "assi',
                     user("note", isMeta=True, timestamp=later), {**last, "isSidechain": True, "timestamp": later}):
            with self.subTest(note=note):
                self.assertEqual(last_time(first, last, note), 120)
        for unknown in ((), ({"type": "system", "timestamp": later},), (user("go"),), (user("go", timestamp=5),),
                        (user("go", timestamp="yesterday"),), ("[]",)):
            with self.subTest(unknown=unknown):
                self.assertIsNone(last_time(*unknown))
        self.assertIsNone(last_message_time("missing", self.data_dir))

    def excerpt(self, *entries):
        self.activity(*entries)
        return current_excerpt("a", self.data_dir)

    def test_excerpt_is_the_latest_text_since_the_last_message(self):
        go, first, last = user("go"), says("First"), says("Last")
        self.assertEqual(self.excerpt(go, first, step("Bash"), RESULT, last, step("Bash", "2"), result("2")), "Last")
        self.assertEqual(self.excerpt(go, says("One", "Two")), "Two")
        self.assertEqual(self.excerpt(go, first, says("  \n")), "First")
        self.assertEqual(self.excerpt(go, first, {**last, "isSidechain": True}), "First")
        self.assertEqual(self.excerpt(go, first, user("note", isMeta=True), '{"type": "assi'), "First")
        self.assertIsNone(self.excerpt(first, user("next")))
        self.assertIsNone(self.excerpt(go, step("Bash"), RESULT))
        thinking = {"type": "thinking", "thinking": "Secret"}
        self.assertIsNone(self.excerpt(go, {"type": "assistant", "message": {"content": [thinking]}}))

    def test_time_of_the_excerpt(self):
        def excerpt_time(*entries):
            self.activity(*entries)
            return current_excerpt_time("a", self.data_dir)

        def at(minute, entry):
            return {**entry, "timestamp": f"1970-01-01T00:{minute:02}:00.000Z"}

        go, first, last = at(1, user("go")), at(2, says("First")), at(3, says("Last"))
        self.assertEqual(excerpt_time(go, first), 120)
        self.assertEqual(excerpt_time(go, first, last), 180)
        for later in (step("Bash"), RESULT, says("```\nls\n```"), {**says("Aside"), "isSidechain": True},
                      user("note", isMeta=True)):
            with self.subTest(later=later):
                self.assertEqual(excerpt_time(go, first, at(4, later)), 120)
        for unknown in ((go,), (first, at(3, user("next"))), (go, says("No time")),
                        (go, {**says("Bad time"), "timestamp": "yesterday"}), ("[]",)):
            with self.subTest(unknown=unknown):
                self.assertIsNone(excerpt_time(*unknown))
        self.assertIsNone(current_excerpt_time("missing", self.data_dir))

    def test_excerpt_stays_when_a_background_task_ends(self):
        first = {**says("First"), "timestamp": "1970-01-01T00:02:00.000Z"}
        note = "<task-notification>done</task-notification>"
        for origin, expected in (({"kind": "task-notification"}, ("First", 120)), ({"kind": "human"}, (None, None)),
                                 (None, (None, None)), ("odd", (None, None))):
            with self.subTest(origin=origin):
                text = self.excerpt(user("go"), first, user(note, origin=origin))
                self.assertEqual((text, current_excerpt_time("a", self.data_dir)), expected)

    def test_excerpt_can_be_before_a_lot_of_output(self):
        first = {**says("First"), "timestamp": "1970-01-01T00:02:00.000Z"}
        for size in EXCERPT_TAIL_BYTES:
            with self.subTest(size=size):
                near, far = (user([{"type": "tool_result", "tool_use_id": "1", "content": "x" * length}])
                             for length in (size - 1000, size))
                self.assertEqual(self.excerpt(user("go"), first, near), "First")
                self.assertEqual(current_excerpt_time("a", self.data_dir), 120)
                self.assertIsNone(self.excerpt(first, user("next"), near))
                expected = None if size == EXCERPT_TAIL_BYTES[-1] else "First"
                self.assertEqual(self.excerpt(user("go"), first, far), expected)

    def test_excerpt_is_plain_prose(self):
        for markdown, expected in (
            ("One\ntwo.\n\nThree.", "One two."),
            ("## Result\n\n**Done:** see [the file](a/b.py:3) and `my_var`.", "Done: see the file and my_var."),
            ("## Result\nDone.", "Done."),
            ("---\n\n- one\n- two", "one two"),
            ("1. one\n2) two", "one two"),
            ("> Quoted", "Quoted"),
            ("```sh\nls\n\npwd\n```\nThat lists files.", "That lists files."),
            ("| a | b |\n|---|---|\n\nAbove is a table.", "Above is a table."),
            ("-5 degrees, 2 * 3 * 4, #1 and 1.5", "-5 degrees, 2 * 3 * 4, #1 and 1.5"),
            ("Careful \u26a0\ufe0f \U0001f468\u200d\U0001f4bb caf\u00e9", "Careful \u26a0\ufe0f \U0001f468\u200d\U0001f4bb caf\u00e9"),
            ("a\u202eb\x07c\ud800", "abc"),
            ("`src/**/*.ts` and `test/**/*.ts`", "src/**/*.ts and test/**/*.ts"),
            ("`handlers[name](event)` is called", "handlers[name](event) is called"),
            ("**`a.py`** and [`b.py`](x/b.py)", "a.py and b.py"),
            ("*Really* **very** ***good***, not *.py or *.ts", "Really very good, not *.py or *.ts"),
            ("![shot](a.png) and [wiki](https://x.org/A_(b)).", "shot and wiki."),
            ("> - [ ] quoted task", "quoted task"),
            ("```x``` is inline.\n\nMore.", "x is inline."),
            ("````md\n```sh\nls\n```\n````\nAfter.", "After."),
            ("~~~\nls\n~~~\nAfter.", "After."),
            ("```\nnever closed", None),
            ("# Only a heading", None),
        ):
            with self.subTest(markdown=markdown):
                self.assertEqual(self.excerpt(user("go"), says(markdown)), expected)

    def test_text_without_prose_falls_back_to_the_one_before(self):
        self.assertEqual(self.excerpt(user("go"), says("Before"), says("```\nls\n```")), "Before")

    def test_odd_text_is_not_slow(self):
        for text in ("[" * 60_000, "\n" * 60_000, "[a](" * 15_000, "*a " * 20_000, "`" * 60_000, "a*" * 30_000):
            with self.subTest(text=text[:4]):
                started = time.monotonic()
                self.excerpt(user("go"), says(text))
                self.assertLess(time.monotonic() - started, 1)

    def test_long_excerpt_is_cut(self):
        text = self.excerpt(user("go"), says("word " * 100))
        self.assertEqual(text[-5:], "word…")
        self.assertLessEqual(len(text), MAX_EXCERPT_LENGTH)
        self.assertEqual(self.excerpt(user("go"), says("x" * MAX_EXCERPT_LENGTH)), "x" * MAX_EXCERPT_LENGTH)

    def test_unexpected_content_gives_no_excerpt(self):
        for entry in ("[]", {"type": "assistant"}, {"type": "assistant", "message": {"content": [{"type": "text"}]}},
                      says(None), says(5)):
            with self.subTest(entry=entry):
                self.assertIsNone(self.excerpt(entry))
        self.assertIsNone(current_excerpt("missing", self.data_dir))


class SubagentsTest(TempDirTest):
    NOW = 1_000_000

    def subagent(self, name, notes, age=0, transcript_age=None, session_id="a", workflow=None):
        folder = self.data_dir / "project" / session_id / "subagents"
        if workflow:
            folder = folder / "workflows" / workflow
        folder.mkdir(parents=True, exist_ok=True)
        files = {f"{name}.meta.json": age}
        (folder / f"{name}.meta.json").write_text(notes if isinstance(notes, str) else json.dumps(notes))
        if transcript_age is not None:
            files[f"{name}.jsonl"] = transcript_age
            (folder / f"{name}.jsonl").write_text("")
        for file, seconds in files.items():
            os.utime(folder / file, (self.NOW - seconds, self.NOW - seconds))

    def running(self, session_id="a"):
        return running_subagents(session_id, self.data_dir, clock=lambda: self.NOW)

    def test_lists_the_unfinished_ones_of_this_conversation(self):
        self.subagent("agent-2", {"description": "Two"}, transcript_age=0)
        self.subagent("agent-1", {"finished": False})
        self.subagent("agent-3", {"finished": True}, transcript_age=0)
        self.subagent("agent-4", {}, session_id="b")
        self.assertEqual(self.running(), ["agent-1", "agent-2"])

    def test_stopped_ones_do_not_count(self):
        self.subagent("agent-1", {"stoppedByUser": True}, transcript_age=0)
        self.subagent("agent-2", {"stoppedByUser": False}, transcript_age=0)
        self.assertEqual(self.running(), ["agent-2"])

    def test_workflow_subagents_count_until_their_result(self):
        for name in ("agent-a1", "agent-a2", "agent-a3"):
            self.subagent(name, {}, workflow="wf_1")
        self.subagent("agent-a4", {}, age=SILENT_SUBAGENT_SECONDS, workflow="wf_1")
        self.assertEqual(self.running(), ["agent-a1", "agent-a2", "agent-a3"])
        journal = self.data_dir / "project" / "a" / "subagents" / "workflows" / "wf_1" / "journal.jsonl"
        entries = [{"type": "launched"}, {"type": "started", "agentId": "a1"}, {"type": "started", "agentId": "a2"},
                   {"type": "result", "agentId": "a2", "result": "a1 and a3 are not done"}]
        journal.write_text("\n".join(map(json.dumps, entries)) + '\n{"type": "result", "agentId": "a3')
        self.assertEqual(self.running(), ["agent-a1", "agent-a3"])

    def test_silent_ones_do_not_count(self):
        self.subagent("busy", {}, age=SILENT_SUBAGENT_SECONDS, transcript_age=SILENT_SUBAGENT_SECONDS - 1)
        self.subagent("silent", {}, age=SILENT_SUBAGENT_SECONDS, transcript_age=SILENT_SUBAGENT_SECONDS)
        self.subagent("never-wrote", {}, age=SILENT_SUBAGENT_SECONDS)
        self.assertEqual(self.running(), ["busy"])

    def test_unexpected_content_does_not_count(self):
        for index, notes in enumerate(("", "{broken", "[]", "5", "[" * 100_000)):
            self.subagent(f"odd-{index}", notes)
        self.subagent("fine", {})
        self.assertEqual(self.running(), ["fine"])

    def test_conversation_without_subagents(self):
        self.subagent("agent-1", {})
        self.assertEqual([self.running(name) for name in ("missing", "*", "")], [[], [], []])


class OpenerTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.commands = []
        self.processes = {}
        self.exit_code = 0

    def run_command(self, command, **options):
        if command[0] == "/bin/ps":
            return subprocess.CompletedProcess(command, 0, stdout=self.processes.get(int(command[-1]), ""))
        self.commands.append(command)
        return subprocess.CompletedProcess(command, self.exit_code)

    def add_record(self, name, content):
        folder = self.data_dir / "account" / "org"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(content if isinstance(content, str) else json.dumps(content))

    def open(self, pid=30):
        return open_conversation("abc", pid, self.data_dir, self.run_command)

    def test_desktop_conversation_opens_through_its_link(self):
        self.add_record("local_1.json", {"cliSessionId": "other", "mentions": "abc"})
        self.add_record("local_2.json", "{broken abc")
        self.add_record("local_3.json", {"cliSessionId": "abc"})
        self.assertTrue(self.open())
        self.assertEqual(self.commands, [["/usr/bin/open", "claude://code/continue?session=local_3"]])
        self.exit_code = 1
        self.assertFalse(self.open())

    def test_terminal_conversation_brings_its_app_to_the_front(self):
        self.processes = {30: "   20 /Users/me/.local/bin/claude", 20: "10 -zsh",
                          10: " 1 /Applications/My Terminal.app/Contents/MacOS/Terminal"}
        self.assertTrue(self.open())
        self.assertEqual(self.commands, [["/usr/bin/open", "-a", "/Applications/My Terminal.app"]])

    def test_nothing_to_open(self):
        self.processes = {30: "1 tmux"}
        for pid in (30, 99, None):
            with self.subTest(pid=pid):
                self.assertFalse(self.open(pid))
        self.assertEqual(self.commands, [])

    def test_app_is_the_outermost_one(self):
        self.processes = {30: "20 /a/claude.app/Contents/MacOS/claude", 20: "1 /Applications/Claude.app/Contents/MacOS/Claude"}
        self.assertEqual(find_app(30, self.run_command), "/Applications/Claude.app")

    def test_failing_command_is_not_an_error(self):
        def fail(*args, **options):
            raise subprocess.TimeoutExpired("ps", 5)
        self.assertFalse(open_conversation("abc", 30, self.data_dir, fail))


class SeenTest(TempDirTest):
    FINISHED_AT = 1000
    NOW = 1100

    def setUp(self):
        super().setUp()
        self.front = CLAUDE_BUNDLE_ID
        self.idle = 10
        folder = self.data_dir / "account" / "org"
        folder.mkdir(parents=True)
        self.record = folder / "local_1.json"
        self.record.write_text(json.dumps({"cliSessionId": "abc"}))
        self.write_log("main.log", "local_2", "null", "local_1")

    def write_log(self, name, *opened):
        lines = [f"2026-12-23 14:48:53 [info] [CCD] LocalSessions.setFocusedSession: sessionId={i}\n" for i in opened]
        (self.data_dir / name).write_text("".join(lines) + "2026-12-23 14:49:00 [info] something else\n")

    def run_command(self, command, **options):
        if command[0].endswith("ioreg"):
            output = "" if self.idle is None else f'  "HIDIdleTime" = {self.idle * 1_000_000_000}\n'
        elif command[1] == "front":
            output = "ASN:0x0-0x72072:\n"
        else:
            self.assertEqual(command[-1], "ASN:0x0-0x72072:")
            output = f'    bundleID="{self.front}"\n'
        return subprocess.CompletedProcess(command, 0, stdout=output)

    def seen(self, session_id="abc", run=None):
        return is_seen(session_id, self.FINISHED_AT, self.data_dir, self.data_dir, run or self.run_command,
                       lambda: self.NOW)

    def test_open_takes_input_after_it_finished(self):
        self.assertTrue(self.seen())
        self.idle = self.NOW - self.FINISHED_AT
        self.assertFalse(self.seen())

    def test_another_app_in_front(self):
        self.front = "com.apple.finder"
        self.assertFalse(self.seen())

    def test_something_else_open_in_the_app(self):
        for opened in ("null", "local_2", "local_12"):
            with self.subTest(opened=opened):
                self.write_log("main.log", "local_1", opened)
                self.assertFalse(self.seen())

    def test_new_log_falls_back_to_the_one_before(self):
        self.write_log("main1.log", "local_1")
        self.write_log("main.log")
        self.assertTrue(self.seen())
        (self.data_dir / "main.log").write_text("")
        self.assertTrue(self.seen())
        self.write_log("main.log", "null")
        self.assertFalse(self.seen())

    def test_unknown_means_not_seen(self):
        self.assertFalse(self.seen("in-a-terminal"))
        self.idle = None
        self.assertFalse(self.seen())
        self.idle = 10
        (self.data_dir / "main.log").unlink()
        self.assertFalse(self.seen())
        self.write_log("main.log", "local_1")
        self.assertTrue(self.seen())
        self.record.write_text("{broken abc")
        self.assertFalse(self.seen())

    def test_failing_command_means_not_seen(self):
        for error in (subprocess.TimeoutExpired("ioreg", 5), subprocess.CalledProcessError(1, "ioreg"), OSError()):
            with self.subTest(error=error):
                self.assertFalse(self.seen(run=mock.Mock(side_effect=error)))


class OpenServerTest(ServerCase):
    def setUp(self):
        super().setUp()
        self.opened = []
        self.opens = True
        self.serve(open_on_mac=lambda *conversation: self.opened.append(conversation) or self.opens)
        self.tracker.update([session("busy", pid=7)])

    def tap(self, conversation_id="a", nonce="n1", signed_id=None, key=None):
        key = key or derive_key(self.CODE, DECIDE_KEY)
        body = {"id": conversation_id, "nonce": nonce, "signature": sign_open(key, signed_id or conversation_id, nonce)}
        return self.get("/open", {}, json.dumps(body).encode())[0]

    def test_signed_tap_opens_once(self):
        self.assertEqual(self.tap(), 200)
        self.assertEqual(self.tap(), 401)
        self.assertEqual(self.tap(nonce="n2"), 200)
        self.assertEqual(self.opened, [("a", 7), ("a", 7)])

    def test_other_taps_open_nothing(self):
        self.assertEqual(self.tap(key=derive_key(self.CODE, VIEW_KEY)), 401)
        self.assertEqual(self.tap(signed_id="b"), 401)
        self.assertEqual(self.tap("unknown", "n3"), 409)
        # The same signature as an Allow for a made-up request.
        self.assertEqual(self.tap(nonce="n\0allow\0f\0t"), 401)
        self.assertEqual(self.get("/open", {}, b"{}")[0], 400)
        self.assertEqual(self.opened, [])

    def test_chats_are_listed_and_open_through_their_own_link(self):
        chats, opened = ChatTracker(clock=lambda: ChatTrackerTest.TEN), []
        self.serve(chats=chats, open_chat_on_mac=lambda chat_id: opened.append(chat_id) or True)
        self.assertEqual(self.tap(CHAT_ID), 409)
        chats.update([chat(read="09:00:00Z")])
        self.assertEqual([c["id"] for c in self.get()[1]["conversations"]], ["a", CHAT_ID])
        self.assertEqual(self.tap(CHAT_ID, "n2"), 200)
        self.assertEqual((opened, self.opened), ([CHAT_ID], []))

    def test_failure_is_reported(self):
        self.opens = False
        self.assertEqual(self.tap(), 409)


def varint(number):
    out = b""
    while number > 127:
        out, number = out + bytes([number & 127 | 128]), number >> 7
    return out + bytes([number])


def v8(value):
    """Writes a value as V8 does."""
    if value is None or isinstance(value, bool):
        return {None: b"0", True: b"T", False: b"F"}[value]
    if isinstance(value, int):
        return b"I" + varint(value * 2)
    if isinstance(value, float):
        return b"N" + struct.pack("<d", value)
    if isinstance(value, str):
        if all(ord(c) < 256 for c in value):
            return b'"' + varint(len(value)) + value.encode("latin-1")
        raw = value.encode("utf-16-le")
        return b"\0c" + varint(len(raw)) + raw
    if isinstance(value, list):
        return b"A" + varint(len(value)) + b"".join(map(v8, value)) + b"$\0" + varint(len(value))
    if isinstance(value, tuple):  # A sparse list.
        return (b"a" + varint(len(value)) + b"".join(v8(i) + v8(item) for i, item in enumerate(value)) + b"@"
                + varint(len(value)) + varint(len(value)))
    return b"o" + b"".join(v8(k) + v8(v) for k, v in value.items()) + b"{" + varint(len(value))


def document(value):
    return b"\xff\x15\xfe" + bytes(12) + b"\xff\x10" + v8(value)


def compressed(content):
    """Snappy, without making it any smaller."""
    out = varint(len(content))
    for i in range(0, len(content), 60):
        piece = content[i:i + 60]
        out += bytes([len(piece) - 1 << 2]) + piece
    return b"\xff\x11\x02" + out


CHAT_ID = "01234567-89ab-cdef-0123-456789abcdef"


def chat(settled="10:00:00Z", read="10:00:00Z", updated="10:00:00.123456Z", **extra):
    def day(text):
        return text and "2026-01-01T" + text
    return {"uuid": CHAT_ID, "name": "Trip", "is_starred": False, "current_leaf_message_uuid": "x",
            "updated_at": day(updated), "last_settled_at": day(settled), "last_read_at": day(read), **extra}


def project(**extra):
    return {"id": "chan_01Ab", "name": "CV Modeller", "has_unread": True, "overview_session_id": "cse_1",
            "last_message_at": "2026-01-01T10:00:00.5Z", "archived_at": None, "disabled_at": None, **extra}


class ChatFileTest(TempDirTest):
    def write(self, name, value, age=0):
        path = self.data_dir / "1" / "00" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else compressed(document(value)))
        os.utime(path, (1000 - age, 1000 - age))
        return path

    def test_reads_values(self):
        value = {"a": [1, 2.5, None, True], "b": {"c": "\u00e9"}, "d": "\u65e5 \u2014", "e": ("x", {"y": 300})}
        self.assertEqual(read_document(document(value)), {**value, "e": ["x", {"y": 300}]})

    def test_decompresses_copies(self):
        # "ab", then a copy of 6 bytes that reaches into itself, then one with a two-byte offset.
        self.assertEqual(decompress(b"\x0b" + b"\x04ab" + b"\x09\x02" + b"\x0a\x02\x00"), b"ab" + b"ababab" + b"aba")
        text = bytes(range(256)) * 3
        # 600 bytes with their length in two extra bytes, then 4 bytes from 0x258 = 600 back, then 61 with one extra byte.
        packed = varint(665) + bytes([61 << 2]) + b"\x57\x02" + text[:600] + b"\x41\x58" + b"\xf0\x3c" + text[:61]
        self.assertEqual(decompress(packed), text[:600] + text[:4] + text[:61])
        for bad in (b"\x05\x04ab\x01\x09", b"\x05\x04ab\x01\x00", b"\xff\xff\xff\xff\x7f", b"\xff" * 1_000_000):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                decompress(bad)

    def test_finds_chats_anywhere(self):
        self.assertIsNone(find_records({"data": [chat()], "queryKey": ["something else"], "text": "chat_conversation_list"}))
        found, projects = find_records({"pages": [{"data": [chat(), {"uuid": "message"}]}], "detail": chat(name="Copy"),
                            "queryKey": ["chat_conversation_list", 5], "projects": [project()]})
        self.assertEqual(projects, [project()])
        self.assertEqual(sorted(c["name"] for c in found), ["Copy", "Trip"])

    def test_uses_the_newest_file_with_a_chat_list(self):
        query = {"queryKey": ["chat_conversation_list"]}
        self.write("old", {**query, "data": [chat(name="Old")]}, age=50)
        self.write("new", {**query, "data": [chat(name="New")]}, age=20)
        self.write("other", {"no": "chats"}, age=10)
        self.write("mention", {"text": "about chat_conversation_list"}, age=8)
        self.write("plain", b"something else", age=5)
        self.write("broken", b"\xff\x11\x02\x7f\x04ab")
        chat_file = ChatFile(self.data_dir)
        records, written_at = chat_file.read()
        chats = records[0]
        self.assertEqual(([c["name"] for c in chats], written_at), (["New"], 980))
        with mock.patch("claude_cache.decompress") as unpack:
            self.assertIs(chat_file.read()[0], records)
            unpack.assert_not_called()
        self.write("newer", {**query, "data": []})
        self.assertEqual(chat_file.read(), (([], []), 1000))

    def test_missing_folder_and_unknown_format_are_errors(self):
        tracker = ChatTracker(clock=lambda: ChatTrackerTest.TEN)
        tracker.update([chat(read="09:00:00Z")])
        self.assertIsInstance(poll_chats_once(tracker, ChatFile(self.data_dir / "missing")), ValueError)
        self.assertEqual(tracker.snapshot(), [])
        for content in (b"\xff\x15?chat_conversation_list", document(["chat_conversation_list"])[:-3],
                        b"\xff\x15" + b"A\x01" * 5000 + b"chat_conversation_list"):
            with self.subTest(content=content[:20]):
                self.write("file", compressed(content))
                tracker.update([chat(read="09:00:00Z")])
                self.assertIsNotNone(poll_chats_once(tracker, ChatFile(self.data_dir)))
                self.assertEqual(tracker.snapshot(), [])


class ChatTrackerTest(unittest.TestCase):
    TEN = 1767261600  # 2026-01-01T10:00:00Z

    def setUp(self):
        self.now = self.TEN + 60
        self.tracker = ChatTracker(clock=lambda: self.now)

    def state(self, *chats):
        self.tracker.update(chats)
        found = self.tracker.snapshot()
        return found[0]["state"] if found else None

    def test_unread_reply(self):
        self.tracker.update([chat(read="09:00:00.5Z")])
        self.assertEqual(self.tracker.snapshot(), [{
            "id": CHAT_ID, "name": "Trip", "folder": "Claude chat", "kind": "chat", "state": "finished",
            "reason": None, "since": self.TEN,
        }])
        self.assertEqual(self.state(chat(read=None, name="")), "finished")
        self.assertEqual(self.tracker.snapshot()[0]["name"], "New chat")

    def test_other_chats_are_not_shown(self):
        for other in (chat(), chat(read="09:59:59Z"), chat(settled=None, read=None), chat(read="11:00:00Z"),
                      chat(read="09:00:00Z", is_archived=True), chat(settled="nonsense", read=None)):
            with self.subTest(other=other):
                self.assertIsNone(self.state(other))
        self.assertIsNone(self.state(chat(read="09:00:00Z"), chat(read="09:00:00Z", is_archived=True)))
        self.now = self.TEN + UNREAD_SECONDS
        self.assertIsNone(self.state(chat(read="09:00:00Z")))

    def test_newest_copy_counts(self):
        self.assertIsNone(self.state(chat(read="09:00:00Z"), chat()))
        self.assertEqual(self.state(chat(settled="09:00:00Z", read="09:00:00Z"), chat(read="09:00:00Z")), "finished")

    def test_sent_prompt_is_working_until_the_reply(self):
        self.assertEqual(self.state(chat(updated="10:00:30.025Z")), "working")
        self.assertEqual(self.tracker.snapshot()[0]["since"], self.TEN + 30)
        self.assertEqual(self.state(chat()), "working")  # The app puts the old time back.
        self.assertEqual(self.state(chat(settled="10:00:50Z", updated="10:00:30.025Z")), "finished")
        self.assertIsNone(self.state(chat(settled="10:00:50Z", read="10:00:50Z")))

    def test_renamed_chat_is_not_working(self):
        self.assertIsNone(self.state(chat(updated="10:00:30.025123Z")))

    def test_working_ends_after_a_while(self):
        self.assertEqual(self.state(chat(updated="10:00:30.025Z")), "working")
        self.now = self.TEN + 30 + WORKING_SECONDS
        self.assertIsNone(self.state(chat(updated="10:00:30.025Z")))

    def test_file_from_before_the_app_was_closed_is_ignored(self):
        file = mock.Mock(read=lambda: (([chat(read="09:00:00Z")], [project()]), 0))
        self.assertIsNone(poll_chats_once(self.tracker, file, clock=lambda: FRESH_SECONDS - 1))
        self.assertEqual(len(self.tracker.snapshot()), 2)
        self.assertIsNone(poll_chats_once(self.tracker, file, clock=lambda: FRESH_SECONDS))
        self.assertEqual(self.tracker.snapshot(), [])

    def test_project_with_an_unread_message(self):
        older = project(last_message_at="2026-01-01T09:00:00Z", has_unread=False)
        self.tracker.update([], [project(), older])
        self.assertEqual(self.tracker.snapshot(), [{
            "id": "chan_01Ab", "name": "CV Modeller", "folder": "Claude project", "kind": "chat", "state": "finished",
            "reason": None, "since": self.TEN,
        }])
        for other in (project(has_unread=False), project(has_unread=None), project(archived_at="x"), project(disabled_at="x"),
                      project(last_message_at=None)):
            with self.subTest(other=other):
                self.tracker.update([], [other])
                self.assertEqual(self.tracker.snapshot(), [])
        self.now = self.TEN + UNREAD_SECONDS
        self.tracker.update([], [project()])
        self.assertEqual(self.tracker.snapshot(), [])

    def test_read_or_archived_copy_of_a_project_hides_it(self):
        for copy in (project(has_unread=False), project(archived_at="x", last_message_at="2026-01-01T09:00:00Z")):
            for copies in ([project(), copy], [copy, project()]):
                self.tracker.update([], copies)
                self.assertEqual(self.tracker.snapshot(), [])

    def test_bad_record_does_not_hide_the_others(self):
        impossible = "2026-13-01T00:00:00Z"
        bad_chats = [chat(uuid=["x"]), chat(uuid="b", settled=None, last_settled_at=impossible, updated_at=5)]
        bad_projects = [project(id=value) for value in ([], {}, None, 5)] + [project(id="chan_2", last_message_at=impossible)]
        self.tracker.update(bad_chats + [chat(read="09:00:00Z")], bad_projects + [project()])
        self.assertEqual([c["id"] for c in self.tracker.snapshot()], [CHAT_ID, "chan_01Ab"])

    def test_chat_link(self):
        commands = []
        run = lambda command, **options: commands.append(command) or subprocess.CompletedProcess(command, 0)
        self.assertTrue(open_chat(CHAT_ID, run))
        self.assertTrue(open_chat("chan_01Ab", run))
        for bad in ("../new?q=x", "chan_", "chan_1/../x", CHAT_ID + "?q=x"):
            self.assertFalse(open_chat(bad, run))
        self.assertEqual(commands, [["/usr/bin/open", "claude://claude.ai/chat/" + CHAT_ID],
                                    ["/usr/bin/open", "claude://claude.ai/code/project/chan_01Ab"]])


class PinTest(TempDirTest):
    def test_created_once_private_and_can_be_chosen(self):
        path = self.data_dir / "pin"
        pin = load_pin(path)
        self.assertTrue(is_pin(pin))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(load_pin(path), pin)
        path.write_text("0007\n")
        self.assertEqual(load_pin(path), "0007")
        for bad in ("123", "12345", "12a4", "\u0661\u0662\u0663\u0664", ""):
            with self.subTest(bad=bad), mock.patch("builtins.print"):
                path.write_text(bad)
                self.assertTrue(is_pin(load_pin(path)))


class PairingTest(ServerCase):
    def post(self, public):
        return self.get("/pair", {}, json.dumps({"public": public}).encode())

    def pair(self, pin, seen=None):
        """The phone's side. Returns the access code, or None when the PIN or the certificate it saw was wrong."""
        public = pow(base_for(pin), 12345, PRIME)
        status, reply = self.post(f"{public:x}")
        self.assertEqual(status, 200)
        self.assertNotIn(self.CODE, json.dumps(reply))
        mac_public = int(reply["public"], 16)
        key = shared_key(public, mac_public, pow(mac_public, 12345, PRIME))
        code = xor_with_pad(key, bytes.fromhex(reply["sealed"]))
        return code.decode() if seal(key, self.CODE, seen or fingerprint(self.certificate))[1] == reply["check"] else None

    def test_known_values(self):
        """The app computes the same values. When these change, installed apps can no longer pair."""
        public, mac_public = (pow(base_for("0427"), secret, PRIME) for secret in (12345, 67890))
        key = shared_key(public, mac_public, pow(mac_public, 12345, PRIME))
        self.assertEqual(key.hex(), "c9ad9ae7f2af49d387b1f0537059ede4469c611ce417e536414e15ddd00e9460")
        self.assertEqual(seal(key, self.CODE, bytes(range(32))), (
            "861a3638ce844cf580e7eb87646cf50c",
            "cf34f0102b5e77ed78338bcdc001d58e4b4b01e26e9cd69bb4ef3ebbab3a0964"))

    def test_only_the_right_pin_gives_the_access_code(self):
        self.assertIsNone(self.pair("0428"))
        self.assertEqual(self.pair(self.PIN), self.CODE)

    def test_certificate_of_somebody_in_between_is_refused(self):
        self.assertIsNone(self.pair(self.PIN, seen=fingerprint(new_certificate())))

    def test_tries_run_out_even_for_the_right_pin(self):
        for _ in range(MAX_TRIES):
            self.pair("0000")
        self.assertEqual(self.post("4")[0], 429)

    def test_numbers_that_reveal_the_key_are_refused(self):
        for public in ("0", "1", f"{PRIME - 1:x}", f"{PRIME:x}", "-5"):
            with self.subTest(public=public[:10]):
                self.serve()
                self.assertEqual(self.post(public)[0], 400)
        self.serve()
        self.assertEqual(self.post("nonsense")[0], 400)

    def test_long_access_code_is_refused(self):
        with self.assertRaises(ValueError):
            Pairing(self.PIN, "x" * 33, b"")


class DescribeTest(unittest.TestCase):
    def test_shows_everything_that_is_approved(self):
        self.assertEqual(describe("Bash", {"command": "ls\nrm x", "description": "List"}), "ls\nrm x")
        self.assertEqual(describe("Bash", {"command": "ls", "dangerouslyDisableSandbox": True}),
                         "ls\ndangerouslyDisableSandbox: true")
        self.assertEqual(describe("Write", {"file_path": "/a", "content": "hi"}), "Write\nfile_path: /a\ncontent: hi")

    def test_hidden_characters_become_visible(self):
        self.assertEqual(describe("Bash", {"command": "ls \u202e\r\x1b\u00e9"}), "ls \\u202e\\r\\x1b\u00e9")
        for hidden in "\u3164\u115f\uffa0\u2800\ufe0f\u034f\U000e0100\u05d0\u0627\u0661\u00a0":
            with self.subTest(hidden=ascii(hidden)):
                self.assertTrue(visible(hidden).startswith("\\"))
        self.assertEqual(visible("caf\u00e9 \u65e5\u672c \u2192\n"), "caf\u00e9 \u65e5\u672c \u2192\n")


class PermissionDeskTest(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.finished = None
        self.desk = PermissionDesk(clock=lambda: 1000, timer=lambda: self.now, finished_step=lambda *step: self.finished)

    def ask(self, command="ls", session_id="a"):
        return self.desk.ask(session_id, "/home/me/project", "Bash", {"command": command})

    def decide(self, request_id, decision=ALLOW, signed=ALLOW, folder="project", text="ls", key="key"):
        return self.desk.decide("key", request_id, decision, sign_decision(key, request_id, signed, folder, text))

    def shown(self, *ids):
        return [c.get("permission") for c in self.desk.add_to([{"id": i, "state": "working"} for i in ids])]

    def test_signed_answer_is_handed_over_once(self):
        for decision in (ALLOW, DENY):
            with self.subTest(decision=decision):
                request_id = self.ask()
                self.assertEqual(self.desk.poll(request_id), (True, None))
                self.assertTrue(self.decide(request_id, decision, decision))
                self.assertFalse(self.decide(request_id, decision, decision))
                self.assertEqual(self.shown("a"), [None])
                self.assertEqual(self.desk.poll(request_id), (True, decision))
                self.assertEqual(self.desk.poll(request_id), (False, None))

    def test_answer_must_be_signed_for_exactly_this(self):
        request_id, other_id = self.ask(), self.ask()
        for change in ({"signed": DENY}, {"folder": "other"}, {"text": "ls -a"}, {"key": "wrong"},
                       {"decision": "maybe", "signed": "maybe"}):
            with self.subTest(change=change):
                self.assertFalse(self.decide(request_id, **change))
        signature = sign_decision("key", request_id, ALLOW, "project", "ls")
        self.assertFalse(self.desk.decide("key", other_id, ALLOW, signature))
        self.assertFalse(self.desk.decide("key", request_id, ALLOW, "caf\u00e9"))
        self.assertEqual(self.desk.poll(request_id), (True, None))

    def test_request_ends_when_the_hook_stops_asking(self):
        request_id = self.ask()
        self.now += HOOK_GONE_SECONDS - 1
        self.desk.poll(request_id)
        self.now += HOOK_GONE_SECONDS - 1
        self.assertEqual(len([p for p in self.shown("a") if p]), 1)
        self.now += 1
        self.assertEqual(self.shown("a"), [None])
        self.assertFalse(self.decide(request_id))
        self.assertEqual(self.desk.poll(request_id), (False, None))

    def is_open_after(self, request_id, *states):
        """Polls every second as the hook does, with the conversation in each state in turn."""
        for state in states:
            self.now += 1
            self.desk.drop_answered([{"id": "a", "state": state}])
            is_open = self.desk.poll(request_id)[0]
        return is_open

    def test_answered_on_the_mac_ends_the_request(self):
        request_id = self.ask()
        self.assertTrue(self.is_open_after(request_id, "waiting", *["working"] * (NOT_WAITING_SECONDS - 1)))
        self.assertTrue(self.is_open_after(request_id, "waiting"))
        self.assertFalse(self.is_open_after(request_id, *["working"] * NOT_WAITING_SECONDS))

    def test_conversation_that_never_reports_waiting(self):
        self.finished = "earlier"
        request_id = self.ask()
        self.assertTrue(self.is_open_after(request_id, *["working"] * 3 * NOT_WAITING_SECONDS))
        self.finished = "now"
        self.assertFalse(self.is_open_after(request_id, "working"))

    def test_answer_from_the_phone_is_not_dropped(self):
        request_id = self.ask()
        self.decide(request_id)
        self.finished = "now"
        self.desk.drop_answered([])
        self.assertEqual(self.desk.poll(request_id), (True, ALLOW))

    def test_answer_from_the_phone_during_the_check_counts(self):
        request_id = self.ask()

        def answered_meanwhile(*step):
            self.assertTrue(self.decide(request_id))
            return "now"

        self.desk._finished_step = answered_meanwhile
        self.desk.drop_answered([])
        self.assertEqual(self.desk.poll(request_id), (True, ALLOW))

    def test_unavailable_status_does_not_end_a_request_but_a_result_does(self):
        request_id = self.ask()
        self.is_open_after(request_id, "waiting")
        for _ in range(2 * NOT_WAITING_SECONDS):
            self.now += 1
            self.desk.drop_answered(None)
            self.assertTrue(self.desk.poll(request_id)[0])
        self.finished = "now"
        self.desk.drop_answered(None)
        self.assertFalse(self.desk.poll(request_id)[0])

    def test_oldest_request_of_each_conversation_is_shown_first(self):
        first, second, other = self.ask("one"), self.ask("two"), self.ask("three", "b")
        self.assertEqual([p and p["id"] for p in self.shown("a", "b", "c")], [first, other, None])
        self.assertTrue(self.decide(first, text="one"))
        self.assertEqual(self.shown("a")[0], {"id": second, "folder": "project", "text": "two"})

    def test_conversation_with_a_request_is_waiting(self):
        self.ask()
        shown = self.desk.add_to([{"id": "a", "state": "working", "since": 5, "reason": None}])[0]
        self.assertEqual((shown["state"], shown["reason"], shown["since"]), ("waiting", "permission prompt", 1000))

    def test_answered_conversation_is_working_until_the_tracker_catches_up(self):
        waiting = {"id": "a", "state": "waiting", "reason": "permission prompt"}
        request_id = self.ask()
        self.decide(request_id)
        self.desk.poll(request_id)
        self.assertEqual(self.desk.add_to([waiting]), [{"id": "a", "state": "working", "reason": None}])
        self.now += ANSWER_SETTLES_SECONDS
        self.assertEqual(self.desk.add_to([waiting]), [waiting])

    def test_some_prompts_are_left_to_the_mac(self):
        self.assertIsNotNone(self.ask("x" * MAX_TEXT_LENGTH))
        self.assertIsNone(self.ask("x" * (MAX_TEXT_LENGTH + 1)))
        for tool in ("AskUserQuestion", "ExitPlanMode"):
            self.assertIsNone(self.desk.ask("a", "/x", tool, {}))


class PermissionServerTest(ServerCase):
    REQUEST = {"session_id": "a", "cwd": "/home/me/project", "tool_name": "Bash", "tool_input": {"command": "ls"}}

    def hook_headers(self):
        return {"X-Hook-Key": derive_key(self.CODE, HOOK_KEY)}

    def ask(self, **changes):
        return self.get("/permissions", self.hook_headers(), json.dumps({**self.REQUEST, **changes}).encode())

    def answer(self, request_id, decision):
        signature = sign_decision(derive_key(self.CODE, DECIDE_KEY), request_id, decision, "project", "ls")
        body = {"id": request_id, "decision": decision, "signature": signature}
        status, reply = self.get("/decisions", {}, json.dumps(body).encode())
        if status == 200:
            self.assertEqual(reply["receipt"], sign_receipt(derive_key(self.CODE, DECIDE_KEY), request_id, decision))
        return status

    def test_request_goes_to_the_phone_and_the_answer_back(self):
        self.tracker.update([session("busy")])
        request_id = self.ask()[1]["id"]
        shown = self.get()[1]["conversations"][0]
        self.assertEqual(shown["permission"], {"id": request_id, "folder": "project", "text": "ls"})
        path = f"/permissions/{request_id}"
        self.assertEqual(self.get(path, self.hook_headers()), (200, {"decision": None}))
        self.assertEqual(self.answer(request_id, ALLOW), 200)
        self.assertEqual(self.answer(request_id, ALLOW), 409)
        self.assertEqual(self.get(path, self.hook_headers()), (200, {"decision": "allow"}))
        self.assertEqual(self.get(path, self.hook_headers())[0], 404)

    def test_hook_paths_need_the_hook_key(self):
        request_id = self.ask()[1]["id"]
        for headers in ({}, {"X-Hook-Key": derive_key(self.CODE, VIEW_KEY)}):
            self.assertEqual(self.get("/permissions", headers, json.dumps(self.REQUEST).encode())[0], 401)
            self.assertEqual(self.get(f"/permissions/{request_id}", headers)[0], 401)

    def test_hook_paths_are_only_for_this_mac(self):
        with mock.patch("server.LOOPBACK_ADDRESS", "192.0.2.1"):
            # Refused before the server looks at the body, so there is none.
            self.assertEqual(self.get("/permissions", self.hook_headers(), b"", scheme="https")[0], 401)

    def test_demo_takes_no_real_requests(self):
        self.serve(accept_hooks=False)
        self.assertEqual(self.ask()[0], 401)

    def test_unusable_requests_are_refused(self):
        for data in (b"{broken", b"[]", b"{}", b"\xff", b"x" * (MAX_BODY_BYTES + 1)):
            with self.subTest(data=data[:10]):
                self.assertEqual(self.get("/permissions", self.hook_headers(), data)[0], 400)
                self.assertEqual(self.get("/decisions", {}, data)[0], 400)
        self.assertEqual(self.ask(tool_input="ls")[0], 400)
        self.assertEqual(self.ask(tool_input={"command": "\ud800"})[0], 400)
        self.assertEqual(self.ask(tool_name="AskUserQuestion")[0], 422)
        self.assertEqual(self.get("/other", {}, b"{}")[0], 404)

    def test_hook_ignores_bad_arguments(self):
        process = subprocess.run([sys.executable, str(HOOK), "--port", "x"], capture_output=True, text=True)
        self.assertEqual((process.returncode, process.stdout), (0, ""))

    def run_hook(self, port=None, hook_input=None):
        (self.data_dir / "access-code").write_text(self.CODE)
        process = subprocess.Popen(
            [sys.executable, str(HOOK), "--port", str(port or self.server.server_port), "--data-dir", str(self.data_dir)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.stdout.close)
        process.stdin.write(json.dumps(self.REQUEST) if hook_input is None else hook_input)
        process.stdin.close()
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def test_hook_reports_the_answer_to_claude_code(self):
        self.tracker.update([session("busy")])
        for decision in (ALLOW, DENY):
            with self.subTest(decision=decision):
                process = self.run_hook()
                deadline = time.monotonic() + 5
                permission = None
                while permission is None and time.monotonic() < deadline:
                    permission = self.get()[1]["conversations"][0].get("permission")
                self.assertEqual(self.answer(permission["id"], decision), 200)
                self.assertEqual(process.wait(timeout=5), 0)
                output = json.loads(process.stdout.read())["hookSpecificOutput"]
                self.assertEqual(output["hookEventName"], "PermissionRequest")
                self.assertEqual(output["decision"]["behavior"], decision)

    def test_hook_ends_when_the_mac_answered(self):
        self.tracker.update([session("busy")])
        process = self.run_hook()
        deadline = time.monotonic() + 5
        while "permission" not in self.get()[1]["conversations"][0] and time.monotonic() < deadline:
            pass
        self.finished = "now"
        self.assertEqual(process.wait(timeout=5), 0)
        self.assertEqual(process.stdout.read(), "")
        self.assertNotIn("permission", self.get()[1]["conversations"][0])

    def test_hook_leaves_the_prompt_alone_when_it_cannot_ask(self):
        with socket.socket() as unused:
            unused.bind(("127.0.0.1", 0))
            cases = [{"port": unused.getsockname()[1]}, {"hook_input": "{broken"}, {"hook_input": "[]"},
                     {"hook_input": "{}"}, {"hook_input": json.dumps({**self.REQUEST, "tool_name": "ExitPlanMode"})}]
            for case in cases:
                with self.subTest(case=case):
                    process = self.run_hook(**case)
                    self.assertEqual(process.wait(timeout=5), 0)
                    self.assertEqual(process.stdout.read(), "")


class StopWithParentTest(TempDirTest):
    def test_stops_when_input_closes(self):
        process = subprocess.Popen(
            [sys.executable, str(SERVER), "--host", "127.0.0.1", "--port", "0", "--data-dir", str(self.data_dir),
             "--claude", str(self.data_dir / "missing"), "--stop-with-parent"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        self.assertIn("Serving", process.stdout.readline())
        self.assertIsNone(process.poll())
        process.stdin.close()
        self.assertEqual(process.wait(timeout=5), -signal.SIGTERM)


class DemoTest(TempDirTest):
    # MAX_SUBAGENTS in the phone's Dashboard.kt. It counts the ones above this instead of drawing them.
    DRAWN_SUBAGENTS = 3
    # The lines of a command that fit there: DETAIL_HEIGHT divided by the line height of Detail.
    VISIBLE_COMMAND_LINES = 7
    SESSIONS = 12
    OTHER_STATES = ["working"] * 3 + ["idle"] * 5

    def test_scenes_show_every_state_each_time_round(self):
        tracker, desk, chats = ConversationTracker(), PermissionDesk(), ChatTracker()
        expected = [
            (["waiting", "working", "working", "idle"], "permission prompt", []),
            (["working", "waiting", "working", "idle"], "input needed", []),
            (["working", "waiting", "finished", "idle"], "input needed", []),
            (["working", "working", "finished", "idle"], None, []),
            (["working", "working", "working", "idle", "working"], None, ["Claude chat"]),
            (["working", "working", "working", "idle", "finished"], None, ["Claude chat"]),
            (["working", "working", "working", "idle", "finished"], None, ["Claude project"]),
        ]
        self.assertEqual(len(SCENES), len(expected))
        for index in range(2 * len(SCENES)):
            with self.subTest(index=index):
                request_id = show_scene(tracker, desk, chats, self.limits_file, index)
                conversations = tracker.snapshot() + chats.snapshot()
                states, reason, chat_folders = expected[index % len(expected)]
                self.assertEqual(request_id is not None, reason == "permission prompt")
                main = self.SESSIONS - len(OTHER_SESSIONS)
                self.assertEqual([c["state"] for c in conversations],
                                 states[:main] + self.OTHER_STATES + states[main:])
                self.assertEqual(next((c["reason"] for c in conversations if c["reason"]), None), reason)
                self.assertEqual([c["folder"] for c in conversations if c.get("kind") == "chat"], chat_folders)

    def test_one_conversation_has_more_subagents_than_the_phone_draws(self):
        subagents = demo_subagents("demo-login")
        self.assertGreater(len(subagents), self.DRAWN_SUBAGENTS)
        self.assertEqual(len(set(subagents)), len(subagents))

    def test_conversations_take_turns_to_have_the_latest_excerpt(self):
        latest = []
        for turn in range(2 * len(EXCERPTS)):
            now = turn * EXCERPT_TURN_SECONDS + 1000 * EXCERPT_TURN_SECONDS
            with mock.patch("demo.time.time", return_value=now):
                latest.append(max(EXCERPTS, key=demo_excerpt_time))
                self.assertEqual(demo_excerpt_time(latest[-1]), now)
        self.assertEqual(latest, 2 * list(EXCERPTS))
        self.assertIsNone(demo_excerpt_time("demo-tests"))

    def test_command_has_to_be_scrolled_on_the_phone(self):
        tracker, desk = ConversationTracker(), PermissionDesk()
        show_scene(tracker, desk, ChatTracker(), self.limits_file, 0)
        text = desk.add_to(tracker.snapshot())[0]["permission"]["text"]
        self.assertEqual(text, DEMO_COMMAND)
        self.assertGreater(len(text.splitlines()), self.VISIBLE_COMMAND_LINES)

    def test_scene_ends_when_answered_or_over(self):
        desk = PermissionDesk()
        answered = desk.ask("a", "/x", "Bash", {"command": "ls"})
        desk.decide("key", answered, ALLOW, sign_decision("key", answered, ALLOW, "x", "ls"))
        started = time.monotonic()
        play_scene(desk, answered)
        self.assertLess(time.monotonic() - started, 1)
        ignored = desk.ask("a", "/x", "Bash", {"command": "ls"})
        with mock.patch("demo.PERMISSION_SCENE_SECONDS", 0.01), mock.patch("demo.HOOK_POLL_SECONDS", 0.01):
            play_scene(desk, ignored)
        self.assertEqual(desk.poll(ignored), (False, None))

    def test_limits_are_current(self):
        show_scene(ConversationTracker(), PermissionDesk(), ChatTracker(), self.limits_file, 0)
        windows = json.loads(self.limits_file.read_text())["windows"]
        self.assertEqual(set(windows), {"five_hour", "seven_day"})
        for value in windows.values():
            self.assertEqual(set(value), {"used_percentage", "resets_at", "captured_at"})
            self.assertGreater(value["resets_at"], value["captured_at"])

    def home_with_unread_chat(self):
        home = self.data_dir / "home"
        folder = home / BLOBS_DIR.relative_to(Path.home()) / "1" / "00"
        folder.mkdir(parents=True)
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        unread = {**chat(read=None), "last_settled_at": now}
        (folder / "1").write_bytes(compressed(document({"queryKey": ["chat_conversation_list"], "data": [unread]})))
        tracker = ChatTracker()
        self.assertIsNone(poll_chats_once(tracker, ChatFile(folder.parent.parent)))
        self.assertEqual(len(tracker.snapshot()), 1)
        return home

    def test_demo_server_leaves_real_data_alone_and_needs_the_code(self):
        real = '{"windows": {}}'
        self.limits_file.write_text(real)
        load_certificate(self.data_dir / "certificate.pem")
        (self.data_dir / "access-code").write_text("test-access-code\n")
        temp_dir = self.data_dir / "temp"
        temp_dir.mkdir()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        process = subprocess.Popen(
            [sys.executable, str(SERVER), "--demo", "--host", "127.0.0.1", "--port", str(port),
             "--data-dir", str(self.data_dir), "--claude", str(self.data_dir / "missing")],
            stdout=subprocess.PIPE, text=True, env={**os.environ, "TMPDIR": str(temp_dir), "HOME": str(self.home_with_unread_chat())})
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.terminate)
        self.assertIn("demo data", process.stdout.readline())
        url = f"http://127.0.0.1:{port}/dashboard"
        with self.assertRaises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(url)
        refused.exception.close()
        self.assertEqual(refused.exception.code, 401)
        request = urllib.request.Request(url, headers={"X-View-Key": derive_key("test-access-code", VIEW_KEY)})
        body = {}
        deadline = time.monotonic() + 5
        while not (body.get("windows") and body.get("conversations")) and time.monotonic() < deadline:  # The first scene may take a moment.
            with urllib.request.urlopen(request) as response:
                body = json.loads(response.read())
        self.assertEqual(body["windows"]["five_hour"]["used_percentage"], 34)
        self.assertEqual([c.get("activity") for c in body["conversations"] if c["state"] == "working"],
                         [ACTIVITIES["demo-export"], ACTIVITIES["demo-tests"],
                          *(ACTIVITIES[s["sessionId"]] for s in OTHER_SESSIONS if s["status"] == "busy")])
        self.assertEqual([c.get("excerpt") for c in body["conversations"] if c["state"] == "working"],
                         [EXCERPTS["demo-export"], None, None, None, None])
        self.assertEqual([c.get("subagents") for c in body["conversations"] if c["state"] == "working"], [[]] * 5)
        self.assertEqual(len(body["conversations"]), self.SESSIONS)
        hook_request = urllib.request.Request(
            f"http://127.0.0.1:{port}/permissions", json.dumps(PermissionServerTest.REQUEST).encode(),
            {"X-Hook-Key": derive_key("test-access-code", HOOK_KEY)})
        with self.assertRaises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(hook_request)
        refused.exception.close()
        self.assertEqual(refused.exception.code, 401)
        time.sleep(0.3)  # Enough for a first look at the real chats, which must not happen.
        with urllib.request.urlopen(request) as response:
            self.assertNotIn(CHAT_ID, [c["id"] for c in json.loads(response.read())["conversations"]])
        self.assertEqual(self.limits_file.read_text(), real)
        self.assertEqual(len(list(temp_dir.iterdir())), 1)
        process.terminate()
        self.assertEqual(process.wait(timeout=5), 0)
        self.assertEqual(list(temp_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

"""Runs kuma.py as a shell would, against a fake Uptime Kuma. Run: python3 -m unittest test_kuma.py"""
import json, os, stat, subprocess, sys, tempfile, threading, unittest, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

GOOD = "good.jwt.token"
PASSWORD = "hunter2-correct"
SCRIPT = Path(__file__).with_name("kuma.py")
SECRETS = ("https://discord.example/webhook-secret", "monitor-password", "user:urlpass")


class FakeKuma(BaseHTTPRequestHandler):
    """Speaks Engine.IO 4 long polling like Kuma 2.5.8: sid, ping before data, acks, lists pushed after login."""

    def log_message(self, *args):
        pass

    def reply(self, code, text, headers=()):
        self.send_response(code)
        for header in headers:
            self.send_header(*header)
        self.end_headers()
        self.wfile.write(text.encode())

    def session(self):
        sid = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("sid", [None])[0]
        return self.server.sessions.get(sid)

    def do_GET(self):
        kuma = self.server
        if kuma.redirect_to:
            return self.reply(302, "", [("Location", kuma.redirect_to)])
        if "sid=" not in self.path:
            sid = f"s{len(kuma.sessions)}"
            kuma.sessions[sid] = {"queue": [], "ready": threading.Condition(), "in": False, "pong": True}
            return self.reply(200, "0" + json.dumps({"sid": sid, "upgrades": [], "pingInterval": 25000, "pingTimeout": 20000}))
        s = self.session()
        with s["ready"]:
            s["ready"].wait_for(lambda: s["queue"], timeout=1)
            packets, s["queue"] = s["queue"] or ["6"], []
        self.reply(200, "\x1e".join(packets))

    def push(self, s, *packets):
        with s["ready"]:
            s["queue"] += packets
            s["ready"].notify()

    def do_POST(self):
        s = self.session()
        for packet in self.rfile.read(int(self.headers["Content-Length"])).decode().split("\x1e"):
            if packet == "3":
                s["pong"] = True
            elif packet == "40":
                s["pong"] = False
                self.push(s, '40{"sid":"x"}', '42["info",{}]', "2")
            elif packet.startswith("42"):
                digits = len(packet[2:]) - len(packet[2:].lstrip("0123456789"))
                ack, (event, *args) = packet[2:2 + digits], json.loads(packet[2 + digits:])
                if not s["pong"]:
                    self.push(s, "1")  # Kuma drops a client that doesn't answer its ping
                elif event not in self.server.silent:
                    answer = getattr(self, "on_" + event)(s, *args)
                    self.push(s, f"43{ack}{json.dumps([answer])}")
        self.reply(200, "ok")

    def after_login(self, s):
        kuma = self.server
        s["in"] = True
        self.push(s, "42" + json.dumps(["monitorList", {str(k): v for k, v in kuma.monitors.items()}]),
                  "42" + json.dumps(["notificationList", kuma.notifications]),
                  "42" + json.dumps(["heartbeatList", "1", [{"time": "2026-11-24 01:00:00", "status": 0}, {"time": "2026-11-24 02:00:00", "status": 1}], True]))

    def on_login(self, s, data):
        if (data["username"], data["password"]) != ("alice", PASSWORD):
            return {"ok": False, "msg": "authIncorrectCreds", "msgi18n": True}
        if self.server.twofa and not data["token"]:
            return {"tokenRequired": True}
        if self.server.twofa and data["token"] != self.server.twofa:
            return {"ok": False, "msg": "authInvalidToken", "msgi18n": True}
        self.after_login(s)
        return {"ok": True, "token": GOOD}

    def on_loginByToken(self, s, token):
        if token != GOOD:
            return {"ok": False, "msg": "authInvalidToken", "msgi18n": True}
        self.after_login(s)
        return {"ok": True}

    def on_getMonitor(self, s, monitor_id):
        return {"ok": True, "monitor": self.server.monitors[monitor_id]} if s["in"] else {"ok": False, "msg": "You are not logged in."}

    def on_checkDomain(self, s, partial):
        return {"ok": False, "msg": "domain_expiry_unsupported_is_icann"} if "192.168" in partial["url"] else {"ok": True, "domain": "example.com"}

    def on_add(self, s, monitor):
        kuma = self.server
        if not all(isinstance(c, str) for c in monitor["accepted_statuscodes"]):
            return {"ok": False, "msg": "Accepted status codes are not all strings"}
        kuma.added.append(monitor)
        new = max(kuma.monitors) + 1
        kuma.monitors[new] = {**monitor, "id": new, "active": True, **kuma.mangle}
        return {"ok": True, "msg": "successAdded", "monitorID": new}

    def on_pauseMonitor(self, s, monitor_id):
        if monitor_id not in self.server.stuck:
            self.server.monitors[monitor_id]["active"] = False
        return {"ok": True}

    def on_resumeMonitor(self, s, monitor_id):
        self.server.monitors[monitor_id]["active"] = True
        return {"ok": True}


class KumaCli(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeKuma)
        self.server.sessions, self.server.added, self.server.mangle = {}, [], {}
        self.server.twofa = self.server.redirect_to = None
        self.server.silent, self.server.stuck = set(), {2}
        self.server.monitors = {
            1: {"id": 1, "name": "site", "type": "http", "url": "https://user:urlpass@site.example/", "active": True, "interval": 60,
                "maxretries": 2, "notificationIDList": {"7": True}, "basic_auth_pass": SECRETS[1], "headers": SECRETS[1]},
            2: {"id": 2, "name": "smb", "type": "port", "hostname": "192.168.1.5", "port": 445, "active": True, "interval": 60, "maxretries": 2},
        }
        self.server.notifications = [
            {"id": 7, "name": "Discord", "isDefault": True, "active": True, "config": SECRETS[0]},
            {"id": 8, "name": "Email", "isDefault": False, "active": True, "config": SECRETS[0]},
        ]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.folder = Path(home.name) / ".config" / "uptime-kuma"
        self.token_file = self.folder / "token"
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.env = {**os.environ, "HOME": home.name, "USERPROFILE": home.name, "KUMA_TIMEOUT": "5"}

    def kuma(self, *args, stdin=""):
        return subprocess.run([sys.executable, str(SCRIPT), *args], input=stdin, env=self.env, capture_output=True, text=True)

    def login(self, stdin=PASSWORD + "\n"):
        return self.kuma("setup", "--stdin", "--url", self.url, "--username", "alice", stdin=stdin)

    def set_up(self):
        result = self.login()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_setup_stores_only_the_token_privately_and_prints_no_secret(self):
        # GIVEN no saved token
        # WHEN the right password is given
        result = self.login()
        # THEN the token Kuma returned is saved
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.token_file.read_text().strip(), GOOD)
        # THEN the password is in no file, and neither secret is printed
        self.assertNotIn(PASSWORD, "".join(f.read_text() for f in self.folder.iterdir()))
        self.assertNotIn(PASSWORD, result.stdout + result.stderr)
        self.assertNotIn(GOOD, result.stdout + result.stderr)
        # THEN only the owner can read the token
        if os.name == "nt":
            acl = subprocess.run(["icacls", str(self.token_file)], capture_output=True, text=True).stdout
            self.assertEqual(acl.count(":("), 1, acl)
            self.assertIn(os.environ["USERNAME"], acl)
        else:
            self.assertEqual(stat.S_IMODE(self.token_file.stat().st_mode), 0o600)

    def test_setup_asks_for_a_2fa_code_when_kuma_wants_one(self):
        # GIVEN an account with 2FA
        self.server.twofa = "123456"
        # WHEN the password and then the code are given
        result = self.login(PASSWORD + "\n123456\n")
        # THEN the token is saved
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.token_file.read_text().strip(), GOOD)

    def test_wrong_2fa_code_saves_nothing(self):
        # GIVEN an account with 2FA
        self.server.twofa = "123456"
        # WHEN the code is wrong
        result = self.login(PASSWORD + "\n999999\n")
        # THEN it fails, says why, and saves nothing
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("wrong 2FA code", result.stderr)
        self.assertFalse(self.token_file.exists())

    def test_wrong_password_leaves_the_saved_token_alone(self):
        # GIVEN a saved working token
        self.set_up()
        # WHEN setup is run with a wrong password
        result = self.login("wrong-password\n")
        # THEN it fails without echoing it, and the token is still there
        self.assertIn("wrong username or password", result.stderr)
        self.assertNotIn("wrong-password", result.stdout + result.stderr)
        self.assertEqual(self.token_file.read_text().strip(), GOOD)

    def test_setup_refuses_where_the_password_would_show(self):
        # GIVEN no real terminal
        # WHEN setup is run
        result = self.kuma("setup", "--url", self.url, "--username", "alice", stdin=PASSWORD + "\n")
        # THEN it names where to run it, and saves nothing
        self.assertIn("run setup in PowerShell", result.stderr)
        self.assertFalse(self.token_file.exists())

    def test_missing_token_says_what_to_run(self):
        # GIVEN no saved token
        # WHEN listing
        result = self.kuma("list")
        # THEN it fails and names the command
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not set up", result.stderr)
        self.assertIn("kuma.py\" setup", result.stderr)

    def test_rejected_token_says_what_to_run_and_is_not_printed(self):
        # GIVEN a token Kuma no longer accepts
        self.set_up()
        self.token_file.write_text("stale.jwt.token\n")
        # WHEN listing
        result = self.kuma("list")
        # THEN it fails, names the command, and hides the token
        self.assertIn("rejected the saved token", result.stderr)
        self.assertIn("kuma.py\" setup", result.stderr)
        self.assertNotIn("stale.jwt.token", result.stdout + result.stderr)

    def test_list_shows_each_monitor_with_its_latest_status_and_no_secrets(self):
        # GIVEN two monitors, one with a login in its URL
        self.set_up()
        # WHEN listing
        result = self.kuma("list")
        # THEN each is one line, with the newest check's status
        self.assertEqual(result.stdout.splitlines(), [
            "1 | site | http | https://***@site.example/ | up | every 60 s, 2 retries | notify: Discord",
            "2 | smb | port | 192.168.1.5:445 | no check yet | every 60 s, 2 retries | notify: none"])

    def test_no_read_command_prints_a_stored_secret(self):
        # GIVEN monitors and notifications that carry secrets
        self.set_up()
        # WHEN using every read command
        text = "".join(r.stdout + r.stderr for r in (self.kuma("list"), self.kuma("show", "1"), self.kuma("notifications")))
        # THEN none of the secrets appear
        for secret in SECRETS:
            self.assertNotIn(secret, text)
        self.assertIn("Discord (default)", text)

    def test_add_sends_the_options_and_reads_the_monitor_back(self):
        # GIVEN a saved token
        self.set_up()
        # WHEN adding with every option
        result = self.kuma("add", "new", "https://new.example/health", "--interval", "30", "--retries", "3", "--retry-interval", "20",
                           "--notify", "Email", "--cert-expiry", "--domain-expiry")
        # THEN Kuma got them
        self.assertEqual(result.returncode, 0, result.stderr)
        sent = self.server.added[0]
        self.assertEqual((sent["interval"], sent["maxretries"], sent["retryInterval"], sent["timeout"]), (30, 3, 20, 24))
        self.assertEqual((sent["expiryNotification"], sent["domainExpiryNotification"]), (True, True))
        self.assertEqual(sent["notificationIDList"], {"8": True})
        # THEN the read-back is printed
        self.assertEqual(json.loads(result.stdout)["notifications"], ["Email"])

    def test_add_uses_the_default_notification_and_no_expiry_unless_asked(self):
        # GIVEN a saved token
        self.set_up()
        # WHEN adding with no options
        self.kuma("add", "plain", "http://192.168.1.5:8092/health")
        # THEN the default notification is on and the expiry checks are off
        sent = self.server.added[0]
        self.assertEqual(sent["notificationIDList"], {"7": True})
        self.assertEqual((sent["expiryNotification"], sent["domainExpiryNotification"]), (False, False))

    def test_add_refuses_bad_requests_without_adding_anything(self):
        # GIVEN a saved token
        self.set_up()
        # WHEN the request is a duplicate, unsupported or malformed
        results = [self.kuma("add", *a) for a in (
            ("site", "https://other.example/"),
            ("x", "ftp://x.example/"),
            ("x", "https://a:b@x.example/"),
            ("x", "http://x.example/", "--cert-expiry"),
            ("x", "http://192.168.1.5/", "--domain-expiry"),
            ("x", "https://x.example/", "--notify", "Nope"),
            ("x", "https://x.example/", "--interval", "5"),
        )]
        # THEN each fails
        self.assertTrue(all(r.returncode != 0 for r in results))
        # THEN nothing was added
        self.assertEqual(self.server.added, [])

    def test_add_fails_when_kuma_stored_something_else(self):
        # GIVEN a Kuma that drops the certificate option
        self.set_up()
        self.server.mangle = {"expiryNotification": False}
        # WHEN adding with it
        result = self.kuma("add", "new", "https://new.example/", "--cert-expiry")
        # THEN the command fails and names the field
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("expiryNotification", result.stderr)

    def test_pause_and_resume_confirm_the_state(self):
        # GIVEN a running monitor
        self.set_up()
        # WHEN pausing, then resuming
        paused, resumed = self.kuma("pause", "1"), self.kuma("resume", "1")
        # THEN both are confirmed
        self.assertEqual(paused.stdout.strip(), "1 site = paused (confirmed)")
        self.assertEqual(resumed.stdout.strip(), "1 site = running (confirmed)")

    def test_pause_that_does_not_take_is_reported(self):
        # GIVEN a monitor that stays running
        self.set_up()
        # WHEN pausing it
        result = self.kuma("pause", "2")
        # THEN the command fails and says so
        self.assertEqual(result.returncode, 1)
        self.assertIn("NOT confirmed", result.stdout)

    def test_unknown_monitor_fails(self):
        # GIVEN a saved token
        self.set_up()
        # WHEN reading a monitor that isn't there
        result = self.kuma("show", "99")
        # THEN it says so
        self.assertIn("no monitor 99", result.stderr)

    def test_silent_kuma_times_out(self):
        # GIVEN a Kuma that never answers a login
        self.set_up()
        self.server.silent = {"loginByToken"}
        self.env["KUMA_TIMEOUT"] = "1"
        # WHEN listing
        result = self.kuma("list")
        # THEN it gives up
        self.assertNotEqual(result.returncode, 0)

    def test_redirect_is_not_followed(self):
        # GIVEN a server that redirects elsewhere
        self.set_up()
        self.server.redirect_to = "http://127.0.0.1:9/"
        # WHEN listing
        result = self.kuma("list")
        # THEN it stops there
        self.assertIn("HTTP 302", result.stderr)

    def test_something_that_is_not_kuma_is_reported_without_a_traceback(self):
        # GIVEN a URL that can't be Kuma
        # WHEN setup is pointed at a closed port
        result = self.kuma("setup", "--stdin", "--url", "http://127.0.0.1:9", "--username", "alice", stdin=PASSWORD + "\n")
        # THEN it says so plainly
        self.assertIn("cannot talk to", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()

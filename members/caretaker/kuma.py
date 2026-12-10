#!/usr/bin/env python3
"""Use Uptime Kuma (2.5.8) over its socket.io API. Stdlib only, so it runs anywhere Python does.

Kuma has no REST API for monitors; its own page uses socket.io, and this speaks the same protocol over
HTTP long polling. Event names and payloads follow server/server.js and src/pages/EditMonitor.vue in 2.5.8.
"""
import argparse, getpass, json, os, re, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

CONFIG = Path.home() / ".config" / "uptime-kuma"
URL = CONFIG / "url"
TOKEN = CONFIG / "token"
TIMEOUT = float(os.environ.get("KUMA_TIMEOUT", 40))
SETUP_HELP = f'ask the person to run this in their own terminal: python "{Path(__file__).resolve()}" setup --url <the Uptime Kuma address>'
STATUS = {0: "down", 1: "up", 2: "pending", 3: "maintenance"}
# Kuma also returns passwords, headers, tokens and webhook URLs. Only these fields are ever printed.
SHOWN = ("id", "name", "type", "url", "hostname", "port", "active", "interval", "retryInterval", "maxretries",
         "timeout", "accepted_statuscodes", "expiryNotification", "domainExpiryNotification")
# The defaults Kuma's own "Add New Monitor" form sends for an HTTP monitor.
HTTP_DEFAULTS = {
    "type": "http", "parent": None, "wsSubprotocol": "", "method": "GET", "protocol": None, "location": "world",
    "ipFamily": None, "resendInterval": 0, "retryOnlyOnStatusCodeFailure": False, "ignoreTls": False,
    "upsideDown": False, "maxredirects": 10, "accepted_statuscodes": ["200-299"], "saveResponse": False,
    "saveErrorResponse": True, "responseMaxLength": 1024, "dns_resolve_type": "A", "dns_resolve_server": "",
    "docker_container": "", "docker_host": None, "proxyId": None, "basic_auth_user": "", "basic_auth_pass": "",
    "bearer_token": "", "mqttUsername": "", "mqttPassword": "", "mqttTopic": "", "mqttWebsocketPath": "",
    "mqttSuccessMessage": "", "mqttCheckType": "keyword", "authMethod": None,
    "oauth_auth_method": "client_secret_basic", "httpBodyEncoding": "json", "kafkaProducerBrokers": [],
    "kafkaProducerSaslOptions": {"mechanism": "None"}, "cacheBust": False, "kafkaProducerSsl": False,
    "kafkaProducerAllowAutoTopicCreation": False, "gamedigGivenPortOnly": True, "gamedigToken": "",
    "remote_browser": None, "screenshot_delay": 0, "rabbitmqNodes": [], "rabbitmqUsername": "",
    "rabbitmqPassword": "", "conditions": [], "system_service_name": "", "sshAuthMethod": "password",
    "ntpStratumThreshold": 5, "ntpTimeOffsetThreshold": 1000, "ntpRootDispersionThreshold": 500,
    "ping_count": 3, "ping_numeric": True, "packetSize": 56, "ping_per_request_timeout": 2,
}


def die(message):
    sys.exit(f"kuma: {message}")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # a redirect could carry the password or token to another host


# No proxy either, for the same reason.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)


class Kuma:
    """One socket.io connection (Engine.IO 4, long polling)."""

    def __init__(self, url):
        self.url, self.sid, self.next_id = url, None, 0
        self.acks, self.monitors, self.notifications, self.beats = {}, {}, [], {}
        self.joined = False
        self.deadline = time.monotonic() + TIMEOUT
        self.poll()
        self.send("40")
        self.until(lambda: self.joined)

    def http(self, data=None):
        query = {"EIO": "4", "transport": "polling"}
        if self.sid:
            query["sid"] = self.sid
        req = urllib.request.Request(f"{self.url}/socket.io/?{urllib.parse.urlencode(query)}",
                                     data=None if data is None else data.encode(), headers={"Content-Type": "text/plain;charset=UTF-8"})
        try:
            with OPENER.open(req, timeout=max(0.1, self.deadline - time.monotonic())) as resp:
                return resp.read().decode()
        except urllib.error.HTTPError as e:
            die(f"HTTP {e.code} from {self.url}: is that Uptime Kuma?")
        except (OSError, UnicodeDecodeError) as e:
            die(f"cannot talk to {self.url}: {e}")

    def send(self, packet):
        self.http(packet)

    def poll(self):
        for packet in self.http().split("\x1e"):
            try:
                self.handle(packet)
            except (ValueError, KeyError, IndexError, TypeError):
                die(f"{self.url} sent something that isn't Uptime Kuma's protocol")

    def handle(self, packet):
        if packet.startswith("0"):
            self.sid = json.loads(packet[1:])["sid"]
        elif packet == "2":
            self.send("3")
        elif packet.startswith("40"):
            self.joined = True
        elif packet.startswith("43"):
            ack, body = re.fullmatch(r"43(\d+)(.*)", packet, re.S).groups()
            self.acks[int(ack)] = json.loads(body)[0]
        elif packet.startswith("42"):
            event, *args = json.loads(packet[2:])
            if event == "monitorList":
                self.monitors = {int(k): v for k, v in args[0].items()}
            elif event == "notificationList":
                self.notifications = args[0]
            elif event == "heartbeatList" and args[1]:
                self.beats[int(args[0])] = max(args[1], key=lambda b: b["time"])
        elif packet == "1" or packet.startswith(("41", "44")):
            die("Uptime Kuma closed the connection")

    def until(self, done):
        while not done():
            if time.monotonic() >= self.deadline:
                die(f"Uptime Kuma didn't answer within {TIMEOUT:g} s")
            self.poll()

    def call(self, event, *args):
        self.deadline = time.monotonic() + TIMEOUT
        ack, self.next_id = self.next_id, self.next_id + 1
        self.send(f"42{ack}{json.dumps([event, *args])}")
        self.until(lambda: ack in self.acks)
        return self.acks.pop(ack)

    def must(self, event, *args):
        reply = self.call(event, *args)
        if not reply.get("ok"):
            die(f"Uptime Kuma refused {event}: {reply.get('msg')}")
        return reply


def login():
    if not (URL.exists() and TOKEN.exists()):
        die(f"not set up, {URL} or {TOKEN} is missing: {SETUP_HELP}")
    kuma = Kuma(URL.read_text().strip())
    if not kuma.call("loginByToken", TOKEN.read_text().strip()).get("ok"):
        die(f"Uptime Kuma rejected the saved token (password changed, or the account is off): {SETUP_HELP}")
    return kuma


def ask_hidden(prompt, stdin):
    value = sys.stdin.readline() if stdin else getpass.getpass(prompt)
    return value.rstrip("\r\n")


def setup(args):
    url = args.url.rstrip("/")
    if not re.fullmatch(r"https?://[^/\s@]+", url):
        die("the URL should look like http://my-nas:3001")
    username = args.username
    # Git Bash is no terminal to Python: it would show the password as it is typed.
    if not args.stdin and not sys.stdin.isatty():
        die("the password can't be hidden here: run setup in PowerShell or Command Prompt")
    if not args.stdin:
        username = input(f"Uptime Kuma username{f' [{username}]' if username else ''}: ").strip() or username
    if not username:
        die("pass --username (or type it at the prompt)")
    creds = {"username": username, "password": ask_hidden("Password (hidden): ", args.stdin), "token": ""}
    kuma = Kuma(url)
    reply = kuma.call("login", creds)
    if reply.get("tokenRequired"):
        creds["token"] = ask_hidden("2FA code (hidden): ", args.stdin).strip()
        reply = kuma.call("login", creds)
    token = reply.get("token")
    if not reply.get("ok") or not token:
        reason = {"authIncorrectCreds": "wrong username or password", "authInvalidToken": "wrong 2FA code"}.get(reply.get("msg"), reply.get("msg"))
        die(f"login failed: {reason}. Nothing was saved")
    if not Kuma(url).call("loginByToken", token).get("ok"):
        die("Uptime Kuma wouldn't accept the token it just gave. Nothing was saved")
    CONFIG.mkdir(parents=True, exist_ok=True)
    URL.write_text(url + "\n")
    TOKEN.touch()
    # Lock the file while it is still empty.
    if os.name == "nt":
        subprocess.run(["icacls", str(TOKEN), "/inheritance:r", "/grant:r", f"{os.environ['USERNAME']}:F"], check=True, capture_output=True)
    else:
        TOKEN.chmod(0o600)
    TOKEN.write_text(token + "\n")
    print(f"Logged in as {username}. Saved the login token (not the password) to {TOKEN}, for {url}")


def clean_url(url):
    return re.sub(r"//[^/@]*@", "//***@", url or "")


def names(kuma, monitor):
    chosen = {str(k) for k, on in (monitor.get("notificationIDList") or {}).items() if on}
    return [n["name"] for n in kuma.notifications if str(n["id"]) in chosen]


def read_back(kuma, monitor_id):
    return kuma.must("getMonitor", monitor_id)["monitor"]


def show_monitor(kuma, m):
    shown = {k: m.get(k) for k in SHOWN}
    shown["url"] = clean_url(m.get("url"))
    shown["notifications"] = names(kuma, m)
    shown["status"] = STATUS.get(kuma.beats.get(m["id"], {}).get("status"), "no check yet")
    print(json.dumps(shown, indent=2))


def existing(kuma, monitor_id):
    if monitor_id not in kuma.monitors:
        die(f"no monitor {monitor_id}. Use list to get the id")


def list_monitors(args):
    kuma = login()
    for m in sorted(kuma.monitors.values(), key=lambda m: m["id"]):
        status = STATUS.get(kuma.beats.get(m["id"], {}).get("status"), "no check yet") if m.get("active") else "paused"
        target = clean_url(m.get("url")) if m["type"] in ("http", "keyword", "json-query") else f"{m.get('hostname') or ''}:{m.get('port') or ''}"
        print(f"{m['id']} | {m['name']} | {m['type']} | {target} | {status} | every {m.get('interval')} s, {m.get('maxretries')} retries | notify: {', '.join(names(kuma, m)) or 'none'}")


def notifications(args):
    for n in login().notifications:
        print(f"{n['name']}{' (default)' if n.get('isDefault') else ''}{'' if n.get('active') else ' (off)'}")


def show(args):
    kuma = login()
    existing(kuma, args.id)
    show_monitor(kuma, read_back(kuma, args.id))


def add(args):
    parts = urllib.parse.urlsplit(args.url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        die("the monitor's URL must start with http:// or https://")
    if parts.username or parts.password:
        die("don't put a login in the monitor's URL")
    if args.cert_expiry and parts.scheme != "https":
        die("--cert-expiry needs an https:// URL")
    if args.interval < 20 or args.retry_interval < 20 or args.retries < 0:
        die("intervals must be at least 20 seconds, and retries 0 or more")
    kuma = login()
    for m in kuma.monitors.values():
        if m["name"] == args.name or m.get("url") == args.url:
            die(f"monitor {m['id']} already has that name or URL. Nothing was added")
    if args.no_notify:
        chosen = []
    elif args.notify:
        chosen = [n for n in kuma.notifications if n["name"] in args.notify]
        missing = set(args.notify) - {n["name"] for n in chosen}
        if missing:
            die(f"no notification named {', '.join(sorted(missing))}. Use notifications to list them")
    else:
        chosen = [n for n in kuma.notifications if n.get("isDefault")]
        if not chosen:
            die("Kuma has no default notification: name one with --notify, or pass --no-notify")
    if args.domain_expiry:
        kuma.must("checkDomain", {"type": "http", "url": args.url})
    want = {"name": args.name, "url": args.url, "interval": args.interval, "retryInterval": args.retry_interval,
            "maxretries": args.retries, "expiryNotification": args.cert_expiry, "domainExpiryNotification": args.domain_expiry}
    reply = kuma.must("add", {**HTTP_DEFAULTS, **want, "timeout": args.interval * 8 // 10,
                              "notificationIDList": {str(n["id"]): True for n in chosen}})
    monitor = read_back(kuma, reply["monitorID"])
    show_monitor(kuma, monitor)
    wrong = [k for k, v in want.items() if monitor.get(k) != v]
    if sorted(names(kuma, monitor)) != sorted(n["name"] for n in chosen):
        wrong.append("notifications")
    if not monitor.get("active"):
        wrong.append("active")
    if wrong:
        die(f"monitor {monitor['id']} was added, but Kuma reports something else for: {', '.join(wrong)}")


def toggle(args):
    kuma = login()
    existing(kuma, args.id)
    kuma.must(args.command + "Monitor", args.id)
    active = bool(read_back(kuma, args.id).get("active"))
    ok = active == (args.command == "resume")
    print(f"{args.id} {kuma.monitors[args.id]['name']} = {'running' if active else 'paused'} ({'confirmed' if ok else 'NOT confirmed'})")
    sys.exit(0 if ok else 1)


def main():
    sys.stdout.reconfigure(errors="replace")  # Windows consoles can't print every monitor name
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("setup", help="log in (hidden prompts) and store the login token; the person runs this")
    p.add_argument("--url", required=True, help="Uptime Kuma's address, e.g. http://my-nas:3001")
    p.add_argument("--username", help="asked for when not given")
    p.add_argument("--stdin", action="store_true", help=argparse.SUPPRESS)  # for the tests
    p.set_defaults(run=setup)
    sub.add_parser("list", help="list every monitor with its last status").set_defaults(run=list_monitors)
    sub.add_parser("notifications", help="list notification names").set_defaults(run=notifications)
    p = sub.add_parser("show", help="read one monitor back")
    p.add_argument("id", type=int)
    p.set_defaults(run=show)
    p = sub.add_parser("add", help="add an HTTP(s) monitor, then read it back")
    p.add_argument("name")
    p.add_argument("url")
    p.add_argument("--interval", type=int, default=60, help="seconds between checks (default 60)")
    p.add_argument("--retries", type=int, default=2, help="failures before it counts as down (default 2)")
    p.add_argument("--retry-interval", type=int, default=60, help="seconds between retries (default 60)")
    p.add_argument("--notify", action="append", help="notification name; repeatable (default: Kuma's default ones)")
    p.add_argument("--no-notify", action="store_true")
    p.add_argument("--cert-expiry", action="store_true", help="warn before the certificate expires")
    p.add_argument("--domain-expiry", action="store_true", help="warn before the domain expires")
    p.set_defaults(run=add)
    for name in ("pause", "resume"):
        p = sub.add_parser(name, help=f"{name} a monitor, then read it back")
        p.add_argument("id", type=int)
        p.set_defaults(run=toggle)
    args = parser.parse_args()
    try:
        args.run(args)
    except (EOFError, KeyboardInterrupt):
        die("cancelled")


if __name__ == "__main__":
    main()

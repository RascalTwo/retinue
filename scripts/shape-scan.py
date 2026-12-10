#!/usr/bin/env python3
"""shape-scan.py <dir> — fail on anything SHAPED like a private value, known or not.

private-scan.sh only finds values someone listed. This finds whole kinds of value without knowing
them: an email outside the example domains, an IP outside the documentation ranges, a home folder
with a real user name in it, a tailnet hostname, a token-shaped string. The rules are generic, so they
live in the public repo. Exit 1 on any hit, printing file:line, the rule, and what matched.
"""
import ipaddress, math, os, re, sys

EXAMPLE_DOMAIN = re.compile(r"(^|\.)(example(\.(com|org|net))?|invalid|test|localhost|local)$|(^|\.)example\.|(^|\.)my-tailnet\.ts\.net$", re.I)
ALLOWED_EMAILS = {"noreply@anthropic.com", "git@github.com"}
SENDER_ONLY = re.compile(r"^(no-?reply|do-?not-?reply|notifications?)@", re.I)  # a service's sender, not a person
NEUTRAL_NAMES = {"you", "<you>", "alice", "bob", "user", "username", "me", "j", "name", "%username%"}
DOC_NETS = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "0.0.0.0/32", "255.255.255.255/32",
            "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24",
            # the stock defaults docs and tests reach for; a real home LAN is on the private list instead
            "192.168.0.0/24", "192.168.1.0/24", "10.0.0.0/24")]
TOKEN_PREFIX = re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|sk-(ant-|proj-)?[A-Za-z0-9_-]{20,}|"
                          r"xox[abpr]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|glpat-[\w-]{20}|AIza[\w-]{35})\b")
ALLOW = "shape-scan: " + "allow"  # split so this line is not itself exempt
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv"}
SKIP_FILES = re.compile(r"(package-lock\.json|\.lock|\.svg|\.png|\.jpe?g|\.webm|\.ico|\.woff2?)$")

RULES = [
    ("email", re.compile(r"\b[\w.+-]+@([A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b")),
    ("ip", re.compile(r"(?<![\w.])(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(?![\w.])")),
    ("home-path", re.compile(r"(?:/Users/|/home/|[A-Za-z]:[\\/]+[Uu][Ss][Ee][Rr][Ss][\\/]+)([^/\\\s'\"`),;:]+)")),  # shape-scan: allow
    ("tailnet", re.compile(r"\b[\w-]+(?:\.[\w-]+)*\.ts\.net\b", re.I)),
    ("token", TOKEN_PREFIX),
    ("random", re.compile(r"(?<![/,\w])[A-Za-z0-9+_-]{40,}\b")),
]

def entropy(s: str) -> float:
    return -sum(s.count(c) / len(s) * math.log2(s.count(c) / len(s)) for c in set(s))

def allowed(rule: str, m: re.Match) -> bool:
    text = m.group(0)
    if rule == "email":
        return text.lower() in ALLOWED_EMAILS or bool(SENDER_ONLY.match(text)) or bool(EXAMPLE_DOMAIN.search(text.split("@", 1)[1]))
    if rule == "ip":
        try:
            ip = ipaddress.ip_address(m.group(1))
        except ValueError:
            return True  # 999.1.1.1 or a version string: not an address
        return any(ip in n for n in DOC_NETS)
    if rule == "home-path":
        name = m.group(1)
        return (name.lower() in NEUTRAL_NAMES or len(name) <= 2 or "%" in name or name.startswith(("$", "~", "{", "<", ".", "…"))
                or re.search(r"\.[A-Za-z0-9]{2,4}$", name) is not None)  # a file in the folder, not a user name
    if rule == "tailnet":
        return bool(re.match(r"^(my-tailnet|example|[\w-]+\.example|my-[\w-]+\.my-tailnet)\.ts\.net$", text, re.I))
    if rule == "random":
        # A random-looking string: mixed case and digits, not hex (hashes), high entropy.
        # 40+ characters with no slash (paths), not hex (hashes), mixed case and digits, and close to
        # uniformly random: a real key of that length scores about 5; identifiers and dataset names well under.
        return (re.fullmatch(r"[0-9a-fA-F]+", text) is not None or not (re.search(r"[a-z]", text)
                and re.search(r"[A-Z]", text) and re.search(r"\d", text)) or entropy(text) < 4.6)
    return False

def scan(root: str) -> list[str]:
    hits = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for f in files:
            p = os.path.join(d, f)
            if SKIP_FILES.search(f):
                continue
            try:
                lines = open(p, encoding="utf-8").read().splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            for n, line in enumerate(lines, 1):
                if ALLOW in line:  # a deliberate fake or a rule's own text, marked where a reviewer sees it
                    continue
                for rule, rx in RULES:
                    for m in rx.finditer(line):
                        if not allowed(rule, m):
                            hits.append(f"{os.path.relpath(p, root)}:{n}: {rule}: {m.group(0)[:80]}")
    return hits

if __name__ == "__main__":
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    found = scan(root)
    print("\n".join(found))
    print(f"shape-scan: {len(found)} hit(s) in {root}" if found else f"shape-scan: clean ({root})", file=sys.stderr)
    sys.exit(1 if found else 0)

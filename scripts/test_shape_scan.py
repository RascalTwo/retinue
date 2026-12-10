#!/usr/bin/env python3
"""Each shape rule blocks a planted real-looking value and lets the neutral example of it through. Run: python3 scripts/test_shape_scan.py"""
import importlib.util, os, tempfile, unittest

spec = importlib.util.spec_from_file_location("shape_scan", os.path.join(os.path.dirname(os.path.abspath(__file__)), "shape-scan.py"))
ss = importlib.util.module_from_spec(spec); spec.loader.exec_module(ss)

# Planted values are built from pieces, so this file never holds a home-folder path literally (the
# private-value scan of the public tree would rightly stop on it).
USERS, CUSERS = "/Us" + "ers/", "C:" + "\\" + "Users" + "\\"

def hits(text: str) -> list[str]:
    with tempfile.TemporaryDirectory() as d:
        open(os.path.join(d, "f.md"), "w").write(text + "\n")
        return [h.split(": ", 2)[1] for h in ss.scan(d)]

class Planted(unittest.TestCase):
    def test_blocks_each_kind(self):
        for rule, text in [
            ("email", "write to jane.doe@acme-corp.com"),  # shape-scan: allow
            ("ip", "ssh 100.71.20.4"),  # shape-scan: allow
            ("ip", "the router is 172.16.40.1"),  # shape-scan: allow
            ("home-path", "open " + USERS + "janedoe/notes"),  # shape-scan: allow
            ("home-path", CUSERS + "JaneDoe\\Desktop"),  # shape-scan: allow
            ("home-path", "/home/janedoe/.config"),  # shape-scan: allow
            ("tailnet", "https://box.tail1234ab.ts.net:8447"),  # shape-scan: allow
            ("token", "token ghp_" + "Ab3" * 12),  # shape-scan: allow
            ("token", "AKIA" + "ABCDEFGHIJKLMNOP"),  # shape-scan: allow
            ("random", "key=" + "q8Z3xK7mP2vR9tL4wN6yB1cF5hJ0dG8sA3eU7iO2"),  # shape-scan: allow
        ]:
            with self.subTest(rule=rule, text=text):
                self.assertIn(rule, hits(text))

    def test_passes_neutral_examples(self):
        for text in [
            "mail you@work.example or alice@example.com", "notifications@github.com sent it",
            "connect to 192.0.2.7 or 127.0.0.1, version 1.2.3.4.5", "the LAN default 192.168.1.5",
            USERS + "you/notes, /home/alice, %USERPROFILE%\\.config, " + CUSERS + "<you>\\x, /home/x",
            "https://my-pc.my-tailnet.ts.net", "commit 4246107a1b2c3d4e5f60718293a4b5c6d7e8f901",
            "FoodData_Central_branded_food_csv_2026-10-29", "path/to/experiments/speakers/README",
        ]:
            with self.subTest(text=text):
                self.assertEqual(hits(text), [])

if __name__ == "__main__":
    unittest.main()

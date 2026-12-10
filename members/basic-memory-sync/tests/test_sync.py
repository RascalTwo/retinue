import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sync


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


class MemorySyncJourney(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bare = self.root / "memory.git"
        subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(self.bare)],
                       check=True, capture_output=True)
        seed = self.root / "seed"
        subprocess.run(["git", "init", "--initial-branch=main", str(seed)],
                       check=True, capture_output=True)
        git(seed, "config", "user.name", "Test")
        git(seed, "config", "user.email", "test@example.invalid")
        (seed / "note.md").write_text("# Memory\n\nOriginal fact.\n", encoding="utf-8")
        git(seed, "add", "note.md")
        git(seed, "commit", "-m", "baseline")
        git(seed, "remote", "add", "origin", str(self.bare))
        git(seed, "push", "origin", "main")
        self.pc = self.root / "pc"
        self.mac = self.root / "mac"
        self.coordinator = self.root / "coordinator"
        for folder in (self.pc, self.mac, self.coordinator):
            subprocess.run(["git", "clone", "--branch", "main", str(self.bare), str(folder)],
                           check=True, capture_output=True)
            git(folder, "config", "user.name", folder.name)
            git(folder, "config", "user.email", f"{folder.name}@example.invalid")
        for folder, branch in ((self.pc, "pc"), (self.mac, "mac")):
            git(folder, "switch", "-c", branch)
        self.pc_cfg = self.root / "pc.json"
        self.mac_cfg = self.root / "mac.json"
        self.coord_cfg = self.root / "coordinator.json"
        self._config(self.pc_cfg, {"repo": str(self.pc), "device": "pc", "log": str(self.root / "pc.log"),
                                   "ollama_url": "http://127.0.0.1:1/api/chat",
                                   "model": "missing"})
        self._config(self.mac_cfg, {"repo": str(self.mac), "device": "mac", "log": str(self.root / "mac.log")})
        self._config(self.coord_cfg, {"repo": str(self.coordinator),
                                      "coordinator_repo": str(self.coordinator),
                                      "log": str(self.root / "coordinator.log"),
                                      "ollama_url": "http://127.0.0.1:1/api/chat", "model": "missing"})

    def tearDown(self):
        self.tmp.cleanup()

    def _config(self, path, values):
        values["remote"] = "origin"
        values["staging"] = str(self.root / f"stage-{path.stem}")
        path.write_text(json.dumps(values), encoding="utf-8")

    def _load(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def test_simultaneous_edits_are_published_with_both_versions_for_review(self):
        # GIVEN both devices have the same baseline and make incompatible edits offline
        (self.pc / "note.md").write_text("# Memory\n\nPC says tea is best.\n", encoding="utf-8")
        (self.mac / "note.md").write_text("# Memory\n\nMac says coffee is best.\n", encoding="utf-8")
        (self.pc / "pc-capture.md").write_text("# PC capture\n", encoding="utf-8")
        (self.mac / "mac-capture.md").write_text("# Mac capture\n", encoding="utf-8")

        # WHEN each device publishes its own branch and the PC coordinates the merge
        sync.client_cycle(self._load(self.pc_cfg))
        sync.client_cycle(self._load(self.mac_cfg))
        sync.coordinator_cycle(self._load(self.coord_cfg))

        # THEN main contains a review marker and both exact conflicting claims, no Git markers
        content = git(self.coordinator, "show", "origin/main:note.md")
        self.assertIn("Needs review", content)
        self.assertIn("PC says tea is best.", content)
        self.assertIn("Mac says coffee is best.", content)
        self.assertNotIn("<<<<<<<", content)
        self.assertNotIn("=======", content)
        self.assertNotIn(">>>>>>>", content)
        self.assertIn("pc-capture.md", git(self.coordinator, "ls-tree", "-r", "--name-only", "origin/main"))
        self.assertIn("mac-capture.md", git(self.coordinator, "ls-tree", "-r", "--name-only", "origin/main"))
        self.assertNotEqual(git(self.coordinator, "rev-parse", "refs/remotes/origin/pc"),
                            git(self.coordinator, "rev-parse", "refs/remotes/origin/mac"))

        # WHEN clients next sync, both can fast-forward without losing the merged note
        sync.client_cycle(self._load(self.pc_cfg))
        sync.client_cycle(self._load(self.mac_cfg))
        for folder in (self.pc, self.mac):
            local = (folder / "note.md").read_text(encoding="utf-8")
            self.assertIn("PC says tea is best.", local)
            self.assertIn("Mac says coffee is best.", local)

    def test_offline_client_keeps_committed_edit(self):
        # GIVEN the remote is unavailable while a memory edit is made
        (self.mac / "offline.md").write_text("# Local-only fact\n", encoding="utf-8")
        config = self._load(self.mac_cfg)
        git(self.mac, "remote", "set-url", "origin", str(self.root / "missing.git"))

        # WHEN the client cycle cannot reach the remote
        self.assertEqual(sync.client_cycle(config), 0)

        # THEN the offline edit remains committed on the device
        self.assertEqual((self.mac / "offline.md").read_text(encoding="utf-8"),
                         "# Local-only fact\n")
        self.assertIn("offline.md", git(self.mac, "show", "--format=", "--name-only", "HEAD"))

    def test_model_omission_falls_back_to_both_verbatim_claims(self):
        # GIVEN a model returns valid JSON that marks review but drops the PC claim
        answer = json.dumps({"message": {"content": json.dumps({
            "merged_markdown": "## Needs review\n\nMac says coffee is best."
        })}}).encode()
        conflict = ("# Memory\n<<<<<<< HEAD\nPC says tea is best.\n=======\n"
                    "Mac says coffee is best.\n>>>>>>> mac\n")

        # WHEN the coordinator validates the model's proposal
        with patch("sync.urllib.request.urlopen", return_value=io.BytesIO(answer)):
            result = sync.safe_merge(self._load(self.coord_cfg), "note.md", conflict)

        # THEN the model proposal is rejected and both original claims remain reviewable
        self.assertIn("Needs review", result)
        self.assertIn("PC says tea is best.", result)
        self.assertIn("Mac says coffee is best.", result)
        self.assertNotIn("<<<<<<<", result)

    def test_delete_vs_edit_is_explicitly_reviewed(self):
        # GIVEN one version deleted text that the other version edited
        conflict = ("<<<<<<< HEAD\n=======\nThe Mac preference is coffee.\n"
                    ">>>>>>> mac\n")

        # WHEN the resolver handles a deletion conflict without a model proposal
        result = sync.safe_merge(self._load(self.coord_cfg), "note.md", conflict, "main", "mac")

        # THEN the deletion and retained edit are both explicit for the human reviewer
        self.assertIn("Needs review", result)
        self.assertIn("This side deleted the conflicting text.", result)
        self.assertIn("The Mac preference is coffee.", result)

    def test_stable_commit_accepts_a_completed_deletion(self):
        # GIVEN a tracked note is intentionally deleted before a sync cycle
        note = self.pc / "to-delete.md"
        note.write_text("old note\n", encoding="utf-8")
        git(self.pc, "add", "to-delete.md")
        git(self.pc, "commit", "-m", "add deletable note")
        note.unlink()

        # WHEN the client snapshots the deletion
        sync.stable_commit(self.pc, "delete note")

        # THEN Git records the deletion as a normal durable edit
        self.assertNotEqual(subprocess.run(["git", "-C", str(self.pc), "cat-file", "-e",
                                            "HEAD:to-delete.md"], capture_output=True,
                            check=False).returncode, 0)

    def test_only_one_coordinator_holds_the_process_lock(self):
        # GIVEN one PC cycle already owns the OS lock
        lock = self.root / "coordinator.lock"

        # WHEN a second coordinator cycle reaches the same lock
        with sync.coordinator_lock(lock) as first, sync.coordinator_lock(lock) as second:
            # THEN the second cycle yields and can wait for the next tick
            self.assertTrue(first)
            self.assertFalse(second)

    def test_config_accepts_powershell_utf8_bom(self):
        # GIVEN a Windows PowerShell 5 config file encoded as UTF-8 with a BOM
        config = self.root / "powershell-config.json"
        config.write_text('{"device":"pc"}', encoding="utf-8-sig")

        # WHEN the coordinator reads that config
        loaded = sync.load_config(config)

        # THEN the device settings parse without an encoding error
        self.assertEqual(loaded, {"device": "pc"})


if __name__ == "__main__":
    unittest.main()

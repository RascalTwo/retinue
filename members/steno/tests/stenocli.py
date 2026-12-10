"""steno.py, the CLI, as an importable module named `stenocli.cli`.

`import steno` means the library package beside it, so the script is loaded by path
under a name of its own.
"""
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "steno_cli", Path(__file__).resolve().parent.parent / "steno.py")
assert _spec and _spec.loader
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

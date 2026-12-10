# Runs live.py with no console window and restarts it if it dies. The live scheduled task starts this at logon.
# A copy of ../daemon/switchboard.pyw on purpose: changing that one could stop dictation, and this one must never.
import os, shutil, subprocess, time

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(os.path.expanduser("~"), ".agents", "state", "switchboard", "live.log")
os.makedirs(os.path.dirname(LOG), exist_ok=True)
while True:
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%dT%H:%M:%S starting\n"))
        f.flush()
        subprocess.run([shutil.which("uv"), "run", "--quiet", "--script", os.path.join(HERE, "live.py")], stdout=f, stderr=f, creationflags=0x08000000)
    time.sleep(10)

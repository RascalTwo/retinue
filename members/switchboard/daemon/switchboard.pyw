# The PC's launchd: runs switchboard with no console window and restarts it if it dies. The switchboard scheduled task starts this at logon.
import os, shutil, subprocess, time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(os.path.expanduser("~"), ".agents", "state", "switchboard", "run.log")
os.makedirs(os.path.dirname(LOG), exist_ok=True)
while True:
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%dT%H:%M:%S starting\n"))
        f.flush()
        subprocess.run([shutil.which("uv"), "run", "--quiet", "--script", os.path.join(HERE, "switchboard.py")], stdout=f, stderr=f, creationflags=0x08000000)
    time.sleep(10)

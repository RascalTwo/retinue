# Runs herdr's headless server with no console window. The herdr-server scheduled task starts this at logon.
import shutil, subprocess

subprocess.run([shutil.which("herdr"), "server"], creationflags=0x08000000)  # CREATE_NO_WINDOW

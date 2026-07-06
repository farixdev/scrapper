"""
app.py
======
Entry point for the Superior LMS Suite desktop application.

Runs a local HTTP server (server.py) that bridges the HTML/CSS/JS UI in web/
to the Python backend (backend.py), then opens the UI in a frameless
"app window" using the system's Edge or Chrome browser (``--app=`` mode).
This is a genuine standalone desktop window — no tabs, no address bar.

Run with:  python app.py   (or double-click run.bat / the packaged .exe)
"""

import os
import sys

# --------------------------------------------------------------------------- #
#  Native folder picker mode.
#  The app opens the picker by re-invoking itself with --pick-folder (so it
#  works the same when running from source or from a packaged .exe, where a
#  separate helper script isn't available). Kept above the heavy imports so
#  the picker sub-process starts instantly.
# --------------------------------------------------------------------------- #
if "--pick-folder" in sys.argv:
    try:
        from tkinter import Tk
        from tkinter.filedialog import askdirectory
        _root = Tk()
        _root.withdraw()
        _root.attributes("-topmost", True)
        _path = askdirectory(title="Select folder")
        _root.destroy()
        if _path:
            sys.stdout.write(_path)
            sys.stdout.flush()
    except Exception:
        pass
    sys.exit(0)


import time
import tempfile
import threading
import subprocess

from backend import Api
from server import start_server


def find_browser():
    """Locate Edge (preferred, always present on Win10/11) or Chrome."""
    candidates = [
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     r"Google\Chrome\Application\chrome.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     r"Google\Chrome\Application\chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     r"Google\Chrome\Application\chrome.exe"),
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None


def main():
    api = Api()
    httpd, port = start_server(api)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    url = f"http://127.0.0.1:{port}/index.html"
    browser = find_browser()

    if not browser:
        print("Could not find Microsoft Edge or Google Chrome.", flush=True)
        print(f"Open this address in any browser to use the app:\n    {url}", flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        return

    # Fresh, isolated profile so this is a dedicated instance whose process
    # lifetime matches the window (closing the window exits the process).
    profile_dir = tempfile.mkdtemp(prefix="superior_suite_")
    args = [
        browser,
        f"--app={url}",
        f"--user-data-dir={profile_dir}",
        "--window-size=1240,840",
        "--no-first-run",
        "--no-default-browser-check",
    ]

    print("Superior LMS Suite is running.", flush=True)
    print(f"(UI served locally at {url})", flush=True)
    try:
        proc = subprocess.Popen(args)
        proc.wait()  # blocks until the app window is closed
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()


if __name__ == "__main__":
    main()

"""Start the tick replay server on 127.0.0.1:8095 and open the page.

Usage: python serve.py [--no-browser] [--port 8095]
"""
import socket
import sys
import threading
import webbrowser

import uvicorn

PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8095
URL = f"http://127.0.0.1:{PORT}/"


def running() -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


if __name__ == "__main__":
    browser = "--no-browser" not in sys.argv
    if running():
        if browser:
            webbrowser.open(URL)
        print("Server was already running, page opened.")
        sys.exit(0)
    if browser:
        threading.Timer(1.2, webbrowser.open, [URL]).start()
    uvicorn.run("replay.server:app", host="127.0.0.1", port=PORT, log_level="warning")

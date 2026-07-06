"""
serve.py
========
Run only the local server (no browser launch). Useful for development, for
previewing the UI in any browser, or as a fallback if no app-capable browser
is available. Open the printed URL in your browser.

Usage:  python serve.py [port]
"""
import sys
from backend import Api
from server import start_server


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8792
    api = Api()
    httpd, actual = start_server(api, port=port)
    print(f"Superior LMS Suite server running at http://127.0.0.1:{actual}/index.html",
          flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    main()

import argparse
import os
import sys
import threading
import webbrowser

import uvicorn

from app.web import create_app


def main():
    parser = argparse.ArgumentParser(description="Standalone Muse HTTP console")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument(
        "--workers",
        type=int,
        choices=range(1, 6),
        default=1,
        help="Concurrent registration tasks, not web server processes",
    )
    parser.add_argument("--no-browser", action="store_true", help="Do not open browser automatically")
    args = parser.parse_args()
    os.environ["MUSE_WORKERS"] = str(args.workers)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Muse Registration Studio (HTTP) running at: {url}", flush=True)
    if not args.no_browser:
        timer = threading.Timer(1.0, lambda: webbrowser.open(url))
        timer.daemon = True
        timer.start()
    uvicorn.run(
        create_app,
        factory=True,
        host="127.0.0.1",
        port=args.port,
        access_log=False,
    )


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    main()

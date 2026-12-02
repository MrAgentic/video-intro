"""``backend api`` | ``backend worker`` -- one image, two processes."""

import sys


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else "api"
    if command == "api":
        import uvicorn

        from app.config import get_settings

        s = get_settings()
        uvicorn.run("app.main:app", host=s.api_host, port=s.api_port, proxy_headers=True)
    elif command == "worker":
        import logging

        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
        )
        from app.worker import main as worker_main

        worker_main()
    else:
        sys.exit(f"unknown command {command!r}; use 'api' or 'worker'")

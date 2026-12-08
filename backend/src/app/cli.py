"""``backend api`` | ``backend worker`` | ``backend bench`` -- one image, two processes
(plus the generation benchmark, see ``app.bench``)."""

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
    elif command == "bench":
        from app.bench import main as bench_main

        bench_main(sys.argv[2:])
    else:
        sys.exit(f"unknown command {command!r}; use 'api', 'worker' or 'bench'")

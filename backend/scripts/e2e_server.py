"""Run the API for end-to-end tests: python -m scripts.e2e_server [--port 8001].

Uses the E2E database (see scripts.e2e_env), with AI and the startup schema check off.
"""

import argparse
import logging

from scripts.e2e_env import apply_e2e_environment


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    url = apply_e2e_environment()
    # The API waits for its database at startup; on a first run the seed has not created it yet.
    from scripts.e2e_lock import ensure_database

    ensure_database(url)
    import uvicorn  # After the environment is set, so the app reads the E2E settings.

    # One access line per request would flood the Playwright output; warnings and errors still
    # show. Startup's configure_logging leaves logger levels alone, so this holds for the run.
    logging.getLogger("app.access").setLevel(logging.WARNING)
    uvicorn.run("app.main:app", host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()

"""Run the API for end-to-end tests: python -m scripts.e2e_server [--port 8001].

Uses the E2E database (see scripts.e2e_env), with AI and the startup schema check off.
"""

import argparse

from scripts.e2e_env import apply_e2e_environment


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    apply_e2e_environment()
    import uvicorn  # After the environment is set, so the app reads the E2E settings.

    uvicorn.run("app.main:app", host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()

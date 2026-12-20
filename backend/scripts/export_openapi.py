"""Write the FastAPI OpenAPI schema to frontend/src/api/openapi.json without starting a server.

Run with `python -m scripts.export_openapi`. The output is stable (sorted keys, fixed
indentation, trailing newline), so CI can regenerate it and fail on any git diff.
"""

import argparse
import json
from pathlib import Path

from app.main import app

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "frontend" / "src" / "api" / "openapi.json"


def render_schema() -> str:
    return json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args(argv)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    # newline="\n" keeps the bytes identical on Windows and Linux.
    args.output.write_text(render_schema(), encoding="utf-8", newline="\n")
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()

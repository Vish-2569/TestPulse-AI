"""Validate literal production settings before Compose can interpolate or report them."""

import re
from pathlib import Path


def require(condition: object, message: str) -> None:
    if not condition:
        raise SystemExit(message)


def is_valid_domain(domain: str) -> bool:
    labels = domain.split(".")
    suffix = labels.pop()
    if not labels or not re.fullmatch(r"[a-z]{2,63}", suffix):
        return False
    for label in labels:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", label):
            return False
        # The original pattern allowed a trailing hyphen only in shorter labels.
        if len(label) == 63 and label.endswith("-"):
            return False
    return True


def main() -> None:
    path = Path(".env")
    require(path.is_file(), "Missing .env. See docs/deploy.md.")
    require(not path.stat().st_mode & 0o077, "Protect .env with chmod 600.")
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        require(sep and re.fullmatch(r"[A-Z][A-Z0-9_]*", key), "Invalid .env line.")
        require(key not in values, "Duplicate .env setting.")
        require(
            not key.startswith(("COMPOSE_", "DOCKER_", "APP_ENV_FILE")),
            "Unexpected override.",
        )
        require(
            not re.search(
                r"replace_|change.?me|placeholder|example\.(com|net|org)$|[<>]",
                value,
                re.IGNORECASE,
            ),
            "Replace all .env placeholders.",
        )
        if key == "ADMIN_PASSWORD_HASH":
            require(
                re.fullmatch(
                    r"'\$argon2id\$v=19\$m=\d+,t=\d+,p=\d+\$[\w+/]+\$[\w+/]+'", value
                ),
                "Set a single-quoted argon2id ADMIN_PASSWORD_HASH.",
            )
        else:
            require(
                re.fullmatch(r"[A-Za-z0-9_.:/-]*", value),
                "Use literal values per docs/deploy.md.",
            )
        values[key] = value

    for key in (
        "DOMAIN",
        "POSTGRES_USER",
        "POSTGRES_DB",
        "ADMIN_PASSWORD_HASH",
        "GITHUB_TOKEN",
    ):
        require(values.get(key), f"Missing {key}.")
    domain = values["DOMAIN"]
    require(
        is_valid_domain(domain),
        "DOMAIN must be a bare lowercase DNS hostname.",
    )
    for key in ("POSTGRES_PASSWORD", "SESSION_SECRET", "WEBHOOK_SECRET"):
        require(
            re.fullmatch(r"[0-9a-fA-F]{64}", values.get(key, "")),
            f"Generate 64 hex digits for {key}.",
        )
    require(
        len(
            {
                values[key]
                for key in ("POSTGRES_PASSWORD", "SESSION_SECRET", "WEBHOOK_SECRET")
            }
        )
        == 3,
        "Generate independent database, session and webhook secrets.",
    )
    for key, expected in {
        "COOKIE_SECURE": "true",
        "DOCS_ENABLED": "false",
        "LOG_FORMAT": "json",
        "ALLOWED_ORIGINS": "",
        "SCHEMA_CHECK_ENABLED": "true",
        "EDGE_SUBNET": "192.168.240.0/28",
        "WEB_EDGE_IP": "192.168.240.10",
        "TRUSTED_PROXIES": "192.168.240.10",
    }.items():
        require(
            values.get(key) == expected, f"Check {key} against the production template."
        )
    require(values.get("AI_ENABLED") in ("true", "false"), "Set AI_ENABLED.")
    if values["AI_ENABLED"] == "true":
        require(
            values.get("GEMINI_API_KEY") and values.get("GEMINI_MODEL"),
            "Missing Gemini settings.",
        )
    require(
        re.fullmatch(r"[1-9][0-9]*", values.get("AI_MAX_CALLS_PER_DAY", "")),
        "Set a daily AI cap.",
    )
    print(domain)


if __name__ == "__main__":
    main()

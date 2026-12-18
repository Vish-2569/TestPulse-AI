import hmac


def verify_signature(secret: str, body: bytes, signature_header: str | None) -> bool:
    if not isinstance(secret, str) or not secret or not isinstance(body, bytes):
        return False
    if not isinstance(signature_header, str) or not signature_header.startswith("sha256="):
        return False
    digest = signature_header.removeprefix("sha256=")
    if len(digest) != 64 or not digest.isascii():
        return False
    expected = hmac.digest(secret.encode("utf-8"), body, "sha256").hex()
    return hmac.compare_digest(expected, digest)

"""Password hashing and signed API tokens (standard library + itsdangerous only)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from itsdangerous import BadSignature, URLSafeTimedSerializer

_N, _R, _P = 2**14, 8, 1  # scrypt cost: memory-hard, about 50 ms per hash


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# Checked when a username does not exist, so a wrong username costs as much as a wrong password.
DUMMY_HASH = hash_password(secrets.token_hex(8))


class TokenService:
    """API bearer tokens: a signed user id plus timestamp, valid for a limited time."""

    def __init__(self, secret_key: str, ttl_minutes: int) -> None:
        self._serializer = URLSafeTimedSerializer(secret_key, salt="eonify-api-token")
        self._max_age = ttl_minutes * 60

    def issue(self, user_id: int) -> str:
        return self._serializer.dumps({"uid": user_id})

    def read(self, token: str) -> int | None:
        try:
            data = self._serializer.loads(token, max_age=self._max_age)
        except BadSignature:  # also covers expired tokens
            return None
        uid = data.get("uid") if isinstance(data, dict) else None
        return uid if isinstance(uid, int) else None

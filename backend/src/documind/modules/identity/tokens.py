"""Signed access tokens, and random one-time tokens for refresh and links."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt

from documind.core.errors import UnauthorizedError
from documind.core.settings import ApiSettings

_ALGORITHM = "HS256"
_ISSUER = "documind"


@dataclass(frozen=True)
class AccessClaims:
    """Identifies a login. The role is absent because it is read on every request."""

    user_id: UUID
    tenant_id: UUID
    session_id: UUID


def create_access_token(claims: AccessClaims, settings: ApiSettings) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "iss": _ISSUER,
            "sub": str(claims.user_id),
            "org": str(claims.tenant_id),
            "sid": str(claims.session_id),
            "iat": now,
            "exp": now + timedelta(minutes=settings.access_token_minutes),
        },
        settings.access_token_secret.get_secret_value(),
        algorithm=_ALGORITHM,
    )


def read_access_token(token: str, settings: ApiSettings) -> AccessClaims:
    try:
        payload = jwt.decode(
            token,
            settings.access_token_secret.get_secret_value(),
            algorithms=[_ALGORITHM],
            issuer=_ISSUER,
            options={"require": ["exp", "iat", "sub", "org", "sid"]},
        )
        return AccessClaims(UUID(payload["sub"]), UUID(payload["org"]), UUID(payload["sid"]))
    except (jwt.InvalidTokenError, ValueError) as error:
        raise UnauthorizedError from error


@dataclass(frozen=True)
class OpaqueToken:
    """A random secret, prefixed with the organization whose rows to search.

    The prefix is only a hint about where to look. The secret is what proves
    anything, and only its hash is stored.
    """

    value: str
    tenant_id: UUID

    @property
    def hash(self) -> bytes:
        return hashlib.sha256(self.value.encode()).digest()

    @classmethod
    def generate(cls, tenant_id: UUID) -> "OpaqueToken":
        return cls(f"{tenant_id.hex}.{secrets.token_urlsafe(32)}", tenant_id)

    @classmethod
    def parse(cls, value: str) -> "OpaqueToken | None":
        try:
            return cls(value, UUID(hex=value.partition(".")[0]))
        except ValueError:
            return None

"""Password hashing and strength."""

import asyncio
import unicodedata
from concurrent.futures import ThreadPoolExecutor

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from zxcvbn import zxcvbn

from documind.core.errors import InvalidInputError

MIN_LENGTH = 12
MAX_LENGTH = 256
# zxcvbn scores 0 to 4. Three resists an offline guessing attack on one hash.
_MIN_SCORE = 3
_ZXCVBN_MAX_LENGTH = 72

_hasher = PasswordHasher()  # Argon2id with the library's RFC 9106 settings, 64 MB per hash
# Each hash is deliberately expensive, so a burst of logins queues for these
# threads instead of exhausting memory.
_threads = ThreadPoolExecutor(max_workers=4, thread_name_prefix="password")
# Compared when there is no such account, so the response takes as long either way.
_DUMMY_HASH = _hasher.hash("no account has this password")


def _normalize(password: str) -> str:
    # The same character can be typed as different bytes on different devices.
    return unicodedata.normalize("NFKC", password)


def check_strength(password: str, *related: str) -> None:
    """Reject short or guessable passwords. ``related`` holds words such as the email."""
    if len(password) < MIN_LENGTH:
        raise InvalidInputError(
            f"Use a password of at least {MIN_LENGTH} characters", code="weak_password"
        )
    words = [part for text in related for part in (text, *text.replace("@", " ").split())]
    if zxcvbn(password[:_ZXCVBN_MAX_LENGTH], user_inputs=words)["score"] < _MIN_SCORE:
        raise InvalidInputError(
            "This password is too easy to guess. Try several unrelated words",
            code="weak_password",
        )


async def hash_password(password: str) -> str:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_threads, _hasher.hash, _normalize(password))


async def verify_password(password: str, password_hash: str | None) -> bool:
    def verify() -> bool:
        try:
            return _hasher.verify(password_hash or _DUMMY_HASH, _normalize(password))
        except VerifyMismatchError:
            return False

    matches = await asyncio.get_running_loop().run_in_executor(_threads, verify)
    return matches and password_hash is not None

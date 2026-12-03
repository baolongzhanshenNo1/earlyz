"""One-time HMAC challenges for the local 早睡 (EarlyZ) lifecycle protocol."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections.abc import Callable


def lifecycle_proof(token: str, action: str, challenge: str) -> str:
    return hmac.new(
        token.encode("utf-8"),
        f"{action}:{challenge}".encode("ascii"),
        hashlib.sha256,
    ).hexdigest()


class LifecycleChallengeStore:
    def __init__(
        self,
        *,
        ttl_seconds: float = 5.0,
        max_pending: int = 64,
        clock: Callable[[], float] = time.monotonic,
        random_bytes: Callable[[int], bytes] = secrets.token_bytes,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_pending = max_pending
        self._clock = clock
        self._random_bytes = random_bytes
        self._pending: dict[str, float] = {}
        self._requests: dict[str, float] = {}
        self._lock = threading.Lock()


    def _remove_expired(self, now: float) -> None:
        for challenge, deadline in list(self._pending.items()):
            if deadline < now:
                self._pending.pop(challenge, None)
        for challenge, deadline in list(self._requests.items()):
            if deadline < now:
                self._requests.pop(challenge, None)

    def attest(self, token: str) -> dict[str, str]:
        challenge = self._random_bytes(32).hex()
        return {
            "challenge": challenge,
            "proof": lifecycle_proof(token, "lifecycle", challenge),
        }

    def issue(
        self,
        token: str,
        request_challenge: str,
        request_proof: str,
    ) -> dict[str, str] | None:
        if len(request_challenge) != 64:
            return None
        expected = lifecycle_proof(token, "request-shutdown", request_challenge)
        if not hmac.compare_digest(request_proof, expected):
            return None
        with self._lock:
            challenge = self._random_bytes(32).hex()
            now = self._clock()
            self._remove_expired(now)
            if request_challenge in self._requests:
                return None
            if len(self._pending) >= self._max_pending:
                return None
            deadline = now + self._ttl_seconds
            self._requests[request_challenge] = deadline
            self._pending[challenge] = deadline
        return {
            "challenge": challenge,
            "proof": lifecycle_proof(token, "lifecycle", challenge),
        }

    def consume(self, token: str, challenge: str, provided_proof: str) -> bool:
        if len(challenge) != 64:
            return False
        expected = lifecycle_proof(token, "shutdown", challenge)
        if not hmac.compare_digest(provided_proof, expected):
            return False
        now = self._clock()
        with self._lock:
            self._remove_expired(now)
            deadline = self._pending.pop(challenge, None)
            return deadline is not None and deadline >= now

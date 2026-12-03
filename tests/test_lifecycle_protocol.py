import hashlib
import hmac

from api.lifecycle_auth import LifecycleChallengeStore


def _proof(token: str, action: str, challenge: str) -> str:
    return hmac.new(
        token.encode("utf-8"),
        f"{action}:{challenge}".encode("ascii"),
        hashlib.sha256,
    ).hexdigest()


def _issue(store: LifecycleChallengeStore, token: str, request_challenge: str):
    return store.issue(
        token,
        request_challenge,
        _proof(token, "request-shutdown", request_challenge),
    )


def test_shutdown_challenge_is_server_issued_single_use_and_expires():
    now = [100.0]
    nonces = iter([bytes.fromhex("11" * 32), bytes.fromhex("22" * 32)])
    store = LifecycleChallengeStore(
        ttl_seconds=5.0,
        max_pending=8,
        clock=lambda: now[0],
        random_bytes=lambda size: next(nonces),
    )
    token = "aa" * 32

    issued = _issue(store, token, "33" * 32)
    assert issued == {
        "challenge": "11" * 32,
        "proof": _proof(token, "lifecycle", "11" * 32),
    }

    # A forged proof must not consume the legitimate one-time challenge.
    assert not store.consume(token, issued["challenge"], "00" * 32)
    assert store.consume(
        token,
        issued["challenge"],
        _proof(token, "shutdown", issued["challenge"]),
    )
    assert not store.consume(
        token,
        issued["challenge"],
        _proof(token, "shutdown", issued["challenge"]),
    )

    expired = _issue(store, token, "44" * 32)
    now[0] += 6.0
    assert not store.consume(
        token,
        expired["challenge"],
        _proof(token, "shutdown", expired["challenge"]),
    )


def test_unauthenticated_issue_cannot_fill_or_evict_pending_challenges():
    nonces = iter([bytes.fromhex("11" * 32), bytes.fromhex("22" * 32)])
    store = LifecycleChallengeStore(
        ttl_seconds=5.0,
        max_pending=1,
        random_bytes=lambda size: next(nonces),
    )
    token = "aa" * 32
    issued = _issue(store, token, "33" * 32)

    assert store.issue(token, "44" * 32, "00" * 32) is None
    assert _issue(store, token, "55" * 32) is None
    assert store.consume(
        token,
        issued["challenge"],
        _proof(token, "shutdown", issued["challenge"]),
    )


def test_issue_ttl_starts_after_nonce_generation_inside_lock():
    now = [100.0]

    def delayed_random(size: int) -> bytes:
        now[0] = 104.0
        return bytes.fromhex("66" * 32)

    store = LifecycleChallengeStore(
        ttl_seconds=5.0,
        clock=lambda: now[0],
        random_bytes=delayed_random,
    )
    token = "aa" * 32
    issued = _issue(store, token, "77" * 32)
    now[0] = 108.0
    assert store.consume(
        token,
        issued["challenge"],
        _proof(token, "shutdown", issued["challenge"]),
    )

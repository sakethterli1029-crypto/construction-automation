"""Asymmetric (ES256) Supabase tokens: keys come from SUPABASE_JWKS_JSON or an httpx fetch (never urllib)."""
import json
import time
import uuid
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException

from app.api import deps

SUPA = "https://unit-test.supabase.co"


def make_key(kid):
    private = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(private.public_key()))
    return private, {**jwk, "kid": kid, "alg": "ES256", "use": "sig"}


def token(private, kid, sub=None, exp_in=600, **over):
    claims = {"sub": str(sub or uuid.uuid4()), "aud": "authenticated", "iss": f"{SUPA}/auth/v1",
              "exp": int(time.time()) + exp_in, **over}
    return jwt.encode(claims, private, algorithm="ES256", headers={"kid": kid})


def settings(jwks=None):
    return SimpleNamespace(supabase_url=SUPA, supabase_jwt_secret="", supabase_jwks_json=json.dumps(jwks) if jwks else "")


@pytest.fixture(autouse=True)
def fresh_cache():
    deps._jwks_cache.clear()
    yield
    deps._jwks_cache.clear()


@pytest.fixture
def network(monkeypatch):
    """Replace httpx.get; `served` is the JWKS the fake server returns and `calls` counts requests."""
    state = SimpleNamespace(served={"keys": []}, calls=0, fail=None)

    def fake_get(url, timeout=None):
        state.calls += 1
        assert url == f"{SUPA}/auth/v1/.well-known/jwks.json"
        if state.fail:
            raise state.fail
        return httpx.Response(200, json=state.served, request=httpx.Request("GET", url))
    monkeypatch.setattr(deps.httpx, "get", fake_get)
    return state


def test_es256_token_verifies_with_keys_pinned_in_env_without_any_network(monkeypatch):
    monkeypatch.setattr(deps.httpx, "get", lambda *a, **k: pytest.fail("the network must not be touched"))
    private, jwk = make_key("k1")
    user = uuid.uuid4()
    assert deps.verify_token(token(private, "k1", user), settings({"keys": [jwk]})) == user


def test_es256_token_verifies_with_keys_fetched_by_httpx_and_the_set_is_cached(network):
    private, jwk = make_key("k1")
    network.served = {"keys": [jwk]}
    s = settings()
    for _ in range(3):
        deps.verify_token(token(private, "k1"), s)
    assert network.calls == 1


def test_a_rotated_key_is_picked_up_with_one_refetch_but_not_on_every_request(network, monkeypatch):
    old_private, old_jwk = make_key("old")
    new_private, new_jwk = make_key("new")
    network.served = {"keys": [old_jwk]}
    s = settings()
    deps.verify_token(token(old_private, "old"), s)
    network.served = {"keys": [old_jwk, new_jwk]}
    with pytest.raises(HTTPException) as e:                       # inside the retry window: no refetch yet
        deps.verify_token(token(new_private, "new"), s)
    assert e.value.status_code == 401 and network.calls == 1
    deps._jwks_cache[SUPA]["at"] -= deps.JWKS_RETRY_SECONDS + 1
    deps.verify_token(token(new_private, "new"), s)
    assert network.calls == 2


def test_a_token_signed_by_an_unknown_key_is_401_even_with_a_valid_looking_header(network):
    _, jwk = make_key("k1")
    attacker, _ = make_key("k1")                                   # same kid, different key
    network.served = {"keys": [jwk]}
    with pytest.raises(HTTPException) as e:
        deps.verify_token(token(attacker, "k1"), settings())
    assert e.value.status_code == 401


def test_expired_wrong_audience_and_wrong_issuer_are_401(network):
    private, jwk = make_key("k1")
    network.served = {"keys": [jwk]}
    for bad in (token(private, "k1", exp_in=-5), token(private, "k1", aud="anon"),
                token(private, "k1", iss="https://evil.example/auth/v1")):
        with pytest.raises(HTTPException) as e:
            deps.verify_token(bad, settings())
        assert e.value.status_code == 401


def test_unreachable_key_server_is_503_not_a_misleading_401(network):
    private, _ = make_key("k1")
    network.fail = httpx.ConnectError("connection reset")
    with pytest.raises(HTTPException) as e:
        deps.verify_token(token(private, "k1"), settings())
    assert e.value.status_code == 503 and "401" not in e.value.detail


def test_empty_or_malformed_key_sets_do_not_verify_anything(network):
    private, _ = make_key("k1")
    network.served = {"keys": []}
    with pytest.raises(HTTPException) as e:
        deps.verify_token(token(private, "k1"), settings())
    assert e.value.status_code == 503
    with pytest.raises(HTTPException) as e2:
        deps.verify_token(token(private, "k1"), SimpleNamespace(supabase_url=SUPA, supabase_jwt_secret="",
                                                                supabase_jwks_json="not json"))
    assert e2.value.status_code == 401


def test_urllib_based_pyjwkclient_is_no_longer_used():
    assert not hasattr(deps, "_jwks_client")
    assert "PyJWKClient" not in open(deps.__file__, encoding="utf-8").read()


def test_hs256_still_needs_a_configured_secret():
    s = SimpleNamespace(supabase_url=SUPA, supabase_jwt_secret="", supabase_jwks_json="")
    forged = jwt.encode({"sub": str(uuid.uuid4()), "aud": "authenticated", "iss": f"{SUPA}/auth/v1",
                         "exp": int(time.time()) + 60}, "x" * 40, algorithm="HS256")
    with pytest.raises(HTTPException) as e:
        deps.verify_token(forged, s)
    assert e.value.status_code == 401


def test_a_token_issued_a_moment_in_the_future_by_clock_skew_is_accepted(monkeypatch):
    """Login then /api/me straight away, with this server's clock a couple of seconds behind Supabase's."""
    private, jwk = make_key("k1")
    user = uuid.uuid4()
    skewed = token(private, "k1", user, iat=int(time.time()) + 3)
    assert deps.verify_token(skewed, settings({"keys": [jwk]})) == user


def test_a_token_issued_far_in_the_future_or_already_expired_is_still_refused():
    private, jwk = make_key("k1")
    s = settings({"keys": [jwk]})
    for bad in (token(private, "k1", iat=int(time.time()) + deps.IAT_SKEW_SECONDS + 60),
                token(private, "k1", exp_in=-5, iat=int(time.time()) - 600)):
        with pytest.raises(HTTPException) as e:
            deps.verify_token(bad, s)
        assert e.value.status_code == 401


def test_the_rejection_reason_is_logged_without_the_token(caplog):
    private, jwk = make_key("k1")
    bad = token(private, "k1", exp_in=-5)
    with caplog.at_level("WARNING"), pytest.raises(HTTPException):
        deps.verify_token(bad, settings({"keys": [jwk]}))
    assert any("ExpiredSignatureError" in r.getMessage() for r in caplog.records)
    assert all(bad not in r.getMessage() for r in caplog.records)

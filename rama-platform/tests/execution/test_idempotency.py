"""canonical_json + request_fingerprint semantics."""
from __future__ import annotations

import pytest

from rama_server.v5.execution import canonical_json, request_fingerprint


def test_canonical_json_key_order_independent():
    a = canonical_json({"b": 1, "a": {"y": 2, "x": 3}})
    b = canonical_json({"a": {"x": 3, "y": 2}, "b": 1})
    assert a == b
    assert a == '{"a":{"x":3,"y":2},"b":1}'


def test_canonical_json_minimal_separators():
    assert canonical_json({"a": [1, 2]}) == '{"a":[1,2]}'


def test_canonical_json_normalizes_containers():
    assert canonical_json((1, 2)) == "[1,2]"
    assert canonical_json({"k": {"b", "a"}}) == '{"k":["a","b"]}'


def test_canonical_json_rejects_nan_and_unknown():
    with pytest.raises(ValueError):
        canonical_json({"x": float("nan")})
    with pytest.raises(TypeError):
        canonical_json({"x": object()})


def test_fingerprint_stable_across_key_order():
    payload_a = {"query": "hi", "opts": {"top_k": 5, "mode": "fast"}}
    payload_b = {"opts": {"mode": "fast", "top_k": 5}, "query": "hi"}
    assert request_fingerprint("scope-1", payload_a) == \
        request_fingerprint("scope-1", payload_b)


def test_fingerprint_is_sha256_prefixed_hex():
    fp = request_fingerprint("scope-1", {"a": 1})
    assert fp.startswith("sha256:")
    assert len(fp) == len("sha256:") + 64


def test_fingerprint_scope_bound():
    payload = {"query": "hi"}
    assert request_fingerprint("scope-1", payload) != \
        request_fingerprint("scope-2", payload)


def test_fingerprint_payload_sensitive():
    assert request_fingerprint("s", {"a": 1}) != \
        request_fingerprint("s", {"a": 2})


def test_fingerprint_requires_scope():
    with pytest.raises(ValueError):
        request_fingerprint("", {"a": 1})

"""Canonical JSON + SHA-256 vectors from TZ section 2.4 (mandatory test 1).

Traceability: REQ-SRC-001
"""

from publisher.canonical import canonical_bytes, sha256_of_dataset


def test_canonical_vector_cyrillic() -> None:
    payload = {"b": 1, "a": "Ї", "c": [True, None]}
    assert canonical_bytes(payload) == '{"a":"Ї","b":1,"c":[true,null]}'.encode()
    assert sha256_of_dataset(payload) == (
        "73dd12a29c0c040fb03a50c9fdcc701e23ed462d07177e3c7a7327c1db51d6c7"
    )


def test_canonical_vector_nested_keys() -> None:
    payload = {
        "schema_version": "1.0",
        "status": "ok",
        "events": [],
        "summary": {"total_events": 0},
    }
    assert canonical_bytes(payload) == (
        b'{"events":[],"schema_version":"1.0","status":"ok","summary":{"total_events":0}}'
    )
    assert sha256_of_dataset(payload) == (
        "77c0af07186a663dbdb68068cae79766bd64ed02867cbf63a733974bf6692032"
    )

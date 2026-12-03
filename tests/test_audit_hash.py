from __future__ import annotations

from app.modules.audit.service import compute_row_hash


def test_hash_chain_deterministic() -> None:
    payload = {"action": "test", "entity_type": "x", "created_at": "t"}
    h1 = compute_row_hash(prev_hash=None, payload=payload)
    h2 = compute_row_hash(prev_hash=None, payload=payload)
    assert h1 == h2
    h3 = compute_row_hash(prev_hash=h1, payload=payload)
    assert h3 != h1

"""Face detection / mismatch / enroll error unit tests."""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pytest

from app.modules.employees.face_match import (
    COSINE_MATCH_THRESHOLD,
    FACE_MODEL_VERSION,
    FaceQualityError,
    _decode_bgr,
    compare_embeddings,
    cosine_similarity,
    pack_embedding,
    unpack_embedding,
    verify_probe_against_employee,
)


def test_pack_unpack_embedding_roundtrip() -> None:
    vec = np.asarray([0.1, -0.2, 0.3, 0.4], dtype=np.float32)
    raw = pack_embedding(vec)
    out = unpack_embedding(raw)
    assert out.shape == vec.shape
    assert np.allclose(out, vec, atol=1e-6)


def test_cosine_identical_vectors_match() -> None:
    a = np.asarray([1.0, 0.0, 0.0], dtype=np.float32)
    b = np.asarray([1.0, 0.0, 0.0], dtype=np.float32)
    matched, score = compare_embeddings(a, b)
    assert matched is True
    assert score == pytest.approx(1.0, abs=1e-4)


def test_face_mismatch_below_threshold() -> None:
    a = np.asarray([1.0, 0.0, 0.0], dtype=np.float32)
    b = np.asarray([0.0, 1.0, 0.0], dtype=np.float32)
    matched, score = compare_embeddings(a, b)
    assert matched is False
    assert score < COSINE_MATCH_THRESHOLD
    assert cosine_similarity(a, b) == pytest.approx(0.0, abs=1e-6)


def test_shape_mismatch_similarity_zero() -> None:
    a = np.asarray([1.0, 0.0], dtype=np.float32)
    b = np.asarray([1.0, 0.0, 0.0], dtype=np.float32)
    assert cosine_similarity(a, b) == 0.0


def test_decode_invalid_bytes_raises_face_invalid() -> None:
    with pytest.raises(FaceQualityError) as exc:
        _decode_bgr(b"not-an-image")
    assert exc.value.code == "FACE_INVALID"


def test_decode_empty_jpeg_raises_face_invalid() -> None:
    # Minimal corrupt JPEG header
    with pytest.raises(FaceQualityError) as exc:
        _decode_bgr(b"\xff\xd8\xff\xd9")
    assert exc.value.code in {"FACE_INVALID", "FACE_NOT_DETECTED"}


def test_verify_probe_not_enrolled() -> None:
    with (
        patch(
            "app.modules.employees.face_match.embed_face",
            return_value=np.asarray([1.0, 0.0], dtype=np.float32),
        ),
        pytest.raises(ValueError) as exc,
    ):
        verify_probe_against_employee(
            probe_bytes=b"fake",
            embedding_enc=None,
            photo_path=None,
            model_version=FACE_MODEL_VERSION,
        )
    assert str(exc.value) == "FACE_NOT_ENROLLED"


def test_verify_probe_reenroll_required() -> None:
    with pytest.raises(ValueError) as exc:
        verify_probe_against_employee(
            probe_bytes=b"fake",
            embedding_enc="x",
            photo_path=None,
            model_version="old-model-v0",
        )
    assert str(exc.value) == "FACE_REENROLL_REQUIRED"


def test_verify_probe_mismatch() -> None:
    enrolled = np.asarray([1.0, 0.0, 0.0], dtype=np.float32)
    probe = np.asarray([0.0, 1.0, 0.0], dtype=np.float32)

    with (
        patch(
            "app.modules.employees.face_match.embed_face",
            return_value=probe,
        ),
        patch(
            "app.modules.employees.face_match.decrypt_embedding",
            return_value=enrolled,
        ),
    ):
        matched, score, ver = verify_probe_against_employee(
            probe_bytes=b"fake",
            embedding_enc="enc",
            photo_path=None,
            model_version=FACE_MODEL_VERSION,
        )
    assert matched is False
    assert score < COSINE_MATCH_THRESHOLD
    assert ver == FACE_MODEL_VERSION


def test_verify_probe_match() -> None:
    vec = np.asarray([0.0, 1.0, 0.0], dtype=np.float32)
    with (
        patch(
            "app.modules.employees.face_match.embed_face",
            return_value=vec,
        ),
        patch(
            "app.modules.employees.face_match.decrypt_embedding",
            return_value=vec.copy(),
        ),
    ):
        matched, score, ver = verify_probe_against_employee(
            probe_bytes=b"fake",
            embedding_enc="enc",
            photo_path=None,
            model_version=None,
        )
    assert matched is True
    assert score >= COSINE_MATCH_THRESHOLD
    assert ver == FACE_MODEL_VERSION


def test_face_quality_error_codes_catalog() -> None:
    codes = {
        "FACE_INVALID",
        "FACE_NOT_DETECTED",
        "FACE_TOO_SMALL",
        "FACE_MULTI",
        "FACE_EMBED_FAILED",
        "FACE_QUALITY",
    }
    for code in codes:
        err = FaceQualityError(code)
        assert err.code == code
        assert str(err) == code

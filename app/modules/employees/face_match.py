"""Production face identity: OpenCV YuNet detect + SFace embeddings (cosine)."""

from __future__ import annotations

import io
import logging
import struct
import urllib.request
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from app.core.config import get_settings
from app.core.crypto_attendance import decrypt_secret, encrypt_secret

logger = logging.getLogger(__name__)

FACE_MODEL_VERSION = "sface-2021dec"
# Cosine similarity threshold (OpenCV SFace docs: ~0.363 for match)
COSINE_MATCH_THRESHOLD = 0.40
# YuNet default ~0.9 is too strict for phone selfies — lower for enrollment
_DETECT_SCORE_THRESHOLD = 0.6
# Higher NMS IoU → collapse duplicate boxes on the same face (mirrors / edges)
_DETECT_NMS_THRESHOLD = 0.45
# Second face must be large, non-overlapping, and a real share of the frame
_MULTI_AREA_RATIO = 0.55
_MULTI_IOU_MAX = 0.25
_MULTI_MIN_FRAME_FRAC = 0.04

_DETECT_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_detection_yunet/face_detection_yunet_2023mar.onnx"
)
_RECOG_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_recognition_sface/face_recognition_sface_2021dec.onnx"
)

_detector: cv2.FaceDetectorYN | None = None
_recognizer: cv2.FaceRecognizerSF | None = None


class FaceQualityError(Exception):
    """Face not detected or quality too low."""

    def __init__(self, code: str = "FACE_QUALITY"):
        self.code = code
        super().__init__(code)


def _models_dir() -> Path:
    settings = get_settings()
    root = Path(settings.storage_path) / "models" / "face"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _ensure_model(name: str, url: str) -> Path:
    path = _models_dir() / name
    if path.exists() and path.stat().st_size > 10_000:
        return path
    logger.info("Downloading face model %s", name)
    tmp = path.with_suffix(".tmp")
    urllib.request.urlretrieve(url, tmp)  # noqa: S310 — pinned OpenCV zoo URLs
    tmp.replace(path)
    return path


def _get_detector(width: int, height: int) -> cv2.FaceDetectorYN:
    global _detector
    model = _ensure_model("face_detection_yunet_2023mar.onnx", _DETECT_URL)
    if _detector is None:
        _detector = cv2.FaceDetectorYN.create(
            str(model),
            "",
            (width, height),
            _DETECT_SCORE_THRESHOLD,
            _DETECT_NMS_THRESHOLD,
        )
    else:
        _detector.setInputSize((width, height))
        _detector.setScoreThreshold(_DETECT_SCORE_THRESHOLD)
        _detector.setNMSThreshold(_DETECT_NMS_THRESHOLD)
    return _detector


def _get_recognizer() -> cv2.FaceRecognizerSF:
    global _recognizer
    if _recognizer is None:
        model = _ensure_model("face_recognition_sface_2021dec.onnx", _RECOG_URL)
        _recognizer = cv2.FaceRecognizerSF.create(str(model), "")
    return _recognizer


def _decode_bgr(data: bytes) -> np.ndarray:
    """Decode JPEG/PNG applying EXIF orientation (critical for phone camera uploads)."""
    try:
        pil = Image.open(io.BytesIO(data))
        pil = ImageOps.exif_transpose(pil)
        rgb = np.asarray(pil.convert("RGB"), dtype=np.uint8)
        if rgb.size == 0:
            raise FaceQualityError("FACE_INVALID")
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    except FaceQualityError:
        raise
    except Exception:  # noqa: BLE001
        arr = np.frombuffer(data, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None or img.size == 0:
            raise FaceQualityError("FACE_INVALID") from None
        return img


def _box_iou(a: np.ndarray, b: np.ndarray) -> float:
    """IoU for YuNet boxes [x, y, w, h, ...]."""
    ax, ay, aw, ah = float(a[0]), float(a[1]), float(a[2]), float(a[3])
    bx, by, bw, bh = float(b[0]), float(b[1]), float(b[2]), float(b[3])
    ax2, ay2 = ax + aw, ay + ah
    bx2, by2 = bx + bw, by + bh
    ix1, iy1 = max(ax, bx), max(ay, by)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _is_real_second_person(
    primary: np.ndarray, second: np.ndarray, *, frame_w: int, frame_h: int
) -> bool:
    """True only when a distinct second person is clearly in frame (not a twin box)."""
    p_area = float(primary[2]) * float(primary[3])
    s_area = float(second[2]) * float(second[3])
    if p_area <= 0 or s_area <= 0:
        return False
    frame_area = float(frame_w * frame_h)
    if s_area < frame_area * _MULTI_MIN_FRAME_FRAC:
        return False
    if s_area / p_area < _MULTI_AREA_RATIO:
        return False
    # Overlapping / nested detections of the same face → ignore
    if _box_iou(primary, second) >= _MULTI_IOU_MAX:
        return False
    return True


def _best_face(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    detector = _get_detector(w, h)
    _, faces = detector.detect(img)
    if faces is None or len(faces) == 0:
        # Retry at lower score once for difficult lighting
        detector.setScoreThreshold(0.45)
        _, faces = detector.detect(img)
        detector.setScoreThreshold(_DETECT_SCORE_THRESHOLD)
    if faces is None or len(faces) == 0:
        raise FaceQualityError("FACE_NOT_DETECTED")
    # Pick largest face by box area
    faces = sorted(faces, key=lambda f: float(f[2]) * float(f[3]), reverse=True)
    face = faces[0]
    box_w, box_h = float(face[2]), float(face[3])
    # Softened from 8% — client also crops; still reject tiny faces
    if box_w < w * 0.05 or box_h < h * 0.05:
        raise FaceQualityError("FACE_TOO_SMALL")
    if len(faces) > 1 and _is_real_second_person(
        face, faces[1], frame_w=w, frame_h=h
    ):
        raise FaceQualityError("FACE_MULTI")
    return face


def embed_face(image_bytes: bytes) -> np.ndarray:
    """Return L2-normalized SFace embedding (float32 vector)."""
    img = _decode_bgr(image_bytes)
    face = _best_face(img)
    recog = _get_recognizer()
    aligned = recog.alignCrop(img, face)
    feat = recog.feature(aligned)
    vec = np.asarray(feat, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(vec))
    if norm < 1e-6:
        raise FaceQualityError("FACE_EMBED_FAILED")
    return vec / norm


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        return 0.0
    return float(np.dot(a, b))


def pack_embedding(vec: np.ndarray) -> bytes:
    flat = np.asarray(vec, dtype=np.float32).reshape(-1)
    return struct.pack(f"<I{flat.size}f", flat.size, *flat.tolist())


def unpack_embedding(raw: bytes) -> np.ndarray:
    (n,) = struct.unpack_from("<I", raw, 0)
    vals = struct.unpack_from(f"<{n}f", raw, 4)
    return np.asarray(vals, dtype=np.float32)


def encrypt_embedding(vec: np.ndarray) -> str:
    return encrypt_secret(pack_embedding(vec))


def decrypt_embedding(blob: str) -> np.ndarray:
    return unpack_embedding(decrypt_secret(blob))


def compare_embeddings(enrolled: np.ndarray, probe: np.ndarray) -> tuple[bool, float]:
    score = cosine_similarity(enrolled, probe)
    return score >= COSINE_MATCH_THRESHOLD, round(score, 4)


def compare_faces(enrolled_bytes: bytes, probe_bytes: bytes) -> tuple[bool, float]:
    """
    Compare two face images via SFace embeddings.
    Prefer compare_embeddings when enrolled vector is already stored.
    """
    a = embed_face(enrolled_bytes)
    b = embed_face(probe_bytes)
    return compare_embeddings(a, b)


def verify_probe_against_employee(
    *,
    probe_bytes: bytes,
    embedding_enc: str | None,
    photo_path: str | None,
    model_version: str | None,
) -> tuple[bool, float, str]:
    """
    Returns (matched, score, model_version_used).
    Raises FaceQualityError on bad probe; ValueError codes for enroll issues.
    """
    if model_version and model_version != FACE_MODEL_VERSION:
        raise ValueError("FACE_REENROLL_REQUIRED")
    probe = embed_face(probe_bytes)
    if embedding_enc:
        enrolled = decrypt_embedding(embedding_enc)
        matched, score = compare_embeddings(enrolled, probe)
        return matched, score, FACE_MODEL_VERSION
    if photo_path:
        from pathlib import Path as P

        enrolled = embed_face(P(photo_path).read_bytes())
        matched, score = compare_embeddings(enrolled, probe)
        return matched, score, FACE_MODEL_VERSION
    raise ValueError("FACE_NOT_ENROLLED")


def load_bytes(path: str | Path) -> bytes:
    return Path(path).read_bytes()


def warm_models() -> None:
    """Optional startup warm — downloads models if missing."""
    try:
        _ensure_model("face_detection_yunet_2023mar.onnx", _DETECT_URL)
        _ensure_model("face_recognition_sface_2021dec.onnx", _RECOG_URL)
    except Exception:  # noqa: BLE001
        logger.exception("Face model warm failed")

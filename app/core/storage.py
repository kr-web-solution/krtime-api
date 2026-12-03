"""Local volume storage with optional S3-compatible backend."""

from __future__ import annotations

import logging
from pathlib import Path

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def storage_root() -> Path:
    root = Path(get_settings().storage_path)
    root.mkdir(parents=True, exist_ok=True)
    return root


def write_bytes(relative_path: str, data: bytes) -> str:
    """Write file; returns relative path used for DB storage."""
    rel = relative_path.lstrip("/").replace("\\", "/")
    s = get_settings()
    if s.s3_configured:
        try:
            import boto3

            client = boto3.client(
                "s3",
                endpoint_url=s.s3_endpoint_url,
                aws_access_key_id=s.s3_access_key,
                aws_secret_access_key=s.s3_secret_key,
                region_name=s.s3_region or "auto",
            )
            client.put_object(Bucket=s.s3_bucket, Key=rel, Body=data)
            return rel
        except Exception:  # noqa: BLE001
            logger.exception("S3 put failed for %s — falling back to local", rel)
    path = storage_root() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return rel


def read_bytes(relative_path: str) -> bytes:
    rel = relative_path.lstrip("/").replace("\\", "/")
    s = get_settings()
    if s.s3_configured:
        try:
            import boto3

            client = boto3.client(
                "s3",
                endpoint_url=s.s3_endpoint_url,
                aws_access_key_id=s.s3_access_key,
                aws_secret_access_key=s.s3_secret_key,
                region_name=s.s3_region or "auto",
            )
            obj = client.get_object(Bucket=s.s3_bucket, Key=rel)
            return obj["Body"].read()
        except Exception:  # noqa: BLE001
            logger.exception("S3 get failed for %s — trying local", rel)
    path = storage_root() / rel
    if not path.exists():
        raise FileNotFoundError(rel)
    return path.read_bytes()

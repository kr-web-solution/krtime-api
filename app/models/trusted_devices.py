"""One trusted device per account (web workstation + change requests)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class UserWorkstation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Trusted browser workstation for Office Manager (and other web users)."""

    __tablename__ = "user_workstations"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    secret_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    label: Mapped[str | None] = mapped_column(String(160), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="TRUSTED")
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DeviceChangeRequest(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Pending swap of trusted device (APP phone or WEB workstation)."""

    __tablename__ = "device_change_requests"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    channel: Mapped[str] = mapped_column(String(16), nullable=False)  # APP | WEB
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    # Current trusted identity (optional on first bind)
    old_device_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    old_label: Mapped[str | None] = mapped_column(String(160), nullable=True)
    # Requested new device
    new_secret_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    new_public_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    new_employee_device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("employee_devices.id", ondelete="SET NULL"),
        nullable=True,
    )
    new_label: Mapped[str | None] = mapped_column(String(160), nullable=True)
    new_user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    new_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

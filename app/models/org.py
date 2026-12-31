"""Organization, offices, departments, designations."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.mixins import OrgScopedMixin, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin


class Organization(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Kolkata")
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    # office | restaurant | retail | clinic | field | mixed
    industry_profile: Mapped[str] = mapped_column(String(40), nullable=False, default="office")
    feature_flags: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    offices: Mapped[list[Office]] = relationship(back_populates="organization")


class Office(Base, UUIDPrimaryKeyMixin, TimestampMixin, OrgScopedMixin, SoftDeleteMixin):
    __tablename__ = "offices"
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_office_org_code"),)

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    lat: Mapped[Decimal | None] = mapped_column(Numeric(10, 7), nullable=True)
    lng: Mapped[Decimal | None] = mapped_column(Numeric(10, 7), nullable=True)
    geofence_radius_m: Mapped[int] = mapped_column(nullable=False, default=100)
    max_gps_accuracy_m: Mapped[int] = mapped_column(nullable=False, default=30)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Kolkata")
    weekly_off: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    policy: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")

    organization: Mapped[Organization] = relationship(back_populates="offices")


class Department(Base, UUIDPrimaryKeyMixin, TimestampMixin, OrgScopedMixin, SoftDeleteMixin):
    __tablename__ = "departments"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_department_org_name"),)

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("departments.id", ondelete="SET NULL"),
        nullable=True,
    )


class Designation(Base, UUIDPrimaryKeyMixin, TimestampMixin, OrgScopedMixin, SoftDeleteMixin):
    __tablename__ = "designations"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_designation_org_name"),)

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    level: Mapped[int] = mapped_column(nullable=False, default=0)

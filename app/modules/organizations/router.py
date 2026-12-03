from __future__ import annotations

from decimal import Decimal
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.models import Department, Designation, Office, Organization
from app.modules.audit.service import write_audit
from app.modules.organizations.maps_url import resolve_maps_url
from app.modules.organizations.schemas import (
    DepartmentIn,
    DepartmentOut,
    DesignationIn,
    DesignationOut,
    MapsUrlIn,
    MapsUrlOut,
    OfficeIn,
    OfficeOut,
    OfficeUpdate,
    OrganizationOut,
    OrganizationUpdate,
)

router = APIRouter(prefix="/api/v1", tags=["organizations"])


@router.get("/organizations/me", response_model=OrganizationOut)
async def get_my_org(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("org.view"))],
) -> OrganizationOut:
    org = await db.get(Organization, current.actor.organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return OrganizationOut(
        id=str(org.id),
        name=org.name,
        code=org.code,
        timezone=org.timezone,
        currency=org.currency,
        status=org.status,
        settings=org.settings or {},
    )


@router.patch("/organizations/me", response_model=OrganizationOut)
async def update_my_org(
    payload: OrganizationUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("org.update"))],
) -> OrganizationOut:
    org = await db.get(Organization, current.actor.organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    before = {"name": org.name, "timezone": org.timezone, "currency": org.currency}
    if payload.name is not None:
        org.name = payload.name
    if payload.timezone is not None:
        org.timezone = payload.timezone
    if payload.currency is not None:
        org.currency = payload.currency
    if payload.settings is not None:
        org.settings = payload.settings
    await write_audit(
        db,
        organization_id=org.id,
        actor_user_id=current.user.id,
        action="org.update",
        entity_type="organization",
        entity_id=str(org.id),
        before=before,
        after={"name": org.name, "timezone": org.timezone, "currency": org.currency},
    )
    await db.commit()
    return await get_my_org(db, current)


@router.get("/offices", response_model=list[OfficeOut])
async def list_offices(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("offices.view"))],
) -> list[OfficeOut]:
    from app.modules.rbac.service import office_filter_for_permission

    q = select(Office).where(
        Office.organization_id == current.actor.organization_id,
        Office.deleted_at.is_(None),
    )
    allowed = await office_filter_for_permission(db, current.actor, "offices.view")
    if allowed is not None:
        if not allowed:
            return []
        q = q.where(Office.id.in_(allowed))
    rows = (await db.scalars(q)).all()
    return [_office_out(o) for o in rows]


@router.get("/offices/{office_id}", response_model=OfficeOut)
async def get_office(
    office_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("offices.view"))],
) -> OfficeOut:
    office = await _get_scoped_office(db, current, office_id, "offices.view")
    return _office_out(office)


@router.post("/offices", response_model=OfficeOut, status_code=status.HTTP_201_CREATED)
async def create_office(
    payload: OfficeIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("offices.manage"))],
) -> OfficeOut:
    _require_geofence_for_active(payload.lat, payload.lng, payload.status)
    office = Office(
        organization_id=current.actor.organization_id,
        name=payload.name,
        code=payload.code.upper(),
        address=payload.address,
        lat=Decimal(str(payload.lat)) if payload.lat is not None else None,
        lng=Decimal(str(payload.lng)) if payload.lng is not None else None,
        geofence_radius_m=payload.geofence_radius_m,
        max_gps_accuracy_m=payload.max_gps_accuracy_m,
        timezone=payload.timezone,
        weekly_off=payload.weekly_off,
        policy=payload.policy,
        status=payload.status,
    )
    db.add(office)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Office code already exists in this organization",
        ) from exc
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="offices.create",
        entity_type="office",
        entity_id=str(office.id),
        after={"name": office.name, "code": office.code},
    )
    await db.commit()
    await db.refresh(office)
    return _office_out(office)


@router.patch("/offices/{office_id}", response_model=OfficeOut)
async def update_office(
    office_id: UUID,
    payload: OfficeUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("offices.manage"))],
) -> OfficeOut:
    office = await db.get(Office, office_id)
    if (
        office is None
        or office.organization_id != current.actor.organization_id
        or office.deleted_at is not None
    ):
        raise HTTPException(status_code=404, detail="Office not found")

    before = {
        "name": office.name,
        "code": office.code,
        "lat": float(office.lat) if office.lat is not None else None,
        "lng": float(office.lng) if office.lng is not None else None,
        "status": office.status,
    }
    data = payload.model_dump(exclude_unset=True)
    if "code" in data and data["code"] is not None:
        data["code"] = str(data["code"]).upper()
    if "lat" in data:
        data["lat"] = Decimal(str(data["lat"])) if data["lat"] is not None else None
    if "lng" in data:
        data["lng"] = Decimal(str(data["lng"])) if data["lng"] is not None else None

    for key, value in data.items():
        setattr(office, key, value)

    final_status = office.status or "active"
    final_lat = float(office.lat) if office.lat is not None else None
    final_lng = float(office.lng) if office.lng is not None else None
    _require_geofence_for_active(final_lat, final_lng, final_status)

    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Office code already exists in this organization",
        ) from exc

    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="offices.update",
        entity_type="office",
        entity_id=str(office.id),
        before=before,
        after={
            "name": office.name,
            "code": office.code,
            "lat": final_lat,
            "lng": final_lng,
            "status": office.status,
        },
    )
    await db.commit()
    await db.refresh(office)
    return _office_out(office)


@router.delete(
    "/offices/{office_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_office(
    office_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("offices.manage"))],
) -> Response:
    from datetime import UTC, datetime

    office = await db.get(Office, office_id)
    if (
        office is None
        or office.organization_id != current.actor.organization_id
        or office.deleted_at is not None
    ):
        raise HTTPException(status_code=404, detail="Office not found")
    office.deleted_at = datetime.now(UTC)
    office.status = "inactive"
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="offices.delete",
        entity_type="office",
        entity_id=str(office.id),
        before={"name": office.name, "code": office.code},
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/geo/resolve-maps-url", response_model=MapsUrlOut)
async def resolve_google_maps_url(
    payload: MapsUrlIn,
    current: Annotated[CurrentUser, Depends(require("offices.manage"))],
) -> MapsUrlOut:
    """Expand maps.app.goo.gl / Google Maps share links into lat/lng."""
    _ = current
    try:
        data = await resolve_maps_url(payload.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=400,
            detail=(
                "Could not open that Maps link. Open it in your browser, copy the "
                "full google.com/maps address, and paste that instead."
            ),
        ) from exc
    return MapsUrlOut(
        lat=float(data["lat"]),  # type: ignore[arg-type]
        lng=float(data["lng"]),  # type: ignore[arg-type]
        place_name=data.get("place_name"),  # type: ignore[arg-type]
        resolved_url=data.get("resolved_url"),  # type: ignore[arg-type]
    )


@router.get("/departments", response_model=list[DepartmentOut])
async def list_departments(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.view"))],
) -> list[DepartmentOut]:
    rows = (
        await db.scalars(
            select(Department).where(
                Department.organization_id == current.actor.organization_id,
                Department.deleted_at.is_(None),
            )
        )
    ).all()
    return [
        DepartmentOut(
            id=str(d.id),
            name=d.name,
            parent_id=str(d.parent_id) if d.parent_id else None,
            organization_id=str(d.organization_id),
        )
        for d in rows
    ]


@router.post("/departments", response_model=DepartmentOut, status_code=201)
async def create_department(
    payload: DepartmentIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.update"))],
) -> DepartmentOut:
    dep = Department(
        organization_id=current.actor.organization_id,
        name=payload.name,
        parent_id=UUID(payload.parent_id) if payload.parent_id else None,
    )
    db.add(dep)
    await db.commit()
    await db.refresh(dep)
    return DepartmentOut(
        id=str(dep.id),
        name=dep.name,
        parent_id=str(dep.parent_id) if dep.parent_id else None,
        organization_id=str(dep.organization_id),
    )


@router.get("/designations", response_model=list[DesignationOut])
async def list_designations(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.view"))],
) -> list[DesignationOut]:
    rows = (
        await db.scalars(
            select(Designation).where(
                Designation.organization_id == current.actor.organization_id,
                Designation.deleted_at.is_(None),
            )
        )
    ).all()
    return [
        DesignationOut(
            id=str(d.id),
            name=d.name,
            level=d.level,
            organization_id=str(d.organization_id),
        )
        for d in rows
    ]


@router.post("/designations", response_model=DesignationOut, status_code=201)
async def create_designation(
    payload: DesignationIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.update"))],
) -> DesignationOut:
    des = Designation(
        organization_id=current.actor.organization_id,
        name=payload.name,
        level=payload.level,
    )
    db.add(des)
    await db.commit()
    await db.refresh(des)
    return DesignationOut(
        id=str(des.id),
        name=des.name,
        level=des.level,
        organization_id=str(des.organization_id),
    )


def _require_geofence_for_active(
    lat: float | None, lng: float | None, status_value: str
) -> None:
    if (status_value or "active").lower() != "active":
        return
    if lat is None or lng is None:
        raise HTTPException(
            status_code=400,
            detail="Active offices require lat and lng for GPS geofencing",
        )


async def _get_scoped_office(
    db: AsyncSession,
    current: CurrentUser,
    office_id: UUID,
    permission: str,
) -> Office:
    from app.modules.rbac.service import office_filter_for_permission

    office = await db.get(Office, office_id)
    if (
        office is None
        or office.organization_id != current.actor.organization_id
        or office.deleted_at is not None
    ):
        raise HTTPException(status_code=404, detail="Office not found")
    allowed = await office_filter_for_permission(db, current.actor, permission)
    if allowed is not None and office.id not in allowed:
        raise HTTPException(status_code=404, detail="Office not found")
    return office


def _office_out(o: Office) -> OfficeOut:
    return OfficeOut(
        id=str(o.id),
        organization_id=str(o.organization_id),
        name=o.name,
        code=o.code,
        address=o.address,
        lat=float(o.lat) if o.lat is not None else None,
        lng=float(o.lng) if o.lng is not None else None,
        geofence_radius_m=o.geofence_radius_m,
        max_gps_accuracy_m=o.max_gps_accuracy_m,
        timezone=o.timezone,
        weekly_off=o.weekly_off or [],
        policy=o.policy or {},
        status=o.status,
    )

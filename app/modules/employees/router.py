from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.core.security import hash_password, validate_password_strength
from app.models import (
    Employee,
    EmployeeHistory,
    EmployeeOfficeAssignment,
    Office,
    Role,
    Shift,
    User,
    UserRole,
)
from app.modules.audit.service import write_audit
from app.modules.employees import hr_service
from app.modules.employees.schemas import (
    AssignmentIn,
    AssignmentOut,
    EmployeeCreate,
    EmployeeOut,
    EmployeeUpdate,
    OffboardIn,
    TransferIn,
)
from app.modules.rbac.service import (
    ResourceCtx,
    authorize,
    invalidate_user_perms,
    office_filter_for_permission,
)

router = APIRouter(prefix="/api/v1/employees", tags=["employees"])


def _out(e: Employee) -> EmployeeOut:
    return EmployeeOut(
        id=str(e.id),
        employee_code=e.employee_code,
        full_name=e.full_name,
        email=e.email,
        phone=e.phone,
        gender=e.gender,
        department_id=str(e.department_id) if e.department_id else None,
        designation_id=str(e.designation_id) if e.designation_id else None,
        primary_office_id=str(e.primary_office_id) if e.primary_office_id else None,
        shift_id=str(e.default_shift_id) if e.default_shift_id else None,
        employment_status=e.employment_status,
        employment_type=e.employment_type,
        user_id=str(e.user_id) if e.user_id else None,
        joining_date=e.joining_date,
    )


async def _validate_shift_id(
    db: AsyncSession, organization_id: UUID, shift_id: str | None
) -> UUID | None:
    if not shift_id:
        return None
    row = await db.get(Shift, UUID(shift_id))
    if row is None or row.organization_id != organization_id or not row.is_active:
        raise HTTPException(status_code=400, detail="Invalid shift_id")
    return row.id


async def _sync_primary_assignment_shift(
    db: AsyncSession, *, employee_id: UUID, shift_id: UUID | None
) -> None:
    assign = await db.scalar(
        select(EmployeeOfficeAssignment).where(
            EmployeeOfficeAssignment.employee_id == employee_id,
            EmployeeOfficeAssignment.kind == "PRIMARY",
            EmployeeOfficeAssignment.effective_to.is_(None),
        )
    )
    if assign is not None:
        assign.shift_id = shift_id


@router.get("", response_model=list[EmployeeOut])
async def list_employees(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.view"))],
) -> list[EmployeeOut]:
    q = select(Employee).where(
        Employee.organization_id == current.actor.organization_id,
        Employee.deleted_at.is_(None),
    )
    allowed = await office_filter_for_permission(db, current.actor, "employees.view")
    if allowed is not None:
        if not allowed:
            return []
        today = date.today()
        assigned_ids = list(
            await db.scalars(
                select(EmployeeOfficeAssignment.employee_id).where(
                    EmployeeOfficeAssignment.office_id.in_(allowed),
                    EmployeeOfficeAssignment.effective_from <= today,
                    or_(
                        EmployeeOfficeAssignment.effective_to.is_(None),
                        EmployeeOfficeAssignment.effective_to >= today,
                    ),
                )
            )
        )
        conditions = [Employee.primary_office_id.in_(allowed)]
        if assigned_ids:
            conditions.append(Employee.id.in_(assigned_ids))
        q = q.where(or_(*conditions))
    rows = (await db.scalars(q)).all()
    return [_out(e) for e in rows]


@router.post("", response_model=EmployeeOut, status_code=status.HTTP_201_CREATED)
async def create_employee(
    payload: EmployeeCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.create"))],
) -> EmployeeOut:
    from app.modules.billing.router import assert_seat_available

    await assert_seat_available(db, current.actor.organization_id)
    from app.core.phone import normalize_phone, phone_as_email, validate_gender

    user_id = None
    phone_norm = normalize_phone(payload.phone)
    gender = validate_gender(payload.gender)
    if payload.create_login:
        if not phone_norm or not payload.login_password:
            raise HTTPException(
                status_code=400,
                detail="phone and login_password required to create a login",
            )
        if not gender:
            raise HTTPException(
                status_code=400,
                detail="gender is required (male, female, other, prefer_not)",
            )
        err = validate_password_strength(payload.login_password)
        if err:
            raise HTTPException(status_code=400, detail=err)
        email = (
            str(payload.email).lower()
            if payload.email
            else phone_as_email(phone_norm)
        )
        org_id = current.actor.organization_id
        phone_user = await db.scalar(
            select(User).where(User.phone == phone_norm, User.deleted_at.is_(None))
        )
        if phone_user is not None and phone_user.organization_id != org_id:
            raise HTTPException(status_code=409, detail="Mobile number already registered")
        existing = await db.scalar(
            select(User).where(
                User.organization_id == org_id,
                User.email == email,
            )
        )
        if existing is None and phone_user is not None:
            existing = phone_user
        if existing is not None and (
            existing.deleted_at is not None or existing.status in {"disabled", "locked"}
        ):
            existing.deleted_at = None
            existing.full_name = payload.full_name
            existing.phone = phone_norm
            existing.gender = gender
            existing.password_hash = hash_password(payload.login_password)
            existing.must_change_password = True
            existing.status = "active"
            existing.token_version += 1
            user = existing
            # Free user_id on any soft-deleted employee row so a new worker can link
            old_link = await db.scalar(
                select(Employee).where(
                    Employee.user_id == user.id,
                    Employee.deleted_at.is_not(None),
                )
            )
            if old_link is not None:
                old_link.user_id = None
        elif existing is not None:
            raise HTTPException(status_code=409, detail="A user with this phone/email already exists")
        else:
            user = User(
                organization_id=org_id,
                email=email,
                phone=phone_norm,
                gender=gender,
                full_name=payload.full_name,
                password_hash=hash_password(payload.login_password),
                must_change_password=True,
                status="active",
            )
            db.add(user)
            await db.flush()
        user_id = user.id
        # Worker self-service role (DB template may be named Employee)
        worker_role = await db.scalar(
            select(Role).where(
                Role.organization_id == org_id,
                Role.name.in_(["Worker", "Employee"]),
                Role.is_active.is_(True),
            )
        )
        if worker_role is not None:
            existing_ur = await db.scalar(
                select(UserRole).where(
                    UserRole.user_id == user.id,
                    UserRole.role_id == worker_role.id,
                )
            )
            if existing_ur is None:
                db.add(
                    UserRole(
                        user_id=user.id,
                        role_id=worker_role.id,
                        scope_type="ORGANIZATION",
                        scope_office_id=None,
                        effective_from=date.today(),
                        assigned_by=current.user.id,
                    )
                )
            await invalidate_user_perms(db, user.id)

    primary_office_id = None
    if payload.primary_office_id:
        primary_office_id = await _validate_office_id(
            db, current.actor.organization_id, payload.primary_office_id
        )
    shift_id = await _validate_shift_id(
        db, current.actor.organization_id, payload.shift_id
    )

    emp = Employee(
        organization_id=current.actor.organization_id,
        user_id=user_id,
        employee_code=payload.employee_code,
        full_name=payload.full_name,
        email=str(payload.email).lower() if payload.email else None,
        phone=phone_norm or payload.phone,
        gender=gender or payload.gender,
        department_id=UUID(payload.department_id) if payload.department_id else None,
        designation_id=UUID(payload.designation_id) if payload.designation_id else None,
        primary_office_id=primary_office_id,
        default_shift_id=shift_id,
        joining_date=payload.joining_date,
        employment_type=payload.employment_type,
    )
    db.add(emp)
    await db.flush()
    if primary_office_id is not None:
        db.add(
            EmployeeOfficeAssignment(
                employee_id=emp.id,
                office_id=primary_office_id,
                kind="PRIMARY",
                effective_from=payload.joining_date or date.today(),
                effective_to=None,
                shift_id=shift_id,
            )
        )
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="employees.create",
        entity_type="employee",
        entity_id=str(emp.id),
        after={"employee_code": emp.employee_code, "full_name": emp.full_name},
    )
    await db.commit()
    await db.refresh(emp)
    return _out(emp)


@router.get("/{employee_id}", response_model=EmployeeOut)
async def get_employee(
    employee_id: UUID,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> EmployeeOut:
    emp = await db.get(Employee, employee_id)
    if emp is None or emp.organization_id != current.actor.organization_id or emp.deleted_at:
        raise HTTPException(status_code=404, detail="Not found")
    ctx = ResourceCtx(
        organization_id=emp.organization_id,
        office_id=emp.primary_office_id,
        owner_employee_id=emp.id,
    )
    if not await authorize(db, current.actor, "employees.view", ctx):
        raise HTTPException(status_code=403, detail="Forbidden")
    return _out(emp)


get_employee.__permission__ = "employees.view"  # type: ignore[attr-defined]


@router.delete("/{employee_id}")
async def delete_employee(
    employee_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.update"))],
) -> dict:
    """Soft-delete employee (and disable linked login) for admin demo cleanup."""
    emp = await db.get(Employee, employee_id)
    if emp is None or emp.organization_id != current.actor.organization_id or emp.deleted_at:
        raise HTTPException(status_code=404, detail="Not found")
    now = datetime.now(UTC)
    emp.deleted_at = now
    emp.employment_status = "terminated"
    if emp.user_id:
        from app.modules.users.router import release_user_email

        user = await db.get(User, emp.user_id)
        if user and user.deleted_at is None:
            user.deleted_at = now
            user.status = "disabled"
            user.token_version += 1
            release_user_email(user)
            await invalidate_user_perms(db, user.id)
    await write_audit(
        db,
        organization_id=emp.organization_id,
        actor_user_id=current.user.id,
        action="employees.delete",
        entity_type="employee",
        entity_id=str(emp.id),
        after={"deleted_at": now.isoformat()},
    )
    await db.commit()
    return {"message": "Employee deleted"}


delete_employee.__permission__ = "employees.update"  # type: ignore[attr-defined]


@router.patch("/{employee_id}", response_model=EmployeeOut)
async def update_employee(
    employee_id: UUID,
    payload: EmployeeUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.update"))],
) -> EmployeeOut:
    emp = await db.get(Employee, employee_id)
    if emp is None or emp.organization_id != current.actor.organization_id or emp.deleted_at:
        raise HTTPException(status_code=404, detail="Not found")
    before = {
        "full_name": emp.full_name,
        "employment_status": emp.employment_status,
        "shift_id": str(emp.default_shift_id) if emp.default_shift_id else None,
    }
    data = payload.model_dump(exclude_unset=True)
    shift_provided = "shift_id" in data
    shift_raw = data.pop("shift_id", None)
    for key, value in data.items():
        if key.endswith("_id"):
            setattr(emp, key, UUID(value) if value else None)
        else:
            setattr(emp, key, value)
    if shift_provided:
        emp.default_shift_id = await _validate_shift_id(
            db, current.actor.organization_id, shift_raw
        )
        await _sync_primary_assignment_shift(
            db, employee_id=emp.id, shift_id=emp.default_shift_id
        )
    db.add(
        EmployeeHistory(
            employee_id=emp.id,
            change_type="update",
            old_value=before,
            new_value=payload.model_dump(exclude_unset=True),
            effective_date=datetime.now(UTC).date(),
            changed_by=current.user.id,
            created_at=datetime.now(UTC),
        )
    )
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="employees.update",
        entity_type="employee",
        entity_id=str(emp.id),
        before=before,
        after=payload.model_dump(exclude_unset=True),
    )
    await db.commit()
    await db.refresh(emp)
    return _out(emp)


@router.post("/{employee_id}/assignments", response_model=AssignmentOut, status_code=201)
async def assign_office(
    employee_id: UUID,
    payload: AssignmentIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.update"))],
) -> AssignmentOut:
    emp = await db.get(Employee, employee_id)
    if emp is None or emp.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    office_id = await _validate_office_id(
        db, current.actor.organization_id, payload.office_id
    )
    kind = (payload.kind or "PRIMARY").upper()
    if kind == "PRIMARY":
        open_rows = (
            await db.scalars(
                select(EmployeeOfficeAssignment).where(
                    EmployeeOfficeAssignment.employee_id == emp.id,
                    EmployeeOfficeAssignment.kind == "PRIMARY",
                    EmployeeOfficeAssignment.effective_to.is_(None),
                )
            )
        ).all()
        day_before = payload.effective_from - timedelta(days=1)
        for old in open_rows:
            if old.office_id == office_id and old.effective_from <= payload.effective_from:
                raise HTTPException(status_code=400, detail="Already assigned to this office")
            if old.effective_from <= day_before:
                old.effective_to = day_before
            else:
                old.effective_to = old.effective_from
        emp.primary_office_id = office_id

    assign_shift_id = await _validate_shift_id(
        db, current.actor.organization_id, payload.shift_id
    )
    if kind == "PRIMARY" and assign_shift_id is not None:
        emp.default_shift_id = assign_shift_id
    row = EmployeeOfficeAssignment(
        employee_id=emp.id,
        office_id=office_id,
        kind=kind,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        shift_id=assign_shift_id or emp.default_shift_id,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return AssignmentOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        office_id=str(row.office_id),
        kind=row.kind,
        effective_from=row.effective_from,
        effective_to=row.effective_to,
    )


@router.post("/{employee_id}/transfer", response_model=AssignmentOut, status_code=201)
async def transfer_employee(
    employee_id: UUID,
    payload: TransferIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.update"))],
) -> AssignmentOut:
    emp = await db.get(Employee, employee_id)
    if emp is None or emp.organization_id != current.actor.organization_id or emp.deleted_at:
        raise HTTPException(status_code=404, detail="Not found")
    row = await hr_service.transfer_office(
        db,
        employee=emp,
        new_office_id=UUID(payload.office_id),
        effective_from=payload.effective_from,
        actor_user_id=current.user.id,
        reason=payload.reason,
        shift_id=UUID(payload.shift_id) if payload.shift_id else None,
    )
    return AssignmentOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        office_id=str(row.office_id),
        kind=row.kind,
        effective_from=row.effective_from,
        effective_to=row.effective_to,
    )


@router.post("/{employee_id}/offboard", response_model=EmployeeOut)
async def offboard_employee(
    employee_id: UUID,
    payload: OffboardIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.offboard"))],
) -> EmployeeOut:
    emp = await db.get(Employee, employee_id)
    if emp is None or emp.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    emp = await hr_service.offboard(
        db,
        employee=emp,
        exit_date=payload.exit_date,
        actor_user_id=current.user.id,
        reason=payload.reason,
    )
    return _out(emp)


@router.get("/{employee_id}/onboarding")
async def onboarding_checklist(
    employee_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.view"))],
) -> dict:
    emp = await db.get(Employee, employee_id)
    if emp is None or emp.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    return await hr_service.onboarding_checklist(db, employee=emp)


@router.get("/{employee_id}/assignment-on", response_model=AssignmentOut | None)
async def assignment_on_date(
    employee_id: UUID,
    on_date: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.view"))],
) -> AssignmentOut | None:
    from datetime import date as date_cls

    emp = await db.get(Employee, employee_id)
    if emp is None or emp.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row = await hr_service.resolve_office_assignment(
        db, employee_id=emp.id, on_date=date_cls.fromisoformat(on_date)
    )
    if row is None:
        return None
    return AssignmentOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        office_id=str(row.office_id),
        kind=row.kind,
        effective_from=row.effective_from,
        effective_to=row.effective_to,
    )


async def _validate_office_id(
    db: AsyncSession, organization_id: UUID, office_id: str
) -> UUID:
    oid = UUID(office_id)
    office = await db.get(Office, oid)
    if (
        office is None
        or office.organization_id != organization_id
        or office.deleted_at is not None
    ):
        raise HTTPException(status_code=400, detail="Invalid office_id")
    return oid

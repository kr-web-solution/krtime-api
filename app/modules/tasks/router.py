"""Task templates and assignments."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import Employee, Office
from app.models.workforce import TaskAssignment, TaskTemplate
from app.modules.screens import cache as screen_cache

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])


class TemplateIn(BaseModel):
    name: str
    description: str | None = None
    checklist: list[dict[str, Any]] = Field(default_factory=list)
    office_id: UUID | None = None


class AssignIn(BaseModel):
    employee_id: UUID
    title: str
    template_id: UUID | None = None
    office_id: UUID | None = None
    checklist: list[dict[str, Any]] = Field(default_factory=list)
    due_at: datetime | None = None


class CompleteIn(BaseModel):
    checklist: list[dict[str, Any]] | None = None
    proof: dict[str, Any] = Field(default_factory=dict)


@router.post("/templates")
async def create_template(
    payload: TemplateIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
) -> dict[str, Any]:
    now = datetime.now(UTC)
    row = TaskTemplate(
        id=uuid4(),
        organization_id=current.actor.organization_id,
        name=payload.name,
        description=payload.description,
        checklist=payload.checklist,
        office_id=payload.office_id,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.commit()
    return {"id": str(row.id), "name": row.name}


@router.get("/templates")
async def list_templates(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
) -> list[dict[str, Any]]:
    rows = await db.scalars(
        select(TaskTemplate).where(
            TaskTemplate.organization_id == current.actor.organization_id,
            TaskTemplate.is_active.is_(True),
        )
    )
    return [
        {"id": str(t.id), "name": t.name, "checklist": t.checklist, "office_id": str(t.office_id) if t.office_id else None}
        for t in rows
    ]


@router.post("/assign")
async def assign_task(
    payload: AssignIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
) -> dict[str, Any]:
    org_id = current.actor.organization_id
    emp = await db.get(Employee, payload.employee_id)
    if emp is None or emp.organization_id != org_id or emp.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Employee not found in organization")
    if payload.office_id is not None:
        office = await db.get(Office, payload.office_id)
        if office is None or office.organization_id != org_id or office.deleted_at is not None:
            raise HTTPException(status_code=404, detail="Office not found in organization")
    checklist = payload.checklist
    if payload.template_id:
        tmpl = await db.get(TaskTemplate, payload.template_id)
        if tmpl is None or tmpl.organization_id != org_id:
            raise HTTPException(status_code=404, detail="Task template not found in organization")
        if not checklist:
            checklist = list(tmpl.checklist or [])
    now = datetime.now(UTC)
    row = TaskAssignment(
        id=uuid4(),
        organization_id=org_id,
        template_id=payload.template_id,
        employee_id=payload.employee_id,
        office_id=payload.office_id,
        title=payload.title,
        checklist=checklist,
        status="OPEN",
        due_at=payload.due_at,
        proof={},
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.commit()
    await screen_cache.invalidate(current.actor.organization_id, "employee-home")
    return {"id": str(row.id), "status": row.status, "title": row.title}


@router.get("/mine")
async def my_tasks(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None:
        return {"tasks": [], "open_count": 0}
    rows = list(
        await db.scalars(
            select(TaskAssignment)
            .where(TaskAssignment.employee_id == emp.id)
            .order_by(TaskAssignment.created_at.desc())
            .limit(100)
        )
    )
    tasks = [
        {
            "id": str(t.id),
            "title": t.title,
            "status": t.status,
            "checklist": t.checklist,
            "due_at": t.due_at.isoformat() if t.due_at else None,
        }
        for t in rows
    ]
    open_count = sum(1 for t in rows if t.status in ("OPEN", "IN_PROGRESS"))
    return {"tasks": tasks, "open_count": open_count, "generated_at": datetime.now(UTC).isoformat()}


my_tasks.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("/board")
async def task_board(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
) -> dict[str, Any]:
    rows = list(
        await db.scalars(
            select(TaskAssignment)
            .where(TaskAssignment.organization_id == current.actor.organization_id)
            .order_by(TaskAssignment.created_at.desc())
            .limit(200)
        )
    )
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "counts": {
            "open": sum(1 for t in rows if t.status == "OPEN"),
            "in_progress": sum(1 for t in rows if t.status == "IN_PROGRESS"),
            "done": sum(1 for t in rows if t.status == "DONE"),
        },
        "tasks": [
            {
                "id": str(t.id),
                "title": t.title,
                "employee_id": str(t.employee_id),
                "status": t.status,
                "due_at": t.due_at.isoformat() if t.due_at else None,
            }
            for t in rows
        ],
    }


@router.post("/{task_id}/complete")
async def complete_task(
    task_id: UUID,
    payload: CompleteIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    task = await db.get(TaskAssignment, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Not found")
    is_manager = False
    try:
        from app.modules.rbac.service import ResourceCtx, authorize

        is_manager = await authorize(
            db,
            current.actor,
            "shifts.manage",
            ResourceCtx(organization_id=current.actor.organization_id),
        )
    except Exception:  # noqa: BLE001
        is_manager = False
    if not is_manager and (emp is None or task.employee_id != emp.id):
        raise HTTPException(status_code=403, detail="Forbidden")
    now = datetime.now(UTC)
    if payload.checklist is not None:
        task.checklist = payload.checklist
    task.proof = payload.proof or {}
    task.status = "DONE"
    task.completed_at = now
    task.updated_at = now
    await db.commit()
    await screen_cache.invalidate(current.actor.organization_id, "employee-home")
    return {"id": str(task.id), "status": task.status}


complete_task.__permission__ = "authenticated"  # type: ignore[attr-defined]

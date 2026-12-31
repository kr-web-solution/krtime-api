"""Industry profiles and feature packs."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, public_route, require
from app.models import Organization
from app.modules.screens import cache as screen_cache

router = APIRouter(prefix="/api/v1/industry", tags=["industry"])

PROFILES: dict[str, dict[str, Any]] = {
    "office": {
        "label": "Office / Corporate",
        "flags": {"breaks": True, "roster": True, "tasks": True, "tips": False},
        "wage_default": "monthly",
    },
    "restaurant": {
        "label": "Restaurant / F&B",
        "flags": {"breaks": True, "roster": True, "tasks": True, "tips": True},
        "wage_default": "shift",
        "task_templates": [
            {"name": "Opening checklist", "checklist": [{"item": "Sanitize counters"}, {"item": "Stock stations"}]},
            {"name": "Closing checklist", "checklist": [{"item": "Close till"}, {"item": "Lock doors"}]},
        ],
    },
    "retail": {
        "label": "Retail",
        "flags": {"breaks": True, "roster": True, "tasks": True, "tips": False},
        "wage_default": "hourly",
        "task_templates": [
            {"name": "Floor reset", "checklist": [{"item": "Restock shelves"}, {"item": "Clean fitting rooms"}]},
        ],
    },
    "clinic": {
        "label": "Clinic / Healthcare",
        "flags": {"breaks": True, "roster": True, "tasks": True, "tips": False},
        "wage_default": "shift",
    },
    "field": {
        "label": "Field / Mobile workforce",
        "flags": {"breaks": True, "roster": True, "tasks": True, "tips": False},
        "wage_default": "daily",
    },
    "mixed": {
        "label": "Mixed",
        "flags": {"breaks": True, "roster": True, "tasks": True, "tips": True},
        "wage_default": "monthly",
    },
}


class ProfileIn(BaseModel):
    industry_profile: str
    feature_flags: dict[str, Any] | None = None


@router.get("/profiles")
@public_route
async def list_profiles() -> list[dict[str, Any]]:
    """Public catalog for signup wizard + authenticated industry settings."""
    return [
        {
            "code": code,
            "label": meta["label"],
            "flags": meta["flags"],
            "wage_default": meta["wage_default"],
        }
        for code, meta in PROFILES.items()
    ]


@router.get("/me")
async def my_profile(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("org.view"))],
) -> dict[str, Any]:
    org = await db.get(Organization, current.actor.organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Org not found")
    code = getattr(org, "industry_profile", None) or "office"
    meta = PROFILES.get(code, PROFILES["office"])
    flags = getattr(org, "feature_flags", None) or meta["flags"]
    return {
        "industry_profile": code,
        "label": meta["label"],
        "feature_flags": flags,
        "enabled_modules": [k for k, v in flags.items() if v],
    }


@router.put("/me")
async def set_profile(
    payload: ProfileIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("org.update"))],
) -> dict[str, Any]:
    if payload.industry_profile not in PROFILES:
        raise HTTPException(status_code=400, detail="Unknown profile")
    org = await db.get(Organization, current.actor.organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Org not found")
    meta = PROFILES[payload.industry_profile]
    org.industry_profile = payload.industry_profile
    org.feature_flags = payload.feature_flags or dict(meta["flags"])
    await db.commit()
    await screen_cache.invalidate(current.actor.organization_id)
    return {
        "industry_profile": org.industry_profile,
        "feature_flags": org.feature_flags,
        "enabled_modules": [k for k, v in org.feature_flags.items() if v],
    }

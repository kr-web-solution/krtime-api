from __future__ import annotations

from pydantic import BaseModel, Field


class NotificationOut(BaseModel):
    id: str
    kind: str
    title: str
    body: str
    data: dict
    read_at: str | None
    created_at: str
    push_status: str | None


class PushTokenIn(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    token: str = Field(min_length=8, max_length=512)


class TestNotificationIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)

"""ARQ worker — leave accrual, presence retention."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from arq import cron
from arq.connections import RedisSettings

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def _redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().valkey_url)


async def job_leave_accrual(ctx: dict) -> str:
    from app.scripts.leave_accrual import run

    now = datetime.now(UTC)
    await run(now.year, now.month)
    return f"leave_accrual_{now.year}-{now.month:02d}"


async def job_presence_retention(ctx: dict) -> str:
    from app.scripts.presence_jobs import run_purge

    days = get_settings().retention_presence_days
    await run_purge(days)
    return f"presence_purge_{days}d"


async def job_daily_digest(ctx: dict) -> str:
    from app.scripts.daily_digest import run

    await run(datetime.now(UTC).date())
    return "daily_digest_ok"


async def job_ping(ctx: dict) -> str:
    return f"pong {datetime.now(UTC).isoformat()}"


class WorkerSettings:
    functions = [job_leave_accrual, job_presence_retention, job_daily_digest, job_ping]
    cron_jobs = [
        cron(job_leave_accrual, day=1, hour=1, minute=15),
        cron(job_presence_retention, hour=2, minute=30),
        cron(job_daily_digest, hour=18, minute=5),
    ]
    redis_settings = _redis_settings()
    max_jobs = 4


def main() -> None:
    """Entry for `python -m app.workers.runner` (compose / systemd)."""
    from arq.worker import run_worker

    logger.info("Starting ARQ worker · Valkey=%s", get_settings().valkey_url)
    run_worker(WorkerSettings)


if __name__ == "__main__":
    main()

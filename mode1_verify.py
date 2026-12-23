import asyncio
import random
from typing import Optional

import httpx
import psycopg
from fastapi import APIRouter, Form, Header, HTTPException

from email_finder import find_and_verify_contact


def register_mode1_routes(
    app,
    database_url: str,
    aggregator_domains: set,
    check_auth_fn,
    get_today_quota_info_fn,
    db_get_cache_map_fn,
    db_upsert_cache_fn,
    probe_single_email_fn,
):
    router = APIRouter(tags=["mode1_verify"])

    @router.post("/api/find-email")
    async def api_find_email(
        full_name: str = Form(...),
        domain: str = Form(...),
        x_access_token: Optional[str] = Header(None),
    ):
        check_auth_fn(x_access_token)
        quota = get_today_quota_info_fn()
        if quota["remaining"] <= 0:
            raise HTTPException(
                status_code=429,
                detail=f"今日实时探测次数已达上限（{quota['limit']} 次/日），剩余 0 次。"
            )

        async def _guard_sleep():
            await asyncio.sleep(random.uniform(1.2, 2.2))

        async with httpx.AsyncClient() as client:
            res = await find_and_verify_contact(
                client=client,
                full_name=full_name,
                raw_domain=domain,
                database_url=database_url,
                aggregator_domains=aggregator_domains,
                db_get_cache_map_fn=db_get_cache_map_fn,
                db_upsert_cache_fn=db_upsert_cache_fn,
                probe_single_email_fn=probe_single_email_fn,
                sleep_fn=_guard_sleep,
            )

        return {"ok": True, **res}

    @router.get("/api/patterns")
    async def api_list_patterns(
        limit: int = 50,
        x_access_token: Optional[str] = Header(None),
    ):
        check_auth_fn(x_access_token)
        with psycopg.connect(database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT domain, pattern, sample_count, confidence, domain_status, sample_emails, updated_at
                    FROM domain_patterns
                    ORDER BY sample_count DESC, updated_at DESC
                    LIMIT %s
                    """,
                    (min(max(limit, 1), 500),),
                )
                items = [
                    {
                        "domain": r[0],
                        "pattern": r[1],
                        "sample_count": r[2],
                        "confidence": float(r[3]),
                        "domain_status": r[4],
                        "sample_emails": r[5] or [],
                        "updated_at": r[6].isoformat() if r[6] else None,
                    }
                    for r in cur.fetchall()
                ]
        return {"ok": True, "count": len(items), "patterns": items}

    app.include_router(router)

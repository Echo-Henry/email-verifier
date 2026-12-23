import os
import re
from datetime import datetime, timezone
from typing import List, Optional

import psycopg
from fastapi import APIRouter, Body, Header, HTTPException

ALLOWED_VARS = {"first", "last", "f", "l"}
GLOBAL_DOMAIN_STR = "null"


def _load_env_map() -> dict:
    env = dict(os.environ)
    env_path = "/opt/email-verifier/.env"
    if os.path.exists(env_path):
        try:
            with open(env_path, "r", encoding="utf-8") as f:
                for line in f:
                    s = line.strip()
                    if s and not s.startswith("#") and "=" in s:
                        k, v = s.split("=", 1)
                        env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        except Exception:
            pass
    return env


def _verify_db_admin_password(db_password: str):
    pwd = (db_password or "").strip()
    if not pwd:
        raise HTTPException(status_code=403, detail="请输入数据库管理员密码")

    env = _load_env_map()
    expected_pwd = (
        env.get("DB_ADMIN_PASSWORD")
        or env.get("ADMIN_DB_PASSWORD")
        or env.get("PG_ADMIN_PASSWORD")
        or ""
    ).strip()

    if expected_pwd:
        if pwd != expected_pwd:
            raise HTTPException(status_code=403, detail="数据库管理员密码错误，拒绝写入")
        return

    host = env.get("PGHOST") or env.get("DB_HOST") or "127.0.0.1"
    port = int(env.get("PGPORT") or env.get("DB_PORT") or "5432")
    dbname = env.get("PGDATABASE") or env.get("DB_NAME") or "email_cache"
    user = env.get("PGUSER") or env.get("DB_USER") or "admin"
    try:
        conn = psycopg.connect(
            host=host,
            port=port,
            dbname=dbname,
            user=user,
            password=pwd,
            connect_timeout=5,
        )
        conn.close()
    except Exception:
        raise HTTPException(status_code=403, detail="数据库管理员密码校验失败，请检查密码")


def normalize_pattern_template(raw_pattern: str) -> str:
    s = (raw_pattern or "").strip().lower()
    if not s:
        raise HTTPException(status_code=400, detail="命名格式不能为空")

    if "{" not in s and "}" not in s:
        preset_map = {
            "first.last": "{first}.{last}",
            "first_last": "{first}_{last}",
            "first-last": "{first}-{last}",
            "firstlast": "{first}{last}",
            "f.last": "{f}.{last}",
            "f_last": "{f}_{last}",
            "f-last": "{f}-{last}",
            "flast": "{f}{last}",
            "first": "{first}",
            "last": "{last}",
            "last.first": "{last}.{first}",
            "last_first": "{last}_{first}",
            "last-first": "{last}-{first}",
            "lastfirst": "{last}{first}",
            "last.f": "{last}.{f}",
            "first.l": "{first}.{l}",
            "firstl": "{first}{l}",
            "lastf": "{last}{f}",
        }
        if s in preset_map:
            return preset_map[s]

    tokens = re.findall(r"\{([a-z0-9_]+)\}", s)
    if not tokens:
        raise HTTPException(
            status_code=400,
            detail="无效的命名格式：请使用预设格式或包含 {first} / {last} / {f} / {l} 的自定义模板",
        )
    for tok in tokens:
        if tok not in ALLOWED_VARS:
            raise HTTPException(
                status_code=400,
                detail=f"不支持的模板变量 {{{tok}}}，仅支持 {{first}}、{{last}}、{{f}}、{{l}}",
            )

    if not re.match(r"^[a-z0-9._\-{}*,]+$", s):
        raise HTTPException(status_code=400, detail="命名格式包含非法字符（仅支持 {first}/{last}/{f}/{l}、*、.、_、-、,）")

    return s


def expand_wildcard_patterns(raw_pattern: str) -> List[str]:
    base = normalize_pattern_template(raw_pattern)
    if "*" not in base:
        return [base]
    seps = [".", "", "_", "-"]
    variants = [base]
    while any("*" in v for v in variants):
        nxt: List[str] = []
        for v in variants:
            if "*" not in v:
                if v not in nxt:
                    nxt.append(v)
                continue
            for sep in seps:
                cand = v.replace("*", sep, 1)
                if cand not in nxt:
                    nxt.append(cand)
        variants = nxt
    return [normalize_pattern_template(x) for x in variants if x]

def _split_patterns_csv(raw_val: Optional[str]) -> List[str]:
    if not raw_val:
        return []
    parts = [p.strip().lower() for p in str(raw_val).split(",")]
    out: List[str] = []
    for p in parts:
        if p and p not in out:
            out.append(p)
    return out


def _merge_patterns_csv(existing_raw: Optional[str], new_pat: str) -> str:
    items = _split_patterns_csv(existing_raw)
    if new_pat not in items:
        items.append(new_pat)
    return ",".join(items)


def _clean_domain(raw_domain: Optional[str]) -> str:
    d = (raw_domain or "").strip().lower()
    if "@" in d:
        d = d.split("@", 1)[1]
    for p in ("https://", "http://", "www."):
        if d.startswith(p):
            d = d[len(p):]
    return d.split("/")[0].split("?")[0].split("#")[0].strip()


def _append_or_insert_pattern(cur, domain_val: str, normalized_pat: str, confidence: float, status_tag: str, now) -> str:
    cur.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'domain_patterns'
        """
    )
    cols = {r[0] for r in cur.fetchall()}

    cur.execute(
        "SELECT pattern FROM public.domain_patterns WHERE lower(trim(domain)) = %s LIMIT 1",
        (domain_val,),
    )
    row = cur.fetchone()

    if row:
        merged_pat = _merge_patterns_csv(row[0], normalized_pat)
        set_parts = ["pattern = %s"]
        params = [merged_pat]
        if "sample_count" in cols:
            set_parts.append("sample_count = COALESCE(sample_count, 0) + 1")
        if "confidence" in cols:
            set_parts.append("confidence = GREATEST(COALESCE(confidence, 0), %s)")
            params.append(confidence)
        if "domain_status" in cols:
            set_parts.append("domain_status = %s")
            params.append(status_tag)
        if "updated_at" in cols:
            set_parts.append("updated_at = %s")
            params.append(now)
        params.append(domain_val)
        cur.execute(
            f"UPDATE public.domain_patterns SET {', '.join(set_parts)} WHERE lower(trim(domain)) = %s",
            params,
        )
        return merged_pat

    insert_cols = ["domain", "pattern"]
    placeholders = ["%s", "%s"]
    params = [domain_val, normalized_pat]

    if "sample_count" in cols:
        insert_cols.append("sample_count")
        placeholders.append("%s")
        params.append(1)
    if "confidence" in cols:
        insert_cols.append("confidence")
        placeholders.append("%s")
        params.append(confidence)
    if "domain_status" in cols:
        insert_cols.append("domain_status")
        placeholders.append("%s")
        params.append(status_tag)
    if "sample_emails" in cols:
        insert_cols.append("sample_emails")
        placeholders.append("'[]'::jsonb")
    if "updated_at" in cols:
        insert_cols.append("updated_at")
        placeholders.append("%s")
        params.append(now)

    cur.execute(
        f"INSERT INTO public.domain_patterns ({', '.join(insert_cols)}) VALUES ({', '.join(placeholders)})",
        params,
    )
    return normalized_pat


def register_mode4_routes(app, database_url: str, check_auth_fn):
    router = APIRouter(tags=["mode4_patterns"])

    @router.get("/api/manual-patterns")
    async def api_get_manual_patterns(
        limit: int = 30,
        x_access_token: Optional[str] = Header(None),
    ):
        check_auth_fn(x_access_token)
        with psycopg.connect(database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT domain, pattern, confidence, domain_status, updated_at
                    FROM public.domain_patterns
                    WHERE lower(trim(domain)) = %s
                    ORDER BY updated_at DESC NULLS LAST
                    LIMIT 1
                    """,
                    (GLOBAL_DOMAIN_STR,),
                )
                g_row = cur.fetchone()
                global_rule = None
                if g_row:
                    global_rule = {
                        "domain": g_row[0],
                        "pattern": g_row[1],
                        "patterns": _split_patterns_csv(g_row[1]),
                        "confidence": float(g_row[2] or 0.95),
                        "domain_status": g_row[3],
                        "updated_at": g_row[4].isoformat() if g_row[4] else None,
                    }

                cur.execute(
                    """
                    SELECT domain, pattern, confidence, domain_status, updated_at
                    FROM public.domain_patterns
                    WHERE domain IS NOT NULL AND lower(trim(domain)) <> %s
                    ORDER BY updated_at DESC NULLS LAST
                    LIMIT %s
                    """,
                    (GLOBAL_DOMAIN_STR, min(max(limit, 1), 200)),
                )
                recent = [
                    {
                        "domain": r[0],
                        "pattern": r[1],
                        "patterns": _split_patterns_csv(r[1]),
                        "confidence": float(r[2] or 0),
                        "domain_status": r[3],
                        "updated_at": r[4].isoformat() if r[4] else None,
                    }
                    for r in cur.fetchall()
                ]

        return {"ok": True, "global_pattern": global_rule, "recent_domains": recent}

    @router.post("/api/manual-patterns")
    async def api_save_manual_pattern(
        payload: dict = Body(...),
        x_access_token: Optional[str] = Header(None),
    ):
        check_auth_fn(x_access_token)
        _verify_db_admin_password(str(payload.get("db_password") or ""))

        scope = str(payload.get("scope") or "").strip().lower()
        raw_pattern = str(payload.get("pattern") or "").strip()
        raw_domain = payload.get("domain")
        note = str(payload.get("note") or "").strip()

        expanded_pats = expand_wildcard_patterns(raw_pattern)
        now = datetime.now(timezone.utc)

        if scope not in ("single", "global"):
            clean_d = _clean_domain(str(raw_domain or ""))
            scope = "global" if (not clean_d or clean_d == GLOBAL_DOMAIN_STR) else "single"

        try:
            with psycopg.connect(database_url) as conn:
                with conn.cursor() as cur:
                    if scope == "global":
                        status_tag = f"global_default:{note[:60]}" if note else "global_default"
                        merged = ""
                        for p_item in expanded_pats:
                            merged = _append_or_insert_pattern(cur, GLOBAL_DOMAIN_STR, p_item, 0.95, status_tag, now)
                        conn.commit()
                        return {
                            "ok": True,
                            "scope": "global",
                            "domain": GLOBAL_DOMAIN_STR,
                            "pattern": merged,
                            "message": f"已追加通用命名格式（domain='null'）：{merged}",
                        }

                    dom = _clean_domain(str(raw_domain or ""))
                    if not dom or dom == GLOBAL_DOMAIN_STR or "." not in dom:
                        raise HTTPException(status_code=400, detail="单域名模式下请填写合法的企业域名（如 example.com）")

                    status_tag = f"manual_override:{note[:60]}" if note else "manual_override"
                    merged = ""
                    for p_item in expanded_pats:
                        merged = _append_or_insert_pattern(cur, dom, p_item, 0.98, status_tag, now)
                    conn.commit()
                    return {
                        "ok": True,
                        "scope": "single",
                        "domain": dom,
                        "pattern": merged,
                        "message": f"已追加域名 {dom} 的命名格式：{merged}",
                    }
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"写入数据库失败: {e}")

    app.include_router(router)
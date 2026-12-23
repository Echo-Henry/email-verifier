import csv
import io
import json
import os
import re
import hmac
import time
import traceback
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

_FALLBACK_GLOBAL_PATTERNS = [
    "{first}.{last}", "{first}{last}", "{f}.{last}", "{first}_{last}",
    "{first}.{l}", "{last}{first}", "{f}{last}", "{last}.{first}",
    "{first}-{last}", "{l}{first}", "{first}_{l}", "{last}-{f}",
    "{l}.{first}", "{first}-{l}", "{last}-{first}", "{last}.{f}",
    "{last}_{f}", "{l}_{first}", "{l}-{first}", "{first}", "{last}",
]
_GLOBAL_PATTERNS_CACHE = {"ts": 0.0, "patterns": None}


def _get_pg_conn_and_expected_pwd():
    env_vars = dict(os.environ)
    if os.path.exists(".env"):
        with open(".env", "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env_vars.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    dsn = (
        env_vars.get("DATABASE_URL")
        or env_vars.get("POSTGRES_URL")
        or env_vars.get("PG_DSN")
        or "postgresql://postgres:postgres@127.0.0.1:5432/email_cache"
    )
    expected_pwd = (
        env_vars.get("PGPASSWORD")
        or env_vars.get("DB_PASSWORD")
        or env_vars.get("ADMIN_DB_PASSWORD")
        or ""
    )
    if not expected_pwd and dsn and "@" in dsn and ":" in dsn.split("@")[0]:
        creds = dsn.split("://", 1)[-1].split("@", 1)[0]
        if ":" in creds:
            expected_pwd = creds.split(":", 1)[1]

    try:
        import psycopg2 as pg
    except ImportError:
        import psycopg as pg

    conn = pg.connect(dsn) if dsn else pg.connect(
        host=env_vars.get("PGHOST", env_vars.get("DB_HOST", "127.0.0.1")),
        port=env_vars.get("PGPORT", env_vars.get("DB_PORT", "5432")),
        dbname=env_vars.get("PGDATABASE", env_vars.get("DB_NAME", "email_cache")),
        user=env_vars.get("PGUSER", env_vars.get("DB_USER", "admin")),
        password=expected_pwd,
    )
    return conn, expected_pwd, env_vars, pg


def _norm_company_name(val) -> Optional[str]:
    if val is None:
        return None
    s = re.sub(r"\s+", " ", str(val).strip().strip("\"'“”‘’"))
    return s if s else None


def _merge_company_names_semicolon(existing_val, new_val) -> Optional[str]:
    """将已有公司名与新公司名按分号拆分、去重后以 '; ' 拼接。"""
    merged = []
    seen = set()
    for raw in (existing_val, new_val):
        if raw is None:
            continue
        for part in re.split(r"[;；]+", str(raw)):
            cleaned = _norm_company_name(part)
            if cleaned:
                key = cleaned.lower()
                if key not in seen:
                    seen.add(key)
                    merged.append(cleaned)
    return "; ".join(merged) if merged else None


def _verify_db_admin_password(provided_pwd: str, expected_pwd: str, env_vars: dict, pg) -> None:
    pwd = (provided_pwd or "").strip()
    if not pwd:
        raise HTTPException(status_code=403, detail="请输入数据库管理员密码")
    if expected_pwd and not hmac.compare_digest(pwd.encode("utf-8"), expected_pwd.encode("utf-8")):
        raise HTTPException(status_code=403, detail="数据库管理员密码错误，拒绝入库")
    try:
        test_conn = pg.connect(
            host=env_vars.get("PGHOST", env_vars.get("DB_HOST", "127.0.0.1")),
            port=env_vars.get("PGPORT", env_vars.get("DB_PORT", "5432")),
            dbname=env_vars.get("PGDATABASE", env_vars.get("DB_NAME", "email_cache")),
            user=env_vars.get("PGUSER", env_vars.get("DB_USER", "admin")),
            password=pwd,
        )
        test_conn.close()
    except Exception:
        raise HTTPException(status_code=403, detail="数据库管理员认证失败，请检查密码")


def _extract_clean_domain_token(raw: str) -> str:
    s = str(raw or "").strip().lower()
    if not s or "@" in s:
        return ""
    s = re.sub(r"^https?://", "", s)
    s = s.split("/")[0].split("?")[0].split("#")[0].split(":")[0].strip("./")
    if re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,24}", s):
        return s
    return ""


def _parse_uploaded_sample_rows(filename: str, content: bytes):
    fname = (filename or "").lower()
    matrix = []

    if fname.endswith(".xlsx") or fname.endswith(".xls"):
        try:
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            ws = wb.active
            for r in ws.iter_rows(values_only=True):
                if r and any(c is not None and str(c).strip() for c in r):
                    matrix.append([str(c or "").strip() for c in r])
            wb.close()
        except Exception:
            pass
    else:
        text = None
        for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "latin1"):
            try:
                text = content.decode(enc)
                break
            except Exception:
                continue
        if text:
            reader = csv.reader(io.StringIO(text))
            matrix = [[str(c or "").strip() for c in r] for r in reader if any((c or "").strip() for c in r)]

    if not matrix:
        return []

    headers = [str(h or "").strip().lower() for h in matrix[0]]
    email_idx = next((i for i, h in enumerate(headers) if h in ("email", "e-mail", "mail", "邮箱", "郵箱", "邮件", "邮箱地址")), None)
    dom_idx = next((i for i, h in enumerate(headers) if h in ("domain", "域名", "website", "url", "网址", "網址", "check_domain")), None)
    comp_idx = next((i for i, h in enumerate(headers) if h in ("company", "company_name", "company name", "org", "organization", "公司", "公司名", "公司名称", "公司名稱", "企业名称", "企業名稱")), None)
    name_idx = next((i for i, h in enumerate(headers) if h in ("full_name", "name", "fullname", "contact_name", "姓名", "全名", "高管姓名")), None)

    has_header = any(idx is not None for idx in (email_idx, dom_idx, comp_idx, name_idx))
    start_idx = 1 if has_header else 0

    rows = []
    for cells in matrix[start_idx:]:
        em = cells[email_idx].strip().lower() if (email_idx is not None and email_idx < len(cells)) else ""
        nm = cells[name_idx].strip() if (name_idx is not None and name_idx < len(cells)) else ""
        dom = _extract_clean_domain_token(cells[dom_idx]) if (dom_idx is not None and dom_idx < len(cells)) else ""
        c_name = _norm_company_name(cells[comp_idx]) if (comp_idx is not None and comp_idx < len(cells)) else None

        if not has_header:
            for c in cells:
                if "@" in c and not em:
                    em = c.strip().lower()
                elif not dom and _extract_clean_domain_token(c):
                    dom = _extract_clean_domain_token(c)
                elif c and not nm and not c_name:
                    c_name = _norm_company_name(c)

        if not dom and "@" in em:
            dom = em.split("@", 1)[1].strip().lower()

        if em or dom or c_name:
            rows.append({
                "full_name": nm,
                "email": em if "@" in em else "",
                "domain": dom,
                "company_name": c_name,
            })

    return rows


def _parse_name_parts(full_name: str):
    if not full_name:
        return None
    clean = re.sub(r"\([^)]*\)", " ", str(full_name)).strip()
    tokens = [re.sub(r"[^a-z0-9]", "", p.lower()) for p in clean.split()]
    tokens = [t for t in tokens if t]
    if len(tokens) >= 2:
        first, last = tokens[0], tokens[-1]
        return {"first": first, "last": last, "f": first[0], "l": last[0]}
    if len(tokens) == 1:
        first = tokens[0]
        return {"first": first, "last": "", "f": first[0], "l": ""}
    return None


def _normalize_pattern_token(pat: str) -> str:
    s = (pat or "").strip().lower()
    alias = {
        "first.last": "{first}.{last}",
        "last.first": "{last}.{first}",
        "f.last": "{f}.{last}",
        "last.f": "{last}.{f}",
        "first.l": "{first}.{l}",
        "first_last": "{first}_{last}",
        "last_first": "{last}_{first}",
        "f_last": "{f}_{last}",
        "first-last": "{first}-{last}",
        "f-last": "{f}-{last}",
        "firstlast": "{first}{last}",
        "lastfirst": "{last}{first}",
        "flast": "{f}{last}",
        "firstl": "{first}{l}",
        "lastf": "{last}{f}",
        "first": "{first}",
        "last": "{last}",
    }
    return alias.get(s, s)


def _load_global_patterns(cur) -> list:
    now_ts = time.time()
    if _GLOBAL_PATTERNS_CACHE["patterns"] and (now_ts - _GLOBAL_PATTERNS_CACHE["ts"] < 300):
        return _GLOBAL_PATTERNS_CACHE["patterns"]
    try:
        cur.execute(
            """
            SELECT pattern
            FROM public.domain_patterns
            WHERE domain IS NULL OR lower(trim(domain)) = 'null'
            ORDER BY COALESCE(confidence, 0) DESC
            LIMIT 1
            """
        )
        row = cur.fetchone()
        raw = (row[0] if row else "") or ""
        pats = [_normalize_pattern_token(p) for p in re.split(r"[\r\n,]+", raw) if p.strip()]
        pats = [p for p in pats if p]
        if pats:
            pats.sort(
                key=lambda x: (
                    x.count("{") == 1 and ("." not in x and "_" not in x and "-" not in x),
                    -len(x),
                )
            )
            _GLOBAL_PATTERNS_CACHE["ts"] = now_ts
            _GLOBAL_PATTERNS_CACHE["patterns"] = pats
            return pats
    except Exception:
        pass
    return list(_FALLBACK_GLOBAL_PATTERNS)


def _infer_sample_pattern(email: str, full_name: str = "", global_patterns=None) -> str:
    local = (email or "").split("@", 1)[0].strip().lower()
    if not local:
        return "{first}.{last}"

    parts = _parse_name_parts(full_name)
    templates = global_patterns or _FALLBACK_GLOBAL_PATTERNS

    if parts:
        for tpl in templates:
            if "{last}" in tpl and not parts["last"]:
                continue
            if "{l}" in tpl and not parts["l"]:
                continue
            try:
                candidate = tpl.format(
                    first=parts["first"],
                    last=parts["last"],
                    f=parts["f"],
                    l=parts["l"],
                )
            except Exception:
                continue
            if candidate and candidate == local:
                return tpl

    if re.match(r"^[a-z0-9]+\.[a-z0-9]+$", local):
        return "{f}.{last}" if len(local.split(".")[0]) == 1 else "{first}.{last}"
    if re.match(r"^[a-z0-9]+_[a-z0-9]+$", local):
        return "{f}_{last}" if len(local.split("_")[0]) == 1 else "{first}_{last}"
    if re.match(r"^[a-z0-9]+-[a-z0-9]+$", local):
        return "{f}-{last}" if len(local.split("-")[0]) == 1 else "{first}-{last}"
    return "{first}{last}"


def _merge_pattern_csv(existing_pattern: Optional[str], new_patterns, max_items: int = 8) -> str:
    if isinstance(new_patterns, str):
        new_list = [new_patterns]
    else:
        new_list = list(new_patterns or [])

    merged = []
    seen = set()
    for raw in (*new_list, existing_pattern):
        if not raw:
            continue
        for tok in re.split(r"[\r\n,;\s]+", str(raw).strip().lower()):
            norm = _normalize_pattern_token(tok)
            if norm and norm not in seen:
                seen.add(norm)
                merged.append(norm)
    return ",".join(merged[:max_items]) if merged else "{first}.{last}"


def _parse_sample_emails_json(raw_samples) -> list:
    if isinstance(raw_samples, list):
        sample_list = [str(s).strip().lower() for s in raw_samples if str(s).strip()]
    elif isinstance(raw_samples, str) and raw_samples.strip():
        try:
            parsed = json.loads(raw_samples)
            sample_list = (
                [str(s).strip().lower() for s in parsed if str(s).strip()]
                if isinstance(parsed, list)
                else [raw_samples.strip().lower()]
            )
        except Exception:
            sample_list = [s.strip().lower() for s in raw_samples.split(",") if s.strip()]
    else:
        sample_list = []
    return list(dict.fromkeys(sample_list))


def _infer_patterns_from_samples(
    sample_emails: list,
    current_email: str = "",
    current_name: str = "",
    global_patterns=None,
    max_samples: int = 50,
) -> list:
    """对当前已有样例邮箱（及本次输入邮箱）统一做一次命名格式反推。"""
    inferred = []
    seen = set()

    cur_em = (current_email or "").strip().lower()
    if cur_em and "@" in cur_em:
        p = _infer_sample_pattern(cur_em, current_name, global_patterns=global_patterns)
        if p and p not in seen:
            seen.add(p)
            inferred.append(p)

    for em in (sample_emails or [])[:max_samples]:
        em_norm = str(em or "").strip().lower()
        if not em_norm or "@" not in em_norm:
            continue
        nm = current_name if em_norm == cur_em else ""
        p = _infer_sample_pattern(em_norm, nm, global_patterns=global_patterns)
        if p and p not in seen:
            seen.add(p)
            inferred.append(p)

    return inferred


def register_mode3_routes(app):
    router = APIRouter(tags=["mode3_samples"])

    @router.post("/api/admin/import-safe-samples")
    async def api_admin_import_safe_samples(
        db_password: str = Form(""),
        raw_text: str = Form(""),
        file: UploadFile = File(None),
    ):
        pwd = (db_password or "").strip()
        if not pwd:
            raise HTTPException(status_code=403, detail="请输入数据库管理员密码")

        conn, expected_pwd, env_vars, pg = _get_pg_conn_and_expected_pwd()
        try:
            _verify_db_admin_password(pwd, expected_pwd, env_vars, pg)

            raw_records = []
            if raw_text and raw_text.strip():
                for line in raw_text.strip().splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    parts = [p.strip() for p in re.split(r"[,\t;|]+", line) if p.strip()]
                    em, nm, comp = "", "", None
                    extras = []
                    for p in parts:
                        if "@" in p and not em:
                            em = p.lower()
                        else:
                            extras.append(p)
                    if extras:
                        nm = extras[0]
                        if len(extras) >= 2:
                            comp = _norm_company_name(" ".join(extras[1:]))
                    if "@" in em:
                        raw_records.append((nm, em, comp))

            if file is not None and file.filename:
                content = await file.read()
                if content:
                    for item in _parse_uploaded_sample_rows(file.filename, content):
                        raw_records.append((
                            item.get("full_name", ""),
                            item.get("email", ""),
                            _norm_company_name(item.get("company_name")),
                        ))

            dedup = {}
            for rec in raw_records:
                nm, em = rec[0], rec[1]
                comp = _norm_company_name(rec[2]) if len(rec) > 2 else None
                em = (em or "").strip().lower()
                if re.match(r"^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}$", em):
                    if em not in dedup:
                        dedup[em] = {"name": nm, "company_name": comp}
                    else:
                        if nm and not dedup[em]["name"]:
                            dedup[em]["name"] = nm
                        if comp:
                            dedup[em]["company_name"] = _merge_company_names_semicolon(dedup[em]["company_name"], comp)

            if not dedup:
                raise HTTPException(status_code=400, detail="未检测到有效的邮箱地址，请检查输入格式")

            cur = conn.cursor()
            global_patterns = _load_global_patterns(cur)
            now = datetime.now(timezone.utc)
            details = []
            total_boosted_cache_rows = 0
            patterns_updated = 0
            patterns_created = 0

            for em, meta in dedup.items():
                nm = meta.get("name", "")
                comp_name = _norm_company_name(meta.get("company_name"))
                dom = em.split("@", 1)[1].strip().lower()

                cur.execute(
                    """
                    SELECT email, COALESCE(validity_score, 0)
                    FROM public.email_verification_cache
                    WHERE lower(trim(split_part(email, '@', 2))) = %s
                      AND lower(trim(email)) <> %s
                    """,
                    (dom, em),
                )
                before_scores = {r[0]: float(r[1]) for r in cur.fetchall()}

                cur.execute(
                    """
                    INSERT INTO public.email_verification_cache
                        (email, verify_status, is_catch_all, mx_records, updated_at, validity_score)
                    VALUES (%s, 'safe', FALSE, 'admin_verified_safe', %s, 5.0)
                    ON CONFLICT (email) DO UPDATE
                    SET verify_status = 'safe',
                        is_catch_all = FALSE,
                        mx_records = 'admin_verified_safe',
                        validity_score = COALESCE(public.email_verification_cache.validity_score, 5.0),
                        updated_at = EXCLUDED.updated_at
                    """,
                    (em, now),
                )

                cur.execute(
                    """
                    SELECT pattern, sample_count, sample_emails, company_name, COALESCE(confidence, 0.80)
                    FROM public.domain_patterns
                    WHERE lower(trim(domain)) = %s
                    LIMIT 1
                    """,
                    (dom,),
                )
                dp_row = cur.fetchone()
                if dp_row:
                    old_pattern = dp_row[0]
                    old_cnt = int(dp_row[1] or 0)
                    dedup_samples = _parse_sample_emails_json(dp_row[2])
                    existing_comp = dp_row[3]
                    old_conf = float(dp_row[4] or 0.80)

                    was_existing_sample = em in dedup_samples
                    if not was_existing_sample:
                        dedup_samples.append(em)
                        new_cnt = max(old_cnt + 1, len(dedup_samples))
                    else:
                        new_cnt = max(old_cnt, len(dedup_samples), 1)

                    inferred_list = _infer_patterns_from_samples(
                        dedup_samples,
                        current_email=em,
                        current_name=nm,
                        global_patterns=global_patterns,
                    )
                    merged_pattern = _merge_pattern_csv(old_pattern, inferred_list)
                    new_conf = round(max(old_conf, min(0.99, 0.90 + new_cnt * 0.02)), 2)
                    merged_comp = _merge_company_names_semicolon(existing_comp, comp_name)

                    cur.execute(
                        """
                        UPDATE public.domain_patterns
                        SET pattern = %s,
                            sample_count = %s,
                            confidence = %s,
                            sample_emails = %s::jsonb,
                            company_name = COALESCE(%s, company_name),
                            updated_at = %s
                        WHERE lower(trim(domain)) = %s
                        """,
                        (
                            merged_pattern,
                            new_cnt,
                            new_conf,
                            json.dumps(dedup_samples[:50], ensure_ascii=False),
                            merged_comp,
                            now,
                            dom,
                        ),
                    )
                    patterns_updated += 1
                    action_label = (
                        "域名已存在，已对已有样例重新解析并合并命名格式"
                        if was_existing_sample
                        else "域名已存在，已追加样例并对已有样例重新解析合并命名格式"
                    )
                    final_pat = merged_pattern
                else:
                    pat = _infer_sample_pattern(em, nm, global_patterns=global_patterns)
                    action_label = "新建域名记录并写入命名格式与样例邮箱"
                    patterns_created += 1
                    final_pat = pat
                    cur.execute(
                        """
                        INSERT INTO public.domain_patterns
                            (domain, pattern, sample_count, confidence, domain_status, sample_emails, company_name, updated_at)
                        VALUES (%s, %s, 1, 0.92, 'verified_sample', %s::jsonb, %s, %s)
                        ON CONFLICT (domain) DO UPDATE
                        SET pattern = %s,
                            sample_emails = CASE
                                WHEN NOT (COALESCE(public.domain_patterns.sample_emails, '[]'::jsonb) @> to_jsonb(EXCLUDED.sample_emails->>0))
                                THEN COALESCE(public.domain_patterns.sample_emails, '[]'::jsonb) || jsonb_build_array(EXCLUDED.sample_emails->>0)
                                ELSE COALESCE(public.domain_patterns.sample_emails, '[]'::jsonb)
                            END,
                            sample_count = GREATEST(COALESCE(public.domain_patterns.sample_count, 0), 1),
                            company_name = COALESCE(NULLIF(TRIM(EXCLUDED.company_name), ''), public.domain_patterns.company_name),
                            updated_at = EXCLUDED.updated_at
                        """,
                        (dom, pat, json.dumps([em], ensure_ascii=False), comp_name, now, pat),
                    )

                cur.execute(
                    """
                    SELECT email, COALESCE(validity_score, 0)
                    FROM public.email_verification_cache
                    WHERE lower(trim(split_part(email, '@', 2))) = %s
                      AND lower(trim(email)) <> %s
                    """,
                    (dom, em),
                )
                boosted_cnt = sum(1 for r_em, r_sc in cur.fetchall() if float(r_sc) > before_scores.get(r_em, 0))
                total_boosted_cache_rows += boosted_cnt

                details.append({
                    "email": str(em or ""),
                    "full_name": str(nm or "-"),
                    "domain": str(dom or ""),
                    "pattern": str(final_pat or "{first}.{last}"),
                    "pattern_action": str(action_label or ""),
                    "boosted_count": int(boosted_cnt or 0),
                })

            conn.commit()
            cur.close()
            return {
                "ok": True,
                "imported_count": len(details),
                "patterns_updated": patterns_updated,
                "patterns_created": patterns_created,
                "boosted_cache_rows": total_boosted_cache_rows,
                "details": details,
            }
        finally:
            conn.close()

    @router.post("/api/admin/import-historical-patterns")
    async def api_admin_import_historical_patterns(
        raw_text: str = Form(default=""),
        db_password: str = Form(default=""),
        admin_account: str = Form(default=""),
        file: Optional[UploadFile] = File(default=None),
    ):
        try:
            conn, expected_pwd, env_vars, pg = _get_pg_conn_and_expected_pwd()
            try:
                _verify_db_admin_password(db_password, expected_pwd, env_vars, pg)
            finally:
                conn.close()

            records = []
            if raw_text and raw_text.strip():
                for line in raw_text.splitlines():
                    s = line.strip()
                    if not s:
                        continue
                    em_m = re.search(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", s)
                    if em_m:
                        em = em_m.group(0).lower()
                        rest = s.replace(em_m.group(0), "").strip(" ,;\t|")
                        parts = [p.strip(" ,;\t|") for p in re.split(r"[,\t;|]+", rest) if p.strip(" ,;\t|")]
                        name = parts[0] if parts else ""
                        comp = _norm_company_name(" ".join(parts[1:])) if len(parts) >= 2 else None
                        records.append({"email": em, "full_name": name, "domain": em.split("@", 1)[1], "company_name": comp})
                    else:
                        dom_m = re.search(r"\b[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b", s)
                        if dom_m:
                            dom_val = dom_m.group(0).lower()
                            rest_dom = re.sub(re.escape(dom_m.group(0)), "", s, count=1).strip(" ,;\t|")
                            comp_dom = _norm_company_name(rest_dom)
                            records.append({"email": "", "full_name": "", "domain": dom_val, "company_name": comp_dom})

            if file is not None and getattr(file, "filename", None):
                content_bytes = await file.read()
                if content_bytes:
                    for item in _parse_uploaded_sample_rows(file.filename, content_bytes):
                        em_v = (item.get("email") or "").strip().lower()
                        dom_v = _extract_clean_domain_token(item.get("domain") or "") or (
                            em_v.split("@", 1)[1].strip().lower() if "@" in em_v else ""
                        )
                        records.append({
                            "email": em_v,
                            "full_name": (item.get("full_name") or "").strip(),
                            "domain": dom_v,
                            "company_name": _norm_company_name(item.get("company_name")),
                        })

            if not records:
                raise HTTPException(status_code=400, detail="未解析到有效邮箱或域名记录")

            dedup = []
            seen_idx = {}
            for rec in records:
                em = (rec.get("email") or "").strip().lower()
                name = (rec.get("full_name") or "").strip()
                dom = (rec.get("domain") or "").strip().lower()
                comp = _norm_company_name(rec.get("company_name"))
                if not dom and "@" in em:
                    dom = em.split("@", 1)[1].strip().lower()
                if not dom or "." not in dom:
                    continue
                key = (dom, em, name.lower())
                if key in seen_idx:
                    if comp:
                        dedup[seen_idx[key]]["company_name"] = _merge_company_names_semicolon(
                            dedup[seen_idx[key]]["company_name"], comp
                        )
                    continue
                seen_idx[key] = len(dedup)
                dedup.append({"email": em, "full_name": name, "domain": dom, "company_name": comp})

            if not dedup:
                raise HTTPException(status_code=400, detail="没有可处理的合法域名/邮箱")

            now = datetime.now(timezone.utc)
            domains_recorded = set()
            patterns_created = 0
            patterns_updated = 0
            patterns_skipped = 0
            details = []

            conn, _, _, _ = _get_pg_conn_and_expected_pwd()
            cur = conn.cursor()
            global_patterns = _load_global_patterns(cur)
            try:
                for item in dedup:
                    dom = item["domain"]
                    em = item["email"]
                    full_name = item["full_name"]
                    comp_name = _norm_company_name(item.get("company_name"))
                    domains_recorded.add(dom)

                    has_email = bool(em and "@" in em)

                    cur.execute(
                        "SELECT pattern, sample_emails, sample_count, company_name FROM public.domain_patterns WHERE lower(trim(domain)) = %s",
                        (dom,),
                    )
                    existing_row = cur.fetchone()

                    if existing_row:
                        old_pattern = existing_row[0]
                        parsed_samples = _parse_sample_emails_json(existing_row[1])
                        old_cnt = int(existing_row[2] or 0)
                        existing_comp = existing_row[3]
                        merged_comp = _merge_company_names_semicolon(existing_comp, comp_name)

                        if has_email:
                            if em not in parsed_samples:
                                parsed_samples.append(em)
                            inferred_list = _infer_patterns_from_samples(
                                parsed_samples,
                                current_email=em,
                                current_name=full_name,
                                global_patterns=global_patterns,
                            )
                            merged_pattern = _merge_pattern_csv(old_pattern, inferred_list)
                            new_cnt = max(old_cnt, len(parsed_samples))
                            cur.execute(
                                """
                                UPDATE public.domain_patterns
                                SET pattern = %s,
                                    sample_emails = %s::jsonb,
                                    sample_count = %s,
                                    company_name = COALESCE(%s, company_name),
                                    updated_at = %s
                                WHERE lower(trim(domain)) = %s
                                """,
                                (
                                    merged_pattern,
                                    json.dumps(parsed_samples[:50], ensure_ascii=False),
                                    new_cnt,
                                    merged_comp,
                                    now,
                                    dom,
                                ),
                            )
                            patterns_updated += 1
                            details.append({
                                "domain": dom,
                                "pattern": merged_pattern,
                                "email": em,
                                "company_name": merged_comp,
                                "action": "reanalyzed_samples_and_merged_pattern",
                            })
                        elif merged_comp:
                            cur.execute(
                                "UPDATE public.domain_patterns SET company_name = %s, updated_at = %s WHERE lower(trim(domain)) = %s",
                                (merged_comp, now, dom),
                            )
                            patterns_updated += 1
                            details.append({
                                "domain": dom,
                                "email": em,
                                "company_name": merged_comp,
                                "action": "updated_company_name",
                            })
                        else:
                            patterns_skipped += 1
                            details.append({
                                "domain": dom,
                                "email": em,
                                "action": "skipped_empty_email",
                            })
                    else:
                        init_samples = [em] if has_email else []
                        pat = _infer_sample_pattern(em, full_name, global_patterns=global_patterns) if has_email else "{first}.{last}"
                        init_conf = min(0.9, round(0.5 + 0.05 * len(set(init_samples)), 2))
                        cur.execute(
                            """
                            INSERT INTO public.domain_patterns
                                (domain, pattern, sample_count, confidence, domain_status, sample_emails, company_name, updated_at)
                            VALUES (%s, %s, 0, %s, 'historical_pattern_only', %s::jsonb, %s, %s)
                            ON CONFLICT (domain) DO NOTHING
                            """,
                            (dom, pat, init_conf, json.dumps(init_samples, ensure_ascii=False), comp_name, now),
                        )
                        patterns_created += 1
                        details.append({
                            "domain": dom,
                            "pattern": pat,
                            "email": em,
                            "company_name": comp_name,
                            "action": "created",
                        })

                conn.commit()
            finally:
                cur.close()
                conn.close()

            return {
                "ok": True,
                "mode": "historical_pattern_only",
                "processed_count": len(dedup),
                "domains_count": len(domains_recorded),
                "patterns_created": patterns_created,
                "patterns_updated": patterns_updated,
                "patterns_skipped": patterns_skipped,
                "cache_safe_written": 0,
                "cache_boosted_count": 0,
                "details": details[:100],
            }
        except HTTPException:
            raise
        except Exception as e:
            traceback.print_exc()
            raise HTTPException(status_code=500, detail=f"历史导入异常: {e}")

    app.include_router(router)
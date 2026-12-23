import asyncio
import csv
import io
import json
import os
import random
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
import psycopg
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from email_finder import (
    db_get_domain_pattern,
    db_learn_from_safe_email,
    db_mark_domain_circuit_break,
    find_and_verify_contact,
    generate_ranked_candidates,
    normalize_domain,
)

# ================= 核心配置 =================
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://postgres:postgres@127.0.0.1:5432/email_cache",
)
REACHER_URL = os.getenv("REACHER_URL", "http://127.0.0.1:8080/v0/check_email")
ACCESS_TOKEN = os.getenv("ACCESS_TOKEN", "")       # 团队访问口令（留空则免密）
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")  # 高级覆写/强制重测管理密码（留空则禁止相关操作）
BJ_TZ = timezone(timedelta(hours=8))
CACHE_TTL_DAYS = 365
DAILY_PROBE_LIMIT = 2000
AVG_PROBE_SECONDS = 2.4

UPLOAD_DIR = "/opt/email-verifier/uploads"
RESULT_DIR = "/opt/email-verifier/results"
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(RESULT_DIR, exist_ok=True)

# 聚合平台/免费邮箱域名过滤（与原有 batch_verify.py 保持一致）
AGGREGATOR_DOMAINS = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "aol.com",
    "icloud.com", "me.com", "mac.com", "live.com", "msn.com",
    "qq.com", "163.com", "126.com", "sina.com", "sohu.com", "foxmail.com",
    "yandex.ru", "yandex.com", "mail.ru", "protonmail.com", "proton.me",
    "zoho.com", "gmx.com", "gmx.net", "web.de", "mail.com",
    "linkedin.com", "facebook.com", "twitter.com", "x.com", "instagram.com",
    "youtube.com", "tiktok.com", "amazon.com", "ebay.com", "alibaba.com",
    "made-in-china.com", "globalsources.com", "indiamart.com", "europages.com",
    "kompass.com", "yellowpages.com", "yelp.com", "trustpilot.com",
    "dnb.com", "zoominfo.com", "apollo.io", "crunchbase.com", "bloomberg.com",
    "wix.com", "wixsite.com", "wordpress.com", "blogspot.com", "shopify.com",
    "weebly.com", "squarespace.com", "godaddy.com", "1688.com", "taobao.com",
}

EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$")

app = FastAPI(title="LeadPulse AI - 企业邮箱智能核验与缓存中枢")
app.mount("/static", StaticFiles(directory="/opt/email-verifier/static"), name="static")

task_queue: asyncio.Queue = asyncio.Queue()
current_running_task_id: Optional[str] = None


# ================= 工具函数 =================
def check_auth(token: Optional[str]):
    if ACCESS_TOKEN and (token or "").strip() != ACCESS_TOKEN:
        raise HTTPException(status_code=401, detail="访问口令无效或已过期，请重新验证")


def parse_bool(val: Any) -> bool:
    return str(val).strip().lower() in ("true", "1", "yes", "t")


def _read_xlsx_bytes(raw_bytes: bytes) -> Tuple[List[str], List[Dict[str, str]]]:
    """零外部依赖解析误存为 .csv 后缀的真实 .xlsx 文件"""
    import zipfile
    import xml.etree.ElementTree as ET
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        shared = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            for si in root.findall("s:si", ns):
                texts = [t.text or "" for t in si.findall(".//s:t", ns)]
                shared.append("".join(texts))
        sheet_files = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        if not sheet_files:
            raise ValueError("Excel 文件中未找到有效工作表")
        sroot = ET.fromstring(zf.read(sheet_files[0]))
        ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        grid: List[List[str]] = []
        for row_el in sroot.findall(".//s:sheetData/s:row", ns):
            row_vals: Dict[int, str] = {}
            max_idx = -1
            for c_el in row_el.findall("s:c", ns):
                ref = c_el.attrib.get("r", "")
                col_letters = "".join(ch for ch in ref if ch.isalpha())
                col_idx = 0
                for ch in col_letters:
                    col_idx = col_idx * 26 + (ord(ch.upper()) - ord("A") + 1)
                col_idx = max(0, col_idx - 1)
                max_idx = max(max_idx, col_idx)
                t_type = c_el.attrib.get("t", "")
                v_el = c_el.find("s:v", ns)
                val = ""
                if t_type == "inlineStr":
                    val = "".join(t.text or "" for t in c_el.findall(".//s:t", ns))
                elif v_el is not None and v_el.text is not None:
                    if t_type == "s" and v_el.text.isdigit() and int(v_el.text) < len(shared):
                        val = shared[int(v_el.text)]
                    else:
                        val = v_el.text
                row_vals[col_idx] = val.strip()
            if max_idx >= 0:
                grid.append([row_vals.get(i, "") for i in range(max_idx + 1)])
        if len(grid) < 2:
            return [], []
        fieldnames = [h.strip() for h in grid[0]]
        rows = []
        for r in grid[1:]:
            d = {fieldnames[i]: (r[i] if i < len(r) else "") for i in range(len(fieldnames)) if fieldnames[i]}
            if any(v.strip() != "" for v in d.values()):
                rows.append(d)
        return [f for f in fieldnames if f], rows


def read_csv_bytes(raw_bytes: bytes) -> Tuple[List[str], List[Dict[str, str]]]:
    # 自动兼容误改后缀的 .xlsx 文件（ZIP魔数 PK\x03\x04）
    if raw_bytes[:4] == b"PK\x03\x04":
        return _read_xlsx_bytes(raw_bytes)
    for enc in ("utf-8-sig", "gb18030", "gbk", "latin1"):
        try:
            text = raw_bytes.decode(enc)
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            reader = csv.DictReader(io.StringIO(text, newline=""))
            fieldnames = list(reader.fieldnames or [])
            rows = [r for r in reader if any(v is not None and str(v).strip() != "" for v in r.values())]
            return fieldnames, rows
        except (UnicodeDecodeError, csv.Error):
            continue
    raise ValueError("无法识别文件格式，请确认上传的是标准 CSV 或 Excel 表格。")


def extract_row_name_and_domain(row: Dict[str, str]) -> Tuple[str, str]:
    """从 CRM 行中提取联系人全名与纯企业域名"""
    full_name = ""
    for col in ("full_name", "Full Name", "FULL_NAME", "name", "Name", "contact_name", "Contact Name"):
        if row.get(col) and str(row.get(col)).strip():
            full_name = str(row.get(col)).strip()
            break
    if not full_name:
        fn = (row.get("first_name") or row.get("First Name") or "").strip()
        ln = (row.get("last_name") or row.get("Last Name") or "").strip()
        if fn or ln:
            full_name = f"{fn} {ln}".strip()

    raw_dom = ""
    for col in ("domain", "Domain", "company_domain", "Company Domain", "website", "Website", "url", "URL"):
        val = (row.get(col) or "").strip()
        if val and "@" not in val:
            raw_dom = val
            break
    if not raw_dom:
        # 若 domain 列里放的是邮箱，提取其域名部分
        for col in ("domain", "Domain", "email", "Email"):
            val = (row.get(col) or "").strip()
            if "@" in val:
                raw_dom = val.split("@", 1)[1]
                break

    return full_name, normalize_domain(raw_dom)


def extract_candidates(row: Dict[str, str]) -> Tuple[List[str], bool]:
    """
    双模候选提取器：
    1. 提取现有明确邮箱；
    2. 若行内包含全名 + 非聚合企业域名（且尚未有确定邮箱，或需要二次挽救），
       自动结合私域 domain_patterns 规则库生成候选邮箱序列。
    """
    raw_val = ""
    for col in ("email", "Email", "domain", "Domain", "verified_email"):
        if row.get(col) and str(row.get(col)).strip():
            raw_val = str(row.get(col)).strip()
            break

    valid_emails: List[str] = []
    has_aggregator = False

    if raw_val:
        parts = [p.strip().lower() for p in re.split(r"[;,；，\s]+", raw_val) if p.strip()]
        for item in parts:
            if "@" not in item:
                dom = normalize_domain(item)
                if dom in AGGREGATOR_DOMAINS:
                    has_aggregator = True
                continue
            if EMAIL_REGEX.match(item):
                dom = item.split("@", 1)[1]
                if dom in AGGREGATOR_DOMAINS:
                    has_aggregator = True
                    continue
                if item not in valid_emails:
                    valid_emails.append(item)

    # 检查是否触发 CRM 全名 + 域名智能补全（当无现有邮箱，或有全名+域名可作补充候选时）
    full_name, clean_dom = extract_row_name_and_domain(row)
    if clean_dom:
        if clean_dom in AGGREGATOR_DOMAINS:
            has_aggregator = True
        elif full_name and "." in clean_dom:
            dom_rule = db_get_domain_pattern(DATABASE_URL, clean_dom)
            known_pat = None
            if dom_rule and dom_rule["domain_status"] == "normal" and float(dom_rule.get("confidence") or 0.0) >= 0.7:
                known_pat = dom_rule["pattern"]
            gen_cands = generate_ranked_candidates(full_name, clean_dom, known_pattern=known_pat)
            # 若该域名已历史触发 catch_all / outlook_protected 熔断，仅保留 Top 1 默认格式
            if dom_rule and dom_rule["domain_status"] in ("catch_all_risky", "outlook_protected"):
                gen_cands = gen_cands[:1]
            for gen_em, _ in gen_cands:
                if gen_em not in valid_emails:
                    valid_emails.append(gen_em)

    return valid_emails, has_aggregator


# ================= 数据库读写逻辑 =================
def db_get_cache_map(emails: List[str]) -> Dict[str, Dict[str, Any]]:
    if not emails:
        return {}
    cutoff = datetime.now(BJ_TZ) - timedelta(days=CACHE_TTL_DAYS)
    result = {}
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT email, verify_status, is_catch_all, mx_records, updated_at
                FROM email_verification_cache
                WHERE email = ANY(%s) AND updated_at >= %s
                """,
                (list(set(emails)), cutoff),
            )
            for row in cur.fetchall():
                result[row[0]] = {
                    "email": row[0],
                    "verify_status": row[1],
                    "is_catch_all": row[2],
                    "mx_records": row[3],
                    "updated_at": row[4],
                }
    return result


def db_upsert_cache(email: str, verify_status: str, is_catch_all: bool, mx_records: str):
    clean_email = (email or "").lower().strip()
    if not clean_email or len(clean_email) > 255 or "@" not in clean_email:
        print(f"[db_upsert_cache] skip invalid/too-long email len={len(clean_email)}: {clean_email[:80]!r}", flush=True)
        return
    now = datetime.now(BJ_TZ)
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO email_verification_cache (email, verify_status, is_catch_all, mx_records, updated_at)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (email) DO UPDATE SET
                    verify_status = EXCLUDED.verify_status,
                    is_catch_all = EXCLUDED.is_catch_all,
                    mx_records = EXCLUDED.mx_records,
                    updated_at = EXCLUDED.updated_at
                """,
                (clean_email, verify_status, is_catch_all, mx_records, now),
            )
        conn.commit()


def db_touch_updated_at(email: str):
    """当遇到 outlook_protected 且全行试探后仍维持该结论时，刷新最新更新时间"""
    now = datetime.now(BJ_TZ)
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE email_verification_cache SET updated_at = %s WHERE email = %s",
                (now, email.lower().strip()),
            )
        conn.commit()


def db_create_task(
    task_id: str,
    filename: str,
    status: str,
    total_rows: int,
    processed_rows: int,
    pending_probe_rows: int,
    cache_hit_rows: int,
    stats: Dict[str, int],
    out_fields: List[str],
    result_csv_path: str,
    finished: bool = False,
):
    now = datetime.now(BJ_TZ)
    finished_at = now if finished else None
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO batch_tasks (
                    task_id, filename, status, total_rows, processed_rows,
                    pending_probe_rows, cache_hit_rows, stats_json, out_fields,
                    result_csv_path, created_at, finished_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s)
                """,
                (
                    task_id,
                    filename,
                    status,
                    total_rows,
                    processed_rows,
                    pending_probe_rows,
                    cache_hit_rows,
                    json.dumps(stats),
                    json.dumps(out_fields),
                    result_csv_path,
                    now,
                    finished_at,
                ),
            )
        conn.commit()


def db_update_task(
    task_id: str,
    status: Optional[str] = None,
    processed_rows: Optional[int] = None,
    pending_probe_rows: Optional[int] = None,
    cache_hit_rows: Optional[int] = None,
    stats: Optional[Dict[str, int]] = None,
    result_csv_path: Optional[str] = None,
    finished: bool = False,
):
    sets = []
    vals: List[Any] = []
    if status is not None:
        sets.append("status = %s")
        vals.append(status)
    if processed_rows is not None:
        sets.append("processed_rows = %s")
        vals.append(processed_rows)
    if pending_probe_rows is not None:
        sets.append("pending_probe_rows = %s")
        vals.append(pending_probe_rows)
    if cache_hit_rows is not None:
        sets.append("cache_hit_rows = %s")
        vals.append(cache_hit_rows)
    if stats is not None:
        sets.append("stats_json = %s::jsonb")
        vals.append(json.dumps(stats))
    if result_csv_path is not None:
        sets.append("result_csv_path = %s")
        vals.append(result_csv_path)
    if finished:
        sets.append("finished_at = %s")
        vals.append(datetime.now(BJ_TZ))

    if not sets:
        return
    vals.append(task_id)
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(f"UPDATE batch_tasks SET {', '.join(sets)} WHERE task_id = %s", vals)
        conn.commit()


# ================= Reacher 实时探测逻辑 =================
async def probe_single_email(client: httpx.AsyncClient, email: str) -> Dict[str, Any]:
    """
    调用本机 Reacher (127.0.0.1:8080) 执行单邮箱探测，
    并映射为标准状态：safe / catch_all_risky / outlook_protected / invalid / error
    """
    try:
        resp = await client.post(
            REACHER_URL,
            json={"to_email": email},
            timeout=35.0,
        )
        if resp.status_code != 200:
            return {"status": f"error_http_{resp.status_code}", "is_catch_all": False, "mx": ""}

        data = resp.json()
        is_reachable = (data.get("is_reachable") or "").lower()
        smtp_info = data.get("smtp") or {}
        mx_info = data.get("mx") or {}
        misc_info = data.get("misc") or {}

        is_catch_all = bool(smtp_info.get("is_catch_all", False))
        mx_records = ";".join(mx_info.get("records") or [])
        mx_lower = mx_records.lower()

        # 识别 Microsoft 365 / Outlook 防探测保护机制
        is_ms_mx = ("outlook.com" in mx_lower) or ("protection.outlook.com" in mx_lower)

        if is_reachable == "safe":
            status = "safe"
        elif is_reachable == "risky":
            if is_catch_all:
                status = "catch_all_risky"
            elif is_ms_mx or misc_info.get("is_b2c") is False:
                status = "outlook_protected" if is_ms_mx else "catch_all_risky"
            else:
                status = "catch_all_risky"
        elif is_reachable == "invalid":
            status = "invalid"
        else:
            # unknown 场景下若是微软 MX 则归类为 outlook_protected
            if is_ms_mx:
                status = "outlook_protected"
            else:
                status = "invalid"

        return {
            "status": status,
            "is_catch_all": is_catch_all,
            "mx": mx_records,
        }
    except Exception as e:
        return {"status": f"error_{type(e).__name__}", "is_catch_all": False, "mx": ""}


def evaluate_row_from_cache(
    candidates: List[str],
    has_aggregator: bool,
    cache_map: Dict[str, Dict[str, Any]],
) -> Tuple[bool, Dict[str, str], Optional[str]]:
    """
    严格遵循缓存读规则评估单行数据：
    返回: (是否已得出最终结论无需实时探测, 输出字段字典, 需刷新时间戳的outlook邮箱)
    """
    if not candidates:
        status = "skip_aggregator_domain" if has_aggregator else "empty"
        return True, {
            "verified_email": "",
            "verify_status": status,
            "is_catch_all": "False",
            "mx_records": "",
            "data_source": "rule_filter",
        }, None

    first_outlook_hit = None
    all_resolved_from_cache = True

    for email in candidates:
        hit = cache_map.get(email)
        if not hit:
            all_resolved_from_cache = False
            continue

        st = hit["verify_status"]
        if st in ("safe", "catch_all_risky"):
            # 命中可用邮箱，直接短路采纳
            return True, {
                "verified_email": email,
                "verify_status": st,
                "is_catch_all": str(hit["is_catch_all"]),
                "mx_records": hit["mx_records"],
                "data_source": "cache_hit",
            }, None
        elif st == "invalid":
            # 明确无效，跳过该候选，继续查同行下一个候选
            continue
        elif st == "outlook_protected":
            # 不直接短路，记录首个 outlook_protected，允许继续看后续候选是否能突破
            if first_outlook_hit is None:
                first_outlook_hit = hit

    # 走到这里说明没有命中 safe / catch_all_risky
    if all_resolved_from_cache:
        if first_outlook_hit is not None:
            return True, {
                "verified_email": first_outlook_hit["email"],
                "verify_status": "outlook_protected",
                "is_catch_all": str(first_outlook_hit["is_catch_all"]),
                "mx_records": first_outlook_hit["mx_records"],
                "data_source": "cache_hit",
            }, first_outlook_hit["email"]
        else:
            return True, {
                "verified_email": "",
                "verify_status": "invalid",
                "is_catch_all": "False",
                "mx_records": "",
                "data_source": "cache_hit",
            }, None

    # 仍有候选邮箱未在有效缓存中，需要进入实时探测队列
    return False, {}, None


def write_result_csv(path: str, out_fields: List[str], rows: List[Dict[str, str]]):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=out_fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


# ================= 全局后台队列 Worker =================
async def queue_worker():
    global current_running_task_id
    async with httpx.AsyncClient() as client:
        while True:
            job = await task_queue.get()
            task_id = job["task_id"]
            current_running_task_id = task_id
            try:
                await process_queued_job(client, job)
            except Exception as e:
                print(f"[Task {task_id}] 异常终止: {e}")
                db_update_task(task_id, status="failed", finished=True)
            finally:
                current_running_task_id = None
                task_queue.task_done()



def interleave_pending_indices(
    pending_indices: List[int],
    row_candidates: List[Tuple[List[str], bool]],
) -> List[int]:
    """
    按首候选邮箱域名分桶并随机轮询穿插，避免连续对同一目标域名发起 SMTP 探测。
    仅改变后台探测顺序，最终导出的 CSV 仍严格保持原始行顺序。
    """
    if len(pending_indices) <= 2:
        return pending_indices

    buckets: Dict[str, List[int]] = {}
    for idx in pending_indices:
        cands, _ = row_candidates[idx]
        dom = cands[0].split("@", 1)[1] if cands and "@" in cands[0] else "_unknown"
        buckets.setdefault(dom, []).append(idx)

    # 每个域名桶内部随机打乱，域名桶之间也随机打乱顺序
    dom_keys = list(buckets.keys())
    random.shuffle(dom_keys)
    for k in dom_keys:
        random.shuffle(buckets[k])

    # 按桶长度从大到小轮询抽取，最大化拉相同域名间距
    dom_keys.sort(key=lambda k: len(buckets[k]), reverse=True)
    interleaved: List[int] = []
    while True:
        added = False
        for k in dom_keys:
            if buckets[k]:
                interleaved.append(buckets[k].pop())
                added = True
        if not added:
            break
    return interleaved


async def process_queued_job(client: httpx.AsyncClient, job: Dict[str, Any]):
    task_id = job["task_id"]
    rows: List[Dict[str, str]] = job["rows"]
    out_fields: List[str] = job["out_fields"]
    force_recheck: bool = job["force_recheck"]
    result_path = os.path.join(RESULT_DIR, f"{task_id}.csv")

    total_rows = len(rows)
    processed_rows = 0
    cache_hit_rows = 0
    stats = {"safe": 0, "catch_all_risky": 0, "outlook_protected": 0, "invalid": 0, "other": 0}

    # 预统计待探测总行数
    pending_indices = []
    all_emails = []
    row_candidates: List[Tuple[List[str], bool]] = []

    for idx, r in enumerate(rows):
        cands, is_agg = extract_candidates(r)
        row_candidates.append((cands, is_agg))
        all_emails.extend(cands)

    cache_map = {} if force_recheck else db_get_cache_map(all_emails)

    # 第一遍：先处理所有可直接缓存命中或规则过滤的行
    for idx, r in enumerate(rows):
        cands, is_agg = row_candidates[idx]
        if not force_recheck:
            resolved, res_cols, touch_email = evaluate_row_from_cache(cands, is_agg, cache_map)
            if resolved:
                r.update(res_cols)
                if touch_email:
                    db_touch_updated_at(touch_email)
                st = res_cols["verify_status"]
                if st in stats:
                    stats[st] += 1
                else:
                    stats["other"] += 1
                if res_cols["data_source"] == "cache_hit":
                    cache_hit_rows += 1
                processed_rows += 1
                continue
        else:
            if not cands:
                st = "skip_aggregator_domain" if is_agg else "empty"
                r.update({
                    "verified_email": "",
                    "verify_status": st,
                    "is_catch_all": "False",
                    "mx_records": "",
                    "data_source": "rule_filter",
                })
                stats["other"] += 1
                processed_rows += 1
                continue

        pending_indices.append(idx)

    db_update_task(
        task_id,
        status="running",
        processed_rows=processed_rows,
        pending_probe_rows=len(pending_indices),
        cache_hit_rows=cache_hit_rows,
        stats=stats,
    )

    # 第二遍：按域名轮询打散顺序后，串行探测剩余需要实时验证的行
    pending_indices = interleave_pending_indices(pending_indices, row_candidates)
    for step, idx in enumerate(pending_indices):
        r = rows[idx]
        cands, _ = row_candidates[idx]

        # 实时查询最新缓存（防止前面任务刚刚写入相同邮箱）
        latest_cache = {} if force_recheck else db_get_cache_map(cands)
        first_outlook_res = None
        final_res = None
        tested_domains_outlook = set()

        for email in cands:
            dom = email.split("@", 1)[1]
            if dom in tested_domains_outlook:
                # 同一行同域名已触发 outlook_protected 熔断，跳过同域名其余候选
                continue

            if not force_recheck and email in latest_cache:
                hit = latest_cache[email]
                st = hit["verify_status"]
                if st in ("safe", "catch_all_risky"):
                    final_res = {
                        "verified_email": email,
                        "verify_status": st,
                        "is_catch_all": str(hit["is_catch_all"]),
                        "mx_records": hit["mx_records"],
                        "data_source": "cache_hit",
                    }
                    cache_hit_rows += 1
                    break
                elif st == "invalid":
                    continue
                elif st == "outlook_protected":
                    tested_domains_outlook.add(dom)
                    if first_outlook_res is None:
                        first_outlook_res = {
                            "verified_email": email,
                            "verify_status": "outlook_protected",
                            "is_catch_all": str(hit["is_catch_all"]),
                            "mx_records": hit["mx_records"],
                            "data_source": "cache_hit",
                        }
                    continue

            # 发起实时 Reacher 探测 + 1.5~3.0s 随机护盘延迟
            await asyncio.sleep(random.uniform(1.5, 3.0))
            probe = await probe_single_email(client, email)
            st = probe["status"]

            # 写规则：只要得出明确结论，立即写入/覆盖缓存并刷新 updated_at
            if st in ("safe", "catch_all_risky", "outlook_protected", "invalid"):
                db_upsert_cache(email, st, probe["is_catch_all"], probe["mx"])

            if st == "safe":
                row_name = (r.get("full_name") or r.get("name") or r.get("Full Name") or r.get("Name") or "").strip()
                db_learn_from_safe_email(DATABASE_URL, email, full_name=row_name)

            if st in ("safe", "catch_all_risky"):
                final_res = {
                    "verified_email": email,
                    "verify_status": st,
                    "is_catch_all": str(probe["is_catch_all"]),
                    "mx_records": probe["mx"],
                    "data_source": "live_probe",
                }
                break
            elif st == "catch_all_risky":
                db_mark_domain_circuit_break(DATABASE_URL, dom, "catch_all_risky")
            elif st == "outlook_protected":
                db_mark_domain_circuit_break(DATABASE_URL, dom, "outlook_protected")
                tested_domains_outlook.add(dom)
                if first_outlook_res is None:
                    first_outlook_res = {
                        "verified_email": email,
                        "verify_status": "outlook_protected",
                        "is_catch_all": str(probe["is_catch_all"]),
                        "mx_records": probe["mx"],
                        "data_source": "live_probe",
                    }
            elif st == "invalid":
                continue

        if final_res is None:
            if first_outlook_res is not None:
                final_res = first_outlook_res
                db_touch_updated_at(first_outlook_res["verified_email"])
                if first_outlook_res["data_source"] == "cache_hit":
                    cache_hit_rows += 1
            else:
                final_res = {
                    "verified_email": "",
                    "verify_status": "invalid",
                    "is_catch_all": "False",
                    "mx_records": "",
                    "data_source": "live_probe",
                }

        r.update(final_res)
        st_final = final_res["verify_status"]
        if st_final in stats:
            stats[st_final] += 1
        else:
            stats["other"] += 1

        processed_rows += 1
        remaining = len(pending_indices) - (step + 1)

        # 每处理 1 行实时刷新数据库进度（前端每 2 秒可见流畅进度条）
        db_update_task(
            task_id,
            processed_rows=processed_rows,
            pending_probe_rows=remaining,
            cache_hit_rows=cache_hit_rows,
            stats=stats,
        )

    write_result_csv(result_path, out_fields, rows)
    db_update_task(
        task_id,
        status="completed",
        processed_rows=total_rows,
        pending_probe_rows=0,
        cache_hit_rows=cache_hit_rows,
        stats=stats,
        result_csv_path=result_path,
        finished=True,
    )


@app.on_event("startup")
async def startup_event():
    asyncio.create_task(queue_worker())


# ================= API 路由 =================
@app.get("/", response_class=HTMLResponse)
async def serve_index():
    with open("/opt/email-verifier/static/index.html", "r", encoding="utf-8") as f:
        return f.read()


@app.post("/api/verify-token")
async def verify_token(token: str = Form("")):
    check_auth(token)
    return {"ok": True}



DAILY_PROBE_LIMIT = 2000

def get_today_quota_info() -> Dict[str, int]:
    today_bj = datetime.now(BJ_TZ).date()
    batch_miss_used = 0
    quick_probe_used = 0
    try:
        with psycopg.connect(DATABASE_URL) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT COALESCE(SUM(GREATEST(0, total_rows - cache_hit_rows)), 0)
                    FROM batch_tasks
                    WHERE status IN ('queued', 'running', 'completed')
                      AND (created_at AT TIME ZONE 'Asia/Shanghai')::date = %s;
                """, (today_bj,))
                brow = cur.fetchone()
                if brow:
                    batch_miss_used = int(brow[0] or 0)

                cur.execute("""
                    SELECT EXISTS (
                        SELECT FROM information_schema.tables 
                        WHERE table_name = 'daily_probe_usage'
                    );
                """)
                if cur.fetchone()[0]:
                    cur.execute("SELECT probe_count FROM daily_probe_usage WHERE usage_date = %s;", (today_bj,))
                    qrow = cur.fetchone()
                    if qrow:
                        quick_probe_used = int(qrow[0] or 0)
    except Exception as e:
        print("get_today_quota_info error:", e)

    total_used = batch_miss_used + quick_probe_used
    remaining = max(0, DAILY_PROBE_LIMIT - total_used)
    return {
        "limit": DAILY_PROBE_LIMIT,
        "used": total_used,
        "remaining": remaining,
    }


def increment_quick_probe_count(delta: int = 1):
    if delta <= 0:
        return
    today_bj = datetime.now(BJ_TZ).date()
    now_bj = datetime.now(BJ_TZ)
    try:
        with psycopg.connect(DATABASE_URL) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS daily_probe_usage (
                        usage_date DATE PRIMARY KEY,
                        probe_count INTEGER NOT NULL DEFAULT 0,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                """)
                cur.execute("""
                    INSERT INTO daily_probe_usage (usage_date, probe_count, updated_at)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (usage_date) DO UPDATE SET
                        probe_count = daily_probe_usage.probe_count + EXCLUDED.probe_count,
                        updated_at = EXCLUDED.updated_at;
                """, (today_bj, delta, now_bj))
            conn.commit()
    except Exception as e:
        print("increment_quick_probe_count error:", e)


@app.get("/api/dashboard")
async def get_dashboard(x_access_token: Optional[str] = Header(None)):
    check_auth(x_access_token)

    # 1. 查询缓存库概览统计
    cache_stats = {"total": 0, "safe": 0, "catch_all_risky": 0, "outlook_protected": 0, "invalid": 0}
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT verify_status, COUNT(*) FROM email_verification_cache GROUP BY verify_status")
            for st, cnt in cur.fetchall():
                cache_stats["total"] += cnt
                if st in cache_stats:
                    cache_stats[st] = cnt

            # 2. 查询最近 30 条全局任务队列
            cur.execute(
                """
                SELECT task_id, filename, status, total_rows, processed_rows,
                       pending_probe_rows, cache_hit_rows, stats_json, created_at, finished_at
                FROM batch_tasks
                ORDER BY created_at DESC
                LIMIT 30
                """
            )
            raw_tasks = cur.fetchall()

    # 计算排队前方积压量与预计等待时间
    # 按创建时间正序计算排队偏移
    active_list = [t for t in reversed(raw_tasks) if t[2] in ("running", "queued")]
    accumulated_pending = 0
    eta_map: Dict[str, Dict[str, Any]] = {}
    for pos, t in enumerate(active_list):
        tid = t[0]
        pending_cnt = t[5]
        ahead_rows = accumulated_pending
        est_seconds = int((ahead_rows + pending_cnt) * AVG_PROBE_SECONDS)
        eta_map[tid] = {
            "queue_position": pos + 1,
            "ahead_probe_rows": ahead_rows,
            "estimated_seconds": est_seconds,
        }
        accumulated_pending += pending_cnt

    tasks = []
    for t in raw_tasks:
        tid = t[0]
        tasks.append({
            "task_id": tid,
            "filename": t[1],
            "status": t[2],
            "total_rows": t[3],
            "processed_rows": t[4],
            "pending_probe_rows": t[5],
            "cache_hit_rows": t[6],
            "stats": t[7] or {},
            "created_at": t[8].isoformat() if t[8] else None,
            "finished_at": t[9].isoformat() if t[9] else None,
            "queue_info": eta_map.get(tid),
        })

    # 检测 Reacher 引擎存活状态
    reacher_alive = False
    try:
        async with httpx.AsyncClient(timeout=1.5) as c:
            r = await c.get("http://127.0.0.1:8080/")
            reacher_alive = r.status_code < 500
    except Exception:
        reacher_alive = False

    return {
        "daily_quota": get_today_quota_info(),
        "cache_stats": cache_stats,
        "reacher_alive": reacher_alive,
        "tasks": tasks,
    }


@app.post("/api/upload")
async def upload_csv(
    file: UploadFile = File(...),
    force_recheck: bool = Form(False),
    admin_password: str = Form(""),
    x_access_token: Optional[str] = Header(None),
):
    check_auth(x_access_token)

    if force_recheck and (not ADMIN_PASSWORD or admin_password != ADMIN_PASSWORD):
        raise HTTPException(status_code=403, detail="管理密码错误，无法开启强制重测模式")

    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传的 CSV 文件为空")

    try:
        orig_fields, rows = read_csv_bytes(raw)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not rows:
        raise HTTPException(status_code=400, detail="CSV 文件中没有有效数据行")

    extra_cols = ["verified_email", "verify_status", "is_catch_all", "mx_records", "data_source"]
    out_fields = list(orig_fields)
    for col in extra_cols:
        if col not in out_fields:
            out_fields.append(col)

    task_id = datetime.now(BJ_TZ).strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    filename = file.filename or f"{task_id}.csv"

    # 预扫描是否 100% 命中缓存（若非强制重测）
    all_emails = []
    parsed_cands = []
    for r in rows:
        cands, is_agg = extract_candidates(r)
        parsed_cands.append((cands, is_agg))
        all_emails.extend(cands)

    cache_map = {} if force_recheck else db_get_cache_map(all_emails)
    pending_count = 0
    cache_hit_rows = 0
    stats = {"safe": 0, "catch_all_risky": 0, "outlook_protected": 0, "invalid": 0, "other": 0}
    fast_resolved_rows = []

    if not force_recheck:
        for idx, r in enumerate(rows):
            cands, is_agg = parsed_cands[idx]
            resolved, res_cols, touch_email = evaluate_row_from_cache(cands, is_agg, cache_map)
            if resolved:
                row_copy = dict(r)
                row_copy.update(res_cols)
                if res_cols.get("verified_email") and res_cols["verified_email"] in cache_map:
                    sync_row_extra_fields_to_cache(res_cols["verified_email"], r, cache_map[res_cols["verified_email"]])
                fast_resolved_rows.append((row_copy, touch_email))
                st = res_cols["verify_status"]
                if st in stats:
                    stats[st] += 1
                else:
                    stats["other"] += 1
                if res_cols["data_source"] == "cache_hit":
                    cache_hit_rows += 1
            else:
                pending_count += 1
    else:
        for cands, _ in parsed_cands:
            if cands:
                pending_count += 1

    # 情况 1：100% 命中缓存（或无需探测），秒级完成并生成下载文件，不进队列！
    if pending_count == 0:
        final_rows = []
        for row_copy, touch_email in fast_resolved_rows:
            final_rows.append(row_copy)
            if touch_email:
                db_touch_updated_at(touch_email)

        result_path = os.path.join(RESULT_DIR, f"{task_id}.csv")
        write_result_csv(result_path, out_fields, final_rows)
        db_create_task(
            task_id=task_id,
            filename=filename,
            status="completed",
            total_rows=len(rows),
            processed_rows=len(rows),
            pending_probe_rows=0,
            cache_hit_rows=cache_hit_rows,
            stats=stats,
            out_fields=out_fields,
            result_csv_path=result_path,
            finished=True,
        )
        return {
            "task_id": task_id,
            "instant": True,
            "message": "100% 命中缓存，已秒级生成清洗结果！",
        }

    # 情况 2：包含未命中/过期邮箱，进入全局串行队列
    db_create_task(
        task_id=task_id,
        filename=filename,
        status="queued",
        total_rows=len(rows),
        processed_rows=len(rows) - pending_count,
        pending_probe_rows=pending_count,
        cache_hit_rows=cache_hit_rows,
        stats=stats,
        out_fields=out_fields,
        result_csv_path="",
        finished=False,
    )
    await task_queue.put({
        "task_id": task_id,
        "rows": rows,
        "out_fields": out_fields,
        "force_recheck": force_recheck,
    })
    return {
        "task_id": task_id,
        "instant": False,
        "pending_probe_rows": pending_count,
        "message": f"已加入全局智能队列，共 {pending_count} 行待实时探测。",
    }



def sync_row_extra_fields_to_cache(email: str, row: Dict[str, str], existing_hit: Optional[Dict[str, Any]] = None):
    """
    当表格中包含与数据库对应的补充表头（如 mx_records / is_catch_all）且有有效值时，
    自动补全写入数据库缓存表。
    """
    if not email or "@" not in email:
        return
    row_mx = (row.get("mx_records") or row.get("MX_Records") or "").strip()
    row_ca_raw = row.get("is_catch_all") if "is_catch_all" in row else row.get("Is_Catch_All")

    need_update = False
    new_mx = existing_hit["mx_records"] if existing_hit else ""
    new_ca = existing_hit["is_catch_all"] if existing_hit else False

    if row_mx and row_mx != new_mx:
        new_mx = row_mx
        need_update = True
    if row_ca_raw is not None and str(row_ca_raw).strip() != "":
        parsed_ca = parse_bool(row_ca_raw)
        if existing_hit is None or parsed_ca != new_ca:
            new_ca = parsed_ca
            need_update = True

    if need_update and existing_hit:
        db_upsert_cache(email, existing_hit["verify_status"], new_ca, new_mx)


@app.post("/api/quick-probe")
async def quick_probe_email(
    raw_input: str = Form(...),
    x_access_token: Optional[str] = Header(None),
):
    """
    输入框直接丢入邮箱进行实时检测：
    - 复用现有规则（聚合域过滤、多候选顺序短路、M365熔断）
    - 无论库里是否已有缓存，直接执行最新探测并写入/覆盖更新数据库（刷新 updated_at）
    """
    check_auth(x_access_token)
    text = (raw_input or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="请输入需要检测的邮箱地址")

    quota = get_today_quota_info()
    if quota["remaining"] <= 0:
        raise HTTPException(
            status_code=429,
            detail=f"今日实时探测次数已达上限（{quota['limit']} 次/日），剩余 0 次，请明日北京时间 00:00 后再试。"
        )
    cands, has_agg = extract_candidates({"email": text})
    if not cands:
        status = "skip_aggregator_domain" if has_agg else "invalid_format"
        msg = "该域名属于免费个人邮箱或聚合平台，已按规则跳过探测" if has_agg else "未识别到合法的企业邮箱格式，请检查输入"
        return {
            "ok": True,
            "verified_email": "",
            "verify_status": status,
            "is_catch_all": False,
            "mx_records": "",
            "message": msg,
            "saved_to_db": False,
        }

    first_outlook = None
    tested_domains_outlook = set()
    final_res = None

    async with httpx.AsyncClient() as client:
        for idx, email in enumerate(cands):
            dom = email.split("@", 1)[1]
            if dom in tested_domains_outlook:
                continue

            if idx > 0:
                await asyncio.sleep(random.uniform(1.0, 2.0))

            probe = await probe_single_email(client, email)
            st = probe["status"]

            # 只要得出明确结论，直接写入或覆盖更新缓存表
            if st in ("safe", "catch_all_risky", "outlook_protected", "invalid"):
                db_upsert_cache(email, st, probe["is_catch_all"], probe["mx"])

            if st in ("safe", "catch_all_risky"):
                final_res = {
                    "verified_email": email,
                    "verify_status": st,
                    "is_catch_all": probe["is_catch_all"],
                    "mx_records": probe["mx"],
                }
                break
            elif st == "outlook_protected":
                tested_domains_outlook.add(dom)
                if first_outlook is None:
                    first_outlook = {
                        "verified_email": email,
                        "verify_status": "outlook_protected",
                        "is_catch_all": probe["is_catch_all"],
                        "mx_records": probe["mx"],
                    }

    if final_res is None:
        if first_outlook is not None:
            final_res = first_outlook
            db_touch_updated_at(first_outlook["verified_email"])
        else:
            final_res = {
                "verified_email": cands[0],
                "verify_status": "invalid",
                "is_catch_all": False,
                "mx_records": "",
            }

    return {
        "ok": True,
        **final_res,
        "saved_to_db": True,
        "message": "检测完成，结果已实时写入/覆盖更新至 PostgreSQL 缓存库",
    }


@app.post("/api/import-cache")
async def import_verified_csv(
    file: UploadFile = File(...),
    admin_password: str = Form(""),
    x_access_token: Optional[str] = Header(None),
):
    """管理员上传已验证过的 CSV，批量覆盖更新 PostgreSQL 缓存库并刷新 updated_at"""
    check_auth(x_access_token)
    if not ADMIN_PASSWORD or admin_password != ADMIN_PASSWORD:
        raise HTTPException(status_code=403, detail="管理密码错误，拒绝覆盖缓存库")

    raw = await file.read()
    try:
        _, rows = read_csv_bytes(raw)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    updated_count = 0
    now = datetime.now(BJ_TZ)
    records = {}

    for row in rows:
        status = (row.get("verify_status") or "").strip()
        if status not in ("safe", "catch_all_risky", "outlook_protected", "invalid"):
            continue
        target_email = (row.get("verified_email") or "").strip().lower()
        if not target_email:
            cands, _ = extract_candidates(row)
            if len(cands) == 1:
                target_email = cands[0]
        if not target_email or "@" not in target_email:
            continue

        records[target_email] = (
            target_email,
            status,
            parse_bool(row.get("is_catch_all", "False")),
            (row.get("mx_records") or "").strip(),
            now,
        )

    if records:
        with psycopg.connect(DATABASE_URL) as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO email_verification_cache (email, verify_status, is_catch_all, mx_records, updated_at)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (email) DO UPDATE SET
                        verify_status = EXCLUDED.verify_status,
                        is_catch_all = EXCLUDED.is_catch_all,
                        mx_records = EXCLUDED.mx_records,
                        updated_at = EXCLUDED.updated_at
                    """,
                    list(records.values()),
                )
            conn.commit()
        updated_count = len(records)

    return {"ok": True, "updated_count": updated_count}


@app.get("/api/download/{task_id}")
async def download_result(task_id: str, token: Optional[str] = None):
    check_auth(token)
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT filename, result_csv_path, status FROM batch_tasks WHERE task_id = %s",
                (task_id,),
            )
            row = cur.fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    if row[2] != "completed" or not row[1] or not os.path.exists(row[1]):
        raise HTTPException(status_code=400, detail="结果文件尚未生成完毕")

    orig_name = row[0]
    base_name = orig_name[:-4] if orig_name.lower().endswith(".csv") else orig_name
    dl_name = f"verified_{base_name}.csv"
    return FileResponse(path=row[1], filename=dl_name, media_type="text/csv; charset=utf-8")

from mode1_verify import register_mode1_routes
from mode2_generate import register_mode2_routes
from mode4_patterns import register_mode4_routes
from mode3_samples import register_mode3_routes

register_mode1_routes(
    app=app,
    database_url=DATABASE_URL,
    aggregator_domains=AGGREGATOR_DOMAINS,
    check_auth_fn=check_auth,
    get_today_quota_info_fn=get_today_quota_info,
    db_get_cache_map_fn=db_get_cache_map,
    db_upsert_cache_fn=db_upsert_cache,
    probe_single_email_fn=probe_single_email,
)
register_mode2_routes(
    app=app,
    database_url=DATABASE_URL,
    check_auth_fn=check_auth,
)
register_mode3_routes(app=app)
register_mode4_routes(app=app, database_url=DATABASE_URL, check_auth_fn=check_auth)

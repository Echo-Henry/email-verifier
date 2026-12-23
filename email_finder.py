import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
import psycopg

BJ_TZ = timezone(timedelta(hours=8))

# 10 种企业高频邮箱命名模板（按亚太/港新及跨国企业综合权重排序）
PATTERN_ORDER = [
    "{first}.{last}",   # 1. 最通用标准 (david.chan@)
    "{first}{last}",    # 2. 港新/科技企业高频 (davidchan@)
    "{f}{last}",        # 3. 金融/传统大厂高频 (dchan@)
    "{first}",          # 4. 初创/扁平团队高频 (david@)
    "{first}_{last}",   # 5. 制造业/外贸高频 (david_chan@)
    "{f}.{last}",       # 6. 欧资/跨国驻亚太分支 (d.chan@)
    "{last}.{first}",   # 7. 日韩/部分港台企业 (chan.david@)
    "{last}{first}",    # 8. 华人家族/本地企业 (chandavid@)
    "{last}{f}",        # 9. 紧凑型工号风格 (chand@)
    "{first}{l}",       # 10. 缩写尾缀风格 (davidc@)
]

# 冷启动未命中私域规则库时的 Top 6 候选模板
COLD_START_TOP6 = [
    "{first}.{last}",
    "{first}{last}",
    "{f}{last}",
    "{first}",
    "{first}_{last}",
    "{f}.{last}",
]

TITLE_WORDS = {
    "mr", "mrs", "ms", "miss", "dr", "prof", "sir", "madam",
    "jr", "sr", "ii", "iii", "phd", "mba", "cpa", "cfa", "esq"
}


def normalize_domain(raw_domain: str) -> str:
    if not raw_domain:
        return ""
    d = raw_domain.strip().lower()
    if "@" in d:
        d = d.split("@", 1)[1]
    d = re.sub(r"^https?://", "", d)
    d = d.split("/")[0].split("?")[0].split("#")[0].strip()
    if d.startswith("www."):
        d = d[4:]
    return d


def _ascii_clean(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    only_ascii = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"[^a-zA-Z]", "", only_ascii).lower()


def parse_apac_name(full_name: str) -> List[Dict[str, str]]:
    if not full_name:
        return []

    raw = full_name.strip()
    variants: List[Dict[str, str]] = []

    paren_matches = re.findall(r"\(([^)]+)\)", raw)
    base_name = re.sub(r"\([^)]*\)", " ", raw).strip()

    def _tokens_from_str(s: str) -> List[str]:
        parts = re.split(r"[\s,._\-]+", s)
        cleaned = []
        for p in parts:
            c = _ascii_clean(p)
            if c and c not in TITLE_WORDS:
                cleaned.append(c)
        return cleaned

    tokens = _tokens_from_str(base_name)
    if not tokens:
        return []

    def _build_pair(first_str: str, last_str: str) -> Optional[Dict[str, str]]:
        if not first_str:
            return None
        return {
            "first": first_str,
            "last": last_str,
            "f": first_str[0],
            "l": last_str[0] if last_str else "",
        }

    if paren_matches and len(tokens) >= 2:
        en_tokens = _tokens_from_str(paren_matches[0])
        if en_tokens:
            en_first = "".join(en_tokens)
            p1 = _build_pair(en_first, tokens[0])
            if p1:
                variants.append(p1)
            if tokens[-1] != tokens[0]:
                p2 = _build_pair(en_first, tokens[-1])
                if p2:
                    variants.append(p2)

    if len(tokens) == 1:
        p = _build_pair(tokens[0], "")
        if p:
            variants.append(p)
    elif len(tokens) == 2:
        p_fl = _build_pair(tokens[0], tokens[1])
        if p_fl:
            variants.append(p_fl)
    else:
        p_western_order = _build_pair("".join(tokens[:-1]), tokens[-1])
        if p_western_order:
            variants.append(p_western_order)
        p_chinese_order = _build_pair("".join(tokens[1:]), tokens[0])
        if p_chinese_order and p_chinese_order not in variants:
            variants.append(p_chinese_order)

    return variants


def render_email_from_pattern(pattern: str, name_parts: Dict[str, str], domain: str) -> Optional[str]:
    if "{last}" in pattern and not name_parts.get("last"):
        return None
    if "{l}" in pattern and not name_parts.get("l"):
        return None
    try:
        local = pattern.format(**name_parts)
    except KeyError:
        return None
    local = re.sub(r"\.{2,}", ".", local).strip(".")
    if not local or len(local) > 64:
        return None
    return f"{local}@{domain}"


def infer_pattern_from_known_email(email: str, full_name: str = "") -> Optional[str]:
    if not email or "@" not in email:
        return None
    local, _ = email.lower().strip().split("@", 1)

    if full_name:
        name_variants = parse_apac_name(full_name)
        for parts in name_variants:
            for pat in PATTERN_ORDER:
                rendered = render_email_from_pattern(pat, parts, "example.com")
                if rendered and rendered.split("@")[0] == local:
                    return pat

    if "." in local:
        segs = local.split(".")
        if len(segs) == 2 and len(segs[0]) == 1 and len(segs[1]) >= 2:
            return "{f}.{last}"
        elif len(segs) == 2 and len(segs[0]) >= 2 and len(segs[1]) >= 2:
            return "{first}.{last}"
    elif "_" in local:
        segs = local.split("_")
        if len(segs) == 2 and len(segs[0]) >= 2 and len(segs[1]) >= 2:
            return "{first}_{last}"

    return None


def db_get_domain_pattern(database_url: str, domain: str) -> Optional[Dict[str, Any]]:
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT domain, pattern, sample_count, confidence, domain_status, sample_emails, updated_at
                FROM domain_patterns
                WHERE domain = %s
                """,
                (domain.lower().strip(),),
            )
            row = cur.fetchone()
            if not row:
                return None
            return {
                "domain": row[0],
                "pattern": row[1],
                "sample_count": row[2],
                "confidence": float(row[3]),
                "domain_status": row[4],
                "sample_emails": row[5] or [],
                "updated_at": row[6],
            }


def _normalize_sample_emails(raw_samples, extra_email: Optional[str] = None):
    out = []
    seen = set()
    items = list(raw_samples) if isinstance(raw_samples, list) else []
    if extra_email:
        items.append(extra_email)
    for item in items:
        s = str(item or "").strip().lower()
        if s and "@" in s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _calc_confidence_from_samples(sample_emails) -> float:
    n = len(_normalize_sample_emails(sample_emails))
    return min(0.9, round(0.5 + 0.05 * n, 2))


def _merge_pattern_csv(old_pat: Optional[str], new_pat: Optional[str]) -> str:
    ordered = []
    seen = set()
    for raw in (new_pat or "", old_pat or ""):
        for part in str(raw).split(","):
            p = part.strip()
            if p and p not in seen:
                seen.add(p)
                ordered.append(p)
    return ",".join(ordered)


def db_learn_from_safe_email(
    database_url: str,
    email: str,
    full_name: str = "",
    explicit_pattern: Optional[str] = None,
):
    email = (email or "").lower().strip()
    if "@" not in email:
        return
    domain = email.split("@", 1)[1]
    pattern = explicit_pattern or infer_pattern_from_known_email(email, full_name)
    if not pattern:
        return

    now = datetime.now(BJ_TZ)
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pattern, sample_count, sample_emails FROM domain_patterns WHERE domain = %s",
                (domain,),
            )
            existing = cur.fetchone()
            if existing:
                old_pat, old_cnt, old_samples = existing
                samples = _normalize_sample_emails(old_samples, extra_email=email)
                new_cnt = int(old_cnt or 0) + 1
                merged_pat = _merge_pattern_csv(old_pat, pattern)
                new_conf = _calc_confidence_from_samples(samples)
                cur.execute(
                    """
                    UPDATE domain_patterns
                    SET pattern = %s, sample_count = %s, confidence = %s, domain_status = 'normal',
                        sample_emails = %s::jsonb, updated_at = %s
                    WHERE domain = %s
                    """,
                    (merged_pat, new_cnt, new_conf, json.dumps(samples, ensure_ascii=False), now, domain),
                )
            else:
                samples = _normalize_sample_emails([], extra_email=email)
                new_conf = _calc_confidence_from_samples(samples)
                cur.execute(
                    """
                    INSERT INTO domain_patterns (
                        domain, pattern, sample_count, confidence, domain_status, sample_emails, updated_at
                    )
                    VALUES (%s, %s, 1, %s, 'normal', %s::jsonb, %s)
                    """,
                    (domain, pattern, new_conf, json.dumps(samples, ensure_ascii=False), now),
                )
        conn.commit()


def db_mark_domain_circuit_break(database_url: str, domain: str, status: str):
    if status not in ("catch_all_risky", "outlook_protected"):
        return
    now = datetime.now(BJ_TZ)
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO domain_patterns (domain, pattern, sample_count, confidence, domain_status, updated_at)
                VALUES (%s, '{first}.{last}', 0, 0.50, %s, %s)
                ON CONFLICT (domain) DO UPDATE SET
                    domain_status = EXCLUDED.domain_status,
                    updated_at = EXCLUDED.updated_at
                """,
                (domain.lower().strip(), status, now),
            )
        conn.commit()


def generate_ranked_candidates(
    full_name: str,
    domain: str,
    known_pattern: Optional[str] = None,
) -> List[Tuple[str, str]]:
    name_variants = parse_apac_name(full_name)
    if not name_variants:
        return []

    ordered_patterns: List[str] = []
    if known_pattern and known_pattern in PATTERN_ORDER:
        ordered_patterns.append(known_pattern)
        for fallback in ("{first}.{last}", "{first}{last}", "{f}{last}"):
            if fallback not in ordered_patterns:
                ordered_patterns.append(fallback)
    else:
        ordered_patterns = list(COLD_START_TOP6)

    seen = set()
    candidates: List[Tuple[str, str]] = []

    for parts in name_variants[:2]:
        for pat in ordered_patterns:
            em = render_email_from_pattern(pat, parts, domain)
            if em and em not in seen:
                seen.add(em)
                candidates.append((em, pat))
        if known_pattern and len(candidates) >= 3:
            break
        if not known_pattern and len(candidates) >= 6:
            break

    return candidates[:6]


async def find_and_verify_contact(
    client: httpx.AsyncClient,
    full_name: str,
    raw_domain: str,
    database_url: str,
    aggregator_domains: set,
    db_get_cache_map_fn: Callable,
    db_upsert_cache_fn: Callable,
    probe_single_email_fn: Callable,
    sleep_fn: Optional[Callable] = None,
) -> Dict[str, Any]:
    domain = normalize_domain(raw_domain)
    if not domain or "." not in domain:
        return {
            "verified_email": "",
            "verify_status": "empty",
            "matched_pattern": "",
            "is_catch_all": False,
            "mx_records": "",
            "probes_used": 0,
            "data_source": "rule_filter",
        }

    if domain in aggregator_domains:
        return {
            "verified_email": "",
            "verify_status": "skip_aggregator_domain",
            "matched_pattern": "",
            "is_catch_all": False,
            "mx_records": "",
            "probes_used": 0,
            "data_source": "rule_filter",
        }

    dom_rule = db_get_domain_pattern(database_url, domain)
    known_pattern = None
    if dom_rule and dom_rule["domain_status"] == "normal" and float(dom_rule.get("confidence") or 0.0) >= 0.7:
        known_pattern = dom_rule["pattern"]

    candidates = generate_ranked_candidates(full_name, domain, known_pattern=known_pattern)
    if not candidates:
        return {
            "verified_email": "",
            "verify_status": "empty",
            "matched_pattern": "",
            "is_catch_all": False,
            "mx_records": "",
            "probes_used": 0,
            "data_source": "name_parse_empty",
        }

    if dom_rule and dom_rule["domain_status"] in ("catch_all_risky", "outlook_protected"):
        best_email, best_pat = candidates[0]
        return {
            "verified_email": best_email,
            "verify_status": dom_rule["domain_status"],
            "matched_pattern": best_pat,
            "is_catch_all": dom_rule["domain_status"] == "catch_all_risky",
            "mx_records": "",
            "probes_used": 0,
            "data_source": "domain_circuit_cache",
        }

    cand_emails = [c[0] for c in candidates]
    cache_map = db_get_cache_map_fn(cand_emails)
    probes_used = 0

    for idx, (email, pat) in enumerate(candidates):
        if email in cache_map:
            hit = cache_map[email]
            st = hit["verify_status"]
            if st == "safe":
                db_learn_from_safe_email(database_url, email, full_name, explicit_pattern=pat)
                return {
                    "verified_email": email,
                    "verify_status": "safe",
                    "matched_pattern": pat,
                    "is_catch_all": hit["is_catch_all"],
                    "mx_records": hit["mx_records"],
                    "probes_used": probes_used,
                    "data_source": "cache_hit",
                }
            elif st in ("catch_all_risky", "outlook_protected"):
                db_mark_domain_circuit_break(database_url, domain, st)
                return {
                    "verified_email": email,
                    "verify_status": st,
                    "matched_pattern": pat,
                    "is_catch_all": hit["is_catch_all"],
                    "mx_records": hit["mx_records"],
                    "probes_used": probes_used,
                    "data_source": "cache_hit",
                }
            elif st == "invalid":
                continue

        if probes_used > 0 and sleep_fn:
            await sleep_fn()

        probe = await probe_single_email_fn(client, email)
        probes_used += 1
        st = probe["status"]

        if st in ("safe", "catch_all_risky", "outlook_protected", "invalid"):
            db_upsert_cache_fn(email, st, probe["is_catch_all"], probe["mx"])

        if st == "safe":
            db_learn_from_safe_email(database_url, email, full_name, explicit_pattern=pat)
            return {
                "verified_email": email,
                "verify_status": "safe",
                "matched_pattern": pat,
                "is_catch_all": probe["is_catch_all"],
                "mx_records": probe["mx"],
                "probes_used": probes_used,
                "data_source": "pattern_rule_hit" if known_pattern else "live_probe_matched",
            }

        if st in ("catch_all_risky", "outlook_protected"):
            db_mark_domain_circuit_break(database_url, domain, st)
            return {
                "verified_email": email,
                "verify_status": st,
                "matched_pattern": pat,
                "is_catch_all": probe["is_catch_all"],
                "mx_records": probe["mx"],
                "probes_used": probes_used,
                "data_source": "live_circuit_break",
            }

        continue

    return {
        "verified_email": "",
        "verify_status": "invalid",
        "matched_pattern": "",
        "is_catch_all": False,
        "mx_records": "",
        "probes_used": probes_used,
        "data_source": "live_probe_exhausted",
    }

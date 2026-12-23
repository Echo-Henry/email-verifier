import asyncio
import csv
import io
import os
import re
import socket
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import unquote

import httpx
import psycopg
from fastapi import APIRouter, Body, File, Form, Header, HTTPException, UploadFile

import email_finder as _ef

BJ_TZ = timezone(timedelta(hours=8))

_COMPANY_DOMAIN_MEM_CACHE: Dict[str, List[str]] = {}
_LP_DNS_CACHE: Dict[str, bool] = {}
_GEN_BATCHES: Dict[str, Dict[str, Any]] = {}
_GEN_BATCH_LOCK = threading.Lock()
MAX_GEN_BATCHES = 50

_NOISE_DOMAINS = {
    "linkedin.com", "facebook.com", "instagram.com", "twitter.com", "x.com",
    "wikipedia.org", "wikidata.org", "bloomberg.com", "reuters.com",
    "yahoo.com", "google.com", "bing.com", "baidu.com", "duckduckgo.com",
    "youtube.com", "glassdoor.com", "indeed.com", "crunchbase.com",
    "dnb.com", "zoominfo.com", "pitchbook.com", "rocketreach.co",
    "hkexnews.hk", "sec.gov", "gov.hk", "yellowpages.com.hk", "hktdc.com",
    "companiesregistry.hk", "investopedia.com", "forbes.com", "ft.com",
}

_TRAD_TO_SIMP_MAP = str.maketrans({
    "線": "线", "網": "网", "絡": "络", "術": "术", "訊": "讯", "騰": "腾",
    "華": "华", "為": "为", "集": "集", "團": "团", "軟": "软", "數": "数",
    "碼": "码", "電": "电", "務": "务", "開": "开", "發": "发", "國": "国",
    "際": "际", "銀": "银", "險": "险", "證": "证", "醫": "医", "藥": "药",
    "車": "车", "業": "业", "資": "资", "產": "产", "實": "实", "貿": "贸",
    "運": "运", "輸": "输", "設": "设", "計": "计", "顧": "顾", "問": "问",
    "諮": "咨", "詢": "询", "投": "投", "創": "创", "雲": "云", "算": "算",
    "智": "智", "媒": "媒", "體": "体", "傳": "传", "娛": "娱", "樂": "乐",
    "遊": "游", "戲": "戏", "旅": "旅", "餐": "餐", "飲": "饮", "製": "制",
    "造": "造", "導": "导", "通": "通", "移": "移", "動": "动", "聯": "联",
    "領": "领", "臉": "脸", "書": "书", "亞": "亚", "馬": "马", "遜": "逊",
    "微": "微", "蘋": "苹", "穀": "谷", "字": "字", "節": "节", "跳": "跳",
    "美": "美", "京": "京", "東": "东", "順": "顺", "豐": "丰", "匯": "汇",
    "恒": "恒", "長": "长", "記": "记", "太": "太", "港": "港", "鐵": "铁",
    "盈": "盈", "臺": "台", "灣": "湾", "澳": "澳", "門": "门", "廣": "广",
    "農": "农",
})

# 保留 technology / technologies / services / holdings / bank / insurance / capital 等核心行业词
_GENERIC_AND_REGION_WORDS = {
    "group", "groups", "limited", "ltd", "inc", "incorporated",
    "corp", "corporation", "co", "company", "companies",
    "llc", "llp", "plc", "gmbh", "pte", "sdn", "bhd",
    "china", "prc", "hongkong", "hong", "kong", "hk",
    "macau", "macao", "taiwan", "singapore", "sg",
    "asia", "apac", "global", "international", "intl",
    "the", "and", "of",
}

# 用于去掉 .com / .hk 及常见后缀/地区后缀提取域名核心词
_DOMAIN_SUFFIX_PARTS = {
    "com", "net", "org", "edu", "gov", "mil", "int", "biz", "info", "io", "ai", "co",
    "hk", "cn", "tw", "sg", "jp", "kr", "uk", "au", "mo", "us", "my",
}

_KNOWN_MAJOR_BRAND_DOMAINS = {
    "baidu": "baidu.com", "百度": "baidu.com",
    "google": "google.com", "alphabet": "google.com", "谷歌": "google.com",
    "microsoft": "microsoft.com", "微软": "microsoft.com", "bing": "microsoft.com", "必应": "microsoft.com",
    "apple": "apple.com", "苹果": "apple.com",
    "amazon": "amazon.com", "aws": "amazon.com", "亚马逊": "amazon.com",
    "meta": "meta.com", "facebook": "meta.com", "脸书": "meta.com",
    "instagram": "instagram.com", "whatsapp": "whatsapp.com",
    "linkedin": "linkedin.com", "领英": "linkedin.com",
    "twitter": "x.com", "youtube": "youtube.com",
    "yahoo": "yahoo.com", "雅虎": "yahoo.com",
    "netflix": "netflix.com", "奈飞": "netflix.com",
    "uber": "uber.com", "优步": "uber.com",
    "airbnb": "airbnb.com", "爱彼迎": "airbnb.com",
    "salesforce": "salesforce.com", "oracle": "oracle.com", "甲骨文": "oracle.com",
    "ibm": "ibm.com", "intel": "intel.com", "英特尔": "intel.com",
    "nvidia": "nvidia.com", "英伟达": "nvidia.com",
    "amd": "amd.com", "qualcomm": "qualcomm.com", "高通": "qualcomm.com",
    "cisco": "cisco.com", "思科": "cisco.com",
    "sap": "sap.com", "adobe": "adobe.com", "shopify": "shopify.com",
    "stripe": "stripe.com", "zoom": "zoom.us", "paypal": "paypal.com",
    "ebay": "ebay.com", "tesla": "tesla.com", "特斯拉": "tesla.com", "openai": "openai.com",
    "tencent": "tencent.com", "腾讯": "tencent.com",
    "alibaba": "alibaba-inc.com", "alibabagroup": "alibaba-inc.com", "阿里巴巴": "alibaba-inc.com", "阿里": "alibaba-inc.com",
    "taobao": "alibaba-inc.com", "淘宝": "alibaba-inc.com",
    "alipay": "antgroup.com", "支付宝": "antgroup.com", "antgroup": "antgroup.com", "蚂蚁集团": "antgroup.com", "蚂蚁金服": "antgroup.com",
    "bytedance": "bytedance.com", "字节跳动": "bytedance.com", "字节": "bytedance.com", "tiktok": "tiktok.com", "抖音": "bytedance.com",
    "huawei": "huawei.com", "华为": "huawei.com",
    "xiaomi": "mi.com", "小米": "mi.com",
    "jd": "jd.com", "jdcom": "jd.com", "京东": "jd.com",
    "netease": "163.com", "网易": "163.com",
    "meituan": "meituan.com", "美团": "meituan.com",
    "didi": "didiglobal.com", "滴滴": "didiglobal.com", "滴滴出行": "didiglobal.com",
    "kuaishou": "kuaishou.com", "快手": "kuaishou.com",
    "bilibili": "bilibili.com", "哔哩哔哩": "bilibili.com", "b站": "bilibili.com",
    "sina": "sina.com.cn", "新浪": "sina.com.cn",
    "weibo": "weibo.com", "微博": "weibo.com",
    "sohu": "sohu.com", "搜狐": "sohu.com",
    "qihoo360": "360.cn", "奇虎360": "360.cn", "三六零": "360.cn",
    "lenovo": "lenovo.com", "联想": "lenovo.com",
    "oppo": "oppo.com", "vivo": "vivo.com",
    "dji": "dji.com", "大疆": "dji.com",
    "ctrip": "trip.com", "tripcom": "trip.com", "携程": "trip.com",
    "pinduoduo": "pinduoduo.com", "拼多多": "pinduoduo.com",
    "temu": "temu.com", "shein": "shein.com", "希音": "shein.com",
    "sfexpress": "sf-express.com", "顺丰": "sf-express.com", "顺丰速运": "sf-express.com",
    "pingan": "pingan.com.cn", "平安": "pingan.com.cn", "中国平安": "pingan.com.cn",
    "hsbc": "hsbc.com", "汇丰": "hsbc.com", "汇丰银行": "hsbc.com",
    "cathaypacific": "cathaypacific.com", "国泰航空": "cathaypacific.com",
    "pccw": "pccw.com", "电讯盈科": "pccw.com",
    "ckhutchison": "ckh.com.hk", "长江和记": "ckh.com.hk",
    "hutchisonports": "hutchisonports.com", "和记黄埔": "hutchisonports.com",
}


def _normalize_domain(raw: str) -> str:
    if not raw:
        return ""
    s = str(raw).strip().lower()
    if "@" in s:
        s = s.split("@", 1)[1]
    for p in ("https://", "http://", "www."):
        if s.startswith(p):
            s = s[len(p):]
    return s.split("/")[0].split("?")[0].split("#")[0].strip().rstrip(".")


def _extract_row_name_and_domain(row: dict):
    if hasattr(_ef, "extract_row_name_and_domain"):
        return _ef.extract_row_name_and_domain(row)
    fn, dom = "", ""
    for k, v in row.items():
        if not k or not v:
            continue
        kl = str(k).strip().lower()
        if kl in ("full_name", "name", "fullname", "contact_name", "姓名", "全名", "高管姓名"):
            fn = str(v).strip()
        elif kl in ("domain", "website", "url", "域名", "网址"):
            dom = str(v).strip()
    return fn, dom


def _extract_company_from_row(row: dict) -> str:
    for k, v in row.items():
        if not k or not v:
            continue
        kl = str(k).strip().lower()
        if kl in ("company", "company_name", "company name", "organization", "org", "employer", "公司", "公司名称", "企业名称"):
            return str(v).strip()
    return ""


def _is_valid_corp_domain(dom: str) -> bool:
    if not dom or "." not in dom:
        return False
    dom = dom.lower().strip().lstrip("www.").rstrip(".")
    if any(dom == bad or dom.endswith("." + bad) for bad in _NOISE_DOMAINS):
        return False
    if len(dom) > 60 or not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", dom):
        return False
    return True


def _extract_domain_core(domain: str) -> str:
    dom = _normalize_domain(domain)
    if not dom:
        return ""
    parts = [p for p in dom.split(".") if p]
    while len(parts) > 1 and parts[-1] in _DOMAIN_SUFFIX_PARTS:
        parts.pop()
    core = "".join(parts) if len(parts) > 1 else (parts[0] if parts else "")
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", core.lower())


def _extract_core_tokens(company: str) -> List[str]:
    if not company:
        return []
    s = str(company).translate(_TRAD_TO_SIMP_MAP).lower()
    s = re.sub(r"[/\\|·•_]+", " ", s)
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff\s-]+", " ", s)
    s = re.sub(r"(?<!\w)-|-(?!\w)", " ", s)
    raw_tokens = [t.strip("-") for t in re.split(r"\s+", s) if t.strip("-")]

    core_tokens: List[str] = []
    for tok in raw_tokens:
        if tok in _GENERIC_AND_REGION_WORDS:
            continue
        if tok not in core_tokens:
            core_tokens.append(tok)

    if core_tokens:
        return core_tokens

    fallback = [t for t in raw_tokens if t not in {"the", "and", "of"}]
    return fallback or raw_tokens


def _build_initials_acronym(tokens: List[str]) -> Optional[str]:
    if len(tokens) < 3:
        return None
    initials = "".join(tok[0] for tok in tokens if tok and tok[0].isalnum())
    return initials.lower() if len(initials) >= 3 else None


def _split_semicolon_segments(db_comp: Optional[str]) -> List[str]:
    if not db_comp:
        return []
    return [
        re.sub(r"\s+", " ", seg.translate(_TRAD_TO_SIMP_MAP)).strip().lower()
        for seg in re.split(r"[;；]+", str(db_comp))
        if seg and seg.strip()
    ]


def _is_exact_core_match(domain: str, company: str, core_tokens: List[str]) -> bool:
    dom_core = _extract_domain_core(domain)
    if not dom_core:
        return False
    raw_lower = str(company or "").translate(_TRAD_TO_SIMP_MAP).strip().lower()
    compact_company = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", raw_lower)
    compact_core = "".join(core_tokens)
    return bool(
        raw_lower == dom_core
        or (compact_company and compact_company == dom_core)
        or (compact_core and compact_core == dom_core)
    )


def _is_acronym_exact_match(domain: str, acronym: Optional[str]) -> bool:
    if not acronym or len(acronym) < 3:
        return False
    dom_core = _extract_domain_core(domain)
    return bool(dom_core and dom_core == acronym)


def _score_domain_with_company(
    domain: str,
    db_comp: Optional[str],
    company: str,
    core_tokens: List[str],
    acronym: Optional[str],
) -> int:
    norm_dom = _normalize_domain(domain)
    if not norm_dom or not _is_valid_corp_domain(norm_dom):
        return 0

    score = 0
    if _is_exact_core_match(norm_dom, company, core_tokens):
        score += 10
    if _is_acronym_exact_match(norm_dom, acronym):
        score += 5

    segments = _split_semicolon_segments(db_comp)
    if core_tokens and segments:
        best_seg_covered = 0
        for seg_lower in segments:
            seg_compact = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", seg_lower)
            covered = 0
            for tok in core_tokens:
                tok_compact = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", tok)
                if (tok and tok in seg_lower) or (tok_compact and tok_compact in seg_compact):
                    covered += 1
            if covered > best_seg_covered:
                best_seg_covered = covered
        score += best_seg_covered

    return min(score, 20)


def _select_high_confidence_domains(
    candidates: List[Tuple[str, Optional[str]]],
    company: str,
    top_k: int = 3,
) -> Tuple[List[str], bool]:
    if not company or not str(company).strip() or not candidates:
        return [], False

    core_tokens = _extract_core_tokens(company)
    acronym = _build_initials_acronym(core_tokens)

    prio12_items: List[Tuple[str, Optional[str]]] = []
    seen_p12: Set[str] = set()

    seg_only_items: List[Tuple[str, Optional[str]]] = []
    seen_seg: Set[str] = set()

    for dom, db_comp in candidates:
        norm_dom = _normalize_domain(dom or "")
        if not norm_dom or not _is_valid_corp_domain(norm_dom):
            continue

        p12_ok = _is_exact_core_match(norm_dom, company, core_tokens) or _is_acronym_exact_match(norm_dom, acronym)
        if p12_ok:
            if norm_dom not in seen_p12:
                seen_p12.add(norm_dom)
                prio12_items.append((norm_dom, db_comp))
            continue

        full_segment_tokens_match = False
        if core_tokens:
            for seg_lower in _split_semicolon_segments(db_comp):
                seg_compact = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", seg_lower)
                if all(
                    (tok and tok in seg_lower)
                    or (re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", tok) and re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", tok) in seg_compact)
                    for tok in core_tokens
                ):
                    full_segment_tokens_match = True
                    break

        if full_segment_tokens_match and norm_dom not in seen_seg:
            seen_seg.add(norm_dom)
            seg_only_items.append((norm_dom, db_comp))

    if prio12_items:
        scored: List[Tuple[int, int, str]] = []
        for idx, (norm_dom, db_comp) in enumerate(prio12_items):
            sc = _score_domain_with_company(norm_dom, db_comp, company, core_tokens, acronym)
            scored.append((sc, -idx, norm_dom))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [dom for _, _, dom in scored[:top_k]], False

    if seg_only_items:
        scored = []
        for idx, (norm_dom, db_comp) in enumerate(seg_only_items):
            sc = _score_domain_with_company(norm_dom, db_comp, company, core_tokens, acronym)
            scored.append((sc, -idx, norm_dom))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [dom for _, _, dom in scored[:top_k]], True

    return [], False


def _match_major_brands(company: str) -> List[str]:
    if not company:
        return []
    raw_norm = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "", str(company).translate(_TRAD_TO_SIMP_MAP)).lower()
    core_compact = "".join(_extract_core_tokens(company))
    hits: List[str] = []
    for k in (core_compact, raw_norm):
        if k and k in _KNOWN_MAJOR_BRAND_DOMAINS:
            d = _KNOWN_MAJOR_BRAND_DOMAINS[k]
            if d not in hits:
                hits.append(d)
    for brand_key, dom in sorted(_KNOWN_MAJOR_BRAND_DOMAINS.items(), key=lambda x: len(x[0]), reverse=True):
        if len(brand_key) >= 2 and (core_compact.startswith(brand_key) or raw_norm.startswith(brand_key)):
            if dom not in hits:
                hits.append(dom)
    return hits


def _match_domains_in_db_with_mode(cur, company: str) -> Tuple[List[str], bool]:
    if not company or not str(company).strip():
        return [], False

    cur.execute(
        """
        SELECT domain, company_name
        FROM domain_patterns
        WHERE domain IS NOT NULL
          AND trim(domain) <> ''
        ORDER BY COALESCE(confidence, 0) DESC, COALESCE(sample_count, 0) DESC, updated_at DESC NULLS LAST
        """
    )
    rows = cur.fetchall()
    return _select_high_confidence_domains(rows, company, top_k=3)


def _match_domains_in_db(cur, company: str) -> List[str]:
    domains, _ = _match_domains_in_db_with_mode(cur, company)
    return domains


def _match_domain_in_db(cur, company: str) -> Optional[str]:
    hits = _match_domains_in_db(cur, company)
    return hits[0] if hits else None


async def _search_domains_online(company: str) -> List[str]:
    if not company:
        return []
    cache_key = company.strip().lower()
    if cache_key in _COMPANY_DOMAIN_MEM_CACHE:
        return list(_COMPANY_DOMAIN_MEM_CACHE[cache_key])

    queries = [f"{company} official website", f"{company} email domain"]
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    }
    candidates: List[str] = []

    async with httpx.AsyncClient(timeout=8.0, follow_redirects=True, headers=headers) as client:
        for q in queries:
            if candidates:
                break
            try:
                resp = await client.post("https://html.duckduckgo.com/html/", data={"q": q})
                if resp.status_code == 200:
                    for m in re.findall(r'uddg=([^&"\']+)', resp.text):
                        host = _normalize_domain(unquote(m))
                        if _is_valid_corp_domain(host) and host not in candidates:
                            candidates.append(host)
                    for m in re.findall(r'href="(https?://[^"]+)"', resp.text):
                        host = _normalize_domain(m)
                        if _is_valid_corp_domain(host) and host not in candidates:
                            candidates.append(host)
            except Exception:
                pass

            if not candidates:
                try:
                    resp = await client.get("https://www.bing.com/search", params={"q": q})
                    if resp.status_code == 200:
                        for m in re.findall(r'href="(https?://[^"]+)"', resp.text):
                            host = _normalize_domain(m)
                            if _is_valid_corp_domain(host) and host not in candidates:
                                candidates.append(host)
                except Exception:
                    pass

    tokens = [
        t for t in _extract_core_tokens(company)
        if len(t) >= 3 and t not in ("the", "and", "ltd", "limited", "inc", "group", "holdings", "hong", "kong")
    ]
    preferred = [c for c in candidates if any(t in c for t in tokens)]
    ordered = preferred + [c for c in candidates if c not in preferred]
    result = ordered[:5]

    _COMPANY_DOMAIN_MEM_CACHE[cache_key] = list(result)
    return result


async def _search_domain_online(company: str) -> Optional[str]:
    hits = await _search_domains_online(company)
    return hits[0] if hits else None


def _is_domain_resolvable(domain: str) -> bool:
    dom = (domain or "").strip().lower().rstrip(".")
    if not dom or len(dom) > 253:
        return False
    if not re.match(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$", dom):
        return False
    if dom in _LP_DNS_CACHE:
        return _LP_DNS_CACHE[dom]

    ok = False
    try:
        import dns.resolver
        answers = dns.resolver.resolve(dom, "MX", lifetime=3.0)
        if answers and len(answers) > 0:
            ok = True
    except Exception:
        pass

    if not ok:
        try:
            infos = socket.getaddrinfo(dom, None)
            if infos:
                ok = True
        except Exception:
            ok = False

    _LP_DNS_CACHE[dom] = ok
    return ok


def _merge_company_names(existing_raw: Optional[str], incoming_raw: str) -> Optional[str]:
    merged: List[str] = []
    seen: set[str] = set()

    for src in (existing_raw or "", incoming_raw or ""):
        for part in re.split(r"[;；]+", str(src)):
            cleaned = re.sub(r"\s+", " ", part).strip().strip("\"'“”‘’")
            if not cleaned:
                continue
            key = cleaned.lower()
            if key not in seen:
                seen.add(key)
                merged.append(cleaned)

    return "; ".join(merged) if merged else None


def _auto_save_domain_if_valid(database_url: str, domain: str, company_name: str = "", source_tag: str = "mode2_auto") -> bool:
    dom = (domain or "").strip().lower().rstrip(".")
    if not dom or "未检测到" in dom or not _is_domain_resolvable(dom):
        return False

    merged_companies = _merge_company_names(None, company_name)
    try:
        with psycopg.connect(database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT company_name
                    FROM public.domain_patterns
                    WHERE lower(trim(domain)) = %s
                    LIMIT 1
                    """,
                    (dom,),
                )
                row = cur.fetchone()
                now = datetime.now(timezone.utc)
                clean_comp = (company_name or "").strip()
                status_note = f"{source_tag}:{clean_comp}" if clean_comp else source_tag

                if not row:
                    cur.execute(
                        """
                        INSERT INTO public.domain_patterns
                            (domain, pattern, sample_count, confidence, domain_status, sample_emails, company_name, updated_at)
                        VALUES (%s, 'first.last', 0, 0.50, %s, '[]', %s, %s)
                        """,
                        (dom, status_note[:100], merged_companies, now),
                    )
                elif merged_companies:
                    final_companies = _merge_company_names(row[0], merged_companies)
                    if final_companies and final_companies != (row[0] or ""):
                        cur.execute(
                            """
                            UPDATE public.domain_patterns
                            SET company_name = %s, updated_at = %s
                            WHERE lower(trim(domain)) = %s
                            """,
                            (final_companies, now, dom),
                        )
            conn.commit()
        return True
    except Exception:
        return False


def _fetch_db_company_names_map(cur, domains: List[str]) -> Dict[str, Optional[str]]:
    cleaned_doms = [_normalize_domain(d) for d in domains if _normalize_domain(d)]
    if not cleaned_doms:
        return {}
    cur.execute(
        """
        SELECT lower(trim(domain)) AS dom, company_name
        FROM domain_patterns
        WHERE lower(trim(domain)) = ANY(%s)
        ORDER BY COALESCE(confidence, 0) DESC, COALESCE(sample_count, 0) DESC, updated_at DESC NULLS LAST
        """,
        (cleaned_doms,),
    )
    out: Dict[str, Optional[str]] = {}
    for dom, comp in cur.fetchall():
        if dom and dom not in out:
            out[dom] = comp
    return out


async def resolve_target_domains_with_mode(cur, raw_domain: str, company: str, database_url: Optional[str] = None):
    if raw_domain:
        d = _normalize_domain(raw_domain)
        if d and "." in d:
            if database_url:
                _auto_save_domain_if_valid(database_url, d, company, "input_domain")
            return [d], "input_domain", False

    if company:
        brand_hits = _match_major_brands(company)
        if brand_hits:
            if database_url:
                for bd in brand_hits[:3]:
                    _auto_save_domain_if_valid(database_url, bd, company, "resolved_domain")
            return brand_hits[:3], "品牌直连", False

        db_hits, used_cap_6 = _match_domains_in_db_with_mode(cur, company)
        if db_hits:
            if database_url:
                for dd in db_hits:
                    _auto_save_domain_if_valid(database_url, dd, company, "resolved_domain")
            return db_hits[:3], "db_matched", used_cap_6

        web_hits = await _search_domains_online(company)
        resolvable_web_hits = [wd for wd in web_hits if _is_domain_resolvable(wd)]
        if resolvable_web_hits:
            db_comp_map = _fetch_db_company_names_map(cur, resolvable_web_hits)
            core_tokens = _extract_core_tokens(company)
            acronym = _build_initials_acronym(core_tokens)
            web_candidates = [(wd, db_comp_map.get(wd, company)) for wd in resolvable_web_hits]

            matched_web, web_cap_6 = _select_high_confidence_domains(web_candidates, company, top_k=3)
            if not matched_web:
                scored_web = []
                for idx, (wd, db_comp) in enumerate(web_candidates):
                    sc = _score_domain_with_company(wd, db_comp, company, core_tokens, acronym)
                    scored_web.append((sc, -idx, wd))
                scored_web.sort(key=lambda x: (x[0], x[1]), reverse=True)
                matched_web = [wd for _, _, wd in scored_web[:3]]
                web_cap_6 = True

            if database_url:
                for wd in matched_web:
                    _auto_save_domain_if_valid(database_url, wd, company, "resolved_domain")
            return matched_web, "web_searched", web_cap_6

        return [], "未检测到对应域名", False

    return [], "not_found", False


async def resolve_target_domains(cur, raw_domain: str, company: str, database_url: Optional[str] = None):
    domains, src, _ = await resolve_target_domains_with_mode(cur, raw_domain, company, database_url=database_url)
    return domains, src


async def resolve_target_domain(cur, raw_domain: str, company: str, database_url: Optional[str] = None):
    domains, src, _ = await resolve_target_domains_with_mode(cur, raw_domain, company, database_url=database_url)
    return (domains[0] if domains else None), src


def _split_pattern_items(raw_pattern: Any) -> List[str]:
    if raw_pattern is None:
        return []
    if isinstance(raw_pattern, (list, tuple, set)):
        parts = [str(x) for x in raw_pattern]
    else:
        parts = re.split(r"[,;\n]+", str(raw_pattern))
    out: List[str] = []
    for p in parts:
        item = p.strip()
        if item and item not in out:
            out.append(item)
    return out


def _is_catch_all_or_outlook_protected(status: Optional[str]) -> bool:
    s = (status or "").strip().lower()
    return s in ("catch_all_risky", "catch_all", "catch-all", "outlook_protected")


def _count_patterns(raw_pattern) -> int:
    return len(_split_pattern_items(raw_pattern))


def _fetch_null_pattern_items(cur, null_pattern_limit: Any = 10) -> List[str]:
    try:
        cur.execute(
            """
            SELECT pattern
            FROM public.domain_patterns
            WHERE lower(trim(domain)) = 'null'
              AND pattern IS NOT NULL
              AND trim(pattern) <> ''
            ORDER BY COALESCE(confidence, 0) DESC, COALESCE(sample_count, 0) DESC, updated_at DESC NULLS LAST
            """,
        )
        expanded: List[str] = []
        for (raw_pat,) in cur.fetchall():
            if not raw_pat:
                continue
            for item in _split_pattern_items(raw_pat):
                if item not in expanded:
                    expanded.append(item)

        if not expanded:
            return []

        lim_raw = str(null_pattern_limit if null_pattern_limit is not None else "10").strip().lower()
        if lim_raw == "all":
            return expanded
        try:
            lim_n = int(lim_raw)
            if lim_n > 0:
                return expanded[:lim_n]
        except Exception:
            pass
        return expanded[:10]
    except Exception as exc:
        print(f"[_fetch_null_pattern_items] error: {exc}")
        return []


def _inspect_domain_rule(cur, domain: str):
    dom = (domain or "").strip().lower()
    cur.execute(
        """
        SELECT pattern, sample_count, confidence, domain_status
        FROM domain_patterns
        WHERE lower(trim(domain)) = %s
        ORDER BY COALESCE(confidence, 0) DESC, COALESCE(sample_count, 0) DESC, updated_at DESC NULLS LAST
        LIMIT 1
        """,
        (dom,),
    )
    row = cur.fetchone()
    sample_cnt = int((row[1] if row else 0) or 0)
    conf = float((row[2] if row else 0.0) or 0.0)
    status = (row[3] if row and row[3] else "unknown").strip()
    pat_items = _split_pattern_items(row[0]) if row else []

    if row and _is_catch_all_or_outlook_protected(status):
        if sample_cnt > 0 and pat_items:
            return {
                "known": True,
                "pattern": row[0],
                "sample_count": sample_cnt,
                "confidence": conf,
                "domain_status": status,
                "rule_source": "domain_own",
                "force_single": False,
            }
        null_items = _fetch_null_pattern_items(cur, null_pattern_limit=1)
        null_pat = null_items[0] if null_items else None
        return {
            "known": bool(null_pat),
            "pattern": null_pat,
            "sample_count": sample_cnt,
            "confidence": conf,
            "domain_status": status,
            "rule_source": "null_template",
            "force_single": True,
        }

    if row and conf >= 0.7 and len(pat_items) >= 4:
        return {
            "known": True,
            "pattern": row[0],
            "sample_count": sample_cnt,
            "confidence": conf,
            "domain_status": status if status != "unknown" else "normal",
            "rule_source": "domain_own",
            "force_single": False,
        }

    null_items = _fetch_null_pattern_items(cur, null_pattern_limit=10)
    if null_items:
        return {
            "known": True,
            "pattern": ",".join(null_items),
            "sample_count": 0,
            "confidence": 0.0,
            "domain_status": status,
            "rule_source": "null_template",
            "force_single": False,
        }

    return {
        "known": False,
        "pattern": None,
        "sample_count": sample_cnt,
        "confidence": conf,
        "domain_status": status,
        "rule_source": "fallback",
        "force_single": False,
    }


def _format_candidate_by_pattern(pat_raw: str, first: str, last: str, f_init: str, l_init: str, domain: str) -> Optional[str]:
    p = re.sub(r"[{}]", "", (pat_raw or "").strip().lower()).replace("_name", "")
    mapping = {
        "first.last": f"{first}.{last}" if first and last else "",
        "firstlast": f"{first}{last}" if first and last else "",
        "flast": f"{f_init}{last}" if f_init and last else "",
        "f.last": f"{f_init}.{last}" if f_init and last else "",
        "first_last": f"{first}_{last}" if first and last else "",
        "first-last": f"{first}-{last}" if first and last else "",
        "first.l": f"{first}.{l_init}" if first and l_init else "",
        "firstl": f"{first}{l_init}" if first and l_init else "",
        "first_l": f"{first}_{l_init}" if first and l_init else "",
        "first-l": f"{first}-{l_init}" if first and l_init else "",
        "last.first": f"{last}.{first}" if last and first else "",
        "lastfirst": f"{last}{first}" if last and first else "",
        "last_first": f"{last}_{first}" if last and first else "",
        "last-first": f"{last}-{first}" if last and first else "",
        "last.f": f"{last}.{f_init}" if last and f_init else "",
        "lastf": f"{last}{f_init}" if last and f_init else "",
        "last_f": f"{last}_{f_init}" if last and f_init else "",
        "last-f": f"{last}-{f_init}" if last and f_init else "",
        "l.first": f"{l_init}.{first}" if l_init and first else "",
        "lfirst": f"{l_init}{first}" if l_init and first else "",
        "l_first": f"{l_init}_{first}" if l_init and first else "",
        "l-first": f"{l_init}-{first}" if l_init and first else "",
        "first": f"{first}" if first else "",
        "last": f"{last}" if last else "",
    }
    local_part = mapping.get(p, "")
    return f"{local_part}@{domain}" if local_part and domain else None


def _get_domain_preferred_patterns(cur, domain: str, null_pattern_limit: Any = 10, max_rule_cap: Optional[int] = None) -> List[str]:
    dom = (domain or "").strip().lower()

    def _apply_cap(items: List[str]) -> List[str]:
        if max_rule_cap is not None and max_rule_cap > 0:
            return items[:max_rule_cap]
        return items

    if not dom or dom == "null":
        return _apply_cap(_fetch_null_pattern_items(cur, null_pattern_limit=null_pattern_limit))

    try:
        cur.execute(
            """
            SELECT pattern, COALESCE(confidence, 0) AS conf, COALESCE(sample_count, 0) AS cnt, domain_status
            FROM public.domain_patterns
            WHERE lower(trim(domain)) = %s
              AND pattern IS NOT NULL
              AND trim(pattern) <> ''
            ORDER BY COALESCE(confidence, 0) DESC, COALESCE(sample_count, 0) DESC, updated_at DESC NULLS LAST
            """,
            (dom,),
        )
        row = cur.fetchone()
        if row:
            pat_items = _split_pattern_items(row[0])
            conf = float(row[1] or 0.0)
            cnt = int(row[2] or 0)
            status = row[3]

            if _is_catch_all_or_outlook_protected(status):
                if cnt > 0 and pat_items:
                    return _apply_cap(pat_items)
                return _fetch_null_pattern_items(cur, null_pattern_limit=1)[:1]

            if conf >= 0.7 and len(pat_items) >= 4:
                return _apply_cap(pat_items)

        return _apply_cap(_fetch_null_pattern_items(cur, null_pattern_limit=null_pattern_limit))
    except Exception:
        return _apply_cap(_fetch_null_pattern_items(cur, null_pattern_limit=null_pattern_limit))


def generate_candidate_emails(
    full_name: str,
    domain: str,
    max_candidates: int = 50,
    pref_patterns: Optional[List[str]] = None,
    strict_rule_cap: Optional[int] = None,
) -> List[str]:
    clean = re.sub(r"\([^)]*\)", " ", full_name or "").strip()
    parts = [re.sub(r"[^a-z0-9]", "", p.lower()) for p in clean.split() if re.sub(r"[^a-z0-9]", "", p.lower())]
    if not parts or not domain:
        return []
    first = parts[0]
    last = parts[-1] if len(parts) > 1 else ""
    f_init = first[0] if first else ""
    l_init = last[0] if last else ""
    dom = domain.strip().lower()

    has_pref = bool(pref_patterns)
    ordered: List[str] = []
    for pat in (pref_patterns or []):
        cand = _format_candidate_by_pattern(pat, first, last, f_init, l_init, dom)
        if cand and cand not in ordered:
            ordered.append(cand)
        if strict_rule_cap is not None and strict_rule_cap > 0 and len(ordered) >= strict_rule_cap:
            return ordered

    if has_pref:
        if max_candidates is not None and max_candidates <= 1:
            return ordered[:1]
        return ordered

    if last:
        fallback = [
            f"{first}.{last}@{dom}",
            f"{first}{last}@{dom}",
            f"{f_init}{last}@{dom}",
            f"{f_init}.{last}@{dom}",
            f"{first}_{last}@{dom}",
            f"{first}-{last}@{dom}",
            f"{first}.{l_init}@{dom}",
            f"{first}{l_init}@{dom}",
            f"{first}_{l_init}@{dom}",
            f"{first}-{l_init}@{dom}",
        ]
    else:
        fallback = [
            f"{first}@{dom}",
            f"{f_init}@{dom}",
        ]

    for cand in fallback:
        if cand not in ordered:
            ordered.append(cand)
        if strict_rule_cap is not None and strict_rule_cap > 0 and len(ordered) >= strict_rule_cap:
            return ordered

    if max_candidates is not None and max_candidates > 0:
        return ordered[:max_candidates]
    return ordered


def _has_hk_suffix(domain: str) -> bool:
    d = (domain or "").strip().lower().rstrip(".")
    return d == "hk" or d.endswith(".hk")


def _expand_with_hk_domains(domains: List[str], only_resolvable_hk: bool = True) -> List[str]:
    expanded: List[str] = []
    seen: Set[str] = set()
    for raw_dom in domains:
        dom = _normalize_domain(raw_dom)
        if not dom:
            continue
        if dom not in seen:
            seen.add(dom)
            expanded.append(dom)

        if not _has_hk_suffix(dom):
            hk_dom = f"{dom}.hk"
            if hk_dom not in seen and _is_valid_corp_domain(hk_dom):
                if (not only_resolvable_hk) or _is_domain_resolvable(hk_dom):
                    seen.add(hk_dom)
                    expanded.append(hk_dom)
    return expanded


def _generate_for_domains(
    cur,
    full_name: str,
    domains: List[str],
    null_pattern_limit: Any = 10,
    max_per_domain_fallback: int = 100,
    used_scoring_cap_6: bool = False,
    only_resolvable_hk: bool = True,
) -> tuple[List[str], List[dict], str]:
    all_cands: List[str] = []
    seen_emails: Set[str] = set()
    rule_infos: List[dict] = []
    pattern_tags: List[str] = []

    rule_cap = 6 if used_scoring_cap_6 else None
    effective_limit = (
        min(max_per_domain_fallback, 6)
        if (used_scoring_cap_6 and max_per_domain_fallback and max_per_domain_fallback > 0)
        else max_per_domain_fallback
    )

    target_domains = _expand_with_hk_domains(domains[:3], only_resolvable_hk=only_resolvable_hk)

    for dom in target_domains:
        rule_info = _inspect_domain_rule(cur, dom)
        rule_infos.append({"domain": dom, **rule_info})

        status_lower = str(rule_info.get("domain_status") or "").strip().lower()
        sample_cnt = int(rule_info.get("sample_count") or 0)
        dom_patterns = _split_pattern_items(rule_info.get("pattern"))
        rule_source = rule_info.get("rule_source")

        if _is_catch_all_or_outlook_protected(status_lower):
            if rule_source == "domain_own" and sample_cnt > 0 and dom_patterns:
                prefs = dom_patterns
                cap_n = rule_cap
                limit_n = effective_limit
            else:
                prefs = _fetch_null_pattern_items(cur, null_pattern_limit=1)[:1]
                cap_n = 1
                limit_n = 1
        else:
            prefs = _get_domain_preferred_patterns(
                cur, dom, null_pattern_limit=null_pattern_limit, max_rule_cap=rule_cap
            )
            cap_n = rule_cap
            limit_n = effective_limit

        cands = generate_candidate_emails(
            full_name,
            dom,
            max_candidates=limit_n,
            pref_patterns=prefs,
            strict_rule_cap=cap_n,
        )
        for c in cands:
            if c not in seen_emails:
                seen_emails.add(c)
                all_cands.append(c)

        if rule_source == "domain_own" and rule_info.get("pattern"):
            pattern_tags.append(f"{dom}:{rule_info['pattern']}(n={sample_cnt})")
        elif rule_source == "null_template" and rule_info.get("pattern"):
            tag_prefix = "null_1" if _is_catch_all_or_outlook_protected(status_lower) else "null"
            pattern_tags.append(f"{dom}:{tag_prefix}:{rule_info['pattern']}(n={sample_cnt})")
        else:
            pattern_tags.append(f"{dom}:apac_top_templates")

    pat_disp = " | ".join(pattern_tags) if pattern_tags else "apac_top_templates"
    return all_cands, rule_infos, pat_disp


def _parse_rows_from_upload_bytes(raw_bytes: bytes):
    headers: List[str] = []
    rows_data: List[Dict[str, str]] = []
    if raw_bytes[:2] == b"PK":
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        ws = wb.active
        all_rows = list(ws.iter_rows(values_only=True))
        if not all_rows:
            return headers, rows_data
        headers = [str(h).strip() if h is not None else f"col_{i}" for i, h in enumerate(all_rows[0])]
        for r in all_rows[1:]:
            if not any(r):
                continue
            rows_data.append({headers[i]: (str(r[i]).strip() if i < len(r) and r[i] is not None else "") for i in range(len(headers))})
        return headers, rows_data

    text = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "latin1"):
        try:
            text = raw_bytes.decode(enc)
            break
        except Exception:
            continue
    if text is None:
        raise ValueError("无法识别文件编码，请使用 UTF-8 或 Excel 格式")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    reader = csv.DictReader(io.StringIO(text))
    headers = list(reader.fieldnames or [])
    for r in reader:
        rows_data.append({k: (v.strip() if isinstance(v, str) else "") for k, v in r.items() if k is not None})
    return headers, rows_data


async def _process_batch_rows_async(database_url: str, headers: List[str], rows_data: List[Dict[str, Any]], max_candidates: int, batch_id: Optional[str] = None, null_pattern_limit: Any = 10):
    out_headers = list(headers)
    for extra_col in ["resolved_domain", "email", "matched_pattern", "domain_status"]:
        if extra_col not in out_headers:
            out_headers.append(extra_col)

    generated_rows: List[Dict[str, Any]] = []
    combined_items: List[Dict[str, Any]] = []
    stats = {"total": 0, "generated": 0, "rule_matched": 0, "web_searched": 0, "not_found": 0}
    total_rows = len(rows_data)

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            for idx, row in enumerate(rows_data, start=1):
                stats["total"] += 1
                full_name, raw_dom = _extract_row_name_and_domain(row)
                company = _extract_company_from_row(row)
                row_out = dict(row)

                if batch_id:
                    with _GEN_BATCH_LOCK:
                        rec = _GEN_BATCHES.get(batch_id)
                        if rec:
                            rec["status"] = "running"
                            rec["current_item"] = full_name or company or raw_dom or f"第 {idx} 行"
                            rec["updated_at"] = datetime.now(BJ_TZ).isoformat()

                if not full_name:
                    stats["not_found"] += 1
                    row_out.update({
                        "resolved_domain": "",
                        "email": "",
                        "matched_pattern": "缺少高管姓名",
                        "domain_status": "skipped",
                    })
                    generated_rows.append(row_out)
                    combined_items.append({
                        **row,
                        "ok": False,
                        "full_name": "",
                        "company": company or "-",
                        "resolved_domain": "",
                        "domain_status": "skipped",
                        "matched_pattern": "缺少高管姓名",
                        "email": "",
                    })
                else:
                    domains, resolve_source, used_scoring_cap_6 = await resolve_target_domains_with_mode(
                        cur, raw_dom, company, database_url=database_url
                    )
                    if not domains:
                        stats["not_found"] += 1
                        row_out.update({
                            "resolved_domain": "未检测到该域名",
                            "email": "",
                            "matched_pattern": "未检测到该域名",
                            "domain_status": "domain_not_found",
                        })
                        generated_rows.append(row_out)
                        combined_items.append({
                            **row,
                            "ok": False,
                            "full_name": full_name,
                            "company": company or "-",
                            "resolved_domain": "未检测到该域名",
                            "domain_status": "domain_not_found",
                            "matched_pattern": "未检测到该域名",
                            "email": "",
                        })
                    else:
                        if resolve_source == "web_searched":
                            stats["web_searched"] += 1

                        cands, rule_infos, pat_disp = _generate_for_domains(
                            cur,
                            full_name,
                            domains,
                            null_pattern_limit=null_pattern_limit,
                            max_per_domain_fallback=max_candidates if max_candidates and max_candidates > 0 else 100,
                            used_scoring_cap_6=used_scoring_cap_6,
                        )
                        if any(r.get("known") and r.get("pattern") for r in rule_infos):
                            stats["rule_matched"] += 1

                        src_tag = {"input_domain": "表格自带", "db_matched": "库匹配", "web_searched": "联网检索", "品牌直连": "品牌直连"}.get(resolve_source, resolve_source)
                        dom_disp = "; ".join(f"{d} ({src_tag})" if src_tag else d for d in domains)
                        status_disp = "; ".join(str(r.get("domain_status") or "normal") for r in rule_infos)
                        joined = ";".join(cands)

                        row_out.update({
                            "resolved_domain": dom_disp,
                            "email": joined,
                            "matched_pattern": pat_disp,
                            "domain_status": status_disp,
                        })
                        if cands:
                            stats["generated"] += 1
                        generated_rows.append(row_out)
                        combined_items.append({
                            **row,
                            "ok": len(cands) > 0,
                            "full_name": full_name,
                            "company": company or "-",
                            "resolved_domain": dom_disp,
                            "domain_status": status_disp,
                            "matched_pattern": pat_disp,
                            "email": joined,
                        })

                if batch_id:
                    with _GEN_BATCH_LOCK:
                        rec = _GEN_BATCHES.get(batch_id)
                        if rec:
                            rec["processed"] = idx
                            rec["progress_pct"] = int(idx / total_rows * 100) if total_rows > 0 else 100
                            rec["stats"] = dict(stats)
                            rec["items"] = list(combined_items)
                            rec["updated_at"] = datetime.now(BJ_TZ).isoformat()

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=out_headers)
    writer.writeheader()
    for r in generated_rows:
        writer.writerow({h: r.get(h, "") for h in out_headers})
    csv_text = buf.getvalue()
    fname = f"generated_candidates_{datetime.now().strftime('%H%M%S')}.csv"

    if batch_id:
        with _GEN_BATCH_LOCK:
            rec = _GEN_BATCHES.get(batch_id)
            if rec:
                rec["status"] = "completed"
                rec["current_item"] = ""
                rec["progress_pct"] = 100
                rec["stats"] = dict(stats)
                rec["items"] = list(combined_items)
                rec["csv_content"] = csv_text
                rec["filename"] = fname
                rec["updated_at"] = datetime.now(BJ_TZ).isoformat()

    return {
        "ok": True,
        "stats": stats,
        "preview": generated_rows[:15],
        "items": combined_items,
        "csv_content": csv_text,
        "filename": fname,
    }


def _run_batch_thread(database_url: str, batch_id: str, headers: List[str], rows_data: List[Dict[str, Any]], max_candidates: int, null_pattern_limit: Any = 10):
    try:
        asyncio.run(_process_batch_rows_async(database_url, headers, rows_data, max_candidates, batch_id=batch_id, null_pattern_limit=null_pattern_limit))
    except Exception as exc:
        with _GEN_BATCH_LOCK:
            rec = _GEN_BATCHES.get(batch_id)
            if rec:
                rec["status"] = "failed"
                rec["error"] = str(exc)
                rec["updated_at"] = datetime.now(BJ_TZ).isoformat()


def _snapshot_batch(rec: Dict[str, Any], include_items: bool = True) -> Dict[str, Any]:
    out = {k: v for k, v in rec.items() if k != "items"}
    if include_items:
        out["items"] = list(rec.get("items") or [])
    return out


def register_mode2_routes(app, database_url: str, check_auth_fn):
    router = APIRouter(tags=["mode2_generate"])

    @router.post("/api/generate-candidates")
    async def api_generate_candidates(
        payload: dict,
        x_access_token: Optional[str] = Header(None),
    ):
        check_auth_fn(x_access_token)
        full_name = str(payload.get("full_name", "")).strip()
        company = str(payload.get("company", "")).strip()
        raw_domain = str(payload.get("domain", "")).strip()
        max_candidates = min(max(int(payload.get("max_candidates", 50)), 1), 100)

        if not full_name:
            raise HTTPException(status_code=400, detail="请填写【高管全名】")
        if not raw_domain and not company:
            raise HTTPException(status_code=400, detail="请至少填写【公司名称】或【企业域名】其中一项")

        with psycopg.connect(database_url) as conn:
            with conn.cursor() as cur:
                domains, resolve_source, used_scoring_cap_6 = await resolve_target_domains_with_mode(
                    cur, raw_domain, company, database_url=database_url
                )
                if not domains:
                    raise HTTPException(status_code=404, detail="未检测到该域名")

                candidates, rule_infos, _ = _generate_for_domains(
                    cur,
                    full_name,
                    domains,
                    null_pattern_limit=10,
                    max_per_domain_fallback=max_candidates,
                    used_scoring_cap_6=used_scoring_cap_6,
                )
                primary_rule = rule_infos[0] if rule_infos else {
                    "known": False,
                    "pattern": None,
                    "sample_count": 0,
                    "confidence": 0.0,
                    "domain_status": "unknown",
                }

        return {
            "ok": True,
            "full_name": full_name,
            "company": company,
            "domain": domains[0],
            "domains": domains,
            "resolve_source": resolve_source,
            "rule_info": primary_rule,
            "candidates": candidates,
            "joined_emails": ";".join(candidates),
        }

    @router.post("/api/generate-batch-csv")
    async def api_generate_batch_csv(
        file: UploadFile = File(...),
        max_candidates: int = Form(6),
        x_access_token: Optional[str] = Header(None),
    ):
        check_auth_fn(x_access_token)
        raw_bytes = await file.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="上传文件为空")
        max_c = min(max(int(max_candidates), 1), 10)
        try:
            headers, rows_data = _parse_rows_from_upload_bytes(raw_bytes)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        if not rows_data:
            raise HTTPException(status_code=400, detail="未解析到有效数据行")
        return await _process_batch_rows_async(database_url, headers, rows_data, max_c, batch_id=None)

    @router.post("/api/gen-batches")
    async def api_create_gen_batch(
        file: Optional[UploadFile] = File(None),
        max_candidates: int = Form(50),
        null_pattern_limit: str = Form("10"),
        payload: Optional[Dict[str, Any]] = Body(default=None),
        x_access_token: Optional[str] = Header(None),
    ):
        check_auth_fn(x_access_token)
        raw_lim = str(null_pattern_limit if null_pattern_limit is not None else "10").strip().lower()
        if raw_lim == "all":
            norm_lim = "all"
            max_c = 200
        else:
            try:
                n_val = int(raw_lim)
                norm_lim = str(n_val) if n_val > 0 else "10"
            except Exception:
                norm_lim = "10"
            max_c = min(max(int(max_candidates or 50), 1), 200)
        source_file = "batch_candidates.csv"
        headers: List[str] = []
        rows_data: List[Dict[str, Any]] = []

        if file is not None and file.filename:
            raw = await file.read()
            if not raw:
                raise HTTPException(status_code=400, detail="上传文件为空")
            source_file = file.filename
            try:
                headers, rows_data = _parse_rows_from_upload_bytes(raw)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
        elif payload and isinstance(payload.get("rows"), list):
            source_file = str(payload.get("source_file") or "batch_candidates.csv")
            rows_data = payload["rows"]
            max_c = min(max(int(payload.get("max_candidates", max_c)), 1), 10)
            if rows_data and isinstance(rows_data[0], dict):
                headers = list(rows_data[0].keys())

        if not rows_data:
            raise HTTPException(status_code=400, detail="未解析到有效数据行")

        batch_id = f"gen_{datetime.now(BJ_TZ).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        now_iso = datetime.now(BJ_TZ).isoformat()
        record = {
            "batch_id": batch_id,
            "source_file": source_file,
            "created_at": now_iso,
            "updated_at": now_iso,
            "status": "queued",
            "total": len(rows_data),
            "processed": 0,
            "progress_pct": 0,
            "current_item": "",
            "error": "",
            "stats": {"total": len(rows_data), "generated": 0, "rule_matched": 0, "web_searched": 0, "not_found": 0},
            "items": [],
            "csv_content": "",
            "filename": f"{batch_id}.csv",
        }
        with _GEN_BATCH_LOCK:
            _GEN_BATCHES[batch_id] = record
            if len(_GEN_BATCHES) > MAX_GEN_BATCHES:
                for k, _ in sorted(_GEN_BATCHES.items(), key=lambda kv: kv[1]["created_at"])[:-MAX_GEN_BATCHES]:
                    del _GEN_BATCHES[k]

        threading.Thread(target=_run_batch_thread, args=(database_url, batch_id, headers, rows_data, max_c, norm_lim), daemon=True).start()
        return {"ok": True, **_snapshot_batch(record, include_items=False)}

    @router.get("/api/gen-batches")
    async def api_list_gen_batches(x_access_token: Optional[str] = Header(None)):
        check_auth_fn(x_access_token)
        with _GEN_BATCH_LOCK:
            batches = sorted(_GEN_BATCHES.values(), key=lambda x: x["created_at"], reverse=True)
            return {"ok": True, "batches": [_snapshot_batch(b, include_items=False) for b in batches]}

    @router.get("/api/gen-batches/{batch_id}")
    async def api_get_gen_batch(batch_id: str, x_access_token: Optional[str] = Header(None)):
        check_auth_fn(x_access_token)
        with _GEN_BATCH_LOCK:
            rec = _GEN_BATCHES.get(batch_id)
            if not rec:
                raise HTTPException(status_code=404, detail="批次不存在")
            return {"ok": True, **_snapshot_batch(rec, include_items=True)}

    app.include_router(router)
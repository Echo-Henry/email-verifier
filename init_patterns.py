import json
import os
from datetime import datetime, timedelta, timezone
import psycopg

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://postgres:postgres@127.0.0.1:5432/email_cache",
)
BJ_TZ = timezone(timedelta(hours=8))

DDL_PATTERNS = """
CREATE TABLE IF NOT EXISTS domain_patterns (
    domain VARCHAR(255) PRIMARY KEY,
    pattern VARCHAR(64) NOT NULL,
    sample_count INTEGER NOT NULL DEFAULT 1,
    confidence NUMERIC(4,2) NOT NULL DEFAULT 0.80,
    domain_status VARCHAR(32) NOT NULL DEFAULT 'normal',
    sample_emails JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_domain_patterns_updated
ON domain_patterns (updated_at DESC);
"""

def infer_from_local(local: str):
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

def main():
    now = datetime.now(BJ_TZ)
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            # 1. 创建规则库表
            cur.execute(DDL_PATTERNS)

            # 2. 从历史 email_verification_cache 回溯沉淀规则与熔断状态
            cur.execute("SELECT email, verify_status FROM email_verification_cache")
            rows = cur.fetchall()

            safe_learned = 0
            circuit_learned = 0

            for email, status in rows:
                if "@" not in email:
                    continue
                local, domain = email.lower().strip().split("@", 1)

                if status == "safe":
                    pat = infer_from_local(local)
                    if pat:
                        cur.execute(
                            """
                            INSERT INTO domain_patterns (domain, pattern, sample_count, confidence, domain_status, sample_emails, updated_at)
                            VALUES (%s, %s, 1, 0.80, 'normal', %s::jsonb, %s)
                            ON CONFLICT (domain) DO UPDATE SET
                                sample_count = domain_patterns.sample_count + 1,
                                confidence = LEAST(0.99, 0.80 + (domain_patterns.sample_count + 1) * 0.05),
                                domain_status = 'normal',
                                updated_at = EXCLUDED.updated_at
                            """,
                            (domain, pat, json.dumps([email]), now),
                        )
                        safe_learned += 1
                elif status in ("catch_all_risky", "outlook_protected"):
                    cur.execute(
                        """
                        INSERT INTO domain_patterns (domain, pattern, sample_count, confidence, domain_status, updated_at)
                        VALUES (%s, '{first}.{last}', 0, 0.50, %s, %s)
                        ON CONFLICT (domain) DO NOTHING
                        """,
                        (domain, status, now),
                    )
                    circuit_learned += 1

        conn.commit()
    print(f"✅ domain_patterns 建表及存量回溯完成！沉淀有效规则 {safe_learned} 条，预置域名熔断 {circuit_learned} 条。")

if __name__ == "__main__":
    main()

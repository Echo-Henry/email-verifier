import csv
import os
from datetime import datetime, timezone
import psycopg

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://postgres:postgres@127.0.0.1:5432/email_cache"
)
CSV_FILE = "verified_leads.csv"

# 1. 邮箱验证缓存表（按单邮箱存储，支持 365 天有效期判定与时间戳刷新）
# 2. 批次任务历史表（全局任务队列与结果持久化）
DDL_SQL = """
CREATE TABLE IF NOT EXISTS email_verification_cache (
    email VARCHAR(255) PRIMARY KEY,
    verify_status VARCHAR(64) NOT NULL,
    is_catch_all BOOLEAN NOT NULL DEFAULT FALSE,
    mx_records TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_email_cache_updated_at
ON email_verification_cache (updated_at);

CREATE TABLE IF NOT EXISTS batch_tasks (
    task_id VARCHAR(64) PRIMARY KEY,
    filename VARCHAR(255) NOT NULL,
    status VARCHAR(32) NOT NULL,           -- queued / running / completed / failed
    total_rows INTEGER NOT NULL DEFAULT 0,
    processed_rows INTEGER NOT NULL DEFAULT 0,
    pending_probe_rows INTEGER NOT NULL DEFAULT 0,
    cache_hit_rows INTEGER NOT NULL DEFAULT 0,
    stats_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    out_fields JSONB NOT NULL DEFAULT '[]'::jsonb,
    result_csv_path TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_batch_tasks_created_at
ON batch_tasks (created_at DESC);
"""


def parse_bool(val: str) -> bool:
    return str(val).strip().lower() in ("true", "1", "yes", "t")


def read_csv_auto_encoding(filepath: str):
    """自动兼容 UTF-8 / GB18030 / GBK 编码"""
    for enc in ("utf-8-sig", "gb18030", "gbk"):
        try:
            with open(filepath, "r", encoding=enc) as f:
                return list(csv.DictReader(f))
        except UnicodeDecodeError:
            continue
    raise ValueError("无法识别 CSV 文件编码，请检查文件是否损坏。")


def main():
    print("1. 正在连接 PostgreSQL 并初始化数据表...")
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(DDL_SQL)
        conn.commit()
    print("   数据表 email_verification_cache 与 batch_tasks 创建成功！")

    if not os.path.exists(CSV_FILE):
        print(f"未在当前目录找到 {CSV_FILE}，跳过历史数据导入。")
        return

    print(f"2. 正在解析历史验证结果文件 {CSV_FILE}...")
    rows = read_csv_auto_encoding(CSV_FILE)
    records = {}

    for row in rows:
        status = (row.get("verify_status") or "").strip()
        if not status or status in ("empty", "skip_aggregator_domain") or status.startswith("error"):
            continue

        # 优先读取 verified_email 列；若该行为 invalid（verified_email 为空），则从 domain 列提取唯一邮箱
        target_email = (row.get("verified_email") or "").strip().lower()
        if not target_email:
            raw_domain = (row.get("domain") or "").strip().lower()
            candidates = [e.strip() for e in raw_domain.replace("；", ";").split(";") if "@" in e]
            if len(candidates) == 1:
                target_email = candidates[0]

        if not target_email or "@" not in target_email:
            continue

        is_catch_all = parse_bool(row.get("is_catch_all", "False"))
        mx_records = (row.get("mx_records") or "").strip()

        records[target_email] = (
            target_email,
            status,
            is_catch_all,
            mx_records,
            datetime.now(timezone.utc),
        )

    upsert_sql = """
    INSERT INTO email_verification_cache (email, verify_status, is_catch_all, mx_records, updated_at)
    VALUES (%s, %s, %s, %s, %s)
    ON CONFLICT (email) DO UPDATE SET
        verify_status = EXCLUDED.verify_status,
        is_catch_all = EXCLUDED.is_catch_all,
        mx_records = EXCLUDED.mx_records,
        updated_at = EXCLUDED.updated_at;
    """

    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.executemany(upsert_sql, list(records.values()))
        conn.commit()

    print(f"3. 导入完成！共成功写入/更新 {len(records)} 条独立邮箱历史缓存记录。")


if __name__ == "__main__":
    main()

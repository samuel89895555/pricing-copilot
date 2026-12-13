"""
数据层: 从 CSV 建 SQLite, 并提供带权限过滤的查询。

每个查询函数都要求传入 User, 国家过滤写在 SQL 里。
不能看成本的角色, 成本和毛利列在返回前就被删掉。
"""

import csv
import sqlite3
from pathlib import Path

from .auth import User

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "pricing.db"

SCHEMA = """
DROP TABLE IF EXISTS products;
DROP TABLE IF EXISTS pricing;

CREATE TABLE products (
    sku      TEXT PRIMARY KEY,
    name     TEXT NOT NULL,
    category TEXT NOT NULL,
    brand    TEXT NOT NULL,
    tier     TEXT NOT NULL
);

CREATE TABLE pricing (
    sku        TEXT NOT NULL,
    country    TEXT NOT NULL,
    month      TEXT NOT NULL,
    list_price REAL NOT NULL,
    net_price  REAL NOT NULL,
    unit_cost  REAL NOT NULL,
    qty        INTEGER NOT NULL,
    PRIMARY KEY (sku, country, month)
);

CREATE INDEX idx_pricing_country_month ON pricing (country, month);
CREATE INDEX idx_pricing_sku ON pricing (sku);

-- 数据源 2: 采购系统的成本变更公告。事件粒度, 不是月度快照。
DROP TABLE IF EXISTS cost_changes;
CREATE TABLE cost_changes (
    change_id      TEXT PRIMARY KEY,
    supplier       TEXT NOT NULL,
    sku            TEXT NOT NULL,
    country        TEXT NOT NULL,
    old_cost       REAL NOT NULL,
    new_cost       REAL NOT NULL,
    pct_change     REAL NOT NULL,
    announced_date TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    reason         TEXT
);
CREATE INDEX idx_cc_country ON cost_changes (country, effective_date);

-- 数据源 3: 竞品价格。覆盖不全, 带采集日期和匹配置信度。
DROP TABLE IF EXISTS competitor_prices;
CREATE TABLE competitor_prices (
    sku              TEXT NOT NULL,
    country          TEXT NOT NULL,
    competitor       TEXT NOT NULL,
    competitor_sku   TEXT,
    competitor_price REAL NOT NULL,
    collected_date   TEXT NOT NULL,
    match_confidence REAL NOT NULL
);
CREATE INDEX idx_cp_country ON competitor_prices (country, sku);
"""

COST_COLUMNS = {"unit_cost", "gross_margin", "margin_pct", "cogs",
                "cost_change_pct", "gm_eur", "impact_eur"}


EXPECTED_TABLES = {"products", "pricing", "cost_changes", "competitor_prices"}


def _schema_is_current() -> bool:
    """旧的 .db 可能缺新加的表。缺了就重建, 不要让调用方拿到一半的数据。"""
    try:
        conn = sqlite3.connect(DB_PATH)
        have = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        conn.close()
    except sqlite3.Error:
        return False
    return EXPECTED_TABLES <= have


def build_db(force: bool = False) -> Path:
    """从 CSV 重建数据库。表结构过期会自动重建。"""
    if DB_PATH.exists() and not force and _schema_is_current():
        return DB_PATH

    products_csv = DATA_DIR / "products.csv"
    pricing_csv = DATA_DIR / "pricing.csv"
    if not products_csv.exists():
        raise FileNotFoundError("先运行 python data/generate.py 生成数据")

    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)

    with open(products_csv, encoding="utf-8") as f:
        rows = [(r["sku"], r["name"], r["category"], r["brand"], r["tier"])
                for r in csv.DictReader(f)]
    conn.executemany("INSERT INTO products VALUES (?,?,?,?,?)", rows)

    with open(pricing_csv, encoding="utf-8") as f:
        rows = [(r["sku"], r["country"], r["month"], float(r["list_price"]),
                 float(r["net_price"]), float(r["unit_cost"]), int(r["qty"]))
                for r in csv.DictReader(f)]
    conn.executemany("INSERT INTO pricing VALUES (?,?,?,?,?,?,?)", rows)

    cc_csv = DATA_DIR / "supplier_cost_changes.csv"
    if cc_csv.exists():
        with open(cc_csv, encoding="utf-8") as f:
            rows = [(r["change_id"], r["supplier"], r["sku"], r["country"],
                     float(r["old_cost"]), float(r["new_cost"]),
                     float(r["pct_change"]), r["announced_date"],
                     r["effective_date"], r["reason"])
                    for r in csv.DictReader(f)]
        conn.executemany("INSERT INTO cost_changes VALUES (?,?,?,?,?,?,?,?,?,?)", rows)

    cp_csv = DATA_DIR / "competitor_prices.csv"
    if cp_csv.exists():
        with open(cp_csv, encoding="utf-8") as f:
            rows = [(r["sku"], r["country"], r["competitor"], r["competitor_sku"],
                     float(r["competitor_price"]), r["collected_date"],
                     float(r["match_confidence"]))
                    for r in csv.DictReader(f)]
        conn.executemany("INSERT INTO competitor_prices VALUES (?,?,?,?,?,?,?)", rows)

    conn.commit()
    conn.close()
    return DB_PATH


def connect() -> sqlite3.Connection:
    build_db()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def redact(rows: list[dict], user: User) -> list[dict]:
    """不能看成本的角色, 把成本相关的列去掉。"""
    if user.can_see_cost:
        return rows
    return [{k: v for k, v in r.items() if k not in COST_COLUMNS} for r in rows]


def run(user: User, sql: str, params: tuple = (),
        countries: list[str] | None = None) -> list[dict]:
    """
    执行查询。SQL 里必须带一个 {country_filter} 占位符,
    由本函数按用户权限填上, 调用方无法绕过。
    """
    allowed = countries if countries is not None else list(user.countries)
    allowed = [c for c in allowed if user.allows(c)]
    if not allowed:
        return []

    placeholders = ",".join("?" for _ in allowed)
    sql = sql.replace("{country_filter}", f"p.country IN ({placeholders})")

    conn = connect()
    try:
        cur = conn.execute(sql, tuple(allowed) + params)
        rows = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()
    return redact(rows, user)


def available_months() -> list[str]:
    conn = connect()
    try:
        cur = conn.execute("SELECT DISTINCT month FROM pricing ORDER BY month")
        return [r["month"] for r in cur.fetchall()]
    finally:
        conn.close()


def categories() -> list[str]:
    conn = connect()
    try:
        cur = conn.execute("SELECT DISTINCT category FROM products ORDER BY category")
        return [r["category"] for r in cur.fetchall()]
    finally:
        conn.close()

from typing import Optional, List, Dict
from datetime import date, timedelta
from math import ceil
from sqlalchemy import create_engine, text
from pydantic_settings import BaseSettings, SettingsConfigDict
import pandas as pd
import logging

log = logging.getLogger(__name__)


class DBSettings(BaseSettings):
    database_url: str
    student_name: str

    model_config = SettingsConfigDict(
        env_file=".env", case_sensitive=False, extra="ignore"
    )


settings = DBSettings()
engine = create_engine(settings.database_url)

SCHEMA = "ai_engineer3"
ARTICLES_TABLE = f'"{SCHEMA}".articles_{settings.student_name}'
ATTRITION_TABLE_NAME = f"raw_attrition_{settings.student_name}"
ATTRITION_TABLE = f'"{SCHEMA}".{ATTRITION_TABLE_NAME}'


def init_db():
    """Create tables and indexes if they don't exist."""
    ddl = f"""
    CREATE TABLE IF NOT EXISTS {ARTICLES_TABLE} (
        id           SERIAL PRIMARY KEY,
        title        TEXT NOT NULL,
        url          TEXT UNIQUE NOT NULL,
        source       TEXT NOT NULL,
        content      TEXT,
        published_at TIMESTAMP,
        scraped_at   TIMESTAMP DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_articles_source
        ON {ARTICLES_TABLE}(source);
    CREATE INDEX IF NOT EXISTS idx_articles_published
        ON {ARTICLES_TABLE}(published_at DESC);
    """
    with engine.begin() as conn:
        conn.execute(text(ddl))
    log.info("Database ready. Table: %s", ARTICLES_TABLE)


def save_articles(df: pd.DataFrame) -> int:
    """Insert articles with ON CONFLICT — safe to re-run."""
    if df.empty:
        log.warning("DataFrame kosong, tidak ada yang di-insert.")
        return 0

    inserted = 0
    with engine.begin() as conn:
        for _, row in df.iterrows():
            result = conn.execute(
                text(f"""
                    INSERT INTO {ARTICLES_TABLE}
                        (title, url, source, content, published_at)
                    VALUES
                        (:title, :url, :source, :content, :published_at)
                    ON CONFLICT (url) DO NOTHING
                """),
                {
                    "title": row["title"],
                    "url": row["url"],
                    "source": row["source"],
                    "content": row["content"],
                    "published_at": (
                        row["published_at"] if pd.notna(row["published_at"]) else None
                    ),
                },
            )
            inserted += result.rowcount

    log.info("Insert selesai: %d baru dari %d record.", inserted, len(df))
    return inserted


def count_articles() -> int:
    """Count total articles in DB."""
    with engine.connect() as conn:
        result = conn.execute(text(f"SELECT COUNT(*) FROM {ARTICLES_TABLE}"))
        return int(result.scalar() or 0)


def count_articles_by_source() -> Dict[str, int]:
    """
    Hitung jumlah artikel per source.
    Return contoh: {"bbc": 50, "nytimes": 30, "books.toscrape": 200}
    """
    with engine.connect() as conn:
        result = (
            conn.execute(
                text(
                    f"SELECT source, COUNT(*) AS cnt FROM {ARTICLES_TABLE} "
                    "GROUP BY source ORDER BY cnt DESC"
                )
            )
            .mappings()
            .all()
        )
        return {row["source"]: int(row["cnt"]) for row in result}


def get_articles(
    source: Optional[str] = None,
    title: Optional[str] = None,
    limit: int = 20,
) -> List[Dict]:
    """
    Cari articles dengan optional filter source dan title.

    Contoh pemanggilan:
      get_articles(source="bbc", limit=5)           → artikel BBC saja
      get_articles(title="python", limit=10)         → judul mgengandung "python"
      get_articles(source="bbc", title="AI", limit=5) → BBC + judul ada "AI"
    """
    # TODO 19: Bangun query SELECT secara dinamis berdasarkan parameter
    #
    # Hint:
    #   - Mulai dengan: query = f"SELECT * FROM {ARTICLES_TABLE} WHERE 1=1"
    #   - Jika source ada:   tambah " AND source = :source"
    #   - Jika title ada:    tambah " AND title ILIKE :title"
    #     (ILIKE = case-insensitive LIKE di PostgreSQL)
    #     params["title"] = f"%{title}%"   ← wildcard di kedua sisi
    #   - Akhiri dengan: ORDER BY published_at DESC NULLS LAST LIMIT :limit
    #   - Execute dengan parameterized query (JANGAN string format untuk values!)
    #   - Return list of dicts: [dict(r) for r in rows]
    query = f"SELECT * FROM {ARTICLES_TABLE} WHERE 1=1"
    params: dict = {}

    if source:
        query += " AND source = :source"
        params["source"] = source.lower()

    if title:
        query += " AND title ILIKE :title"
        params["title"] = f"%{title}%"

    query += " ORDER BY published_at DESC NULLS LAST LIMIT :limit"
    params["limit"] = limit

    with engine.connect() as conn:
        rows = conn.execute(text(query), params).mappings().all()
        return [dict(r) for r in rows]


def get_article_by_id(article_id: int) -> Optional[Dict]:
    """Get single article by ID. Return None jika tidak ditemukan."""
    # TODO 20: SELECT * FROM ... WHERE id = :id
    #
    # Hint:
    #   with engine.connect() as conn:
    #       row = conn.execute(
    #           text(f"SELECT * FROM {ARTICLES_TABLE} WHERE id = :id"),
    #           {"id": article_id},
    #       ).mappings().first()
    #   return dict(row) if row else None
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(f"SELECT * FROM {ARTICLES_TABLE} WHERE id = :id"),
                {"id": article_id},
            )
            .mappings()
            .first()
        )
    return dict(row) if row else None


def get_attrition_summary() -> Dict:
    """
    Overall stats: total karyawan, jumlah & rate attrition.
    Return contoh: {"total_employees": 1470, "attrition_yes": 237, ...}
    """
    with engine.connect() as conn:
        row = conn.execute(text(f"""
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE "Attrition" = 'Yes') AS attrition_yes
            FROM {ATTRITION_TABLE}
            """)).mappings().one()
    total = int(row["total"])
    attrition_yes = int(row["attrition_yes"])
    return {
        "total_employees": total,
        "attrition_yes": attrition_yes,
        "attrition_no": total - attrition_yes,
        "attrition_rate": round(attrition_yes / total, 4) if total else 0.0,
    }


def get_attrition_by_department() -> List[Dict]:
    """
    Attrition rate + avg income per department.
    Ini gabungan query 1 & 2 dari transform_attrition.sql Session 9.
    """
    # TODO 22: Tulis query GROUP BY Department dengan:
    #          - COUNT(*) AS total
    #          - COUNT(*) FILTER (WHERE "Attrition" = 'Yes') AS attrition_count
    #          - attrition_rate (count_yes / total)
    #          - AVG("MonthlyIncome") AS avg_income
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT
                "Department",
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE "Attrition" = 'Yes') AS attrition_count,
                ROUND(
                    COUNT(*) FILTER (WHERE "Attrition" = 'Yes')::numeric / COUNT(*), 4
                ) AS attrition_rate,
                ROUND(AVG("MonthlyIncome")::numeric, 2) AS avg_income
            FROM {ATTRITION_TABLE}
            GROUP BY "Department"
            ORDER BY attrition_rate DESC;
            """)).mappings().all()
    return [dict(r) for r in rows]


def get_attrition_by_tenure() -> List[Dict]:
    """
    Attrition by tenure bucket.
    Ini query 3 dari transform_attrition.sql Session 9.
    """
    # TODO 23: Gunakan CASE WHEN untuk bucket tenure, lalu GROUP BY
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT
                CASE
                    WHEN "YearsAtCompany" < 2 THEN '1. new (<2y)'
                    WHEN "YearsAtCompany" < 5 THEN '2. mid (2-5y)'
                    ELSE '3. veteran (5y+)'
                END AS tenure_bucket,
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE "Attrition" = 'Yes') AS attrition_count,
                ROUND(
                    COUNT(*) FILTER (WHERE "Attrition" = 'Yes')::numeric / COUNT(*), 4
                ) AS attrition_rate
            FROM {ATTRITION_TABLE}
            GROUP BY tenure_bucket
            ORDER BY tenure_bucket;
            """)).mappings().all()
    return [dict(r) for r in rows]


def get_attrition_by_overtime() -> List[Dict]:
    """
    Attrition by overtime status.
    Ini query 4 dari transform_attrition.sql Session 9.
    """
    # TODO 24: GROUP BY "OverTime" dengan COUNT dan FILTER
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT
                "OverTime",
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE "Attrition" = 'Yes') AS attrition_count,
                ROUND(
                    COUNT(*) FILTER (WHERE "Attrition" = 'Yes')::numeric / COUNT(*), 4
                ) AS attrition_rate
            FROM {ATTRITION_TABLE}
            GROUP BY "OverTime"
            ORDER BY "OverTime";
            """)).mappings().all()
    return [dict(r) for r in rows]


def get_top_earners_by_department(limit_per_dept: int = 5) -> List[Dict]:
    """
    Top earners per department menggunakan RANK() window function.
    Ini query 5 dari transform_attrition.sql Session 9.
    """
    # TODO 25: Gunakan subquery dengan RANK() OVER (PARTITION BY ... ORDER BY ...)
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(f"""
            WITH ranked AS (
                SELECT
                    "EmployeeNumber",
                    "Department",
                    "JobRole",
                    "MonthlyIncome",
                    "Attrition",
                    RANK() OVER (
                        PARTITION BY "Department"
                        ORDER BY "MonthlyIncome" DESC
                    ) AS income_rank
                FROM {ATTRITION_TABLE}
            )
            SELECT *
            FROM ranked
            WHERE income_rank <= :limit_per_dept
            ORDER BY "Department", income_rank
            """),
                {"limit_per_dept": limit_per_dept},
            )
            .mappings()
            .all()
        )
    return [dict(r) for r in rows]


# ================================================================
# MINI PROJECT 2 — TASK 1: Article search with pagination
# ================================================================
def search_articles(
    source: Optional[str] = None,
    title: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    page: int = 1,
    per_page: int = 10,
) -> Dict:
    """Search articles using optional filters and page-based pagination."""
    filters = ""
    params: Dict = {}

    if source:
        filters += " AND source = :source"
        params["source"] = source.strip().lower()

    if title:
        filters += " AND title ILIKE :title"
        params["title"] = f"%{title.strip()}%"

    if date_from:
        filters += " AND published_at >= :date_from"
        params["date_from"] = date_from

    # Exclusive next-day boundary includes every timestamp on date_to.
    if date_to:
        filters += " AND published_at < :date_to_exclusive"
        params["date_to_exclusive"] = date_to + timedelta(days=1)

    count_query = f"SELECT COUNT(*) FROM {ARTICLES_TABLE} WHERE 1=1" + filters
    data_query = (
        f"SELECT * FROM {ARTICLES_TABLE} WHERE 1=1"
        + filters
        + " ORDER BY published_at DESC NULLS LAST LIMIT :limit OFFSET :offset"
    )

    offset = (page - 1) * per_page
    data_params = {**params, "limit": per_page, "offset": offset}

    with engine.connect() as conn:
        total_items = int(conn.execute(text(count_query), params).scalar() or 0)
        rows = conn.execute(text(data_query), data_params).mappings().all()

    return {
        "data": [dict(row) for row in rows],
        "page": page,
        "per_page": per_page,
        "total_items": total_items,
        "total_pages": ceil(total_items / per_page) if total_items else 0,
    }


# ================================================================
# MINI PROJECT 2 — TASK 3: Department detail
# ================================================================
def get_department_detail(dept_name: str) -> Optional[Dict]:
    """Return department statistics and its three highest-paid employees."""
    with engine.connect() as conn:
        stats = (
            conn.execute(
                text(f"""
                SELECT
                    "Department" AS department,
                    COUNT(*) AS total_employees,
                    COUNT(*) FILTER (WHERE "Attrition" = 'Yes') AS attrition_count,
                    ROUND(
                        COUNT(*) FILTER (WHERE "Attrition" = 'Yes')::numeric
                        / NULLIF(COUNT(*), 0), 4
                    ) AS attrition_rate,
                    ROUND(AVG("MonthlyIncome")::numeric, 2) AS avg_income,
                    MIN("MonthlyIncome") AS min_income,
                    MAX("MonthlyIncome") AS max_income
                FROM {ATTRITION_TABLE}
                WHERE LOWER("Department") = LOWER(:dept_name)
                GROUP BY "Department"
            """),
                {"dept_name": dept_name.strip()},
            )
            .mappings()
            .first()
        )

        if not stats:
            return None

        top_earners = (
            conn.execute(
                text(f"""
                SELECT "EmployeeNumber", "JobRole", "MonthlyIncome"
                FROM {ATTRITION_TABLE}
                WHERE LOWER("Department") = LOWER(:dept_name)
                ORDER BY "MonthlyIncome" DESC
                LIMIT 3
            """),
                {"dept_name": dept_name.strip()},
            )
            .mappings()
            .all()
        )

    result = dict(stats)
    result["top_earners"] = [dict(row) for row in top_earners]
    return result


# ================================================================
# MINI PROJECT 2 — TASK 4: Attrition risk profile
# ================================================================
def get_attrition_risk_profile(limit: int = 20) -> List[Dict]:
    """Employees meeting all three high-risk criteria from the assignment."""
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(f"""
                WITH department_average AS (
                    SELECT
                        "Department",
                        AVG("MonthlyIncome") AS avg_income
                    FROM {ATTRITION_TABLE}
                    GROUP BY "Department"
                )
                SELECT employee.*
                FROM {ATTRITION_TABLE} AS employee
                JOIN department_average AS department
                  ON employee."Department" = department."Department"
                WHERE employee."OverTime" = 'Yes'
                  AND employee."YearsAtCompany" < 3
                  AND employee."MonthlyIncome" < department.avg_income
                ORDER BY employee."MonthlyIncome" ASC
                LIMIT :limit
            """),
                {"limit": limit},
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]

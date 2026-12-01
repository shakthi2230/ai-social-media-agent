import os
from pathlib import Path
from typing import Generator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

BACKEND_ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = Path(os.environ.get("DATABASE_PATH") or BACKEND_ROOT / "company_data.db")
DATABASE_URL = f"sqlite:///{DATABASE_PATH.as_posix()}"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    from app.database.models import Company, Post  # register model metadata

    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)
    # Keep existing SQLite workspaces intact while adding the logo metadata to
    # databases created before company branding was introduced.
    migrations = {
        "companies": {
            "logo_path": "VARCHAR(2048)",
            "logo_status": "VARCHAR(24) NOT NULL DEFAULT 'pending'",
            "logo_error": "TEXT",
            "logo_source_url": "VARCHAR(2048)",
            "problems_solved": "JSON NOT NULL DEFAULT '[]'",
            "process": "JSON NOT NULL DEFAULT '[]'",
        },
        "posts": {
            "logo_applied": "BOOLEAN NOT NULL DEFAULT 0",
            "logo_waived": "BOOLEAN NOT NULL DEFAULT 0",
        },
    }
    with engine.begin() as connection:
        for table, columns in migrations.items():
            existing = {column["name"] for column in inspect(connection).get_columns(table)}
            for name, definition in columns.items():
                if name not in existing:
                    connection.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {definition}'))

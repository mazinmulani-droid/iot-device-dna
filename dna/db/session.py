"""Database connection. Uses DATABASE_URL if set, otherwise the embedded PostgreSQL (pgserver)."""
import logging
import threading
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from .. import config

logging.getLogger("pgserver").setLevel(logging.WARNING)


def embedded_server():
    """Start (or attach to) the embedded PostgreSQL 16 cluster in DATA_HOME/pgdata."""
    import pgserver
    srv = pgserver.get_server(str(config.PGDATA), cleanup_mode=None)
    exists = srv.psql(f"select 1 from pg_database where datname='{config.DB_NAME}';")
    if "(1 row)" not in exists:
        srv.psql(f"create database {config.DB_NAME};")
    return srv


def database_url() -> str:
    if config.DATABASE_URL:
        url = config.DATABASE_URL.strip()
        # hosted providers (Render, Heroku, ...) hand out postgres:// URLs; use the psycopg 3 driver
        for prefix in ("postgres://", "postgresql://", "postgresql+psycopg2://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url
    embedded_server()
    return f"postgresql+psycopg://postgres@/{config.DB_NAME}?host={config.PGDATA}"


_engine = None
_engine_lock = threading.Lock()


def engine():
    """Process-wide engine; created once, thread-safe (API threads race on first use)."""
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                url = database_url()
                if url.startswith("sqlite"):
                    kw = {"connect_args": {"check_same_thread": False}}
                else:
                    connect_args = {} if "connect_timeout" in url else {"connect_timeout": 10}
                    kw = {"pool_pre_ping": True, "pool_size": config.DB_POOL_SIZE,
                          "max_overflow": config.DB_POOL_SIZE, "pool_recycle": 300, "pool_timeout": 10,
                          "connect_args": connect_args}
                _engine = create_engine(url, **kw)
    return _engine


@lru_cache
def _factory():
    return sessionmaker(bind=engine(), expire_on_commit=False)


@contextmanager
def session_scope():
    s = _factory()()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_session():
    """FastAPI dependency."""
    s = _factory()()
    try:
        yield s
    finally:
        s.close()


def ping() -> str:
    with engine().connect() as c:
        if c.dialect.name == "sqlite":
            return "SQLite " + c.execute(text("select sqlite_version()")).scalar()
        return c.execute(text("select version()")).scalar()

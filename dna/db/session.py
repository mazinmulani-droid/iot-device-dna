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
        return config.DATABASE_URL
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
                kw = ({"connect_args": {"check_same_thread": False}} if url.startswith("sqlite")
                      else {"pool_pre_ping": True, "pool_size": 10, "max_overflow": 10})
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

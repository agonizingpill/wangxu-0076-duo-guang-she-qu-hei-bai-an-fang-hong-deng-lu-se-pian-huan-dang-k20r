import os

_DEFAULT_DSN = os.environ.get(
    "ENDURANCE_TEST_DATABASE_URL", "postgresql://wangxu@127.0.0.1:15432/wangxu",
)
os.environ.setdefault("DATABASE_URL", _DEFAULT_DSN)
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET", "integration-test-jwt-secret-at-least-32-chars")
os.environ.setdefault("PROJECT_ID", "endurance-integration")

import pytest  # noqa: E402

from core.bootstrap import migrate  # noqa: E402
from tests.db_support import DOMAIN_TABLES  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def schema():
    migrate()


@pytest.fixture()
def conn():
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as connection:
        with connection.transaction():
            for table in DOMAIN_TABLES:
                connection.execute(f"TRUNCATE TABLE {table} RESTART IDENTITY CASCADE")
        yield connection
        connection.rollback()

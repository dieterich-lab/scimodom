"""Database sessions, on SQLite and on MariaDB (-m mariadb, conftest.py)."""

import pytest
from sqlalchemy import text


@pytest.fixture
def Session(DialectSession):
    return DialectSession


def test_session_is_usable(Session):
    assert Session().execute(text("SELECT 1")).scalar_one() == 1


@pytest.mark.mariadb
def test_session_isolation_level(Session):
    # make_session sets REPEATABLE READ explicitly
    session = Session()
    if session.bind.dialect.name == "sqlite":
        pytest.skip("MariaDB only")
    level = session.execute(text("SELECT @@SESSION.tx_isolation")).scalar_one()
    assert level == "REPEATABLE-READ"

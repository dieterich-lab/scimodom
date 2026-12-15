"""Fixtures of the service integration tests.

DialectSession runs a test on SQLite, and on MariaDB with -m mariadb,
given an empty database in SCIMODOM_TEST_MARIADB_URI, e.g. that of a
throwaway container (see installation.rst):
mysql+mysqldb://test:test@127.0.0.1:3308/test
A database with tables is refused, never touched. The tables created are
dropped after each test. The MariaDB engine is made by make_session, as
for the application. A module uses it by overriding Session.
"""

import os

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import scoped_session, sessionmaker

from scimodom.database.database import Base, init, make_session


@pytest.fixture(params=["sqlite", pytest.param("mariadb", marks=pytest.mark.mariadb)])
def DialectSession(request):
    if request.param == "sqlite":
        engine = create_engine("sqlite:///:memory:")
        factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    else:
        uri = os.environ.get("SCIMODOM_TEST_MARIADB_URI")
        if not uri:
            pytest.skip("SCIMODOM_TEST_MARIADB_URI is not set")
        engine, factory = make_session(uri)
        tables = inspect(engine).get_table_names()
        if tables:
            engine.dispose()
            pytest.fail(
                f"The database of SCIMODOM_TEST_MARIADB_URI is not empty "
                f"({len(tables)} tables): refused. Use an empty database."
            )
    session = scoped_session(factory)
    init(engine, lambda: session)
    Base.metadata.create_all(engine)
    yield session
    session.rollback()
    session.remove()
    Base.metadata.drop_all(engine)
    engine.dispose()

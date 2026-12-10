"""Upgrade orchestrator with a real database and file system.

The tests run on SQLite, and on MariaDB with -m mariadb, given an empty
database in SCIMODOM_TEST_MARIADB_URI, e.g. that of a throwaway container
(see installation.rst): mysql+mysqldb://test:test@127.0.0.1:3308/test
A database with tables is refused, never touched. The tables created are
dropped after each test.
The steps are fakes: they write live and staging rows as real steps do.
"""

import logging
import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import scoped_session, sessionmaker

from scimodom.database.database import Base, init
from scimodom.database.models import (
    CurrentAnnotation,
    Data,
    UpgradeData,
    UpgradeDataset,
    UpgradeGenomicAnnotation,
)
from scimodom.services.administration.upgrade import (
    UpgradeOrchestrator,
    UpgradeStepError,
)
from scimodom.services.file import FileService

LOGGER = "scimodom.services.administration.upgrade"


@pytest.fixture(params=["sqlite", pytest.param("mariadb", marks=pytest.mark.mariadb)])
def Session(request):
    # overrides the SQLite Session of tests/conftest.py, for this module
    if request.param == "sqlite":
        engine = create_engine("sqlite:///:memory:")
    else:
        uri = os.environ.get("SCIMODOM_TEST_MARIADB_URI")
        if not uri:
            pytest.skip("SCIMODOM_TEST_MARIADB_URI is not set")
        engine = create_engine(uri, isolation_level="REPEATABLE READ")
        tables = inspect(engine).get_table_names()
        if tables:
            engine.dispose()
            pytest.fail(
                f"The database of SCIMODOM_TEST_MARIADB_URI is not empty "
                f"({len(tables)} tables): refused. Use an empty database."
            )
    session = scoped_session(
        sessionmaker(autocommit=False, autoflush=False, bind=engine)
    )
    init(engine, lambda: session)
    Base.metadata.create_all(engine)
    yield session
    session.rollback()
    session.remove()
    Base.metadata.drop_all(engine)
    engine.dispose()


class FakeSteps:
    """Writes staging rows, and live rows in the switch."""

    def __init__(self, session):
        self.session = session
        self.fail = set()

    def _check(self, name):
        if name in self.fail:
            raise RuntimeError(f"{name} failed")

    def get_datasets(self, upgrade):
        return ["d1", "d2"]

    def prepare(self, upgrade):
        if self.session.get(UpgradeGenomicAnnotation, "ENSG1") is None:
            self.session.add(UpgradeGenomicAnnotation(id="ENSG1", annotation_id=3))
        self._check("prepare")

    def stage_dataset(self, upgrade, dataset_id):
        # rows of a dataset, written before it fails, are rolled back
        self.session.add(
            UpgradeData(
                id={"d1": 1, "d2": 2}[dataset_id],
                dataset_id=dataset_id,
                modification_id=1,
                chrom="1",
                start=0,
                end=1,
                name="m6A",
                score=1,
                strand="FORWARD",
                thick_start=0,
                thick_end=1,
                item_rgb="0,0,0",
                coverage=1,
                frequency=1,
            )
        )
        self.session.flush()
        self._check(dataset_id)
        return {"rows": 1}

    def validate(self, upgrade):
        self._check("validate")
        return {"genes": {"kept": 1}}

    def switch(self, upgrade):
        # live writes, committed with the state, or rolled back
        self.session.get(CurrentAnnotation, (9606, "ensembl")).annotation_id = 3
        self.session.execute(Data.__table__.delete())
        self._check("switch")
        return {}

    def cleanup(self, upgrade):
        self._check("cleanup")

    def discard(self, upgrade):
        self._check("discard")


@pytest.fixture
def file_service(Session, tmp_path):
    return FileService(
        session=Session(),
        data_path=Path(tmp_path, "t_data"),
        temp_path=Path(tmp_path, "t_temp"),
        upload_path=Path(tmp_path, "t_upload"),
        import_path=Path(tmp_path, "t_import"),
    )


@pytest.fixture
def steps(Session):
    return FakeSteps(Session())


@pytest.fixture
def orchestrator(Session, file_service, steps):
    return UpgradeOrchestrator(Session(), file_service, lambda upgrade: steps)


def _live(Session):
    # the live rows the fake switch writes
    with Session() as session:
        pointer = session.get(CurrentAnnotation, (9606, "ensembl")).annotation_id
        data = session.execute(select(Data.id).order_by(Data.id)).scalars().all()
        return pointer, data


def _staging(Session):
    with Session() as session:
        return [
            session.query(model).count()
            for model in (UpgradeData, UpgradeGenomicAnnotation, UpgradeDataset)
        ]


def _report(file_service, upgrade_id, name):
    return Path(file_service.get_upgrade_dir(upgrade_id), name).read_text()


def test_upgrade(Session, dataset, orchestrator, file_service):  # noqa
    live = _live(Session)
    upgrade_id = orchestrator.create("ensembl", "116", "jun2026", {"taxa": {}}).id
    orchestrator.stage(upgrade_id)
    orchestrator.validate(upgrade_id)
    # nothing live is written before the switch
    assert _live(Session) == live
    assert _staging(Session) == [2, 1, 2]

    orchestrator.switch(upgrade_id)
    assert _live(Session) == (3, [])
    assert _staging(Session) == [0, 0, 0]
    assert orchestrator.get_status(upgrade_id).state.value == "completed"

    assert _report(file_service, upgrade_id, "plan.json") == '{\n\t"taxa": {}\n}'
    assert _report(file_service, upgrade_id, "per_dataset.tsv").splitlines() == [
        "dataset_id\tstate\terror_code\tsummary",
        'd1\tstaged\t\t{"rows": 1}',
        'd2\tstaged\t\t{"rows": 1}',
    ]
    # from INFO, whatever the level of the application log
    log = _report(file_service, upgrade_id, "upgrade.log")
    messages = [line.split(" ", 2)[2] for line in log.splitlines()]
    assert messages == [
        f"INFO {LOGGER}: Created upgrade 1 to ensembl release 116.",
        f"INFO {LOGGER}: Upgrade 1: step 'stage' done.",
        f"INFO {LOGGER}: Upgrade 1: step 'validate' done.",
        f"INFO {LOGGER}: Switched upgrade 1.",
        f"INFO {LOGGER}: Upgrade 1: step 'cleanup' done.",
    ]
    # nothing left behind
    assert logging.getLogger("scimodom").handlers == []


def test_failed_dataset_is_rolled_back(
    Session, dataset, orchestrator, steps, file_service
):  # noqa
    steps.fail = {"d2"}
    upgrade_id = orchestrator.create("ensembl", "116", "jun2026", {}).id
    with pytest.raises(UpgradeStepError):
        orchestrator.stage(upgrade_id)
    # d1 kept, d2 rolled back
    with Session() as session:
        assert session.execute(select(UpgradeData.dataset_id)).scalars().all() == ["d1"]
    log = _report(file_service, upgrade_id, "upgrade.log")
    assert (
        "ERROR scimodom.services.administration.upgrade: Failed to stage dataset 'd2'."
        in log
    )
    assert "RuntimeError: d2 failed" in log

    steps.fail = set()
    orchestrator.resume(upgrade_id)
    assert _staging(Session) == [2, 1, 2]


def test_failed_switch_leaves_live_untouched(
    Session, dataset, orchestrator, steps
):  # noqa
    live = _live(Session)
    upgrade_id = orchestrator.create("ensembl", "116", "jun2026", {}).id
    orchestrator.stage(upgrade_id)
    orchestrator.validate(upgrade_id)
    steps.fail = {"switch"}
    with pytest.raises(UpgradeStepError):
        orchestrator.switch(upgrade_id)
    assert _live(Session) == live
    assert _staging(Session) == [2, 1, 2]
    assert orchestrator.get_status(upgrade_id).state.value == "validated"


def test_failed_cleanup_keeps_the_switch(Session, dataset, orchestrator, steps):  # noqa
    upgrade_id = orchestrator.create("ensembl", "116", "jun2026", {}).id
    orchestrator.stage(upgrade_id)
    orchestrator.validate(upgrade_id)
    steps.fail = {"cleanup"}
    with pytest.raises(UpgradeStepError):
        orchestrator.switch(upgrade_id)
    assert _live(Session) == (3, [])
    assert orchestrator.get_status(upgrade_id).state.value == "switched"
    steps.fail = set()
    orchestrator.resume(upgrade_id)
    assert _staging(Session) == [0, 0, 0]
    assert orchestrator.get_status(upgrade_id).state.value == "completed"


def test_abort_leaves_live_untouched(
    Session, dataset, orchestrator, file_service
):  # noqa
    live = _live(Session)
    upgrade_id = orchestrator.create("ensembl", "116", "jun2026", {}).id
    orchestrator.stage(upgrade_id)
    orchestrator.abort(upgrade_id)
    assert _live(Session) == live
    assert _staging(Session) == [0, 0, 0]
    assert orchestrator.get_status(upgrade_id).state.value == "aborted"
    assert "d1\tstaged" in _report(file_service, upgrade_id, "per_dataset.tsv")

import json

import pytest

from scimodom.database.models import Upgrade, UpgradeDataset, UpgradeGenomicAnnotation
from scimodom.services.administration.upgrade import (
    UpgradeError,
    UpgradeInProgressError,
    UpgradeNotFoundError,
    UpgradeOrchestrator,
    UpgradeStepError,
)
from scimodom.services.file import FileService
from scimodom.utils.specs.upgrade import (
    UpgradeDatasetState,
    UpgradeErrorCode,
    UpgradeState,
    UpgradeStep,
)

PLAN = {"taxa": {"9606": {"assembly": "GRCh38"}}}


class FakeSteps:
    """Records the calls; fails where asked (method names, dataset IDs)."""

    def __init__(self, session):
        self.session = session
        self.datasets = ["d1", "d2", "d3"]
        self.fail = set()
        self.calls = []

    def _call(self, name):
        self.calls.append(name)
        if name in self.fail:
            raise RuntimeError(f"{name} failed")

    def get_datasets(self, upgrade):
        self._call("get_datasets")
        return self.datasets

    def prepare(self, upgrade):
        self._call("prepare")
        if self.session.get(UpgradeGenomicAnnotation, "ENSG1") is None:
            self.session.add(UpgradeGenomicAnnotation(id="ENSG1", annotation_id=4))

    def stage_dataset(self, upgrade, dataset_id):
        self._call(dataset_id)
        return {"rows": 1}

    def validate(self, upgrade):
        self._call("validate")
        return {"genes": {"kept": 1}}

    def switch(self, upgrade):
        self._call("switch")
        return {"seconds": 1}

    def cleanup(self, upgrade):
        self._call("cleanup")

    def discard(self, upgrade):
        self._call("discard")


@pytest.fixture
def file_service(mocker, tmp_path):
    service = mocker.create_autospec(FileService, instance=True)
    service.get_upgrade_dir.return_value = tmp_path
    return service


@pytest.fixture
def steps(Session):
    return FakeSteps(Session())


@pytest.fixture
def orchestrator(Session, file_service, steps):
    return UpgradeOrchestrator(Session(), file_service, lambda upgrade: steps)


def _create(orchestrator):
    return orchestrator.create("ensembl", "116", "jun2026", PLAN).id


def _state(Session, upgrade_id):
    with Session() as session:
        upgrade = session.get(Upgrade, upgrade_id)
        return upgrade.state, upgrade.error_code


def _datasets(Session, upgrade_id):
    with Session() as session:
        return {
            row.dataset_id: (row.state, row.error_code)
            for row in session.query(UpgradeDataset).filter_by(upgrade_id=upgrade_id)
        }


def _to_validated(orchestrator, upgrade_id):
    orchestrator.stage(upgrade_id)
    orchestrator.validate(upgrade_id)


# states


def test_upgrade_state():
    # cf. migration 1c926beafa77, which refuses to downgrade otherwise
    assert [s.value for s in UpgradeState if s.is_final] == ["completed", "aborted"]
    assert [s.value for s in UpgradeState if s.freezes_writes] == [
        "planned",
        "staged",
        "validated",
    ]


# create


def test_create(Session, orchestrator, file_service):
    upgrade = orchestrator.create("ensembl", "116", "jun2026", PLAN)
    assert (upgrade.state, upgrade.error_code) == ("planned", None)
    assert orchestrator.get_in_progress().id == upgrade.id
    file_service.create_upgrade_dir.assert_called_once_with(upgrade.id)
    file_service.write_upgrade_report.assert_called_once_with(
        upgrade.id, "plan.json", json.dumps(PLAN, indent="\t")
    )


def test_create_in_progress(orchestrator):
    upgrade_id = _create(orchestrator)
    with pytest.raises(UpgradeInProgressError) as exc:
        _create(orchestrator)
    assert str(exc.value) == (
        f"Upgrade {upgrade_id} is in progress (planned): resume or abort it first."
    )


def test_create_while_cleanup_pending(Session, orchestrator, steps):
    # switched is not final: the staging tables may still be in use
    upgrade_id = _create(orchestrator)
    _to_validated(orchestrator, upgrade_id)
    steps.fail = {"cleanup"}
    with pytest.raises(UpgradeStepError):
        orchestrator.switch(upgrade_id)
    with pytest.raises(UpgradeInProgressError):
        _create(orchestrator)


def test_create_report_dir_exists(Session, orchestrator, file_service):
    file_service.create_upgrade_dir.side_effect = FileExistsError(
        17, "File exists", "/data/upgrade/1"
    )
    with pytest.raises(UpgradeError) as exc:
        _create(orchestrator)
    assert str(exc.value) == (
        "The report directory of upgrade 1 exists: /data/upgrade/1. "
        "Move it away first."
    )
    with Session() as session:
        assert session.query(Upgrade).count() == 0


def test_get_status_not_found(orchestrator):
    with pytest.raises(UpgradeNotFoundError):
        orchestrator.get_status(1)


# steps


def test_steps(Session, orchestrator, steps):
    upgrade_id = _create(orchestrator)
    orchestrator.stage(upgrade_id)
    assert _state(Session, upgrade_id) == ("staged", None)
    assert _datasets(Session, upgrade_id) == {
        "d1": ("staged", None),
        "d2": ("staged", None),
        "d3": ("staged", None),
    }
    orchestrator.validate(upgrade_id)
    assert _state(Session, upgrade_id) == ("validated", None)
    orchestrator.switch(upgrade_id)
    assert _state(Session, upgrade_id) == ("completed", None)
    assert orchestrator.get_in_progress() is None
    assert steps.calls == [
        "get_datasets",
        "prepare",
        "d1",
        "d2",
        "d3",
        "validate",
        "switch",
        "cleanup",
    ]
    status = orchestrator.get_status(upgrade_id)
    assert (status.next_step, status.action) == (None, None)


def test_step_in_wrong_state(orchestrator):
    upgrade_id = _create(orchestrator)
    with pytest.raises(UpgradeError) as exc:
        orchestrator.validate(upgrade_id)
    assert str(exc.value) == f"Upgrade {upgrade_id} is planned, not staged."
    with pytest.raises(UpgradeError):
        orchestrator.switch(upgrade_id)
    with pytest.raises(UpgradeError):
        orchestrator.cleanup(upgrade_id)


def test_no_steps(Session, file_service):
    orchestrator = UpgradeOrchestrator(Session(), file_service)
    upgrade_id = _create(orchestrator)
    with pytest.raises(UpgradeError) as exc:
        orchestrator.stage(upgrade_id)
    assert str(exc.value) == "No upgrade steps are available."


def test_stage_dataset_fails(Session, orchestrator, steps):
    # staging moves on, the failed dataset is recorded
    steps.fail = {"d2"}
    upgrade_id = _create(orchestrator)
    with pytest.raises(UpgradeStepError) as exc:
        orchestrator.stage(upgrade_id)
    assert exc.value.code == UpgradeErrorCode.DATASETS_FAILED
    assert _state(Session, upgrade_id) == ("planned", "datasets_failed")
    assert _datasets(Session, upgrade_id) == {
        "d1": ("staged", None),
        "d2": ("failed", "dataset_failed"),
        "d3": ("staged", None),
    }
    status = orchestrator.get_status(upgrade_id)
    assert status.next_step == UpgradeStep.STAGE
    assert status.datasets == {
        UpgradeDatasetState.STAGED: 2,
        UpgradeDatasetState.FAILED: 1,
    }
    assert status.action.startswith("Fix the cause, then 'flask upgrade resume")

    # resume stages the failed dataset only, then validates
    steps.fail = set()
    steps.calls = []
    orchestrator.resume(upgrade_id)
    assert steps.calls == ["prepare", "d2", "validate"]
    assert _state(Session, upgrade_id) == ("validated", None)


def test_prepare_fails(Session, orchestrator, steps):
    steps.fail = {"prepare"}
    upgrade_id = _create(orchestrator)
    with pytest.raises(UpgradeStepError) as exc:
        orchestrator.stage(upgrade_id)
    assert isinstance(exc.value.__cause__, RuntimeError)
    assert _state(Session, upgrade_id) == ("planned", "staging_failed")
    assert "d1" not in steps.calls


def test_validate_fails_then_restage(Session, orchestrator, steps):
    steps.fail = {"validate"}
    upgrade_id = _create(orchestrator)
    orchestrator.stage(upgrade_id)
    with pytest.raises(UpgradeStepError):
        orchestrator.validate(upgrade_id)
    assert _state(Session, upgrade_id) == ("staged", "validation_failed")
    assert "flask upgrade restage" in orchestrator.get_status(upgrade_id).action

    orchestrator.restage(upgrade_id, ["d3"])
    assert _state(Session, upgrade_id) == ("planned", None)
    assert _datasets(Session, upgrade_id)["d3"] == ("pending", None)
    with pytest.raises(UpgradeError) as exc:
        orchestrator.restage(upgrade_id, ["d4"])
    assert str(exc.value) == f"Not datasets of upgrade {upgrade_id}: d4."


def test_switch_fails(Session, orchestrator, steps):
    upgrade_id = _create(orchestrator)
    _to_validated(orchestrator, upgrade_id)
    steps.fail = {"switch"}
    with pytest.raises(UpgradeStepError) as exc:
        orchestrator.switch(upgrade_id)
    assert exc.value.code == UpgradeErrorCode.SWITCH_FAILED
    assert _state(Session, upgrade_id) == ("validated", "switch_failed")
    assert "cleanup" not in steps.calls

    steps.fail = set()
    orchestrator.switch(upgrade_id)
    assert _state(Session, upgrade_id) == ("completed", None)


def test_cleanup_fails_then_resume(Session, orchestrator, steps):
    upgrade_id = _create(orchestrator)
    _to_validated(orchestrator, upgrade_id)
    steps.fail = {"cleanup"}
    with pytest.raises(UpgradeStepError) as exc:
        orchestrator.switch(upgrade_id)
    assert exc.value.code == UpgradeErrorCode.CLEANUP_FAILED
    assert _state(Session, upgrade_id) == ("switched", "cleanup_failed")
    status = orchestrator.get_status(upgrade_id)
    assert status.next_step == UpgradeStep.CLEANUP
    assert "runs the cleanup again" in status.action

    steps.fail = set()
    orchestrator.resume(upgrade_id)
    assert _state(Session, upgrade_id) == ("completed", None)
    with pytest.raises(UpgradeError) as exc:
        orchestrator.resume(upgrade_id)
    assert str(exc.value) == f"Nothing to resume for upgrade {upgrade_id} (completed)."


# abort


@pytest.mark.parametrize("staged", [False, True])
def test_abort(Session, orchestrator, steps, staged):
    upgrade_id = _create(orchestrator)
    if staged:
        orchestrator.stage(upgrade_id)
    orchestrator.abort(upgrade_id)
    assert _state(Session, upgrade_id) == ("aborted", None)
    assert steps.calls[-1] == "discard"
    assert orchestrator.get_in_progress() is None
    with Session() as session:
        assert session.query(UpgradeDataset).count() == 0
    with pytest.raises(UpgradeError) as exc:
        orchestrator.abort(upgrade_id)
    assert str(exc.value) == f"Upgrade {upgrade_id} is aborted."
    # a new upgrade can start
    assert _create(orchestrator) == upgrade_id + 1


def test_abort_fails(Session, orchestrator, steps):
    upgrade_id = _create(orchestrator)
    orchestrator.stage(upgrade_id)
    steps.fail = {"discard"}
    with pytest.raises(UpgradeError):
        orchestrator.abort(upgrade_id)
    # unchanged: can be aborted again
    assert _state(Session, upgrade_id) == ("staged", None)
    with Session() as session:
        assert session.query(UpgradeDataset).count() == 3


def test_abort_after_switch(Session, orchestrator, steps):
    upgrade_id = _create(orchestrator)
    _to_validated(orchestrator, upgrade_id)
    steps.fail = {"cleanup"}
    with pytest.raises(UpgradeStepError):
        orchestrator.switch(upgrade_id)
    with pytest.raises(UpgradeError) as exc:
        orchestrator.abort(upgrade_id)
    assert str(exc.value) == f"Upgrade {upgrade_id} is switched."

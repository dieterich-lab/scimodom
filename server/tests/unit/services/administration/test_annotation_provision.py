import pytest
from requests import HTTPError
from sqlalchemy.exc import NoResultFound

from scimodom.services.administration.annotation.provision import (
    AnnotationProvisioningError,
    AnnotationProvisioningPlan,
    AnnotationProvisioningResult,
    AnnotationProvisioningService,
)
from scimodom.services.annotation import (
    AnnotationNotFoundError,
    AnnotationService,
    AnnotationVersionError,
)
from scimodom.services.assembly import (
    AssemblyManifestNotFoundError,
    AssemblyService,
)
from scimodom.services.freeze import WritesFrozenError
from scimodom.utils.specs.enums import AnnotationSource

ENSEMBL = AnnotationSource.ENSEMBL
PLAN = AnnotationProvisioningPlan(2, 9606, ENSEMBL, "GRCh38", "110", "jul2023")
NEW_PLAN = AnnotationProvisioningPlan(None, 9606, ENSEMBL, "GRCh38", "116", "jun2026")


@pytest.fixture
def annotation_service(mocker):
    service = mocker.create_autospec(AnnotationService, instance=True)
    annotation = mocker.Mock(release="110")
    annotation.id = 2
    annotation.inst_release.archive = "jul2023"
    annotation.inst_assembly.name = "GRCh38"
    service.get_current.return_value = annotation
    service.get_release.return_value = None
    return service


@pytest.fixture
def assembly_service(mocker):
    service = mocker.create_autospec(AssemblyService, instance=True)
    assembly = mocker.Mock()
    assembly.name = "GRCh38"
    service.get_current.return_value = assembly
    service.get_coord_system_versions.return_value = ["GRCh38", "GRCh37"]
    return service


def _service(annotation_service, assembly_service, freeze_service):
    return AnnotationProvisioningService(
        annotation_service, assembly_service, freeze_service
    )


def test_plan(annotation_service, assembly_service, freeze_service):
    plan = _service(annotation_service, assembly_service, freeze_service).plan(
        ENSEMBL, 9606, "110", "jul2023"
    )
    assert plan == PLAN
    assert not plan.is_new
    annotation_service.validate_release.assert_not_called()


@pytest.mark.parametrize("release,archive", [("116", "jun2026"), ("110", "feb2023")])
def test_plan_other_release(
    annotation_service, assembly_service, release, archive, freeze_service
):
    with pytest.raises(AnnotationProvisioningError) as exc:
        _service(annotation_service, assembly_service, freeze_service).plan(
            ENSEMBL, 9606, release, archive
        )
    assert str(exc.value) == (
        "The current ensembl annotation of taxon '9606' is release 110 "
        f"(jul2023), not {release} ({archive}): changing it is an upgrade."
    )


def test_plan_gtrnadb(annotation_service, assembly_service, freeze_service):
    with pytest.raises(AnnotationProvisioningError):
        _service(annotation_service, assembly_service, freeze_service).plan(
            AnnotationSource.GTRNADB, 9606, "19", "x"
        )


def test_plan_new_annotation(annotation_service, assembly_service, freeze_service):
    annotation_service.get_current.side_effect = AnnotationNotFoundError
    plan = _service(annotation_service, assembly_service, freeze_service).plan(
        ENSEMBL, 9606, "116", "jun2026"
    )
    assert plan == NEW_PLAN
    assert plan.is_new
    annotation_service.validate_release.assert_called_once_with(
        ENSEMBL, assembly_service.get_current.return_value, "116", "jun2026"
    )


def test_plan_new_annotation_no_current_assembly(
    annotation_service, assembly_service, freeze_service
):
    annotation_service.get_current.side_effect = AnnotationNotFoundError
    assembly_service.get_current.side_effect = NoResultFound
    with pytest.raises(AnnotationProvisioningError) as exc:
        _service(annotation_service, assembly_service, freeze_service).plan(
            ENSEMBL, 9606, "116", "jun2026"
        )
    assert str(exc.value) == "Taxon '9606' has no current assembly: add it first."


def test_plan_new_annotation_assembly_not_installed(
    annotation_service, assembly_service, freeze_service
):
    annotation_service.get_current.side_effect = AnnotationNotFoundError
    assembly_service.get_coord_system_versions.side_effect = (
        AssemblyManifestNotFoundError
    )
    with pytest.raises(AnnotationProvisioningError) as exc:
        _service(annotation_service, assembly_service, freeze_service).plan(
            ENSEMBL, 9606, "116", "jun2026"
        )
    assert str(exc.value) == (
        "The current assembly 'GRCh38' of taxon '9606' is not installed: "
        "add it first."
    )
    annotation_service.validate_release.assert_not_called()


def test_plan_new_annotation_other_assembly_installed(
    annotation_service, assembly_service, freeze_service
):
    annotation_service.get_current.side_effect = AnnotationNotFoundError
    assembly_service.get_coord_system_versions.return_value = ["GRCh37"]
    with pytest.raises(AnnotationProvisioningError) as exc:
        _service(annotation_service, assembly_service, freeze_service).plan(
            ENSEMBL, 9606, "116", "jun2026"
        )
    assert str(exc.value) == (
        "The current assembly 'GRCh38' of taxon '9606' is not the one "
        "installed (GRCh37)."
    )
    # no misleading context: the missing annotation is expected
    assert exc.value.__cause__ is None
    assert exc.value.__suppress_context__


def test_plan_new_annotation_release_other_archive(
    mocker, annotation_service, assembly_service, freeze_service
):
    annotation_service.get_current.side_effect = AnnotationNotFoundError
    annotation_service.get_release.return_value = mocker.Mock(archive="jul2026")
    with pytest.raises(AnnotationProvisioningError) as exc:
        _service(annotation_service, assembly_service, freeze_service).plan(
            ENSEMBL, 9606, "116", "jun2026"
        )
    assert str(exc.value) == (
        "Release 116 of ensembl is recorded with archive 'jul2026', not 'jun2026'."
    )
    annotation_service.validate_release.assert_not_called()


@pytest.mark.parametrize(
    "failure,message",
    [
        (AnnotationVersionError("Not served."), "Not served."),
        (
            HTTPError("404"),
            "Failed to validate ensembl release 116 (jun2026) for taxon '9606'. 404",
        ),
    ],
)
def test_plan_new_annotation_not_valid(
    annotation_service, assembly_service, failure, message, freeze_service
):
    annotation_service.get_current.side_effect = AnnotationNotFoundError
    annotation_service.validate_release.side_effect = failure
    with pytest.raises(AnnotationProvisioningError) as exc:
        _service(annotation_service, assembly_service, freeze_service).plan(
            ENSEMBL, 9606, "116", "jun2026"
        )
    assert str(exc.value) == message
    assert exc.value.__cause__ is failure


def test_execute(annotation_service, assembly_service, freeze_service):
    result = _service(annotation_service, assembly_service, freeze_service).execute(
        PLAN
    )
    assert result == AnnotationProvisioningResult(9606, ENSEMBL, 2, "110")
    annotation_service.add_current_records.assert_not_called()
    annotation_service.create_current.assert_called_once_with(ENSEMBL, 9606)


@pytest.mark.parametrize("plan", [PLAN, NEW_PLAN])
def test_execute_frozen(annotation_service, assembly_service, freeze_service, plan):
    failure = WritesFrozenError(3, "staged")
    freeze_service.assert_writable.side_effect = failure
    with pytest.raises(AnnotationProvisioningError) as exc:
        _service(annotation_service, assembly_service, freeze_service).execute(plan)
    assert str(exc.value) == str(failure)
    assert exc.value.__cause__ is failure
    # nothing is done
    assert annotation_service.mock_calls == []


def test_execute_fails(annotation_service, assembly_service, freeze_service):
    failure = RuntimeError("download failed")
    annotation_service.create_current.side_effect = failure
    with pytest.raises(AnnotationProvisioningError) as exc:
        _service(annotation_service, assembly_service, freeze_service).execute(PLAN)
    assert exc.value.__cause__ is failure
    # nothing was recorded
    annotation_service.discard_current_records.assert_called_once_with(ENSEMBL, [])


def test_execute_new_annotation(
    mocker, annotation_service, assembly_service, freeze_service
):
    annotation = mocker.Mock()
    annotation.id = 4
    annotation_service.add_current_records.return_value = (annotation, ["records"])
    result = _service(annotation_service, assembly_service, freeze_service).execute(
        NEW_PLAN
    )
    assert result == AnnotationProvisioningResult(9606, ENSEMBL, 4, "116")
    annotation_service.add_current_records.assert_called_once_with(
        ENSEMBL, 9606, "116", "jun2026"
    )
    annotation_service.discard_current_records.assert_not_called()


def test_execute_new_annotation_fails(
    mocker, annotation_service, assembly_service, freeze_service
):
    annotation_service.add_current_records.return_value = (mocker.Mock(), ["records"])
    annotation_service.create_current.side_effect = FileExistsError
    with pytest.raises(AnnotationProvisioningError):
        _service(annotation_service, assembly_service, freeze_service).execute(NEW_PLAN)
    # the command can be run again, e.g. with another release
    annotation_service.discard_current_records.assert_called_once_with(
        ENSEMBL, ["records"]
    )

import pytest
from sqlalchemy.exc import NoResultFound

from scimodom.services.administration import ProvisioningError
from scimodom.services.administration.annotation.provision import (
    AnnotationProvisioningError,
    AnnotationProvisioningPlan,
    AnnotationProvisioningService,
)
from scimodom.services.annotation import AnnotationNotFoundError, AnnotationService
from scimodom.services.assembly import AssemblyManifestNotFoundError, AssemblyService
from scimodom.utils.specs.enums import AnnotationSource

ENSEMBL = AnnotationSource.ENSEMBL
PLAN = AnnotationProvisioningPlan(
    taxa_id=9606,
    source=ENSEMBL,
    assembly_name="GRCh37",
    release="75",
    archive="feb2014",
)


@pytest.fixture
def services(mocker):
    assembly = mocker.Mock(taxa_id=9606, id=3)
    assembly.name = "GRCh37"
    assembly_service = mocker.create_autospec(AssemblyService, instance=True)
    assembly_service.get_by_name.return_value = assembly
    assembly_service.get_coord_system_versions.return_value = ["GRCh37"]
    annotation_service = mocker.create_autospec(AnnotationService, instance=True)
    annotation_service.get_current.side_effect = AnnotationNotFoundError
    annotation_service.get_release.return_value = None
    annotation_service.add.return_value = mocker.Mock(id=4)
    return annotation_service, assembly_service, assembly


def _service(services):
    annotation_service, assembly_service, _ = services
    return AnnotationProvisioningService(annotation_service, assembly_service)


def _plan(services, **kwargs):
    args = {
        "source": ENSEMBL,
        "taxa_id": 9606,
        "assembly_name": "GRCh37",
        "release": "75",
        "archive": "feb2014",
        **kwargs,
    }
    return _service(services).plan(**args)


def test_plan(services):
    annotation_service, assembly_service, _ = services
    assert _plan(services) == PLAN
    assembly_service.get_by_name.assert_called_once_with("GRCh37")
    annotation_service.get_current.assert_called_once_with(ENSEMBL, 3)
    # no side effects
    annotation_service.add.assert_not_called()


def test_plan_recorded_release(services, mocker):
    annotation_service, _, _ = services
    annotation_service.get_release.return_value = mocker.Mock(archive="feb2014")
    assert _plan(services) == PLAN


def test_plan_gtrnadb(services):
    with pytest.raises(AnnotationProvisioningError) as exc:
        _plan(services, source=AnnotationSource.GTRNADB)
    assert str(exc.value) == "Not implemented for GtRNAdb."


@pytest.mark.parametrize("taxa_id,name", [(9606, "grch37"), (10090, "GRCh37")])
def test_plan_no_assembly(services, taxa_id, name):
    _, assembly_service, _ = services
    if name != "GRCh37":
        assembly_service.get_by_name.side_effect = NoResultFound
    with pytest.raises(AnnotationProvisioningError) as exc:
        _plan(services, taxa_id=taxa_id, assembly_name=name)
    assert str(exc.value) == (
        f"No assembly '{name}' for taxon '{taxa_id}': add it first, "
        "cf. `flask assembly add`."
    )


def test_plan_not_installed(services):
    _, assembly_service, _ = services
    assembly_service.get_coord_system_versions.side_effect = (
        AssemblyManifestNotFoundError
    )
    with pytest.raises(AnnotationProvisioningError) as exc:
        _plan(services)
    assert str(exc.value) == (
        "Assembly 'GRCh37' is not installed: add it first, cf. `flask assembly add`."
    )


def test_plan_current_exists(services, mocker):
    annotation_service, _, _ = services
    annotation_service.get_current.side_effect = None
    annotation_service.get_current.return_value = mocker.Mock(release="75")
    with pytest.raises(AnnotationProvisioningError) as exc:
        _plan(services, release="76")
    assert str(exc.value) == (
        "Assembly 'GRCh37' already has a current ensembl annotation "
        "(release 75): replacing it is an upgrade."
    )


def test_plan_other_archive(services, mocker):
    annotation_service, _, _ = services
    annotation_service.get_release.return_value = mocker.Mock(archive="mar2014")
    with pytest.raises(AnnotationProvisioningError) as exc:
        _plan(services)
    assert str(exc.value) == (
        "Release 75 of ensembl is recorded with archive 'mar2014', not 'feb2014'."
    )


def test_execute(services):
    annotation_service, _, assembly = services
    result = _service(services).execute(PLAN)
    annotation_service.add.assert_called_once_with(ENSEMBL, assembly, "75", "feb2014")
    assert (result.assembly_name, result.annotation_id, result.release) == (
        "GRCh37",
        4,
        "75",
    )


def test_execute_fails(services):
    annotation_service, _, _ = services
    failure = RuntimeError("download failed")
    annotation_service.add.side_effect = failure
    with pytest.raises(AnnotationProvisioningError) as exc:
        _service(services).execute(PLAN)
    assert isinstance(exc.value, ProvisioningError)
    assert str(exc.value) == (
        "Failed to provision the ensembl annotation release 75 of 'GRCh37'. "
        "download failed"
    )
    assert exc.value.__cause__ is failure

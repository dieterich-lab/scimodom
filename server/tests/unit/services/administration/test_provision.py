import pytest
from requests import HTTPError
from sqlalchemy.exc import NoResultFound

from scimodom.services.administration import ProvisioningError

from scimodom.services.administration.assembly.provision import (
    AssemblyProvisioningError,
    AssemblyProvisioningPlan,
    AssemblyProvisioningService,
)
from scimodom.services.assembly import AssemblyService, AssemblyVersionError
from scimodom.services.freeze import WritesFrozenError

PLAN = AssemblyProvisioningPlan(
    assembly_id=1,
    taxa_id=9606,
    assembly_name="GRCh38",
    release="110",
    archive="jul2023",
    alt_name="hg38",
)
NEW_PLAN = AssemblyProvisioningPlan(None, 9606, "GRCh38", "110", "jul2023", "hg38")


@pytest.fixture
def assembly_service(mocker):
    service = mocker.create_autospec(AssemblyService, instance=True)
    assembly = mocker.Mock(taxa_id=9606)
    assembly.id = 1
    assembly.name = "GRCh38"
    assembly.alt_name = "hg38"
    service.get_by_id.return_value = assembly
    service.get_current.return_value = assembly
    service.get_coord_system_versions.return_value = ["GRCh38", "GRCh37", "NCBI36"]
    return service


def test_plan(assembly_service, freeze_service):
    plan = AssemblyProvisioningService(assembly_service, freeze_service).plan(
        9606, "110", "jul2023"
    )
    assert plan == PLAN
    assembly_service.get_current.assert_called_once_with(9606)
    assembly_service.create_current.assert_not_called()


def test_plan_new_assembly(assembly_service, freeze_service):
    # no current assembly: the one the release is built on
    assembly_service.get_current.side_effect = NoResultFound
    assembly_service.get_default_coord_system_version.return_value = "GRCh38"
    plan = AssemblyProvisioningService(assembly_service, freeze_service).plan(
        9606, "110", "jul2023", alt_name="hg38"
    )
    assert plan == NEW_PLAN
    assert plan.is_new
    assembly_service.validate_release.assert_called_once_with("110", "jul2023")
    assembly_service.get_default_coord_system_version.assert_called_once_with(
        9606, "jul2023"
    )


@pytest.mark.parametrize(
    "method,failure,message",
    [
        (
            "get_default_coord_system_version",
            NoResultFound(),
            "No such taxon '9606'.",
        ),
        (
            "validate_release",
            AssemblyVersionError("Release not served."),
            "Release not served.",
        ),
        (
            "get_default_coord_system_version",
            HTTPError("404"),
            "Failed to get the assembly of Ensembl release 110 (jul2023) for "
            "taxon '9606'. 404",
        ),
    ],
)
def test_plan_new_assembly_fails(
    assembly_service, method, failure, message, freeze_service
):
    # only provisioning errors reach the caller, with their cause
    assembly_service.get_current.side_effect = NoResultFound
    getattr(assembly_service, method).side_effect = failure
    with pytest.raises(AssemblyProvisioningError) as exc:
        AssemblyProvisioningService(assembly_service, freeze_service).plan(
            9606, "110", "jul2023"
        )
    assert str(exc.value) == message
    assert exc.value.__cause__ is failure
    assert isinstance(exc.value, ProvisioningError)


def test_plan_alt_name_of_current_assembly(assembly_service, freeze_service):
    with pytest.raises(AssemblyProvisioningError) as exc:
        AssemblyProvisioningService(assembly_service, freeze_service).plan(
            9606, "110", "jul2023", alt_name="GRCh38"
        )
    assert str(exc.value) == (
        "'GRCh38' is already the current assembly of taxon '9606', "
        "with alternative name 'hg38'."
    )


def test_execute(mocker, assembly_service, freeze_service):
    result = AssemblyProvisioningService(assembly_service, freeze_service).execute(PLAN)
    assembly_service.create_current.assert_called_once_with(
        assembly_service.get_by_id.return_value, release="110", archive="jul2023"
    )
    # the current assembly is not added again
    assert assembly_service.add_version.call_args_list == [
        mocker.call(9606, "GRCh37"),
        mocker.call(9606, "NCBI36"),
    ]
    assert result.current_assembly_name == "GRCh38"
    assert result.added == ["GRCh37", "NCBI36"]
    assert result.failed == {}
    assert result.is_complete


@pytest.mark.parametrize("plan", [PLAN, NEW_PLAN])
def test_execute_frozen(assembly_service, freeze_service, plan):
    failure = WritesFrozenError(3, "staged")
    freeze_service.assert_writable.side_effect = failure
    with pytest.raises(AssemblyProvisioningError) as exc:
        AssemblyProvisioningService(assembly_service, freeze_service).execute(plan)
    assert str(exc.value) == str(failure)
    assert exc.value.__cause__ is failure
    # nothing is done
    assert assembly_service.mock_calls == []


def test_execute_current_fails(assembly_service, freeze_service):
    failure = RuntimeError("download failed")
    assembly_service.create_current.side_effect = failure
    with pytest.raises(AssemblyProvisioningError) as exc:
        AssemblyProvisioningService(assembly_service, freeze_service).execute(PLAN)
    assert str(exc.value) == (
        "Failed to provision current assembly 'GRCh38'. download failed"
    )
    assert exc.value.__cause__ is failure
    # nothing was recorded
    assembly_service.discard_current_records.assert_called_once_with([])
    # nothing else is attempted
    assembly_service.get_coord_system_versions.assert_not_called()
    assembly_service.add_version.assert_not_called()


def test_execute_other_assembly_fails(mocker, assembly_service, freeze_service):
    failure = RuntimeError("no chain file")
    assembly_service.add_version.side_effect = [failure, None]
    result = AssemblyProvisioningService(assembly_service, freeze_service).execute(PLAN)
    # all are attempted
    assert assembly_service.add_version.call_count == 2
    assert result.added == ["NCBI36"]
    assert result.failed == {"GRCh37": failure}
    assert not result.is_complete


def test_execute_new_assembly(assembly_service, freeze_service):
    assembly = assembly_service.get_by_id.return_value
    assembly_service.add_current_records.return_value = (assembly, ["records"])
    AssemblyProvisioningService(assembly_service, freeze_service).execute(NEW_PLAN)
    assembly_service.add_current_records.assert_called_once_with(9606, "GRCh38", "hg38")
    assembly_service.create_current.assert_called_once_with(assembly, "110", "jul2023")
    assembly_service.discard_current_records.assert_not_called()


def test_execute_new_assembly_fails(assembly_service, freeze_service):
    assembly = assembly_service.get_by_id.return_value
    assembly_service.add_current_records.return_value = (assembly, ["records"])
    assembly_service.create_current.side_effect = RuntimeError("download failed")
    with pytest.raises(AssemblyProvisioningError):
        AssemblyProvisioningService(assembly_service, freeze_service).execute(NEW_PLAN)
    # the command can be run again, e.g. with another release
    assembly_service.discard_current_records.assert_called_once_with(["records"])

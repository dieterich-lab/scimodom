import pytest
from requests.exceptions import HTTPError
from requests.models import Response

from scimodom.services.administration import ProvisioningError
from scimodom.services.administration.assembly.provision import (
    AssemblyProvisioningError,
    AssemblyProvisioningPlan,
    AssemblyProvisioningService,
)
from scimodom.services.assembly import AssemblyService

PLAN = AssemblyProvisioningPlan(
    taxa_id=9606,
    assembly_name="GRCh38",
    release=110,
    archive="jul2023",
    alt_name="hg38",
)


def _http_error(status_code):
    response = Response()
    response.status_code = status_code
    return HTTPError(response=response)


@pytest.fixture
def assembly_service(mocker):
    service = mocker.create_autospec(AssemblyService, instance=True)
    assembly = mocker.Mock(taxa_id=9606)
    assembly.id = 1
    assembly.name = "GRCh38"
    service.get_provider_assembly_name.return_value = "GRCh38"
    service.create.return_value = assembly
    # the assembly itself, and the assemblies mapped onto it
    service.get_coord_system_versions.return_value = ["GRCh38", "GRCh37", "NCBI36"]
    service.has_chain.return_value = False
    return service


def test_plan(assembly_service):
    plan = AssemblyProvisioningService(assembly_service).plan(
        9606, 110, "jul2023", alt_name="hg38"
    )
    assert plan == PLAN
    # the assembly is the one of the release
    assembly_service.get_provider_assembly_name.assert_called_once_with(9606, "jul2023")
    assembly_service.create.assert_not_called()


def test_execute(assembly_service):
    assembly_service.add_chain.side_effect = lambda assembly, name: (
        None if name == "GRCh37" else (_ for _ in ()).throw(_http_error(404))
    )
    result = AssemblyProvisioningService(assembly_service).execute(PLAN)
    assembly = assembly_service.create.return_value
    assembly_service.create.assert_called_once_with(
        9606, "GRCh38", 110, "jul2023", alt_name="hg38"
    )
    # one chain at a time, not from the assembly itself
    assert [c.args for c in assembly_service.add_chain.call_args_list] == [
        (assembly, "GRCh37"),
        (assembly, "NCBI36"),
    ]
    assert result.assembly_name == "GRCh38"
    assert result.added == ["GRCh37"]
    assert result.missing == ["NCBI36"]
    assert result.failed == {}
    # chains not served are not a failure
    assert result.is_complete


def test_execute_existing_chains_are_kept(assembly_service):
    assembly_service.has_chain.return_value = True
    result = AssemblyProvisioningService(assembly_service).execute(PLAN)
    assembly_service.add_chain.assert_not_called()
    assert (result.added, result.missing, result.failed) == ([], [], {})


def test_execute_assembly_fails(assembly_service):
    failure = RuntimeError("download failed")
    assembly_service.create.side_effect = failure
    with pytest.raises(AssemblyProvisioningError) as exc:
        AssemblyProvisioningService(assembly_service).execute(PLAN)
    assert isinstance(exc.value, ProvisioningError)
    assert str(exc.value) == "Failed to provision assembly 'GRCh38'. download failed"
    assert exc.value.__cause__ is failure
    # nothing else is attempted
    assembly_service.add_chain.assert_not_called()


@pytest.mark.parametrize(
    "failure", [RuntimeError("no chain file"), _http_error(500)], ids=["other", "http"]
)
def test_execute_chain_fails(assembly_service, failure):
    assembly_service.add_chain.side_effect = [failure, None]
    result = AssemblyProvisioningService(assembly_service).execute(PLAN)
    # the others are still attempted
    assert result.failed == {"GRCh37": failure}
    assert result.added == ["NCBI36"]
    assert not result.is_complete

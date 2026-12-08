from pathlib import Path

import pytest

from scimodom.utils.specs.enums import AnnotationSource
from flask import Flask
from sqlalchemy.exc import NoResultFound

from scimodom.cli.assembly import assembly_cli
from scimodom.cli.dataset import dataset_cli
from scimodom.cli.project import project_cli
from scimodom.services.administration.assembly.provision import (
    AssemblyProvisioningError,
    AssemblyProvisioningPlan,
    AssemblyProvisioningResult,
    AssemblyProvisioningService,
)
from scimodom.services.administration.deletion import (
    DatasetSummary,
    ProjectDeletionError,
    ProjectDeletionPlan,
    ProjectDeletionResult,
    ProjectDeletionService,
)
from scimodom.services.administration.ingestion import (
    UserAssociationError,
    BatchDataset,
    BatchDatasetOutcome,
    BatchImportPlan,
    ProjectIngestionResult,
    ProjectTemplateError,
    ProjectIngestionService,
)
from scimodom.services.assembly import AssemblyNotFoundError
from scimodom.services.external import ExternalService


@pytest.fixture
def test_runner():
    app = Flask(__name__)
    app.register_blueprint(assembly_cli)
    app.register_blueprint(dataset_cli)
    app.register_blueprint(project_cli)
    yield app.test_cli_runner()


# project delete

DELETION_PLAN = ProjectDeletionPlan("SMID1", "Title", [DatasetSummary("A", "t")])


@pytest.fixture
def deletion_service(mocker):
    service = mocker.create_autospec(ProjectDeletionService, instance=True)
    service.plan.return_value = DELETION_PLAN
    mocker.patch(
        "scimodom.cli.project.get_project_deletion_service", return_value=service
    )
    return service


@pytest.fixture
def external_service(mocker):
    service = mocker.create_autospec(ExternalService, instance=True)
    mocker.patch("scimodom.cli.project.get_external_service", return_value=service)
    return service


def test_delete(test_runner, deletion_service, external_service):
    deletion_service.execute.return_value = ProjectDeletionResult("SMID1", ["A"])
    result = test_runner.invoke(args=["project", "delete", "--yes", "SMID1"])
    assert result.exit_code == 0
    deletion_service.execute.assert_called_once_with(DELETION_PLAN)
    external_service.trigger_cache_update.assert_called_once()


def test_delete_not_found(test_runner, deletion_service):
    deletion_service.plan.side_effect = NoResultFound
    result = test_runner.invoke(args=["project", "delete", "--yes", "SMID1"])
    assert result.exit_code == 1
    assert "Project 'SMID1' not found" in result.output
    deletion_service.execute.assert_not_called()


def test_delete_partial_failure(test_runner, deletion_service, external_service):
    deletion_service.execute.side_effect = ProjectDeletionError(
        "Failure in handling Dataset 'B'.", ["A"], ["B"]
    )
    result = test_runner.invoke(args=["project", "delete", "--yes", "SMID1"])
    assert result.exit_code == 1
    assert (
        "Failed to delete project 'SMID1'. Failure in handling Dataset 'B'. Run the command again to resume"
        in result.output
    )
    external_service.trigger_cache_update.assert_called_once()


def test_delete_complete_failure(test_runner, deletion_service, external_service):
    deletion_service.execute.side_effect = ProjectDeletionError("x", [], ["A"])
    result = test_runner.invoke(args=["project", "delete", "--yes", "SMID1"])
    assert result.exit_code == 1
    external_service.trigger_cache_update.assert_not_called()


# project add


def test_add_project_user_not_found_is_not_an_error(mocker, test_runner):
    service = mocker.create_autospec(ProjectIngestionService, instance=True)
    service.load_template.return_value.title = "Title"
    service.load_template.return_value.contact_email = "a@b.de"
    service.create_project.return_value = ProjectIngestionResult("SMID1", False)
    mocker.patch(
        "scimodom.cli.project.get_project_ingestion_service", return_value=service
    )
    result = test_runner.invoke(args=["project", "add", "--yes", "--add-user", "UUID"])
    assert result.exit_code == 0
    assert "created project with SMID 'SMID1'" in result.output
    assert "No such user 'a@b.de'. No user was added." in result.output


def test_add_project_user_association_error(mocker, test_runner):
    service = mocker.create_autospec(ProjectIngestionService, instance=True)
    service.load_template.return_value.title = "Title"
    service.load_template.return_value.contact_email = "a@b.de"
    service.create_project.side_effect = UserAssociationError("Exception", "SMID1")
    mocker.patch(
        "scimodom.cli.project.get_project_ingestion_service", return_value=service
    )
    result = test_runner.invoke(args=["project", "add", "--yes", "--add-user", "UUID"])
    assert result.exit_code == 1
    assert "created project with SMID 'SMID1'" in result.output
    assert "Error: Exception" in result.output


def test_add_project_assembly_not_found(mocker, test_runner):
    service = mocker.create_autospec(ProjectIngestionService, instance=True)
    service.load_template.side_effect = AssemblyNotFoundError("No such assembly")
    mocker.patch(
        "scimodom.cli.project.get_project_ingestion_service", return_value=service
    )
    result = test_runner.invoke(args=["project", "add", "--yes", "UUID"])
    assert result.exit_code == 1
    assert "Failed to update template. No such assembly" in result.output
    service.create_project.assert_not_called()


# assembly add

ASSEMBLY_PLAN = AssemblyProvisioningPlan(1, 9606, "GRCh38", "110", "jul2023")


@pytest.fixture
def provisioning_service(mocker):
    service = mocker.create_autospec(AssemblyProvisioningService, instance=True)
    service.plan.return_value = ASSEMBLY_PLAN
    mocker.patch(
        "scimodom.cli.assembly.get_assembly_provisioning_service",
        return_value=service,
    )
    return service


def test_assembly_add(test_runner, provisioning_service):
    provisioning_service.execute.return_value = AssemblyProvisioningResult(
        9606, "GRCh38", added=["GRCh37"]
    )
    result = test_runner.invoke(
        args=[
            "assembly",
            "add",
            "--yes",
            "--release",
            "110",
            "--archive",
            "jul2023",
            "9606",
        ]
    )
    assert result.exit_code == 0
    assert "done with GRCh37" in result.output
    provisioning_service.plan.assert_called_once_with(
        9606, release="110", archive="jul2023"
    )


def test_assembly_add_others_failed_is_not_an_error(test_runner, provisioning_service):
    provisioning_service.execute.return_value = AssemblyProvisioningResult(
        9606,
        "GRCh38",
        added=["GRCh37"],
        failed={"NCBI36": RuntimeError("no chain")},
    )
    result = test_runner.invoke(
        args=[
            "assembly",
            "add",
            "--yes",
            "--release",
            "110",
            "--archive",
            "jul2023",
            "9606",
        ]
    )
    assert result.exit_code == 1
    assert "Failed to provision NCBI36. no chain" in result.output
    assert "done with GRCh37" in result.output
    assert (
        "Error: Provisioning failed for 1 assembly(ies). Run the command again to retry."
        in result.stderr
    )


def test_assembly_add_current_fails(test_runner, provisioning_service):
    provisioning_service.execute.side_effect = AssemblyProvisioningError(
        "Failed to set up current assembly 'GRCh38'. Error."
    )
    result = test_runner.invoke(
        args=[
            "assembly",
            "add",
            "--yes",
            "--release",
            "110",
            "--archive",
            "jul2023",
            "9606",
        ]
    )
    assert result.exit_code == 1
    assert "Failed to set up current assembly 'GRCh38'" in result.output


def test_assembly_add_no_current_assembly(test_runner, provisioning_service):
    provisioning_service.plan.side_effect = AssemblyNotFoundError("No assembly")
    result = test_runner.invoke(
        args=[
            "assembly",
            "add",
            "--yes",
            "--release",
            "110",
            "--archive",
            "jul2023",
            "9606",
        ]
    )
    assert result.exit_code == 1
    assert "No current assembly for taxon '9606'" in result.output
    provisioning_service.execute.assert_not_called()


# dataset batch


def _batch_dataset(name):
    return BatchDataset(
        file_path=Path("/in", name),
        title=f"Title {name}",
        assembly_id=1,
        taxa_id=9606,
        cto="HeLa",
        method_id="01d26feb",
        tech="Tech-seq",
        modifications=(("WTS", "2000000006A"),),
        annotation_source=AnnotationSource.ENSEMBL,
    )


@pytest.fixture
def batch_services(mocker):
    ingestion = mocker.create_autospec(ProjectIngestionService, instance=True)
    template = mocker.Mock()
    template.title = "Batch"
    ingestion.plan_batch_import.return_value = BatchImportPlan(
        "UUID", template, [_batch_dataset("a.bedrmod"), _batch_dataset("b.bedrmod")]
    )
    ingestion.create_project.return_value = ProjectIngestionResult("SMID1")
    external = mocker.create_autospec(ExternalService, instance=True)
    mocker.patch(
        "scimodom.cli.dataset.get_project_ingestion_service", return_value=ingestion
    )
    mocker.patch("scimodom.cli.dataset.get_external_service", return_value=external)
    return ingestion, external


def _batch(test_runner, tmp_path, *extra):
    return test_runner.invoke(
        args=["dataset", "batch", *extra] + ["UUID", tmp_path.as_posix()]
    )


def test_batch(test_runner, batch_services, tmp_path):
    ingestion, external = batch_services
    ingestion.import_batch_datasets.return_value = iter(
        [
            BatchDatasetOutcome(_batch_dataset("a.bedrmod"), dataset_id="E1"),
            BatchDatasetOutcome(_batch_dataset("b.bedrmod"), dataset_id="E2"),
        ]
    )
    result = _batch(test_runner, tmp_path, "--yes")
    assert result.exit_code == 0
    assert "SMID 'SMID1'" in result.output
    assert "EUFID 'E1'" in result.output and "EUFID 'E2'" in result.output
    assert "done (2/2 datasets)" in result.output
    external.trigger_cache_update.assert_called_once()


def test_batch_dry_run_writes_nothing(test_runner, batch_services, tmp_path):
    ingestion, external = batch_services
    result = _batch(test_runner, tmp_path, "--dry-run")
    assert result.exit_code == 0
    assert "a.bedrmod" in result.output and "b.bedrmod" in result.output
    ingestion.create_project.assert_not_called()
    ingestion.import_batch_datasets.assert_not_called()
    external.trigger_cache_update.assert_not_called()


def test_batch_invalid_input_creates_nothing(test_runner, batch_services, tmp_path):
    ingestion, external = batch_services
    ingestion.plan_batch_import.side_effect = ProjectTemplateError(
        "Invalid batch import:\n  - File 'x' not found"
    )
    result = _batch(test_runner, tmp_path, "--yes")
    assert result.exit_code == 1
    assert "File 'x' not found" in result.output
    ingestion.create_project.assert_not_called()


def test_batch_assembly_not_found(test_runner, batch_services, tmp_path):
    batch_services[0].plan_batch_import.side_effect = AssemblyNotFoundError(
        "No assembly"
    )
    result = _batch(test_runner, tmp_path, "--yes")
    assert result.exit_code == 1
    assert "Failed to update template. No assembly" in result.output


def test_batch_project_creation_fails(test_runner, batch_services, tmp_path):
    ingestion, _ = batch_services
    ingestion.create_project.side_effect = RuntimeError("Exception")
    result = _batch(test_runner, tmp_path, "--yes")
    assert result.exit_code == 1
    assert "Failed to create project. Exception" in result.output
    ingestion.import_batch_datasets.assert_not_called()


def test_batch_failed_dataset_is_skipped_and_exit_is_non_zero(
    test_runner, batch_services, tmp_path
):
    ingestion, external = batch_services
    ingestion.import_batch_datasets.return_value = iter(
        [
            BatchDatasetOutcome(_batch_dataset("a.bedrmod"), error=ValueError("bad")),
            BatchDatasetOutcome(_batch_dataset("b.bedrmod"), dataset_id="E2"),
        ]
    )
    result = _batch(test_runner, tmp_path, "--yes")
    assert result.exit_code == 1
    assert "Failed to create dataset 'a.bedrmod'. bad" in result.output
    assert "EUFID 'E2'" in result.output
    assert "Project 'SMID1' was created, but 1 dataset(s) failed: a.bedrmod" in (
        result.output
    )
    # the imported dataset is in the charts
    external.trigger_cache_update.assert_called_once()


def test_batch_all_datasets_fail_does_not_update_charts(
    test_runner, batch_services, tmp_path
):
    ingestion, external = batch_services
    ingestion.import_batch_datasets.return_value = iter(
        [
            BatchDatasetOutcome(_batch_dataset("a.bedrmod"), error=ValueError("x")),
            BatchDatasetOutcome(_batch_dataset("b.bedrmod"), error=ValueError("y")),
        ]
    )
    result = _batch(test_runner, tmp_path, "--yes")
    assert "done (0/2 datasets)" in result.output
    assert result.exit_code == 1
    external.trigger_cache_update.assert_not_called()

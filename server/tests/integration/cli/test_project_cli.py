import json
from pathlib import Path

import pytest
from flask import Flask
from sqlalchemy import func, select

from scimodom.database.models import (
    Project,
    ProjectSelection,
    Selection,
    UserProjectAssociation,
    User,
    DataAnnotation,
    Data,
    DatasetModificationAssociation,
    BamFile,
    Dataset,
    ProjectSource,
    ProjectContact,
)
from scimodom.cli.cache import cache_cli
from scimodom.cli.project import project_cli
from scimodom.services.administration.deletion import ProjectDeletionService
from scimodom.services.administration.ingestion import ProjectIngestionService
from scimodom.services.annotation import AnnotationService
from scimodom.services.annotation.ensembl import EnsemblAnnotationService
from scimodom.services.assembly import AssemblyService
from scimodom.services.bedtools import BedToolsService
from scimodom.services.data import DataService
from scimodom.services.dataset import DatasetService
from scimodom.services.ensembl import EnsemblAssemblyClient
from scimodom.services.external import ExternalService
from scimodom.services.freeze import FreezeService
from scimodom.services.gene import GeneService
from scimodom.services.modification import ModificationService
from scimodom.services.file import FileService
from scimodom.services.mail import MailService
from scimodom.services.permission import PermissionService
from scimodom.services.project import ProjectService
from scimodom.services.selection import SelectionService
from scimodom.services.sunburst import SunburstService
from scimodom.services.url import UrlService
from scimodom.services.user import UserService
from scimodom.services.utilities import UtilitiesService
from scimodom.services.validator import ValidatorService
from scimodom.services.web import WebService
from scimodom.utils.specs.enums import AnnotationSource, UserState, SunburstChartType

DATA_DIR = Path(Path(__file__).parent.parent, "data")


JSON_TEMPLATE = """
{
    "title": "Test title",
    "summary": "Long summary.",
    "contact_name": "Surname, Forename",
    "contact_institution": "Institution",
    "contact_email": "test@email.de",
    "date_published": null,
    "external_sources": [],
    "metadata": [
        {
            "rna": "WTS",
            "modomics_id": "2000000006A",
            "tech": "Tech-seq",
            "method_id": "01d26feb",
            "organism": {
                "taxa_id": 9606,
                "cto": "HeLa",
                "assembly_name": "GRCh38",
                "assembly_id": 1
            },
            "note": "file=filename1.bedrmod, title=Title dataset 1"
        },
        {
            "rna": "WTS",
            "modomics_id": "2000000006A",
            "tech": "Tech-seq",
            "method_id": "01d26feb",
            "organism": {
                "taxa_id": 10090,
                "cto": "mESC",
                "assembly_name": "GRCm38",
                "assembly_id": 2
            },
            "note": "file=filename2.bedrmod, title=Title dataset 2"
        }
    ]
}
"""


SEARCH_CHART = """[{"name": "Search", "children": []}]"""
BROWSE_CHART = """[{"name": "Browse", "children": [{"name": "m5C", "children": [{"name": "H. sapiens", "children": [{"name": "Cell type 2", "children": [{"name": "Technology 2", "size": 1}]}]}]}]}]"""
EXPECTED_CHARTS = {
    "search": SEARCH_CHART,
    "browse": BROWSE_CHART,
}


class MockExternalService(ExternalService):
    def __init__(self, file_service, cli_runner) -> None:
        self._cli_runner = cli_runner
        super().__init__(file_service)

    def trigger_cache_update(self):
        self._cli_runner.invoke(args=["cache", "update"])


def _get_permission_service(Session):
    return PermissionService(Session())


def _get_file_service(Session, tmp_path):
    return FileService(
        session=Session(),
        data_path=Path(tmp_path, "t_data"),
        temp_path=Path(tmp_path, "t_temp"),
        upload_path=Path(tmp_path, "t_upload"),
        import_path=Path(tmp_path, "t_import"),
    )


def _get_external_service(Session, tmp_path, cli_runner):
    return MockExternalService(
        file_service=_get_file_service(Session, tmp_path),
        cli_runner=cli_runner,
    )


def _get_sunburst_service(Session, tmp_path):
    return SunburstService(
        session=Session(),
        file_service=_get_file_service(Session, tmp_path),
    )


def _get_modification_service(Session, tmp_path):
    return ModificationService(
        session=Session(),
        annotation_service=None,
        file_service=_get_file_service(Session, tmp_path),
    )


def _get_user_service(Session):
    return UserService(
        session=Session(),
        mail_service=MailService(
            url_service=UrlService(http_public_url="HTTP_PUBLIC_URL"),
            smtp_server="SMTP_SERVER",
            from_address="SMTP_FROM_ADDRESS",
            notification_address="NOTIFICATION_ADDRESS",
        ),
    )


def _get_assembly_service(Session, tmp_path):
    return AssemblyService(
        session=Session(),
        external_service=ExternalService(
            file_service=_get_file_service(Session, tmp_path)
        ),
        web_service=WebService(),
        file_service=_get_file_service(Session, tmp_path),
        ensembl_client=EnsemblAssemblyClient(WebService()),
    )


def _get_bedtools_service(Session, tmp_path):
    return BedToolsService(tmp_path=Path(tmp_path, "t_temp"))


def _get_gene_service(Session, tmp_path):
    return GeneService(
        session=Session(), file_service=_get_file_service(Session, tmp_path)
    )


def _get_annotation_service(Session, tmp_path):
    return AnnotationService(
        session=Session(),
        services_by_annotation_source={
            AnnotationSource.ENSEMBL: EnsemblAnnotationService(
                session=Session(),
                data_service=DataService(Session()),
                bedtools_service=_get_bedtools_service(Session, tmp_path),
                external_service=ExternalService(
                    file_service=_get_file_service(Session, tmp_path)
                ),
                web_service=WebService(),
                gene_service=_get_gene_service(Session, tmp_path),
                file_service=_get_file_service(Session, tmp_path),
                ensembl_client=EnsemblAssemblyClient(WebService()),
            ),
        },
    )


def _get_validator_service(Session, tmp_path):
    return ValidatorService(
        session=Session(),
        annotation_service=_get_annotation_service(Session, tmp_path),
        assembly_service=_get_assembly_service(Session, tmp_path),
        bedtools_service=_get_bedtools_service(Session, tmp_path),
    )


def _get_dataset_service(Session, tmp_path):
    return DatasetService(
        session=Session(),
        annotation_service=_get_annotation_service(Session, tmp_path),
        file_service=_get_file_service(Session, tmp_path),
        validator_service=_get_validator_service(Session, tmp_path),
        selection_service=_get_selection_service(Session, tmp_path),
        freeze_service=FreezeService(Session()),
    )


def _get_selection_service(Session, tmp_path):
    return SelectionService(
        session=Session(), gene_service=_get_gene_service(Session, tmp_path)
    )


def _get_utilities_service(Session):
    return UtilitiesService(session=Session())


def _get_project_service(Session, tmp_path):
    return ProjectService(
        session=Session(),
        file_service=_get_file_service(Session, tmp_path),
        selection_service=_get_selection_service(Session, tmp_path),
    )


def _get_project_ingestion_service(Session, tmp_path):
    return ProjectIngestionService(
        project_service=_get_project_service(Session, tmp_path),
        assembly_service=_get_assembly_service(Session, tmp_path),
        utilities_service=_get_utilities_service(Session),
        file_service=_get_file_service(Session, tmp_path),
        permission_service=_get_permission_service(Session),
        user_service=_get_user_service(Session),
        dataset_service=_get_dataset_service(Session, tmp_path),
        freeze_service=FreezeService(Session()),
    )


def _get_project_deletion_service(Session, tmp_path):
    return ProjectDeletionService(
        project_service=_get_project_service(Session, tmp_path),
        dataset_service=_get_dataset_service(Session, tmp_path),
        selection_service=_get_selection_service(Session, tmp_path),
        freeze_service=FreezeService(Session()),
    )


@pytest.fixture
def test_runner():
    app = Flask(__name__)
    app.register_blueprint(project_cli)
    app.register_blueprint(cache_cli)
    yield app.test_cli_runner()


@pytest.fixture
def mock_services(mocker, Session, tmp_path, test_runner):
    mocker.patch(
        "scimodom.services.sunburst.get_file_service",
        return_value=_get_file_service(Session, tmp_path),
    )
    mocker.patch(
        "scimodom.cli.cache.get_sunburst_service",
        return_value=_get_sunburst_service(Session, tmp_path),
    )
    mocker.patch(
        "scimodom.cli.cache.get_modification_service",
        return_value=_get_modification_service(Session, tmp_path),
    )
    mocker.patch(
        "scimodom.cli.project.get_external_service",
        return_value=_get_external_service(Session, tmp_path, test_runner),
    )
    mocker.patch(
        "scimodom.cli.project.get_project_ingestion_service",
        return_value=_get_project_ingestion_service(Session, tmp_path),
    )
    mocker.patch(
        "scimodom.cli.project.get_project_deletion_service",
        return_value=_get_project_deletion_service(Session, tmp_path),
    )
    mocker.patch(
        "scimodom.cli.project.get_selection_service",
        return_value=_get_selection_service(Session, tmp_path),
    )
    mocker.patch(
        "scimodom.cli.project.get_project_service",
        return_value=_get_project_service(Session, tmp_path),
    )


def _get_single_request(datafiles) -> Path:
    # the command creates exactly one request (template), named by its UUID
    d = Path(datafiles, "t_data", "metadata", "project_requests")
    files = list(d.glob("*.json"))
    assert len(files) == 1
    return files[0]


# tests


@pytest.mark.datafiles(Path(DATA_DIR, "metadata.csv"))
def test_create_template(test_runner, datafiles, setup, mock_services):
    args = [
        "project",
        "create-template",
        "--yes",
        "--title",
        "Test title",
        "--summary",
        "Long summary.",
        "--surname",
        "Surname",
        "--forename",
        "Forename",
        "--institution",
        "Institution",
        "--email",
        "test@email.de",
        Path(datafiles, "metadata.csv").as_posix(),
    ]

    result = test_runner.invoke(args=args)
    assert result.exit_code == 0
    request_file = _get_single_request(datafiles)
    expected_template = json.loads(JSON_TEMPLATE)
    project_template = json.load(open(request_file))
    assert project_template == expected_template


@pytest.mark.datafiles(Path(DATA_DIR, "metadata.csv"))
def test_create_template_extra_columns(test_runner, datafiles, setup, mock_services):
    dataset_csv = Path(datafiles, "metadata.csv")
    text = dataset_csv.read_text()
    text = text.replace("extra1", "assembly_id")
    text = text.replace("extra2", "note")
    dataset_csv.write_text(text)

    modified_template = JSON_TEMPLATE.replace(
        "file=filename1.bedrmod, title=Title dataset 1", "note1"
    )
    modified_template = modified_template.replace(
        "file=filename2.bedrmod, title=Title dataset 2", "note2"
    )
    modified_template = modified_template.replace(
        '"assembly_id": null',
        '"assembly_id": 1',
        1,
    )
    modified_template = modified_template.replace(
        '"assembly_id": null', '"assembly_id": 2'
    )

    args = [
        "project",
        "create-template",
        "--yes",
        "--title",
        "Test title",
        "--summary",
        "Long summary.",
        "--surname",
        "Surname",
        "--forename",
        "Forename",
        "--institution",
        "Institution",
        "--email",
        "test@email.de",
        dataset_csv.as_posix(),
    ]

    result = test_runner.invoke(args=args)
    assert result.exit_code == 0
    request_file = _get_single_request(datafiles)
    expected_template = json.loads(modified_template)
    project_template = json.load(open(request_file))
    assert project_template == expected_template


def test_add_project(Session, test_runner, tmp_path, setup, mock_services):
    d = tmp_path / "t_data" / "metadata" / "project_requests"
    request_template = d / "XXXXXXXXXXXX.json"
    with open(request_template, "w") as fh:
        json.dump(json.loads(JSON_TEMPLATE), fh, indent=4)

    with Session() as session:
        session.add(User(email="test@email.de", state=UserState.active))
        session.commit()

    result = test_runner.invoke(
        args=["project", "add", "--yes", "XXXXXXXXXXXX", "--add-user"]
    )
    assert result.exit_code == 0
    with Session() as session:
        smid = session.scalar(select(Project.id))
    d = tmp_path / "t_data" / "metadata"
    project_template = d / f"{smid}.json"

    with Session() as session:
        # selections of the project only (the selection exists with data)
        assert session.scalar(select(func.count()).select_from(ProjectSelection)) == 2
        assert session.scalar(select(func.count()).select_from(Selection)) == 0
        assert session.scalar(select(func.count()).select_from(Project)) == 1
        assert (
            session.scalar(select(func.count()).select_from(UserProjectAssociation))
            == 1
        )
    assert Path(request_template).exists() is False
    assert Path(project_template).exists() is True


SELECTION_ARGS = [
    "--rna-type",
    "WTS",
    "--modification",
    "m6A",
    "--taxid",
    "9606",
    "--cto",
    "Cell type 1",
    "--method",
    "Antibody-based sequencing",
    "--technology",
    "Technology 1",
]


def test_add_selection(Session, test_runner, setup, project, mock_services):
    args = ["project", "add-selection", "--yes", *SELECTION_ARGS, "12345678"]
    result = test_runner.invoke(args=args)
    assert result.exit_code == 0
    # idempotent
    result = test_runner.invoke(args=args)
    assert result.exit_code == 0

    with Session() as session:
        rows = session.execute(select(ProjectSelection)).scalars().all()
        assert [(r.project_id, r.modification_id) for r in rows] == [("12345678", 1)]
        # a selection exists only with data
        assert session.scalar(select(func.count()).select_from(Selection)) == 0


def test_add_selection_no_such_project(
    Session, test_runner, setup, project, mock_services, caplog
):
    args = ["project", "add-selection", "--yes", *SELECTION_ARGS, "XXXXXXXX"]
    result = test_runner.invoke(args=args)
    assert result.exit_code == 1
    assert "No such SMID 'XXXXXXXX'" in caplog.text
    with Session() as session:
        assert session.scalar(select(func.count()).select_from(ProjectSelection)) == 0


def test_add_selection_invalid_input(
    Session, test_runner, setup, project, mock_services, caplog
):
    args = SELECTION_ARGS.copy()
    args[args.index("m6A")] = "nonexistent"
    result = test_runner.invoke(
        args=["project", "add-selection", "--yes", *args, "12345678"]
    )
    assert result.exit_code == 1
    assert "invalid input value" in caplog.text
    with Session() as session:
        assert session.scalar(select(func.count()).select_from(ProjectSelection)) == 0


def test_delete_project(
    Session,
    test_runner,
    tmp_path,
    bam_file,
    annotation,
    project_selection,
    mock_services,
):
    d = tmp_path / "t_data" / "metadata"
    project_template = Path(d, "12345678.json")
    project_template.touch()

    d = tmp_path / "t_data" / "cache" / "gene" / "selection"
    gene_cache = []
    for r in range(1, 5):
        p = Path(d, str(r))
        p.touch()
        gene_cache.append(p)

    d = tmp_path / "t_data" / "bam_files"
    bam_files = []
    with Session() as session:
        bam_storage = session.execute(select(BamFile.storage_file_name)).scalars().all()
        for r in bam_storage:
            p = Path(d, str(r))
            p.touch()
            bam_files.append(p)

    result = test_runner.invoke(args=["project", "delete", "--yes", "12345678"])
    assert result.exit_code == 0

    with Session() as session:
        assert session.scalar(select(func.count()).select_from(Selection)) == 1
        # all project selections of the fixture belong to the deleted project
        assert session.scalar(select(func.count()).select_from(ProjectSelection)) == 0
        assert session.scalar(select(func.count()).select_from(DataAnnotation)) == 0
        assert session.scalar(select(func.count()).select_from(Data)) == 0
        assert (
            session.scalar(
                select(func.count()).select_from(DatasetModificationAssociation)
            )
            == 1
        )
        assert session.scalar(select(func.count()).select_from(BamFile)) == 0
        assert session.scalar(select(func.count()).select_from(Dataset)) == 1
        assert session.scalar(select(func.count()).select_from(ProjectSource)) == 0
        assert (
            session.scalar(select(func.count()).select_from(UserProjectAssociation))
            == 0
        )
        assert session.scalar(select(func.count()).select_from(Project)) == 1
        assert session.scalar(select(func.count()).select_from(ProjectContact)) == 1

    assert project_template.exists() is False
    for p in gene_cache:
        assert p.exists() is False
    for p in bam_files:
        assert p.exists() is False
    # cache update is triggered first upon deletion
    d = tmp_path / "t_data" / FileService.INDEX_CACHE_DEST
    for chart_type in SunburstChartType:
        with open(Path(d, f"sunburst_{chart_type.value}.json")) as fh:
            assert fh.read() == EXPECTED_CHARTS[chart_type.value]


def test_delete_project_frozen(
    Session, test_runner, bam_file, project_selection, mock_services, frozen, caplog
):
    models = (Project, Dataset, Data, BamFile, Selection)

    def _counts():
        with Session() as session:
            return [
                session.scalar(select(func.count()).select_from(model))
                for model in models
            ]

    counts = _counts()
    result = test_runner.invoke(args=["project", "delete", "--yes", "12345678"])
    assert result.exit_code == 1
    assert (
        "Failed to delete project '12345678'. "
        f"Writes are frozen during upgrade {frozen} (staged)." in caplog.text
    )
    # nothing is deleted, not even a selection
    assert _counts() == counts

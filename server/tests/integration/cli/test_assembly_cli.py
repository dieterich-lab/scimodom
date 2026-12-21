from pathlib import Path

import pytest
from flask import Flask
from sqlalchemy import select

from scimodom.database.models import Assembly
from scimodom.cli.assembly import assembly_cli
from scimodom.services.administration.assembly.provision import (
    AssemblyProvisioningService,
)
from scimodom.services.assembly import AssemblyService
from scimodom.services.ensembl import EnsemblAssemblyClient
from scimodom.services.external import ExternalService
from scimodom.services.file import FileService
from scimodom.services.web import WebService
from tests.mocks.enums import MockEnsembl


def _get_file_service(Session, tmp_path):
    return FileService(
        session=Session(),
        data_path=Path(tmp_path, "t_data"),
        temp_path=Path(tmp_path, "t_temp"),
        upload_path=Path(tmp_path, "t_upload"),
        import_path=Path(tmp_path, "t_import"),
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


@pytest.fixture
def test_runner():
    app = Flask(__name__)
    app.register_blueprint(assembly_cli)
    yield app.test_cli_runner()


@pytest.fixture
def mock_services(mocker, Session, tmp_path):
    mocker.patch("scimodom.services.ensembl.Ensembl", MockEnsembl)
    mocker.patch(
        "scimodom.cli.assembly.get_assembly_provisioning_service",
        return_value=AssemblyProvisioningService(
            assembly_service=_get_assembly_service(Session, tmp_path)
        ),
    )


# tests
# Success relies on successful download from Ensembl;
# the test asserts if files are there, but not their content.
# It is not run by default, use "pytest -m network".


@pytest.mark.network
def test_add_assembly(Session, tmp_path, test_runner, setup, mock_services):
    result = test_runner.invoke(
        args=[
            "assembly",
            "add",
            "--yes",
            "--traceback",
            "--release",
            "110",
            "--archive",
            "jul2023",
            "9606",
        ]
    )
    assert result.exit_code == 0

    with Session() as session:
        # the fixture's assemblies: GRCh38 (id 1) gets its files; chains
        # are files stored with their target, the assemblies they come
        # from get no record
        names = session.scalars(select(Assembly.name).order_by(Assembly.id)).all()
        assert names == ["GRCh38", "GRCm38", "GRCh37"]

    d = tmp_path / "t_data" / FileService.ASSEMBLY_DEST / "Homo_sapiens"
    for assembly in ["GRCh37", "NCBI34", "NCBI35", "NCBI36"]:
        assert Path(
            d, "GRCh38", FileService.CHAIN_DEST, f"{assembly}_to_GRCh38.chain.gz"
        ).is_file()
    chroms = [str(c) for c in range(1, 23)]
    chroms.extend(["X", "Y", "MT"])
    for chrom in chroms:
        for ext in ["", ".fai", ".gzi"]:
            assert Path(
                d, "GRCh38", f"Homo_sapiens.GRCh38.dna.chromosome.{chrom}.fa.gz{ext}"
            ).is_file()
    assert Path(d, "GRCh38", "manifest.json").is_file()
    assert Path(d, "GRCh38", "chrom.sizes").is_file()

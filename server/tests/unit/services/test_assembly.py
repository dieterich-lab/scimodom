import json
from io import StringIO, BytesIO
from pathlib import Path

import pytest
from requests import HTTPError, Response
from sqlalchemy.exc import NoResultFound

from scimodom.database.models import Assembly, CurrentAnnotation
from scimodom.services.assembly import (
    AssemblyService,
    AssemblyManifestNotFoundError,
    AssemblyNotFoundError,
    AssemblyVersionError,
    AssemblyAbortedError,
    LiftOverError,
)
from scimodom.utils.specs.enums import AssemblyFileType
from tests.mocks.ensembl import (
    GENE_BUILD,
    NEWEST_GENE_BUILD,
    MockEnsemblClient,
)
from tests.mocks.io import MockStringIO, MockBytesIO
from tests.mocks.web import MockWebService

INFO = """{
\t"assembly_accession": "GCA_000001405.29",
\t"assembly_date": "2013-12",
\t"assembly_name": "GRCh38.p14",
\t"coord_system_versions": [
\t\t"GRCh38",
\t\t"GRCh37",
\t\t"NCBI36",
\t\t"NCBI35",
\t\t"NCBI34"
\t]
}"""


EXPECTED_CHROM_SIZES = """1\t248956422
2\t242193529
X\t156040895
"""

EXPECTED_RELEASE_JSON = """{
\t"releases": [
\t\t110
\t]
}"""

DATA_RELEASE = {"releases": [110]}

# what the assembly manifest looks like on disk
MANIFEST = json.dumps(
    {
        "schema_version": 1,
        "assembly": json.loads(INFO),
        "source": {
            "provider": "ensembl",
            "release": 110,
            "archive": "jul2023",
            "fetched_at": "2024-01-01T00:00:00+00:00",
            "data_release_response": DATA_RELEASE,
        },
    }
)

DNA_URLS = {
    "mock://dna/chromosome.1": b"foo1",
    "mock://dna/chromosome.2": b"foo2",
    "mock://dna/chromosome.X": b"foox",
}


def assert_manifest(file_service, path="/data/assembly/9606/GRCh38/manifest.json"):
    """The manifest holds the assembly info and the install provenance.

    'fetched_at' is not asserted, it is the time of the run.
    """
    written = json.loads(file_service.created_files_by_name[path].final_content)
    assert written["schema_version"] == 1
    assert written["assembly"] == json.loads(INFO)
    source = written["source"]
    assert source["provider"] == "ensembl"
    assert source["release"] == 110
    assert source["archive"] == "jul2023"
    assert source["data_release_response"] == DATA_RELEASE
    assert source["fetched_at"]


def _http_error(status):
    response = Response()
    response.status_code = status
    return HTTPError(response=response)


class MockExternalService:
    def __init__(self):
        self.chain_files = []

    def get_crossmap_output(
        self, raw_file, chain_file, unmapped=None, chrom_id="s"
    ):  # noqa
        self.chain_files.append(chain_file)
        return "lifted.bed", unmapped


class MockFileService:
    """Files by path, every path includes the assembly name."""

    def __init__(self):
        self.opened_files_by_name: dict[str, StringIO | BytesIO] = {}
        self.created_files_by_name: dict[str, MockStringIO | MockBytesIO] = {}
        self.lines_by_name: dict[str, int] = {}
        self.existing_assemblies: list[tuple[int, str]] = []
        self.deleted_assemblies: list[tuple[int, str]] = []
        self.deleted_chain_files: list[tuple[int, str, str]] = []

    @staticmethod
    def open_file_for_reading(path: str) -> str:
        return path

    @staticmethod
    def get_assembly_file_path(
        taxa_id: int,
        file_type: AssemblyFileType,
        assembly_name: str | None = None,
        chrom: str | None = None,
        target_assembly_name: str | None = None,
    ) -> Path:
        assert assembly_name is not None
        if AssemblyFileType.is_chain(file_type):
            assert target_assembly_name is not None
            return Path(
                f"/data/assembly/{taxa_id}/{target_assembly_name}/chain/"
                f"{assembly_name}_to_{target_assembly_name}.chain.gz"
            )
        root = f"/data/assembly/{taxa_id}/{assembly_name}"
        if file_type == AssemblyFileType.DNA:
            return Path(f"{root}/chromosome.{chrom}.fa.gz")
        elif file_type == AssemblyFileType.DNA_IDX:
            return Path(f"{root}/chromosome.{chrom}.fa.gz.fai")
        elif file_type == AssemblyFileType.DNA_BGZ:
            return Path(f"{root}/chromosome.{chrom}.fa.gz.gzi")
        return Path(f"{root}/{file_type.value}")

    def open_assembly_file(
        self, taxa_id: int, file_type: AssemblyFileType, assembly_name: str
    ) -> StringIO | BytesIO:
        name = self.get_assembly_file_path(taxa_id, file_type, assembly_name).as_posix()
        try:
            file = self.opened_files_by_name[name]
        except KeyError as exc:
            # as the real file service does, cf. open()
            raise FileNotFoundError(name) from exc
        # callers close what they open, so hand out a new handle each
        # time, as open() does; snapshot the content on first access
        if isinstance(file, (MockStringIO, MockBytesIO)) and file.closed:
            file = file.final_content
        elif isinstance(file, (StringIO, BytesIO)):
            file = file.getvalue()
            self.opened_files_by_name[name] = file
        return BytesIO(file) if isinstance(file, bytes) else StringIO(file)

    def create_assembly_file(
        self, taxa_id: int, file_type: AssemblyFileType, assembly_name: str
    ) -> MockStringIO:
        name = self.get_assembly_file_path(taxa_id, file_type, assembly_name).as_posix()
        new_file = MockStringIO()
        self.created_files_by_name[name] = new_file
        # the chromosomes written are read back, once closed
        if file_type == AssemblyFileType.CHROM:
            self.opened_files_by_name[name] = new_file
        return new_file

    def create_chain_file(
        self, taxa_id: int, assembly_name: str, target_assembly_name: str
    ) -> MockBytesIO:
        name = self.get_assembly_file_path(
            taxa_id,
            AssemblyFileType.CHAIN,
            assembly_name=assembly_name,
            target_assembly_name=target_assembly_name,
        ).as_posix()
        new_file = MockBytesIO()
        self.created_files_by_name[name] = new_file
        return new_file

    def create_dna_sequence_file(
        self, taxa_id: int, chrom: str, assembly_name: str
    ) -> MockBytesIO:
        name = self.get_assembly_file_path(
            taxa_id, AssemblyFileType.DNA, assembly_name=assembly_name, chrom=chrom
        ).as_posix()
        new_file = MockBytesIO()
        self.created_files_by_name[name] = new_file
        return new_file

    def index_dna_sequence_file(
        self, taxa_id: int, chrom: str, assembly_name: str
    ) -> None:
        for file_type in [AssemblyFileType.DNA_IDX, AssemblyFileType.DNA_BGZ]:
            name = self.get_assembly_file_path(
                taxa_id, file_type, assembly_name=assembly_name, chrom=chrom
            ).as_posix()
            self.created_files_by_name[name] = MockBytesIO()

    def check_if_assembly_exists(self, taxa_id: int, assembly_name: str) -> bool:
        return (taxa_id, assembly_name) in self.existing_assemblies

    def delete_assembly(self, taxa_id: int, assembly_name: str):
        self.deleted_assemblies.append((taxa_id, assembly_name))

    def delete_chain_file(self, taxa_id: int, assembly_name: str, target: str):
        self.deleted_chain_files.append((taxa_id, assembly_name, target))

    def count_lines(self, path):
        return self.lines_by_name[path]


class FlakyWebService:
    def __init__(self, status):
        self.status = status
        self.urls = []

    def stream_request_to_file(self, url, stream):
        self.urls.append(url)
        if "primary_assembly" not in url:
            raise _http_error(self.status)
        stream.write(b"ACGT")


@pytest.fixture
def file_service():
    yield MockFileService()


def _get_assembly_service(
    Session,
    file_service,
    gene_build=None,
    release=None,
    url_to_data=None,
):
    return AssemblyService(
        session=Session(),
        external_service=MockExternalService(),
        web_service=MockWebService(url_to_data=url_to_data),
        file_service=file_service,
        ensembl_client=MockEnsemblClient(
            gene_build=gene_build,
            release=release,
        ),
    )


def _add_manifest(file_service, assembly_name="GRCh38", taxa_id=9606, manifest=None):
    file_service.opened_files_by_name[
        f"/data/assembly/{taxa_id}/{assembly_name}/manifest.json"
    ] = StringIO(MANIFEST if manifest is None else manifest)


# tests


def test_get_by_id(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_id(3)
    assert assembly.name == "GRCh37"
    assert assembly.alt_name == "hg19"
    assert assembly.taxa_id == 9606


def test_get_by_id_fail(Session, file_service):
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(NoResultFound):
        service.get_by_id(1)


def test_get_by_name(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    assert service.get_by_name("GRCh37").id == 3


@pytest.mark.parametrize("name", ["grch37", "hg19"])
def test_get_by_name_fail(Session, file_service, setup, name):  # noqa
    # exact match
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(NoResultFound):
        service.get_by_name(name)


def test_get_by_name_is_exact(Session, file_service, setup, mocker):  # noqa
    # the database collation may ignore case: the name found is checked
    service = _get_assembly_service(Session, file_service)
    found = service.get_by_name("GRCh37")
    mocker.patch.object(
        service._session, "execute"
    ).return_value.scalar_one = lambda: found
    with pytest.raises(NoResultFound):
        service.get_by_name("grch37")


def test_get_chroms(Session, file_service, setup):  # noqa
    file_service.opened_files_by_name[
        "/data/assembly/9606/GRCh37/chrom.sizes"
    ] = StringIO("1\t12345\n\n2\t123456\n\n")
    service = _get_assembly_service(Session, file_service)
    assert service.get_chroms(service.get_by_id(3)) == [
        {"chrom": "1", "size": 12345},
        {"chrom": "2", "size": 123456},
    ]


def test_get_chroms_no_files(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(AssemblyNotFoundError) as exc:
        service.get_chroms(service.get_by_id(3))
    assert str(exc.value) == "No files for assembly 'GRCh37'."


# liftover


CHAIN = "/data/assembly/9606/GRCh38/chain/GRCh37_to_GRCh38.chain.gz"


@pytest.mark.parametrize(
    "unmapped,lifted,raw",
    [(0, 3, 3), (1, 3, 4)],
)
def test_create_lifted_file(unmapped, lifted, raw, Session, file_service, setup):
    file_service.lines_by_name["unmapped.bed"] = unmapped
    file_service.lines_by_name["to_be_lifted.bed"] = raw
    file_service.lines_by_name["lifted.bed"] = lifted
    service = _get_assembly_service(Session, file_service)
    target = service.get_by_id(1)
    assert (
        service.create_lifted_file(
            "GRCh37", target, "to_be_lifted.bed", unmapped_file="unmapped.bed"
        )
        == "lifted.bed"
    )
    # the chain is stored with its target
    assert service._external_service.chain_files == [CHAIN]


def test_create_lifted_file_fail_count(Session, file_service, setup):  # noqa
    file_service.lines_by_name["unmapped.bed"] = 1
    file_service.lines_by_name["to_be_lifted.bed"] = 3
    file_service.lines_by_name["lifted.bed"] = 2
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(LiftOverError) as exc:
        service.create_lifted_file(
            "GRCh37",
            service.get_by_id(1),
            "to_be_lifted.bed",
            unmapped_file="unmapped.bed",
        )
    assert str(exc.value) == "Liftover failed: 1 unmapped records out of 3"


def test_create_lifted_file_fail_same_assembly(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(AssemblyVersionError) as exc:
        service.create_lifted_file("GRCh38", service.get_by_id(1), "to_be_lifted.bed")
    assert str(exc.value) == "Cannot liftover from 'GRCh38' to itself."


def test_has_chain(Session, file_service, setup, mocker):  # noqa
    service = _get_assembly_service(Session, file_service)
    mocker.patch.object(Path, "is_file", lambda path: path.as_posix() == CHAIN)
    target = service.get_by_id(1)
    assert service.has_chain("GRCh37", target) is True
    assert service.has_chain("NCBI36", target) is False


# create


def test_create(Session, file_service, setup):  # noqa
    # GRCh37 has a record (setup), but no files: they are created
    gene_build = {**GENE_BUILD, "default_coord_system_version": "GRCh37"}
    service = _get_assembly_service(
        Session,
        file_service,
        gene_build=gene_build,
        release=DATA_RELEASE,
        url_to_data=DNA_URLS,
    )
    assembly = service.create(9606, "GRCh37", 110, "jul2023")
    assert assembly.id == 3
    root = "/data/assembly/9606/GRCh37"
    assert (
        file_service.created_files_by_name[f"{root}/chrom.sizes"].final_content
        == EXPECTED_CHROM_SIZES
    )
    assert_manifest(file_service, f"{root}/manifest.json")
    for chrom, data in [("1", b"foo1"), ("2", b"foo2"), ("X", b"foox")]:
        path = f"{root}/chromosome.{chrom}.fa.gz"
        assert file_service.created_files_by_name[path].final_content == data
        assert f"{path}.fai" in file_service.created_files_by_name
        assert f"{path}.gzi" in file_service.created_files_by_name
    # no other assembly is touched
    assert all(p.startswith(root) for p in file_service.created_files_by_name)


def test_create_new(Session, file_service, setup):  # noqa
    # the record is added once the files exist, nothing is current
    gene_build = {**GENE_BUILD, "default_coord_system_version": "GRCm39"}
    service = _get_assembly_service(
        Session,
        file_service,
        gene_build=gene_build,
        release=DATA_RELEASE,
        url_to_data=DNA_URLS,
    )
    assembly = service.create(10090, "GRCm39", 110, "jul2023", alt_name="mm39")
    with Session() as session:
        stored = session.get_one(Assembly, assembly.id)
        assert (stored.name, stored.alt_name, stored.taxa_id) == (
            "GRCm39",
            "mm39",
            10090,
        )
        assert (
            session.query(CurrentAnnotation).filter_by(assembly_id=assembly.id).count()
            == 0
        )


def test_create_exists(Session, file_service, setup):  # noqa
    file_service.existing_assemblies = [(9606, "GRCh38")]
    service = _get_assembly_service(Session, file_service)
    assert service.create(9606, "GRCh38", 110, "jul2023").id == 1
    assert file_service.created_files_by_name == {}


def test_create_orphaned_files(Session, file_service, setup):  # noqa
    file_service.existing_assemblies = [(10090, "GRCm39")]
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(FileExistsError):
        service.create(10090, "GRCm39", 110, "jul2023")


def test_create_build_error(Session, file_service, setup):  # noqa
    # the release is on another assembly
    service = _get_assembly_service(
        Session,
        file_service,
        gene_build=NEWEST_GENE_BUILD,
        release=DATA_RELEASE,
    )
    with pytest.raises(AssemblyVersionError) as exc:
        service.create(10090, "GRCm39", 110, "jul2023")
    assert (
        str(exc.value)
        == "Version mismatch for 'GRCm39': coord system version provides 'GRCh39'"
    )
    assert file_service.deleted_assemblies == [(10090, "GRCm39")]
    with Session() as session:
        assert session.query(Assembly).filter_by(name="GRCm39").count() == 0


def test_create_release_not_served(Session, file_service, setup):  # noqa
    # checked before anything is downloaded
    service = _get_assembly_service(Session, file_service, release={"releases": [112]})
    with pytest.raises(AssemblyVersionError) as exc:
        service.create(9606, "GRCh37", 110, "jul2023")
    assert str(exc.value) == (
        "Ensembl archive 'jul2023' serves release(s) [112], "
        "but release '110' was requested."
    )
    assert file_service.created_files_by_name == {}


def test_create_wrong_url(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(AssemblyAbortedError) as exc:  # traceback MockHTTPError
        service.create(10090, "GRCm39", 110, "jul2023")
    assert str(exc.value) == "Aborted: Could not create system files for 'GRCm39'"
    assert file_service.deleted_assemblies == [(10090, "GRCm39")]
    with Session() as session:
        assert session.query(Assembly).filter_by(name="GRCm39").count() == 0


def test_cleanup_failure_does_not_mask_error(Session, file_service, setup):  # noqa
    def fail(taxa_id, assembly_name):
        raise FileNotFoundError("gone")

    file_service.delete_assembly = fail
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(AssemblyAbortedError):
        service.create(9606, "GRCh37", 110, "jul2023")


def test_cleanup_unexpected_failure_is_logged(
    Session, file_service, setup, caplog  # noqa
):
    def fail(taxa_id, assembly_name):
        raise PermissionError("denied")

    file_service.delete_assembly = fail
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(AssemblyAbortedError):
        service.create(9606, "GRCh37", 110, "jul2023")
    assert "Failed to remove files of assembly 'GRCh37'." in caplog.text


def test_get_provider_assembly_name(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service, gene_build=GENE_BUILD)
    assert service.get_provider_assembly_name(9606, "jul2023") == "GRCh38"


def test_dna_fallback_on_404(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    web = FlakyWebService(404)
    service._web_service = web
    service._download_dna_sequence(service.get_by_id(1), "Homo sapiens", "1", 110)
    assert len(web.urls) == 2 and "primary_assembly" in web.urls[1]


def test_dna_no_fallback_on_server_error(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    web = FlakyWebService(503)
    service._web_service = web
    with pytest.raises(HTTPError):
        service._download_dna_sequence(service.get_by_id(1), "Homo sapiens", "1", 110)
    assert len(web.urls) == 1


# chains


class ChainWebService:
    def __init__(self, status_by_url):
        self.status_by_url = status_by_url
        self.urls = []

    def stream_request_to_file(self, url, stream):
        self.urls.append(url)
        status = self.status_by_url.get(url, 200)
        if status == 500:
            raise RuntimeError("boom")
        if status != 200:
            raise _http_error(status)
        stream.write(b"chain")


def test_add_chain(Session, file_service, setup):  # noqa
    # to the assembly, from the release of its manifest
    _add_manifest(file_service)
    service = _get_assembly_service(Session, file_service)
    web = ChainWebService({})
    service._web_service = web
    service.add_chain(service.get_by_id(1), "GRCh37")
    assert web.urls == ["mock://chain/GRCh37_to_GRCh38"]
    assert file_service.created_files_by_name[CHAIN].final_content == b"chain"
    assert file_service.deleted_chain_files == []


@pytest.mark.parametrize(
    "status,error", [(404, HTTPError), (503, HTTPError), (500, RuntimeError)]
)
def test_add_chain_fails(Session, file_service, setup, status, error):  # noqa
    # the file being created is removed, the error is raised
    _add_manifest(file_service)
    service = _get_assembly_service(Session, file_service)
    service._web_service = ChainWebService({"mock://chain/NCBI36_to_GRCh38": status})
    with pytest.raises(error):
        service.add_chain(service.get_by_id(1), "NCBI36")
    assert file_service.deleted_chain_files == [(9606, "NCBI36", "GRCh38")]


def test_add_chain_exists(Session, file_service, setup, mocker):  # noqa
    # an existing file is kept
    _add_manifest(file_service)
    mocker.patch.object(
        file_service, "create_chain_file", side_effect=FileExistsError(CHAIN)
    )
    service = _get_assembly_service(Session, file_service)
    web = ChainWebService({})
    service._web_service = web
    with pytest.raises(FileExistsError):
        service.add_chain(service.get_by_id(1), "GRCh37")
    assert web.urls == []
    assert file_service.deleted_chain_files == []


def test_add_chain_failed_cleanup_is_logged(
    Session, file_service, setup, mocker, caplog  # noqa
):
    _add_manifest(file_service)
    mocker.patch.object(
        file_service, "delete_chain_file", side_effect=PermissionError("denied")
    )
    service = _get_assembly_service(Session, file_service)
    service._web_service = ChainWebService({"mock://chain/NCBI36_to_GRCh38": 500})
    with pytest.raises(RuntimeError):
        service.add_chain(service.get_by_id(1), "NCBI36")
    assert "Failed to remove chain from 'NCBI36' of assembly 'GRCh38'." in caplog.text


def test_add_chain_no_manifest(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(AssemblyManifestNotFoundError):
        service.add_chain(service.get_by_id(1), "GRCh37")


# manifest


def test_read_manifest(Session, file_service, setup):  # noqa
    _add_manifest(file_service)
    service = _get_assembly_service(Session, file_service)
    manifest = service._read_manifest(service.get_by_id(1))
    assert manifest["source"]["release"] == 110
    assert service.get_coord_system_versions(service.get_by_id(1)) == [
        "GRCh38",
        "GRCh37",
        "NCBI36",
        "NCBI35",
        "NCBI34",
    ]


def test_read_manifest_missing(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(AssemblyManifestNotFoundError) as exc:
        service._read_manifest(service.get_by_id(1))
    assert str(exc.value) == "No manifest for assembly 'GRCh38'"


def test_migrate_manifest(Session, file_service, setup):  # noqa
    root = "/data/assembly/9606/GRCh38"
    file_service.opened_files_by_name[f"{root}/info.json"] = StringIO(INFO)
    file_service.opened_files_by_name[f"{root}/release.json"] = StringIO(
        EXPECTED_RELEASE_JSON
    )
    service = _get_assembly_service(Session, file_service)
    path = service.migrate_manifest(service.get_by_id(1), 110, "jul2023")
    assert path == Path(f"{root}/manifest.json")
    assert_manifest(file_service)


def test_migrate_manifest_without_release_json(Session, file_service, setup):  # noqa
    root = "/data/assembly/9606/GRCh38"
    file_service.opened_files_by_name[f"{root}/info.json"] = StringIO(INFO)
    service = _get_assembly_service(Session, file_service)
    service.migrate_manifest(service.get_by_id(1), 110, "jul2023")
    written = json.loads(
        file_service.created_files_by_name[f"{root}/manifest.json"].final_content
    )
    assert written["source"]["data_release_response"] is None


def test_migrate_manifest_no_legacy_files(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(FileNotFoundError):
        service.migrate_manifest(service.get_by_id(1), 110, "jul2023")


# catalog


def test_get_assemblies(Session, file_service, setup):  # noqa
    _add_manifest(file_service)
    service = _get_assembly_service(Session, file_service)
    source = {"provider": "ensembl", "release": 110, "archive": "jul2023"}
    assert service.get_assemblies() == [
        # by taxon, then name; GRCh37 without files has no source
        {
            "id": 3,
            "name": "GRCh37",
            "alt_name": "hg19",
            "taxa_id": 9606,
            "taxa_name": "Homo sapiens",
            "source": None,
        },
        {
            "id": 1,
            "name": "GRCh38",
            "alt_name": "hg38",
            "taxa_id": 9606,
            "taxa_name": "Homo sapiens",
            "source": source,
        },
        {
            "id": 2,
            "name": "GRCm38",
            "alt_name": "mm10",
            "taxa_id": 10090,
            "taxa_name": "Mus musculus",
            "source": None,
        },
    ]


def test_get_assemblies_by_taxa(Session, file_service, setup):  # noqa
    # with or without a current annotation (GRCh37 has none)
    service = _get_assembly_service(Session, file_service)
    assert [row["name"] for row in service.get_assemblies(9606)] == [
        "GRCh37",
        "GRCh38",
    ]
    assert service.get_assemblies(7227) == []

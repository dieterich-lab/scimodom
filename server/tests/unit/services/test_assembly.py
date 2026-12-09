import json
from io import StringIO, BytesIO
from pathlib import Path

import pytest
from sqlalchemy import exists, select, func
from sqlalchemy.exc import NoResultFound

from scimodom.database.models import Assembly, CurrentAssembly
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

EXPECTED_INFO_JSON = INFO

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


def assert_manifest(file_service, taxa_id=9606):
    """The manifest holds the assembly info and the install provenance.

    'fetched_at' is not asserted, it is the time of the run.
    """
    written = json.loads(
        file_service.created_files_by_name[
            f"/data/assembly/{taxa_id}/manifest.json"
        ].final_content
    )
    assert written["schema_version"] == 1
    assert written["assembly"] == json.loads(EXPECTED_INFO_JSON)
    source = written["source"]
    assert source["provider"] == "ensembl"
    assert source["release"] == "110"
    assert source["archive"] == "jul2023"
    assert source["data_release_response"] == DATA_RELEASE
    assert source["fetched_at"]


class MockExternalService:
    def get_crossmap_output(
        self, raw_file, chain_file, unmapped=None, chrom_id="s"
    ):  # noqa
        return "lifted.bed", unmapped


class MockFileService:
    def __init__(self):
        self.opened_files_by_name: dict[str, StringIO | BytesIO] = {}
        self.created_files_by_name: dict[str, MockStringIO | MockBytesIO] = {}
        self.lines_by_name: dict[str, int] = {}
        self.existing_assemblies: list[tuple[int, str]] = []
        self.deleted_assemblies: list[tuple[int, str]] = []
        self.deleted_chain_files: list[tuple[int, str]] = []

    taxa_without_current_assembly: set[int] = set()

    @staticmethod
    def open_file_for_reading(path: str) -> str:
        return path

    @staticmethod
    def get_assembly_file_path(
        taxa_id: int,
        file_type: AssemblyFileType,
        assembly_name: str | None = None,
        chrom: str | None = None,
    ) -> Path:
        current_assembly_name = "GRCh38"
        if AssemblyFileType.is_chain(file_type):
            return Path((f"/data/assembly/{taxa_id}/{assembly_name}/chain.gz"))
        elif file_type == AssemblyFileType.DNA:
            return Path(
                (
                    f"/data/assembly/{taxa_id}/{current_assembly_name}/"
                    f"chromosome.{chrom}.fa.gz"
                )
            )
        elif file_type == AssemblyFileType.DNA_IDX:
            return Path(
                (
                    f"/data/assembly/{taxa_id}/{current_assembly_name}/"
                    f"chromosome.{chrom}.fa.gz.fai"
                )
            )
        elif file_type == AssemblyFileType.DNA_BGZ:
            return Path(
                (
                    f"/data/assembly/{taxa_id}/{current_assembly_name}/"
                    f"chromosome.{chrom}.fa.gz.gzi"
                )
            )
        else:
            return Path(f"/data/assembly/{taxa_id}/{file_type.value}")

    def open_assembly_file(
        self, taxa_id: int, file_type: AssemblyFileType
    ) -> StringIO | BytesIO:
        if AssemblyFileType.is_chain(file_type) or AssemblyFileType.is_fasta(file_type):
            raise NotImplementedError()
        if taxa_id in self.taxa_without_current_assembly:
            raise NoResultFound()
        name = self.get_assembly_file_path(taxa_id, file_type).as_posix()
        try:
            file = self.opened_files_by_name[name]
        except KeyError as exc:
            # as the real file service does, cf. open()
            raise FileNotFoundError(name) from exc
        # callers close what they open, so hand out a new handle each
        # time, as open() does; snapshot the content on first access
        if isinstance(file, (StringIO, BytesIO)):
            file = file.getvalue()
            self.opened_files_by_name[name] = file
        return BytesIO(file) if isinstance(file, bytes) else StringIO(file)

    def create_assembly_file(
        self, taxa_id: int, file_type: AssemblyFileType
    ) -> MockStringIO:
        if AssemblyFileType.is_chain(file_type) or AssemblyFileType.is_fasta(file_type):
            raise NotImplementedError()
        name = self.get_assembly_file_path(taxa_id, file_type).as_posix()
        new_file = MockStringIO()
        self.created_files_by_name[name] = new_file
        return new_file

    def create_chain_file(
        self, taxa_id: int, assembly_name: str, target_assembly_name=None
    ) -> MockBytesIO:
        name = self.get_assembly_file_path(
            taxa_id,
            AssemblyFileType.CHAIN,
            assembly_name=assembly_name,
        ).as_posix()
        new_file = MockBytesIO()
        self.created_files_by_name[name] = new_file
        return new_file

    def create_dna_sequence_file(self, taxa_id: int, chrom: str) -> MockBytesIO:
        name = self.get_assembly_file_path(
            taxa_id,
            AssemblyFileType.DNA,
            chrom=chrom,
        ).as_posix()
        new_file = MockBytesIO()
        self.created_files_by_name[name] = new_file
        return new_file

    def index_dna_sequence_file(self, taxa_id: int, chrom: str) -> None:
        for file_type in [AssemblyFileType.DNA_IDX, AssemblyFileType.DNA_BGZ]:
            name = self.get_assembly_file_path(
                taxa_id,
                file_type,
                chrom=chrom,
            ).as_posix()
            new_file = MockBytesIO()
            self.created_files_by_name[name] = new_file

    def check_if_assembly_exists(
        self, taxa_id: int, assembly_name: str | None = None
    ) -> bool:
        if assembly_name is None:
            assembly_name = "GRCh38"
        return (taxa_id, assembly_name) in self.existing_assemblies

    def delete_assembly(self, taxa_id: int, assembly_name: str):
        self.deleted_assemblies.append((taxa_id, assembly_name))

    def delete_chain_file(self, taxa_id: int, assembly_name: str, target=None):
        self.deleted_chain_files.append((taxa_id, assembly_name))

    def count_lines(self, path):
        return self.lines_by_name[path]


def _http_error(status):
    from requests import HTTPError, Response

    response = Response()
    response.status_code = status
    return HTTPError(response=response)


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


# tests


def test_current_is_read_on_each_call(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    assert service.get_current(9606).name == "GRCh38"
    session = service._session
    session.get(CurrentAssembly, 9606).assembly_id = 3
    session.commit()
    assert service.get_current(9606).name == "GRCh37"
    assert service.is_current(service.get_by_id(3))


def test_get_by_id(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_id(3)
    assert assembly.name == "GRCh37"
    assert assembly.alt_name == "hg19"
    assert assembly.taxa_id == 9606


def test_get_by_id_fail(Session):
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(NoResultFound):
        service.get_by_id(1)


def test_get_by_taxa_and_name(Session, file_service, setup):
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_taxa_and_name(9606, "GRCh37")
    assert assembly.id == 3


def test_get_by_taxa_and_name_fail(Session):
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(NoResultFound):
        service.get_by_taxa_and_name(9606, "GRCh37")


@pytest.mark.parametrize("assembly_id,is_current", [(1, True), (3, False)])
def test_is_current(assembly_id, is_current, Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_id(assembly_id)
    assert service.is_current(assembly) == is_current


def test_get_current(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    assert service.get_current(9606).name == "GRCh38"


def test_get_chroms(Session, file_service, setup):  # noqa
    file_service.opened_files_by_name["/data/assembly/9606/chrom.sizes"] = StringIO(
        "1\t12345\n2\t123456"
    )
    service = _get_assembly_service(Session, file_service)
    chroms = service.get_chroms(9606)
    expected_chroms = [{"chrom": "1", "size": 12345}, {"chrom": "2", "size": 123456}]
    for chrom, expected_chrom in zip(chroms, expected_chroms):
        assert chrom == expected_chrom


def test_get_chroms_ignores_blank_lines(Session, file_service, setup):  # noqa
    file_service.opened_files_by_name["/data/assembly/9606/chrom.sizes"] = StringIO(
        "1\t12345\n\n2\t123456\n\n"
    )
    service = _get_assembly_service(Session, file_service)
    assert service._get_seqids(9606) == ["1", "2"]
    file_service.opened_files_by_name["/data/assembly/9606/chrom.sizes"] = StringIO(
        "1\t12345\n\n2\t123456\n\n"
    )
    assert len(service.get_chroms(9606)) == 2


def test_create_lifted_file(Session, file_service, setup):  # noqa
    file_service.opened_files_by_name[
        "/data/assembly/9606/GRCh37/GRCh37_to_GRCh38.chain.gz"
    ] = BytesIO()
    file_service.lines_by_name["unmapped.bed"] = 0
    file_service.lines_by_name["to_be_lifted.bed"] = 3
    file_service.lines_by_name["lifted.bed"] = 3
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_id(3)
    assert (
        service.create_lifted_file(
            assembly, "to_be_lifted.bed", unmapped_file="unmapped.bed"
        )
        == "lifted.bed"
    )


def test_create_lifted_file_fail_count(Session, file_service, setup):  # noqa
    file_service.opened_files_by_name[
        "/data/assembly/9606/GRCh37/GRCh37_to_GRCh38.chain.gz"
    ] = BytesIO()
    file_service.lines_by_name["unmapped.bed"] = 1
    file_service.lines_by_name["to_be_lifted.bed"] = 3
    file_service.lines_by_name["lifted.bed"] = 2
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_id(3)
    with pytest.raises(LiftOverError) as exc:
        service.create_lifted_file(
            assembly, "to_be_lifted.bed", unmapped_file="unmapped.bed"
        )
    assert (str(exc.value)) == "Liftover failed: 1 unmapped records out of 3"
    assert exc.type == LiftOverError


def test_create_lifted_file_warning(Session, file_service, setup, caplog):  # noqa
    file_service.opened_files_by_name[
        "/data/assembly/9606/GRCh37/GRCh37_to_GRCh38.chain.gz"
    ] = BytesIO()
    file_service.lines_by_name["unmapped.bed"] = 1
    file_service.lines_by_name["to_be_lifted.bed"] = 4
    file_service.lines_by_name["lifted.bed"] = 3
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_id(3)
    service.create_lifted_file(
        assembly, "to_be_lifted.bed", unmapped_file="unmapped.bed"
    )
    assert caplog.messages == ["Liftover: 1 unmapped records."]


def test_create_lifted_file_fail_version(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_id(1)
    with pytest.raises(AssemblyVersionError) as exc:
        service.create_lifted_file(assembly, "raw_file")
    assert (str(exc.value)) == "Cannot liftover for current assembly."
    assert exc.type == AssemblyVersionError


def test_add_version(Session, file_service, setup, mocker):
    file_service.opened_files_by_name["/data/assembly/9606/manifest.json"] = StringIO(
        MANIFEST
    )
    service = _get_assembly_service(
        Session,
        file_service,
        url_to_data={"mock://chain/NCBI36_to_GRCh38": b"foo"},
    )
    service.add_version(9606, "NCBI36")
    with Session() as session:
        assert session.scalar(select(func.count()).select_from(Assembly)) == 4
        assert session.query(
            exists().where(Assembly.taxa_id == 9606, Assembly.name == "NCBI36")
        ).scalar()
    file = file_service.created_files_by_name["/data/assembly/9606/NCBI36/chain.gz"]
    assert file.final_content == b"foo"


def test_add_current_assembly_does_nothing(Session, file_service, setup, caplog):
    # add_version installs assemblies other than the current one: the
    # current one is set up by create_current, which states the Ensembl
    # snapshot it installs
    service = _get_assembly_service(Session, file_service, gene_build=GENE_BUILD)
    service.add_version(9606, "GRCh38")
    assert file_service.created_files_by_name == {}
    assert "Wrong method for current assembly 'GRCh38'" in caplog.text


def test_add_version_exist_in_database(Session, file_service, setup, mocker):
    file_service.opened_files_by_name["/data/assembly/9606/manifest.json"] = StringIO(
        MANIFEST
    )
    service = _get_assembly_service(
        Session,
        file_service,
        url_to_data={"mock://chain/GRCh37_to_GRCh38": b"foo"},
    )
    service.add_version(9606, "GRCh37")
    with Session() as session:
        assert session.scalar(select(func.count()).select_from(Assembly)) == 3
    file = file_service.created_files_by_name["/data/assembly/9606/GRCh37/chain.gz"]
    assert file.final_content == b"foo"


def test_add_version_exist_in_database_and_file_system(Session, file_service, setup):
    file_service.existing_assemblies = [(9606, "GRCh37")]
    service = _get_assembly_service(Session, file_service)
    service.add_version(9606, "GRCh37")
    with Session() as session:
        assert session.query(Assembly).count() == 3


def test_add_version_exist_in_file_system(Session, file_service):
    file_service.existing_assemblies = [(9606, "GRCh37")]
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(NoResultFound) as exc:
        service.add_version(9606, "GRCh37")
    assert exc.exconly() == (
        "sqlalchemy.exc.NoResultFound: No row was found when one was required\n"
        "Orphaned files detected: 'GRCh37' has files on the system but no database record"
    )


def test_add_version_no_current(Session, file_service):
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(NoResultFound) as exc:
        service.add_version(9606, "GRCh37")
    assert exc.exconly() == (
        "sqlalchemy.exc.NoResultFound: No row was found when one was required\n"
        "No database record for current assembly: Cannot add 'GRCh37'"
    )


def test_add_version_invalid_name(Session, file_service, setup, mocker):
    file_service.opened_files_by_name["/data/assembly/9606/manifest.json"] = StringIO(
        MANIFEST
    )
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(AssemblyNotFoundError) as exc:
        service.add_version(9606, "NCBI33")
    assert str(exc.value) == (
        "'NCBI33' for taxon '9606' not found. "
        "Valid assemblies are: 'GRCh38 GRCh37 NCBI36 NCBI35 NCBI34'"
    )
    with Session() as session:
        assert session.query(Assembly).count() == 3


def test_add_version_wrong_url(Session, file_service, setup, mocker):  # noqa
    file_service.opened_files_by_name["/data/assembly/9606/manifest.json"] = StringIO(
        MANIFEST
    )
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(AssemblyAbortedError) as exc:  # traceback MockHTTPError
        service.add_version(9606, "NCBI36")
    assert (str(exc.value)) == "Aborted: Could not add 'NCBI36'"
    # only the chain file created here is removed, no directory
    assert file_service.deleted_chain_files == [(9606, "NCBI36")]
    assert file_service.deleted_assemblies == []
    with Session() as session:
        assert session.query(Assembly).count() == 3


def test_create_current(Session, file_service, setup, mocker):
    file_service.opened_files_by_name["/data/assembly/9606/chrom.sizes"] = StringIO(
        "1\t248956422\n2\t242193529\nX\t156040895"
    )
    service = _get_assembly_service(
        Session,
        file_service,
        gene_build=GENE_BUILD,
        release={"releases": [110]},
        url_to_data={
            "mock://dna/chromosome.1": b"foo1",
            "mock://dna/chromosome.2": b"foo2",
            "mock://dna/chromosome.X": b"foox",
        },
    )
    assembly = service.get_by_id(1)
    service.create_current(assembly, "110", "jul2023")
    with Session() as session:
        assert session.query(Assembly).count() == 3
    assert (
        file_service.created_files_by_name[
            "/data/assembly/9606/chrom.sizes"
        ].final_content
        == EXPECTED_CHROM_SIZES
    )
    assert_manifest(file_service)
    assert (
        file_service.created_files_by_name[
            "/data/assembly/9606/GRCh38/chromosome.1.fa.gz"
        ].final_content
        == b"foo1"
    )
    assert (
        "/data/assembly/9606/GRCh38/chromosome.1.fa.gz.fai"
        in file_service.created_files_by_name
    )
    assert (
        "/data/assembly/9606/GRCh38/chromosome.1.fa.gz.gzi"
        in file_service.created_files_by_name
    )
    assert (
        file_service.created_files_by_name[
            "/data/assembly/9606/GRCh38/chromosome.2.fa.gz"
        ].final_content
        == b"foo2"
    )
    assert (
        "/data/assembly/9606/GRCh38/chromosome.2.fa.gz.fai"
        in file_service.created_files_by_name
    )
    assert (
        "/data/assembly/9606/GRCh38/chromosome.2.fa.gz.gzi"
        in file_service.created_files_by_name
    )
    assert (
        file_service.created_files_by_name[
            "/data/assembly/9606/GRCh38/chromosome.X.fa.gz"
        ].final_content
        == b"foox"
    )
    assert (
        "/data/assembly/9606/GRCh38/chromosome.X.fa.gz.fai"
        in file_service.created_files_by_name
    )
    assert (
        "/data/assembly/9606/GRCh38/chromosome.X.fa.gz.gzi"
        in file_service.created_files_by_name
    )


def test_create_current_wrong_version(Session, file_service, setup):  # noqa
    service = _get_assembly_service(
        Session,
        file_service,
    )
    assembly = service.get_by_id(3)
    with pytest.raises(AssemblyVersionError) as exc:
        service.create_current(assembly, "110", "jul2023")
    assert (str(exc.value)) == "'GRCh37' is not the current assembly of taxon '9606'."
    assert exc.type == AssemblyVersionError


def test_create_current_exist_in_file_system(Session, file_service, setup):  # noqa
    file_service.existing_assemblies = [(9606, "GRCh38")]
    file_service.opened_files_by_name["/data/assembly/9606/manifest.json"] = StringIO(
        MANIFEST
    )
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_id(1)
    service.create_current(assembly, "110", "jul2023")
    assert file_service.created_files_by_name == {}


def test_create_current_exist_from_other_release(Session, file_service, setup):  # noqa
    # files of another snapshot are not adopted, nor deleted
    file_service.existing_assemblies = [(9606, "GRCh38")]
    file_service.opened_files_by_name["/data/assembly/9606/manifest.json"] = StringIO(
        MANIFEST
    )
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_id(1)
    with pytest.raises(AssemblyVersionError) as exc:
        service.create_current(assembly, "116", "jun2026")
    assert str(exc.value) == (
        "'GRCh38' is installed from Ensembl release 110 (jul2023), "
        "not 116 (jun2026)."
    )
    assert file_service.deleted_assemblies == []


def test_create_current_build_error(Session, file_service, setup, mocker):
    service = _get_assembly_service(
        Session,
        file_service,
        gene_build=NEWEST_GENE_BUILD,
        release=DATA_RELEASE,
    )
    assembly = service.get_by_id(1)
    with pytest.raises(AssemblyVersionError) as exc:
        service.create_current(assembly, "110", "jul2023")
    assert (
        str(exc.value)
    ) == "Version mismatch for 'GRCh38': coord system version provides 'GRCh39'"
    assert exc.type == AssemblyVersionError
    assert file_service.deleted_assemblies == [(9606, "GRCh38")]


def test_create_current_release_not_served(Session, file_service, setup):
    # the archive must serve the release that was requested; this is
    # checked before anything is downloaded
    service = _get_assembly_service(
        Session,
        file_service,
        release={"releases": [112]},
    )
    assembly = service.get_by_id(1)
    with pytest.raises(AssemblyVersionError) as exc:
        service.create_current(assembly, "110", "jul2023")
    assert (str(exc.value)) == (
        "Ensembl archive 'jul2023' serves release(s) [112], "
        "but release '110' was requested."
    )
    assert file_service.created_files_by_name == {}
    assert file_service.deleted_assemblies == [(9606, "GRCh38")]


def test_create_current_explicit_release_and_archive(Session, file_service, setup):
    file_service.opened_files_by_name["/data/assembly/9606/chrom.sizes"] = StringIO(
        "1\t248956422\n2\t242193529\nX\t156040895"
    )
    service = _get_assembly_service(
        Session,
        file_service,
        gene_build=GENE_BUILD,
        release={"releases": [112]},
        url_to_data={
            "mock://dna/chromosome.1": b"foo1",
            "mock://dna/chromosome.2": b"foo2",
            "mock://dna/chromosome.X": b"foox",
        },
    )
    assembly = service.get_by_id(1)
    service.create_current(assembly, release="112", archive="may2024")
    written = json.loads(
        file_service.created_files_by_name[
            "/data/assembly/9606/manifest.json"
        ].final_content
    )
    assert written["source"]["release"] == "112"
    assert written["source"]["archive"] == "may2024"


def test_create_current_wrong_url(Session, file_service, setup, mocker):  # noqa
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_id(1)
    with pytest.raises(AssemblyAbortedError) as exc:  # traceback MockHTTPError
        service.create_current(assembly, "110", "jul2023")
    assert str(exc.value) == "Aborted: Could not create system files for 'GRCh38'"
    assert exc.type == AssemblyAbortedError
    assert file_service.deleted_assemblies == [(9606, "GRCh38")]


def test_cleanup_failure_does_not_mask_error(
    Session, file_service, setup, mocker
):  # noqa
    def fail(taxa_id, assembly_name):
        raise FileNotFoundError("gone")

    file_service.delete_assembly = fail
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_id(1)
    with pytest.raises(AssemblyAbortedError) as exc:
        service.create_current(assembly, "110", "jul2023")
    assert str(exc.value) == "Aborted: Could not create system files for 'GRCh38'"


def test_cleanup_unexpected_failure_is_logged(
    Session, file_service, setup, mocker, caplog  # noqa
):
    def fail(taxa_id, assembly_name):
        raise PermissionError("denied")

    file_service.delete_assembly = fail
    service = _get_assembly_service(Session, file_service)
    assembly = service.get_by_id(1)
    with pytest.raises(AssemblyAbortedError):
        service.create_current(assembly, "110", "jul2023")
    assert "Failed to remove files for assembly 'GRCh38'." in caplog.text


def test_get_organism(Session, file_service, setup):
    service = _get_assembly_service(Session, file_service)
    assert service._get_organism(10090) == "Mus musculus"


def test_dna_fallback_on_404(Session, file_service, setup, mocker):  # noqa
    service = _get_assembly_service(Session, file_service)
    web = FlakyWebService(404)
    service._web_service = web
    assembly = service.get_by_id(1)
    service._download_dna_sequence(assembly, "Homo sapiens", "1", "110")
    assert len(web.urls) == 2 and "primary_assembly" in web.urls[1]
    print(file_service.created_files_by_name)


def test_dna_no_fallback_on_server_error(Session, file_service, setup, mocker):  # noqa
    from requests import HTTPError

    service = _get_assembly_service(Session, file_service)
    web = FlakyWebService(503)
    service._web_service = web
    assembly = service.get_by_id(1)
    with pytest.raises(HTTPError):
        service._download_dna_sequence(assembly, "Homo sapiens", "1", "110")
    assert len(web.urls) == 1


# manifest


def test_read_manifest(Session, file_service, setup):
    file_service.opened_files_by_name["/data/assembly/9606/manifest.json"] = StringIO(
        MANIFEST
    )
    service = _get_assembly_service(Session, file_service)
    manifest = service._read_manifest(9606)
    assert manifest["source"]["release"] == 110
    assert manifest["source"]["archive"] == "jul2023"
    assert manifest["assembly"]["coord_system_versions"] == [
        "GRCh38",
        "GRCh37",
        "NCBI36",
        "NCBI35",
        "NCBI34",
    ]


def test_read_manifest_missing_points_at_migration(Session, file_service, setup):
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(AssemblyManifestNotFoundError) as exc:
        service._read_manifest(9606)
    assert "No manifest for taxon '9606'" in str(exc.value)


def test_migrate_manifest(Session, file_service, setup):
    # an existing installation has info.json and release.json
    file_service.opened_files_by_name["/data/assembly/9606/info.json"] = StringIO(INFO)
    file_service.opened_files_by_name["/data/assembly/9606/release.json"] = StringIO(
        EXPECTED_RELEASE_JSON
    )
    service = _get_assembly_service(Session, file_service)
    path = service.migrate_manifest(9606, "110", "jul2023")
    assert path == Path("/data/assembly/9606/manifest.json")
    assert_manifest(file_service)


def test_migrate_manifest_without_release_json(Session, file_service, setup):
    # release.json was only ever written, never read: a missing one is
    # not a reason to refuse the migration
    file_service.opened_files_by_name["/data/assembly/9606/info.json"] = StringIO(INFO)
    service = _get_assembly_service(Session, file_service)
    service.migrate_manifest(9606, "110", "jul2023")
    written = json.loads(
        file_service.created_files_by_name[
            "/data/assembly/9606/manifest.json"
        ].final_content
    )
    assert written["assembly"] == json.loads(EXPECTED_INFO_JSON)
    assert written["source"]["data_release_response"] is None


def test_migrate_manifest_no_legacy_files(Session, file_service, setup):
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(FileNotFoundError):
        service.migrate_manifest(9606, "110", "jul2023")


def test_add_version_chain_release_from_manifest(Session, file_service, setup):
    # a chain file maps onto the current assembly, so it comes from the
    # release the current assembly was installed from, not from a
    # global constant
    file_service.opened_files_by_name["/data/assembly/9606/manifest.json"] = StringIO(
        json.dumps(
            {
                "schema_version": 1,
                "assembly": json.loads(INFO),
                "source": {
                    "provider": "ensembl",
                    "release": 112,
                    "archive": "may2024",
                    "fetched_at": "2024-01-01T00:00:00+00:00",
                    "data_release_response": {"releases": [112]},
                },
            }
        )
    )
    service = _get_assembly_service(
        Session,
        file_service,
        url_to_data={"mock://chain/GRCh37_to_GRCh38": b"chain"},
    )
    service.add_version(9606, "GRCh37")
    assert (
        file_service.created_files_by_name[
            "/data/assembly/9606/GRCh37/chain.gz"
        ].final_content
        == b"chain"
    )
    assert service._get_installed_release(9606) == "112"


# catalog


def test_get_assemblies(Session, file_service, setup):  # noqa
    file_service.opened_files_by_name["/data/assembly/9606/manifest.json"] = StringIO(
        MANIFEST
    )
    file_service.opened_files_by_name["/data/assembly/10090/manifest.json"] = StringIO(
        MANIFEST
    )
    service = _get_assembly_service(Session, file_service)

    assert service.get_assemblies() == [
        # ordered by taxon, then name: the current assembly is not
        # first, a consumer has to read `current`
        {
            "id": 3,
            "name": "GRCh37",
            "alt_name": "hg19",
            "taxa_id": 9606,
            "taxa_name": "Homo sapiens",
            "current": False,
            # kept to lift over from, and installed from the
            # snapshot the manifest records: add_version reads the
            # release from there, so it cannot be another one
            "source": {"provider": "ensembl", "release": "110", "archive": "jul2023"},
        },
        {
            "id": 1,
            "name": "GRCh38",
            "alt_name": "hg38",
            "taxa_id": 9606,
            "taxa_name": "Homo sapiens",
            "current": True,
            "source": {"provider": "ensembl", "release": "110", "archive": "jul2023"},
        },
        {
            "id": 2,
            "name": "GRCm38",
            "alt_name": "mm10",
            "taxa_id": 10090,
            "taxa_name": "Mus musculus",
            "current": True,
            "source": {"provider": "ensembl", "release": "110", "archive": "jul2023"},
        },
    ]


def test_get_assemblies_by_taxa(Session, file_service, setup):  # noqa
    file_service.opened_files_by_name["/data/assembly/9606/manifest.json"] = StringIO(
        MANIFEST
    )
    service = _get_assembly_service(Session, file_service)
    assert [row["name"] for row in service.get_assemblies(9606)] == [
        "GRCh37",
        "GRCh38",
    ]


@pytest.mark.parametrize(
    "current,expected",
    [
        (None, ["GRCh37", "GRCh38", "GRCm38"]),
        (True, ["GRCh38", "GRCm38"]),
        (False, ["GRCh37"]),
    ],
)
def test_get_assemblies_by_current(
    current, expected, Session, file_service, setup
):  # noqa
    # absent means unfiltered, as before; False gives the assemblies
    # kept only to lift over from
    file_service.opened_files_by_name["/data/assembly/9606/manifest.json"] = StringIO(
        MANIFEST
    )
    file_service.opened_files_by_name["/data/assembly/10090/manifest.json"] = StringIO(
        MANIFEST
    )
    service = _get_assembly_service(Session, file_service)
    assert [row["name"] for row in service.get_assemblies(current=current)] == expected


def test_get_assemblies_without_manifest(Session, file_service, setup):  # noqa
    # an assembly installed before the manifest existed: the rest of
    # the catalog must still be served, cf. 'flask assembly
    # migrate-manifest'
    service = _get_assembly_service(Session, file_service)
    assert [
        (row["name"], row["current"], row["source"])
        for row in service.get_assemblies(9606)
    ] == [("GRCh37", False, None), ("GRCh38", True, None)]


def test_get_assemblies_reads_one_manifest_per_organism(
    Session, file_service, setup, mocker
):  # noqa
    # the manifest is the organism's, not the assembly's: reading it
    # once per row would read the same file for every assembly of
    # the organism
    file_service.opened_files_by_name["/data/assembly/9606/manifest.json"] = StringIO(
        MANIFEST
    )
    file_service.opened_files_by_name["/data/assembly/10090/manifest.json"] = StringIO(
        MANIFEST
    )
    service = _get_assembly_service(Session, file_service)
    spy = mocker.spy(service, "_read_manifest")
    catalog = service.get_assemblies()
    assert len(catalog) == 3
    assert spy.call_count == 2


@pytest.mark.parametrize(
    "call",
    [
        lambda service: service.get_chroms(9606),
        lambda service: service._read_manifest(9606),
        lambda service: service._get_installed_release(9606),
        lambda service: service.get_coord_system_versions(9606),
        lambda service: service.migrate_manifest(9606, "110", "jul2023"),
    ],
)
def test_assembly_file_without_current_assembly(call, Session, file_service, setup):
    # file service resolves paths; a NoResultFound from a query
    # would otherwise escape every one of these
    file_service.taxa_without_current_assembly = {9606}
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(AssemblyNotFoundError) as exc:
        call(service)
    assert str(exc.value) == "No current assembly for taxon '9606'."


def test_get_assemblies_without_current_assembly(Session, file_service, setup):
    # one organism without a current assembly must not fail the
    # whole catalog, cf. GET /catalogs/assemblies
    file_service.taxa_without_current_assembly = {9606}
    file_service.opened_files_by_name["/data/assembly/10090/manifest.json"] = StringIO(
        MANIFEST
    )
    service = _get_assembly_service(Session, file_service)
    assert [
        (row["name"], row["source"] is None) for row in service.get_assemblies()
    ] == [
        ("GRCh37", True),
        ("GRCh38", True),
        ("GRCm38", False),
    ]


# set-up of a new taxon


def test_validate_release(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service, release={"releases": [110]})
    assert service.validate_release("110", "jul2023") == {"releases": [110]}


def test_validate_release_not_served(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service, release={"releases": [116]})
    with pytest.raises(AssemblyVersionError) as exc:
        service.validate_release("110", "jul2023")
    assert str(exc.value) == (
        "Ensembl archive 'jul2023' serves release(s) [116], but release "
        "'110' was requested."
    )


def test_get_default_coord_system_version(Session, file_service, setup):  # noqa
    # the provider's, not the installed one
    service = _get_assembly_service(Session, file_service, gene_build=GENE_BUILD)
    assert service.get_default_coord_system_version(9606, "jul2023") == "GRCh38"


def test_get_default_coord_system_version_no_such_taxon(
    Session, file_service, setup
):  # noqa
    service = _get_assembly_service(Session, file_service, gene_build=GENE_BUILD)
    with pytest.raises(NoResultFound):
        service.get_default_coord_system_version(1, "jul2023")


def test_add_current_records(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    session = service._session
    session.delete(session.get(CurrentAssembly, 10090))
    session.commit()
    assembly, created = service.add_current_records(10090, "GRCm39", alt_name="mm39")
    assert assembly.name == "GRCm39"
    assert assembly.alt_name == "mm39"
    assert service.get_current(10090).id == assembly.id
    assert created == [assembly, session.get(CurrentAssembly, 10090)]


def test_add_current_records_existing_assembly(Session, file_service, setup):  # noqa
    # e.g. an assembly kept to lift over from: only the pointer is new
    service = _get_assembly_service(Session, file_service)
    session = service._session
    session.delete(session.get(CurrentAssembly, 9606))
    session.commit()
    assembly, created = service.add_current_records(9606, "GRCh37")
    assert assembly.id == 3
    assert created == [session.get(CurrentAssembly, 9606)]


def test_add_current_records_already_current(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    with pytest.raises(AssemblyVersionError) as exc:
        service.add_current_records(9606, "GRCh39")
    assert str(exc.value) == "Taxon '9606' already has a current assembly."


def test_discard_current_records(Session, file_service, setup):  # noqa
    service = _get_assembly_service(Session, file_service)
    session = service._session
    session.delete(session.get(CurrentAssembly, 10090))
    session.commit()
    _, created = service.add_current_records(10090, "GRCm39")
    service.discard_current_records(created)
    with Session() as session:
        assert session.get(CurrentAssembly, 10090) is None
        assert session.query(Assembly).filter_by(name="GRCm39").count() == 0
        assert session.query(Assembly).count() == 3

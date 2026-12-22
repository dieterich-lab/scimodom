from io import StringIO
from pathlib import Path
from collections.abc import Iterable, Sequence
from typing import Any, ClassVar
from csv import DictReader

import pytest
from sqlalchemy.exc import NoResultFound
from flask import Flask

from scimodom.api.modification import (
    SearchParams,
    PageParams,
    modification_api,
    IntersectResponse,
)
from scimodom.database.models import Assembly
from scimodom.services.file import CacheNotAvailableException
from scimodom.services.modification import MultiSortError
from scimodom.utils.specs.enums import IndexCacheType
from scimodom.utils.dtos.bedtools import Bed6Record
from scimodom.utils.specs.enums import (
    Strand,
    TargetsFileType,
    AnnotationSource,
    AssemblyFileType,
)


@pytest.fixture
def test_client():
    app = Flask(__name__)
    app.register_blueprint(modification_api, url_prefix="")
    yield app.test_client()


@pytest.fixture
def mock_services(mocker):
    mocker.patch(
        "scimodom.api.modification.get_file_service",
        return_value=MockFileService(),
    )
    mocker.patch(
        "scimodom.api.modification.get_bedtools_service",
        return_value=MockBedtoolsService(),
    )
    mocker.patch(
        "scimodom.api.helpers.validation.get_utilities_service",
        return_value=MockUtilitiesService(),
    )
    mocker.patch(
        "scimodom.api.helpers.validation.get_selection_service",
        return_value=MockSelectionService(),
    )
    mocker.patch(
        "scimodom.api.helpers.validation.get_assembly_service",
        return_value=MockAssemblyService(),
    )
    mocker.patch(
        "scimodom.api.helpers.validation.get_annotation_service",
        return_value=MockAnnotationService(),
    )
    mocker.patch(
        "scimodom.api.modification.get_modification_service",
        return_value=MockModificationService(),
    )


class MockAnnotationService:
    VALID_RNA_TYPES: ClassVar = ["WTS"]

    @staticmethod
    def get_features_by_rna_type(rna_type: str):
        if rna_type not in MockAnnotationService.VALID_RNA_TYPES:
            raise NotImplementedError
        return ["CDS", "exon", "intron"]


class MockAssemblyService:
    ASSEMBLIES: ClassVar = [
        Assembly(id=1, name="GRCh38", taxa_id=9606),
        Assembly(id=2, name="GRCm39", taxa_id=10090),
        Assembly(id=4, name="BDGP6.46", taxa_id=7227),
    ]

    @staticmethod
    def get_by_name(assembly_name: str) -> Assembly:
        try:
            return next(
                a for a in MockAssemblyService.ASSEMBLIES if a.name == assembly_name
            )
        except StopIteration:
            raise NoResultFound()

    @staticmethod
    def get_chroms(assembly: Assembly) -> list[dict[str, str | int]]:
        return [
            {"chrom": "1", "size": 248956422},
            {"chrom": "17", "size": 83257441},
        ]


class MockSelectionService:
    @staticmethod
    def get_selections():
        return [
            {
                "cls": "NGS 2nd generation",
                "cto": "HeLa",
                "domain": "Eukarya",
                "kingdom": "Animalia",
                "meth": "Chemical-assisted sequencing",
                "modification_id": 2,
                "modomics_short_name": "m6A",
                "organism_id": 3,
                "rna_type": "WTS",
                "rna_type_name": "whole transcriptome",
                "selection_id": 3,
                "assembly_id": 1,
                "assembly_name": "GRCh38",
                "taxa_id": 9606,
                "taxa_name": "Homo sapiens",
                "taxa_short_name": "H. sapiens",
                "tech": "MePMe-seq",
                "technology_id": 2,
            },
            {
                "cls": "NGS 2nd generation",
                "cto": "HeLa",
                "domain": "Eukarya",
                "kingdom": "Animalia",
                "meth": "Enzyme/protein-assisted sequencing",
                "modification_id": 2,
                "modomics_short_name": "m6A",
                "organism_id": 3,
                "rna_type": "WTS",
                "rna_type_name": "whole transcriptome",
                "selection_id": 29,
                "assembly_id": 1,
                "assembly_name": "GRCh38",
                "taxa_id": 9606,
                "taxa_name": "Homo sapiens",
                "taxa_short_name": "H. sapiens",
                "tech": "eTAM-seq",
                "technology_id": 7,
            },
        ]


class MockUtilitiesService:
    @staticmethod
    def get_taxa() -> list[dict[str, Any]]:
        return [
            {
                "taxa_id": 9606,
                "taxa_name": "Homo sapiens",
                "taxa_short_name": "H. sapiens",
                "domain": "Eukarya",
                "kingdom": "Animalia",
                "phylum": "Chordata",
            },
            {
                "taxa_id": 10090,
                "taxa_name": "Mus musculus",
                "taxa_short_name": "M. musculus",
                "domain": "Eukarya",
                "kingdom": "Animalia",
                "phylum": "Chordata",
            },
            {
                "taxa_id": 7227,
                "taxa_name": "Drosophila melanogaster",
                "taxa_short_name": "D. melanogaster",
                "domain": "Eukarya",
                "kingdom": "Animalia",
                "phylum": "Arthropoda",
            },
        ]

    @staticmethod
    def get_rna_types() -> list[dict[str, Any]]:
        return [
            {"id": "WTS", "label": "whole transcriptome"},
            {"id": "WTS2", "label": "whole transcriptome2"},
        ]

    @staticmethod
    def get_biotypes():
        return {"biotypes": ["Protein coding", "lncRNA"]}


class MockFileService:
    VALID_TAXA: ClassVar = [9606, 10090]
    FILE_CONTENT: ClassVar = {
        TargetsFileType.MIRNA: "1\t3284722\t3284729\tTargetScan:Target:miR\t75\t+",
        TargetsFileType.RBP: "1\t2403126\t2403133\toRNAment:Target:1:Motif\t750\t+",
    }

    @staticmethod
    def open_file_for_reading(path):  # pylint: disable=unused-argument
        return StringIO("")

    @staticmethod
    def open_annotation_targets_file(
        taxa_id: int, assembly_name: str, target_type: TargetsFileType, chrom: str
    ):
        if taxa_id in MockFileService.VALID_TAXA and isinstance(
            target_type, TargetsFileType
        ):
            return StringIO(MockFileService.FILE_CONTENT[target_type])
        else:
            raise FileNotFoundError

    @staticmethod
    def get_assembly_file_path(
        taxa_id: int,
        file_type: AssemblyFileType,
        assembly_name: str,
        *,
        chrom: str | None = None,
    ) -> Path:
        return Path("path")

    @staticmethod
    def read_sequence_context(
        fasta_file: str,
    ) -> str:  # pylint: disable=unused-argument
        return "ACGTAACCGCC"


class MockBedtoolsService:
    RECORDS: ClassVar = [
        Bed6Record(
            chrom="1",
            start=3284722,
            end=3284729,
            name="TargetScan:Target:miR",
            score=75,
            strand=Strand.FORWARD,
        ),
        Bed6Record(
            chrom="1",
            start=2403126,
            end=2403133,
            name="oRNAment:Target:1:Motif",
            score=750,
            strand=Strand.FORWARD,
        ),
    ]

    @staticmethod
    def create_temp_file_from_records(
        records: Iterable[Sequence[Any]],
        sort: bool = True,  # pylint: disable=unused-argument
    ) -> str:
        MockBedtoolsService.INTERSECTION_RECORDS = []
        return "/tmp/pybedtools.tmp"

    @staticmethod
    def intersect_bed6_records(
        a_records: Iterable[Bed6Record],  # pylint: disable=unused-argument
        b_stream: StringIO,
        is_strand: bool,  # pylint: disable=unused-argument
        is_sorted: bool = True,  # pylint: disable=unused-argument
    ) -> Iterable[Bed6Record]:
        line = b_stream.getvalue()
        if "TargetScan" in line:
            MockBedtoolsService.INTERSECTION_RECORDS = [MockBedtoolsService.RECORDS[0]]
        else:
            MockBedtoolsService.INTERSECTION_RECORDS = [MockBedtoolsService.RECORDS[1]]
        return MockBedtoolsService.INTERSECTION_RECORDS

    @staticmethod
    def getfasta(
        records: Iterable[Bed6Record],
        fasta_file: Path,
        is_strand: bool,  # pylint: disable=unused-argument
    ) -> str:
        return "fasta_file"


class MockModificationService:
    RECORDS: ClassVar = [
        {
            "data_id": 1,
            "chrom": "17",
            "start": 100001,
            "end": 100002,
            "name": "m6A",
            "score": 1000,
            "strand": Strand.FORWARD,
            "coverage": 43,
            "frequency": 100,
            "dataset_id": "dataset00001",
            "feature": None,
            "gene_id": None,
            "gene_name": None,
            "gene_biotype": None,
            "tech": "Technology 1",
            "taxa_id": 9606,
            "assembly_name": "GRCh38",
            "cto": "Cell type 1",
            "reference_id": 96,
        },
        {
            "data_id": 4,
            "chrom": "1",
            "start": 20652450,
            "end": 20652451,
            "name": "m6A",
            "score": 0,
            "strand": Strand.REVERSE,
            "coverage": 378,
            "frequency": 9,
            "dataset_id": "dataset00003",
            "feature": "CDS",
            "gene_id": "ENSG1",
            "gene_name": "GENE1",
            "gene_biotype": "protein_coding",
            "tech": "Technology 2",
            "taxa_id": 9606,
            "assembly_name": "GRCh38",
            "cto": "Cell type 1",
            "reference_id": 96,
        },
    ]
    SITEWISE_RECORDS: ClassVar = [
        {
            "chrom": "1",
            "coverage": 53,
            "cto": "HeLa",
            "dataset_id": "bLzgK48AVvYg",
            "end": 944240,
            "frequency": 16,
            "modification_id": 5,
            "name": "Am",
            "reference_id": 127,
            "rna_type": "WTS",
            "score": 0,
            "short_name": "H. sapiens",
            "start": 944239,
            "strand": Strand.REVERSE,
            "tech": "NanoNm",
        },
        {
            "chrom": "1",
            "coverage": 20,
            "cto": "C4-2",
            "dataset_id": "Qjh5Y6qXGAFD",
            "end": 944240,
            "frequency": 30,
            "modification_id": 5,
            "name": "Am",
            "reference_id": 127,
            "rna_type": "WTS",
            "score": 0,
            "short_name": "H. sapiens",
            "start": 944239,
            "strand": Strand.REVERSE,
            "tech": "NanoNm",
        },
    ]

    @staticmethod
    def get_modification_records_count(
        taxa_id: int | None = None, assembly_id: int | None = None
    ) -> int:
        return {
            (None, None): 3,
            (9606, None): 2,
            (10090, None): 1,
            (None, 1): 2,
            (9606, 1): 2,
            (10090, 1): 0,
        }[taxa_id, assembly_id]

    @staticmethod
    def get_modification_sites_count(
        taxa_id: int | None = None, assembly_id: int | None = None
    ) -> int:
        return {
            (None, None): 2,
            (9606, None): 1,
            (10090, None): 1,
            (None, 1): 1,
            (9606, 1): 1,
            (10090, 1): 0,
        }[taxa_id, assembly_id]

    @staticmethod
    def get_modification_records_by_selection(
        annotation_source: AnnotationSource,
        assembly_id: int,
        modification_id: int,
        organism_id: int,
        technology_ids: list[int],
        search_params: SearchParams,
        page_params: PageParams,
    ) -> dict[str, Any]:
        return {
            "total": 1,
            "records": [MockModificationService.RECORDS[0].copy()],
        }

    @staticmethod
    def get_modification_records_by_gene(
        annotation_source: AnnotationSource,
        assembly_id: int,
        search_params: SearchParams,
        page_params: PageParams,
    ) -> dict[str, Any]:
        return {
            "total": 1,
            "records": [MockModificationService.RECORDS[1].copy()],
        }

    @staticmethod
    def get_modification_site(
        assembly_id: int,
        chrom: str,
        start: int,
        end: int,
        strand: Strand,
    ) -> dict[str, list[str, Any]]:
        return {"records": MockModificationService.SITEWISE_RECORDS.copy()}


# tests


@pytest.mark.parametrize(
    "kind,query,count",
    [
        ("records", "", 3),
        ("records", "?taxaId=9606", 2),
        ("records", "?taxaId=10090", 1),
        ("sites", "", 2),
        ("sites", "?taxaId=9606", 1),
        ("sites", "?taxaId=10090", 1),
        ("records", "?assembly=GRCh38", 2),
        ("records", "?taxaId=9606&assembly=GRCh38", 2),
        ("records", "?taxaId=10090&assembly=GRCh38", 0),
        ("sites", "?assembly=GRCh38", 1),
        ("sites", "?taxaId=9606&assembly=GRCh38", 1),
        ("sites", "?taxaId=10090&assembly=GRCh38", 0),
    ],
)
def test_get_modification_count(test_client, mock_services, kind, query, count):
    result = test_client.get(f"/{kind}/count{query}")
    assert result.status_code == 200
    assert result.json["count"] == count


@pytest.mark.parametrize("kind", ["records", "sites"])
@pytest.mark.parametrize(
    "query,http_status",
    [
        ("?taxaId=abc", 400),
        ("?taxaId=1", 404),
        ("?assembly=hg38", 404),
        ("?assembly=grch38", 404),
    ],
)
def test_get_modification_count_invalid_filter(
    test_client, mock_services, kind, query, http_status
):
    result = test_client.get(f"/{kind}/count{query}")
    assert result.status_code == http_status


@pytest.mark.parametrize("kind", ["records", "sites"])
def test_get_modification_count_not_available(test_client, mock_services, mocker, kind):
    service = mocker.Mock()
    getattr(
        service, f"get_modification_{kind}_count"
    ).side_effect = CacheNotAvailableException(IndexCacheType.AGGREGATES)
    mocker.patch(
        "scimodom.api.modification.get_modification_service", return_value=service
    )
    external_service = mocker.Mock()
    mocker.patch(
        "scimodom.api.helpers.errors.get_external_service",
        return_value=external_service,
    )
    result = test_client.get(f"/{kind}/count")
    assert result.status_code == 503
    assert result.headers["Retry-After"] == "30"
    assert "try again" in result.json["user_message"]
    # only the cache that is missing is generated, in the background
    external_service.trigger_cache_update.assert_called_once_with(
        IndexCacheType.AGGREGATES
    )


def test_get_modification_count_not_available_trigger_fails(
    test_client, mock_services, mocker
):
    service = mocker.Mock()
    service.get_modification_sites_count.side_effect = CacheNotAvailableException(
        IndexCacheType.AGGREGATES
    )
    mocker.patch(
        "scimodom.api.modification.get_modification_service", return_value=service
    )
    external_service = mocker.Mock()
    external_service.trigger_cache_update.side_effect = OSError
    mocker.patch(
        "scimodom.api.helpers.errors.get_external_service",
        return_value=external_service,
    )
    result = test_client.get("/sites/count")
    assert result.status_code == 503


@pytest.mark.parametrize(
    "url,http_status,message",
    [
        (
            "/records?modification=2&organism=3&technology=2&rnaType=WTS&assembly=GRCh38",
            200,
            None,
        ),
        (
            "records?modification=2&organism=3&technology=2&rnaType=WTS&assembly=GRCh38&chrom=1&chromStart=2",
            200,
            None,
        ),
        (
            "/records?modification=2&organism=3&technology=2&rnaType=WTS&assembly=GRCh38&geneName=GENE&chrom=ANY",
            400,
            "Too many parameters: use 'geneName' xor 'chrom'",
        ),
        (
            "/records?modification=2&organism=3&technology=2&rnaType=WTS&assembly=GRCh38&geneName=GENE&chromStart=1",
            400,
            "Unused parameters: 'chromStart' and 'chromEnd' require 'chrom'",
        ),
        (
            "/records?modification=2&organism=3&technology=2&rnaType=WTS&assembly=GRCh38&chrom=ANY&chromEnd=1",
            400,
            "Unused parameter: 'chromEnd' requires 'chromStart'",
        ),
        (
            "/records?by=gene&rnaType=WTS&assembly=GRCh38&geneName=ANY",
            200,
            None,
        ),
        (
            "/records?by=gene&rnaType=WTS&assembly=GRCh38&chrom=1&chromStart=2",
            400,
            "Missing required parameter: 'chromEnd'",
        ),
        (
            "/records?by=gene&rnaType=WTS&assembly=GRCh38",
            400,
            "Missing required parameter: 'geneName' xor 'chrom'",
        ),
        (
            "/records?modification=2&organism=3&technology=2&rnaType=WTS2&assembly=GRCh38",
            501,
            "rnaType 'WTS2' not implemented",
        ),
    ],
)
def test_get_modification_records(
    test_client, mock_services, url, http_status, message
):
    result = test_client.get(url)
    assert result.status_code == http_status
    if message is not None:
        assert result.json["message"] == message


def test_page_limit(test_client, mock_services):
    result = test_client.get(
        "/records?by=gene&rnaType=WTS&assembly=GRCh38&geneName=ANY&limit=0"
    )
    assert result.status_code == 400
    assert result.json["message"] == "Parameter 'limit' must be a positive integer"


@pytest.mark.parametrize(
    "url,func",
    [
        (
            "/records?modification=2&organism=3&technology=2&rnaType=WTS&assembly=GRCh38",
            "get_modification_records_by_selection",
        ),
        (
            "/records?by=gene&rnaType=WTS&assembly=GRCh38&chrom=1&chromStart=1&chromEnd=10000",
            "get_modification_records_by_gene",
        ),
    ],
)
def test_multisort_fail(test_client, mock_services, mocker, url, func):
    mocker.patch.object(
        MockModificationService,
        func,
        side_effect=MultiSortError("mock exception"),
    )

    response = test_client.get(url)
    assert response.status_code == 400
    assert response.json == {"message": "mock exception"}


@pytest.mark.freeze_time("2026-08-24 20:00:00")
def test_get_modification_records_as_csv(test_client, mock_services):
    url = "/records?format=csv&modification=2&organism=3&technology=2&rnaType=WTS&assembly=GRCh38"
    response = test_client.get(url)
    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    assert response.headers["Content-Disposition"] == (
        'attachment; filename="scimodom_search_2026-08-24T200000.csv"'
    )
    reader = DictReader(StringIO(response.text))
    assert list(reader) == [
        {
            "chrom": "17",
            "chromStart": "100001",
            "chromEnd": "100002",
            "name": "m6A",
            "score": "1000",
            "strand": "+",
            "coverage": "43",
            "frequency": "100",
            "EUFID": "dataset00001",
            "Technology": "Technology 1",
            "Organism": "9606",
            "Assembly": "GRCh38",
            "Cell/Tissue": "Cell type 1",
            "Feature": "",
            "Gene": "",
            "Biotype": "",
        }
    ]


def test_get_modification_sites(test_client, mock_services):
    url = "/sites?chrom=1&chromStart=944239&chromEnd=944240&strand=-&assembly=GRCh38"
    response = test_client.get(url)
    expected_records = [
        {**r, "strand": r["strand"].value}
        for r in MockModificationService.SITEWISE_RECORDS
    ]
    assert response.status_code == 200
    assert response.json["records"] == expected_records


@pytest.mark.parametrize(
    "strand,expected",
    [
        ("&strand=-", Strand.REVERSE),
        ("&strand=%2B", Strand.FORWARD),
        ("&strand=.", Strand.UNDEFINED),
    ],
)
def test_get_modification_sites_by_assembly_and_strand(
    test_client, mock_services, mocker, strand, expected
):
    spy = mocker.spy(MockModificationService, "get_modification_site")
    url = f"/sites?chrom=1&chromStart=944239&chromEnd=944240&assembly=GRCm39{strand}"
    response = test_client.get(url)
    assert response.status_code == 200
    spy.assert_called_once_with(2, "1", 944239, 944240, expected)


@pytest.mark.parametrize(
    "url",
    [
        "/sites?chrom=1&chromStart=944239&chromEnd=944240&assembly=GRCh38",
        "/sites/context?window=1&chrom=1&chromStart=944239&chromEnd=944240&assembly=GRCh38",
        "/sites/targets?target=MIRNA&assembly=GRCh38&chrom=1&chromStart=3284723&chromEnd=3284724",
    ],
)
def test_get_modification_sites_missing_strand(test_client, mock_services, url):
    response = test_client.get(url)
    assert response.status_code == 400
    assert response.json["message"] == "Missing required parameter: 'strand'"


def test_get_modification_sites_bad_strand(test_client, mock_services):
    url = "/sites?chrom=1&chromStart=944239&chromEnd=944240&assembly=GRCh38&strand=x"
    response = test_client.get(url)
    assert response.status_code == 400


def test_get_modification_context(test_client, mock_services):
    response = test_client.get(
        "/sites/context?window=1&chrom=1&chromEnd=944240&chromStart=944239&strand=-&assembly=GRCh38"
    )
    assert response.status_code == 200
    assert response.json == {"context": "ACGTAACCGCC"}


def test_get_modification_context_file_not_found(
    test_client, mock_services, mocker, caplog
):
    mocker.patch.object(
        MockBedtoolsService,
        "getfasta",
        side_effect=FileNotFoundError,
    )

    response = test_client.get(
        "/sites/context?window=5&chrom=1&chromEnd=944240&chromStart=944239&strand=-&assembly=GRCh38"
    )
    assert response.status_code == 200
    assert response.json == {"context": ""}
    assert caplog.messages == [
        "Not implemented for assembly 'GRCh38': returning empty context!"
    ]


@pytest.mark.parametrize(
    "url",
    [
        "/sites/targets?target=MIRNA&assembly=GRCh38&chrom=1&chromStart=3284723&chromEnd=3284724&strand=%2B",
        "sites/targets?target=RBP&assembly=GRCh38&chrom=1&chromStart=2403131&chromEnd=2403132&strand=%2B",
    ],
)
def test_get_modification_targets(test_client, mock_services, url):
    result = test_client.get(url)
    assert result.status == "200 OK"
    assert (
        IntersectResponse.model_validate_json(result.text).records
        == MockBedtoolsService.INTERSECTION_RECORDS
    )


def test_get_modification_targets_empty(test_client, mock_services, caplog):
    url = "/sites/targets?target=MIRNA&assembly=BDGP6.46&chrom=1&chromStart=3284723&chromEnd=3284724&strand=%2B"
    result = test_client.get(url)
    assert result.status == "200 OK"
    assert (
        IntersectResponse.model_validate_json(result.text).records
        == MockBedtoolsService.INTERSECTION_RECORDS
    )
    assert caplog.record_tuples == [
        (
            "scimodom.api.modification",
            30,
            "Not implemented for assembly 'BDGP6.46': returning empty response!",
        )
    ]


@pytest.mark.parametrize(
    "url,status,message",
    [
        (
            "/sites?chrom=1&chromStart=944239&chromEnd=944240&strand=-",
            400,
            "Missing required parameter: 'assembly'",
        ),
        (
            "/sites?chrom=1&chromStart=944239&chromEnd=944240&strand=-"
            "&assembly=grch38",
            404,
            "assembly 'grch38' not found",
        ),
        (
            "/records?by=gene&rnaType=WTS&assembly=hg38&geneName=ANY",
            404,
            "assembly 'hg38' not found",
        ),
    ],
)
def test_assembly_is_required_and_checked(
    test_client, mock_services, url, status, message
):
    response = test_client.get(url)
    assert response.status_code == status
    assert response.json["message"] == message


def test_get_modification_records_selection_not_on_assembly(test_client, mock_services):
    # the selection exists, but not with records on that assembly
    mock = MockAssemblyService.ASSEMBLIES
    mock.append(Assembly(id=3, name="GRCh37", taxa_id=9606))
    try:
        response = test_client.get(
            "/records?modification=2&organism=3&technology=2&rnaType=WTS"
            "&assembly=GRCh37"
        )
    finally:
        mock.pop()
    assert response.status_code == 404
    assert response.json["message"] == (
        "(modification, organism, technology, assembly) '(2, 3, 2, 3)' not found."
    )

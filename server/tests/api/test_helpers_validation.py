import pytest
from flask import Flask
from sqlalchemy.exc import NoResultFound

from scimodom.database.models import Assembly

from scimodom.services.user import NoSuchUser
from scimodom.api.helpers import (
    get_valid_assembly,
    get_optional_valid_assembly,
    ClientResponseException,
    ValidCoords,
    get_valid_rna_type,
    parse_valid_rna_type,
    get_optional_valid_taxa_id,
    parse_valid_taxa_id,
    get_optional_valid_biotypes,
    get_optional_valid_features,
    get_valid_selections,
    get_valid_coords,
    get_optional_valid_coords,
    get_valid_strand,
    expand_coords_context,
    parse_valid_dataset,
    parse_valid_project,
    parse_valid_bam,
    # get_optional_valid_dataset_id_list, # test_comparison_api
    # get_optional_valid_tmp_file_id, # test_comparison_api
    validate_project_write_permission,
    validate_dataset_write_permission,
)
from scimodom.utils.specs.enums import Strand


@pytest.fixture
def app():
    return Flask(__name__)


@pytest.fixture
def mock_user_services(mocker):
    user = mocker.Mock()
    mocker.patch(
        "scimodom.api.helpers.validation.get_jwt_identity",
        return_value="user@example.com",
    )
    mock_user_service = mocker.Mock()
    mock_user_service.get_user_by_email.return_value = user
    mocker.patch(
        "scimodom.api.helpers.validation.get_user_service",
        return_value=mock_user_service,
    )
    mock_permission_service = mocker.Mock()
    mock_permission_service.may_change_project.return_value = True
    mock_permission_service.may_change_dataset.return_value = False
    mocker.patch(
        "scimodom.api.helpers.validation.get_permission_service",
        return_value=mock_permission_service,
    )
    yield user, mock_user_service, mock_permission_service


class MockAnnotationService:
    # TODO MS14
    # defined independently from scalars(select(RNAType)).all()
    # see utilities_service
    VALID_RNA_TYPES = ["Type2"]

    @staticmethod
    def get_features_by_rna_type(rna_type: str):
        if rna_type not in MockAnnotationService.VALID_RNA_TYPES:
            raise NotImplementedError
        return ["exon", "intron"]


GRCH38 = Assembly(id=1, name="GRCh38", taxa_id=9606)


class MockAssemblyService:
    VALID_TAXA = [9606]

    @staticmethod
    def get_chroms(assembly: Assembly) -> list[dict[str, str | int]]:
        if assembly.taxa_id in MockAssemblyService.VALID_TAXA:
            return [
                {"chrom": "1", "size": 248956422},
                {"chrom": "17", "size": 83257441},
            ]


class MockDatasetService:
    @staticmethod
    def get_by_id(dataset_id):
        if dataset_id != "ABCDEFGHIJKL":
            raise NoResultFound


class MockProjectService:
    @staticmethod
    def get_by_id(project_id):
        if project_id != "12345678":
            raise NoResultFound


class MockFileService:
    @staticmethod
    def get_bam_file(dataset, name):
        raise NoResultFound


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
    def get_rna_types():
        return [
            {"id": "Type1", "name": "Description"},
            {"id": "Type2", "name": "Description2"},
        ]

    @staticmethod
    def get_taxa():
        return [
            {
                "taxa_id": 9606,
                "taxa_name": "Homo sapiens",
                "taxa_short_name": "H. sapiens",
                "domain": "Eukarya",
                "kingdom": "Animalia",
                "phylum": "Chordata",
            }
        ]

    @staticmethod
    def get_biotypes():
        return {"biotypes": ["biotype1", "biotype2"]}


# tests: validation helpers (only domain validation)


def test_get_valid_rna_type_fail(app, mocker):
    mocker.patch(
        "scimodom.api.helpers.validation.get_utilities_service",
        return_value=MockUtilitiesService(),
    )
    with app.test_request_context("/?rnaType=type1", method="GET"):
        with pytest.raises(ClientResponseException) as exc:
            get_valid_rna_type()
    returned_message, returned_status = exc.value.response_tuple
    assert returned_status == 404
    assert returned_message["message"] == "rnaType 'type1' not found"
    assert (
        returned_message["user_message"]
        == "Use GET /catalogs/rna-types for valid RNA types"
    )


def test_parse_valid_rna_type(mocker):
    mocker.patch(
        "scimodom.api.helpers.validation.get_utilities_service",
        return_value=MockUtilitiesService(),
    )
    assert parse_valid_rna_type("Type1") == "Type1"


def test_get_optional_valid_taxa_id_fail(app, mocker):
    mocker.patch(
        "scimodom.api.helpers.validation.get_utilities_service",
        return_value=MockUtilitiesService(),
    )
    with app.test_request_context("/?taxaId=10090", method="GET"):
        with pytest.raises(ClientResponseException) as exc:
            get_optional_valid_taxa_id()
    returned_message, returned_status = exc.value.response_tuple
    assert returned_status == 404
    assert returned_message["message"] == "taxaId '10090' not found"
    assert returned_message["user_message"] == "Use GET /catalogs/taxa for valid taxa"


def test_parse_valid_taxa_id(mocker):
    mocker.patch(
        "scimodom.api.helpers.validation.get_utilities_service",
        return_value=MockUtilitiesService(),
    )
    assert parse_valid_taxa_id("9606") == 9606


def test_get_optional_valid_biotypes_fail(app, mocker):
    mocker.patch(
        "scimodom.api.helpers.validation.get_utilities_service",
        return_value=MockUtilitiesService(),
    )
    with app.test_request_context("/?rnaType=Type1&biotypes=biotype3", method="GET"):
        with pytest.raises(ClientResponseException) as exc:
            get_optional_valid_biotypes()
    returned_message, returned_status = exc.value.response_tuple
    assert returned_status == 404
    assert returned_message["message"] == "biotypes 'biotype3' not found"
    assert (
        returned_message["user_message"]
        == "Use GET /catalogs/rna-types/<rnaType>/biotypes for valid biotypes"
    )


@pytest.mark.parametrize(
    "rna_type,http_status,message,user_message",
    [
        ("Type1", 501, "rnaType 'Type1' not implemented", None),
        (
            "Type2",
            404,
            "features 'utr' not found",
            "Use GET /catalogs/rna-types/<rnaType>/features for valid features",
        ),
    ],
)
def test_get_optional_valid_features_fail(
    app, mocker, rna_type, http_status, message, user_message
):
    mocker.patch(
        "scimodom.api.helpers.validation.get_utilities_service",
        return_value=MockUtilitiesService(),
    )
    mocker.patch(
        "scimodom.api.helpers.validation.get_annotation_service",
        return_value=MockAnnotationService(),
    )
    with app.test_request_context(f"/?rnaType={rna_type}&features=utr", method="GET"):
        with pytest.raises(ClientResponseException) as exc:
            get_optional_valid_features()
    returned_message, returned_status = exc.value.response_tuple
    assert returned_status == http_status
    assert returned_message["message"] == message
    if user_message is not None:
        assert returned_message["user_message"] == user_message


@pytest.mark.parametrize(
    "part,http_status,message,user_message",
    [
        ("", 400, "Missing required parameter: 'technology'", None),
        (
            "&technology=1&technology=2",
            404,
            (
                "(modification, organism, technology, assembly) '(2, 3, 1, 1)' not found."
            ),
            (
                "Use GET /catalogs/selections for valid combinations of "
                "modification, organism, technology, and assembly identifiers"
            ),
        ),
    ],
)
def test_get_valid_selections_fail(
    app, mocker, part, http_status, message, user_message
):
    mocker.patch(
        "scimodom.api.helpers.validation.get_selection_service",
        return_value=MockSelectionService(),
    )
    with app.test_request_context(f"/?modification=2&organism=3{part}", method="GET"):
        with pytest.raises(ClientResponseException) as exc:
            get_valid_selections(GRCH38)
    returned_message, returned_status = exc.value.response_tuple
    assert returned_status == http_status
    assert returned_message["message"] == message
    if user_message is not None:
        assert returned_message["user_message"] == user_message


def test_get_valid_coords(app, mocker):
    mocker.patch(
        "scimodom.api.helpers.validation.get_assembly_service",
        return_value=MockAssemblyService(),
    )
    with app.test_request_context("/?chrom=1&chromStart=10&chromEnd=20"):
        assert get_valid_coords(GRCH38) == ValidCoords(
            chrom="1",
            start=10,
            end=20,
            chrom_size=248956422,
        )


@pytest.mark.parametrize(
    "url,http_status,message",
    [
        (
            "/?chrom=2&chromStart=1&chromEnd=2",
            404,
            "chrom '2' for assembly 'GRCh38' not found",
        ),
        (
            "/?chrom=1&chromStart=248956422&chromEnd=248956422",
            400,
            "Parameter 'chromEnd' must be greater than 'chromStart' "
            "(chromStart is: 248956422, got '248956422')",
        ),
        (
            "/?chrom=1&chromStart=1&chromEnd=248956423",
            400,
            "Parameter 'chromEnd' is greater than chrom size "
            "(max. allowed: 248956422, got '248956423')",
        ),
    ],
)
def test_get_valid_coords_validation_fail(app, mocker, url, http_status, message):
    mocker.patch(
        "scimodom.api.helpers.validation.get_assembly_service",
        return_value=MockAssemblyService(),
    )
    with pytest.raises(ClientResponseException) as exc:
        with app.test_request_context(url):
            get_valid_coords(GRCH38)
    returned_message, returned_status = exc.value.response_tuple
    assert returned_status == http_status
    assert returned_message["message"] == message


def test_get_optional_valid_coords_empty(app, mocker):
    assembly_service = mocker.patch(
        "scimodom.api.helpers.validation.get_assembly_service",
        return_value=MockAssemblyService(),
    )
    with app.test_request_context("/"):
        coords = get_optional_valid_coords(GRCH38, None)
    assert (coords.chrom, coords.start, coords.end, coords.chrom_size) == (
        None,
        None,
        None,
        None,
    )
    assembly_service.get_chroms.assert_not_called()


def test_get_optional_valid_coords(app, mocker):
    mocker.patch(
        "scimodom.api.helpers.validation.get_assembly_service",
        return_value=MockAssemblyService(),
    )
    with app.test_request_context("/?chromStart=10"):
        coords = get_optional_valid_coords(GRCH38, "1")
    assert (coords.chrom, coords.start, coords.end, coords.chrom_size) == (
        "1",
        10,
        None,
        248956422,
    )


@pytest.mark.parametrize(
    "chrom,bounded,url,expected_message",
    [
        (
            None,
            False,
            "/?chromStart=1",
            "Unused parameters: 'chromStart' and 'chromEnd' require 'chrom'",
        ),
        (
            "1",
            False,
            "/?chrom=1&chromEnd=2",
            "Unused parameter: 'chromEnd' requires 'chromStart'",
        ),
        ("1", True, "/?chrom=1", "Missing required parameter: 'chromStart'"),
        ("1", True, "/?chrom=1&chromStart=1", "Missing required parameter: 'chromEnd'"),
    ],
)
def test_get_optional_valid_coords_fail(
    app, chrom, bounded, url, expected_message, mocker
):
    mocker.patch(
        "scimodom.api.helpers.validation.get_assembly_service",
        return_value=MockAssemblyService(),
    )
    with pytest.raises(ClientResponseException) as exc:
        with app.test_request_context(url):
            get_optional_valid_coords(GRCH38, chrom, is_bounded=bounded)
    returned_message, returned_status = exc.value.response_tuple
    assert returned_message["message"] == expected_message
    assert returned_status == 400


@pytest.mark.parametrize("strand", ["%2B", "-", "."])
def test_get_valid_strand(app, strand):
    with app.test_request_context(f"/?strand={strand}"):
        assert get_valid_strand() == Strand(strand.replace("%2B", "+"))


def test_get_valid_strand_missing(app):
    with app.test_request_context("/"):
        with pytest.raises(ClientResponseException) as exc:
            get_valid_strand()
    returned_message, returned_status = exc.value.response_tuple
    assert returned_status == 400
    assert returned_message["message"] == "Missing required parameter: 'strand'"


@pytest.mark.parametrize(
    "strand,decoded",
    [("a", "a"), ("+", " ")],
)
def test_get_valid_strand_fail(app, mocker, strand, decoded):
    mocker.patch(
        "scimodom.api.helpers.validation.get_assembly_service",
        return_value=MockAssemblyService(),
    )
    with app.test_request_context(f"/?strand={strand}", method="GET"):
        with pytest.raises(ClientResponseException) as exc:
            get_valid_strand()
    returned_message, returned_status = exc.value.response_tuple
    assert returned_status == 400
    assert (
        returned_message["message"]
        == f"Invalid value for 'strand' (allowed: +, -, or ., got: '{decoded}')"
    )


@pytest.mark.parametrize(
    "start,end,result",
    [
        (1, 2, (0, 7)),
        (248956421, 248956422, (248956416, 248956422)),
    ],
)
def test_expand_coord_context(start, end, result):
    coords = ValidCoords("1", start, end, 248956422)

    assert expand_coords_context(coords, 5) == ValidCoords(
        chrom="1",
        start=result[0],
        end=result[1],
        chrom_size=248956422,
    )


@pytest.mark.parametrize(
    "dataset_id,expected_status,expected_message",
    [
        ("ABCDEFGHIJKLM", 400, "Invalid datasetId 'ABCDEFGHIJKLM'"),
        ("AB!DEF.HIJ/L", 400, "Invalid datasetId 'AB!DEF.HIJ/L'"),
        ("aBCDEFGHIJKL", 404, "datasetId 'aBCDEFGHIJKL' not found"),
    ],
)
def test_parse_valid_dataset(dataset_id, expected_status, expected_message, mocker):
    mocker.patch(
        "scimodom.api.helpers.validation.get_dataset_service",
        return_value=MockDatasetService(),
    )
    with pytest.raises(ClientResponseException) as exc:
        parse_valid_dataset(dataset_id)
    returned_message, returned_status = exc.value.response_tuple
    assert returned_message["message"] == expected_message
    assert returned_status == expected_status


@pytest.mark.parametrize(
    "project_id,expected_status,expected_message",
    [
        ("ABCDEFGHIJKLM", 400, "Invalid projectId 'ABCDEFGHIJKLM'"),
        ("AB!DEF./", 400, "Invalid projectId 'AB!DEF./'"),
        ("12345689", 404, "projectId '12345689' not found"),
    ],
)
def test_parse_valid_project(project_id, expected_status, expected_message, mocker):
    mocker.patch(
        "scimodom.api.helpers.validation.get_project_service",
        return_value=MockProjectService(),
    )
    with pytest.raises(ClientResponseException) as exc:
        parse_valid_project(project_id)
    returned_message, returned_status = exc.value.response_tuple
    assert returned_message["message"] == expected_message
    assert returned_status == expected_status


def test_parse_valid_bam(bam_file, mocker, dataset):
    mocker.patch(
        "scimodom.api.helpers.validation.get_file_service",
        return_value=MockFileService(),
    )
    with pytest.raises(ClientResponseException) as exc:
        parse_valid_bam(dataset[0], "file_name.bam")
    returned_message, returned_status = exc.value.response_tuple
    assert (
        returned_message["message"]
        == "BAM file 'file_name.bam' not found or no association with dataset 'dataset00001'"
    )
    assert returned_status == 404


# tests: permission validation


def test_validate_project_write_permission(mock_user_services):
    user, _, mock_permission_service = mock_user_services
    validate_project_write_permission("SMID")
    mock_permission_service.may_change_project.assert_called_once_with(
        user,
        "SMID",
    )


def test_validate_permission_on_project_forbidden(mock_user_services):
    _, _, mock_permission_service = mock_user_services
    mock_permission_service.may_change_project.return_value = False
    with pytest.raises(ClientResponseException) as exc:
        validate_project_write_permission("SMID")
    returned_message, returned_status = exc.value.response_tuple
    assert returned_status == 403
    assert returned_message["message"] == "Forbidden to access project 'SMID'"


def test_validate_project_write_permission_not_found(mock_user_services):
    _, mock_user_service, _ = mock_user_services
    mock_user_service.get_user_by_email.side_effect = NoSuchUser
    with pytest.raises(ClientResponseException) as exc:
        validate_project_write_permission("SMID")
    returned_message, returned_status = exc.value.response_tuple
    assert returned_status == 404
    assert returned_message["message"] == "User 'user@example.com' not found"


def test_validate_dataset_write_permission_forbidden(mock_user_services, dataset):
    with pytest.raises(ClientResponseException) as exc:
        validate_dataset_write_permission(dataset[0])
    returned_message, returned_status = exc.value.response_tuple
    assert returned_status == 403
    assert returned_message["message"] == "Forbidden to access dataset 'dataset00001'"


class MockAssemblyServiceByName:
    ASSEMBLIES = [Assembly(id=3, name="GRCh37", taxa_id=9606), GRCH38]

    @classmethod
    def get_by_name(cls, assembly_name: str) -> Assembly:
        # exact match, cf. AssemblyService.get_by_name
        try:
            return next(a for a in cls.ASSEMBLIES if a.name == assembly_name)
        except StopIteration:
            raise NoResultFound()


@pytest.mark.parametrize(
    "query,status,message",
    [
        # missing: bad request; unknown: not found
        ("", 400, "Missing required parameter: 'assembly'"),
        ("?assembly=grch38", 404, "assembly 'grch38' not found"),
        ("?assembly=hg38", 404, "assembly 'hg38' not found"),
    ],
)
def test_get_valid_assembly_fail(app, mocker, query, status, message):
    mocker.patch(
        "scimodom.api.helpers.validation.get_assembly_service",
        return_value=MockAssemblyServiceByName(),
    )
    with app.test_request_context(f"/{query}"):
        with pytest.raises(ClientResponseException) as exc:
            get_valid_assembly()
    returned_message, returned_status = exc.value.response_tuple
    assert returned_status == status
    assert returned_message["message"] == message


def test_get_valid_assembly(app, mocker):
    mocker.patch(
        "scimodom.api.helpers.validation.get_assembly_service",
        return_value=MockAssemblyServiceByName(),
    )
    with app.test_request_context("/?assembly=GRCh38"):
        assert get_valid_assembly() is GRCH38


@pytest.mark.parametrize("query,expected", [("", None), ("?assembly=GRCh38", GRCH38)])
def test_get_optional_valid_assembly(app, mocker, query, expected):
    mocker.patch(
        "scimodom.api.helpers.validation.get_assembly_service",
        return_value=MockAssemblyServiceByName(),
    )
    with app.test_request_context(f"/{query}"):
        assert get_optional_valid_assembly() is expected

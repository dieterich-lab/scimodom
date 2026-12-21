import pytest
from flask import Flask

from sqlalchemy.exc import NoResultFound

from scimodom.api.catalog import catalog_api
from scimodom.services.assembly import AssemblyNotFoundError
from scimodom.utils.specs.enums import AnnotationSource, AnnotationState


@pytest.fixture
def test_client():
    app = Flask(__name__)
    app.register_blueprint(catalog_api, url_prefix="")
    yield app.test_client()


@pytest.mark.parametrize(
    "selection,http_status,message",
    [
        ("?selection=1&selection=2", 404, "No data for selection(s) '1, 2'"),
        ("", 400, "Missing required parameter: 'selection'"),
    ],
)
def test_get_genes(test_client, mocker, selection, http_status, message):
    mock_gene_service = mocker.Mock()
    mock_gene_service.get_genes.side_effect = NoResultFound
    mocker.patch(
        "scimodom.api.catalog.get_gene_service",
        return_value=mock_gene_service,
    )
    result = test_client.get(f"genes{selection}")
    assert result.status_code == http_status
    assert result.json["message"] == message


def test_get_features(test_client, mocker):
    mock_annotation_service = mocker.Mock()
    mock_annotation_service.get_features_by_rna_type.side_effect = NotImplementedError
    mocker.patch(
        "scimodom.api.catalog.get_annotation_service",
        return_value=mock_annotation_service,
    )
    mocker.patch("scimodom.api.catalog.parse_valid_rna_type", return_value="type")
    url = "rna-types/type/features"
    result = test_client.get(url)
    assert result.status_code == 501
    assert result.json["message"] == "rnaType 'type' not implemented"


def _assembly(mocker, assembly_id=1, name="GRCh38", taxa_id=9606):
    assembly = mocker.Mock(taxa_id=taxa_id)
    assembly.id = assembly_id
    assembly.name = name
    return assembly


def _patch_assemblies(mocker, mock_assembly_service, *assemblies):
    # used by the helpers, cf. get_valid_assembly (exact match by name)
    by_name = {assembly.name: assembly for assembly in assemblies}

    def get_by_name(name):
        try:
            return by_name[name]
        except KeyError:
            raise NoResultFound()

    mock_assembly_service.get_by_name.side_effect = get_by_name
    mocker.patch(
        "scimodom.api.helpers.validation.get_assembly_service",
        return_value=mock_assembly_service,
    )


def test_get_chroms(test_client, mocker):
    mock_assembly_service = mocker.Mock()
    mock_assembly_service.get_chroms.return_value = [{"chrom": "1", "size": 10}]
    mocker.patch(
        "scimodom.api.catalog.get_assembly_service",
        return_value=mock_assembly_service,
    )
    grch37 = _assembly(mocker, 3, "GRCh37")
    _patch_assemblies(mocker, mock_assembly_service, grch37, _assembly(mocker))
    result = test_client.get("chromosomes?assembly=GRCh37")
    assert result.status_code == 200
    assert result.json == [{"chrom": "1", "size": 10}]
    mock_assembly_service.get_chroms.assert_called_once_with(grch37)


def test_get_chroms_no_files(test_client, mocker):
    mock_assembly_service = mocker.Mock()
    mock_assembly_service.get_chroms.side_effect = AssemblyNotFoundError
    mocker.patch(
        "scimodom.api.catalog.get_assembly_service",
        return_value=mock_assembly_service,
    )
    _patch_assemblies(mocker, mock_assembly_service, _assembly(mocker))
    result = test_client.get("chromosomes?assembly=GRCh38")
    assert result.status_code == 404
    assert result.json["message"] == "No chrom data for assembly 'GRCh38'"


@pytest.mark.parametrize(
    "query,status,message",
    [
        ("", 400, "Missing required parameter: 'assembly'"),
        ("assembly=grch38", 404, "assembly 'grch38' not found"),
    ],
)
def test_get_chroms_invalid_assembly(test_client, mocker, query, status, message):
    # the name is matched exactly
    mock_assembly_service = mocker.Mock()
    mocker.patch(
        "scimodom.api.catalog.get_assembly_service",
        return_value=mock_assembly_service,
    )
    _patch_assemblies(
        mocker,
        mock_assembly_service,
        _assembly(mocker, 3, "GRCh37"),
        _assembly(mocker),
    )
    result = test_client.get(f"chromosomes?{query}")
    assert result.status_code == status
    assert result.json["message"] == message
    mock_assembly_service.get_chroms.assert_not_called()


CATALOG_ROUTES = [("annotations", "annotation")]


@pytest.mark.parametrize("route,service", CATALOG_ROUTES)
def test_get_catalog_no_filter(test_client, mocker, route, service):
    # taxaId is optional: without it every organism is reported
    mock_service = mocker.Mock()
    getattr(mock_service, f"get_{route}").return_value = []
    mocker.patch(
        f"scimodom.api.catalog.get_{service}_service", return_value=mock_service
    )
    result = test_client.get(route)
    assert result.status_code == 200
    assert result.json == []


@pytest.mark.parametrize("route,service", CATALOG_ROUTES)
def test_get_catalog_by_taxa(test_client, mocker, route, service):
    mock_service = mocker.Mock()
    getattr(mock_service, f"get_{route}").return_value = []
    mocker.patch(
        f"scimodom.api.catalog.get_{service}_service", return_value=mock_service
    )
    mocker.patch("scimodom.api.helpers.validation._validate_taxa_id", return_value=None)
    result = test_client.get(f"{route}?taxaId=9606")
    assert result.status_code == 200


@pytest.mark.parametrize("route,service", CATALOG_ROUTES)
@pytest.mark.parametrize(
    "taxa_id,http_status,message",
    [
        ("abc", 400, "Parameter 'taxaId' must be a valid _positive_int (got: 'abc')"),
        ("-1", 400, "Parameter 'taxaId' must be a positive integer"),
        ("1", 404, "taxaId '1' not found"),
    ],
)
def test_get_catalog_invalid_taxa(
    test_client, mocker, route, service, taxa_id, http_status, message
):
    mock_service = mocker.Mock()
    getattr(mock_service, f"get_{route}").return_value = []
    mocker.patch(
        f"scimodom.api.catalog.get_{service}_service", return_value=mock_service
    )
    mock_utilities_service = mocker.Mock()
    mock_utilities_service.get_taxa.return_value = []
    mocker.patch(
        "scimodom.api.helpers.validation.get_utilities_service",
        return_value=mock_utilities_service,
    )
    result = test_client.get(f"{route}?taxaId={taxa_id}")
    assert result.status_code == http_status
    assert result.json["message"] == message
    getattr(mock_service, f"get_{route}").assert_not_called()


def test_get_assemblies_is_gone(test_client):
    # the available assemblies are those with a current annotation
    result = test_client.get("assemblies")
    assert result.status_code == 404


def test_get_annotations_by_assembly(test_client, mocker):
    mock_annotation_service = mocker.Mock()
    mock_annotation_service.get_annotations.return_value = []
    mocker.patch(
        "scimodom.api.catalog.get_annotation_service",
        return_value=mock_annotation_service,
    )
    _patch_assemblies(mocker, mocker.Mock(), _assembly(mocker, 3, "GRCh37"))
    result = test_client.get("annotations?assembly=GRCh37")
    assert result.status_code == 200
    mock_annotation_service.get_annotations.assert_called_once_with(None, 3, None, None)


def test_get_annotations_invalid_assembly(test_client, mocker):
    mock_annotation_service = mocker.Mock()
    mocker.patch(
        "scimodom.api.catalog.get_annotation_service",
        return_value=mock_annotation_service,
    )
    _patch_assemblies(mocker, mocker.Mock(), _assembly(mocker, 3, "GRCh37"))
    result = test_client.get("annotations?assembly=grch37")
    assert result.status_code == 404
    assert result.json["message"] == "assembly 'grch37' not found"
    mock_annotation_service.get_annotations.assert_not_called()


def _patch_rna_types(mocker, *rna_types):
    mock_utilities_service = mocker.Mock()
    mock_utilities_service.get_rna_types.return_value = [
        {"id": rna_type, "name": rna_type} for rna_type in rna_types
    ]
    mocker.patch(
        "scimodom.api.helpers.validation.get_utilities_service",
        return_value=mock_utilities_service,
    )


@pytest.mark.parametrize(
    "query,source,state",
    [
        ("rnaType=WTS", AnnotationSource.ENSEMBL, None),
        ("rnaType=tRNA", AnnotationSource.GTRNADB, None),
        ("state=live", None, AnnotationState.LIVE),
        ("rnaType=WTS&state=ready", AnnotationSource.ENSEMBL, AnnotationState.READY),
    ],
)
def test_get_annotations_by_rna_type_and_state(
    test_client, mocker, query, source, state
):
    mock_annotation_service = mocker.Mock()
    mock_annotation_service.get_annotations.return_value = []
    mocker.patch(
        "scimodom.api.catalog.get_annotation_service",
        return_value=mock_annotation_service,
    )
    _patch_rna_types(mocker, "WTS", "tRNA")
    result = test_client.get(f"annotations?{query}")
    assert result.status_code == 200
    mock_annotation_service.get_annotations.assert_called_once_with(
        None, None, source, state
    )


@pytest.mark.parametrize(
    "query,http_status,message",
    [
        ("rnaType=mRNA", 404, "rnaType 'mRNA' not found"),
        ("rnaType=rRNA", 501, "rnaType 'rRNA' not implemented"),
        (
            "state=current",
            400,
            "Invalid value for 'state' (allowed: live, ready, got: 'current')",
        ),
    ],
)
def test_get_annotations_invalid_rna_type_or_state(
    test_client, mocker, query, http_status, message
):
    mock_annotation_service = mocker.Mock()
    mocker.patch(
        "scimodom.api.catalog.get_annotation_service",
        return_value=mock_annotation_service,
    )
    # a known RNA type without annotation source
    _patch_rna_types(mocker, "WTS", "tRNA", "rRNA")
    result = test_client.get(f"annotations?{query}")
    assert result.status_code == http_status
    assert result.json["message"] == message
    mock_annotation_service.get_annotations.assert_not_called()

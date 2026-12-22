"""Two assemblies of one taxon: nothing crosses assemblies.

The fixture copies the records of dataset00003 (human, GRCh38) to a
human dataset on GRCh37, at the same coordinates, with a GRCh37
annotation of its own. Every query by assembly must return the records
of that assembly only. Runs on SQLite, and on MariaDB with -m mariadb
(conftest.py), where the search uses its real query.
"""

from pathlib import Path

import pytest
from sqlalchemy import select

from scimodom.database.models import (
    Annotation,
    CurrentAnnotation,
    Data,
    DataAnnotation,
    Dataset,
    DatasetModificationAssociation,
    GenomicAnnotation,
    Selection,
)
from scimodom.services.dataset import DatasetService
from scimodom.services.file import FileService
from scimodom.services.gene import GeneService
from scimodom.services.modification import (
    ModificationService,
    PageParams,
    SearchParams,
)
from scimodom.utils.specs.enums import AnnotationSource
from tests.unit.services.test_modification import (
    MockAnnotationService,
    _mock_build_query,
)

GRCH38, GRCH37 = 1, 3
HUMAN = 9606
# dataset00003: modification 1, organism 1, technology 2, records 4 to 7
GRCH38_IDS = [4, 5, 6, 7]
GRCH37_IDS = [104, 105, 106, 107]
GRCH37_SELECTION = 6


@pytest.fixture
def Session(DialectSession):
    return DialectSession


@pytest.fixture
def two_assemblies(Session, annotation):
    session = Session()
    session.add(Annotation(id=4, release="110", assembly_id=GRCH37, source="ensembl"))
    session.flush()
    session.add_all(
        [
            CurrentAnnotation(assembly_id=GRCH37, source="ensembl", annotation_id=4),
            # GENE1 on GRCh37, and a gene annotated on GRCh37 only
            GenomicAnnotation(
                id=7,
                gene_id="ENSG1",
                annotation_id=4,
                name="GENE1",
                biotype="protein_coding",
            ),
            GenomicAnnotation(
                id=8,
                gene_id="ENSG37",
                annotation_id=4,
                name="GENE37",
                biotype="protein_coding",
            ),
        ]
    )
    template = session.get(Dataset, "dataset00003")
    session.add(
        Dataset(
            id="dataset00037",
            title="GRCh37 copy",
            organism_id=template.organism_id,
            assembly_id=GRCH37,
            technology_id=template.technology_id,
            modification_type=template.modification_type,
            project_id=template.project_id,
            date_added=template.date_added,
        )
    )
    session.flush()
    session.add_all(
        [
            DatasetModificationAssociation(
                dataset_id="dataset00037", modification_id=1
            ),
            Selection(
                id=GRCH37_SELECTION,
                modification_id=1,
                organism_id=template.organism_id,
                technology_id=template.technology_id,
                assembly_id=GRCH37,
            ),
        ]
    )
    for record in session.scalars(
        select(Data).where(Data.id.in_(GRCH38_IDS)).order_by(Data.id)
    ).all():
        session.add(
            Data(
                id=record.id + 100,
                dataset_id="dataset00037",
                modification_id=record.modification_id,
                chrom=record.chrom,
                start=record.start,
                end=record.end,
                name=record.name,
                score=record.score,
                strand=record.strand,
                thick_start=record.thick_start,
                thick_end=record.thick_end,
                item_rgb=record.item_rgb,
                coverage=record.coverage,
                frequency=record.frequency,
            )
        )
    session.flush()
    session.add_all(
        [
            DataAnnotation(id=104, data_id=104, genomic_annotation_id=7, feature="CDS"),
            DataAnnotation(
                id=105, data_id=105, genomic_annotation_id=8, feature="Exonic"
            ),
        ]
    )
    session.commit()


def _get_file_service(Session, tmp_path):
    return FileService(
        session=Session(),
        data_path=Path(tmp_path, "t_data"),
        temp_path=Path(tmp_path, "t_temp"),
        upload_path=Path(tmp_path, "t_upload"),
        import_path=Path(tmp_path, "t_import"),
    )


def _get_modification_service(Session, tmp_path, mocker):
    session = Session()
    service = ModificationService(
        session=session,
        annotation_service=MockAnnotationService(session),
        file_service=_get_file_service(Session, tmp_path),
    )
    if session.get_bind().dialect.name == "sqlite":
        # no ORDER BY in GROUP_CONCAT on SQLite (#194); the assembly is
        # filtered outside of the query built here
        mocker.patch.object(service, "_build_query", _mock_build_query)
    return service


def _by_selection(service, assembly_id, search_params=None):
    return service.get_modification_records_by_selection(
        annotation_source=AnnotationSource.ENSEMBL,
        assembly_id=assembly_id,
        modification_id=1,
        organism_id=1,
        technology_ids=[2],
        search_params=search_params or SearchParams(),
        page_params=PageParams(),
    )


def _by_gene(service, assembly_id, search_params):
    return service.get_modification_records_by_gene(
        annotation_source=AnnotationSource.ENSEMBL,
        assembly_id=assembly_id,
        search_params=search_params,
        page_params=PageParams(),
    )


def _ids(response):
    return sorted(r["data_id"] for r in response["records"])


# tests


@pytest.mark.parametrize(
    "assembly_id,assembly_name,expected_ids",
    [(GRCH38, "GRCh38", GRCH38_IDS), (GRCH37, "GRCh37", GRCH37_IDS)],
)
def test_records_by_selection(
    Session, two_assemblies, tmp_path, mocker, assembly_id, assembly_name, expected_ids
):
    service = _get_modification_service(Session, tmp_path, mocker)
    response = _by_selection(service, assembly_id)
    assert response["total"] == 4
    assert _ids(response) == expected_ids
    assert {r["assembly_name"] for r in response["records"]} == {assembly_name}


@pytest.mark.parametrize(
    "assembly_id,expected_ids",
    [(GRCH38, [4]), (GRCH37, [104])],
)
def test_records_by_selection_and_gene(
    Session, two_assemblies, tmp_path, mocker, assembly_id, expected_ids
):
    service = _get_modification_service(Session, tmp_path, mocker)
    response = _by_selection(service, assembly_id, SearchParams(gene_name="GENE1"))
    assert _ids(response) == expected_ids


@pytest.mark.parametrize(
    "assembly_id,chrom,expected_ids",
    [
        (GRCH38, "1", GRCH38_IDS),
        (GRCH37, "1", GRCH37_IDS),
        (GRCH38, "17", [1, 3]),
        (GRCH37, "17", []),
    ],
)
def test_records_by_gene_chrom(
    Session, two_assemblies, tmp_path, mocker, assembly_id, chrom, expected_ids
):
    service = _get_modification_service(Session, tmp_path, mocker)
    search_params = SearchParams(chrom=chrom, chrom_start=0, chrom_end=250000000)
    response = _by_gene(service, assembly_id, search_params)
    assert _ids(response) == expected_ids


@pytest.mark.parametrize(
    "assembly_id,gene_name,expected_ids",
    [
        (GRCH38, "GENE1", [4]),
        (GRCH37, "GENE1", [104]),
        (GRCH38, "GENE37", []),
        (GRCH37, "GENE37", [105]),
    ],
)
def test_records_by_gene(
    Session, two_assemblies, tmp_path, mocker, assembly_id, gene_name, expected_ids
):
    service = _get_modification_service(Session, tmp_path, mocker)
    response = _by_gene(service, assembly_id, SearchParams(gene_name=gene_name))
    assert response["total"] == len(expected_ids)
    assert _ids(response) == expected_ids


@pytest.mark.parametrize(
    "assembly_id,expected_ids",
    [(GRCH38, [1, 2, 3, 4, 5, 6, 7]), (GRCH37, GRCH37_IDS)],
)
def test_records_by_gene_no_filters(
    Session, two_assemblies, tmp_path, mocker, assembly_id, expected_ids
):
    service = _get_modification_service(Session, tmp_path, mocker)
    response = _by_gene(service, assembly_id, SearchParams())
    assert response["total"] == len(expected_ids)
    assert _ids(response) == expected_ids


@pytest.mark.parametrize(
    "selection_id,expected_genes",
    [(4, ["ENSG2", "GENE1", "GENE3"]), (GRCH37_SELECTION, ["GENE1", "GENE37"])],
)
def test_gene_cache(Session, two_assemblies, tmp_path, selection_id, expected_genes):
    # selection 4 is that of dataset00003 on GRCh38
    service = GeneService(
        session=Session(), file_service=_get_file_service(Session, tmp_path)
    )
    assert service.get_genes([selection_id]) == expected_genes


def test_aggregates(Session, two_assemblies, tmp_path, mocker):
    service = _get_modification_service(Session, tmp_path, mocker)
    service.do_aggregates_update()
    # the copies have the coordinates of GRCh38 records: other sites
    assert service.get_modification_records_count() == 11
    assert service.get_modification_sites_count() == 10
    assert service.get_modification_records_count(HUMAN) == 11
    assert service.get_modification_sites_count(HUMAN) == 10
    assert service.get_modification_records_count(assembly_id=GRCH38) == 7
    assert service.get_modification_sites_count(assembly_id=GRCH38) == 6
    assert service.get_modification_records_count(assembly_id=GRCH37) == 4
    assert service.get_modification_sites_count(assembly_id=GRCH37) == 4
    assert service.get_modification_records_count(HUMAN, GRCH37) == 4
    assert service.get_modification_sites_count(HUMAN, GRCH37) == 4
    assert service.get_modification_records_count(10090, GRCH37) == 0


def test_dataset_count(Session, two_assemblies):
    service = DatasetService(
        session=Session(),
        annotation_service=None,
        file_service=None,
        validator_service=None,
        selection_service=None,
    )
    assert service.get_dataset_count() == 5
    assert service.get_dataset_count(taxa_id=HUMAN) == 5
    assert service.get_dataset_count(assembly_id=GRCH38) == 4
    assert service.get_dataset_count(assembly_id=GRCH37) == 1
    assert service.get_dataset_count(taxa_id=10090, assembly_id=GRCH37) == 0

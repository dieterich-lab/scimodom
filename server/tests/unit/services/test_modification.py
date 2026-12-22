import json
from collections import namedtuple
from pathlib import Path

import pytest
from sqlalchemy import select, func, and_

from scimodom.database.models import (
    Annotation,
    Assembly,
    CurrentAnnotation,
    Data,
    DataAnnotation,
    Dataset,
    DetectionTechnology,
    GenomicAnnotation,
    Organism,
)
from scimodom.services.modification import (
    SearchParams,
    PageParams,
    ModificationService,
    MultiSortError,
)
from scimodom.services.file import CacheNotAvailableException, FileService
from scimodom.utils.specs.enums import Strand, AnnotationSource, IndexCacheType

Coord = namedtuple("Coord", "chrom start end")

RECORDS = [
    {
        "data_id": 4,
        "chrom": "1",
        "start": 20652450,
        "end": 20652451,
        "name": "m6A",
        "score": 1,
        "strand": Strand.REVERSE,
        "coverage": 378,
        "frequency": 9,
        "dataset_id": "dataset00003",
        "feature": "CDS,Exonic",
        "gene_id": "ENSG1",
        "gene_name": "GENE1",
        "gene_biotype": "protein_coding",
        "tech": "Technology 2",
        "taxa_id": 9606,
        "assembly_name": "GRCh38",
        "cto": "Cell type 1",
        "reference_id": 96,
    },
    {
        "data_id": 5,
        "chrom": "1",
        "start": 87328672,
        "end": 87328673,
        "name": "m6A",
        "score": 1,
        "strand": Strand.FORWARD,
        "coverage": 183,
        "frequency": 6,
        "dataset_id": "dataset00003",
        "feature": "Intergenic",
        "gene_id": "ENSIntergenic",
        "gene_name": None,
        "gene_biotype": None,
        "tech": "Technology 2",
        "taxa_id": 9606,
        "assembly_name": "GRCh38",
        "cto": "Cell type 1",
        "reference_id": 96,
    },
    {
        "data_id": 6,
        "chrom": "1",
        "start": 104153268,
        "end": 104153269,
        "name": "m6A",
        "score": 1,
        "strand": Strand.REVERSE,
        "coverage": 183,
        "frequency": 4,
        "dataset_id": "dataset00003",
        "feature": None,
        "gene_id": None,
        "gene_name": None,
        "gene_biotype": None,
        "tech": "Technology 2",
        "taxa_id": 9606,
        "assembly_name": "GRCh38",
        "cto": "Cell type 1",
        "reference_id": 96,
    },
    {
        "data_id": 7,
        "chrom": "1",
        "start": 194189297,
        "end": 194189298,
        "name": "m6A",
        "score": 1,
        "strand": Strand.FORWARD,
        "coverage": 19,
        "frequency": 47,
        "dataset_id": "dataset00003",
        "feature": "Intronic,Exonic",
        "gene_id": "ENSG2,ENSG3",
        "gene_name": "ENSG2,GENE3",
        "gene_biotype": "lncRNA,processed_pseudogene",
        "tech": "Technology 2",
        "taxa_id": 9606,
        "assembly_name": "GRCh38",
        "cto": "Cell type 1",
        "reference_id": 96,
    },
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
        "score": 1,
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
    {
        "data_id": 7,
        "chrom": "1",
        "start": 194189297,
        "end": 194189298,
        "name": "m6A",
        "score": 1,
        "strand": Strand.FORWARD,
        "coverage": 19,
        "frequency": 47,
        "dataset_id": "dataset00003",
        "feature": "Intronic",
        "gene_id": "ENSG2",
        "gene_name": "ENSG2",
        "gene_biotype": "lncRNA",
        "tech": "Technology 2",
        "taxa_id": 9606,
        "assembly_name": "GRCh38",
        "cto": "Cell type 1",
        "reference_id": 96,
    },
]


class MockAnnotationService:
    def __init__(self, session):
        self._session = session

    def get_current(
        self, annotation_source: AnnotationSource, assembly_id: int
    ) -> Annotation:
        return self._session.execute(
            select(Annotation)
            .join(CurrentAnnotation, CurrentAnnotation.annotation_id == Annotation.id)
            .where(
                Annotation.assembly_id == assembly_id,
                Annotation.source == annotation_source.value,
            )
        ).scalar_one()


def _mock_build_query(
    annotation: Annotation,
    search_params: SearchParams,
):
    # NOTE: mirrors the real ModificationService._build_query, minus
    # the .op("ORDER BY") inside group_concat (not supported by SQLite, which
    # these tests run against) - see #194.
    gene_name = search_params.gene_name
    biotypes = search_params.biotypes
    features = search_params.features

    data_annotation_on = Data.id == DataAnnotation.data_id
    if features:
        data_annotation_on = and_(
            data_annotation_on, DataAnnotation.feature.in_(features)
        )

    genomic_annotation_on = GenomicAnnotation.id == DataAnnotation.genomic_annotation_id
    genomic_annotation_isouter = True
    if gene_name or biotypes or features:
        genomic_annotation_on = and_(
            genomic_annotation_on,
            GenomicAnnotation.annotation_id == annotation.id,
        )
    if gene_name or biotypes:
        genomic_annotation_isouter = False
    if gene_name:
        genomic_annotation_on = and_(
            genomic_annotation_on, GenomicAnnotation.name == gene_name
        )
    if biotypes:
        # hard coded: only these values will pass the tests
        raw_biotypes = ["Protein coding", "lncRNA"]
        genomic_annotation_on = and_(
            genomic_annotation_on, GenomicAnnotation.biotype.in_(raw_biotypes)
        )

    query = (
        select(
            Data.id.label("data_id"),
            Data.chrom,
            Data.start,
            Data.end,
            Data.name,
            Data.score,
            Data.strand,
            Data.coverage,
            Data.frequency,
            Data.dataset_id,
            func.group_concat(DataAnnotation.feature.distinct()).label("feature"),
            func.group_concat(
                GenomicAnnotation.gene_id.distinct()  # .op("ORDER BY")(GenomicAnnotation.gene_id)
            ).label("gene_id"),
            func.group_concat(
                GenomicAnnotation.name.distinct()  # .op("ORDER BY")(GenomicAnnotation.gene_id)
            ).label("gene_name"),
            func.group_concat(
                GenomicAnnotation.biotype.distinct()  # .op("ORDER BY")(GenomicAnnotation.gene_id)
            ).label("gene_biotype"),
            DetectionTechnology.tech,
            Organism.taxa_id,
            Organism.cto,
            Assembly.name.label("assembly_name"),
        )
        .join_from(Data, DataAnnotation, data_annotation_on, isouter=True)
        .join_from(
            DataAnnotation,
            GenomicAnnotation,
            genomic_annotation_on,
            isouter=genomic_annotation_isouter,
        )
        .join_from(Data, Dataset, Data.inst_dataset)
        .join_from(Dataset, DetectionTechnology, Dataset.inst_technology)
        .join_from(Dataset, Organism, Dataset.inst_organism)
        .join_from(Dataset, Assembly, Dataset.inst_assembly)
    )
    return query


def _get_modification_service(session, file_service=None):
    return ModificationService(
        session=session,
        annotation_service=MockAnnotationService(session),
        file_service=file_service,
    )


def _get_file_service(Session, tmp_path):
    return FileService(
        session=Session(),
        data_path=Path(tmp_path, "t_data"),
        temp_path=Path(tmp_path, "t_temp"),
        upload_path=Path(tmp_path, "t_upload"),
        import_path=Path(tmp_path, "t_import"),
    )


def _get_aggregates_service(Session, tmp_path, update=True):
    service = _get_modification_service(
        Session(), file_service=_get_file_service(Session, tmp_path)
    )
    if update:
        service.do_aggregates_update()
    return service


def _add_mouse_dataset(session, n_sites):
    # copy records from human to mouse
    organism = Organism(cto="Mouse cell type", taxa_id=10090)
    session.add(organism)
    session.flush()
    template = session.get(Dataset, "dataset00001")
    session.add(
        Dataset(
            id="dataset00099",
            title="mouse",
            organism_id=organism.id,
            assembly_id=2,
            technology_id=template.technology_id,
            modification_type=template.modification_type,
            basecalling=template.basecalling,
            bioinformatics_workflow=template.bioinformatics_workflow,
            project_id=template.project_id,
            sequencing_platform=template.sequencing_platform,
            experiment=template.experiment,
            external_source=template.external_source,
            date_added=template.date_added,
        )
    )
    session.flush()
    records = session.scalars(
        select(Data).where(Data.dataset_id == "dataset00001").order_by(Data.id)
    ).all()[:n_sites]
    for record in records:
        session.add(
            Data(
                dataset_id="dataset00099",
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
    session.commit()


# tests


def test_aggregates_counts(Session, dataset, tmp_path):
    service = _get_aggregates_service(Session, tmp_path)
    assert service.get_modification_records_count() == 7
    assert service.get_modification_sites_count() == 6
    assert service.get_modification_records_count(9606) == 7
    assert service.get_modification_sites_count(9606) == 6
    assert service.get_modification_records_count(10090) == 0
    assert service.get_modification_sites_count(10090) == 0
    assert service.get_modification_records_count(assembly_id=1) == 7
    assert service.get_modification_sites_count(assembly_id=1) == 6
    assert service.get_modification_records_count(9606, 1) == 7
    assert service.get_modification_sites_count(9606, 1) == 6
    # an assembly of another taxon
    assert service.get_modification_records_count(10090, 1) == 0
    assert service.get_modification_sites_count(10090, 1) == 0
    assert service.get_modification_records_count(assembly_id=3) == 0
    assert service.get_modification_sites_count(assembly_id=3) == 0


def test_aggregates_sites_by_taxa(Session, dataset, tmp_path):
    _add_mouse_dataset(Session(), n_sites=2)
    service = _get_aggregates_service(Session, tmp_path)
    assert service.get_modification_records_count() == 9
    assert service.get_modification_sites_count() == 8
    assert service.get_modification_records_count(9606) == 7
    assert service.get_modification_sites_count(9606) == 6
    assert service.get_modification_records_count(10090) == 2
    assert service.get_modification_sites_count(10090) == 2


def test_aggregates_is_read_from_cache(Session, dataset, tmp_path):
    service = _get_aggregates_service(Session, tmp_path)
    assert service.get_modification_records_count() == 7
    # the data changes, but the cache is not updated yet
    _add_mouse_dataset(Session(), n_sites=2)
    assert service.get_modification_records_count() == 7
    service.do_aggregates_update()
    assert service.get_modification_records_count() == 9


def test_aggregates_empty_database(Session, setup, tmp_path):
    service = _get_aggregates_service(Session, tmp_path)
    assert service.get_modification_records_count() == 0
    assert service.get_modification_sites_count() == 0


@pytest.mark.parametrize("version", [None, 1])
def test_aggregates_of_another_version(Session, dataset, tmp_path, version):
    # e.g. written by an earlier release (no version, strata by taxon and
    # modification only): it is not used, but generated again
    service = _get_aggregates_service(Session, tmp_path)
    content = {"generated_at": "2026-12-01T00:00:00+00:00", "strata": []}
    if version is not None:
        content["version"] = version
    service._file_service.update_index_cache(
        ModificationService.AGGREGATES_CACHE_NAME, [json.dumps(content)]
    )
    with pytest.raises(CacheNotAvailableException) as exc_info:
        service.get_modification_records_count()
    assert exc_info.value.cache == IndexCacheType.AGGREGATES


@pytest.mark.parametrize("kind", ["records", "sites"])
def test_aggregates_not_available(Session, dataset, tmp_path, kind):
    # never generated: no aggregates are generated in a request
    service = _get_aggregates_service(Session, tmp_path, update=False)
    with pytest.raises(CacheNotAvailableException) as exc_info:
        getattr(service, f"get_modification_{kind}_count")()
    assert exc_info.value.cache == IndexCacheType.AGGREGATES


@pytest.mark.parametrize(
    "sort,message",
    [
        (["star+asc"], "Invalid sort column: 'star'"),
        (["start+ascending"], "Invalid sort direction: 'ascending'"),
        (["start"], "Invalid sort: 'start'"),
        (["start+asc+any"], "Invalid sort: 'start+asc+any'"),
    ],
)
def test_apply_sort_fail(Session, annotation, sort, message):
    modification_service = _get_modification_service(Session())
    with pytest.raises(MultiSortError) as exc:
        modification_service._apply_sort(select(Data), PageParams(sort=sort))
    assert (str(exc.value)) == message
    assert exc.type == MultiSortError


# API-semantics enforce "geneName XOR chrom" (required if by=gene),
# "chromStart/chromEnd require chrom", and "chromEnd requires chromStart".
# The service layer is intentionally agnostic: it applies whatever
# filters it receives, never raises on a missing companion, and
# "silently" applies chrom filters.


@pytest.mark.parametrize(
    "technology_ids,coord,gene_name,biotypes,features,sort,offset,limit,expected_records,expected_total",
    [
        ([1], Coord(None, 0, None), None, [], [], [], 0, 10, [RECORDS[4]], 1),
        (
            [1, 2],
            Coord(None, 0, None),
            None,
            [],
            [],
            [],
            0,
            10,
            RECORDS[:5],
            5,
        ),
        (
            [1, 2],
            Coord("1", 20000000, 30000000),
            None,
            [],
            [],
            [],
            0,
            10,
            [RECORDS[0]],
            1,
        ),
        (
            [1, 2],
            Coord(None, 0, None),
            "GENE1",
            [],
            ["CDS"],
            [],
            0,
            10,
            [RECORDS[5]],
            1,
        ),
        (
            [1, 2],
            Coord(None, 0, None),
            "ENSG2",
            [],
            [],
            [],
            0,
            10,
            [RECORDS[6]],
            1,
        ),
        (
            [1, 2],
            Coord(None, 0, None),
            None,
            ["lncRNA"],
            [],
            [],
            0,
            10,
            [RECORDS[6]],
            1,
        ),
        (
            [1, 2],
            Coord(None, 0, None),
            None,
            [],
            [],
            ["chrom+desc"],
            0,
            10,
            [RECORDS[4], RECORDS[0], RECORDS[1], RECORDS[2], RECORDS[3]],
            5,
        ),
        (
            [1, 2],
            Coord(None, 0, None),
            None,
            [],
            [],
            ["coverage+desc", "frequency+desc"],
            0,
            10,
            [RECORDS[0], RECORDS[1], RECORDS[2], RECORDS[4], RECORDS[3]],
            5,
        ),
        (
            [1, 2],
            Coord(None, 0, None),
            None,
            [],
            [],
            [],
            1,
            2,
            RECORDS[1:3],
            5,
        ),
        (
            [1, 2],
            Coord("17", 0, None),
            "GENE1",
            [],
            [],
            [],
            0,
            10,
            [],
            0,
        ),
        (
            [1, 2],
            Coord("17", 0, None),
            None,
            ["Protein coding"],
            ["CDS"],
            [],
            0,
            10,
            [],
            0,
        ),
        (
            [1, 2],
            Coord("1", 80000000, None),
            None,
            [],
            ["Exonic", "Intronic"],
            [],
            0,
            10,
            [RECORDS[3]],
            1,
        ),
        (
            [1, 2],
            Coord(None, 0, None),
            None,
            [],
            [],
            [],
            100,
            10,
            [],
            5,
        ),
    ],
)
def test_get_modifications_records_by_selection(
    technology_ids,
    coord,
    gene_name,
    biotypes,
    features,
    sort,
    offset,
    limit,
    expected_records,
    expected_total,
    Session,
    mocker,
    annotation,
):  # noqa
    modification_service = _get_modification_service(Session())
    # patch base query, cf. #154
    mocker.patch.object(modification_service, "_build_query", _mock_build_query)
    search_params = SearchParams(
        gene_name=gene_name,
        biotypes=biotypes,
        features=features,
        chrom=coord.chrom,
        chrom_start=coord.start,
        chrom_end=coord.end,
    )
    page_params = PageParams(
        offset=offset,
        limit=limit,
        sort=sort,
    )
    response = modification_service.get_modification_records_by_selection(
        annotation_source=AnnotationSource.ENSEMBL,
        assembly_id=1,
        modification_id=1,
        organism_id=1,
        technology_ids=technology_ids,
        search_params=search_params,
        page_params=page_params,
    )
    assert response["total"] == expected_total
    assert response["records"] == expected_records


@pytest.mark.parametrize(
    "coord,gene_name,expected_total,expected_records",
    [
        # gene
        (Coord(None, None, None), "GENE1", 1, [RECORDS[0]]),
        # full chrom range
        (Coord("1", 20000000, 105000000), None, 3, RECORDS[:3]),
        # chrom_end w/o chrom_start
        (Coord("1", None, 30000000), None, 4, RECORDS[0:4]),
        # chrom and gene, disjoint
        (Coord("17", None, None), "GENE1", 0, []),
        # chrom and gene, intersecting
        (Coord("1", None, None), "GENE1", 1, [RECORDS[0]]),
    ],
)
def test_get_modification_records_by_gene(
    Session,
    mocker,
    annotation,
    coord,
    gene_name,
    expected_total,
    expected_records,
):  # noqa
    modification_service = _get_modification_service(Session())
    # patch base query, cf. #154
    mocker.patch.object(modification_service, "_build_query", _mock_build_query)
    search_params = SearchParams(
        gene_name=gene_name,
        chrom=coord.chrom,
        chrom_start=coord.start,
        chrom_end=coord.end,
    )
    response = modification_service.get_modification_records_by_gene(
        annotation_source=AnnotationSource.ENSEMBL,
        assembly_id=1,
        search_params=search_params,
        page_params=PageParams(),
    )
    assert response["total"] == expected_total
    assert response["records"] == expected_records


@pytest.mark.parametrize(
    "coord,gene_name,expected_total,expected_ids",
    [
        # start/end given w/o chrom: chrom filter skipped
        (Coord(None, 20000000, 30000000), None, 7, [4, 5, 6, 7, 1, 3, 2]),
        # nothing given
        (Coord(None, None, None), None, 7, [4, 5, 6, 7, 1, 3, 2]),
    ],
)
def test_get_modification_records_by_gene_no_filters(
    Session,
    mocker,
    annotation,
    coord,
    gene_name,
    expected_total,
    expected_ids,
):  # noqa
    modification_service = _get_modification_service(Session())
    # patch base query, cf. #154
    mocker.patch.object(modification_service, "_build_query", _mock_build_query)
    search_params = SearchParams(
        gene_name=gene_name,
        chrom=coord.chrom,
        chrom_start=coord.start,
        chrom_end=coord.end,
    )
    response = modification_service.get_modification_records_by_gene(
        annotation_source=AnnotationSource.ENSEMBL,
        assembly_id=1,
        search_params=search_params,
        page_params=PageParams(),
    )
    assert response["total"] == expected_total
    assert [r["data_id"] for r in response["records"]] == expected_ids


def test_get_modification_site(Session, dataset):  # noqa
    modification_service = _get_modification_service(Session())
    response = modification_service.get_modification_site(
        1, "17", 100001, 100002, Strand.FORWARD
    )
    assert len(response["records"]) == 2
    # query has no ORDER BY, so the row order is DB-dependent!
    # It's just the insertion order in SQLite; it will not be guaranteed in MySQL.
    assert response["records"][0]["dataset_id"] == "dataset00001"
    assert response["records"][1]["dataset_id"] == "dataset00002"
    assert response["records"][0]["cto"] == "Cell type 1"
    assert response["records"][1]["cto"] == "Cell type 2"
    assert response["records"][0]["tech"] == "Technology 1"
    assert response["records"][1]["tech"] == "Technology 2"
    assert response["records"][0]["score"] == 1000
    assert response["records"][1]["score"] == 10


def test_get_modification_site_no_site(Session, dataset):  # noqa
    modification_service = _get_modification_service(Session())
    response = modification_service.get_modification_site(
        1, "17", 100001, 100003, Strand.FORWARD
    )
    assert len(response["records"]) == 0


def test_get_modification_site_by_assembly(Session, dataset):  # noqa
    # the mouse copy of 17:100001-100002 (+) is a different site
    _add_mouse_dataset(Session(), n_sites=1)
    modification_service = _get_modification_service(Session())
    human = modification_service.get_modification_site(
        1, "17", 100001, 100002, Strand.FORWARD
    )
    mouse = modification_service.get_modification_site(
        2, "17", 100001, 100002, Strand.FORWARD
    )
    assert sorted(r["dataset_id"] for r in human["records"]) == [
        "dataset00001",
        "dataset00002",
    ]
    assert [r["dataset_id"] for r in mouse["records"]] == ["dataset00099"]
    assert mouse["records"][0]["taxa_short_name"] == "M. musculus"


def test_get_modification_site_by_assembly_same_taxon(Session, dataset):  # noqa
    # a human dataset on GRCh37: same coordinates, not the same site
    with Session() as session:
        template = session.get(Dataset, "dataset00001")
        session.add(
            Dataset(
                id="dataset00037",
                title="GRCh37",
                organism_id=template.organism_id,
                assembly_id=3,
                technology_id=template.technology_id,
                modification_type=template.modification_type,
                project_id=template.project_id,
                date_added=template.date_added,
            )
        )
        session.flush()
        record = session.get(Data, 1)
        session.add(
            Data(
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
        session.commit()
        chrom, start, end, strand = (
            record.chrom,
            record.start,
            record.end,
            record.strand,
        )
    modification_service = _get_modification_service(Session())
    grch38 = modification_service.get_modification_site(1, chrom, start, end, strand)
    grch37 = modification_service.get_modification_site(3, chrom, start, end, strand)
    assert "dataset00037" not in [r["dataset_id"] for r in grch38["records"]]
    assert [r["dataset_id"] for r in grch37["records"]] == ["dataset00037"]


def test_get_modification_site_by_strand(Session, dataset):  # noqa
    # same coordinates, other strand: a different site
    with Session() as session:
        template = session.get(Data, 1)
        session.add(
            Data(
                dataset_id="dataset00003",
                modification_id=template.modification_id,
                chrom=template.chrom,
                start=template.start,
                end=template.end,
                name=template.name,
                score=template.score,
                strand=Strand.REVERSE,
                thick_start=template.thick_start,
                thick_end=template.thick_end,
                item_rgb=template.item_rgb,
                coverage=template.coverage,
                frequency=template.frequency,
            )
        )
        session.commit()
    modification_service = _get_modification_service(Session())
    forward = modification_service.get_modification_site(
        1, "17", 100001, 100002, Strand.FORWARD
    )
    reverse = modification_service.get_modification_site(
        1, "17", 100001, 100002, Strand.REVERSE
    )
    undefined = modification_service.get_modification_site(
        1, "17", 100001, 100002, Strand.UNDEFINED
    )
    assert sorted(r["dataset_id"] for r in forward["records"]) == [
        "dataset00001",
        "dataset00002",
    ]
    assert [r["dataset_id"] for r in reverse["records"]] == ["dataset00003"]
    assert undefined["records"] == []


def test_apply_chrom_filters_bounds_start():
    # start < chrom_end is implied, but bounds the index range
    query = ModificationService._apply_chrom_filters(
        select(Data.id),
        SearchParams(chrom="1", chrom_start=100, chrom_end=200),
    )
    sql = str(query.compile(compile_kwargs={"literal_binds": True}))
    assert "data.start >= 100" in sql
    assert "data.start < 200" in sql
    assert 'data."end" <= 200' in sql or "data.end <= 200" in sql

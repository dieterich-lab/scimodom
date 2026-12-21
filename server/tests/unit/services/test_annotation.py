import pytest
from sqlalchemy import update

from scimodom.database.models import (
    Annotation,
    AnnotationRelease,
    Assembly,
    CurrentAnnotation,
)
from scimodom.services.annotation import AnnotationService
from scimodom.services.annotation.generic import (
    CurrentAnnotationExistsError,
    GenericAnnotationService,
)
from scimodom.utils.specs.enums import AnnotationSource, AnnotationState


class _SourceAnnotationService(GenericAnnotationService):
    """A source that serves no browsable page, cf. GtRNAdb.

    Only get_annotations is exercised here, which is defined on the
    base: this stands in for any source that does not override it.
    """

    def __init__(self, session, source: str):
        self._session = session
        self.ANNOTATION_SOURCE = source

    def _annotate_data_in_database(self, assembly_id: int, dataset_id: str):  # noqa
        pass

    def _create_records(self, annotation, **kwargs):  # noqa
        pass


def _get_annotation_service(Session, sources=(AnnotationSource.ENSEMBL,)):
    session = Session()
    return AnnotationService(
        session=session,
        services_by_annotation_source={
            source: _SourceAnnotationService(session, source.value)
            for source in sources
        },
    )


# catalog


def test_get_annotations(Session, setup):  # noqa
    service = _get_annotation_service(Session)
    assert service.get_annotations() == [
        {
            "id": 1,
            "source": "ensembl",
            "release": "110",
            "archive": "jul2023",
            # the base builds no URL: that is the source's business,
            # cf. EnsemblAnnotationService.get_annotations
            "browse_url": None,
            "assembly_id": 1,
            "assembly_name": "GRCh38",
            "taxa_id": 9606,
            "taxa_name": "Homo sapiens",
            # no dataset
            "state": "ready",
        },
        {
            "id": 2,
            "source": "ensembl",
            "release": "110",
            "archive": "jul2023",
            "browse_url": None,
            "assembly_id": 2,
            "assembly_name": "GRCm38",
            "taxa_id": 10090,
            "taxa_name": "Mus musculus",
            "state": "ready",
        },
    ]


def test_get_annotations_by_taxa(Session, setup):  # noqa
    service = _get_annotation_service(Session)
    assert [row["taxa_id"] for row in service.get_annotations(10090)] == [10090]


def test_get_annotations_spans_every_source(Session, setup):  # noqa
    # each source answers for itself; the facade merges and orders
    service = _get_annotation_service(
        Session, (AnnotationSource.ENSEMBL, AnnotationSource.GTRNADB)
    )
    session = service._session
    session.add(AnnotationRelease(source="gtrnadb", release="19", archive=None))
    session.add(Annotation(id=4, release="19", assembly_id=1, source="gtrnadb"))
    session.flush()
    session.add(CurrentAnnotation(assembly_id=1, source="gtrnadb", annotation_id=4))
    session.commit()

    assert [(row["taxa_id"], row["source"]) for row in service.get_annotations()] == [
        (9606, "ensembl"),
        (9606, "gtrnadb"),
        (10090, "ensembl"),
    ]


def _add_current_gtrnadb_annotation(session):
    session.add(AnnotationRelease(source="gtrnadb", release="19", archive=None))
    session.add(Annotation(id=4, release="19", assembly_id=1, source="gtrnadb"))
    session.flush()
    session.add(CurrentAnnotation(assembly_id=1, source="gtrnadb", annotation_id=4))
    session.commit()


def test_get_annotations_by_source(Session, setup):  # noqa
    # e.g. the source of an RNA type: the assemblies available for it
    service = _get_annotation_service(
        Session, (AnnotationSource.ENSEMBL, AnnotationSource.GTRNADB)
    )
    _add_current_gtrnadb_annotation(service._session)
    result = service.get_annotations(annotation_source=AnnotationSource.GTRNADB)
    assert [(row["assembly_name"], row["source"]) for row in result] == [
        ("GRCh38", "gtrnadb")
    ]
    result = service.get_annotations(
        taxa_id=10090, annotation_source=AnnotationSource.ENSEMBL
    )
    assert [row["assembly_name"] for row in result] == ["GRCm38"]


def test_get_annotations_state(Session, dataset):  # noqa
    # the datasets (WTS) are on GRCh38: its Ensembl annotation is live
    service = _get_annotation_service(
        Session, (AnnotationSource.ENSEMBL, AnnotationSource.GTRNADB)
    )
    _add_current_gtrnadb_annotation(service._session)
    assert [
        (row["assembly_name"], row["source"], row["state"])
        for row in service.get_annotations()
    ] == [
        ("GRCh38", "ensembl", "live"),
        # no tRNA dataset on GRCh38
        ("GRCh38", "gtrnadb", "ready"),
        ("GRCm38", "ensembl", "ready"),
    ]
    live = service.get_annotations(state=AnnotationState.LIVE)
    assert [(row["id"], row["state"]) for row in live] == [(1, "live")]
    ready = service.get_annotations(state=AnnotationState.READY)
    assert [row["id"] for row in ready] == [4, 2]


def test_get_annotations_source_without_archive(Session, setup):  # noqa
    # a source that keeps no per-release archive, cf. GtRNAdb
    service = _get_annotation_service(Session, (AnnotationSource.GTRNADB,))
    session = service._session
    session.add(AnnotationRelease(source="gtrnadb", release="19", archive=None))
    session.add(Annotation(id=4, release="19", assembly_id=1, source="gtrnadb"))
    session.flush()
    session.add(CurrentAnnotation(assembly_id=1, source="gtrnadb", annotation_id=4))
    session.commit()

    row = service.get_annotations()[0]
    assert row["archive"] is None
    assert row["browse_url"] is None


def test_get_annotations_empty_source(Session, setup):  # noqa
    service = _get_annotation_service(Session, (AnnotationSource.GTRNADB,))
    assert service.get_annotations() == []


# add


class _CreatingAnnotationService(_SourceAnnotationService):
    def __init__(self, session, source: str, fail: bool = False):
        super().__init__(session, source)
        self.created: list[tuple[int, str, str]] = []
        self._fail = fail

    def _create_records(self, annotation, **kwargs):  # noqa
        self.created.append(
            (annotation.assembly_id, annotation.source, annotation.release)
        )
        if self._fail:
            raise RuntimeError("download failed")


def _get_creating_service(Session, fail=False):
    return _CreatingAnnotationService(Session(), "ensembl", fail=fail)


def test_add_first_annotation_is_current(Session, setup):  # noqa
    # GRCh37 (id 3) has no annotation; release 111 is new
    service = _get_creating_service(Session)
    assembly = service._session.get_one(Assembly, 3)
    annotation = service.add(assembly, "111", "jan2024")
    assert service.created == [(3, "ensembl", "111")]
    with Session() as session:
        assert session.get_one(AnnotationRelease, ("ensembl", "111")).archive == (
            "jan2024"
        )
        current = session.get_one(CurrentAnnotation, (3, "ensembl"))
        assert current.annotation_id == annotation.id


def test_add_fail_current_annotation_exists(Session, setup):  # noqa
    # GRCh38 (id 1) has 110 as current: replacing it is an upgrade
    service = _get_creating_service(Session)
    assembly = service._session.get_one(Assembly, 1)
    with pytest.raises(CurrentAnnotationExistsError) as exc:
        service.add(assembly, "111", "jan2024")
    assert str(exc.value) == (
        "Assembly 'GRCh38' already has a current ensembl annotation: "
        "use the upgrade instead."
    )
    assert service.created == []
    with Session() as session:
        assert session.get(AnnotationRelease, ("ensembl", "111")) is None
        assert session.get_one(CurrentAnnotation, (1, "ensembl")).annotation_id == 1


@pytest.mark.parametrize("has_records", [True, False])
def test_add_left_over_annotation_is_reused(
    Session, setup, mocker, has_records
):  # noqa
    # e.g. from a previous attempt: 109 (id 3) on GRCh37, not current
    service = _get_creating_service(Session)
    service._session.execute(update(Annotation).filter_by(id=3).values(assembly_id=3))
    service._session.commit()
    mocker.patch.object(service, "_has_records", return_value=has_records)
    assembly = service._session.get_one(Assembly, 3)
    annotation = service.add(assembly, "109", "feb2023")
    assert annotation.id == 3
    assert service.created == ([] if has_records else [(3, "ensembl", "109")])
    with Session() as session:
        assert session.get_one(CurrentAnnotation, (3, "ensembl")).annotation_id == 3


def test_add_fail_archive(Session, setup):  # noqa
    service = _get_creating_service(Session)
    assembly = service._session.get_one(Assembly, 3)
    with pytest.raises(ValueError) as exc:
        service.add(assembly, "110", "may2024")
    assert str(exc.value) == (
        "Release '110' of ensembl is served from 'jul2023', not 'may2024'."
    )
    assert service.created == []


def test_add_fail_nothing_is_added(Session, setup):  # noqa
    service = _get_creating_service(Session, fail=True)
    assembly = service._session.get_one(Assembly, 3)
    with pytest.raises(RuntimeError):
        service.add(assembly, "111", "jan2024")
    with Session() as session:
        assert session.get(AnnotationRelease, ("ensembl", "111")) is None
        assert session.query(Annotation).filter_by(assembly_id=3).count() == 0
        assert session.get(CurrentAnnotation, (3, "ensembl")) is None

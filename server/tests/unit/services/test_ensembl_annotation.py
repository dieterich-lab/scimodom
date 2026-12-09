from pathlib import Path
from posixpath import join as urljoin

import pytest
from sqlalchemy import select, update

from scimodom.database.models import (
    AnnotationRelease,
    Annotation,
    CurrentAnnotation,
    Assembly,
    CurrentAssembly,
    GenomicAnnotation,
)
from scimodom.services.annotation import (
    EnsemblAnnotationService,
    AnnotationNotFoundError,
    AnnotationVersionError,
    IntergenicIdError,
)
from scimodom.services.ensembl import EnsemblAssemblyClient
from tests.mocks.web import MockWebService
from tests.mocks.enums import MockEnsembl


class MockDataService:
    def __init__(self):
        pass

    def get_modification_by_dataset(self, datasets):  # noqa
        pass


class MockBedToolsService:
    def __init__(self):  # noqa
        pass

    def ensembl_to_bed_features(self, annotation_path, chrom_file, features):  # noqa
        pass

    def annotate_data_using_ensembl(
        self, annotation_path, features, records, intergenic_id
    ):  # noqa
        pass

    def get_ensembl_annotation_records(
        self, annotation_path, annotation_id, intergenic_feature, intergenic_id=None
    ):  # noqa
        pass


class MockExternalService:
    def __init__(self):
        pass


class MockGeneService:
    def update_gene_cache(selfselection_id: int):  # moqa
        pass


def _mock_organism_and_assembly(taxa_id):
    if taxa_id == 9606:
        return "Homo sapiens", "Homo_sapiens", "GRCh38"
    return "Mus musculus", "Mus_musculus", "GRCm38"


class MockFileService:
    @staticmethod
    def get_annotation_dir(taxa_id, assembly_name=None):
        _, name, current_assembly = _mock_organism_and_assembly(taxa_id)
        if assembly_name is None:
            assembly_name = current_assembly
        return Path("/data", "annotation", name, assembly_name)

    @classmethod
    def get_annotation_release_dir(cls, taxa_id, source, release, assembly_name=None):
        return Path(
            cls.get_annotation_dir(taxa_id, assembly_name=assembly_name),
            source,
            str(release),
        )


class MockAssemblyService:
    @staticmethod
    def get_organism(taxa_id):
        return _mock_organism_and_assembly(taxa_id)[0]


def _get_ensembl_annotation_service(
    Session, url_to_result: dict[str, dict] | None = None
):
    return EnsemblAnnotationService(
        session=Session(),
        data_service=MockDataService(),  # noqa
        bedtools_service=MockBedToolsService(),  # noqa
        external_service=MockExternalService(),  # noqa
        web_service=MockWebService(url_to_result),  # noqa
        gene_service=MockGeneService(),  # noqa
        file_service=MockFileService(),  # noqa
        ensembl_client=EnsemblAssemblyClient(MockWebService(url_to_result)),  # noqa
    )


# tests


def test_get_current(Session, setup, mocker):
    service = _get_ensembl_annotation_service(Session)
    annotation = service.get_current(9606)
    assert annotation.release == "110"
    assert annotation.inst_assembly.name == "GRCh38"
    assert annotation.inst_assembly.taxa_id == 9606
    assert annotation.source == "ensembl"


def test_get_annotation_any_release(Session, setup, mocker):
    # the annotation row states which release an annotation is; it is
    # no longer checked against a global one, which is what forced
    # every organism into lockstep. A second release on the same
    # assembly is what an annotation-only upgrade produces.
    with Session() as session, session.begin():
        session.add(
            AnnotationRelease(source="ensembl", release="111", archive="jan2024")
        )
        session.execute(
            update(Annotation).where(Annotation.id == 1).values(release="111")
        )
    service = _get_ensembl_annotation_service(Session)
    annotation = service.get_current(9606)
    assert annotation.release == "111"
    assert annotation.inst_assembly.name == "GRCh38"


def test_get_annotation_fail(Session):
    service = _get_ensembl_annotation_service(Session)
    with pytest.raises(AnnotationNotFoundError) as exc:
        service.get_current(9606)
    assert (str(exc.value)) == "No such ensembl annotation for taxonomy ID: 9606."
    assert exc.type == AnnotationNotFoundError


def test_get_release_path(Session, setup, mocker):
    service = _get_ensembl_annotation_service(Session)
    annotation = service.get_current(9606)
    release_path = service.get_release_path(annotation)
    # the source is part of the path, cf. uq_annotation_rtv
    expected_release_path = Path(
        "/data", "annotation", "Homo_sapiens", "GRCh38", "ensembl", "110"
    )
    assert release_path == expected_release_path


def test_has_records(Session, setup, mocker):
    with Session() as session, session.begin():
        genomic_annotation = GenomicAnnotation(
            id="ENSG00000000001", annotation_id=1, name="A", biotype="protein_coding"
        )
        session.add(genomic_annotation)
    service = _get_ensembl_annotation_service(Session)
    annotation = service.get_current(9606)
    assert service._has_records(annotation)


def test_get_intergenic_id(Session, setup, mocker):
    with Session() as session, session.begin():
        session.add_all(
            [
                GenomicAnnotation(
                    id="ENSG00000000001",
                    annotation_id=1,
                    name="A",
                    biotype="protein_coding",
                ),
                GenomicAnnotation(id="FBgIntergenic", annotation_id=1),
            ]
        )
    service = _get_ensembl_annotation_service(Session)
    annotation = service.get_current(9606)
    # the stored name is kept, whatever the gene identifiers
    assert service.get_intergenic_id(annotation) == "FBgIntergenic"


def test_get_intergenic_id_missing(Session, setup, mocker):
    service = _get_ensembl_annotation_service(Session)
    annotation = service.get_current(9606)
    with pytest.raises(IntergenicIdError, match="found 0"):
        service.get_intergenic_id(annotation)


def test_get_intergenic_id_ambiguous(Session, setup, mocker):
    with Session() as session, session.begin():
        session.add_all(
            [
                GenomicAnnotation(id="ENSIntergenic", annotation_id=1),
                GenomicAnnotation(id="ENSMUSIntergenic", annotation_id=1),
            ]
        )
    service = _get_ensembl_annotation_service(Session)
    annotation = service.get_current(9606)
    with pytest.raises(IntergenicIdError, match="found 2"):
        service.get_intergenic_id(annotation)


def test_has_records_is_false_without_them(Session, setup, mocker):
    service = _get_ensembl_annotation_service(Session)
    annotation = service.get_current(9606)
    assert not service._has_records(annotation)


def test_ensembl_annotation_paths(Session, setup, mocker):
    mocker.patch("scimodom.services.ensembl.Ensembl", MockEnsembl)
    service = _get_ensembl_annotation_service(Session)
    annotation = service.get_current(9606)
    release_path = service.get_release_path(annotation)
    annotation_file, urls = service._get_annotation_paths(annotation, release_path)
    expected_annotation_file = service.ANNOTATION_FILE(
        organism="Homo_sapiens", assembly="GRCh38", release="110", fmt="gtf"
    )
    expected_annotation_path = Path(
        "/data",
        "annotation",
        "Homo_sapiens",
        "GRCh38",
        "ensembl",
        "110",
        expected_annotation_file,
    )
    expected_url = urljoin(
        MockEnsembl.FTP.value,
        "release-110",
        "gtf",
        "homo_sapiens",
        expected_annotation_file,
    )
    assert annotation_file == expected_annotation_path
    # Ensembl Genomes release (110 - 53) as fallback
    assert urls == [expected_url, expected_url.replace(".110.chr.", ".57.chr.")]


def test_release_path_follows_the_annotation_not_the_current_assembly(
    Session, setup, mocker
):
    # the whole point of the FK: an annotation on an assembly that is
    # no longer current still resolves to its own directory
    with Session() as session, session.begin():
        # GRCh37 (id 3) is not the current assembly
        session.execute(
            update(Annotation).where(Annotation.release == "109").values(assembly_id=3)
        )
    service = _get_ensembl_annotation_service(Session)
    current = service.get_current(9606)
    assert current.release == "110"
    assert service.get_release_path(current) == Path(
        "/data", "annotation", "Homo_sapiens", "GRCh38", "ensembl", "110"
    )
    old_annotation = service._session.execute(
        select(Annotation).where(Annotation.release == "109")
    ).scalar_one()
    assert service.get_release_path(old_annotation) == Path(
        "/data", "annotation", "Homo_sapiens", "GRCh37", "ensembl", "109"
    )


def test_current_annotation_is_read_on_each_access(Session, setup):
    # an upgrade moves the pointer; a service built once at start-up
    # must not keep handing out the annotation it saw then
    service = _get_ensembl_annotation_service(Session)
    assert service.get_current(9606).release == "110"
    service._session.execute(
        update(CurrentAnnotation)
        .where(CurrentAnnotation.taxa_id == 9606)
        .values(annotation_id=3)
    )
    service._session.commit()
    # same service instance, no rebuild
    assert service.get_current(9606).release == "109"


# catalog


def test_get_annotations(Session, setup):  # noqa
    service = _get_ensembl_annotation_service(Session)
    assert service.get_annotations() == [
        {
            "id": 1,
            "source": "ensembl",
            "release": "110",
            "archive": "jul2023",
            "browse_url": "https://jul2023.archive.ensembl.org/Homo_sapiens",
            "assembly_id": 1,
            "assembly_name": "GRCh38",
            "taxa_id": 9606,
            "taxa_name": "Homo sapiens",
        },
        {
            "id": 2,
            "source": "ensembl",
            "release": "110",
            "archive": "jul2023",
            "browse_url": "https://jul2023.archive.ensembl.org/Mus_musculus",
            "assembly_id": 2,
            "assembly_name": "GRCm38",
            "taxa_id": 10090,
            "taxa_name": "Mus musculus",
        },
    ]


def test_get_annotations_by_taxa(Session, setup):  # noqa
    service = _get_ensembl_annotation_service(Session)
    assert [row["taxa_id"] for row in service.get_annotations(10090)] == [10090]


def test_get_annotations_excludes_superseded(Session, setup):  # noqa
    # the fixture holds a release 109 annotation of a past version;
    # it has no data in the database and must not be reported
    service = _get_ensembl_annotation_service(Session)
    assert [row["release"] for row in service.get_annotations()] == ["110", "110"]


def test_get_annotations_follows_the_current_annotation(Session, setup):  # noqa
    # an annotation-only upgrade retires release 110 for release 109:
    # the catalog reports the new release and its archive, without
    # the service being rebuilt
    service = _get_ensembl_annotation_service(Session)
    assert service.get_annotations(9606)[0]["release"] == "110"
    # an upgrade moves the pointer rather than rewriting the rows
    service._session.execute(
        update(CurrentAnnotation)
        .where(CurrentAnnotation.taxa_id == 9606)
        .values(annotation_id=3)
    )
    service._session.commit()
    row = service.get_annotations(9606)[0]
    assert row["release"] == "109"
    assert row["browse_url"] == "https://feb2023.archive.ensembl.org/Homo_sapiens"


def test_get_annotations_without_archive(Session, setup):  # noqa
    # a release with no archive recorded: there is no page to link to
    service = _get_ensembl_annotation_service(Session)
    service._session.execute(
        update(AnnotationRelease)
        .where(AnnotationRelease.release == "110")
        .values(archive=None)
    )
    service._session.commit()
    row = service.get_annotations(9606)[0]
    assert row["archive"] is None
    assert row["browse_url"] is None


# set-up of a new taxon

REST = {
    "https://jul2023.rest.ensembl.org/info/data": {"releases": [110]},
    "https://jul2023.rest.ensembl.org/info/assembly/mus_musculus": {
        "default_coord_system_version": "GRCm38"
    },
}


def _no_current_mouse_annotation(service):
    session = service._session
    session.delete(session.get(CurrentAnnotation, (10090, "ensembl")))
    session.commit()


def _mouse_assembly(service):
    return service._session.get_one(Assembly, 2)


def test_validate_release(Session, setup):  # noqa
    service = _get_ensembl_annotation_service(Session, REST)
    service.validate_release(_mouse_assembly(service), "110", "jul2023")


def test_validate_release_not_served(Session, setup):  # noqa
    service = _get_ensembl_annotation_service(Session, REST)
    with pytest.raises(AnnotationVersionError) as exc:
        service.validate_release(_mouse_assembly(service), "111", "jul2023")
    assert str(exc.value) == (
        "Ensembl archive 'jul2023' serves release(s) [110], but release "
        "'111' was requested."
    )


def test_validate_release_other_assembly(Session, setup):  # noqa
    service = _get_ensembl_annotation_service(
        Session,
        {
            **REST,
            "https://jul2023.rest.ensembl.org/info/assembly/mus_musculus": {
                "default_coord_system_version": "GRCm39"
            },
        },
    )
    with pytest.raises(AnnotationVersionError) as exc:
        service.validate_release(_mouse_assembly(service), "110", "jul2023")
    assert str(exc.value) == (
        "Ensembl release '110' is built on 'GRCm39', "
        "not on the current assembly 'GRCm38'."
    )


def test_get_release(Session, setup):  # noqa
    service = _get_ensembl_annotation_service(Session)
    assert service.get_release("110").archive == "jul2023"
    assert service.get_release("116") is None


def test_add_current_records(Session, setup):  # noqa
    # the release is recorded, the annotation is new
    service = _get_ensembl_annotation_service(Session)
    _no_current_mouse_annotation(service)
    annotation, created = service.add_current_records(10090, "116", "jun2026")
    session = service._session
    release = session.get(AnnotationRelease, ("ensembl", "116"))
    assert release.archive == "jun2026"
    assert (annotation.assembly_id, annotation.release) == (2, "116")
    assert service.get_current(10090).id == annotation.id
    assert created == [
        release,
        annotation,
        session.get(CurrentAnnotation, (10090, "ensembl")),
    ]


def test_add_current_records_existing(Session, setup):  # noqa
    # release and annotation exist: only the pointer is new
    service = _get_ensembl_annotation_service(Session)
    _no_current_mouse_annotation(service)
    annotation, created = service.add_current_records(10090, "110", "jul2023")
    assert annotation.id == 2
    assert created == [service._session.get(CurrentAnnotation, (10090, "ensembl"))]


def test_add_current_records_already_current(Session, setup):  # noqa
    service = _get_ensembl_annotation_service(Session)
    with pytest.raises(AnnotationVersionError) as exc:
        service.add_current_records(10090, "110", "jul2023")
    assert str(exc.value) == ("Taxon '10090' already has a current ensembl annotation.")


def test_add_current_records_no_current_assembly(Session, setup):  # noqa
    service = _get_ensembl_annotation_service(Session)
    _no_current_mouse_annotation(service)
    session = service._session
    session.delete(session.get(CurrentAssembly, 10090))
    session.commit()
    with pytest.raises(AnnotationVersionError) as exc:
        service.add_current_records(10090, "110", "jul2023")
    assert str(exc.value) == "Taxon '10090' has no current assembly: add it first."


def test_discard_current_records(Session, setup):  # noqa
    service = _get_ensembl_annotation_service(Session)
    _no_current_mouse_annotation(service)
    _, created = service.add_current_records(10090, "116", "jun2026")
    service.discard_current_records(created)
    with Session() as session:
        assert session.get(CurrentAnnotation, (10090, "ensembl")) is None
        assert session.get(AnnotationRelease, ("ensembl", "116")) is None
        assert session.query(Annotation).count() == 3


def test_discard_current_records_referenced(Session, setup):  # noqa
    # a record still referenced is not deleted, nor is any other
    service = _get_ensembl_annotation_service(Session)
    _no_current_mouse_annotation(service)
    annotation, created = service.add_current_records(10090, "116", "jun2026")
    session = service._session
    session.add(GenomicAnnotation(id="ENSMUSG1", annotation_id=annotation.id))
    session.commit()
    service.discard_current_records(created)
    with Session() as session:
        assert session.get(CurrentAnnotation, (10090, "ensembl")) is not None
        assert session.get(AnnotationRelease, ("ensembl", "116")) is not None

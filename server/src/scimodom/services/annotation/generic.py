"""Provide a generic class for the annotation service."""

import logging
from abc import ABC, abstractmethod
from collections.abc import Iterable
from pathlib import Path
from typing import Any, ClassVar

from sqlalchemy import Select, func, select
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from scimodom.database.buffer import InsertBuffer
from scimodom.database.models import (
    Annotation,
    AnnotationRelease,
    Assembly,
    CurrentAnnotation,
    DataAnnotation,
    GenomicAnnotation,
    Taxa,
)
from scimodom.services.bedtools import BedToolsService
from scimodom.services.data import DataService
from scimodom.services.external import ExternalService
from scimodom.services.file import FileService
from scimodom.services.gene import GeneService
from scimodom.services.web import WebService

logger = logging.getLogger(__name__)


class AnnotationNotFoundError(Exception):
    """Exception handling for a non-existing Annotation."""


class CurrentAnnotationExistsError(Exception):
    """The assembly already has a current annotation of this source."""

    pass


class UnknownGeneIdError(Exception):
    """Data records annotated with genes that are not in the annotation."""


class GenericAnnotationService(ABC):
    """General utility class to handle annotations.

    :param session: SQLAlchemy ORM session
    :param data_service: Data service instance
    :param bedtools_service: Bedtools service instance
    :param external_service: External service instance
    :param web_service: Web Service instance
    :param file_service: FileService
    """

    ANNOTATION_SOURCE: ClassVar[str]

    def __init__(
        self,
        session: Session,
        data_service: DataService,
        bedtools_service: BedToolsService,
        external_service: ExternalService,
        web_service: WebService,
        gene_service: GeneService,
        file_service: FileService,
    ) -> None:
        self._session = session
        self._data_service = data_service
        self._bedtools_service = bedtools_service
        self._external_service = external_service
        self._web_service = web_service
        self._gene_service = gene_service
        self._file_service = file_service

    @staticmethod
    def _select_current_annotations() -> Select:
        """Select current annotations.

        An annotation is current if its assembly points to it
        (CurrentAnnotation), for its source.

        :return: Query of Annotation, with Assembly joined
        """
        return (
            select(Annotation)
            .join(CurrentAnnotation, CurrentAnnotation.annotation_id == Annotation.id)
            .join(Assembly, Annotation.inst_assembly)
        )

    @abstractmethod
    def _annotate_data_in_database(self, assembly_id: int, dataset_id: str):
        pass

    @abstractmethod
    def _create_records(self, annotation: Annotation, **kwargs: Any) -> None:
        """Download the files of an annotation and add its genes.

        Files are removed on failure; the caller is responsible
        for the transaction.

        :param annotation: Annotation instance
        """

    def get_current(self, assembly_id: int) -> Annotation:
        """Retrieve the current annotation of an assembly.

        :param assembly_id: Assembly ID
        :raise AnnotationNotFoundError: If the assembly has none
        :return: Annotation instance
        """
        try:
            return self._session.execute(
                self._select_current_annotations().where(
                    Annotation.assembly_id == assembly_id,
                    Annotation.source == self.ANNOTATION_SOURCE,
                )
            ).scalar_one()
        except NoResultFound:
            raise AnnotationNotFoundError(
                f"No current {self.ANNOTATION_SOURCE} annotation "
                f"for assembly ID: {assembly_id}."
            ) from None

    def add(
        self,
        assembly: Assembly,
        release: str,
        archive: str | None = None,
        **kwargs: Any,
    ) -> Annotation:
        """Add the first annotation of this source to an assembly.

        The release is recorded if new. The annotation, its files and
        its genes are created unless they exist (e.g. left over from a
        previous attempt). The annotation becomes current. Replacing a
        current annotation is an upgrade, which this does not do.

        :param assembly: Assembly, which must have its files
        :param release: Release
        :param archive: Archive the release is served from
        :raise CurrentAnnotationExistsError: If the assembly already
        has a current annotation of this source
        :raise ValueError: If the release is known with another archive
        :return: Annotation
        """
        source = self.ANNOTATION_SOURCE
        if self._session.get(CurrentAnnotation, (assembly.id, source)) is not None:
            raise CurrentAnnotationExistsError(
                f"Assembly '{assembly.name}' already has a current {source} "
                "annotation: use the upgrade instead."
            )
        try:
            annotation_release = self._session.get(AnnotationRelease, (source, release))
            if annotation_release is None:
                self._session.add(
                    AnnotationRelease(source=source, release=release, archive=archive)
                )
            elif archive is not None and annotation_release.archive != archive:
                raise ValueError(
                    f"Release '{release}' of {source} is served from "
                    f"'{annotation_release.archive}', not '{archive}'."
                )
            annotation = self._session.execute(
                select(Annotation).filter_by(
                    assembly_id=assembly.id, source=source, release=release
                )
            ).scalar_one_or_none()
            if annotation is None:
                annotation = Annotation(
                    assembly_id=assembly.id, source=source, release=release
                )
                self._session.add(annotation)
                self._session.flush()
            if not self._has_records(annotation):
                self._create_records(annotation, **kwargs)
            self._session.add(
                CurrentAnnotation(
                    assembly_id=assembly.id, source=source, annotation_id=annotation.id
                )
            )
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise
        return annotation

    def get_annotations(
        self,
        taxa_id: int | None = None,
        assembly_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Get all current annotations of this source.

        A source that serves no browsable page for a release leaves
        `browse_url` null, e.g. EnsemblAnnotationService which
        overrides this.

        :param taxa_id: NCBI taxon or None
        :param assembly_id: Assembly ID or None
        :return: JSON array with extended annotations
        """
        query = (
            self._select_current_annotations()
            .add_columns(AnnotationRelease, Assembly, Taxa)
            .join(Taxa, Assembly.inst_taxa)
            .join(AnnotationRelease, Annotation.inst_release)
            .where(Annotation.source == self.ANNOTATION_SOURCE)
        )
        if taxa_id is not None:
            query = query.where(Assembly.taxa_id == taxa_id)
        if assembly_id is not None:
            query = query.where(Assembly.id == assembly_id)
        return [
            {
                "id": row.Annotation.id,
                "source": row.Annotation.source,
                "release": row.Annotation.release,
                "archive": row.AnnotationRelease.archive,
                "browse_url": None,
                "assembly_id": row.Assembly.id,
                "assembly_name": row.Assembly.name,
                "taxa_id": row.Taxa.id,
                "taxa_name": row.Taxa.name,
            }
            for row in self._session.execute(
                query.order_by(Assembly.taxa_id, Assembly.name)
            )
        ]

    def get_release_path(self, annotation: Annotation) -> Path:
        """Construct annotation release path.

        :param annotation: Annotation instance
        :return: Annotation release path
        """
        assembly = annotation.inst_assembly
        return self._file_service.get_annotation_release_dir(
            assembly.taxa_id,
            annotation.source,
            annotation.release,
            assembly_name=assembly.name,
        )

    def annotate_data(
        self,
        assembly_id: int,
        dataset_id: str,
        selection_ids: list[int],
    ) -> None:
        """Wrap data annotation, with the current annotation.

        :param assembly_id: Assembly of the dataset
        :dataset_id: Dataset identifier
        :selection_ids: A list of associated selection identifiers
        """
        self._annotate_data_in_database(assembly_id, dataset_id)
        for selection_id in selection_ids:
            self._gene_service.update_gene_cache(selection_id)

    def _get_gene_ids(self, annotation: Annotation) -> dict[str, int]:
        """Map the gene identifiers of an annotation to their key.

        :param annotation: Annotation instance
        :return: GenomicAnnotation.id by GenomicAnnotation.gene_id
        """
        return {
            gene_id: id_
            for gene_id, id_ in self._session.execute(
                select(GenomicAnnotation.gene_id, GenomicAnnotation.id).where(
                    GenomicAnnotation.annotation_id == annotation.id
                )
            )
        }

    def _add_data_annotations(
        self, annotation: Annotation, records: Iterable[Any]
    ) -> None:
        """Add DataAnnotation entries, given by gene identifier.

        Every gene must be one of the annotation: records annotated
        with others are not added, and an exception lists them. The
        caller is responsible for the transaction.

        :param annotation: Annotation the records were annotated with
        :param records: Records with gene_id, data_id, and feature
        :raise UnknownGeneIdError: If a gene is not in the annotation
        """
        gene_ids = self._get_gene_ids(annotation)
        unknown: set[str] = set()
        with InsertBuffer[DataAnnotation](self._session) as buffer:
            for record in records:
                genomic_annotation_id = gene_ids.get(record.gene_id)
                if genomic_annotation_id is None:
                    unknown.add(record.gene_id)
                    continue
                buffer.queue(
                    DataAnnotation(
                        data_id=record.data_id,
                        genomic_annotation_id=genomic_annotation_id,
                        feature=record.feature,
                    )
                )
            if unknown:
                listed = ", ".join(sorted(unknown)[:10])
                more = f" (and {len(unknown) - 10} more)" if len(unknown) > 10 else ""
                raise UnknownGeneIdError(
                    f"Genes not in annotation '{annotation.id}': {listed}{more}."
                )

    def _has_records(self, annotation: Annotation) -> bool:
        """Check if records exist for this annotation.

        The annotation table does not record the state of an annotation.
        This function asserts if the annotation has been set up
        by checking if the database contains GenomicAnnotation
        records for it, which are created by `add`.
        It is what makes the latter idempotent, so that re-running
        it does not duplicate records.

        :param annotation: Annotation instance
        :return: True if this annotation has genes in the database
        """
        length = self._session.scalar(
            select(func.count())
            .select_from(GenomicAnnotation)
            .filter_by(annotation_id=annotation.id)
        )
        logger.debug(f"Found {length} rows for annotation '{annotation.id}'")
        return length > 0

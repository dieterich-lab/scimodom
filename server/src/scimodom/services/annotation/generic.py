"""Provide a generic class for the annotation service."""

import logging
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, ClassVar

from sqlalchemy import func, select
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from scimodom.database.database import Base
from scimodom.database.models import (
    Annotation,
    AnnotationRelease,
    Assembly,
    CurrentAnnotation,
    CurrentAssembly,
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


class AnnotationVersionError(Exception):
    """Exception handling for a release that does not match.

    E.g. not served by the source, not built on the current assembly,
    or not the current annotation.
    """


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

    @property
    def _is_current(self) -> ColumnElement[bool]:
        """Filter query for the current annotations.

        This is read from the database by each query (not cached).

        :return: column-oriented SQL expression, True if
        current_annotation points to the annotation, False otherwise
        """
        return Annotation.id.in_(select(CurrentAnnotation.annotation_id))

    @abstractmethod
    def _annotate_data_in_database(self, taxa_id: int, dataset_id: str):
        pass

    @abstractmethod
    def validate_release(self, assembly: Assembly, release: str, archive: str) -> None:
        """Check with the source that it serves a release on an assembly.

        Read only.

        :param assembly: Assembly the release must be built on
        :param release: Release of the source
        :param archive: Where the source serves the release
        :raise AnnotationVersionError: If the release does not match
        """
        pass

    def get_current(self, taxa_id: int) -> Annotation:
        """Retrieve the current annotation of a taxon for this source.

        :param taxa_id: NCBI taxon
        :raise: AnnotationNotFoundError
        :return: Annotation instance
        """
        source = self.ANNOTATION_SOURCE
        try:
            return self._session.execute(
                select(Annotation)
                .join(Assembly, Annotation.inst_assembly)
                .where(
                    self._is_current,
                    Assembly.taxa_id == taxa_id,
                    Annotation.source == source,
                )
            ).scalar_one()
        except NoResultFound:
            raise AnnotationNotFoundError(
                f"No such {source} annotation for taxonomy ID: {taxa_id}."
            )

    def get_release(self, release: str) -> AnnotationRelease | None:
        """Get a release of this source, if recorded.

        :param release: Release of this source
        :return: Release record, or None
        """
        return self._session.get(AnnotationRelease, (self.ANNOTATION_SOURCE, release))

    def add_current_records(
        self,
        taxa_id: int,
        release: str,
        archive: str,
    ) -> tuple[Annotation, list[Base]]:
        """Record the current annotation of a taxon that has none.

        For the set-up of a new taxon: the release and annotation
        records are created if missing, on the current assembly of the
        taxon, and the taxon points to the annotation. The release is
        not validated, cf. validate_release. Changing the current
        annotation of a taxon is an upgrade.

        :param taxa_id: NCBI taxon
        :param release: Release of this source
        :param archive: Where this source serves the release
        :raise AnnotationVersionError: If the taxon has a current
        annotation of this source, or no current assembly
        :return: The annotation, and the records created, cf.
        discard_current_records
        """
        source = self.ANNOTATION_SOURCE
        if self._session.get(CurrentAnnotation, (taxa_id, source)) is not None:
            raise AnnotationVersionError(
                f"Taxon '{taxa_id}' already has a current {source} annotation."
            )
        current_assembly = self._session.get(CurrentAssembly, taxa_id)
        if current_assembly is None:
            raise AnnotationVersionError(
                f"Taxon '{taxa_id}' has no current assembly: add it first."
            )

        created: list[Base] = []
        if self._session.get(AnnotationRelease, (source, release)) is None:
            annotation_release = AnnotationRelease(
                source=source, release=release, archive=archive
            )
            self._session.add(annotation_release)
            created.append(annotation_release)
        assembly_id = current_assembly.assembly_id
        annotation = self._session.execute(
            select(Annotation).filter_by(
                assembly_id=assembly_id, source=source, release=release
            )
        ).scalar_one_or_none()
        if annotation is None:
            annotation = Annotation(
                assembly_id=assembly_id, source=source, release=release
            )
            self._session.add(annotation)
            self._session.flush()
            created.append(annotation)
        current = CurrentAnnotation(
            taxa_id=taxa_id, source=source, annotation_id=annotation.id
        )
        self._session.add(current)
        created.append(current)
        self._session.commit()
        return annotation, created

    def discard_current_records(self, records: list[Base]) -> None:
        """Delete records, e.g. after a failed set-up.

        Records are deleted in reverse order of creation, in one
        transaction. If one cannot be deleted, e.g. it is referenced,
        none is, and a warning is logged. Never raises, not to lose
        the original error.

        :param records: Records, as returned by add_current_records
        """
        try:
            self._session.rollback()
            for record in reversed(records):
                self._session.delete(record)
                self._session.flush()
            self._session.commit()
        except Exception:
            self._session.rollback()
            logger.warning(
                "Failed to remove annotation records. Check the database!",
                exc_info=True,
            )

    def get_annotations(
        self,
        taxa_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Get all current annotations of this source.

        A source that serves no browsable page for a release leaves
        `browse_url` null, e.g. EnsemblAnnotationService which
        overrides this.

        :param taxa_id: NCBI taxon or None
        :return: JSON array with extended annotations
        """
        query = (
            select(Annotation, AnnotationRelease, Assembly, Taxa)
            .join(Assembly, Annotation.inst_assembly)
            .join(Taxa, Assembly.inst_taxa)
            .join(AnnotationRelease, Annotation.inst_release)
            .where(
                self._is_current,
                Annotation.source == self.ANNOTATION_SOURCE,
            )
        )
        if taxa_id is not None:
            query = query.where(Assembly.taxa_id == taxa_id)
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
            for row in self._session.execute(query.order_by(Assembly.taxa_id))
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
        taxa_id: int,
        dataset_id: str,
        selection_ids: list[int],
    ) -> None:
        """Wrap data annotation.

        :param taxa_id: NCBI taxon
        :dataset_id: Dataset identifier
        :selection_ids: A list of associated selection identifiers
        """
        self._annotate_data_in_database(taxa_id, dataset_id)
        for selection_id in selection_ids:
            self._gene_service.update_gene_cache(selection_id)

    def _has_records(self, annotation: Annotation) -> bool:
        """Check if records exist for this annotation.

        The annotation table does not record the state of an annotation.
        This function asserts if the annotation has been set up
        by checking if the database contains GenomicAnnotation
        records for it, which are created by `create_current`.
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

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
    AssemblyVersion,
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

        An annotation is current if an assembly points to it
        (CurrentAnnotation). Until assemblies are no longer versioned,
        only the current assembly of a taxon is considered.

        :return: Query of Annotation, with Assembly joined
        """
        return (
            select(Annotation)
            .join(CurrentAnnotation, CurrentAnnotation.annotation_id == Annotation.id)
            .join(Assembly, Annotation.inst_assembly)
            .join(AssemblyVersion, Assembly.version == AssemblyVersion.version_num)
        )

    @abstractmethod
    def _annotate_data_in_database(self, taxa_id: int, dataset_id: str):
        pass

    def get_current_by_taxa_and_source(
        self,
        taxa_id: int,
        source: str,
    ) -> Annotation:
        """Retrieve the current annotation of a taxon by source.

        :param taxa_id: NCBI taxon
        :param source: Annotation source
        :raise: AnnotationNotFoundError
        :return: Annotation instance
        """
        try:
            return self._session.execute(
                self._select_current_annotations().where(
                    Assembly.taxa_id == taxa_id,
                    Annotation.source == source,
                )
            ).scalar_one()
        except NoResultFound:
            raise AnnotationNotFoundError(
                f"No such {source} annotation for taxonomy ID: {taxa_id}."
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
            self._select_current_annotations()
            .add_columns(AnnotationRelease, Assembly, Taxa)
            .join(Taxa, Assembly.inst_taxa)
            .join(AnnotationRelease, Annotation.inst_release)
            .where(Annotation.source == self.ANNOTATION_SOURCE)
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

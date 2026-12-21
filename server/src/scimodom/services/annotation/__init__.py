"""Package to handle annotations."""

import logging
from functools import cache
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from scimodom.database.database import get_session
from scimodom.database.models import (
    Annotation,
    AnnotationRelease,
    Assembly,
    Modification,
    RNAType,
    Selection,
)
from scimodom.services.annotation.ensembl import (
    EnsemblAnnotationService,
    IntergenicIdError,
)
from scimodom.services.annotation.generic import (
    AnnotationNotFoundError,
    CurrentAnnotationExistsError,
    GenericAnnotationService,
    UnknownGeneIdError,
)
from scimodom.services.annotation.gtrnadb import GtRNAdbAnnotationService
from scimodom.services.bedtools import get_bedtools_service
from scimodom.services.data import get_data_service
from scimodom.services.ensembl import get_ensembl_assembly_client
from scimodom.services.external import get_external_service
from scimodom.services.file import get_file_service
from scimodom.services.gene import get_gene_service
from scimodom.services.web import get_web_service
from scimodom.utils.specs.enums import AnnotationSource, AnnotationState

logger = logging.getLogger(__name__)


__all__ = [
    "AnnotationNotFoundError",
    "CurrentAnnotationExistsError",
    "IntergenicIdError",
    "UnknownGeneIdError",
]


# TODO MS14
# defined independently from scalars(select(RNAType)).all()
RNA_TYPE_TO_ANNOTATION_SOURCE_MAP = {
    "WTS": AnnotationSource.ENSEMBL,
    "tRNA": AnnotationSource.GTRNADB,
}

# TODO MS14 cf. #149
BIOTYPES = {
    "IG_C_gene": "Ig coding",
    "IG_D_gene": "Ig coding",
    "IG_J_gene": "Ig coding",
    "IG_J_pseudogene": "Pseudogene",
    "IG_V_gene": "Ig coding",
    "IG_V_pseudogene": "Pseudogene",
    "IG_gene": "Ig coding",
    "IG_pseudogene": "Pseudogene",
    "LRG_gene": "LRG",
    "Mt_rRNA": "ncRNA",
    "Mt_tRNA": "ncRNA",
    "Mt_tRNA_pseudogene": "Pseudogene",
    "RNA-Seq_gene": "Undefined",
    "TEC": "TEC",
    "TR_gene": "TcR coding",
    "TR_pseudogene": "Pseudogene",
    "ambiguous_orf": "lncRNA",
    "cdna_update": "Undefined",
    "cDNA": "Undefined",
    "disrupted_domain": "Pseudogene",
    "EST": "Undefined",
    "lincRNA": "lncRNA",
    "miRNA": "ncRNA",
    "miRNA_pseudogene": "Pseudogene",
    "misc_RNA": "ncRNA",
    "misc_RNA_pseudogene": "Pseudogene",
    "ncRNA": "ncRNA",
    "non_coding": "lncRNA",
    "nonsense_mediated_decay": "NMD coding",
    "polymorphic_pseudogene": "Pseudogene",
    "processed_pseudogene": "Pseudogene",
    "processed_transcript": "lncRNA",
    "protein_coding": "Protein coding",
    "pseudogene": "Pseudogene",
    "rRNA": "ncRNA",
    "rRNA_pseudogene": "Pseudogene",
    "retained_intron": "lncRNA",
    "scRNA_pseudogene": "Pseudogene",
    "snRNA": "ncRNA",
    "snRNA_pseudogene": "Pseudogene",
    "snlRNA": "ncRNA",
    "snoRNA": "ncRNA",
    "snoRNA_pseudogene": "Pseudogene",
    "tRNA": "ncRNA",
    "tRNA_pseudogene": "Pseudogene",
    "transcribed_processed_pseudogene": "Pseudogene",
    "transcribed_unprocessed_pseudogene": "Pseudogene",
    "unitary_pseudogene": "Pseudogene",
    "unprocessed_pseudogene": "Pseudogene",
    "ncRNA_host": "lncRNA",
    "TR_V_pseudogene": "Pseudogene",
    "TR_V_gene": "TcR coding",
    "IG_C_pseudogene": "Pseudogene",
    "TR_C_gene": "TcR coding",
    "TR_J_gene": "TcR coding",
    "protein_coding_in_progress": "Undefined",
    "IG_M_gene": "Ig coding",
    "IG_Z_gene": "Ig coding",
    "3prime_overlapping_ncRNA": "lncRNA",
    "antisense_RNA": "lncRNA",
    "scRNA": "ncRNA",
    "RNase_MRP_RNA": "ncRNA",
    "RNase_P_RNA": "ncRNA",
    "telomerase_RNA": "ncRNA",
    "sense_intronic": "lncRNA",
    "sense_overlapping": "lncRNA",
    "TR_D_gene": "TcR coding",
    "TR_J_pseudogene": "Pseudogene",
    "ncbi_pseudogene": "Pseudogene",
    "non_stop_decay": "NSD coding",
    "pre_miRNA": "ncRNA",
    "tmRNA": "ncRNA",
    "SRP_RNA": "ncRNA",
    "ribozyme": "lncRNA",
    "ncRNA_pseudogene": "Pseudogene",
    "IG_LV_gene": "Ig coding",
    "translated_processed_pseudogene": "Pseudogene",
    "nontranslating_CDS": "Other coding",
    "translated_unprocessed_pseudogene": "Pseudogene",
    "mRNA": "Protein coding",
    "artifact": "Undefined",
    "class_I_RNA": "ncRNA",
    "class_II_RNA": "ncRNA",
    "known_ncRNA": "ncRNA",
    "transcribed_unitary_pseudogene": "Pseudogene",
    "piRNA": "ncRNA",
    "scaRNA": "ncRNA",
    "sRNA": "ncRNA",
    "antitoxin": "lncRNA",
    "macro_lncRNA": "lncRNA",
    "IG_D_pseudogene": "Pseudogene",
    "guide_RNA": "ncRNA",
    "Y_RNA": "ncRNA",
    "transposable_element": "Undefined",
    "bidirectional_promoter_lncRNA": "lncRNA",
    "unknown_likely_coding": "Other coding",
    "lncRNA": "lncRNA",
    "aligned_transcript": "Undefined",
    "antisense": "lncRNA",
    "vault_RNA": "ncRNA",
    "rnaseq_putative_cds": "Other coding",
    "transcribed_pseudogene": "Pseudogene",
    "other": "Undefined",
    "pseudogene_with_CDS": "Pseudogene",
    "misc_non_coding": "ncRNA",
    "miRNA_primary_transcript": "ncRNA",
    "protein_coding_CDS_not_defined": "lncRNA",
    "protein_coding_LoF": "LoF coding",
}


class AnnotationService:
    """Utility class to handle annotations.

    :param session: SQLAlchemy ORM session
    :param data_service: Data service instance
    :param bedtools_service: Bedtools service instance
    :param external_service: External service instance
    :param DATA_PATH: Path to data
    :param ANNOTATION_PATH: Subpath to annotation
    :param CACHE_PATH: Path to gene cache
    """

    def __init__(
        self,
        session: Session,
        services_by_annotation_source: dict[
            AnnotationSource,
            GenericAnnotationService,
        ],
    ) -> None:
        self._session = session
        self._services_by_annotation_source = services_by_annotation_source

    @staticmethod
    def get_annotation_source(rna_type: str) -> AnnotationSource:
        if rna_type not in RNA_TYPE_TO_ANNOTATION_SOURCE_MAP:
            raise NotImplementedError
        return RNA_TYPE_TO_ANNOTATION_SOURCE_MAP[rna_type]

    def check_annotation_source(
        self, annotation_source: AnnotationSource, modification_ids: list[int]
    ) -> bool:
        rna_types = (
            self._session.execute(
                select(RNAType.id)
                .distinct()
                .join(Modification, RNAType.modifications)
                .where(Modification.id.in_(modification_ids))
            )
            .scalars()
            .all()
        )
        if len(rna_types) > 1:
            return False
        return RNA_TYPE_TO_ANNOTATION_SOURCE_MAP[rna_types[0]] == annotation_source

    def get_features(
        self, annotation_source: AnnotationSource
    ) -> dict[str, dict[str, str]]:
        return self._services_by_annotation_source[annotation_source].FEATURES

    def get_current(
        self, annotation_source: AnnotationSource, assembly_id: int
    ) -> Annotation:
        """Retrieve the current annotation of an assembly for source.

        :param annotation_source: Annotation source
        :param assembly_id: Assembly ID
        :raise: AnnotationNotFoundError
        :return: Annotation (by source) of the assembly
        """
        return self._services_by_annotation_source[annotation_source].get_current(
            assembly_id
        )

    def get_release(
        self, annotation_source: AnnotationSource, release: str
    ) -> AnnotationRelease | None:
        """Retrieve a recorded release of a source.

        :param annotation_source: Annotation source
        :param release: Release
        :return: Annotation release, or None if not recorded
        """
        return self._session.get(AnnotationRelease, (annotation_source.value, release))

    def add(
        self,
        annotation_source: AnnotationSource,
        assembly: Assembly,
        release: str,
        archive: str | None = None,
        **kwargs,
    ) -> Annotation:
        """Add the first annotation of a source to an assembly.

        Cf. GenericAnnotationService.add: it becomes current, and the
        assembly must have no current annotation of this source.

        :param annotation_source: Annotation source
        :param assembly: Assembly
        :param release: Release
        :param archive: Archive the release is served from
        :return: Annotation
        """
        return self._services_by_annotation_source[annotation_source].add(
            assembly, release, archive, **kwargs
        )

    def annotate_data(
        self,
        assembly_id: int,
        annotation_source: AnnotationSource,
        dataset_id: str,
        selection_ids: list[int],
    ):
        self._services_by_annotation_source[annotation_source].annotate_data(
            assembly_id, dataset_id, selection_ids
        )

    def get_annotations(
        self,
        taxa_id: int | None = None,
        assembly_id: int | None = None,
        annotation_source: AnnotationSource | None = None,
        state: AnnotationState | None = None,
    ) -> list[dict[str, Any]]:
        """Get the current annotations.

        Each source answers for itself, cf.
        GenericAnnotationService.get_annotations, so that what is
        source-specific stays with the source. The state and the
        order are imposed here, as they are across sources.

        An assembly takes records of an RNA type once it has a current
        annotation for its source: the current annotations of a source
        are the assemblies available for that RNA type.

        :param taxa_id: Taxonomy ID, or None for every organism
        :param assembly_id: Assembly ID, or None for every assembly
        :param annotation_source: Source, or None for every source
        :param state: State, or None for every state
        :return: Annotations, each with its state
        """
        services = (
            self._services_by_annotation_source.values()
            if annotation_source is None
            else [self._services_by_annotation_source[annotation_source]]
        )
        live = self._get_live_assembly_sources()
        annotations = []
        for service in services:
            for annotation in service.get_annotations(taxa_id, assembly_id):
                is_live = (annotation["assembly_id"], annotation["source"]) in live
                annotation_state = (
                    AnnotationState.LIVE if is_live else AnnotationState.READY
                )
                if state is None or state == annotation_state:
                    annotations.append({**annotation, "state": annotation_state.value})
        return sorted(
            annotations,
            key=lambda x: (x["taxa_id"], x["assembly_name"], x["source"]),
        )

    def _get_live_assembly_sources(self) -> set[tuple[int, str]]:
        # (assembly, source) of the selections, i.e. of the data (a
        # selection is created with its first dataset, and removed with
        # its last), the source following from the RNA type
        rows = self._session.execute(
            select(Selection.assembly_id, Modification.rna)
            .distinct()
            .join(Modification, Modification.id == Selection.modification_id)
        )
        return {
            (assembly_id, RNA_TYPE_TO_ANNOTATION_SOURCE_MAP[rna].value)
            for assembly_id, rna in rows
            if rna in RNA_TYPE_TO_ANNOTATION_SOURCE_MAP
        }

    def get_features_by_rna_type(self, rna_type: str) -> list[str]:
        annotation_source = self.get_annotation_source(rna_type)
        features = self.get_features(annotation_source)
        return sorted(
            [*features["conventional"].values(), *features["extended"].values()]
        )


@cache
def get_annotation_service() -> AnnotationService:
    """Instantiate an AnnotationService.

    :return: Annotation service instance
    """
    session = get_session()
    data_service = get_data_service()
    bedtools_service = get_bedtools_service()
    external_service = get_external_service()
    web_service = get_web_service()
    gene_service = get_gene_service()
    file_service = get_file_service()
    return AnnotationService(
        session=session,
        services_by_annotation_source={
            AnnotationSource.ENSEMBL: EnsemblAnnotationService(
                session=session,
                data_service=data_service,
                bedtools_service=bedtools_service,
                external_service=external_service,
                web_service=web_service,
                gene_service=gene_service,
                file_service=file_service,
                ensembl_client=get_ensembl_assembly_client(),
            ),
            AnnotationSource.GTRNADB: GtRNAdbAnnotationService(
                session=session,
                data_service=data_service,
                bedtools_service=bedtools_service,
                external_service=external_service,
                web_service=web_service,
                gene_service=gene_service,
                file_service=file_service,
            ),
        },
    )

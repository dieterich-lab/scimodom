import logging
from collections.abc import Iterable
from csv import DictWriter
from dataclasses import dataclass
from datetime import datetime, timezone
from io import StringIO
from typing import Any, TextIO

from flask import Blueprint, Response
from pydantic import BaseModel

from scimodom.api.helpers import (
    ClientResponseException,
    ValidCoords,
    create_cache_unavailable_response,
    expand_coords_context,
    get_non_negative_int,
    get_optional_list,
    get_optional_non_negative_int,
    get_optional_positive_int,
    get_optional_str,
    get_optional_valid_assembly,
    get_optional_valid_biotypes,
    get_optional_valid_coords,
    get_optional_valid_features,
    get_optional_valid_taxa_id,
    get_response_from_pydantic_object,
    get_valid_assembly,
    get_valid_coords,
    get_valid_rna_type,
    get_valid_selections,
    get_valid_strand,
    get_valid_target_type,
)
from scimodom.database.models import Assembly
from scimodom.services.annotation import AnnotationNotFoundError, AnnotationService
from scimodom.services.bedtools import BedToolsService, get_bedtools_service
from scimodom.services.file import CacheNotAvailableException, get_file_service
from scimodom.services.modification import (
    MultiSortError,
    PageParams,
    SearchParams,
    get_modification_service,
)
from scimodom.utils.dtos.bedtools import Bed6Record
from scimodom.utils.specs.enums import AssemblyFileType, Strand

logger = logging.getLogger(__name__)

modification_api = Blueprint("modification_api", __name__)

FIELDS_TO_CSV_HEADER_MAP = {
    "chrom": "chrom",
    "start": "chromStart",
    "end": "chromEnd",
    "name": "name",
    "score": "score",
    "strand": "strand",
    "coverage": "coverage",
    "frequency": "frequency",
    "dataset_id": "EUFID",
    "tech": "Technology",
    "taxa_id": "Organism",
    "assembly_name": "Assembly",
    "cto": "Cell/Tissue",
    "feature": "Feature",
    "gene_name": "Gene",
    "gene_biotype": "Biotype",
}


class IntersectResponse(BaseModel):
    """DTO for BED6 records."""

    records: list[Bed6Record]


@modification_api.get("/records")
def get_modification_records():
    """Get modifications (data records).

    :param request: The request with search parameters.
    :return: JSON array with modifications incl. selected
    bedRMod fields (data), annotation, etc.
    :statuscode 200: OK
    :statuscode 400: Bad request - invalid request, syntax
    :statuscode 404: Not found - semantic validation
    :statuscode 500: Internal Server Error
    :statuscode 501: Not Implemented (TODO MS14)
    """
    try:
        by_gene = get_optional_str("by") == "gene"
        records = _get_modification_records(by_gene)
    except ClientResponseException as exc:
        return exc.response_tuple

    if get_optional_str("format") == "csv":
        records_as_csv = _get_csv_from_modification_records(records["records"])
        now = datetime.now(timezone.utc)
        file_name = now.strftime("scimodom_search_%Y-%m-%dT%H%M%S.csv")
        return Response(
            response=records_as_csv,
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
        )

    records["records"] = [
        {**r, "strand": r["strand"].value} for r in records["records"]
    ]
    return records


@modification_api.get("/records/count")
def get_modification_records_count():
    """Get count of modifications (data records).

    :param request: The request with (optional) taxaId and assembly;
    both restrict the count (an assembly of another taxon counts 0).
    :return: JSON object with number of records
    :statuscode 200: OK
    :statuscode 400: Bad request - invalid request, syntax
    :statuscode 404: Not found - semantic validation
    :statuscode 500: Internal Server Error
    :statuscode 503: Service Unavailable - cache is being generated
    """
    try:
        taxa_id = get_optional_valid_taxa_id()
        assembly = get_optional_valid_assembly()
    except ClientResponseException as exc:
        return exc.response_tuple
    try:
        count = get_modification_service().get_modification_records_count(
            taxa_id, None if assembly is None else assembly.id
        )
    except CacheNotAvailableException as exc:
        return create_cache_unavailable_response(exc)
    return {"count": count}


@modification_api.get("/sites")
def get_modification_sites():
    """Get modifications per site.

    A site is given by assembly, coordinates, and strand.

    :param request: The request with search parameters.
    :return: JSON object with all metadata associated with
    a modification site.
    :statuscode 200: OK
    :statuscode 400: Bad request - invalid request, syntax
    :statuscode 404: Not found - semantic validation
    :statuscode 500: Internal Server Error
    """
    try:
        assembly = get_valid_assembly()
        coords = get_valid_coords(assembly)
        strand = get_valid_strand()
    except ClientResponseException as exc:
        return exc.response_tuple

    modification_service = get_modification_service()
    records = modification_service.get_modification_site(
        assembly.id, coords.chrom, coords.start, coords.end, strand
    )
    records["records"] = [
        {**r, "strand": r["strand"].value} for r in records["records"]
    ]
    return records


@modification_api.get("/sites/count")
def get_modification_sites_count():
    """Get count of modifications sites.

    :param request: The request with (optional) taxaId and assembly;
    both restrict the count (an assembly of another taxon counts 0).
    :return: JSON object with number of sites
    :statuscode 200: OK
    :statuscode 400: Bad request - invalid request, syntax
    :statuscode 404: Not found - semantic validation
    :statuscode 500: Internal Server Error
    :statuscode 503: Service Unavailable - cache is being generated
    """
    try:
        taxa_id = get_optional_valid_taxa_id()
        assembly = get_optional_valid_assembly()
    except ClientResponseException as exc:
        return exc.response_tuple
    try:
        count = get_modification_service().get_modification_sites_count(
            taxa_id, None if assembly is None else assembly.id
        )
    except CacheNotAvailableException as exc:
        return create_cache_unavailable_response(exc)
    return {"count": count}


@modification_api.get("/sites/context")
def get_modification_site_context():
    """Get sequence context for a modification site.

    :param request: The request with search parameters.
    :statuscode 200: OK
    :statuscode 400: Bad request - invalid request, syntax
    :statuscode 404: Not found - semantic validation
    :statuscode 500: Internal Server Error
    """
    try:
        assembly = get_valid_assembly()
        context = get_non_negative_int("window")
        coords = expand_coords_context(get_valid_coords(assembly), context)
        strand = get_valid_strand()
    except ClientResponseException as exc:
        return exc.response_tuple

    bedtools_service = get_bedtools_service()
    file_service = get_file_service()

    try:
        fasta_file = file_service.get_assembly_file_path(
            assembly.taxa_id,
            file_type=AssemblyFileType.DNA,
            assembly_name=assembly.name,
            chrom=coords.chrom,
        )
        records = _get_bed6_records_from_request(coords, strand)
        seq_file = bedtools_service.getfasta(records, fasta_file, is_strand=True)
        sequence = file_service.read_sequence_context(seq_file)
    except FileNotFoundError:
        logger.warning(
            f"Not implemented for assembly '{assembly.name}': returning empty context!"
        )
        sequence = ""
    return {"context": sequence}


@modification_api.get("/sites/targets")
def get_modification_targets():
    """Get targets affected by a modification.

    Targets can be e.g. miRNA targets or RBP binding sites

    :param request: The request with search parameters.
    :statuscode 200: OK
    :statuscode 400: Bad request - invalid request, syntax
    :statuscode 404: Not found - semantic validation
    :statuscode 500: Internal Server Error
    """
    try:
        with _ModificationContext() as ctx:
            records = ctx.bedtools_service.intersect_bed6_records(
                ctx.records, ctx.stream, is_strand=ctx.is_strand
            )
            return get_response_from_pydantic_object(IntersectResponse(records=records))
    except ClientResponseException as exc:
        return exc.response_tuple


class _ModificationContext:
    @dataclass
    class Ctx:
        bedtools_service: BedToolsService
        records: Iterable[Bed6Record]
        is_strand: bool
        stream: TextIO

    def __init__(self):
        self._target_type = get_valid_target_type()
        self._is_strand = True
        self._assembly = get_valid_assembly()
        self._coords = get_valid_coords(self._assembly)
        self._strand = get_valid_strand()

    def __enter__(self) -> Ctx:
        file_service = get_file_service()
        bedtools_service = get_bedtools_service()
        try:
            self._annotation_targets_file = file_service.open_annotation_targets_file(
                self._assembly.taxa_id,
                self._assembly.name,
                self._target_type,
                chrom=self._coords.chrom,
            )
        except FileNotFoundError:
            logger.warning(
                f"Not implemented for assembly '{self._assembly.name}': "
                "returning empty response!"
            )
            temp_file = bedtools_service.create_temp_file_from_records([], sort=False)
            self._annotation_targets_file = file_service.open_file_for_reading(
                temp_file
            )

        records = _get_bed6_records_from_request(self._coords, self._strand)

        return self.Ctx(
            bedtools_service=bedtools_service,
            records=records,
            stream=self._annotation_targets_file,
            is_strand=self._is_strand,
        )

    def __exit__(self, exc_type, exc_value, traceback):
        self._annotation_targets_file.close()


def _get_bed6_records_from_request(
    coords: ValidCoords,
    strand: Strand,
) -> Iterable[Bed6Record]:
    return [
        Bed6Record(
            chrom=coords.chrom,
            start=coords.start,
            end=coords.end,
            name="-",
            score=1,
            strand=strand,
        )
    ]


def _get_modification_records(by_gene: bool) -> dict[str, Any]:
    modification_service = get_modification_service()

    rna_type = get_valid_rna_type()
    assembly = get_valid_assembly()

    # TODO MS14
    try:
        annotation_source = AnnotationService.get_annotation_source(rna_type)
    except NotImplementedError:
        raise ClientResponseException(501, f"rnaType '{rna_type}' not implemented")

    search_query_params = _get_valid_search_query_params(assembly, by_gene)
    page_query_params = _get_valid_page_query_params()

    try:
        if by_gene:
            return modification_service.get_modification_records_by_gene(
                annotation_source=annotation_source,
                assembly_id=assembly.id,
                search_params=search_query_params,
                page_params=page_query_params,
            )
        modification_id, organism_id, technology_ids = get_valid_selections(assembly)
        return modification_service.get_modification_records_by_selection(
            annotation_source=annotation_source,
            assembly_id=assembly.id,
            modification_id=modification_id,
            organism_id=organism_id,
            technology_ids=technology_ids,
            search_params=search_query_params,
            page_params=page_query_params,
        )
    except MultiSortError as exc:
        raise ClientResponseException(400, str(exc)) from exc
    except AnnotationNotFoundError as exc:
        raise ClientResponseException(
            404, f"No current annotation for assembly '{assembly.name}'"
        ) from exc


def _get_csv_from_modification_records(records):
    as_text = StringIO()
    writer = DictWriter(
        as_text, fieldnames=FIELDS_TO_CSV_HEADER_MAP.values(), dialect="excel"
    )
    writer.writeheader()
    for raw in records:
        cooked = {v: raw[k] for k, v in FIELDS_TO_CSV_HEADER_MAP.items()}
        cooked["strand"] = cooked["strand"].value
        writer.writerow(cooked)
    return as_text.getvalue()


def _get_valid_search_query_params(
    assembly: Assembly,
    by_gene: bool,
) -> SearchParams:
    gene_name = get_optional_str("geneName")
    chrom = get_optional_str("chrom")

    if gene_name is not None and chrom is not None:
        raise ClientResponseException(
            400,
            "Too many parameters: use 'geneName' xor 'chrom'",
        )

    coords = get_optional_valid_coords(assembly, chrom, is_bounded=by_gene)

    if by_gene and gene_name is None and coords.chrom is None:
        raise ClientResponseException(
            400,
            "Missing required parameter: 'geneName' xor 'chrom'",
        )

    return SearchParams(
        gene_name=gene_name,
        biotypes=get_optional_valid_biotypes(),
        features=get_optional_valid_features(),
        chrom=coords.chrom,
        chrom_start=coords.start,
        chrom_end=coords.end,
    )


def _get_valid_page_query_params() -> PageParams:
    return PageParams(
        offset=get_optional_non_negative_int("offset"),
        limit=get_optional_positive_int("limit"),
        sort=get_optional_list("multiSort", str),
    )

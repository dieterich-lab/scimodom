from functools import cache
import logging
from os import makedirs
from pathlib import Path
from typing import Iterable, Sequence, Any, TextIO

import pybedtools  # type: ignore
from pybedtools import BedTool, create_interval_from_list

from scimodom.config import get_config
from scimodom.database.models import Data
from scimodom.utils.dtos.bedtools import (
    Bed6Record,
    EufRecord,
    DataAnnotationRecord,
    GenomicAnnotationRecord,
    IntersectRecord,
    ClosestRecord,
    SubtractRecord,
    ComparisonRecord,
)
from scimodom.utils.specs.enums import Strand
from scimodom.utils.specs.geneids import GeneIdChecker

logger = logging.getLogger(__name__)


class AnnotationFormatError(Exception):
    """Exception handling for change in specifications
    arising from Annotation when performing bedtools
    operations."""

    pass


class BedToolsService:
    def __init__(self, tmp_path):
        makedirs(tmp_path, exist_ok=True)
        pybedtools.helpers.set_tempdir(tmp_path)

    @staticmethod
    def create_temp_file_from_records(
        records: Iterable[Sequence[Any]], sort: bool = True
    ) -> str:
        """Create a bedtool object from records.

        :param records: A iterable over records which can be processed by bedtools
        :type records: Iterable[Sequence[Any]]
        :param sort: sort the result
        :type sort: bool
        :returns: Path to temporary file
        :rtype: str
        """
        bedtool = BedTool(records)
        if sort:
            bedtool = bedtool.sort()
        return bedtool.fn

    @staticmethod
    def get_ensembl_annotation_records(
        annotation_file: Path,
        annotation_id: int,
        intergenic_feature: str,
        intergenic_id: str | None = None,
    ) -> Iterable[GenomicAnnotationRecord]:
        """Create records for GenomicAnnotation from
        annotation file. Columns order is
        (gene_id, annotation_id, gene_name, gene_biotype).

        All gene identifiers must share one format and prefix
        (cf. utils.specs.geneids); they are checked before any
        record is returned. The last record is the intergenic
        sentinel.

        :param annotation_file: Path to annotation file.
        The format is implicitely assumed to be GTF.
        :type annotation_file: Path
        :param annotation_id: Annotation ID
        :type annotation_id: int
        :param intergenic_feature: Name for intergenic
        feature. This name must come from Annotation
        specifications, as it must match that used
        when creating annotation for data records.
        :type intergenic_feature: str
        :param intergenic_id: Identifier of the intergenic sentinel
        to reuse, e.g. that of the previous annotation of the same
        organism. If None, it is derived from the gene identifiers.
        :type intergenic_id: str | None
        :raises GeneIdFormatError: If gene identifiers do not share
        one known format and prefix
        :returns: Annotation records as tuple of columns
        :rtype: Iterable[GenomicAnnotationRecord]
        """
        logger.info(f"Creating annotation for {annotation_file}...")

        bedtool = pybedtools.BedTool(annotation_file.as_posix()).sort()
        stream = bedtool.filter(lambda f: f.fields[2] == "gene").each(_get_gtf_attrs)
        records = [
            GenomicAnnotationRecord(
                gene_id=s[6], annotation_id=annotation_id, name=s[3], biotype=s[7]
            )
            for s in stream
        ]
        checker = GeneIdChecker()
        checker.check_all(record.gene_id for record in records)
        derived_id = checker.get_intergenic_id(intergenic_feature)
        yield from records
        yield GenomicAnnotationRecord(
            gene_id=derived_id if intergenic_id is None else intergenic_id,
            annotation_id=annotation_id,
        )

    @staticmethod
    def get_gtrnadb_annotation_records(
        annotation_file: Path,
        annotation_id: int,
        organism: str,
    ) -> Iterable[GenomicAnnotationRecord]:
        """Create records for GenomicAnnotation from
        annotation file. Columns order is
        (gene_id, annotation_id, gene_name, gene_biotype).

        :param annotation_file: Path to annotation file.
        The format is implicitely assumed to be BED12.
        :type annotation_file: Path
        :param annotation_id: Annotation ID
        :type annotation_id: int
        :param organism: Organism name
        :type organism: str
        :returns: Annotation records as tuple of columns
        :rtype: Iterable[GenomicAnnotationRecord]
        """
        logger.info(f"Creating annotation for {annotation_file}...")

        bedtool = pybedtools.BedTool(annotation_file.as_posix()).sort()
        for interval in bedtool:
            yield GenomicAnnotationRecord(
                gene_id=f"{organism}_{interval.name}",
                annotation_id=annotation_id,
                name=interval.name,
                biotype="tRNA",
            )

    @staticmethod
    def gtrnadb_to_bed_features(annotation_file: Path, features: list[str]) -> None:
        """Wrangle GtRNAdb (BED12) annotation to BED format for
        each genomic features in "features". The files are
        written to the parent directory of "annotation_file"
        using "features" as stem, and bed as extension.

        NOTE: "features" are only used to validate consistency
        with the caller: only exon and intron are defined
        in this method.

        :param annotation_file: Path to annotation file.
        The format is implicitely assumed to be BED12.
        :type annotation_file: Path
        :param features: Genomic features for which
        annotation must be created.
        :type features: list of str
        """
        parent = annotation_file.parent
        annotation_bedtool = pybedtools.BedTool(annotation_file.as_posix()).sort()
        annotation_bed6 = annotation_bedtool.bed6()

        logger.info(f"Preparing annotation and writing to {parent}...")

        try:
            features.remove("exon")
            logger.debug("Writing exon...")
            file_name = Path(parent, "exon.bed").as_posix()
            _ = annotation_bed6.merge(s=True, c=[4, 5, 6], o="distinct").moveto(
                file_name
            )
        except ValueError:
            raise AnnotationFormatError(
                "Missing feature exon from specs. This is due to a change in definition."
            )

        try:
            features.remove("intron")
            logger.debug("Writing intron...")
            file_name = Path(parent, "intron.bed").as_posix()
            # assumes a simple file with non-overlapping exons which should be the case for tRNAs...
            _ = (
                annotation_bedtool.introns()
                .merge(s=True, c=[4, 5, 6], o="distinct")
                .moveto(file_name)
            )
        except ValueError:
            raise AnnotationFormatError(
                "Missing feature intron from specs. This is due to a change in definition."
            )

        try:
            features.pop()
            raise AnnotationFormatError(
                "Handling feature is not implemented. This is due to a change in definition."
            )
        except IndexError:
            pass

    def create_temp_euf_file(self, records: Iterable[EufRecord]) -> str:
        """Create a bedtool object from EUF records.

        :param records: A iterable over EUF records which can be processed by bedtools
        :type records: Iterable[EufRecord]
        :returns: Path to temporary file
        :rtype: str
        """

        def generator():
            for record in records:
                yield create_interval_from_list(
                    [
                        record.chrom,
                        record.start,
                        record.end,
                        record.name,
                        record.score,
                        record.strand.value,
                        record.thick_start,
                        record.thick_end,
                        record.item_rgb,
                        record.coverage,
                        str(record.frequency),
                    ]
                )

        return self.create_temp_file_from_records(generator())

    def annotate_data_using_ensembl(
        self,
        annotation_path: Path,
        features: dict[str, str],
        records: Iterable[Data],
        intergenic_id: str,
    ) -> Iterable[DataAnnotationRecord]:
        """Annotate data records, i.e. create
        records for DataAnnotation. Columns
        order is (gene_id, data_id, feature).
        There is no type coercion.

        :param annotation_path: Path to annotation
        :type annotation_path: Path
        :param records: Data records as BED6+1-like,
        where the additional field is the "data_id".
        :type records: Iterable[Data]
        :param features: Genomic features for which
        annotation must be created.
        :type features: dict of {str: str}
        :param intergenic_id: Identifier of the intergenic sentinel of
        the annotation, as stored in GenomicAnnotation
        :type intergenic_id: str
        :returns: Records for DataAnnotation
        :rtype: Iterable[ModificationRecord]
        """

        bedtool_records = self._get_data_to_bedtool_for_annotation(records)
        if "intergenic" not in features:
            raise AnnotationFormatError(
                "Missing feature intergenic from specs. This is due to a change "
                "in definition. Aborting transaction!"
            )
        intergenic_feature = features.pop("intergenic")
        for feature, pretty_feature in features.items():
            file_name = Path(annotation_path, f"{feature}.bed").as_posix()
            feature_bedtool = pybedtools.BedTool(file_name)
            for item in self._intersect_for_annotation(
                bedtool_records, feature_bedtool, pretty_feature
            ):
                yield item

        file_name = Path(annotation_path, "intergenic.bed").as_posix()
        feature_bedtool = pybedtools.BedTool(file_name)
        stream = bedtool_records.intersect(
            b=feature_bedtool, wa=True, wb=True, s=False, sorted=True
        )
        for s in stream:
            yield DataAnnotationRecord(
                gene_id=intergenic_id, data_id=s[6], feature=intergenic_feature
            )

    def ensembl_to_bed_features(
        self, annotation_file: Path, chrom_file: Path, features: dict[str, list[str]]
    ) -> None:
        """Wrangle Ensembl (GTF) annotation to BED format for
        each genomic features in "features". The files are
        written to the parent directory of "annotation_file"
        using "features" as stem, and bed as extension.

        NOTE: To merge features "gene-wise", GTF is first formatted
        into bed-like format with name in the first field, sorted,
        merged, then fields are re-ordered into standard bed-like
        order and sorted. The equivalent command would be e.g.
        awk 'OFS="\t" {print $4, $2, $3, $1, $5, $6, $7, $8}' exon.tmp |
        sort -k1,1 -k2,2n | bedtools merge -i - -s -c 4,5,6,7,8 -o distinct |
        awk 'OFS="\t" {print $4, $2, $3, $1, $5, $6, $7, $8}' |
        sort -k1,1 -k2,2n > exon.bed.

        :param annotation_file: Path to annotation file.
        The format is implicitely assumed to be GTF.
        :type annotation_file: Path
        :param chrom_file: Path to chrom file
        :type chrom_file: Path
        :param features: Genomic features for which
        annotation must be created.
        :type features: dict of {str: list of str}
        """
        parent = annotation_file.parent
        annotation_bedtool = pybedtools.BedTool(annotation_file.as_posix()).sort()

        def _get_gtf_attrs_by_name(feature):
            line = [
                (
                    feature.attrs["gene_name"]
                    if "gene_name" in feature.attrs
                    else feature.attrs["gene_id"]
                ),
                feature.start,
                feature.end,
                feature.chrom,
                feature.score,
                feature.strand,
                feature.attrs["gene_id"],
                feature.attrs["gene_biotype"],
            ]
            return pybedtools.cbedtools.create_interval_from_list(line)

        def _get_fields_by_name(feature):
            line = [
                feature.name,
                feature.start,
                feature.end,
                feature.chrom,
                feature.score,
                feature.strand,
                feature.fields[6],
                feature.fields[7],
            ]
            return pybedtools.cbedtools.create_interval_from_list(line)

        def _annotation_to_stream(feature, function=_get_gtf_attrs_by_name):
            return annotation_bedtool.filter(lambda a: a.fields[2] == feature).each(
                function
            )

        logger.info(f"Preparing annotation and writing to {parent}...")

        for feature in features["conventional"]:
            logger.debug(f"Writing {feature}...")

            file_name = Path(parent, f"{feature}.bed").as_posix()
            _ = (
                _annotation_to_stream(feature)
                .sort()
                .merge(s=True, c=[4, 5, 6, 7, 8], o="distinct")
                .each(_get_fields_by_name)
                .sort()
                .moveto(file_name)
            )

        file_name = Path(parent, "exon.bed").as_posix()
        exons = pybedtools.BedTool(file_name).each(_get_fields_by_name).sort()
        file_name = self._check_feature("intron", features, parent)
        _ = (
            _annotation_to_stream("gene")
            .sort()
            .subtract(exons, s=True, sorted=True)
            .sort()
            .merge(s=True, c=[4, 5, 6, 7, 8], o="distinct")
            .each(_get_fields_by_name)
            .sort()
            .moveto(file_name)
        )

        file_name = self._check_feature("intergenic", features, parent)
        _ = (
            _annotation_to_stream("gene", function=_get_gtf_attrs)
            .complement(g=chrom_file.as_posix())
            .moveto(file_name)
        )

    def intersect_comparison_records(
        self,
        a_records: Iterable[ComparisonRecord],
        b_records_list: list[Iterable[ComparisonRecord]],
        is_strand: bool,
        is_sorted: bool = True,
    ) -> Iterable[IntersectRecord]:
        """Wrapper for pybedtools.bedtool.BedTool.intersect

        Relies on the behaviour of bedtools -wa -wb option: the first
        column after the complete -a record lists the file number
        from which the overlap came.

        :param a_records: Left operand of operation
        :type a_records: Iterable[ComparisonRecord]
        :param b_records_list: Right operand of operation
        :type b_records_list: list[Iterable[ComparisonRecord]]
        :parm is_strand: Perform strand-aware query
        :type is_strand: bool
        :param is_sorted: Invoked sweeping algorithm
        :type is_sorted: bool
        :returns: records
        :rtype: Iterable of IntersectRecord
        """

        a_bedtool = self._get_comparison_record_to_bedtool(a_records)
        b_bedtools = [self._get_comparison_record_to_bedtool(x) for x in b_records_list]
        bedtool = a_bedtool.intersect(
            b=[b.fn for b in b_bedtools],
            wa=True,  # write the original entry in A for each overlap
            wb=True,  # write the original entry in B for each overlap
            s=is_strand,
            sorted=is_sorted,
        )
        stream = bedtool.each(_remove_filno)
        for s in stream:
            a = self._get_comparison_record_from_bedtool(s[:9])
            b = self._get_comparison_record_from_bedtool(s[9:])
            r = IntersectRecord(reference=a, comparison=b)
            yield r

    def closest_comparison_records(
        self,
        a_records: Iterable[ComparisonRecord],
        b_records_list: list[Iterable[ComparisonRecord]],
        is_strand: bool,
        is_sorted: bool = True,
    ) -> Iterable[ClosestRecord]:
        """Wrapper for pybedtools.bedtool.BedTool.closest

        Relies on the behaviour of bedtools -io -t -mdb -D options: the first
        column after the complete -a record lists the file number
        from which the closest interval came.

        :param a_records: Left operand of operation
        :type a_records: Iterable[ComparisonRecord]
        :param b_records_list: Right operand of operation
        :type b_records_list: list[Iterable[ComparisonRecord]]
        :parm is_strand: Perform strand-aware query
        :type is_strand: bool
        :param is_sorted: Invoked sweeping algorithm
        :type is_sorted: bool
        :returns: records
        :rtype: Iterable of ClosestRecord
        """

        # BED6+3
        n_fields = 9

        a_bedtool = self._get_comparison_record_to_bedtool(a_records)
        b_bedtools = [self._get_comparison_record_to_bedtool(x) for x in b_records_list]
        bedtool = a_bedtool.closest(
            b=[b.fn for b in b_bedtools],
            io=True,  # Ignore features in B that overlap A
            t="all",  # Report all ties
            mdb="all",  # Report closest records among all databases
            D="a",  # Report distance with respect to A
            s=is_strand,
            sorted=is_sorted,
        )
        # Reports “none” for chrom (.) and “-1” for all other fields (start/end) when a feature
        # is not found in B on the same chromosome as the feature in A.
        stream = bedtool.each(_remove_filno, is_closest=True).filter(
            lambda c: c.fields[n_fields + 1] != "-1"
        )
        for s in stream:
            yield ClosestRecord(
                reference=self._get_comparison_record_from_bedtool(s[:9]),
                comparison=self._get_comparison_record_from_bedtool(s[9:18]),
                distance=s[18],
            )

    def subtract_comparison_records(
        self,
        a_records: Iterable[ComparisonRecord],
        b_records_list: list[Iterable[ComparisonRecord]],
        is_strand: bool,
        is_sorted: bool = True,
    ) -> Iterable[SubtractRecord]:
        """Wrapper for pybedtools.bedtool.BedTool.subtract

        :param a_records: Left operand of operation
        :type a_records: Iterable[ComparisonRecord]
        :param b_records_list: Right operand of operation
        :type b_records_list: Iterable[ComparisonRecord]
        :parm is_strand: Perform strand-aware query
        :type is_strand: bool
        :param is_sorted: Invoked sweeping algorithm
        :type is_sorted: bool
        :returns: records
        :rtype: Iterable of SubtractRecord
        """

        def b_generator():
            for records in b_records_list:
                for r in records:
                    yield r

        a_bedtool = self._get_comparison_record_to_bedtool(a_records)
        b_bedtool = self._get_comparison_record_to_bedtool(b_generator())
        bedtool = a_bedtool.subtract(b_bedtool, s=is_strand, sorted=is_sorted)
        for s in bedtool:
            yield SubtractRecord(
                **self._get_comparison_record_from_bedtool(s).model_dump()
            )

    def intersect_bed6_records(
        self,
        a_records: Iterable[Bed6Record],
        stream: TextIO,
        is_strand: bool,
        is_sorted: bool = True,
    ) -> Iterable[Bed6Record]:
        """Wrapper for pybedtools.bedtool.BedTool.intersect

        This method only returns the original B feature when
        an overlap is found with A!

        :param a_records: Left operand of operation
        :type a_records: Iterable[Bed6Record]
        :param stream: Right operand of operation.
        The file is truncated to BED6.
        :type stream: TextIO
        :parm is_strand: Perform strand-aware query
        :type is_strand: bool
        :param is_sorted: Invoked sweeping algorithm
        :type is_sorted: bool
        :returns: records
        :rtype: Iterable of Bed6Record
        """
        a_bedtool = self._get_bed6_record_to_bedtool(a_records)
        b_bedtool = BedTool(stream)
        bedtool = a_bedtool.intersect(
            b=b_bedtool,
            wb=True,
            s=is_strand,
            sorted=is_sorted,
        )
        for b in bedtool:
            yield self._get_bed6_record_from_bedtool(b[6:12])

    def getfasta(
        self, records: Iterable[Bed6Record], fasta_file: Path, is_strand: bool
    ) -> str:
        """Wrapper for pybedtools.bedtool.BedTool.sequence

        :param records: Records
        :type records: Itetable[Bed6Record]
        :param fasta_file: FASTA file
        :type fasta_file: Path
        :parm is_strand: Force strandedness. If the
        feature occupies the antisense strand,
        the sequence will be reverse complemented.
        :type is_strand: bool
        :returns: FASTA file with sequences
        :rtype: str
        """
        fasta = BedTool(fasta_file)
        bedtool = self._get_bed6_record_to_bedtool(records)
        sequence = bedtool.sequence(fi=fasta, s=is_strand)
        return sequence.seqfn

    @staticmethod
    def _check_feature(feature, features, parent):
        if feature not in features["extended"]:
            raise AnnotationFormatError(
                f"Missing feature {feature} from specs. This is due to a change in definition."
            )
        logger.debug(f"Writing {feature}...")
        return Path(parent, f"{feature}.bed").as_posix()

    @staticmethod
    def _get_data_to_bedtool_for_annotation(
        records: Iterable[Data],
    ) -> BedTool:
        def generator():
            for record in records:
                yield create_interval_from_list(
                    [
                        record.chrom,
                        record.start,
                        record.end,
                        record.name,
                        record.score,
                        record.strand.value,
                        record.id,
                    ]
                )

        return BedTool(generator()).sort()

    @staticmethod
    def _intersect_for_annotation(bedtool_records, feature_bedtool, feature):
        # delim (collapse) Default: ","
        stream = bedtool_records.intersect(
            b=feature_bedtool, wa=True, wb=True, s=True, sorted=True
        )
        for s in stream:
            for gene_id in s[13].split(","):
                yield DataAnnotationRecord(
                    gene_id=gene_id, data_id=s[6], feature=feature
                )

    @staticmethod
    def _get_bed6_record_to_bedtool(
        records: Iterable[Bed6Record],
    ) -> BedTool:
        def generator():
            for record in records:
                yield create_interval_from_list(
                    [
                        record.chrom,
                        record.start,
                        record.end,
                        record.name,
                        record.score,
                        record.strand.value,
                    ]
                )

        return BedTool(generator()).sort()

    @staticmethod
    def _get_comparison_record_to_bedtool(
        records: Iterable[ComparisonRecord],
    ) -> BedTool:
        def generator():
            for record in records:
                yield create_interval_from_list(
                    [
                        record.chrom,
                        record.start,
                        record.end,
                        record.name,
                        record.score,
                        record.strand.value,
                        record.dataset_id,
                        record.coverage,
                        str(record.frequency),
                    ]
                )

        return BedTool(generator()).sort()

    @staticmethod
    def _get_bed6_record_from_bedtool(s: Sequence[str]) -> Bed6Record:
        return Bed6Record(
            chrom=s[0],
            start=s[1],
            end=s[2],
            name=s[3],
            score=s[4],
            strand=Strand(s[5]),
        )

    @staticmethod
    def _get_comparison_record_from_bedtool(s: Sequence[str]) -> ComparisonRecord:
        return ComparisonRecord(
            chrom=s[0],
            start=s[1],
            end=s[2],
            name=s[3],
            score=s[4],
            strand=Strand(s[5]),
            dataset_id=s[6],
            coverage=s[7],
            frequency=s[8],
        )


def _get_gtf_attrs(feature):
    """This function is to be passed
    as argument to BedTool.each(), to
    generate a BED-like Interval. The
    format is BED6+2, where 2 additional
    fields are "gene_id", "gene_biotype".

    Note: The value in 'Interval.start' will
    always contain the 0-based start position,
    even if it came from a GFF or other 1-based
    feature. The contents of 'Interval.fields'
    will always be strings, which in turn always
    represent the original line in the file.

    :param feature: A feature from a GTF file.
    :type feature: pybedtools.Interval
    """
    line = [
        feature.chrom,
        feature.start,
        feature.end,
        feature.name,
        feature.score,
        feature.strand,
        feature.attrs["gene_id"],
        feature.attrs["gene_biotype"],
    ]
    return pybedtools.cbedtools.create_interval_from_list(line)


def _remove_filno(feature, n_fields: int = 9, is_closest: bool = False):
    """This function is to be passed
    as argument to BedTool.each(), to
    generate a BED-like Interval. This is used
    to "strip" the returned interval from the
    "additional column describing the file number"
    when calling intersect or closest (with -wa and
    -wb). The default format is BED6+3, where
    3 additional fields are "dataset_id", "coverage",
    and "frequency". For closest, distance is appended
    at the end.

    :param feature: A feature from a BED file.
    :type feature: pybedtools.Interval
    :param n_fields: BED format
    :type n_fields: int
    :param is_closest: Add distance field
    :type is_closest: bool
    :return: New interval
    :rtype: pybedtools interval
    """
    target = 2 * n_fields + int(is_closest)
    line = [f for f in feature.fields]
    if len(feature.fields) != target:
        line.pop(n_fields)
    return pybedtools.cbedtools.create_interval_from_list(line)


@cache
def get_bedtools_service():
    return BedToolsService(tmp_path=get_config().BEDTOOLS_TMP_PATH)

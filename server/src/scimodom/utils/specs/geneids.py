"""Gene identifier formats found in annotation files.

Each format is a strict pattern for the gene identifiers issued by one
provider. Group 1 of the pattern is the prefix shared by all genes of
one annotation file (for Ensembl, it includes the species code).

Every gene of an annotation file must match one format with one prefix.
The prefix is used to name the intergenic "gene" (the sentinel) of the
annotation, e.g. "ENSMUSIntergenic".

References:
- Ensembl: [species prefix][feature type prefix][11 digits], with no
  species code for human, and "G" for genes.
  https://www.ensembl.org/info/genome/stable_ids/prefixes.html
- FlyBase: FB + 2-letter class code ("gn" for genes) + 7 digits.
  https://wiki.flybase.org/wiki/FlyBase:Identifiers
- WormBase: "WBGene" + 8 digits.

Ensembl imports gene identifiers from FlyBase (D. melanogaster) and
WormBase (C. elegans). Add a format here to support another provider.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import ClassVar


class GeneIdFormatError(Exception):
    """Gene identifiers do not match exactly one known format and prefix."""


@dataclass(frozen=True)
class GeneIdFormat:
    """Gene identifier format of one provider.

    :param provider: Name of the provider issuing the identifiers
    :param pattern: Pattern matching a whole gene identifier, with
    the prefix in group 1
    :param sentinel_prefix: Prefix used to name the intergenic sentinel,
    if different from group 1. Set for providers whose sentinel was named
    before this module existed, so that existing names do not change.
    """

    provider: str
    pattern: re.Pattern[str]
    sentinel_prefix: str | None = None

    def match_prefix(self, gene_id: str) -> str | None:
        """Return the prefix of a gene identifier, or None if it does
        not match this format.

        :param gene_id: Gene identifier
        :return: Prefix or None
        """
        match = self.pattern.match(gene_id)
        return None if match is None else match.group(1)


GENE_ID_FORMATS: tuple[GeneIdFormat, ...] = (
    GeneIdFormat("Ensembl", re.compile(r"^(ENS(?:[A-Z]{3})?)G\d{11}$")),
    # sentinel prefixes as produced by the original heuristic
    GeneIdFormat("FlyBase", re.compile(r"^(FBgn)\d{7}$"), sentinel_prefix="FBg"),
    GeneIdFormat("WormBase", re.compile(r"^(WBGene)\d{8}$"), sentinel_prefix="WBG"),
)


def find_gene_id_format(gene_id: str) -> tuple[GeneIdFormat, str] | None:
    """Find the format matching a gene identifier.

    :param gene_id: Gene identifier
    :return: The format and the prefix, or None if no format matches
    """
    for fmt in GENE_ID_FORMATS:
        prefix = fmt.match_prefix(gene_id)
        if prefix is not None:
            return fmt, prefix
    return None


class GeneIdChecker:
    """Check that all gene identifiers of an annotation share one format
    and one prefix.

    The format and prefix are set by the first identifier. Identifiers
    that match no format, or another format or prefix, are collected, up
    to MAX_REPORTED, and reported together by :meth:`get_intergenic_id`.
    """

    MAX_REPORTED: ClassVar[int] = 5

    def __init__(self) -> None:
        self._format: GeneIdFormat | None = None
        self._prefix: str | None = None
        self._checked = False
        self._offenders: list[str] = []

    @property
    def is_full(self) -> bool:
        """True once MAX_REPORTED offending identifiers were collected."""
        return len(self._offenders) >= self.MAX_REPORTED

    def check(self, gene_id: str) -> None:
        """Check one gene identifier.

        :param gene_id: Gene identifier
        """
        self._checked = True
        if self._format is None and not self._offenders:
            found = find_gene_id_format(gene_id)
            if found is not None:
                self._format, self._prefix = found
                return
        elif (
            self._format is not None
            and self._format.match_prefix(gene_id) == self._prefix
        ):
            return
        if not self.is_full:
            self._offenders.append(gene_id)

    def check_all(self, gene_ids: Iterable[str]) -> None:
        """Check several gene identifiers, stopping once MAX_REPORTED
        offending identifiers were collected.

        :param gene_ids: Gene identifiers
        """
        for gene_id in gene_ids:
            self.check(gene_id)
            if self.is_full:
                break

    def get_intergenic_id(self, intergenic_feature: str) -> str:
        """Name the intergenic sentinel of the checked identifiers.

        :param intergenic_feature: Name of the intergenic feature,
        e.g. "Intergenic"
        :raise GeneIdFormatError: If no identifier was checked, or if any
        identifier does not share the format and prefix of the first one
        :return: Sentinel identifier e.g. "ENSIntergenic"
        """
        if not self._checked:
            raise GeneIdFormatError("No gene identifiers to check.")
        if self._format is None or self._offenders:
            expected = (
                "a known format"
                if self._format is None
                else f"{self._format.provider} identifiers with prefix '{self._prefix}'"
            )
            raise GeneIdFormatError(
                f"Gene identifiers do not match {expected}: "
                f"{', '.join(self._offenders)}."
            )
        prefix = self._format.sentinel_prefix or self._prefix
        return f"{prefix}{intergenic_feature}"

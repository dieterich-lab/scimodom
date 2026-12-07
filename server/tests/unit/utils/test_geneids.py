import pytest

from scimodom.utils.specs.geneids import (
    GeneIdChecker,
    GeneIdFormatError,
    find_gene_id_format,
)


@pytest.mark.parametrize(
    "gene_id,provider,prefix",
    [
        ("ENSG00000139618", "Ensembl", "ENS"),
        ("ENSMUSG00000017167", "Ensembl", "ENSMUS"),
        ("ENSDARG00000000001", "Ensembl", "ENSDAR"),
        ("ENSRNOG00000000001", "Ensembl", "ENSRNO"),
        ("FBgn0031208", "FlyBase", "FBgn"),
        ("WBGene00000001", "WormBase", "WBGene"),
    ],
)
def test_find_gene_id_format(gene_id, provider, prefix):
    fmt, found_prefix = find_gene_id_format(gene_id)
    assert fmt.provider == provider
    assert found_prefix == prefix


@pytest.mark.parametrize(
    "gene_id",
    [
        "",
        "foo",
        "ENSG1",
        "ENSG00000139618x",
        "ENSG00000139618.5",  # GTF gene_id carries no version
        "ENST00000380152",  # transcript, not gene
        "ENSMUSABCG00000017167",  # species code longer than 3 letters
        "FBtr0070000",  # transcript, not gene
        "FBgn003120",
        "WBGene0000001",
    ],
)
def test_find_gene_id_format_none(gene_id):
    assert find_gene_id_format(gene_id) is None


@pytest.mark.parametrize(
    "gene_ids,expected",
    [
        (["ENSG00000000001", "ENSG00000000002"], "ENSIntergenic"),
        (["ENSMUSG00000000001", "ENSMUSG00000000002"], "ENSMUSIntergenic"),
        (["FBgn0000001", "FBgn0000002"], "FBgIntergenic"),
        (["WBGene00000001", "WBGene00000002"], "WBGIntergenic"),
    ],
)
def test_get_intergenic_id(gene_ids, expected):
    checker = GeneIdChecker()
    checker.check_all(gene_ids)
    assert checker.get_intergenic_id("Intergenic") == expected


def test_get_intergenic_id_mixed_prefix():
    checker = GeneIdChecker()
    checker.check_all(["ENSG00000000001", "ENSMUSG00000000001", "ENSG00000000002"])
    with pytest.raises(GeneIdFormatError) as exc:
        checker.get_intergenic_id("Intergenic")
    assert str(exc.value) == (
        "Gene identifiers do not match Ensembl identifiers with prefix "
        "'ENS': ENSMUSG00000000001."
    )


def test_get_intergenic_id_mixed_provider():
    checker = GeneIdChecker()
    checker.check_all(["FBgn0000001", "WBGene00000001"])
    with pytest.raises(GeneIdFormatError, match="FlyBase .* 'FBgn': WBGene00000001"):
        checker.get_intergenic_id("Intergenic")


def test_get_intergenic_id_unknown_first():
    checker = GeneIdChecker()
    checker.check_all(["foo", "ENSG00000000001"])
    with pytest.raises(GeneIdFormatError) as exc:
        checker.get_intergenic_id("Intergenic")
    assert str(exc.value) == (
        "Gene identifiers do not match a known format: foo, ENSG00000000001."
    )


def test_check_all_stops_at_max_reported():
    gene_ids = iter(["ENSG00000000001"] + [f"bad{i}" for i in range(10)])
    checker = GeneIdChecker()
    checker.check_all(gene_ids)
    # stopped after the 5th offender, the rest is not read
    assert next(gene_ids) == "bad5"
    with pytest.raises(GeneIdFormatError) as exc:
        checker.get_intergenic_id("Intergenic")
    assert str(exc.value).endswith(": bad0, bad1, bad2, bad3, bad4.")


def test_get_intergenic_id_nothing_checked():
    with pytest.raises(GeneIdFormatError, match="No gene identifiers"):
        GeneIdChecker().get_intergenic_id("Intergenic")

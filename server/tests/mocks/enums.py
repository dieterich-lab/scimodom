from enum import Enum


class MockEnsembl(Enum):
    FTP = "https://ftp.ensembl.org/pub"
    REST = "https://{archive}.rest.ensembl.org".format
    REST_FROZEN = "https://rest.ensembl.org"
    REST_FROZEN_ARCHIVE = "jun2026"
    EG_RELEASE_OFFSET = 53
    ARCHIVE = "https://{archive}.archive.ensembl.org".format
    DATA = "info/data"
    ASM = "info/assembly"
    # current_assembly_chain
    ASM_MAPPING = "release-{release}/assembly_chain".format
    FASTA = "release-{release}/fasta".format
    ANNOTATION = "release-{release}/{fmt}".format

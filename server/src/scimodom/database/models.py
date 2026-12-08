"""Database models."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from scimodom.database.database import Base
from scimodom.utils.specs.enums import Strand, UserState


class RNAType(Base):
    """RNA types (nomenclature)."""

    __tablename__ = "rna_type"

    id: Mapped[str] = mapped_column(
        String(32),
        primary_key=True,
        autoincrement=False,
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)

    modifications: Mapped[list["Modification"]] = relationship(
        back_populates="inst_rna"
    )


class Modomics(Base):
    """Modified residues (nomenclature)."""

    __tablename__ = "modomics"

    id: Mapped[str] = mapped_column(
        String(128), primary_key=True, autoincrement=False
    )  # MODOMICS code
    reference_id: Mapped[int] = mapped_column(nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    short_name: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        unique=True,
    )
    moiety: Mapped[str] = mapped_column(String(32), nullable=False)
    reference_nucleobase: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )

    modifications: Mapped[list["Modification"]] = relationship(
        back_populates="inst_modomics"
    )


class Modification(Base):
    """Modification."""

    __tablename__ = "modification"

    id: Mapped[int] = mapped_column(primary_key=True)
    modomics_id: Mapped[str] = mapped_column(
        ForeignKey("modomics.id"),
        index=True,
    )
    rna: Mapped[str] = mapped_column(ForeignKey("rna_type.id"))

    __table_args__ = (UniqueConstraint(modomics_id, rna),)

    inst_modomics: Mapped["Modomics"] = relationship(
        back_populates="modifications",
    )
    inst_rna: Mapped["RNAType"] = relationship(back_populates="modifications")

    selections: Mapped[list["Selection"]] = relationship(
        back_populates="inst_modification"
    )
    datas: Mapped[list["Data"]] = relationship(
        back_populates="inst_modification",
    )
    associations: Mapped[list["DatasetModificationAssociation"]] = relationship(
        back_populates="inst_modification"
    )


class DetectionMethod(Base):
    """Detection methods (nomenclature)."""

    __tablename__ = "method"

    id: Mapped[str] = mapped_column(
        String(8),
        primary_key=True,
        autoincrement=False,
    )
    cls: Mapped[str] = mapped_column(String(32), nullable=False)
    meth: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)

    technologies: Mapped[list["DetectionTechnology"]] = relationship(
        back_populates="inst_method"
    )


class DetectionTechnology(Base):
    """Detection technology."""

    __tablename__ = "technology"

    id: Mapped[int] = mapped_column(primary_key=True)
    method_id: Mapped[int] = mapped_column(ForeignKey("method.id"), index=True)
    tech: Mapped[str] = mapped_column(String(255), nullable=False, index=True)

    __table_args__ = (UniqueConstraint(method_id, tech),)

    inst_method: Mapped["DetectionMethod"] = relationship(
        back_populates="technologies",
    )

    selections: Mapped[list["Selection"]] = relationship(
        back_populates="inst_technology"
    )
    datasets: Mapped[list["Dataset"]] = relationship(
        back_populates="inst_technology",
    )


class Taxonomy(Base):
    """Taxonomic rank, up to phylum (nomenclature)."""

    __tablename__ = "taxonomy"

    id: Mapped[str] = mapped_column(
        String(8),
        primary_key=True,
        autoincrement=False,
    )
    domain: Mapped[str] = mapped_column(String(32), nullable=False)
    kingdom: Mapped[str] = mapped_column(String(32), nullable=True)
    phylum: Mapped[str] = mapped_column(String(32), nullable=True)

    taxa: Mapped[list["Taxa"]] = relationship(back_populates="inst_taxonomy")


class Taxa(Base):
    """NCBI Taxonomy i.e. species records (nomenclature)."""

    __tablename__ = "ncbi_taxa"

    id: Mapped[int] = mapped_column(
        primary_key=True,
        autoincrement=False,
    )  # NCBI Taxon
    name: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        unique=True,
    )
    short_name: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        unique=True,
    )
    taxonomy_id: Mapped[int] = mapped_column(
        ForeignKey("taxonomy.id"),
        index=True,
    )

    inst_taxonomy: Mapped["Taxonomy"] = relationship(back_populates="taxa")

    organisms: Mapped[list["Organism"]] = relationship(
        back_populates="inst_taxa",
    )
    assemblies: Mapped[list["Assembly"]] = relationship(
        back_populates="inst_taxa",
    )


class Organism(Base):
    """Organism (cell, tissue, organ)."""

    __tablename__ = "organism"

    id: Mapped[int] = mapped_column(primary_key=True)
    taxa_id: Mapped[int] = mapped_column(
        ForeignKey("ncbi_taxa.id"),
        index=True,
    )
    cto: Mapped[str] = mapped_column(String(255), nullable=False, index=True)

    __table_args__ = (UniqueConstraint(taxa_id, cto),)

    inst_taxa: Mapped["Taxa"] = relationship(back_populates="organisms")

    selections: Mapped[list["Selection"]] = relationship(
        back_populates="inst_organism",
    )
    datasets: Mapped[list["Dataset"]] = relationship(
        back_populates="inst_organism",
    )


class Selection(Base):
    """Association: Modification, Organism, DetectionTechnology.

    This table defines the selections or combinations
    of modification, organism, and technology identifiers that are
    currently available in the database. A `Selection` makes the
    combination available for search, and only exists if there is
    at least one dataset with this combination. It is created on
    dataset upload, and deleted with its last dataset.
    """

    __tablename__ = "selection"

    id: Mapped[int] = mapped_column(primary_key=True)
    modification_id: Mapped[int] = mapped_column(
        ForeignKey("modification.id"), index=True
    )
    organism_id: Mapped[int] = mapped_column(
        ForeignKey("organism.id"),
        index=True,
    )
    technology_id: Mapped[int] = mapped_column(
        ForeignKey("technology.id"),
        index=True,
    )

    __table_args__ = (
        Index(
            "idx_select",
            "modification_id",
            "organism_id",
            "technology_id",
            unique=True,
        ),
    )

    inst_modification: Mapped["Modification"] = relationship(
        back_populates="selections"
    )
    inst_technology: Mapped["DetectionTechnology"] = relationship(
        back_populates="selections"
    )
    inst_organism: Mapped["Organism"] = relationship(
        back_populates="selections",
    )


class Assembly(Base):
    """Assembly releases."""

    __tablename__ = "assembly"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    alt_name: Mapped[str] = mapped_column(String(128), nullable=True)
    taxa_id: Mapped[int] = mapped_column(
        ForeignKey("ncbi_taxa.id"),
        index=True,
    )
    version: Mapped[str] = mapped_column(
        String(12), nullable=False
    )  # current is assembly_version.version_num

    __table_args__ = (
        UniqueConstraint(name, taxa_id, version, name="uq_assembly_ntv"),
        CheckConstraint("LENGTH(version) = 12", name="version"),
    )

    inst_taxa: Mapped["Taxa"] = relationship(back_populates="assemblies")
    annotations: Mapped[list["Annotation"]] = relationship(
        back_populates="inst_assembly"
    )


class AssemblyVersion(Base):
    """Assembly version."""

    __tablename__ = "assembly_version"

    version_num: Mapped[str] = mapped_column(String(12), primary_key=True)

    __table_args__ = (
        CheckConstraint(
            "LENGTH(version_num) = 12",
            name="version",
        ),
    )


class Annotation(Base):
    """Annotation releases."""

    __tablename__ = "annotation"

    id: Mapped[int] = mapped_column(primary_key=True)
    release: Mapped[int] = mapped_column(nullable=False)
    assembly_id: Mapped[int] = mapped_column(
        ForeignKey("assembly.id"),
        index=True,
    )
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str] = mapped_column(
        String(12), nullable=False
    )  # current is annotation_version.version_num

    __table_args__ = (
        UniqueConstraint(
            assembly_id,
            source,
            release,
            name="uq_annotation_asr",
        ),
        ForeignKeyConstraint(
            ["source", "release"],
            ["annotation_release.source", "annotation_release.release"],
            name="fk_annotation_annotation_release",
        ),
        CheckConstraint("LENGTH(version) = 12", name="version"),
    )

    inst_assembly: Mapped["Assembly"] = relationship(
        back_populates="annotations",
    )
    inst_release: Mapped["AnnotationRelease"] = relationship(viewonly=True)
    annotations: Mapped[list["GenomicAnnotation"]] = relationship(
        back_populates="inst_annotation"
    )


class AnnotationRelease(Base):
    """Provider of annotation release."""

    __tablename__ = "annotation_release"

    source: Mapped[str] = mapped_column(String(128), primary_key=True)
    release: Mapped[int] = mapped_column(primary_key=True)
    archive: Mapped[str | None] = mapped_column(String(128), nullable=True)


class CurrentAssembly(Base):
    """Current assembly of a taxon."""

    __tablename__ = "current_assembly"

    taxa_id: Mapped[int] = mapped_column(
        ForeignKey("ncbi_taxa.id"), primary_key=True, autoincrement=False
    )
    assembly_id: Mapped[int] = mapped_column(ForeignKey("assembly.id"), index=True)


class CurrentAnnotation(Base):
    """Current annotation of a taxon, per source."""

    __tablename__ = "current_annotation"

    taxa_id: Mapped[int] = mapped_column(
        ForeignKey("ncbi_taxa.id"), primary_key=True, autoincrement=False
    )
    source: Mapped[str] = mapped_column(String(128), primary_key=True)
    annotation_id: Mapped[int] = mapped_column(ForeignKey("annotation.id"), index=True)


class AnnotationVersion(Base):
    """Annotation version."""

    __tablename__ = "annotation_version"

    version_num: Mapped[str] = mapped_column(String(12), primary_key=True)

    __table_args__ = (
        CheckConstraint(
            "LENGTH(version_num) = 12",
            name="version",
        ),
    )


class GenomicAnnotation(Base):
    """Gene annotation."""

    __tablename__ = "genomic_annotation"

    id: Mapped[str] = mapped_column(
        String(128), primary_key=True, autoincrement=False
    )  # Ensembl ID or ...
    annotation_id: Mapped[int] = mapped_column(
        ForeignKey("annotation.id"),
        index=True,
    )
    name: Mapped[str] = mapped_column(
        String(128), nullable=True
    )  # Ensembl gene name or ...
    biotype: Mapped[str] = mapped_column(
        String(255), nullable=True
    )  # Ensembl gene biotype or ...

    __table_args__ = (
        Index("idx_genomic", "annotation_id", "biotype", "name"),
        Index("idx_genomic_name", "annotation_id", "name"),
    )

    inst_annotation: Mapped["Annotation"] = relationship(
        back_populates="annotations",
    )

    annotations: Mapped[list["DataAnnotation"]] = relationship(
        back_populates="inst_genomic"
    )


class Project(Base):
    """Project metadata."""

    __tablename__ = "project"

    id: Mapped[str] = mapped_column(
        String(8), primary_key=True, autoincrement=False
    )  # SMID
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text)
    contact_id: Mapped[int] = mapped_column(
        ForeignKey("project_contact.id"), index=True
    )
    date_published: Mapped[datetime] = mapped_column(
        DateTime, nullable=True
    )  # datetime declaration/default format ?  YYYY-MM-DD ISO 8601
    date_added: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    __table_args__ = (CheckConstraint("LENGTH(id) = 8", name="id"),)

    inst_contact: Mapped["ProjectContact"] = relationship(
        back_populates="projects",
    )

    sources: Mapped[list["ProjectSource"]] = relationship(
        back_populates="inst_project",
    )
    datasets: Mapped[list["Dataset"]] = relationship(
        back_populates="inst_project",
    )
    selections: Mapped[list["ProjectSelection"]] = relationship(
        back_populates="inst_project"
    )


class ProjectContact(Base):
    """Project contact."""

    __tablename__ = "project_contact"

    id: Mapped[int] = mapped_column(primary_key=True)
    contact_name: Mapped[str] = mapped_column(String(128), nullable=False)
    contact_institution: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    contact_email: Mapped[str] = mapped_column(String(320), nullable=False)

    projects: Mapped[list["Project"]] = relationship(
        back_populates="inst_contact",
    )


class ProjectSource(Base):
    """Project external source."""

    __tablename__ = "project_source"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("project.id"), index=True
    )  # SMID
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pmid: Mapped[int | None] = mapped_column(nullable=True)

    inst_project: Mapped["Project"] = relationship(back_populates="sources")


class ProjectSelection(Base):
    """Association: Project, Modification, Organism, DetectionTechnology.

    This table defines the combinations of modification, organism,
    and technology (selections) for which datasets may be added to a
    project. This is the declaration of what a project may contain,
    different from Selection, which are added with data records.
    """

    __tablename__ = "project_selection"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("project.id"),
        index=True,
    )
    modification_id: Mapped[int] = mapped_column(
        ForeignKey("modification.id"), index=True
    )
    organism_id: Mapped[int] = mapped_column(
        ForeignKey("organism.id"),
        index=True,
    )
    technology_id: Mapped[int] = mapped_column(
        ForeignKey("technology.id"),
        index=True,
    )

    __table_args__ = (
        Index(
            "idx_project_select",
            "project_id",
            "modification_id",
            "organism_id",
            "technology_id",
            unique=True,
        ),
    )

    inst_project: Mapped["Project"] = relationship(back_populates="selections")


class Dataset(Base):
    """Dataset metadata."""

    __tablename__ = "dataset"

    id: Mapped[str] = mapped_column(
        String(12), primary_key=True, autoincrement=False
    )  # EUFID
    project_id: Mapped[str] = mapped_column(
        ForeignKey("project.id"), index=True
    )  # SMID
    technology_id: Mapped[int] = mapped_column(
        ForeignKey("technology.id"),
        index=True,
    )
    organism_id: Mapped[int] = mapped_column(
        ForeignKey("organism.id"),
        index=True,
    )
    date_added: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    # bedRMod header
    modification_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # not an RNAType; only used to reconstruct the header on export!
    sequencing_platform: Mapped[str] = mapped_column(
        String(255),
        nullable=True,
    )
    basecalling: Mapped[str] = mapped_column(Text, nullable=True)
    bioinformatics_workflow: Mapped[str] = mapped_column(Text, nullable=True)
    experiment: Mapped[str] = mapped_column(Text, nullable=True)
    external_source: Mapped[str] = mapped_column(String(255), nullable=True)

    __table_args__ = (CheckConstraint("LENGTH(id) = 12", name="id"),)

    inst_project: Mapped["Project"] = relationship(back_populates="datasets")
    inst_technology: Mapped["DetectionTechnology"] = relationship(
        back_populates="datasets"
    )
    inst_organism: Mapped["Organism"] = relationship(back_populates="datasets")

    associations: Mapped[list["DatasetModificationAssociation"]] = relationship(
        back_populates="inst_dataset"
    )
    datas: Mapped[list["Data"]] = relationship(back_populates="inst_dataset")


class Data(Base):
    """Dataset (records)."""

    __tablename__ = "data"

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset.id"),
        index=True,
    )
    modification_id: Mapped[int] = mapped_column(
        ForeignKey("modification.id"), index=True
    )
    # bedRMod fields - order must match bedRMod columns?
    chrom: Mapped[str] = mapped_column(String(128), nullable=False)
    start: Mapped[int] = mapped_column(nullable=False)
    end: Mapped[int] = mapped_column(nullable=False)
    name: Mapped[str] = mapped_column(ForeignKey("modomics.short_name"))
    score: Mapped[int] = mapped_column(nullable=False, index=True)
    strand: Mapped[Strand] = mapped_column(Enum(Strand), nullable=False)
    thick_start: Mapped[int] = mapped_column(nullable=False)
    thick_end: Mapped[int] = mapped_column(nullable=False)
    item_rgb: Mapped[str] = mapped_column(String(128), nullable=False)
    coverage: Mapped[int] = mapped_column(nullable=False, index=True)
    frequency: Mapped[Decimal] = mapped_column(
        Numeric(5, 2, asdecimal=True), nullable=False, index=True
    )

    __table_args__ = (
        UniqueConstraint(
            dataset_id,
            modification_id,
            chrom,
            start,
            end,
            strand,
            name="uq_data_records",
        ),
        Index("idx_data_sort", "chrom", "start", "end"),
        CheckConstraint("start >= 0", name="start"),
        CheckConstraint("start < end", name="start_end"),
        CheckConstraint("thick_start >= 0", name="tstart"),
        CheckConstraint("thick_start < thick_end", name="tstart_end"),
        CheckConstraint("score > 0", name="score_strict"),
        CheckConstraint("coverage > 0", name="cov_strict"),
        CheckConstraint("frequency >= 0", name="freq_min"),
        CheckConstraint("frequency <= 100", name="freq_max"),
    )

    annotations: Mapped[list["DataAnnotation"]] = relationship(
        back_populates="inst_data"
    )

    inst_dataset: Mapped["Dataset"] = relationship(back_populates="datas")
    inst_modification: Mapped["Modification"] = relationship(
        back_populates="datas",
    )


class DatasetModificationAssociation(Base):
    """Association: Dataset, Modification."""

    __tablename__ = "dataset_modification_association"

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset.id"),
        index=True,
    )
    modification_id: Mapped[int] = mapped_column(
        ForeignKey("modification.id"), index=True
    )

    __table_args__ = (
        Index(
            "idx_assoc",
            "dataset_id",
            "modification_id",
            unique=True,
        ),
    )

    inst_dataset: Mapped["Dataset"] = relationship(
        back_populates="associations",
    )
    inst_modification: Mapped["Modification"] = relationship(
        back_populates="associations"
    )


class DataAnnotation(Base):
    """Association: GenomicAnnotation, Data."""

    __tablename__ = "data_annotation"

    id: Mapped[int] = mapped_column(primary_key=True)
    data_id: Mapped[int] = mapped_column(ForeignKey("data.id"), index=True)
    gene_id: Mapped[str] = mapped_column(
        ForeignKey("genomic_annotation.id"), index=True
    )
    feature: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        index=True,
    )

    __table_args__ = (UniqueConstraint(data_id, gene_id, feature),)

    inst_genomic: Mapped["GenomicAnnotation"] = relationship(
        back_populates="annotations"
    )
    inst_data: Mapped["Data"] = relationship(back_populates="annotations")


class User(Base):
    """User."""

    __tablename__ = "user"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(
        String(320), nullable=False, index=True, unique=True
    )
    state: Mapped[UserState] = mapped_column(Enum(UserState), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(128), nullable=True)
    confirmation_token: Mapped[str] = mapped_column(String(32), nullable=True)


class BamFile(Base):
    """Attachment: BAM file."""

    __tablename__ = "bam_file"

    id: Mapped[int] = mapped_column(primary_key=True)
    original_file_name: Mapped[str] = mapped_column(String(1024))
    storage_file_name: Mapped[str] = mapped_column(String(256), unique=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset.id"),
        index=True,
    )


class UserProjectAssociation(Base):
    """Association: User, Project."""

    __tablename__ = "user_project_association"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("project.id"),
        index=True,
    )

    __table_args__ = (UniqueConstraint(user_id, project_id),)


# Upgrade (#157): one upgrade at a time. The upgrade_* staging tables
# have no foreign keys to the live tables, so that they can be
# truncated after a switch or an abort; upgrade itself is kept as the
# history of upgrades. Error codes are stable: their messages, and the
# details of an error, are not stored (see the upgrade log).


class Upgrade(Base):
    """Annotation or assembly upgrade."""

    __tablename__ = "upgrade"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    release: Mapped[int] = mapped_column(nullable=False)
    archive: Mapped[str | None] = mapped_column(String(128), nullable=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    plan: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class UpgradeDataset(Base):
    """Staging: state of a dataset in an upgrade."""

    __tablename__ = "upgrade_dataset"

    upgrade_id: Mapped[int] = mapped_column(
        ForeignKey("upgrade.id"), primary_key=True, autoincrement=False
    )
    dataset_id: Mapped[str] = mapped_column(String(12), primary_key=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class UpgradeGenomicAnnotation(Base):
    """Staging: genomic_annotation."""

    __tablename__ = "upgrade_genomic_annotation"

    id: Mapped[str] = mapped_column(String(128), primary_key=True, autoincrement=False)
    annotation_id: Mapped[int] = mapped_column(nullable=False)
    name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    biotype: Mapped[str | None] = mapped_column(String(255), nullable=True)


class UpgradeDataAnnotation(Base):
    """Staging: data_annotation."""

    __tablename__ = "upgrade_data_annotation"

    id: Mapped[int] = mapped_column(primary_key=True)
    data_id: Mapped[int] = mapped_column(nullable=False)
    gene_id: Mapped[str] = mapped_column(String(128), nullable=False)
    feature: Mapped[str] = mapped_column(String(32), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            data_id, gene_id, feature, name="uq_upgrade_data_annotation_dgf"
        ),
    )


class UpgradeData(Base):
    """Staging: data, with the IDs of the live rows."""

    __tablename__ = "upgrade_data"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    dataset_id: Mapped[str] = mapped_column(String(12), nullable=False)
    modification_id: Mapped[int] = mapped_column(nullable=False)
    chrom: Mapped[str] = mapped_column(String(128), nullable=False)
    start: Mapped[int] = mapped_column(nullable=False)
    end: Mapped[int] = mapped_column(nullable=False)
    name: Mapped[str] = mapped_column(String(32), nullable=False)
    score: Mapped[int] = mapped_column(nullable=False)
    strand: Mapped[Strand] = mapped_column(Enum(Strand), nullable=False)
    thick_start: Mapped[int] = mapped_column(nullable=False)
    thick_end: Mapped[int] = mapped_column(nullable=False)
    item_rgb: Mapped[str] = mapped_column(String(128), nullable=False)
    coverage: Mapped[int] = mapped_column(nullable=False)
    frequency: Mapped[Decimal] = mapped_column(
        Numeric(5, 2, asdecimal=True), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            dataset_id,
            modification_id,
            chrom,
            start,
            end,
            strand,
            name="uq_upgrade_data_records",
        ),
        # as data: a bad row fails while its dataset is staged, not at
        # the switch
        CheckConstraint("start >= 0", name="start"),
        CheckConstraint("start < end", name="start_end"),
        CheckConstraint("thick_start >= 0", name="tstart"),
        CheckConstraint("thick_start < thick_end", name="tstart_end"),
        CheckConstraint("score > 0", name="score_strict"),
        CheckConstraint("coverage > 0", name="cov_strict"),
        CheckConstraint("frequency >= 0", name="freq_min"),
        CheckConstraint("frequency <= 100", name="freq_max"),
    )

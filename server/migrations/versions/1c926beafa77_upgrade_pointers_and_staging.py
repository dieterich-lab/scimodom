"""upgrade_pointers_and_staging

Pointer tables for the current assembly and annotation, filled from the
version tables, which stay in place until the read paths use the
pointers; annotation unique on (assembly_id, source, release); staging
tables for upgrades (#157).

Revision ID: 1c926beafa77
Revises: 7c1f2b9ad540
Create Date: 2026-12-08

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "1c926beafa77"
down_revision = "7c1f2b9ad540"
branch_labels = None
depends_on = None


# an upgrade in any other state is in progress, cf. UpgradeState.is_final
# (switched: its cleanup may still need the staging tables)
UPGRADE_FINAL_STATES = ("completed", "aborted")


def _refuse_if_any(bind, query: str, message: str) -> None:
    rows = bind.execute(sa.text(query)).fetchall()
    if rows:
        listed = ", ".join(" / ".join(str(value) for value in row) for row in rows)
        raise RuntimeError(f"{message}: {listed}.")


def upgrade() -> None:
    bind = op.get_bind()

    # MariaDB DDL is not transactional: all guards before any change.
    # The current assembly (annotation) is the one of the current version
    _refuse_if_any(
        bind,
        """
        SELECT taxa_id, COUNT(*) AS n
        FROM assembly
        WHERE version = (SELECT version_num FROM assembly_version)
        GROUP BY taxa_id
        HAVING n > 1
        """,
        "More than one current assembly for (taxa / count)",
    )
    # with uq_annotation_asv, this also gives one current annotation per
    # taxa and source
    _refuse_if_any(
        bind,
        """
        SELECT a.id, s.name, a.source
        FROM annotation a
        JOIN assembly s ON s.id = a.assembly_id
        WHERE a.version = (SELECT version_num FROM annotation_version)
          AND s.version <> (SELECT version_num FROM assembly_version)
        """,
        "Current annotation of a non-current assembly "
        "(annotation / assembly / source)",
    )
    _refuse_if_any(
        bind,
        """
        SELECT assembly_id, source, `release`, COUNT(*) AS n
        FROM annotation
        GROUP BY assembly_id, source, `release`
        HAVING n > 1
        """,
        "More than one annotation for (assembly / source / release / count)",
    )

    # pointers
    op.create_table(
        "current_assembly",
        sa.Column("taxa_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("assembly_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["taxa_id"],
            ["ncbi_taxa.id"],
            name=op.f("fk_current_assembly_taxa_id_ncbi_taxa"),
        ),
        sa.ForeignKeyConstraint(
            ["assembly_id"],
            ["assembly.id"],
            name=op.f("fk_current_assembly_assembly_id_assembly"),
        ),
        sa.PrimaryKeyConstraint("taxa_id", name=op.f("pk_current_assembly")),
    )
    op.create_index(
        op.f("ix_current_assembly_assembly_id"),
        "current_assembly",
        ["assembly_id"],
        unique=False,
    )
    op.create_table(
        "current_annotation",
        sa.Column("taxa_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("source", sa.String(length=128), nullable=False),
        sa.Column("annotation_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["taxa_id"],
            ["ncbi_taxa.id"],
            name=op.f("fk_current_annotation_taxa_id_ncbi_taxa"),
        ),
        sa.ForeignKeyConstraint(
            ["annotation_id"],
            ["annotation.id"],
            name=op.f("fk_current_annotation_annotation_id_annotation"),
        ),
        sa.PrimaryKeyConstraint(
            "taxa_id", "source", name=op.f("pk_current_annotation")
        ),
    )
    op.create_index(
        op.f("ix_current_annotation_annotation_id"),
        "current_annotation",
        ["annotation_id"],
        unique=False,
    )

    # fill
    bind.execute(
        sa.text(
            """
            INSERT INTO current_assembly (taxa_id, assembly_id)
            SELECT taxa_id, id
            FROM assembly
            WHERE version = (SELECT version_num FROM assembly_version)
            """
        )
    )
    bind.execute(
        sa.text(
            """
            INSERT INTO current_annotation (taxa_id, source, annotation_id)
            SELECT s.taxa_id, a.source, a.id
            FROM annotation a
            JOIN assembly s ON s.id = a.assembly_id
            WHERE a.version = (SELECT version_num FROM annotation_version)
            """
        )
    )

    # one annotation per assembly, source and release; which one is
    # current is given by current_annotation
    op.drop_constraint("uq_annotation_asv", "annotation", type_="unique")
    op.create_unique_constraint(
        "uq_annotation_asr", "annotation", ["assembly_id", "source", "release"]
    )

    # staging, no foreign keys to the live tables
    op.create_table(
        "upgrade",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=128), nullable=False),
        sa.Column("release", sa.Integer(), nullable=False),
        sa.Column("archive", sa.String(length=128), nullable=True),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("plan", sa.JSON(), nullable=True),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_upgrade")),
    )
    op.create_table(
        "upgrade_dataset",
        sa.Column("upgrade_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("dataset_id", sa.String(length=12), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(
            ["upgrade_id"],
            ["upgrade.id"],
            name=op.f("fk_upgrade_dataset_upgrade_id_upgrade"),
        ),
        sa.PrimaryKeyConstraint(
            "upgrade_id", "dataset_id", name=op.f("pk_upgrade_dataset")
        ),
    )
    op.create_table(
        "upgrade_genomic_annotation",
        sa.Column("id", sa.String(length=128), autoincrement=False, nullable=False),
        sa.Column("annotation_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=True),
        sa.Column("biotype", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_upgrade_genomic_annotation")),
    )
    op.create_table(
        "upgrade_data_annotation",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("data_id", sa.Integer(), nullable=False),
        sa.Column("gene_id", sa.String(length=128), nullable=False),
        sa.Column("feature", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_upgrade_data_annotation")),
        sa.UniqueConstraint(
            "data_id", "gene_id", "feature", name="uq_upgrade_data_annotation_dgf"
        ),
    )
    op.create_table(
        "upgrade_data",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("dataset_id", sa.String(length=12), nullable=False),
        sa.Column("modification_id", sa.Integer(), nullable=False),
        sa.Column("chrom", sa.String(length=128), nullable=False),
        sa.Column("start", sa.Integer(), nullable=False),
        sa.Column("end", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column(
            "strand",
            sa.Enum("FORWARD", "REVERSE", "UNDEFINED", name="strand"),
            nullable=False,
        ),
        sa.Column("thick_start", sa.Integer(), nullable=False),
        sa.Column("thick_end", sa.Integer(), nullable=False),
        sa.Column("item_rgb", sa.String(length=128), nullable=False),
        sa.Column("coverage", sa.Integer(), nullable=False),
        sa.Column("frequency", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_upgrade_data")),
        sa.UniqueConstraint(
            "dataset_id",
            "modification_id",
            "chrom",
            "start",
            "end",
            "strand",
            name="uq_upgrade_data_records",
        ),
        sa.CheckConstraint("start >= 0", name=op.f("ck_upgrade_data_start")),
        sa.CheckConstraint("start < end", name=op.f("ck_upgrade_data_start_end")),
        sa.CheckConstraint("thick_start >= 0", name=op.f("ck_upgrade_data_tstart")),
        sa.CheckConstraint(
            "thick_start < thick_end", name=op.f("ck_upgrade_data_tstart_end")
        ),
        sa.CheckConstraint("score > 0", name=op.f("ck_upgrade_data_score_strict")),
        sa.CheckConstraint("coverage > 0", name=op.f("ck_upgrade_data_cov_strict")),
        sa.CheckConstraint("frequency >= 0", name=op.f("ck_upgrade_data_freq_min")),
        sa.CheckConstraint("frequency <= 100", name=op.f("ck_upgrade_data_freq_max")),
    )


def downgrade() -> None:
    bind = op.get_bind()

    # MariaDB DDL is not transactional: all guards before any change
    states = ", ".join(f"'{state}'" for state in UPGRADE_FINAL_STATES)
    _refuse_if_any(
        bind,
        f"SELECT id, state FROM upgrade WHERE state NOT IN ({states})",
        "Upgrade in progress, resume or abort it first (upgrade / state)",
    )
    _refuse_if_any(
        bind,
        """
        SELECT assembly_id, source, version, COUNT(*) AS n
        FROM annotation
        GROUP BY assembly_id, source, version
        HAVING n > 1
        """,
        "More than one annotation for (assembly / source / version / count)",
    )
    op.drop_table("upgrade_data")
    op.drop_table("upgrade_data_annotation")
    op.drop_table("upgrade_genomic_annotation")
    op.drop_table("upgrade_dataset")
    op.drop_table("upgrade")

    op.drop_constraint("uq_annotation_asr", "annotation", type_="unique")
    op.create_unique_constraint(
        "uq_annotation_asv", "annotation", ["assembly_id", "source", "version"]
    )

    # the version columns are still the source of truth: nothing to
    # write back
    op.drop_table("current_annotation")
    op.drop_table("current_assembly")

"""no current assembly: assembly_version and assembly.version are dropped, project_selection.assembly_id

Revision ID: c93dc0cd7eee
Revises: d16c5eac3093
Create Date: 2026-12-15

Every assembly is added the same way and none is current: a dataset is
on the assembly it was submitted on, an assembly has a current
annotation per source (current_annotation).

A project selection gains the assembly its datasets are on
(project_selection.assembly_id, part of idx_project_select). Existing
project selections get the current assembly of their taxon, on which
the datasets were stored. The upgrade refuses if a taxon with project
selections has no current assembly, or more than one.

Every check runs before the first change (MariaDB DDL is not
transactional).

Downgrade: the old schema needs the assembly version tag, which is not
kept here. It is given on the command line, e.g. that of the setup file
assembly_version.csv:

    alembic -x assembly_version=K9FeTPiZ4abQ downgrade d16c5eac3093

The assemblies with a current annotation, a dataset, a selection, or a
project selection get the tag. The others get the placeholder
NOTCURRENT00: their former tags are not kept, and the old schema only
uses them as "not current". Without assemblies (fresh install), no tag
is needed. The downgrade refuses if a taxon has more than one assembly
to tag, or if a project selection is declared on two assemblies.
"""

import re

from alembic import context, op
import sqlalchemy as sa

revision = "c93dc0cd7eee"
down_revision = "d16c5eac3093"
branch_labels = None
depends_on = None

PLACEHOLDER = "NOTCURRENT00"

# assemblies the old schema must see as current
IN_USE = """
    SELECT assembly_id FROM current_annotation
    UNION SELECT assembly_id FROM dataset
    UNION SELECT assembly_id FROM selection
    UNION SELECT assembly_id FROM project_selection
"""

PROJECT_SELECT = ["project_id", "modification_id", "organism_id", "technology_id"]


def _listed(rows) -> str:
    listed = ", ".join(f"{r[0]} ({r[1]})" for r in rows[:10])
    return f"{listed}{' (and more)' if len(rows) > 10 else ''}"


def upgrade() -> None:
    bind = op.get_bind()

    rows = bind.execute(sa.text("SELECT version_num FROM assembly_version")).fetchall()
    if len(rows) > 1:
        raise RuntimeError(
            f"Expected at most one row in assembly_version, found {len(rows)}: "
            f"{[row[0] for row in rows]}."
        )
    # the current assemblies of the taxa with project selections
    not_one = bind.execute(
        sa.text(
            """
            SELECT o.taxa_id, COUNT(DISTINCT a.id) AS n
            FROM project_selection ps
            JOIN organism o ON o.id = ps.organism_id
            LEFT JOIN (
                SELECT a.id, a.taxa_id FROM assembly a
                JOIN assembly_version v ON v.version_num = a.version
            ) a ON a.taxa_id = o.taxa_id
            GROUP BY o.taxa_id
            HAVING COUNT(DISTINCT a.id) <> 1
            """
        )
    ).fetchall()
    if not_one:
        raise RuntimeError(
            "Project selections need one current assembly for their taxon, "
            f"found (taxon (number of current assemblies)): {_listed(not_one)}."
        )

    op.add_column(
        "project_selection", sa.Column("assembly_id", sa.Integer(), nullable=True)
    )
    bind.execute(
        sa.text(
            """
            UPDATE project_selection ps
            JOIN organism o ON o.id = ps.organism_id
            JOIN assembly a ON a.taxa_id = o.taxa_id
            JOIN assembly_version v ON v.version_num = a.version
            SET ps.assembly_id = a.id
            """
        )
    )
    op.alter_column(
        "project_selection",
        "assembly_id",
        existing_type=sa.Integer(),
        nullable=False,
    )
    op.create_foreign_key(
        op.f("fk_project_selection_assembly_id_assembly"),
        "project_selection",
        "assembly",
        ["assembly_id"],
        ["id"],
    )
    op.create_index(
        op.f("ix_project_selection_assembly_id"),
        "project_selection",
        ["assembly_id"],
        unique=False,
    )
    op.drop_index("idx_project_select", table_name="project_selection")
    op.create_index(
        "idx_project_select",
        "project_selection",
        [*PROJECT_SELECT, "assembly_id"],
        unique=True,
    )

    op.drop_constraint("uq_assembly_ntv", "assembly", type_="unique")
    op.drop_constraint(op.f("ck_assembly_version"), "assembly", type_="check")
    op.drop_column("assembly", "version")
    op.drop_table("assembly_version")


def downgrade() -> None:
    bind = op.get_bind()

    # checks
    tag = context.get_x_argument(as_dictionary=True).get("assembly_version")
    has_assemblies = (
        bind.execute(sa.text("SELECT COUNT(*) FROM assembly")).scalar_one() > 0
    )
    if tag is None and has_assemblies:
        raise RuntimeError(
            "The assembly version tag is required, e.g. that of the setup "
            "file assembly_version.csv: "
            "alembic -x assembly_version=<12 characters> downgrade d16c5eac3093"
        )
    if tag is not None and (
        re.fullmatch(r"[A-Za-z0-9]{12}", tag) is None or tag == PLACEHOLDER
    ):
        raise RuntimeError(f"Invalid assembly version tag: '{tag}'.")
    several = bind.execute(
        sa.text(
            f"""
            SELECT a.taxa_id, GROUP_CONCAT(a.name ORDER BY a.name) AS names
            FROM assembly a
            WHERE a.id IN ({IN_USE})
            GROUP BY a.taxa_id
            HAVING COUNT(*) > 1
            """
        )
    ).fetchall()
    if several:
        raise RuntimeError(
            f"Only one assembly per taxon can be current: {_listed(several)}."
        )
    on_two = bind.execute(
        sa.text(
            f"""
            SELECT project_id, COUNT(*) AS n
            FROM project_selection
            GROUP BY {", ".join(PROJECT_SELECT)}
            HAVING COUNT(*) > 1
            """
        )
    ).fetchall()
    if on_two:
        raise RuntimeError(
            "A project selection is declared on more than one assembly, "
            f"found (project (number)): {_listed(on_two)}."
        )

    op.create_table(
        "assembly_version",
        sa.Column("version_num", sa.String(length=12), nullable=False),
        sa.CheckConstraint(
            "LENGTH(version_num) = 12", name=op.f("ck_assembly_version_version")
        ),
        sa.PrimaryKeyConstraint("version_num", name=op.f("pk_assembly_version")),
    )
    op.add_column("assembly", sa.Column("version", sa.String(length=12), nullable=True))
    if tag is not None:
        bind.execute(
            sa.text("INSERT INTO assembly_version (version_num) VALUES (:tag)"),
            {"tag": tag},
        )
        bind.execute(
            sa.text(
                f"""
                UPDATE assembly
                SET version = IF(id IN ({IN_USE}), :tag, :placeholder)
                """
            ),
            {"tag": tag, "placeholder": PLACEHOLDER},
        )
    op.alter_column(
        "assembly", "version", existing_type=sa.String(length=12), nullable=False
    )
    op.create_check_constraint(
        op.f("ck_assembly_version"), "assembly", "LENGTH(version) = 12"
    )
    op.create_unique_constraint(
        "uq_assembly_ntv", "assembly", ["name", "taxa_id", "version"]
    )

    op.drop_index("idx_project_select", table_name="project_selection")
    op.drop_constraint(
        op.f("fk_project_selection_assembly_id_assembly"),
        "project_selection",
        type_="foreignkey",
    )
    op.drop_index(
        op.f("ix_project_selection_assembly_id"), table_name="project_selection"
    )
    op.drop_column("project_selection", "assembly_id")
    op.create_index(
        "idx_project_select", "project_selection", PROJECT_SELECT, unique=True
    )

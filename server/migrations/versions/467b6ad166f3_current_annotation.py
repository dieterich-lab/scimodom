"""current annotation per assembly and source, assembly of the records

Revision ID: 467b6ad166f3
Revises: 7c1f2b9ad540
Create Date: 2026-12-15

The current annotation is a pointer per assembly and source
(current_annotation), which replaces the global annotation_version.
The release is a string. Datasets and selections record the assembly
of their records.

Every check runs before the first change (MariaDB DDL is not
transactional).

Downgrade: the old schema needs the annotation version tag, which is
not kept here. It is given on the command line, e.g. that of the
setup file annotation_version.csv:

    alembic -x annotation_version=cp6qKL4t4Wws downgrade 7c1f2b9ad540

Without annotations (fresh install), no tag is needed.
The downgrade refuses if the old schema cannot hold the data: an
annotation that is not current, records on an assembly that is not
the current one of their taxon, or a release that is not an integer.
"""

import re

from alembic import context, op
import sqlalchemy as sa

revision = "467b6ad166f3"
down_revision = "7c1f2b9ad540"
branch_labels = None
depends_on = None


def _listed(rows, fmt) -> str:
    # at most 10, the count says the rest
    shown = ", ".join(fmt(row) for row in rows[:10])
    more = f" (and {len(rows) - 10} more)" if len(rows) > 10 else ""
    return f"{shown}{more}"


def _check_one_version(bind, table: str) -> str | None:
    # at most one row; none in a database without data (fresh install)
    rows = bind.execute(sa.text(f"SELECT version_num FROM {table}")).fetchall()
    if len(rows) > 1:
        raise RuntimeError(
            f"Expected at most one row in {table}, found {len(rows)}: "
            f"{[row[0] for row in rows]}."
        )
    return rows[0][0] if rows else None


def _count(bind, table: str) -> int:
    return bind.execute(sa.text(f"SELECT COUNT(*) FROM {table}")).scalar_one()


def _check_current_assembly(bind, table: str) -> None:
    # the taxon of every dataset or selection has one current assembly
    rows = bind.execute(
        sa.text(
            f"""
            SELECT t.id, o.taxa_id, COUNT(s.id) AS n
            FROM {table} t
            JOIN organism o ON o.id = t.organism_id
            LEFT JOIN assembly s
              ON s.taxa_id = o.taxa_id
             AND s.version = (SELECT version_num FROM assembly_version)
            GROUP BY t.id, o.taxa_id
            HAVING n != 1
            """
        )
    ).fetchall()
    if rows:
        raise RuntimeError(
            f"Expected one current assembly for the taxon of every {table} "
            f"row: {_listed(rows, lambda r: f'{r[0]} (taxa {r[1]}: {r[2]})')}."
        )


def _backfill_assembly(bind, table: str) -> None:
    bind.execute(
        sa.text(
            f"""
            UPDATE {table} t
            JOIN organism o ON o.id = t.organism_id
            JOIN assembly s
              ON s.taxa_id = o.taxa_id
             AND s.version = (SELECT version_num FROM assembly_version)
            SET t.assembly_id = s.id
            """
        )
    )


def _set_release_type(new_type, existing_type) -> None:
    op.drop_constraint(
        "fk_annotation_annotation_release", "annotation", type_="foreignkey"
    )
    for table in ("annotation_release", "annotation"):
        op.alter_column(
            table,
            "release",
            type_=new_type,
            existing_type=existing_type,
            existing_nullable=False,
        )
    op.create_foreign_key(
        "fk_annotation_annotation_release",
        "annotation",
        "annotation_release",
        ["source", "release"],
        ["source", "release"],
    )


def upgrade() -> None:
    bind = op.get_bind()

    # checks
    tag = _check_one_version(bind, "annotation_version")
    if tag is None and _count(bind, "annotation") > 0:
        raise RuntimeError("Annotations exist, but annotation_version is empty.")
    _check_one_version(bind, "assembly_version")
    for table in ("dataset", "selection"):
        _check_current_assembly(bind, table)
    duplicated = bind.execute(
        sa.text(
            """
            SELECT assembly_id, source, `release`, COUNT(*) AS n
            FROM annotation
            GROUP BY assembly_id, source, `release`
            HAVING n > 1
            """
        )
    ).fetchall()
    if duplicated:
        raise RuntimeError(
            "Expected one annotation per assembly, source and release: "
            f"{_listed(duplicated, lambda r: f'{r[0]} {r[1]} {r[2]} ({r[3]})')}."
        )

    # current annotation
    op.create_unique_constraint(
        "uq_annotation_ias", "annotation", ["id", "assembly_id", "source"]
    )
    op.create_table(
        "current_annotation",
        sa.Column("assembly_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=128), nullable=False),
        sa.Column("annotation_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["assembly_id"],
            ["assembly.id"],
            name=op.f("fk_current_annotation_assembly_id_assembly"),
        ),
        sa.ForeignKeyConstraint(
            ["annotation_id", "assembly_id", "source"],
            ["annotation.id", "annotation.assembly_id", "annotation.source"],
            name="fk_current_annotation_annotation",
        ),
        sa.PrimaryKeyConstraint(
            "assembly_id", "source", name=op.f("pk_current_annotation")
        ),
    )
    op.create_index(
        op.f("ix_current_annotation_annotation_id"),
        "current_annotation",
        ["annotation_id"],
        unique=False,
    )
    bind.execute(
        sa.text(
            """
            INSERT INTO current_annotation (assembly_id, source, annotation_id)
            SELECT assembly_id, source, id FROM annotation WHERE version = :tag
            """
        ),
        {"tag": tag},
    )

    # annotation: no version, release as string
    op.drop_constraint("uq_annotation_asv", "annotation", type_="unique")
    op.create_unique_constraint(
        "uq_annotation_asr", "annotation", ["assembly_id", "source", "release"]
    )
    op.drop_constraint(op.f("ck_annotation_version"), "annotation", type_="check")
    op.drop_column("annotation", "version")
    op.drop_table("annotation_version")
    _set_release_type(sa.String(length=32), sa.Integer())

    # assembly of the records
    for table in ("dataset", "selection"):
        op.add_column(table, sa.Column("assembly_id", sa.Integer(), nullable=True))
        _backfill_assembly(bind, table)
        op.alter_column(
            table, "assembly_id", existing_type=sa.Integer(), nullable=False
        )
        op.create_index(
            op.f(f"ix_{table}_assembly_id"), table, ["assembly_id"], unique=False
        )
        op.create_foreign_key(
            op.f(f"fk_{table}_assembly_id_assembly"),
            table,
            "assembly",
            ["assembly_id"],
            ["id"],
        )
    op.drop_index("idx_select", table_name="selection")
    op.create_index(
        "idx_select",
        "selection",
        ["modification_id", "organism_id", "technology_id", "assembly_id"],
        unique=True,
    )


def downgrade() -> None:
    bind = op.get_bind()

    # checks
    tag = context.get_x_argument(as_dictionary=True).get("annotation_version")
    if tag is None and _count(bind, "annotation") == 0:
        pass  # nothing to tag (fresh install): annotation_version stays empty
    elif tag is None or re.fullmatch(r"[A-Za-z0-9]{12}", tag) is None:
        raise RuntimeError(
            "The annotation version tag is required, e.g. that of the setup "
            "file annotation_version.csv: "
            "alembic -x annotation_version=<12 characters> downgrade 7c1f2b9ad540"
        )
    _check_one_version(bind, "assembly_version")
    not_current = bind.execute(
        sa.text(
            """
            SELECT a.id, a.assembly_id, a.source, a.`release`
            FROM annotation a
            LEFT JOIN current_annotation c ON c.annotation_id = a.id
            WHERE c.annotation_id IS NULL
            """
        )
    ).fetchall()
    if not_current:
        raise RuntimeError(
            "Every annotation must be current to be given the version tag: "
            f"{_listed(not_current, lambda r: f'{r[0]} (assembly {r[1]}, {r[2]} {r[3]})')}."
        )
    for table in ("dataset", "selection"):
        elsewhere = bind.execute(
            sa.text(
                f"""
                SELECT t.id, s.name
                FROM {table} t
                JOIN assembly s ON s.id = t.assembly_id
                WHERE s.version != (SELECT version_num FROM assembly_version)
                """
            )
        ).fetchall()
        if elsewhere:
            raise RuntimeError(
                f"Records on an assembly that is not current ({table}): "
                f"{_listed(elsewhere, lambda r: f'{r[0]} ({r[1]})')}."
            )
    not_integer = bind.execute(
        sa.text(
            """
            SELECT source, `release` FROM annotation_release
            WHERE `release` NOT REGEXP '^[0-9]+$'
            """
        )
    ).fetchall()
    if not_integer:
        raise RuntimeError(
            "Releases must be integers: "
            f"{_listed(not_integer, lambda r: f'{r[0]} {r[1]}')}."
        )

    # assembly of the records
    op.drop_index("idx_select", table_name="selection")
    op.create_index(
        "idx_select",
        "selection",
        ["modification_id", "organism_id", "technology_id"],
        unique=True,
    )
    for table in ("selection", "dataset"):
        op.drop_constraint(
            op.f(f"fk_{table}_assembly_id_assembly"), table, type_="foreignkey"
        )
        op.drop_index(op.f(f"ix_{table}_assembly_id"), table_name=table)
        op.drop_column(table, "assembly_id")

    # annotation: version, release as integer
    _set_release_type(sa.Integer(), sa.String(length=32))
    op.create_table(
        "annotation_version",
        sa.Column("version_num", sa.String(length=12), nullable=False),
        sa.CheckConstraint(
            "LENGTH(version_num) = 12", name=op.f("ck_annotation_version_version")
        ),
        sa.PrimaryKeyConstraint("version_num", name=op.f("pk_annotation_version")),
    )
    if tag is not None:
        bind.execute(
            sa.text("INSERT INTO annotation_version (version_num) VALUES (:tag)"),
            {"tag": tag},
        )
    op.add_column(
        "annotation", sa.Column("version", sa.String(length=12), nullable=True)
    )
    bind.execute(sa.text("UPDATE annotation SET version = :tag"), {"tag": tag})
    op.alter_column(
        "annotation", "version", existing_type=sa.String(length=12), nullable=False
    )
    op.create_check_constraint(
        op.f("ck_annotation_version"), "annotation", "LENGTH(version) = 12"
    )
    op.drop_constraint("uq_annotation_asr", "annotation", type_="unique")
    op.create_unique_constraint(
        "uq_annotation_asv", "annotation", ["assembly_id", "source", "version"]
    )

    # current annotation
    op.drop_index(
        op.f("ix_current_annotation_annotation_id"), table_name="current_annotation"
    )
    op.drop_table("current_annotation")
    op.drop_constraint("uq_annotation_ias", "annotation", type_="unique")

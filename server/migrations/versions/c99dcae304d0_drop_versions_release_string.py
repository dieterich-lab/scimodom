"""drop_versions_release_string

The current assembly and annotation are given by the pointer tables
only, once checked against the versions: the version tables and
columns are dropped. The release becomes
a string (#157).

Revision ID: c99dcae304d0
Revises: 1c926beafa77
Create Date: 2026-12-08

"""

import secrets
import string

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "c99dcae304d0"
down_revision = "1c926beafa77"
branch_labels = None
depends_on = None


RELEASE_COLUMNS = (
    ("annotation_release", "release"),
    ("annotation", "release"),
    ("upgrade", "release"),
)


def _refuse_if_any(bind, query: str, message: str) -> None:
    rows = bind.execute(sa.text(query)).fetchall()
    if rows:
        listed = ", ".join(" / ".join(str(value) for value in row) for row in rows)
        raise RuntimeError(f"{message}: {listed}.")


def _alter_release(type_) -> None:
    # the foreign key spans both release columns
    op.drop_constraint(
        "fk_annotation_annotation_release", "annotation", type_="foreignkey"
    )
    for table, column in RELEASE_COLUMNS:
        op.alter_column(table, column, type_=type_, existing_nullable=False)
    op.create_foreign_key(
        "fk_annotation_annotation_release",
        "annotation",
        "annotation_release",
        ["source", "release"],
        ["source", "release"],
    )


def _new_tags(n: int, used: set[str]) -> list[str]:
    # random 12-character version tags, as the former Identifiers.ASSEMBLY
    alphabet = string.ascii_letters + string.digits
    tags: list[str] = []
    while len(tags) < n:
        tag = "".join(secrets.choice(alphabet) for _ in range(12))
        if tag not in used:
            used.add(tag)
            tags.append(tag)
    return tags


def upgrade() -> None:
    bind = op.get_bind()

    # MariaDB DDL is not transactional: all guards before any change.
    # The versions are dropped: they must agree with the pointers filled
    # by 1c926beafa77. They may not if rows were written in between by
    # the code of that revision, e.g. flask setup upsert: downgrade to
    # 7c1f2b9ad540 and upgrade again to fill the pointers anew.
    hint = "downgrade to 7c1f2b9ad540 and upgrade again"
    _refuse_if_any(
        bind,
        """
        SELECT s.taxa_id, s.id, 'no pointer' AS issue
        FROM assembly s
        WHERE s.version = (SELECT version_num FROM assembly_version)
          AND NOT EXISTS (
            SELECT 1 FROM current_assembly c
            WHERE c.taxa_id = s.taxa_id AND c.assembly_id = s.id
          )
        UNION ALL
        SELECT c.taxa_id, c.assembly_id, 'not current' AS issue
        FROM current_assembly c
        JOIN assembly s ON s.id = c.assembly_id
        WHERE s.version <> (SELECT version_num FROM assembly_version)
        """,
        f"Current assemblies and versions differ, {hint} " "(taxa / assembly / issue)",
    )
    _refuse_if_any(
        bind,
        """
        SELECT s.taxa_id, a.source, a.id, 'no pointer' AS issue
        FROM annotation a
        JOIN assembly s ON s.id = a.assembly_id
        WHERE a.version = (SELECT version_num FROM annotation_version)
          AND NOT EXISTS (
            SELECT 1 FROM current_annotation c
            WHERE c.taxa_id = s.taxa_id
              AND c.source = a.source
              AND c.annotation_id = a.id
          )
        UNION ALL
        SELECT c.taxa_id, c.source, c.annotation_id, 'not current' AS issue
        FROM current_annotation c
        JOIN annotation a ON a.id = c.annotation_id
        WHERE a.version <> (SELECT version_num FROM annotation_version)
        """,
        f"Current annotations and versions differ, {hint} "
        "(taxa / source / annotation / issue)",
    )

    op.drop_constraint(op.f("ck_annotation_version"), "annotation", type_="check")
    op.drop_column("annotation", "version")
    op.drop_constraint("uq_assembly_ntv", "assembly", type_="unique")
    op.drop_constraint(op.f("ck_assembly_version"), "assembly", type_="check")
    op.drop_column("assembly", "version")
    op.drop_table("annotation_version")
    op.drop_table("assembly_version")

    _alter_release(sa.String(length=32))


def downgrade() -> None:
    bind = op.get_bind()

    # MariaDB DDL is not transactional: all guards before any change
    for table, column in RELEASE_COLUMNS:
        _refuse_if_any(
            bind,
            f"SELECT `{column}` FROM {table} WHERE `{column}` NOT REGEXP '^[0-9]+$'",
            f"Release is not a number in {table}",
        )

    _alter_release(sa.Integer())

    # Rebuild the versions from the pointers: one tag for the current
    # assemblies (annotations), a tag of its own for each other row, so
    # that the older unique keys hold. Nothing reads them but the older
    # code, for which current = the tag of the version table.
    assembly_ids = bind.execute(sa.text("SELECT id FROM assembly")).scalars().all()
    current_assembly_ids = set(
        bind.execute(sa.text("SELECT assembly_id FROM current_assembly")).scalars()
    )
    annotation_ids = bind.execute(sa.text("SELECT id FROM annotation")).scalars().all()
    current_annotation_ids = set(
        bind.execute(sa.text("SELECT annotation_id FROM current_annotation")).scalars()
    )
    used: set[str] = set()
    current_assembly_tag, current_annotation_tag = _new_tags(2, used)
    other_tags = iter(_new_tags(len(assembly_ids) + len(annotation_ids), used))

    op.create_table(
        "assembly_version",
        sa.Column("version_num", sa.String(length=12), nullable=False),
        sa.CheckConstraint(
            "LENGTH(version_num) = 12", name=op.f("ck_assembly_version_version")
        ),
        sa.PrimaryKeyConstraint("version_num", name=op.f("pk_assembly_version")),
    )
    op.create_table(
        "annotation_version",
        sa.Column("version_num", sa.String(length=12), nullable=False),
        sa.CheckConstraint(
            "LENGTH(version_num) = 12", name=op.f("ck_annotation_version_version")
        ),
        sa.PrimaryKeyConstraint("version_num", name=op.f("pk_annotation_version")),
    )
    bind.execute(
        sa.text("INSERT INTO assembly_version VALUES (:tag)"),
        {"tag": current_assembly_tag},
    )
    bind.execute(
        sa.text("INSERT INTO annotation_version VALUES (:tag)"),
        {"tag": current_annotation_tag},
    )

    op.add_column("assembly", sa.Column("version", sa.String(length=12)))
    for assembly_id in assembly_ids:
        tag = (
            current_assembly_tag
            if assembly_id in current_assembly_ids
            else next(other_tags)
        )
        bind.execute(
            sa.text("UPDATE assembly SET version = :tag WHERE id = :id"),
            {"tag": tag, "id": assembly_id},
        )
    op.alter_column(
        "assembly", "version", existing_type=sa.String(length=12), nullable=False
    )
    op.create_unique_constraint(
        "uq_assembly_ntv", "assembly", ["name", "taxa_id", "version"]
    )
    op.create_check_constraint(
        op.f("ck_assembly_version"), "assembly", "LENGTH(version) = 12"
    )

    op.add_column("annotation", sa.Column("version", sa.String(length=12)))
    for annotation_id in annotation_ids:
        tag = (
            current_annotation_tag
            if annotation_id in current_annotation_ids
            else next(other_tags)
        )
        bind.execute(
            sa.text("UPDATE annotation SET version = :tag WHERE id = :id"),
            {"tag": tag, "id": annotation_id},
        )
    op.alter_column(
        "annotation", "version", existing_type=sa.String(length=12), nullable=False
    )
    op.create_check_constraint(
        op.f("ck_annotation_version"), "annotation", "LENGTH(version) = 12"
    )

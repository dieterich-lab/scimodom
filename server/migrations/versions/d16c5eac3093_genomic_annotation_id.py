"""integer key for genomic_annotation

Revision ID: d16c5eac3093
Revises: 467b6ad166f3
Create Date: 2026-12-15

genomic_annotation gets an integer primary key (id); the gene
identifier of the source (e.g. Ensembl), the former primary key, is
gene_id, unique within an annotation; its index on annotation_id alone
is dropped, the other indexes start with annotation_id. data_annotation references
genomic_annotation.id (genomic_annotation_id), which an upgrade does not
change when a gene is kept: the annotation of a kept gene is updated in
genomic_annotation only.

The statements are MariaDB's, grouped so that each large table is
rebuilt once. Every check runs before the first change.

Downgrade: refused if a gene identifier is in more than one annotation,
as the former primary key was the gene identifier alone.
"""

from alembic import op
import sqlalchemy as sa

revision = "d16c5eac3093"
down_revision = "467b6ad166f3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()

    bind.execute(
        sa.text(
            "ALTER TABLE data_annotation "
            "DROP FOREIGN KEY fk_data_annotation_gene_id_genomic_annotation"
        )
    )
    bind.execute(
        sa.text(
            """
            ALTER TABLE genomic_annotation
              DROP PRIMARY KEY,
              CHANGE id gene_id VARCHAR(128) NOT NULL,
              ADD COLUMN id INTEGER NOT NULL AUTO_INCREMENT FIRST,
              ADD CONSTRAINT pk_genomic_annotation PRIMARY KEY (id),
              ADD CONSTRAINT uq_genomic_annotation_ag UNIQUE (annotation_id, gene_id),
              DROP INDEX ix_genomic_annotation_annotation_id
            """
        )
    )
    bind.execute(
        sa.text(
            "ALTER TABLE data_annotation ADD COLUMN genomic_annotation_id INTEGER NULL"
        )
    )
    # the gene identifier is still unique: it was the primary key
    bind.execute(
        sa.text(
            """
            UPDATE data_annotation d
            JOIN genomic_annotation g ON g.gene_id = d.gene_id
            SET d.genomic_annotation_id = g.id
            """
        )
    )
    bind.execute(
        sa.text(
            """
            ALTER TABLE data_annotation
              DROP INDEX uq_data_annotation_data_id,
              DROP INDEX ix_data_annotation_gene_id,
              DROP COLUMN gene_id,
              MODIFY genomic_annotation_id INTEGER NOT NULL,
              ADD INDEX ix_data_annotation_genomic_annotation_id (genomic_annotation_id),
              ADD CONSTRAINT uq_data_annotation_data_id
                UNIQUE (data_id, genomic_annotation_id, feature),
              ADD CONSTRAINT fk_data_annotation_genomic_annotation_id_genomic_annotation
                FOREIGN KEY (genomic_annotation_id) REFERENCES genomic_annotation (id)
            """
        )
    )


def downgrade() -> None:
    bind = op.get_bind()

    shared = bind.execute(
        sa.text(
            """
            SELECT gene_id, COUNT(*) AS n FROM genomic_annotation
            GROUP BY gene_id HAVING n > 1
            """
        )
    ).fetchall()
    if shared:
        shown = ", ".join(f"{row[0]} ({row[1]})" for row in shared[:10])
        more = f" (and {len(shared) - 10} more)" if len(shared) > 10 else ""
        raise RuntimeError(
            "Gene identifiers in more than one annotation cannot be the "
            f"primary key: {shown}{more}."
        )

    bind.execute(
        sa.text("ALTER TABLE data_annotation ADD COLUMN gene_id VARCHAR(128) NULL")
    )
    bind.execute(
        sa.text(
            """
            UPDATE data_annotation d
            JOIN genomic_annotation g ON g.id = d.genomic_annotation_id
            SET d.gene_id = g.gene_id
            """
        )
    )
    bind.execute(
        sa.text(
            """
            ALTER TABLE data_annotation
              DROP FOREIGN KEY
                fk_data_annotation_genomic_annotation_id_genomic_annotation,
              DROP INDEX uq_data_annotation_data_id,
              DROP INDEX ix_data_annotation_genomic_annotation_id,
              DROP COLUMN genomic_annotation_id,
              MODIFY gene_id VARCHAR(128) NOT NULL,
              ADD INDEX ix_data_annotation_gene_id (gene_id),
              ADD CONSTRAINT uq_data_annotation_data_id
                UNIQUE (data_id, gene_id, feature)
            """
        )
    )
    bind.execute(
        sa.text(
            """
            ALTER TABLE genomic_annotation
              ADD INDEX ix_genomic_annotation_annotation_id (annotation_id),
              DROP INDEX uq_genomic_annotation_ag,
              DROP COLUMN id,
              CHANGE gene_id id VARCHAR(128) NOT NULL,
              ADD CONSTRAINT pk_genomic_annotation PRIMARY KEY (id)
            """
        )
    )
    bind.execute(
        sa.text(
            """
            ALTER TABLE data_annotation
              ADD CONSTRAINT fk_data_annotation_gene_id_genomic_annotation
                FOREIGN KEY (gene_id) REFERENCES genomic_annotation (id)
            """
        )
    )

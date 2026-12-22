"""data: index (dataset_id, chrom, start, end) replaces the index on dataset_id

Revision ID: 23ef3a8a8ad7
Revises: c93dc0cd7eee
Create Date: 2026-12-22

Searches by gene or by chromosome filter records on their dataset and a
chromosome window, without the modification. uq_data_records starts with
(dataset_id, modification_id), so these searches read every record of
each dataset: on a copy of production (7.9 million records), a search
on half of a chromosome read the records in 1.4 s, 0.7 s with this
index, and the cost no longer grows with the size of the datasets but
with that of the window.

ix_data_dataset_id was used by none of the measured queries; the
foreign key on dataset_id is served by uq_data_records and by the new
index. idx_data_sort (chrom, start, end) stays: it serves the record
details (sites) query. The new index is created before the old one is
dropped, so that the foreign key always has an index.
"""

from alembic import op

revision = "23ef3a8a8ad7"
down_revision = "c93dc0cd7eee"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_data_dataset_coords", "data", ["dataset_id", "chrom", "start", "end"]
    )
    op.drop_index("ix_data_dataset_id", table_name="data")


def downgrade() -> None:
    op.create_index("ix_data_dataset_id", "data", ["dataset_id"])
    op.drop_index("ix_data_dataset_coords", table_name="data")

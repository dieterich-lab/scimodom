"""Migrations on MariaDB: up, down, up (-m mariadb).

Given an empty database in SCIMODOM_TEST_MARIADB_URI (see
installation.rst), the migrations run from the empty database up to
the revision before the ones tested, a fixture is inserted, and the
revisions are run up, down, and up again. Schema and key rows are
compared after each step. A database with tables is refused, never
touched; the tables created are dropped after each test.
"""

import os
from argparse import Namespace
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

import scimodom.config

pytestmark = pytest.mark.mariadb

SERVER_DIR = Path(__file__).parents[3]
BASE = "7c1f2b9ad540"  # master, before #157
HEAD = "23ef3a8a8ad7"
NO_CURRENT_ASSEMBLY = "c93dc0cd7eee"
GENE_KEY = "d16c5eac3093"
TAG = "EyRBnPeVwbzW"
ASSEMBLY_TAG = "GcatSmFcytpU"

FIXTURE = [
    "INSERT INTO rna_type (id, name) VALUES ('WTS', 'whole transcriptome')",
    "INSERT INTO modomics (id, name, short_name, moiety, reference_id, "
    "reference_nucleobase) VALUES ('2000000006A', 'N6-methyladenosine', 'm6A', "
    "'nucleoside', 1, 'A')",
    "INSERT INTO modification (id, modomics_id, rna) VALUES (1, '2000000006A', 'WTS')",
    "INSERT INTO taxonomy (id, domain) VALUES ('a1b2c3d4', 'Eukarya')",
    "INSERT INTO ncbi_taxa (id, name, short_name, taxonomy_id) VALUES "
    "(9606, 'Homo sapiens', 'H. sapiens', 'a1b2c3d4'), "
    "(10090, 'Mus musculus', 'M. musculus', 'a1b2c3d4')",
    "INSERT INTO organism (id, taxa_id, cto) VALUES (1, 9606, 'HeLa'), "
    "(2, 10090, 'Liver')",
    "INSERT INTO method (id, cls, meth) VALUES ('m1', 'NGS', 'Chemical')",
    "INSERT INTO technology (id, method_id, tech) VALUES (1, 'm1', 'GLORI')",
    "INSERT INTO assembly_version (version_num) VALUES ('GcatSmFcytpU')",
    "INSERT INTO assembly (id, name, alt_name, taxa_id, version) VALUES "
    "(1, 'GRCh38', 'hg38', 9606, 'GcatSmFcytpU'), "
    "(2, 'GRCm39', 'mm39', 10090, 'GcatSmFcytpU'), "
    "(3, 'GRCh37', 'hg19', 9606, 'J9dit7Tfc6Sb')",
    "INSERT INTO annotation_release (source, `release`, archive) VALUES "
    "('ensembl', 110, 'jul2023'), ('ensembl', 109, 'feb2023')",
    f"INSERT INTO annotation_version (version_num) VALUES ('{TAG}')",
    "INSERT INTO annotation (id, `release`, assembly_id, source, version) VALUES "
    f"(1, 110, 1, 'ensembl', '{TAG}'), (2, 110, 2, 'ensembl', '{TAG}')",
    "INSERT INTO genomic_annotation (id, annotation_id, name, biotype) VALUES "
    "('ENSG01', 1, 'A', 'protein_coding'), ('ENSG02', 1, 'B', 'lncRNA'), "
    "('ENSIntergenic', 1, NULL, NULL), ('ENSMUSG01', 2, 'a', 'protein_coding')",
    "INSERT INTO project_contact (id, contact_name, contact_institution, "
    "contact_email) VALUES (1, 'X', 'Y', 'x@y.z')",
    "INSERT INTO project (id, title, summary, contact_id, date_added) VALUES "
    "('ABCDEFGH', 't', 's', 1, '2026-01-01')",
    "INSERT INTO dataset (id, project_id, technology_id, organism_id, date_added, "
    "title, modification_type) VALUES "
    "('dataset00001', 'ABCDEFGH', 1, 1, '2026-01-01', 'd1', 'RNA'), "
    "('dataset00002', 'ABCDEFGH', 1, 2, '2026-01-01', 'd2', 'RNA')",
    "INSERT INTO data (id, dataset_id, modification_id, chrom, start, `end`, name, "
    "score, strand, thick_start, thick_end, item_rgb, coverage, frequency) VALUES "
    "(1, 'dataset00001', 1, '1', 100, 101, 'm6A', 10, 'FORWARD', 100, 101, '0', "
    "10, 1), "
    "(2, 'dataset00001', 1, '1', 200, 201, 'm6A', 10, 'REVERSE', 200, 201, '0', "
    "10, 1), "
    "(3, 'dataset00002', 1, '1', 100, 101, 'm6A', 10, 'FORWARD', 100, 101, '0', "
    "10, 1)",
    "INSERT INTO data_annotation (id, data_id, gene_id, feature) VALUES "
    "(1, 1, 'ENSG01', 'Exonic'), (2, 1, 'ENSG02', 'Intronic'), "
    "(3, 2, 'ENSIntergenic', 'Intergenic'), (4, 3, 'ENSMUSG01', 'Exonic')",
    "INSERT INTO selection (id, modification_id, organism_id, technology_id) "
    "VALUES (1, 1, 1, 1), (2, 1, 2, 1)",
    "INSERT INTO project_selection (id, project_id, modification_id, organism_id, "
    "technology_id) VALUES (1, 'ABCDEFGH', 1, 1, 1), (2, 'ABCDEFGH', 1, 2, 1)",
]

ROWS = {
    # explicit columns: their order differs after a round trip
    "annotation": "SELECT id, `release`, source, assembly_id FROM annotation "
    "ORDER BY id",
    "annotation_release": "SELECT * FROM annotation_release ORDER BY source, `release`",
    "dataset": "SELECT id, organism_id FROM dataset ORDER BY id",
    "selection": "SELECT id, modification_id, organism_id, technology_id "
    "FROM selection ORDER BY id",
    "project_selection": "SELECT id, project_id, modification_id, organism_id, "
    "technology_id FROM project_selection ORDER BY id",
}

EXTRA = {
    "base": {
        "annotation_version": "SELECT version_num FROM annotation_version",
        "version": "SELECT id, version FROM annotation ORDER BY id",
    },
    "head": {
        "current_annotation": "SELECT assembly_id, source, annotation_id "
        "FROM current_annotation ORDER BY assembly_id, source",
        "assembly": "SELECT 'dataset', id, assembly_id FROM dataset UNION ALL "
        "SELECT 'selection', id, assembly_id FROM selection UNION ALL "
        "SELECT 'project_selection', id, assembly_id FROM project_selection "
        "ORDER BY 1, 2",
    },
}

GENES = {
    # gene identifier per data record, whatever the key
    "base": "SELECT d.id, d.data_id, d.gene_id, d.feature, g.annotation_id "
    "FROM data_annotation d JOIN genomic_annotation g ON g.id = d.gene_id "
    "ORDER BY d.id",
    "head": "SELECT d.id, d.data_id, g.gene_id, d.feature, g.annotation_id "
    "FROM data_annotation d JOIN genomic_annotation g "
    "ON g.id = d.genomic_annotation_id ORDER BY d.id",
}


@pytest.fixture
def database(monkeypatch):
    uri = os.environ.get("SCIMODOM_TEST_MARIADB_URI")
    if not uri:
        pytest.skip("SCIMODOM_TEST_MARIADB_URI is not set")
    engine = create_engine(uri)
    tables = inspect(engine).get_table_names()
    if tables:
        engine.dispose()
        pytest.fail(
            f"The database of SCIMODOM_TEST_MARIADB_URI is not empty "
            f"({len(tables)} tables): refused. Use an empty database."
        )
    # env.py reads the application configuration from the environment
    environment = {
        "DATABASE_URI": uri,
        "SECRET_KEY": "test",
        "SMTP_SERVER": "localhost",
        "SMTP_FROM_ADDRESS": "test@example.org",
        "NOTIFICATION_ADDRESS": "test@example.org",
        "HTTP_PUBLIC_URL": "http://localhost",
    }
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    previous = scimodom.config._config
    # no ini file: env.py would configure logging from it
    config = Config()
    config.set_main_option("script_location", str(Path(SERVER_DIR, "migrations")))
    yield config, engine
    scimodom.config.set_config(previous)
    with engine.begin() as connection:
        connection.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        for table in inspect(connection).get_table_names():
            connection.execute(text(f"DROP TABLE `{table}`"))
        connection.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
    engine.dispose()


def _execute(engine, statements):
    with engine.begin() as connection:
        for statement in statements:
            connection.execute(text(statement))


def _rows(engine, query):
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(query))]


def _revision(engine):
    return _rows(engine, "SELECT version_num FROM alembic_version")[0][0]


def _schema(engine):
    # what the old and new schema must agree on, whatever the column order
    inspector = inspect(engine)
    schema = {}
    for table in sorted(inspector.get_table_names()):
        if table == "alembic_version":
            continue
        schema[table] = {
            "columns": sorted(
                (c["name"], str(c["type"]), c["nullable"])
                for c in inspector.get_columns(table)
            ),
            "pk": sorted(inspector.get_pk_constraint(table)["constrained_columns"]),
            "fks": sorted(
                (
                    fk["name"],
                    tuple(fk["constrained_columns"]),
                    fk["referred_table"],
                    tuple(fk["referred_columns"]),
                )
                for fk in inspector.get_foreign_keys(table)
            ),
            "indexes": sorted(
                (i["name"], tuple(i["column_names"]), bool(i["unique"]))
                for i in inspector.get_indexes(table)
            ),
            "checks": sorted(
                (c["name"], c["sqltext"])
                for c in inspector.get_check_constraints(table)
            ),
        }
    return schema


def _state(engine, genes):
    return {
        "schema": _schema(engine),
        "rows": {
            name: _rows(engine, query)
            for name, query in {**ROWS, **EXTRA[genes]}.items()
        },
        "genes": _rows(engine, GENES[genes]),
    }


def _downgrade(config, revision=BASE, tag=TAG, assembly_tag=ASSEMBLY_TAG):
    x = []
    if tag:
        x.append(f"annotation_version={tag}")
    if assembly_tag:
        x.append(f"assembly_version={assembly_tag}")
    config.cmd_opts = Namespace(x=x)
    try:
        command.downgrade(config, revision)
    finally:
        config.cmd_opts = None


@pytest.fixture
def base(database):
    config, engine = database
    command.upgrade(config, BASE)
    _execute(engine, FIXTURE)
    return config, engine


def test_up_down_up_empty(database):
    # fresh install: no data, no version tag needed
    config, engine = database
    command.upgrade(config, HEAD)
    after = _schema(engine)
    _downgrade(config, tag=None, assembly_tag=None)
    assert _revision(engine) == BASE
    command.upgrade(config, HEAD)
    assert _schema(engine) == after


def test_up_down_up(base):
    config, engine = base
    before = _state(engine, "base")

    command.upgrade(config, HEAD)
    after = _state(engine, "head")
    assert _rows(engine, "SELECT * FROM current_annotation ORDER BY assembly_id") == [
        (1, "ensembl", 1),
        (2, "ensembl", 2),
    ]
    assert _rows(engine, "SELECT id, assembly_id FROM dataset ORDER BY id") == [
        ("dataset00001", 1),
        ("dataset00002", 2),
    ]
    assert _rows(engine, "SELECT id, assembly_id FROM selection ORDER BY id") == [
        (1, 1),
        (2, 2),
    ]
    # the current assembly of their taxon
    assert _rows(
        engine, "SELECT id, assembly_id FROM project_selection ORDER BY id"
    ) == [(1, 1), (2, 2)]
    assert _rows(engine, "SELECT DISTINCT `release` FROM annotation") == [("110",)]
    # each record keeps its genes
    assert [row[1:] for row in after["genes"]] == [row[1:] for row in before["genes"]]

    _downgrade(config)
    assert _revision(engine) == BASE
    # except the tag of an assembly not in use (placeholder)
    _execute(engine, ["UPDATE assembly SET version = 'J9dit7Tfc6Sb' WHERE id = 3"])
    assert _state(engine, "base") == before

    command.upgrade(config, HEAD)
    assert _state(engine, "head") == after


def test_downgrade_requires_tag(base):
    config, engine = base
    command.upgrade(config, HEAD)
    _downgrade(config, "467b6ad166f3", tag=None)
    with pytest.raises(RuntimeError, match="annotation version tag is required"):
        _downgrade(config, tag=None)
    assert _revision(engine) == "467b6ad166f3"
    assert "current_annotation" in inspect(engine).get_table_names()


def test_downgrade_refuses_annotation_not_current(base):
    config, engine = base
    command.upgrade(config, HEAD)
    _execute(
        engine,
        [
            "INSERT INTO annotation (id, `release`, assembly_id, source) "
            "VALUES (3, '109', 1, 'ensembl')"
        ],
    )
    _downgrade(config, "467b6ad166f3", tag=None)
    with pytest.raises(RuntimeError, match=r"must be current.*3 \(assembly 1"):
        _downgrade(config)
    assert _revision(engine) == "467b6ad166f3"


def test_downgrade_refuses_records_on_other_assembly(base):
    config, engine = base
    command.upgrade(config, GENE_KEY)
    _execute(engine, ["UPDATE dataset SET assembly_id = 3 WHERE id = 'dataset00001'"])
    command.downgrade(config, "467b6ad166f3")
    with pytest.raises(RuntimeError, match=r"dataset00001 \(GRCh37\)"):
        _downgrade(config)


def test_downgrade_refuses_shared_gene_id(base):
    config, engine = base
    command.upgrade(config, GENE_KEY)
    _execute(
        engine,
        [
            "INSERT INTO annotation (id, `release`, assembly_id, source) "
            "VALUES (3, '110', 3, 'ensembl')",
            "INSERT INTO current_annotation VALUES (3, 'ensembl', 3)",
            "INSERT INTO genomic_annotation (annotation_id, gene_id) "
            "VALUES (3, 'ENSG01')",
        ],
    )
    with pytest.raises(RuntimeError, match=r"ENSG01 \(2\)"):
        command.downgrade(config, "467b6ad166f3")
    assert _revision(engine) == GENE_KEY


def test_downgrade_tags_assemblies(base):
    # in use: the tag; the others: a placeholder (former tags not kept)
    config, engine = base
    command.upgrade(config, HEAD)
    _downgrade(config, GENE_KEY, tag=None)
    assert _rows(engine, "SELECT id, version FROM assembly ORDER BY id") == [
        (1, ASSEMBLY_TAG),
        (2, ASSEMBLY_TAG),
        (3, "NOTCURRENT00"),
    ]
    assert _rows(engine, "SELECT version_num FROM assembly_version") == [
        (ASSEMBLY_TAG,)
    ]


def test_downgrade_requires_assembly_tag(base):
    config, engine = base
    command.upgrade(config, NO_CURRENT_ASSEMBLY)
    with pytest.raises(RuntimeError, match="assembly version tag is required"):
        _downgrade(config, GENE_KEY, tag=None, assembly_tag=None)
    assert _revision(engine) == NO_CURRENT_ASSEMBLY


def test_downgrade_refuses_two_assemblies_in_use(base):
    config, engine = base
    command.upgrade(config, NO_CURRENT_ASSEMBLY)
    _execute(engine, ["UPDATE dataset SET assembly_id = 3 WHERE id = 'dataset00001'"])
    with pytest.raises(RuntimeError, match=r"9606 \(GRCh37,GRCh38\)"):
        _downgrade(config, GENE_KEY, tag=None)
    assert _revision(engine) == NO_CURRENT_ASSEMBLY


def test_upgrade_refuses_two_annotation_versions(base):
    config, engine = base
    _execute(engine, ["INSERT INTO annotation_version VALUES ('khWrpBOvKr7S')"])
    before = _schema(engine)
    with pytest.raises(RuntimeError, match="at most one row in annotation_version"):
        command.upgrade(config, HEAD)
    assert _revision(engine) == BASE
    assert _schema(engine) == before


def test_upgrade_refuses_project_selection_without_current_assembly(base):
    # no assembly of taxon 7227, project selections cannot get one
    config, engine = base
    command.upgrade(config, GENE_KEY)
    _execute(
        engine,
        [
            "INSERT INTO ncbi_taxa (id, name, short_name, taxonomy_id) VALUES "
            "(7227, 'Drosophila melanogaster', 'D. melanogaster', 'a1b2c3d4')",
            "INSERT INTO organism (id, taxa_id, cto) VALUES (3, 7227, 'S2')",
            "INSERT INTO project_selection (project_id, modification_id, "
            "organism_id, technology_id) VALUES ('ABCDEFGH', 1, 3, 1)",
        ],
    )
    before = _schema(engine)
    with pytest.raises(RuntimeError, match=r"current assemblies\)\): 7227 \(0\)"):
        command.upgrade(config, HEAD)
    assert _revision(engine) == GENE_KEY
    assert _schema(engine) == before


def test_downgrade_refuses_project_selection_on_two_assemblies(base):
    # the old schema has one project selection per combination
    config, engine = base
    command.upgrade(config, NO_CURRENT_ASSEMBLY)
    _execute(
        engine,
        [
            "INSERT INTO project_selection (project_id, modification_id, "
            "organism_id, technology_id, assembly_id) "
            "VALUES ('ABCDEFGH', 1, 1, 1, 2)"
        ],
    )
    before = _schema(engine)
    with pytest.raises(RuntimeError, match=r"more than one assembly.*ABCDEFGH \(2\)"):
        _downgrade(config, GENE_KEY, tag=None)
    assert _revision(engine) == NO_CURRENT_ASSEMBLY
    assert _schema(engine) == before


def test_data_dataset_coords_index(base):
    config, engine = base

    def data_indexes():
        return sorted(
            (i["name"], tuple(i["column_names"]))
            for i in inspect(engine).get_indexes("data")
            if "dataset_id" in i["column_names"]
        )

    command.upgrade(config, HEAD)
    assert data_indexes() == [
        ("ix_data_dataset_coords", ("dataset_id", "chrom", "start", "end")),
        (
            "uq_data_records",
            ("dataset_id", "modification_id", "chrom", "start", "end", "strand"),
        ),
    ]
    command.downgrade(config, NO_CURRENT_ASSEMBLY)
    assert data_indexes() == [
        ("ix_data_dataset_id", ("dataset_id",)),
        (
            "uq_data_records",
            ("dataset_id", "modification_id", "chrom", "start", "end", "strand"),
        ),
    ]

"""Assembly lookups, on SQLite and on MariaDB (-m mariadb, conftest.py)."""

import pytest
from sqlalchemy.exc import NoResultFound

from scimodom.database.models import Assembly, Taxa, Taxonomy
from tests.mocks.assembly import get_db_assembly_service


@pytest.fixture
def Session(DialectSession):
    return DialectSession


@pytest.fixture
def assembly_service(Session):
    session = Session()
    session.add(
        Taxonomy(id="a1b2c3d4", domain="Eukarya", kingdom="Animalia", phylum="Chordata")
    )
    session.add(
        Taxa(
            id=9606,
            name="Homo sapiens",
            short_name="H. sapiens",
            taxonomy_id="a1b2c3d4",
        )
    )
    session.add(Assembly(id=1, name="GRCh38", alt_name="hg38", taxa_id=9606))
    session.commit()
    return get_db_assembly_service(session)


def test_get_by_name(assembly_service):
    assert assembly_service.get_by_name("GRCh38").id == 1


@pytest.mark.parametrize("name", ["grch38", "GRCH38", "hg38"])
def test_get_by_name_is_exact(assembly_service, name):
    # the MariaDB collation ignores case: the name found is checked
    with pytest.raises(NoResultFound):
        assembly_service.get_by_name(name)

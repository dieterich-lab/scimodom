from datetime import datetime

import pytest

from scimodom.database.models import Upgrade


@pytest.fixture
def frozen(Session):
    """An upgrade in progress that freezes writes (staged).

    :return: Upgrade ID
    """
    # the session is not closed: other fixtures' objects stay attached
    session = Session()
    now = datetime(2026, 12, 10)
    upgrade = Upgrade(
        source="ensembl",
        release="116",
        archive="jun2026",
        state="staged",
        created_at=now,
        updated_at=now,
    )
    session.add(upgrade)
    session.commit()
    return upgrade.id

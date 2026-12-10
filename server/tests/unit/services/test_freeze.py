from datetime import datetime

import pytest

from scimodom.database.models import Upgrade
from scimodom.services.freeze import FreezeService, WritesFrozenError
from scimodom.utils.specs.upgrade import UpgradeState


def _add_upgrade(Session, state):
    now = datetime(2026, 12, 10)
    with Session() as session:
        upgrade = Upgrade(
            source="ensembl",
            release="116",
            archive="jun2026",
            state=state,
            created_at=now,
            updated_at=now,
        )
        session.add(upgrade)
        session.commit()
        return upgrade.id


def test_no_upgrade(Session):
    FreezeService(Session()).assert_writable()


@pytest.mark.parametrize("state", ["switched", "completed", "aborted"])
def test_writable(Session, state):
    # switched: live is upgraded, only the cleanup is pending
    _add_upgrade(Session, state)
    FreezeService(Session()).assert_writable()


@pytest.mark.parametrize("state", ["planned", "staged", "validated"])
def test_frozen(Session, state):
    _add_upgrade(Session, "aborted")
    upgrade_id = _add_upgrade(Session, state)
    with pytest.raises(WritesFrozenError) as exc:
        FreezeService(Session()).assert_writable()
    assert exc.value.upgrade_id == upgrade_id
    assert str(exc.value) == (
        f"Writes are frozen during upgrade {upgrade_id} ({state}). "
        "Try again once it is switched or aborted."
    )


def test_freezing_states():
    # cf. UpgradeState.freezes_writes
    assert [s.value for s in UpgradeState if s.freezes_writes] == [
        "planned",
        "staged",
        "validated",
    ]

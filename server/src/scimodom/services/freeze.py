"""Write freeze during an upgrade.

Writes to live data are frozen from the creation of an upgrade until
its switch (planned, staged, validated): a dataset added, updated or
deleted meanwhile would be missing from, or stale in, the staged rows,
and a taxon set up meanwhile would be left out of the upgrade.

The entry points that write call FreezeService.assert_writable first:
- DatasetService.import_dataset (not a dry run) and delete_dataset;
- ProjectDeletionService.execute, ProjectIngestionService.create_project;
- AssemblyProvisioningService.execute, AnnotationProvisioningService.execute.

The check reads the transaction's snapshot: a write whose transaction
began before the upgrade was created does not see it. Such a write is
caught by the validation of the upgrade.
"""

from functools import cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from scimodom.database.database import get_session
from scimodom.database.models import Upgrade
from scimodom.utils.specs.upgrade import UpgradeState

FREEZING_STATES = [state.value for state in UpgradeState if state.freezes_writes]


class WritesFrozenError(Exception):
    """Writes are frozen during an upgrade."""

    def __init__(self, upgrade_id: int, state: str) -> None:
        super().__init__(
            f"Writes are frozen during upgrade {upgrade_id} ({state}). "
            "Try again once it is switched or aborted."
        )
        self.upgrade_id = upgrade_id


class FreezeService:
    """Refuse writes while an upgrade freezes them.

    :param session: SQLAlchemy session
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def assert_writable(self) -> None:
        """Refuse a write while an upgrade freezes writes.

        :raise WritesFrozenError: If an upgrade freezes writes
        """
        upgrade = (
            self._session.execute(
                select(Upgrade)
                .where(Upgrade.state.in_(FREEZING_STATES))
                .order_by(Upgrade.id.desc())
            )
            .scalars()
            .first()
        )
        if upgrade is not None:
            raise WritesFrozenError(upgrade.id, upgrade.state)


@cache
def get_freeze_service() -> FreezeService:
    """Instantiate a FreezeService by injecting its dependencies.

    :return: Freeze service instance
    """
    return FreezeService(session=get_session())

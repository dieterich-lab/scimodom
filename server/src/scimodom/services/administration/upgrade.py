"""Orchestrate assembly and annotation upgrades (#157).

The orchestrator owns the life cycle of an upgrade: its record, its
state and error code, the datasets it stages, the report directory,
and the order of the steps. What a step does (staging genes and
datasets, validation, the switch, the cleanup after it, and discarding
what was created) is given by UpgradeSteps, one implementation per kind
of upgrade.

NOTE: One upgrade at a time is checked when an upgrade is created, not
locked: two administrators creating, or resuming, an upgrade at the
same moment on the same database are not prevented.
"""

import json
import logging
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import cache
from pathlib import Path
from typing import Any, Callable, Iterator, Protocol

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from scimodom.database.database import get_session
from scimodom.database.models import (
    Upgrade,
    UpgradeData,
    UpgradeDataAnnotation,
    UpgradeDataset,
    UpgradeGenomicAnnotation,
)
from scimodom.services.file import FileService, get_file_service
from scimodom.utils.specs.upgrade import (
    ACTIONS,
    NEXT_STEP,
    STEP_RESULT,
    UpgradeDatasetState,
    UpgradeErrorCode,
    UpgradeState,
    UpgradeStep,
)

logger = logging.getLogger(__name__)

# emptied after a switch or an abort
STAGING_MODELS = (
    UpgradeData,
    UpgradeDataAnnotation,
    UpgradeGenomicAnnotation,
    UpgradeDataset,
)


class UpgradeError(Exception):
    """An upgrade cannot do what was asked, e.g. in its current state."""


class UpgradeNotFoundError(UpgradeError):
    """No such upgrade."""


class UpgradeInProgressError(UpgradeError):
    """Another upgrade is in progress."""


class UpgradeStepError(UpgradeError):
    """A step failed: its error code is recorded, the cause is chained.

    :param step: Step that failed
    :param code: Error code recorded
    """

    def __init__(self, step: UpgradeStep, code: UpgradeErrorCode) -> None:
        super().__init__(f"Step '{step.value}' failed: {code.message}")
        self.step = step
        self.code = code


class UpgradeSteps(Protocol):
    """What the steps of an upgrade do, per kind of upgrade.

    Every method may be run again after a failure, and must then do
    the same as if it had run once. Nothing but switch writes to live
    rows; switch does not commit, the orchestrator does. The cleanup
    removes runtime artefacts of the upgrade (e.g. moves the gene cache
    into place); the staging tables are emptied by the orchestrator.
    """

    def get_datasets(self, upgrade: Upgrade) -> list[str]:
        """Return the datasets to stage (EUF IDs)."""
        ...

    def prepare(self, upgrade: Upgrade) -> None:
        """Stage what all datasets need, e.g. release files and genes."""
        ...

    def stage_dataset(self, upgrade: Upgrade, dataset_id: str) -> dict[str, Any]:
        """Stage one dataset, return its summary."""
        ...

    def validate(self, upgrade: Upgrade) -> dict[str, Any]:
        """Validate staging against live, return its summary."""
        ...

    def switch(self, upgrade: Upgrade) -> dict[str, Any]:
        """Sync staging into live and move the pointers, not committed."""
        ...

    def cleanup(self, upgrade: Upgrade) -> None:
        """Clean up after the switch, e.g. move the gene cache into place."""
        ...

    def discard(self, upgrade: Upgrade) -> None:
        """Delete what the upgrade created that nothing points to."""
        ...


@dataclass(frozen=True)
class UpgradeStatus:
    """Where an upgrade stands, and what to do next."""

    upgrade_id: int
    source: str
    release: str
    archive: str | None
    state: UpgradeState
    next_step: UpgradeStep | None
    error_code: UpgradeErrorCode | None
    action: str | None
    datasets: dict[UpgradeDatasetState, int] = field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None
    report_dir: Path | None = None

    @property
    def message(self) -> str | None:
        """Return the message of the error code, if any.

        :return: Message, or None
        """
        return None if self.error_code is None else self.error_code.message


class UpgradeOrchestrator:
    """Run upgrades, one at a time.

    :param session: SQLAlchemy ORM session
    :param file_service: File service
    :param steps_factory: Steps of an upgrade, by upgrade; None until a
    kind of upgrade is implemented
    """

    def __init__(
        self,
        session: Session,
        file_service: FileService,
        steps_factory: Callable[[Upgrade], UpgradeSteps] | None = None,
    ) -> None:
        self._session = session
        self._file_service = file_service
        self._steps_factory = steps_factory
        self._log_handler: logging.Handler | None = None

    # Records

    def create(
        self,
        source: str,
        release: str,
        archive: str | None,
        plan: dict[str, Any],
    ) -> Upgrade:
        """Create an upgrade, in state planned.

        This starts the write freeze. The plan is written to plan.json
        in the report directory.

        :param source: Annotation source
        :param release: Release to upgrade to
        :param archive: Archive serving the release
        :param plan: What each taxon gets
        :raise UpgradeInProgressError: If another upgrade is not final
        :raise UpgradeError: If the report directory exists
        :return: Upgrade
        """
        in_progress = self.get_in_progress()
        if in_progress is not None:
            raise UpgradeInProgressError(
                f"Upgrade {in_progress.id} is in progress "
                f"({in_progress.state}): resume or abort it first."
            )
        now = self._now()
        upgrade = Upgrade(
            source=source,
            release=release,
            archive=archive,
            state=UpgradeState.PLANNED.value,
            plan=plan,
            created_at=now,
            updated_at=now,
        )
        self._session.add(upgrade)
        self._session.flush()
        try:
            self._file_service.create_upgrade_dir(upgrade.id)
        except FileExistsError as exc:
            self._session.rollback()
            raise UpgradeError(
                f"The report directory of upgrade {upgrade.id} exists: "
                f"{exc.filename}. Move it away first."
            ) from exc
        self._file_service.write_upgrade_report(
            upgrade.id, "plan.json", json.dumps(plan, indent="\t")
        )
        self._session.commit()
        with self._report_log(upgrade):
            logger.info(f"Created upgrade {upgrade.id} to {source} release {release}.")
        return upgrade

    def _get(self, upgrade_id: int) -> Upgrade:
        """Get an upgrade.

        :param upgrade_id: Upgrade ID
        :raise UpgradeNotFoundError: If no such upgrade
        :return: Upgrade
        """
        upgrade = self._session.get(Upgrade, upgrade_id)
        if upgrade is None:
            raise UpgradeNotFoundError(f"No such upgrade {upgrade_id}.")
        return upgrade

    def get_upgrades(self) -> list[Upgrade]:
        """Get all upgrades, the latest first.

        :return: Upgrades
        """
        return list(
            self._session.execute(select(Upgrade).order_by(Upgrade.id.desc()))
            .scalars()
            .all()
        )

    def get_in_progress(self) -> Upgrade | None:
        """Get the upgrade in progress, i.e. not final, if any.

        There is one at most; the latest, otherwise.

        :return: Upgrade, or None
        """
        final = [state.value for state in UpgradeState if state.is_final]
        return (
            self._session.execute(
                select(Upgrade)
                .where(Upgrade.state.not_in(final))
                .order_by(Upgrade.id.desc())
            )
            .scalars()
            .first()
        )

    def get_status(self, upgrade_id: int) -> UpgradeStatus:
        """Get where an upgrade stands, and what to do next.

        :param upgrade_id: Upgrade ID
        :raise UpgradeNotFoundError: If no such upgrade
        :return: Status
        """
        upgrade = self._get(upgrade_id)
        state = UpgradeState(upgrade.state)
        code = (
            None if upgrade.error_code is None else UpgradeErrorCode(upgrade.error_code)
        )
        next_step = None if state.is_final else NEXT_STEP[state]
        action = None
        if code is not None and next_step is not None:
            action = ACTIONS[next_step].format(id=upgrade.id)
        counts = self._session.execute(
            select(UpgradeDataset.state, func.count())
            .where(UpgradeDataset.upgrade_id == upgrade.id)
            .group_by(UpgradeDataset.state)
        ).all()
        return UpgradeStatus(
            upgrade_id=upgrade.id,
            source=upgrade.source,
            release=upgrade.release,
            archive=upgrade.archive,
            state=state,
            next_step=next_step,
            error_code=code,
            action=action,
            datasets={UpgradeDatasetState(s): n for s, n in counts},
            created_at=upgrade.created_at,
            updated_at=upgrade.updated_at,
            report_dir=self._file_service.get_upgrade_dir(upgrade.id),
        )

    # Steps

    def stage(self, upgrade_id: int) -> None:
        """Stage an upgrade: run from planned to staged.

        The datasets are registered on the first run. Each pending or
        failed dataset is staged in its own transaction; a failed
        dataset is recorded and staging moves on. The upgrade is staged
        once every dataset is staged or excluded.

        :param upgrade_id: Upgrade ID
        :raise UpgradeError: If not planned
        :raise UpgradeStepError: If staging failed, or some datasets
        """
        upgrade = self._get_in_state(upgrade_id, UpgradeState.PLANNED)
        steps = self._get_steps(upgrade)
        with self._report_log(upgrade):
            with self._step(
                upgrade, UpgradeStep.STAGE, UpgradeErrorCode.STAGING_FAILED
            ):
                if not self._has_datasets(upgrade):
                    for dataset_id in steps.get_datasets(upgrade):
                        self._session.add(
                            UpgradeDataset(
                                upgrade_id=upgrade.id,
                                dataset_id=dataset_id,
                                state=UpgradeDatasetState.PENDING.value,
                            )
                        )
                    self._session.commit()
                steps.prepare(upgrade)
                self._session.commit()

            failed = 0
            for dataset_id in self._get_datasets_to_stage(upgrade):
                if not self._stage_dataset(upgrade, steps, dataset_id):
                    failed += 1
            if failed:
                logger.error(f"Upgrade {upgrade.id}: {failed} dataset(s) failed.")
                self._fail(upgrade, UpgradeErrorCode.DATASETS_FAILED)
                raise UpgradeStepError(
                    UpgradeStep.STAGE, UpgradeErrorCode.DATASETS_FAILED
                )
            self._complete(upgrade, UpgradeStep.STAGE)

    def validate(self, upgrade_id: int) -> None:
        """Validate the staged rows: run from staged to validated.

        :param upgrade_id: Upgrade ID
        :raise UpgradeError: If not staged
        :raise UpgradeStepError: If validation failed
        """
        upgrade = self._get_in_state(upgrade_id, UpgradeState.STAGED)
        steps = self._get_steps(upgrade)
        with self._report_log(upgrade):
            with self._step(
                upgrade, UpgradeStep.VALIDATE, UpgradeErrorCode.VALIDATION_FAILED
            ):
                summary = steps.validate(upgrade)
                self._update_summary(upgrade, {"validation": summary})
            self._complete(upgrade, UpgradeStep.VALIDATE)

    def switch(self, upgrade_id: int) -> None:
        """Switch live to the upgrade, then clean up.

        The switch and the state switched are committed together, in one
        transaction: on failure everything is rolled back, and the
        upgrade stays validated.

        :param upgrade_id: Upgrade ID
        :raise UpgradeError: If not validated
        :raise UpgradeStepError: If the switch, or the cleanup, failed
        """
        upgrade = self._get_in_state(upgrade_id, UpgradeState.VALIDATED)
        steps = self._get_steps(upgrade)
        with self._report_log(upgrade):
            with self._step(
                upgrade, UpgradeStep.SWITCH, UpgradeErrorCode.SWITCH_FAILED
            ):
                summary = steps.switch(upgrade)
                upgrade.state = UpgradeState.SWITCHED.value
                upgrade.error_code = None
                upgrade.updated_at = self._now()
                self._update_summary(upgrade, {"switch": summary})
                self._session.commit()
            logger.info(f"Switched upgrade {upgrade.id}.")
            self.cleanup(upgrade_id)

    def cleanup(self, upgrade_id: int) -> None:
        """Clean up after the switch: run from switched to completed.

        It is run again in full on resume. The staging tables are
        emptied last, after the dataset report.

        :param upgrade_id: Upgrade ID
        :raise UpgradeError: If not switched
        :raise UpgradeStepError: If the cleanup failed
        """
        upgrade = self._get_in_state(upgrade_id, UpgradeState.SWITCHED)
        steps = self._get_steps(upgrade)
        with self._report_log(upgrade):
            with self._step(
                upgrade, UpgradeStep.CLEANUP, UpgradeErrorCode.CLEANUP_FAILED
            ):
                steps.cleanup(upgrade)
                self._write_dataset_report(upgrade)
                self._clear_staging()
            self._complete(upgrade, UpgradeStep.CLEANUP)

    def resume(self, upgrade_id: int) -> None:
        """Run the next steps, up to (not including) the switch.

        After the switch, run the cleanup.

        :param upgrade_id: Upgrade ID
        :raise UpgradeError: If there is nothing to resume
        :raise UpgradeStepError: If a step failed
        """
        upgrade = self._get(upgrade_id)
        state = UpgradeState(upgrade.state)
        if state == UpgradeState.SWITCHED:
            self.cleanup(upgrade_id)
            return
        if state == UpgradeState.PLANNED:
            self.stage(upgrade_id)
            state = UpgradeState.STAGED
        if state == UpgradeState.STAGED:
            self.validate(upgrade_id)
            return
        raise UpgradeError(
            f"Nothing to resume for upgrade {upgrade_id} ({upgrade.state})."
        )

    def restage(self, upgrade_id: int, dataset_ids: list[str]) -> None:
        """Mark datasets to be staged again; the upgrade is planned again.

        :param upgrade_id: Upgrade ID
        :param dataset_ids: EUF IDs, of this upgrade
        :raise UpgradeError: If switched, completed or aborted, or if a
        dataset is not of this upgrade
        """
        upgrade = self._get(upgrade_id)
        if not UpgradeState(upgrade.state).freezes_writes:
            raise UpgradeError(f"Upgrade {upgrade_id} is {upgrade.state}.")
        rows = {
            row.dataset_id: row
            for row in self._session.execute(
                select(UpgradeDataset).where(
                    UpgradeDataset.upgrade_id == upgrade.id,
                    UpgradeDataset.dataset_id.in_(dataset_ids),
                )
            ).scalars()
        }
        missing = sorted(set(dataset_ids) - set(rows))
        if missing:
            raise UpgradeError(
                f"Not datasets of upgrade {upgrade_id}: {', '.join(missing)}."
            )
        for row in rows.values():
            row.state = UpgradeDatasetState.PENDING.value
            row.error_code = None
        upgrade.state = UpgradeState.PLANNED.value
        upgrade.error_code = None
        upgrade.updated_at = self._now()
        self._session.commit()

    def abort(self, upgrade_id: int) -> None:
        """Abort an upgrade, at any time before the switch.

        What the upgrade created that nothing points to is deleted, the
        dataset report is written, and the staging tables are emptied.
        Live rows are never involved; files are left in place.

        :param upgrade_id: Upgrade ID
        :raise UpgradeError: If switched, completed or aborted, or if it
        failed: the upgrade is then unchanged, and can be aborted again
        """
        upgrade = self._get(upgrade_id)
        if not UpgradeState(upgrade.state).freezes_writes:
            raise UpgradeError(f"Upgrade {upgrade_id} is {upgrade.state}.")
        with self._report_log(upgrade):
            try:
                if self._steps_factory is not None:
                    self._steps_factory(upgrade).discard(upgrade)
                    self._session.commit()
                self._write_dataset_report(upgrade)
                self._clear_staging()
            except Exception as exc:
                self._session.rollback()
                logger.error(f"Failed to abort upgrade {upgrade.id}.", exc_info=True)
                raise UpgradeError(
                    f"Failed to abort upgrade {upgrade.id}: {exc}"
                ) from exc
            upgrade.state = UpgradeState.ABORTED.value
            upgrade.error_code = None
            upgrade.updated_at = self._now()
            self._session.commit()
            logger.info(f"Aborted upgrade {upgrade.id}.")

    # Datasets

    def _has_datasets(self, upgrade: Upgrade) -> bool:
        return (
            self._session.execute(
                select(func.count()).where(UpgradeDataset.upgrade_id == upgrade.id)
            ).scalar_one()
            > 0
        )

    def _get_datasets_to_stage(self, upgrade: Upgrade) -> list[str]:
        to_stage = [
            UpgradeDatasetState.PENDING.value,
            UpgradeDatasetState.FAILED.value,
        ]
        return list(
            self._session.execute(
                select(UpgradeDataset.dataset_id)
                .where(
                    UpgradeDataset.upgrade_id == upgrade.id,
                    UpgradeDataset.state.in_(to_stage),
                )
                .order_by(UpgradeDataset.dataset_id)
            ).scalars()
        )

    def _stage_dataset(
        self, upgrade: Upgrade, steps: UpgradeSteps, dataset_id: str
    ) -> bool:
        # one transaction per dataset; any failure is recorded against the
        # dataset, its details logged, and staging moves on
        try:
            summary = steps.stage_dataset(upgrade, dataset_id)
            state, code = UpgradeDatasetState.STAGED, None
        except Exception:
            self._session.rollback()
            logger.error(f"Failed to stage dataset '{dataset_id}'.", exc_info=True)
            summary = None
            state, code = UpgradeDatasetState.FAILED, UpgradeErrorCode.DATASET_FAILED
        row = self._session.get_one(UpgradeDataset, (upgrade.id, dataset_id))
        row.state = state.value
        row.error_code = None if code is None else code.value
        row.summary = summary
        self._session.commit()
        return code is None

    def _write_dataset_report(self, upgrade: Upgrade) -> None:
        rows = self._session.execute(
            select(UpgradeDataset)
            .where(UpgradeDataset.upgrade_id == upgrade.id)
            .order_by(UpgradeDataset.dataset_id)
        ).scalars()
        # no field holds a tab or a new line: EUF IDs, codes, JSON
        lines = ["dataset_id\tstate\terror_code\tsummary"]
        for row in rows:
            summary = "" if row.summary is None else json.dumps(row.summary)
            lines.append(
                f"{row.dataset_id}\t{row.state}\t{row.error_code or ''}\t{summary}"
            )
        self._file_service.write_upgrade_report(
            upgrade.id, "per_dataset.tsv", "\n".join(lines) + "\n"
        )

    # Helpers

    @contextmanager
    def _step(
        self, upgrade: Upgrade, step: UpgradeStep, code: UpgradeErrorCode
    ) -> Iterator[None]:
        # The clean-up boundary of a step: any failure is rolled back,
        # recorded with its code, its details logged, and raised as an
        # UpgradeStepError with the cause chained. The state is unchanged.
        try:
            yield
        except Exception as exc:
            self._session.rollback()
            logger.error(
                f"Upgrade {upgrade.id}: step '{step.value}' failed.", exc_info=True
            )
            self._fail(upgrade, code)
            raise UpgradeStepError(step, code) from exc

    @contextmanager
    def _report_log(self, upgrade: Upgrade) -> Iterator[None]:
        # Also log to upgrade.log in the report directory, from INFO: the
        # scimodom logger is lowered to INFO meanwhile if it is above
        # (e.g. WARNING in production); the other handlers keep their own
        # level, so that the application log is unchanged. Nested (the
        # switch runs the cleanup), the outer one logs.
        if self._log_handler is not None:
            yield
            return
        handler = logging.FileHandler(
            Path(self._file_service.get_upgrade_dir(upgrade.id), "upgrade.log")
        )
        handler.setLevel(logging.INFO)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        scimodom_logger = logging.getLogger("scimodom")
        level = scimodom_logger.level
        if scimodom_logger.getEffectiveLevel() > logging.INFO:
            scimodom_logger.setLevel(logging.INFO)
        scimodom_logger.addHandler(handler)
        self._log_handler = handler
        try:
            yield
        finally:
            self._log_handler = None
            scimodom_logger.removeHandler(handler)
            scimodom_logger.setLevel(level)
            handler.close()

    def _get_in_state(self, upgrade_id: int, state: UpgradeState) -> Upgrade:
        upgrade = self._get(upgrade_id)
        if upgrade.state != state.value:
            raise UpgradeError(
                f"Upgrade {upgrade_id} is {upgrade.state}, not {state.value}."
            )
        return upgrade

    def _get_steps(self, upgrade: Upgrade) -> UpgradeSteps:
        if self._steps_factory is None:
            raise UpgradeError("No upgrade steps are available.")
        return self._steps_factory(upgrade)

    def _complete(self, upgrade: Upgrade, step: UpgradeStep) -> None:
        upgrade.state = STEP_RESULT[step].value
        upgrade.error_code = None
        upgrade.updated_at = self._now()
        self._session.commit()
        logger.info(f"Upgrade {upgrade.id}: step '{step.value}' done.")

    def _fail(self, upgrade: Upgrade, code: UpgradeErrorCode) -> None:
        upgrade.error_code = code.value
        upgrade.updated_at = self._now()
        self._session.commit()

    def _update_summary(self, upgrade: Upgrade, update: dict[str, Any]) -> None:
        # reassigned, so that the change of the JSON column is seen
        upgrade.summary = {**(upgrade.summary or {}), **update}

    def _clear_staging(self) -> None:
        """Empty the staging tables, all their rows.

        There is one upgrade at a time. On MariaDB, TRUNCATE recreates a
        table: it is instant and returns the space to disk, unlike DELETE.
        It is DDL, with an implicit commit, so it cannot be rolled back:
        it runs last, after an explicit commit. If it fails partway, the
        state is unchanged, and running the step again empties the rest.
        SQLite (tests) has no TRUNCATE: DELETE.
        """
        self._session.commit()
        truncate = self._session.get_bind().dialect.name == "mysql"
        for model in STAGING_MODELS:
            if truncate:
                self._session.execute(text(f"TRUNCATE TABLE {model.__tablename__}"))
            else:
                self._session.execute(delete(model))
        self._session.commit()

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)


@cache
def get_upgrade_orchestrator() -> UpgradeOrchestrator:
    """Instantiate an UpgradeOrchestrator.

    :return: Upgrade orchestrator instance
    """
    return UpgradeOrchestrator(
        session=get_session(),
        file_service=get_file_service(),
    )

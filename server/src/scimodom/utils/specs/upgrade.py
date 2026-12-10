"""Upgrade states, steps and error codes (#157).

The state of an upgrade is the last step it completed. A step that
fails leaves the state as it was and records an error code, so that
the same step runs again on resume. Error codes are stored in the
database: they are stable, never renamed nor reused, only added. Their
messages may change. The details of an error are not stored: they are
in the upgrade log, in the report directory.
"""

from enum import Enum


class UpgradeState(Enum):
    """Last step an upgrade completed.

    NOTE: The values are stored, and the database migration
    1c926beafa77 refuses to downgrade while an upgrade is not final.
    """

    PLANNED = "planned"  # created, the write freeze is on
    STAGED = "staged"  # every dataset staged (or excluded)
    VALIDATED = "validated"  # staging validated against live
    SWITCHED = "switched"  # live switched, the write freeze is off
    COMPLETED = "completed"  # cleaned up: final
    ABORTED = "aborted"  # staging discarded, live untouched: final

    @property
    def is_final(self) -> bool:
        """Return whether the upgrade is over.

        Until then, it is the one upgrade in progress: no other can
        start, as it may still use the staging tables.

        :return: True if completed or aborted
        """
        return self in (UpgradeState.COMPLETED, UpgradeState.ABORTED)

    @property
    def freezes_writes(self) -> bool:
        """Return whether writes to live data are frozen.

        From the creation of the upgrade until its switch.

        :return: True if planned, staged, or validated
        """
        return self in (
            UpgradeState.PLANNED,
            UpgradeState.STAGED,
            UpgradeState.VALIDATED,
        )


class UpgradeStep(Enum):
    """Steps of an upgrade, each run after a state."""

    STAGE = "stage"
    VALIDATE = "validate"
    SWITCH = "switch"
    CLEANUP = "cleanup"


# the step that follows a state, and the state it leads to
NEXT_STEP: dict[UpgradeState, UpgradeStep] = {
    UpgradeState.PLANNED: UpgradeStep.STAGE,
    UpgradeState.STAGED: UpgradeStep.VALIDATE,
    UpgradeState.VALIDATED: UpgradeStep.SWITCH,
    UpgradeState.SWITCHED: UpgradeStep.CLEANUP,
}
STEP_RESULT: dict[UpgradeStep, UpgradeState] = {
    UpgradeStep.STAGE: UpgradeState.STAGED,
    UpgradeStep.VALIDATE: UpgradeState.VALIDATED,
    UpgradeStep.SWITCH: UpgradeState.SWITCHED,
    UpgradeStep.CLEANUP: UpgradeState.COMPLETED,
}


class UpgradeErrorCode(Enum):
    """Why a step failed (stored, stable)."""

    STAGING_FAILED = "staging_failed"
    DATASETS_FAILED = "datasets_failed"
    VALIDATION_FAILED = "validation_failed"
    SWITCH_FAILED = "switch_failed"
    CLEANUP_FAILED = "cleanup_failed"

    # dataset level, cf. UpgradeDatasetState
    DATASET_FAILED = "dataset_failed"

    @property
    def message(self) -> str:
        """Return the message of this code.

        :return: Message
        """
        return _MESSAGES[self]


_MESSAGES: dict[UpgradeErrorCode, str] = {
    UpgradeErrorCode.STAGING_FAILED: "Staging failed.",
    UpgradeErrorCode.DATASETS_FAILED: "Staging failed for some datasets.",
    UpgradeErrorCode.VALIDATION_FAILED: "Validation of the staged rows failed.",
    UpgradeErrorCode.SWITCH_FAILED: (
        "The switch failed and was rolled back: live is unchanged."
    ),
    UpgradeErrorCode.CLEANUP_FAILED: (
        "The cleanup after the switch failed: the new state is live."
    ),
    UpgradeErrorCode.DATASET_FAILED: "Staging failed for this dataset.",
}

# what to do when a step failed, cf. the documentation
ACTIONS: dict[UpgradeStep, str] = {
    UpgradeStep.STAGE: (
        "Fix the cause, then 'flask upgrade resume {id}' stages the failed "
        "and pending datasets, or 'flask upgrade abort {id}'."
    ),
    UpgradeStep.VALIDATE: (
        "Fix the cause, re-stage the datasets concerned with "
        "'flask upgrade restage {id} EUFID...', then 'flask upgrade resume "
        "{id}', or 'flask upgrade abort {id}'."
    ),
    UpgradeStep.SWITCH: (
        "Fix the cause, then run the switch again, or 'flask upgrade abort {id}'."
    ),
    UpgradeStep.CLEANUP: (
        "Fix the cause, then 'flask upgrade resume {id}' runs the cleanup "
        "again; or fix forward, or restore the backup."
    ),
}


class UpgradeDatasetState(Enum):
    """State of a dataset in an upgrade (stored)."""

    PENDING = "pending"
    STAGED = "staged"
    FAILED = "failed"
    EXCLUDED = "excluded"

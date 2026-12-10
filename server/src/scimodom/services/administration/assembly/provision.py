"""Classes and methods for assembly provisioning."""

import logging
from dataclasses import dataclass, field
from functools import cache

from requests import RequestException
from sqlalchemy.exc import NoResultFound

from scimodom.services.administration import ProvisioningError
from scimodom.services.assembly import (
    AssemblyService,
    AssemblyVersionError,
    get_assembly_service,
)
from scimodom.services.freeze import (
    FreezeService,
    WritesFrozenError,
    get_freeze_service,
)

logger = logging.getLogger(__name__)


class AssemblyProvisioningError(ProvisioningError):
    """Failed to plan or provision the current assembly.

    Nothing else was attempted.
    """


@dataclass(frozen=True)
class AssemblyProvisioningPlan:
    """What will be provisioned (no side effects).

    The other assemblies are only known once the current assembly
    exists (they are read from its manifest). Without assembly_id, the
    taxon has no current assembly yet: it is recorded first (set-up of
    a new taxon).
    """

    assembly_id: int | None
    taxa_id: int
    assembly_name: str
    release: str
    archive: str
    alt_name: str | None = None

    @property
    def is_new(self) -> bool:
        """Return whether the current assembly is to be recorded.

        :return: True if the taxon has no current assembly yet
        """
        return self.assembly_id is None


@dataclass(frozen=True)
class AssemblyProvisioningResult:
    """What has been provisioned."""

    taxa_id: int
    current_assembly_name: str
    added: list[str] = field(default_factory=list)
    failed: dict[str, Exception] = field(default_factory=dict)

    @property
    def is_complete(self) -> bool:
        """Return provisioning status.

        :return: True if completed,
        False if failed
        """
        return not self.failed


class AssemblyProvisioningService:
    """Provide a utility class to set up assemblies.

    :param assembly_service: Assembly service
    :param freeze_service: Freeze service
    """

    def __init__(
        self, assembly_service: AssemblyService, freeze_service: FreezeService
    ) -> None:
        self._assembly_service = assembly_service
        self._freeze_service = freeze_service

    def plan(
        self,
        taxa_id: int,
        release: str,
        archive: str,
        alt_name: str | None = None,
    ) -> AssemblyProvisioningPlan:
        """Resolve the current assembly for taxa_id.

        If the taxon has no current assembly, it is the one the
        release is built on, as reported by the provider (read only).

        :param taxa_id: NCBI taxon
        :param release: Ensembl release to obtain the files from
        :param archive: Ensembl archive to obtain the files from
        :param alt_name: Alternative name e.g. hg38, for a new assembly
        :raise AssemblyProvisioningError: If no such taxon; if the
        archive does not serve the release, or Ensembl cannot be reached
        (new assembly); if alt_name differs from that of the current
        assembly
        :return: Provisioning plan
        """
        try:
            assembly = self._assembly_service.get_current(taxa_id)
        except NoResultFound:
            return self._plan_new(taxa_id, release, archive, alt_name)
        if alt_name is not None and alt_name != assembly.alt_name:
            raise AssemblyProvisioningError(
                f"'{assembly.name}' is already the current assembly of taxon "
                f"'{taxa_id}', with alternative name '{assembly.alt_name}'."
            )
        return AssemblyProvisioningPlan(
            assembly.id,
            assembly.taxa_id,
            assembly.name,
            release,
            archive,
            assembly.alt_name,
        )

    def _plan_new(
        self,
        taxa_id: int,
        release: str,
        archive: str,
        alt_name: str | None,
    ) -> AssemblyProvisioningPlan:
        # Called while handling the NoResultFound of get_current: the
        # taxon has no current assembly, or does not exist, which is only
        # known here, when its organism name is needed. Every error is
        # raised "from" its own cause, which hides that NoResultFound.
        try:
            self._assembly_service.validate_release(release, archive)
            name = self._assembly_service.get_default_coord_system_version(
                taxa_id, archive
            )
        except NoResultFound as exc:
            # get_default_coord_system_version looks up the organism name
            # of the taxon (ncbi_taxa) to request its gene build
            raise AssemblyProvisioningError(f"No such taxon '{taxa_id}'.") from exc
        except AssemblyVersionError as exc:
            raise AssemblyProvisioningError(str(exc)) from exc
        except RequestException as exc:
            raise AssemblyProvisioningError(
                f"Failed to get the assembly of Ensembl release {release} "
                f"({archive}) for taxon '{taxa_id}'. {exc}"
            ) from exc
        return AssemblyProvisioningPlan(None, taxa_id, name, release, archive, alt_name)

    def execute(
        self,
        plan: AssemblyProvisioningPlan,
    ) -> AssemblyProvisioningResult:
        """Set up the current assembly, then the others.

        A new current assembly is recorded first; if its set-up fails,
        the records created are removed, so that the command can be run
        again, e.g. with another release. If the current assembly
        fails, nothing else is attempted.
        The other assemblies (chain files to the current one) are
        all attempted and failures are reported in the result.
        Existing assemblies are skipped.

        :param plan: Plan
        :raise AssemblyProvisioningError: If the current assembly fails,
        or if an upgrade freezes writes (nothing is done)
        :return: Provisioning result
        """
        try:
            self._freeze_service.assert_writable()
        except WritesFrozenError as exc:
            raise AssemblyProvisioningError(str(exc)) from exc
        created = []
        # Any failure is caught: this is the clean-up boundary. The
        # records created are removed, the files were removed by
        # create_current, and the cause is chained.
        try:
            if plan.is_new:
                assembly, created = self._assembly_service.add_current_records(
                    plan.taxa_id, plan.assembly_name, plan.alt_name
                )
            else:
                assembly = self._assembly_service.get_by_id(plan.assembly_id)
            self._assembly_service.create_current(
                assembly,
                plan.release,
                plan.archive,
            )
        except Exception as exc:
            self._assembly_service.discard_current_records(created)
            raise AssemblyProvisioningError(
                f"Failed to provision current assembly '{plan.assembly_name}'. "
                f"{exc}"
            ) from exc

        added: list[str] = []
        failed: dict[str, Exception] = {}
        for name in self._assembly_service.get_coord_system_versions(
            plan.taxa_id,
        ):
            if name == plan.assembly_name:
                continue
            try:
                self._assembly_service.add_version(plan.taxa_id, name)
            except Exception as exc:
                logger.warning(
                    f"Failed to provision assembly '{name}'.",
                    exc_info=True,
                )
                failed[name] = exc
            else:
                added.append(name)
        return AssemblyProvisioningResult(
            taxa_id=plan.taxa_id,
            current_assembly_name=plan.assembly_name,
            added=added,
            failed=failed,
        )


@cache
def get_assembly_provisioning_service() -> AssemblyProvisioningService:
    """Instantiate an AssemblyProvisioningService.

    :return: Assembly provisioning service instance
    """
    return AssemblyProvisioningService(
        assembly_service=get_assembly_service(),
        freeze_service=get_freeze_service(),
    )

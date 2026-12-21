"""Classes and methods for assembly provisioning."""

import logging
from dataclasses import dataclass, field
from functools import cache

from requests.exceptions import HTTPError

from scimodom.services.administration import ProvisioningError
from scimodom.services.assembly import (
    AssemblyService,
    get_assembly_service,
)
from scimodom.services.web import is_not_found

logger = logging.getLogger(__name__)


class AssemblyProvisioningError(ProvisioningError):
    """Failed to provision an assembly; no chain was attempted."""


@dataclass(frozen=True)
class AssemblyProvisioningPlan:
    """What will be provisioned.

    The assembly is the one the release is on. The chains are only
    known once its files exist (they are read from its manifest).
    """

    taxa_id: int
    assembly_name: str
    release: int
    archive: str
    alt_name: str | None = None


@dataclass(frozen=True)
class AssemblyProvisioningResult:
    """What has been provisioned."""

    taxa_id: int
    assembly_name: str
    added: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    failed: dict[str, Exception] = field(default_factory=dict)

    @property
    def is_complete(self) -> bool:
        """Return provisioning status.

        :return: True if completed (chains not served are not
        failures), False if failed
        """
        return not self.failed


class AssemblyProvisioningService:
    """Provide a utility class to set up assemblies.

    :param assembly_service: Assembly service
    """

    def __init__(self, assembly_service: AssemblyService) -> None:
        self._assembly_service = assembly_service

    def plan(
        self,
        taxa_id: int,
        release: int,
        archive: str,
        alt_name: str | None = None,
    ) -> AssemblyProvisioningPlan:
        """Resolve the assembly a release is on.

        :param taxa_id: NCBI taxon
        :param release: Ensembl release to obtain the files from
        :param archive: Ensembl archive to obtain the files from
        :param alt_name: Alternative name, e.g. hg38
        :raise NoResultFound: If no such taxon
        :return: Provisioning plan
        """
        assembly_name = self._assembly_service.get_provider_assembly_name(
            taxa_id, archive
        )
        return AssemblyProvisioningPlan(
            taxa_id, assembly_name, release, archive, alt_name
        )

    def execute(
        self,
        plan: AssemblyProvisioningPlan,
    ) -> AssemblyProvisioningResult:
        """Set up the assembly, then its chains.

        Files already in place are kept: an assembly with its record
        and files is not set up again. If the assembly fails, nothing
        else is attempted. The chains (from the assemblies the provider
        maps onto this one, cf. AssemblyService.get_coord_system_versions)
        are all attempted, but those that exist; those not served and
        failures are reported in the result.

        :param plan: Plan
        :raise AssemblyProvisioningError: If the assembly fails
        :return: Provisioning result
        """
        try:
            assembly = self._assembly_service.create(
                plan.taxa_id,
                plan.assembly_name,
                plan.release,
                plan.archive,
                alt_name=plan.alt_name,
            )
            sources = self._assembly_service.get_coord_system_versions(assembly)
        except Exception as exc:
            raise AssemblyProvisioningError(
                f"Failed to provision assembly '{plan.assembly_name}'. {exc}"
            ) from exc

        added: list[str] = []
        missing: list[str] = []
        failed: dict[str, Exception] = {}
        for name in sources:
            if name == assembly.name or self._assembly_service.has_chain(
                name, assembly
            ):
                continue
            try:
                self._assembly_service.add_chain(assembly, name)
            except HTTPError as exc:
                if is_not_found(exc):
                    missing.append(name)
                else:
                    self._log_failed(name, assembly.name)
                    failed[name] = exc
            except Exception as exc:
                self._log_failed(name, assembly.name)
                failed[name] = exc
            else:
                added.append(name)
        return AssemblyProvisioningResult(
            taxa_id=plan.taxa_id,
            assembly_name=plan.assembly_name,
            added=added,
            missing=missing,
            failed=failed,
        )

    @staticmethod
    def _log_failed(name: str, assembly_name: str) -> None:
        logger.warning(
            f"Failed to add chain '{name}' to '{assembly_name}'.", exc_info=True
        )


@cache
def get_assembly_provisioning_service() -> AssemblyProvisioningService:
    """Instantiate an AssemblyProvisioningService.

    :return: Assembly provisioning service instance
    """
    return AssemblyProvisioningService(assembly_service=get_assembly_service())

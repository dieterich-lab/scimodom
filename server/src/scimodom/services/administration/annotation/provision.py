"""Classes and methods for annotation provisioning."""

import logging
from dataclasses import dataclass
from functools import cache

from sqlalchemy.exc import NoResultFound

from scimodom.services.administration import ProvisioningError
from scimodom.services.annotation import (
    AnnotationNotFoundError,
    AnnotationService,
    get_annotation_service,
)
from scimodom.services.assembly import (
    AssemblyManifestNotFoundError,
    AssemblyService,
    get_assembly_service,
)
from scimodom.utils.specs.enums import AnnotationSource

logger = logging.getLogger(__name__)


class AnnotationProvisioningError(ProvisioningError):
    """Failed to plan or provision an annotation."""


@dataclass(frozen=True)
class AnnotationProvisioningPlan:
    """What will be provisioned (no side effects).

    The first annotation of a source on an assembly, which becomes
    current. Replacing a current annotation is an upgrade.
    """

    taxa_id: int
    source: AnnotationSource
    assembly_name: str
    release: str
    archive: str


@dataclass(frozen=True)
class AnnotationProvisioningResult:
    """What has been provisioned."""

    taxa_id: int
    source: AnnotationSource
    assembly_name: str
    annotation_id: int
    release: str


class AnnotationProvisioningService:
    """Provide a utility class to set up annotations.

    :param annotation_service: Annotation service
    :param assembly_service: Assembly service
    """

    def __init__(
        self,
        annotation_service: AnnotationService,
        assembly_service: AssemblyService,
    ) -> None:
        self._annotation_service = annotation_service
        self._assembly_service = assembly_service

    def plan(
        self,
        source: AnnotationSource,
        taxa_id: int,
        assembly_name: str,
        release: str,
        archive: str,
    ) -> AnnotationProvisioningPlan:
        """Check that an annotation can be added to an assembly.

        The assembly must be of the taxon, and installed (manifest); it
        must have no current annotation of the source (replacing it is
        an upgrade); a release already recorded must have the same
        archive.

        :param source: Annotation source
        :param taxa_id: NCBI taxon
        :param assembly_name: Assembly name (exact match)
        :param release: Release of the source
        :param archive: Where the source serves the release
        :raise AnnotationProvisioningError: If the source is not
        supported, or the annotation cannot be added
        :return: Provisioning plan
        """
        if source == AnnotationSource.GTRNADB:
            raise AnnotationProvisioningError("Not implemented for GtRNAdb.")
        try:
            assembly = self._assembly_service.get_by_name(assembly_name)
        except NoResultFound:
            assembly = None
        if assembly is None or assembly.taxa_id != taxa_id:
            raise AnnotationProvisioningError(
                f"No assembly '{assembly_name}' for taxon '{taxa_id}': add it "
                "first, cf. `flask assembly add`."
            )
        try:
            self._assembly_service.get_coord_system_versions(assembly)
        except AssemblyManifestNotFoundError as exc:
            raise AnnotationProvisioningError(
                f"Assembly '{assembly_name}' is not installed: add it first, "
                "cf. `flask assembly add`."
            ) from exc
        try:
            current = self._annotation_service.get_current(source, assembly.id)
        except AnnotationNotFoundError:
            current = None
        if current is not None:
            raise AnnotationProvisioningError(
                f"Assembly '{assembly_name}' already has a current {source.value} "
                f"annotation (release {current.release}): replacing it is an "
                "upgrade."
            )
        recorded = self._annotation_service.get_release(source, release)
        if recorded is not None and recorded.archive != archive:
            raise AnnotationProvisioningError(
                f"Release {release} of {source.value} is recorded with archive "
                f"'{recorded.archive}', not '{archive}'."
            )
        return AnnotationProvisioningPlan(
            taxa_id, source, assembly_name, release, archive
        )

    def execute(
        self,
        plan: AnnotationProvisioningPlan,
    ) -> AnnotationProvisioningResult:
        """Set up the annotation, and make it current.

        Cf. AnnotationService.add: one transaction, an annotation left
        over from a previous attempt is reused.

        :param plan: Plan
        :raise AnnotationProvisioningError: If the annotation fails
        :return: Provisioning result
        """
        try:
            assembly = self._assembly_service.get_by_name(plan.assembly_name)
            annotation = self._annotation_service.add(
                plan.source, assembly, plan.release, plan.archive
            )
        except Exception as exc:
            raise AnnotationProvisioningError(
                f"Failed to provision the {plan.source.value} annotation release "
                f"{plan.release} of '{plan.assembly_name}'. {exc}"
            ) from exc
        return AnnotationProvisioningResult(
            plan.taxa_id, plan.source, plan.assembly_name, annotation.id, plan.release
        )


@cache
def get_annotation_provisioning_service() -> AnnotationProvisioningService:
    """Instantiate an AnnotationProvisioningService.

    :return: Annotation provisioning service instance
    """
    return AnnotationProvisioningService(
        annotation_service=get_annotation_service(),
        assembly_service=get_assembly_service(),
    )

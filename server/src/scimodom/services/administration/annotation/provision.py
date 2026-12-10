"""Classes and methods for annotation provisioning."""

import logging
from dataclasses import dataclass
from functools import cache

from requests import RequestException
from sqlalchemy.exc import NoResultFound

from scimodom.services.administration import ProvisioningError
from scimodom.services.annotation import (
    AnnotationNotFoundError,
    AnnotationService,
    AnnotationVersionError,
    get_annotation_service,
)
from scimodom.services.assembly import (
    AssemblyManifestNotFoundError,
    AssemblyService,
    get_assembly_service,
)
from scimodom.services.freeze import (
    FreezeService,
    WritesFrozenError,
    get_freeze_service,
)
from scimodom.utils.specs.enums import AnnotationSource

logger = logging.getLogger(__name__)


class AnnotationProvisioningError(ProvisioningError):
    """Failed to plan or provision the current annotation."""


@dataclass(frozen=True)
class AnnotationProvisioningPlan:
    """What will be provisioned (no side effects).

    Without annotation_id, the taxon has no current annotation of the
    source yet: it is recorded first (set-up of a new taxon), on the
    current assembly.
    """

    annotation_id: int | None
    taxa_id: int
    source: AnnotationSource
    assembly_name: str
    release: str
    archive: str

    @property
    def is_new(self) -> bool:
        """Return whether the current annotation is to be recorded.

        :return: True if the taxon has no current annotation yet
        """
        return self.annotation_id is None


@dataclass(frozen=True)
class AnnotationProvisioningResult:
    """What has been provisioned."""

    taxa_id: int
    source: AnnotationSource
    annotation_id: int
    release: str


class AnnotationProvisioningService:
    """Provide a utility class to set up annotations.

    :param annotation_service: Annotation service
    :param assembly_service: Assembly service
    :param freeze_service: Freeze service
    """

    def __init__(
        self,
        annotation_service: AnnotationService,
        assembly_service: AssemblyService,
        freeze_service: FreezeService,
    ) -> None:
        self._annotation_service = annotation_service
        self._assembly_service = assembly_service
        self._freeze_service = freeze_service

    def plan(
        self,
        source: AnnotationSource,
        taxa_id: int,
        release: str,
        archive: str,
    ) -> AnnotationProvisioningPlan:
        """Resolve the current annotation of a source for taxa_id.

        A current annotation must be of this release and archive:
        changing it is an upgrade. Otherwise, the current assembly must
        be installed (manifest), the release must be served by the
        source on that assembly (read only), and a release already
        recorded must have the same archive. The release is not compared
        with that of the manifest: an annotation release may differ from
        the release the assembly files were installed from.

        :param source: Annotation source
        :param taxa_id: NCBI taxon
        :param release: Release of the source
        :param archive: Where the source serves the release
        :raise AnnotationProvisioningError: If the source is not
        supported; if the current annotation is of another release or
        archive; if no current assembly, or not installed, if the
        release does not match, or the source cannot be reached (new
        annotation)
        :return: Provisioning plan
        """
        if source == AnnotationSource.GTRNADB:
            raise AnnotationProvisioningError("Not implemented for GtRNAdb.")

        try:
            annotation = self._annotation_service.get_current(source, taxa_id)
        except AnnotationNotFoundError:
            return self._plan_new(source, taxa_id, release, archive)
        current = (annotation.release, annotation.inst_release.archive)
        if current != (release, archive):
            raise AnnotationProvisioningError(
                f"The current {source.value} annotation of taxon '{taxa_id}' "
                f"is release {current[0]} ({current[1]}), not {release} "
                f"({archive}): changing it is an upgrade."
            )
        return AnnotationProvisioningPlan(
            annotation.id,
            taxa_id,
            source,
            annotation.inst_assembly.name,
            release,
            archive,
        )

    def _plan_new(
        self,
        source: AnnotationSource,
        taxa_id: int,
        release: str,
        archive: str,
    ) -> AnnotationProvisioningPlan:
        # Called while handling the AnnotationNotFoundError of get_current;
        # errors with a cause are raised "from" it, the others "from None":
        # that AnnotationNotFoundError is expected, not a cause.
        try:
            assembly = self._assembly_service.get_current(taxa_id)
            installed = self._assembly_service.get_coord_system_versions(taxa_id)
        except NoResultFound as exc:
            raise AnnotationProvisioningError(
                f"Taxon '{taxa_id}' has no current assembly: add it first."
            ) from exc
        except AssemblyManifestNotFoundError as exc:
            raise AnnotationProvisioningError(
                f"The current assembly '{assembly.name}' of taxon '{taxa_id}' is "
                "not installed: add it first."
            ) from exc
        if assembly.name not in installed:
            raise AnnotationProvisioningError(
                f"The current assembly '{assembly.name}' of taxon '{taxa_id}' is "
                f"not the one installed ({', '.join(installed)})."
            ) from None
        recorded = self._annotation_service.get_release(source, release)
        if recorded is not None and recorded.archive != archive:
            raise AnnotationProvisioningError(
                f"Release {release} of {source.value} is recorded with archive "
                f"'{recorded.archive}', not '{archive}'."
            ) from None
        try:
            self._annotation_service.validate_release(
                source, assembly, release, archive
            )
        except AnnotationVersionError as exc:
            raise AnnotationProvisioningError(str(exc)) from exc
        except RequestException as exc:
            raise AnnotationProvisioningError(
                f"Failed to validate {source.value} release {release} "
                f"({archive}) for taxon '{taxa_id}'. {exc}"
            ) from exc
        return AnnotationProvisioningPlan(
            None, taxa_id, source, assembly.name, release, archive
        )

    def execute(
        self,
        plan: AnnotationProvisioningPlan,
    ) -> AnnotationProvisioningResult:
        """Set up the current annotation.

        A new current annotation is recorded first; if its set-up fails,
        the records created are removed, so that the command can be run
        again, e.g. with another release. An annotation that has its
        records in the database is skipped.

        :param plan: Plan
        :raise AnnotationProvisioningError: If the annotation fails, or if
        an upgrade freezes writes (nothing is done)
        :return: Provisioning result
        """
        try:
            self._freeze_service.assert_writable()
        except WritesFrozenError as exc:
            raise AnnotationProvisioningError(str(exc)) from exc
        created = []
        # Any failure is caught: this is the clean-up boundary. The
        # records created are removed, the files and genomic annotation
        # were removed by create_current, and the cause is
        # chained.
        try:
            if plan.is_new:
                annotation, created = self._annotation_service.add_current_records(
                    plan.source, plan.taxa_id, plan.release, plan.archive
                )
                annotation_id = annotation.id
            else:
                annotation_id = plan.annotation_id
            self._annotation_service.create_current(plan.source, plan.taxa_id)
        except Exception as exc:
            self._annotation_service.discard_current_records(plan.source, created)
            raise AnnotationProvisioningError(
                f"Failed to provision the {plan.source.value} annotation "
                f"release {plan.release} of taxon '{plan.taxa_id}'. {exc}"
            ) from exc
        return AnnotationProvisioningResult(
            plan.taxa_id, plan.source, annotation_id, plan.release
        )


@cache
def get_annotation_provisioning_service() -> AnnotationProvisioningService:
    """Instantiate an AnnotationProvisioningService.

    :return: Annotation provisioning service instance
    """
    return AnnotationProvisioningService(
        annotation_service=get_annotation_service(),
        assembly_service=get_assembly_service(),
        freeze_service=get_freeze_service(),
    )

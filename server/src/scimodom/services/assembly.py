"""Classes and methods for (Ensembl) assemblies."""

import json
import logging
from functools import cache
from pathlib import Path
from typing import Any, TextIO

from requests.exceptions import HTTPError
from sqlalchemy import select
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from scimodom.database.database import Base, get_session
from scimodom.database.models import Assembly, CurrentAssembly, Taxa
from scimodom.services.ensembl import (
    EnsemblAssemblyClient,
    get_ensembl_assembly_client,
)
from scimodom.services.external import ExternalService, get_external_service
from scimodom.services.file import FileService, get_file_service
from scimodom.services.web import WebService, get_web_service, is_not_found
from scimodom.utils.specs.enums import (
    AnnotationSource,
    AssemblyFileType,
    ImportLimits,
)
from scimodom.utils.specs.manifest import (
    build_manifest,
    get_archive,
    get_coord_system_versions,
    get_provider,
    get_release,
)

logger = logging.getLogger(__name__)


class AssemblyNotFoundError(Exception):
    """Exception for handling a non-existing Assembly."""


class AssemblyManifestNotFoundError(Exception):
    """Exception for handling a missing assembly manifest."""


class AssemblyVersionError(Exception):
    """Exception for handling an Assembly version mismatch."""


class AssemblyAbortedError(Exception):
    """Exception for handling assembly creation.

    Handle general errors associated with adding or
    creating assemblies e.g. request streaming, etc.
    """


class LiftOverError(Exception):
    """Exception for handling errors in liftover."""


class AssemblyService:
    """Utility class to manage assemblies.

    This service orchestrates the database, the file system, and
    the downloads. Everything specific to Ensembl is delegated
    to EnsemblAssemblyClient.

    :param session: SQLAlchemy ORM session
    :param external_service: External service instance
    :param web_service: The web service
    :param file_service: The file service
    :param ensembl_client: Client for Ensembl
    """

    def __init__(
        self,
        session: Session,
        external_service: ExternalService,
        web_service: WebService,
        file_service: FileService,
        ensembl_client: EnsemblAssemblyClient,
    ) -> None:
        self._session = session
        self._external_service = external_service
        self._web_service = web_service
        self._file_service = file_service
        self._ensembl_client = ensembl_client

    def is_current(self, assembly: Assembly) -> bool:
        """Check if an assembly is the current one of its taxon.

        This is read from the database on each call (not cached).

        :param assembly: Assembly instance
        :return: True if current_assembly points to it, else False
        """
        current = self._session.get(CurrentAssembly, assembly.taxa_id)
        return current is not None and current.assembly_id == assembly.id

    def get_current(self, taxa_id: int) -> Assembly:
        """Retrieve the current assembly for taxa_id.

        :param taxa_id: NCBI taxon
        :raise NoResultFound: If no current assembly
        :return: Assembly
        """
        return self._session.execute(
            select(Assembly)
            .join(CurrentAssembly, CurrentAssembly.assembly_id == Assembly.id)
            .where(CurrentAssembly.taxa_id == taxa_id)
        ).scalar_one()

    def get_by_id(self, assembly_id: int) -> Assembly:
        """Retrieve assembly by ID.

        :param assembly_id: Assembly ID
        :raise NoResultFound: If no such assembly.
        :return: Assembly
        """
        return self._session.get_one(Assembly, assembly_id)

    def get_by_taxa_and_name(
        self,
        taxa_id: int,
        assembly_name: str,
    ) -> Assembly:
        """Retrieve assembly by taxa ID and name.

        :param taxa_id: Taxonomy ID
        :param assembly_name: Assembly name
        :raise NoResultFound: If no such assembly.
        :return: Assembly
        """
        return self._session.execute(
            select(Assembly).filter_by(taxa_id=taxa_id, name=assembly_name)
        ).scalar_one()

    def get_assemblies(
        self, taxa_id: int | None = None, current: bool | None = None
    ) -> list[dict[str, Any]]:
        """Get installed assemblies.

        The snapshot is that of the taxon, not of the assembly:
        there is one manifest per taxon, written for the current
        assembly, and add_version installs every other assembly of
        that taxon from the release it records, i.e. they all come
        from the same snapshot.

        :param taxa_id: NCBI taxon or None
        :param current: True for the current assemblies only, False
        for the others only, or None for all of them
        :return: Assemblies
        """
        is_current = CurrentAssembly.assembly_id.is_not(None)
        query = (
            select(Assembly, Taxa, is_current.label("current"))
            .join(Taxa, Assembly.inst_taxa)
            .outerjoin(CurrentAssembly, CurrentAssembly.assembly_id == Assembly.id)
        )
        if taxa_id is not None:
            query = query.where(Assembly.taxa_id == taxa_id)
        if current is not None:
            query = query.where(is_current if current else ~is_current)

        sources: dict[int, dict | None] = {}
        catalog = []
        for row in self._session.execute(
            query.order_by(Assembly.taxa_id, Assembly.name)
        ):
            if row.Assembly.taxa_id not in sources:
                sources[row.Assembly.taxa_id] = self._get_installed_source(
                    row.Assembly.taxa_id
                )
            catalog.append(
                {
                    "id": row.Assembly.id,
                    "name": row.Assembly.name,
                    "alt_name": row.Assembly.alt_name,
                    "taxa_id": row.Assembly.taxa_id,
                    "taxa_name": row.Taxa.name,
                    "current": bool(row.current),
                    "source": sources[row.Assembly.taxa_id],
                }
            )
        return catalog

    def get_chroms(self, taxa_id: int) -> list[dict[str, str | int]]:
        """Get the content of `CHROM file` of the current assembly.

        :param taxa_id: NCBI taxon
        :raise AssemblyNotFoundError: If no current assembly
        :return: chromosome names and their size
        """
        chroms = []
        with self._open_assembly_file(taxa_id, AssemblyFileType.CHROM) as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                chrom, size = line.split(None, 1)
                chroms.append({"chrom": chrom, "size": int(size.strip())})
        return chroms

    def create_lifted_file(
        self,
        assembly: Assembly,
        raw_file: str,
        unmapped_file: str | None = None,
        threshold: float = ImportLimits.LIFTOVER.max,
    ) -> TextIO:
        """Liftover records to current assembly.

        :param assembly: Assembly instance
        :param raw_file: BED file to be lifted over
        :param unmapped_file: Unmapped features
        :param threshold: Threshold for raising LiftOverError
        :raise AssemblyVersionError: If current assembly
        :return: File handle pointing to the liftedOver features
        """
        if self.is_current(assembly):
            raise AssemblyVersionError("Cannot liftover for current assembly.")

        chain_file = self._file_service.get_assembly_file_path(
            assembly.taxa_id,
            file_type=AssemblyFileType.CHAIN,
            assembly_name=assembly.name,
        )

        raw_lines = self._file_service.count_lines(raw_file)
        lifted_file, unmapped_file = self._external_service.get_crossmap_output(
            raw_file, chain_file.as_posix(), unmapped_file
        )

        unmapped_lines = self._file_service.count_lines(unmapped_file)
        unmapped_fraction = unmapped_lines / raw_lines if raw_lines > 0 else 0.0
        if unmapped_fraction > threshold:
            raise LiftOverError(
                f"Liftover failed: {unmapped_lines} unmapped records out of {raw_lines}"
            )
        if unmapped_lines > 0:
            logger.warning(f"Liftover: {unmapped_lines} unmapped records.")
        return self._file_service.open_file_for_reading(lifted_file)

    def add_version(self, taxa_id: int, assembly_name: str) -> None:
        """Add an assembly other than the current one.

        This installs the chain file that maps `assembly_name` onto the
        current assembly, so it only handles assemblies other than the
        current one. The current assembly must already exist, but
        `assembly_name` may or may not exist; if it does, nothing
        is done. Integrity is checked by asking both the file system
        for the expected directory structure and the database for a
        matching record.

        :param taxa_id: Taxa ID
        :param assembly_name: A valid assembly name.
        :raise NoResultFound: If a required assembly is missing.
        :raise AssemblyNotFoundError: If 'assembly_name' is not valid.
        :raise AssemblyManifestNotFoundError: If the current assembly
        has no manifest, i.e. it has not been created.
        """
        if self._file_service.check_if_assembly_exists(taxa_id, assembly_name):
            try:
                self.get_by_taxa_and_name(taxa_id, assembly_name)
                return
            except NoResultFound as exc:
                exc.add_note(
                    f"Orphaned files detected: '{assembly_name}' has files on "
                    "the system but no database record"
                )
                raise

        try:
            current_assembly_name = self.get_current(taxa_id).name
        except NoResultFound as exc:
            exc.add_note(
                "No database record for current assembly: "
                f"Cannot add '{assembly_name}'"
            )
            raise
        if assembly_name == current_assembly_name:
            logger.warning(
                f"Wrong method for current assembly '{assembly_name}'."
                "Files are missing. Nothing was attempted."
            )
            return

        valid_assembly_names = self.get_coord_system_versions(taxa_id)
        if assembly_name not in valid_assembly_names:
            raise AssemblyNotFoundError(
                f"'{assembly_name}' for taxon '{taxa_id}' not found. "
                f"Valid assemblies are: '{' '.join(valid_assembly_names)}'"
            )
        self._create_version(
            taxa_id, assembly_name, self._get_installed_release(taxa_id)
        )

    def create_current(
        self,
        assembly: Assembly,
        release: str,
        archive: str,
    ) -> None:
        """Create directory and files for the current assembly.

        There is no manifest to read the snapshot from yet, so the
        caller must state which one is being installed.

        :param assembly: Current assembly
        :param release: Ensembl release to obtain the files from
        :param archive: Ensembl archive to obtain the files from
        :raise AssemblyVersionError: If not the current assembly, if the
        archive does not serve the requested release, or if the files
        exist, but were installed from another release.
        :raise FileExistsError: If files exist, but some are missing:
        nothing is deleted.
        :raise AssemblyAbortedError: If fail to create files.
        """
        if not self.is_current(assembly):
            raise AssemblyVersionError(
                f"'{assembly.name}' is not the current assembly of taxon "
                f"'{assembly.taxa_id}'."
            )

        if self._file_service.check_if_assembly_exists(
            assembly.taxa_id,
            assembly.name,
        ):
            # files of another snapshot are not adopted
            manifest = self._read_manifest(assembly.taxa_id)
            installed = (get_release(manifest), get_archive(manifest))
            if installed != (release, archive):
                raise AssemblyVersionError(
                    f"'{assembly.name}' is installed from Ensembl release "
                    f"{installed[0]} ({installed[1]}), not {release} ({archive})."
                )
            return

        logger.info(
            f"Setting up current assembly '{assembly.name}' "
            f"from Ensembl release {release} ({archive})..."
        )

        try:
            data_release_response = self.validate_release(release, archive)
            assembly_info = self._handle_gene_build(assembly, archive)
            self._write_manifest(
                assembly.taxa_id,
                assembly_info,
                release,
                archive,
                data_release_response=data_release_response,
            )
            self._handle_dna_sequences(assembly, release)
        except AssemblyVersionError:
            self._discard_assembly(assembly.taxa_id, assembly.name)
            raise
        except Exception as exc:
            self._discard_assembly(assembly.taxa_id, assembly.name)
            raise AssemblyAbortedError(
                f"Aborted: Could not create system files for '{assembly.name}'"
            ) from exc

    def validate_release(self, release: str, archive: str) -> dict:
        """Check that an Ensembl archive serves a release.

        :param release: Ensembl release
        :param archive: Ensembl archive
        :raise AssemblyVersionError: If the archive does not serve the
        release
        :raise requests.RequestException: If Ensembl cannot be reached
        :return: Ensembl response, recorded in the manifest
        """
        # info/data can contain more than one release...
        response = self._ensembl_client.get_data_release(archive)
        # reported as numbers
        reported = response.get("releases", [])
        if release not in [str(r) for r in reported]:
            raise AssemblyVersionError(
                f"Ensembl archive '{archive}' serves release(s) "
                f"{reported or 'none'}, but release '{release}' was requested."
            )
        return response

    def get_default_coord_system_version(self, taxa_id: int, archive: str) -> str:
        """Get the assembly an Ensembl archive serves for a taxon.

        This is the provider's, for an assembly that may not be
        installed, cf. get_coord_system_versions for the installed one.

        :param taxa_id: NCBI taxon
        :param archive: Ensembl archive
        :raise NoResultFound: If no such taxon
        :raise requests.RequestException: If Ensembl cannot be reached
        :return: Assembly name, i.e. the default coordinate system version
        """
        gene_build = self._ensembl_client.get_gene_build(
            self._get_organism(taxa_id), archive
        )
        return self._ensembl_client.get_default_coord_system_version(gene_build)

    def add_current_records(
        self,
        taxa_id: int,
        assembly_name: str,
        alt_name: str | None = None,
    ) -> tuple[Assembly, list[Base]]:
        """Record the current assembly of a taxon that has none.

        For the set-up of a new taxon: the assembly record is
        created if missing, and the taxon points to it. Changing the
        current assembly of a taxon is an upgrade.

        :param taxa_id: NCBI taxon
        :param assembly_name: Assembly name
        :param alt_name: Alternative name e.g. hg38, for a new record
        :raise AssemblyVersionError: If the taxon has a current assembly
        :return: The assembly, and the records created, cf.
        discard_current_records
        """
        if self._session.get(CurrentAssembly, taxa_id) is not None:
            raise AssemblyVersionError(
                f"Taxon '{taxa_id}' already has a current assembly."
            )
        created: list[Base] = []
        try:
            assembly = self.get_by_taxa_and_name(taxa_id, assembly_name)
        except NoResultFound:
            assembly = Assembly(name=assembly_name, taxa_id=taxa_id, alt_name=alt_name)
            self._session.add(assembly)
            self._session.flush()
            created.append(assembly)
        current = CurrentAssembly(taxa_id=taxa_id, assembly_id=assembly.id)
        self._session.add(current)
        created.append(current)
        self._session.commit()
        return assembly, created

    def discard_current_records(self, records: list[Base]) -> None:
        """Delete records, e.g. after a failed set-up.

        Records are deleted in reverse order of creation, in one
        transaction. If one cannot be deleted, e.g. it is referenced,
        none is, and a warning is logged. Never raises, not to lose
        the original error.

        :param records: Records, as returned by add_current_records
        """
        try:
            self._session.rollback()
            for record in reversed(records):
                self._session.delete(record)
                self._session.flush()
            self._session.commit()
        except Exception:
            self._session.rollback()
            logger.warning(
                "Failed to remove assembly records. Check the database!",
                exc_info=True,
            )

    def get_coord_system_versions(self, taxa_id: int) -> list[str]:
        """Retrieve valid assemblies for a given taxon.

        These are the installed ones, from the manifest of the current
        assembly, cf. get_default_coord_system_version for the provider.

        :param taxa_id: Taxonomy ID
        :raise AssemblyManifestNotFoundError: If the current assembly is
        not installed
        :return: Valid assembly names
        """
        return get_coord_system_versions(self._read_manifest(taxa_id))

    def migrate_manifest(
        self,
        taxa_id: int,
        release: str,
        archive: str,
    ) -> Path:
        """Write the manifest of an existing assembly from its legacy files.

        For assemblies created before the manifest existed. The files
        are not re-downloaded and the legacy files are left in place;
        the manifest is written through the file service, so it gets
        the same ownership and mode as every other assembly file.

        :param taxa_id: Taxonomy ID
        :param release: Release the existing files were obtained from
        :param archive: Archive the existing files were obtained from
        :raise AssemblyNotFoundError: If no current assembly
        :raise FileNotFoundError: If info.json is missing
        :raise FileExistsError: If a manifest already exists
        :return: Path to the manifest
        """
        with self._open_assembly_file(taxa_id, AssemblyFileType.INFO) as fh:
            assembly_info = json.load(fh)
        try:
            with self._open_assembly_file(
                taxa_id,
                AssemblyFileType.RELEASE,
            ) as fh:
                data_release_response = json.load(fh)
        except FileNotFoundError:
            data_release_response = None

        self._write_manifest(
            taxa_id,
            assembly_info,
            release,
            archive,
            data_release_response=data_release_response,
        )
        return self._file_service.get_assembly_file_path(
            taxa_id, AssemblyFileType.MANIFEST
        )

    def _create_version(
        self,
        taxa_id: int,
        assembly_name: str,
        release: str,
    ) -> None:
        logger.info(f"Setting up a new assembly for '{assembly_name}'...")
        try:
            url = self._ensembl_client.get_chain_file_url(
                self._get_organism(taxa_id),
                assembly_name,
                self.get_current(taxa_id).name,
                release,
            )
            with self._file_service.create_chain_file(
                taxa_id,
                assembly_name,
            ) as fh:
                self._web_service.stream_request_to_file(url, fh)
            self._add_assembly_record_if_missing(taxa_id, assembly_name)
        except Exception as exc:
            self._session.rollback()
            # only the chain file: other files are left untouched
            self._discard_assembly(taxa_id, assembly_name, chain_only=True)
            raise AssemblyAbortedError(
                f"Aborted: Could not add '{assembly_name}'"
            ) from exc

    def _add_assembly_record_if_missing(
        self,
        taxa_id: int,
        assembly_name: str,
    ) -> None:
        try:
            self.get_by_taxa_and_name(taxa_id, assembly_name)
        except NoResultFound:
            assembly = Assembly(name=assembly_name, taxa_id=taxa_id)
            self._session.add(assembly)
            self._session.commit()

    def _discard_assembly(
        self,
        taxa_id: int,
        assembly_name: str,
        chain_only: bool = False,
    ) -> None:
        # Clean-up after a failure, must never raise not to lose the
        # original error. With chain_only, only the chain file of the
        # assembly is removed (add_version), otherwise the whole assembly
        # directory, only for an assembly being created (create_current):
        # it is created only if its directory is missing or empty.
        try:
            if chain_only:
                self._file_service.delete_chain_file(taxa_id, assembly_name)
            else:
                self._file_service.delete_assembly(taxa_id, assembly_name)
        except FileNotFoundError:
            # nothing was created before the failure
            pass
        except Exception:
            logger.warning(
                f"Failed to remove files for assembly '{assembly_name}'. "
                "Check the file system!",
                exc_info=True,
            )

    def _get_seqids(self, taxa_id: int) -> list[str]:
        return [d["chrom"] for d in self.get_chroms(taxa_id)]

    def _get_organism(self, taxa_id: int) -> str:
        return self._session.execute(
            select(Taxa.name).filter_by(id=taxa_id)
        ).scalar_one()

    def _handle_gene_build(self, assembly: Assembly, archive: str) -> dict:
        # the whole gene build is needed, not only its default version,
        # cf. get_default_coord_system_version: requested once
        gene_build = self._ensembl_client.get_gene_build(
            self._get_organism(assembly.taxa_id), archive
        )
        coord_sysver = self._ensembl_client.get_default_coord_system_version(
            gene_build,
        )
        if coord_sysver != assembly.name:
            raise AssemblyVersionError(
                f"Version mismatch for '{assembly.name}': "
                f"coord system version provides '{coord_sysver}'"
            )
        chroms, top_level = self._ensembl_client.get_top_level_regions(
            gene_build,
        )
        with self._file_service.create_assembly_file(
            assembly.taxa_id, AssemblyFileType.CHROM
        ) as fh:
            for chrom in sorted(chroms):
                fh.write(f"{chrom}\t{top_level[chrom]}\n")

        return self._ensembl_client.get_assembly_info(gene_build)

    def _handle_dna_sequences(self, assembly: Assembly, release: str):
        organism = self._get_organism(assembly.taxa_id)
        for chrom in self._get_seqids(assembly.taxa_id):
            self._download_dna_sequence(assembly, organism, chrom, release)
            self._file_service.index_dna_sequence_file(assembly.taxa_id, chrom)

    def _download_dna_sequence(
        self, assembly: Assembly, organism: str, chrom: str, release: str
    ) -> None:
        # fall back from "chromosome" to "primary_assembly" only on a 404
        urls = self._ensembl_client.get_dna_sequence_urls(
            organism, assembly.name, chrom, release
        )
        for idx, url in enumerate(urls):
            try:
                with self._file_service.create_dna_sequence_file(
                    assembly.taxa_id, chrom
                ) as fh:
                    self._web_service.stream_request_to_file(url, fh)
                return
            except HTTPError as exc:
                is_last = idx == len(urls) - 1
                if is_last or not is_not_found(exc):
                    raise

    def _read_manifest(self, taxa_id: int) -> dict:
        try:
            with self._open_assembly_file(
                taxa_id,
                AssemblyFileType.MANIFEST,
            ) as fh:
                return json.load(fh)
        except FileNotFoundError as exc:
            raise AssemblyManifestNotFoundError(
                f"No manifest for taxon '{taxa_id}'"
            ) from exc

    def _write_manifest(
        self,
        taxa_id: int,
        assembly_info: dict,
        release: str,
        archive: str,
        data_release_response: dict | None = None,
    ) -> None:
        manifest = build_manifest(
            assembly_info=assembly_info,
            provider=AnnotationSource.ENSEMBL.value,
            release=release,
            archive=archive,
            data_release_response=data_release_response,
        )
        with self._file_service.create_assembly_file(
            taxa_id, AssemblyFileType.MANIFEST
        ) as fh:
            json.dump(manifest, fh, indent="\t")

    def _get_installed_source(self, taxa_id: int) -> dict | None:
        try:
            manifest = self._read_manifest(taxa_id)
        # not installed or not migrated
        except (AssemblyNotFoundError, AssemblyManifestNotFoundError):
            return None
        return {
            "provider": get_provider(manifest),
            "release": get_release(manifest),
            "archive": get_archive(manifest),
        }

    def _get_installed_release(self, taxa_id: int) -> str:
        return get_release(self._read_manifest(taxa_id))

    def _open_assembly_file(
        self,
        taxa_id: int,
        file_type: AssemblyFileType,
    ) -> TextIO:
        # handle FileService NoResultFound
        try:
            return self._file_service.open_assembly_file(taxa_id, file_type)
        except NoResultFound as exc:
            raise AssemblyNotFoundError(
                f"No current assembly for taxon '{taxa_id}'."
            ) from exc


@cache
def get_assembly_service() -> AssemblyService:
    """Instantiate an AssemblyService.

    :return: Assembly service instance
    """
    return AssemblyService(
        session=get_session(),
        external_service=get_external_service(),
        web_service=get_web_service(),
        file_service=get_file_service(),
        ensembl_client=get_ensembl_assembly_client(),
    )

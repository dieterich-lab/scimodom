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

from scimodom.database.database import get_session
from scimodom.database.models import Assembly, Taxa
from scimodom.services.ensembl import (
    EnsemblAssemblyClient,
    get_ensembl_assembly_client,
)
from scimodom.services.external import ExternalService, get_external_service
from scimodom.services.file import FileService, get_file_service
from scimodom.services.web import WebService, get_web_service, is_not_found
from scimodom.utils.specs.enums import (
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
    """Exception for handling a mismatch with the provider, e.g. the
    release served by an archive, or the assembly of a release."""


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

    Every assembly is added the same way, with its files, from one
    provider release recorded in its manifest. An assembly exists in
    the database only once its files exist. None is "current": records
    are on the assembly they were submitted on.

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

    def get_by_id(self, assembly_id: int) -> Assembly:
        """Retrieve assembly by ID.

        :param assembly_id: Assembly ID
        :raise NoResultFound: If no such assembly.
        :return: Assembly
        """
        return self._session.get_one(Assembly, assembly_id)

    def get_by_name(self, assembly_name: str) -> Assembly:
        """Retrieve assembly by name.

        Assembly names are unique. They are compared exactly: the
        database collation ignores case, so the name found is checked.
        Callers given a taxon check that the assembly is of that taxon.

        :param assembly_name: Assembly name
        :raise NoResultFound: If no such assembly.
        :return: Assembly
        """
        assembly = self._session.execute(
            select(Assembly).filter_by(name=assembly_name)
        ).scalar_one()
        if assembly.name != assembly_name:
            raise NoResultFound(f"No assembly '{assembly_name}'.")
        return assembly

    def get_assemblies(self, taxa_id: int | None = None) -> list[dict[str, Any]]:
        """Get assemblies, for administration (flask assembly list).

        Whether records can be added to an assembly depends on its
        current annotations, by source, cf. AnnotationService: the API
        lists those (GET /catalogs/annotations), not assemblies.

        :param taxa_id: NCBI taxon or None
        :return: Assemblies, with the release their files come from
        """
        query = select(Assembly, Taxa).join(Taxa, Assembly.inst_taxa)
        if taxa_id is not None:
            query = query.where(Assembly.taxa_id == taxa_id)
        return [
            {
                "id": row.Assembly.id,
                "name": row.Assembly.name,
                "alt_name": row.Assembly.alt_name,
                "taxa_id": row.Assembly.taxa_id,
                "taxa_name": row.Taxa.name,
                "source": self._get_installed_source(row.Assembly),
            }
            for row in self._session.execute(
                query.order_by(Assembly.taxa_id, Assembly.name)
            )
        ]

    def get_chroms(self, assembly: Assembly) -> list[dict[str, str | int]]:
        """Get the content of `CHROM file` of an assembly.

        :param assembly: Assembly
        :raise AssemblyNotFoundError: If the assembly has no files
        :return: chromosome names and their size
        """
        chroms = []
        try:
            fh = self._file_service.open_assembly_file(
                assembly.taxa_id, AssemblyFileType.CHROM, assembly.name
            )
        except FileNotFoundError as exc:
            raise AssemblyNotFoundError(
                f"No files for assembly '{assembly.name}'."
            ) from exc
        with fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                chrom, size = line.split(None, 1)
                chroms.append({"chrom": chrom, "size": int(size.strip())})
        return chroms

    def has_chain(self, assembly_name: str, target: Assembly) -> bool:
        """Check if records on an assembly can be lifted over to another.

        :param assembly_name: Source assembly name, e.g. from a file
        header (it needs not exist in the database)
        :param target: Target assembly
        :return: True if the chain file exists
        """
        return self._file_service.get_assembly_file_path(
            target.taxa_id,
            AssemblyFileType.CHAIN,
            assembly_name=assembly_name,
            target_assembly_name=target.name,
        ).is_file()

    def create_lifted_file(
        self,
        assembly_name: str,
        target: Assembly,
        raw_file: str,
        unmapped_file: str | None = None,
        threshold: float = ImportLimits.LIFTOVER.max,
    ) -> TextIO:
        """Liftover records to an assembly.

        :param assembly_name: Source assembly name
        :param target: Target assembly
        :param raw_file: BED file to be lifted over
        :param unmapped_file: Unmapped features
        :param threshold: Threshold for raising LiftOverError
        :raise AssemblyVersionError: If source and target are the same
        :raise LiftOverError: If too many records are unmapped
        :return: File handle pointing to the liftedOver features
        """
        if assembly_name == target.name:
            raise AssemblyVersionError(
                f"Cannot liftover from '{assembly_name}' to itself."
            )

        chain_file = self._file_service.get_assembly_file_path(
            target.taxa_id,
            file_type=AssemblyFileType.CHAIN,
            assembly_name=assembly_name,
            target_assembly_name=target.name,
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

    def get_provider_assembly_name(self, taxa_id: int, archive: str) -> str:
        """Get the name of the assembly a provider release is on.

        :param taxa_id: NCBI taxon
        :param archive: Ensembl archive
        :return: Assembly name, e.g. GRCh38
        """
        gene_build = self._ensembl_client.get_gene_build(
            self._get_organism(taxa_id), archive
        )
        return self._ensembl_client.get_coord_system_version(gene_build)

    def create(
        self,
        taxa_id: int,
        assembly_name: str,
        release: int,
        archive: str,
        alt_name: str | None = None,
    ) -> Assembly:
        """Create an assembly: its files, then its database record.

        An assembly with files and a record is left untouched. A record
        without files (e.g. a former liftover source) gets its files.

        :param taxa_id: NCBI taxon
        :param assembly_name: Assembly name, that of the release
        :param release: Ensembl release to obtain the files from
        :param archive: Ensembl archive to obtain the files from
        :param alt_name: Alternative name, e.g. hg38
        :raise FileExistsError: If files exist without a record
        :raise ValueError: If the assembly is of another taxon
        :raise AssemblyVersionError: If the archive does not serve the
        release, or the release is not on this assembly
        :raise AssemblyAbortedError: If fail to create files.
        :return: Assembly
        """
        try:
            assembly = self.get_by_name(assembly_name)
        except NoResultFound:
            assembly = Assembly(name=assembly_name, alt_name=alt_name, taxa_id=taxa_id)
        if assembly.taxa_id != taxa_id:
            raise ValueError(
                f"Assembly '{assembly_name}' is of taxon '{assembly.taxa_id}', "
                f"not '{taxa_id}'."
            )
        if self._file_service.check_if_assembly_exists(taxa_id, assembly_name):
            if assembly.id is None:
                raise FileExistsError(
                    f"Orphaned files detected: '{assembly_name}' has files on "
                    "the system but no database record."
                )
            return assembly

        logger.info(
            f"Setting up assembly '{assembly_name}' "
            f"from Ensembl release {release} ({archive})..."
        )
        try:
            data_release_response = self._validate_release(archive, release)
            assembly_info = self._handle_gene_build(assembly, archive)
            self._write_manifest(
                assembly,
                assembly_info,
                release,
                archive,
                data_release_response=data_release_response,
            )
            self._handle_dna_sequences(assembly, release)
            self._session.add(assembly)
            self._session.commit()
        except AssemblyVersionError:
            self._session.rollback()
            self._discard_assembly_files(assembly)
            raise
        except Exception as exc:
            self._session.rollback()
            self._discard_assembly_files(assembly)
            raise AssemblyAbortedError(
                f"Aborted: Could not create system files for '{assembly_name}'"
            ) from exc
        return assembly

    def add_chain(self, assembly: Assembly, assembly_name: str) -> None:
        """Add the chain file from an assembly to another.

        Downloaded from the release recorded in the manifest of the
        target assembly, and stored with it. If the download fails, the
        file is removed. Which chains to add, and how to report them,
        is up to the caller, cf. get_coord_system_versions, has_chain.

        :param assembly: Target assembly
        :param assembly_name: Source assembly name
        :raise AssemblyManifestNotFoundError: If the target assembly has
        no manifest
        :raise FileExistsError: If the chain file exists (it is kept)
        :raise HTTPError: If the download fails, e.g. not found if the
        provider does not serve this chain
        """
        release = get_release(self._read_manifest(assembly))
        url = self._ensembl_client.get_chain_file_url(
            self._get_organism(assembly.taxa_id), assembly_name, assembly.name, release
        )
        # created first: an existing file is never discarded
        fh = self._file_service.create_chain_file(
            assembly.taxa_id, assembly_name, assembly.name
        )
        try:
            with fh:
                self._web_service.stream_request_to_file(url, fh)
        except Exception:
            self._discard_assembly_files(assembly, chain_from=assembly_name)
            raise

    def get_coord_system_versions(self, assembly: Assembly) -> list[str]:
        """Retrieve the assemblies the provider maps onto an assembly.

        :param assembly: Assembly
        :return: Assembly names
        """
        return get_coord_system_versions(self._read_manifest(assembly))

    def migrate_manifest(
        self,
        assembly: Assembly,
        release: int,
        archive: str,
    ) -> Path:
        """Write the manifest of an existing assembly from its legacy files.

        For assemblies created before the manifest existed. The files
        are not re-downloaded and the legacy files are left in place;
        the manifest is written through the file service, so it gets
        the same ownership and mode as every other assembly file.

        :param assembly: Assembly
        :param release: Release the existing files were obtained from
        :param archive: Archive the existing files were obtained from
        :raise FileNotFoundError: If info.json is missing
        :raise FileExistsError: If a manifest already exists
        :return: Path to the manifest
        """
        with self._file_service.open_assembly_file(
            assembly.taxa_id, AssemblyFileType.INFO, assembly.name
        ) as fh:
            assembly_info = json.load(fh)
        try:
            with self._file_service.open_assembly_file(
                assembly.taxa_id, AssemblyFileType.RELEASE, assembly.name
            ) as fh:
                data_release_response = json.load(fh)
        except FileNotFoundError:
            data_release_response = None

        self._write_manifest(
            assembly,
            assembly_info,
            release,
            archive,
            data_release_response=data_release_response,
        )
        return self._file_service.get_assembly_file_path(
            assembly.taxa_id, AssemblyFileType.MANIFEST, assembly_name=assembly.name
        )

    def _discard_assembly_files(
        self, assembly: Assembly, chain_from: str | None = None
    ) -> None:
        # Clean-up after a failure, must never raise not to lose the
        # original error. The files of the assembly (the directory is
        # only created if missing or empty, cf.
        # FileService.check_if_assembly_exists), or only the chain file
        # from chain_from being created.
        try:
            if chain_from is None:
                self._file_service.delete_assembly(assembly.taxa_id, assembly.name)
            else:
                self._file_service.delete_chain_file(
                    assembly.taxa_id, chain_from, assembly.name
                )
        except FileNotFoundError:
            # nothing was created before the failure
            pass
        except Exception:
            what = "files" if chain_from is None else f"chain from '{chain_from}'"
            logger.warning(
                f"Failed to remove {what} of assembly '{assembly.name}'. "
                "Check the file system!",
                exc_info=True,
            )

    def _get_seqids(self, assembly: Assembly) -> list[str]:
        return [d["chrom"] for d in self.get_chroms(assembly)]

    def _get_organism(self, taxa_id: int) -> str:
        return self._session.execute(
            select(Taxa.name).filter_by(id=taxa_id)
        ).scalar_one()

    def _validate_release(self, archive: str, release: int) -> dict:
        # info/data can contain more than one release...
        response = self._ensembl_client.get_data_release(archive)
        reported = response.get("releases", [])
        if release not in reported:
            raise AssemblyVersionError(
                f"Ensembl archive '{archive}' serves release(s) "
                f"{reported or 'none'}, but release '{release}' was requested."
            )
        return response

    def _handle_gene_build(self, assembly: Assembly, archive: str) -> dict:
        gene_build = self._ensembl_client.get_gene_build(
            self._get_organism(assembly.taxa_id), archive
        )
        coord_sysver = self._ensembl_client.get_coord_system_version(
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
            assembly.taxa_id, AssemblyFileType.CHROM, assembly_name=assembly.name
        ) as fh:
            for chrom in sorted(chroms):
                fh.write(f"{chrom}\t{top_level[chrom]}\n")

        return self._ensembl_client.get_assembly_info(gene_build)

    def _handle_dna_sequences(self, assembly: Assembly, release: int):
        organism = self._get_organism(assembly.taxa_id)
        for chrom in self._get_seqids(assembly):
            self._download_dna_sequence(assembly, organism, chrom, release)
            self._file_service.index_dna_sequence_file(
                assembly.taxa_id, chrom, assembly_name=assembly.name
            )

    def _download_dna_sequence(
        self, assembly: Assembly, organism: str, chrom: str, release: int
    ) -> None:
        # fall back from "chromosome" to "primary_assembly" only on a 404
        urls = self._ensembl_client.get_dna_sequence_urls(
            organism, assembly.name, chrom, release
        )
        for idx, url in enumerate(urls):
            try:
                with self._file_service.create_dna_sequence_file(
                    assembly.taxa_id, chrom, assembly_name=assembly.name
                ) as fh:
                    self._web_service.stream_request_to_file(url, fh)
                return
            except HTTPError as exc:
                is_last = idx == len(urls) - 1
                if is_last or not is_not_found(exc):
                    raise

    def _read_manifest(self, assembly: Assembly) -> dict:
        try:
            with self._file_service.open_assembly_file(
                assembly.taxa_id, AssemblyFileType.MANIFEST, assembly.name
            ) as fh:
                return json.load(fh)
        except FileNotFoundError as exc:
            raise AssemblyManifestNotFoundError(
                f"No manifest for assembly '{assembly.name}'"
            ) from exc

    def _write_manifest(
        self,
        assembly: Assembly,
        assembly_info: dict,
        release: int,
        archive: str,
        data_release_response: dict | None = None,
    ) -> None:
        manifest = build_manifest(
            assembly_info=assembly_info,
            provider=self._ensembl_client.PROVIDER,
            release=release,
            archive=archive,
            data_release_response=data_release_response,
        )
        with self._file_service.create_assembly_file(
            assembly.taxa_id, AssemblyFileType.MANIFEST, assembly_name=assembly.name
        ) as fh:
            json.dump(manifest, fh, indent="\t")

    def _get_installed_source(self, assembly: Assembly) -> dict | None:
        try:
            manifest = self._read_manifest(assembly)
        # not installed or not migrated
        except AssemblyManifestNotFoundError:
            return None
        return {
            "provider": get_provider(manifest),
            "release": get_release(manifest),
            "archive": get_archive(manifest),
        }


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

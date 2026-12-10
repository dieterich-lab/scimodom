"""Classes and methods to interact with the file system."""

import gzip
import logging
import os
import re
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from enum import Enum
from errno import EACCES, EAGAIN
from fcntl import LOCK_EX, LOCK_NB, LOCK_UN, lockf
from functools import cache, partial
from os import close, makedirs, rename, replace, stat, umask, unlink
from os.path import basename, dirname, exists, isfile, join
from pathlib import Path
from shutil import copyfileobj, rmtree
from tempfile import mkstemp
from typing import (
    IO,
    Any,
    BinaryIO,
    ClassVar,
    Optional,
    TextIO,
)
from uuid import uuid4

import pysam
import pysam.samtools
from sqlalchemy import select
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session
from sqlalchemy.sql.operators import and_

from scimodom.config import get_config
from scimodom.database.database import get_session
from scimodom.database.models import (
    Assembly,
    BamFile,
    CurrentAssembly,
    Dataset,
    Taxa,
)
from scimodom.utils.specs.enums import (
    AssemblyFileType,
    IndexCacheType,
    TargetsFileType,
)

logger = logging.getLogger(__name__)


DEFAULT_MODE = 0o660
PRIVATE_MODE = 0o600  # owner only
COPY_BUFSIZE = 128 * 1024


class CacheUpdateAlreadyRunning(Exception):
    """Exception for handling running cache updates."""


class CacheNotAvailableException(Exception):
    """Exception for a cache that was never generated.

    :param cache: The cache that must be updated
    """

    def __init__(self, cache: IndexCacheType):
        super().__init__(f"Cache '{cache.value}' is not available")
        self.cache = cache


class FileTooLarge(Exception):
    """Exception for handling large files."""


class _Status(str, Enum):
    UPDATED = "updated"
    CREATED = "created"


class FileService:
    """Provide a service to interact with the file system.

    :param session: SQLAlchemy ORM session
    :type session: Session
    :param data_path: Path to DATA directory
    :type data_path: str | Path
    :param temp_path: Path to TMP directory
    :param temp_path: str | Path
    :param upload_path: Path to UPLOAD directory
    :param upload_path: str | Path
    :param import_path: Path to IMPORT directory
    :param import_path: str | Path
    """

    BUFFER_SIZE = 1024 * 1024
    VALID_FILE_ID_REGEXP = re.compile(r"\A[a-zA-Z0-9_-]{1,256}\Z")

    ANNOTATION_DEST: ClassVar[str] = "annotation"
    GENE_CACHE_DEST: ClassVar[Path] = Path("cache", "gene", "selection")
    INDEX_CACHE_DEST: ClassVar[Path] = Path("cache", "index")
    ASSEMBLY_DEST: ClassVar[str] = "assembly"
    CHAIN_DEST: ClassVar[str] = "chain"
    METADATA_DEST: ClassVar[str] = "metadata"
    REQUEST_DEST: ClassVar[str] = "project_requests"
    BAM_DEST: ClassVar[str] = "bam_files"
    UPGRADE_DEST: ClassVar[str] = "upgrade"

    def __init__(
        self,
        session: Session,
        data_path: str | Path,
        temp_path: str | Path,
        upload_path: str | Path,
        import_path: str | Path,
    ):
        self._session = session
        self._data_path = data_path
        self._temp_path = temp_path
        self._upload_path = upload_path
        self._import_path = import_path

        for path in [
            data_path,
            temp_path,
            upload_path,
            import_path,
            self._get_project_metadata_dir(),
            self._get_project_request_dir(),
            self._get_annotation_parent_dir(),
            self._get_assembly_parent_dir(),
            self._get_gene_cache_dir(),
            self._get_index_cache_dir(),
            self._get_bam_files_parent_dir(),
            self._get_upgrade_parent_dir(),
        ]:
            self._create_folder(path)

    # General

    @staticmethod
    def open_file_for_reading(path: str | Path) -> TextIO:
        """Open a file for reading.

        :param path: File path
        :type path: str | Path
        :return: Opened file handle for reading
        :rtype: TextIO
        """
        return open(path, "r")

    @staticmethod
    def count_lines(path: str | Path) -> int:
        """Count lines in a file.

        :param path: File path
        :type path: str | Path
        :return: Number of lines.
        :rtype: bool
        """
        count = 0
        with open(path) as fp:
            while True:
                buffer = fp.read(1024 * 1024)
                if len(buffer) == 0:
                    return count
                count += buffer.count("\n")

    @staticmethod
    def _create_folder(path) -> None:
        old_umask = umask(0o07)
        try:
            makedirs(path, mode=0o2770, exist_ok=True)
        finally:
            umask(old_umask)

    @staticmethod
    @contextmanager
    def _safe_create_file(path: Path, *args, **kwargs) -> None:
        try:
            with open(path, *args, **kwargs) as fh:
                yield fh
        except Exception:
            path.unlink(missing_ok=True)
            raise

    @staticmethod
    def _gunzip(in_path: Path, out_path: Path) -> None:
        with gzip.open(in_path, "rb") as fh_in:
            with open(out_path, "wb") as fh_out:
                copyfileobj(fh_in, fh_out, COPY_BUFSIZE)
        in_path.unlink()

    # Import

    def check_import_file(self, name: str) -> bool:
        """Check if import file exists.

        :param name: File name
        :type name: str
        :return: True if file exists, else False.
        :rtype: bool
        """
        return Path(self._import_path, name).is_file()

    def open_import_file(self, name: str) -> TextIO:
        """Import file for reading.

        :param name: File name
        :type name: str
        :return: Opened file handle for reading
        :rtype: TextIO
        """
        return open(Path(self._import_path, name))

    # Annotation incl. extended annotations

    def get_annotation_dir(
        self, taxa_id: int, assembly_name: str | None = None
    ) -> Path:
        """Construct parent path to annotation files.

        :param taxa_id: Taxa ID
        :param assembly_name: Assembly name. If None, it is inferred from
        the current assembly version. Callers that know which assembly
        they mean should pass it explicitly.
        :return: Path to annotation directory
        """
        if assembly_name is None:
            assembly_name = self._get_current_assembly_name_from_taxa_id(
                taxa_id,
            )
        organism = self._get_organism_from_taxa_id(taxa_id)
        return Path(
            self._get_annotation_parent_dir(),
            self._get_dir_name_from_organism(organism),
            assembly_name,
        )

    def get_annotation_release_dir(
        self,
        taxa_id: int,
        source: str,
        release: str,
        assembly_name: str | None = None,
    ) -> Path:
        """Construct path to the annotation files of one source and release.

        :param taxa_id: Taxa ID
        :param source: Annotation source e.g. "ensembl"
        :param release: Annotation release
        :param assembly_name: Assembly name. If None, it is inferred from
        the current assembly version.
        :return: Path to annotation release directory
        """
        return Path(
            self.get_annotation_dir(taxa_id, assembly_name=assembly_name),
            source,
            str(release),
        )

    def create_annotation_release_dir(
        self,
        taxa_id: int,
        source: str,
        release: str,
        assembly_name: str | None = None,
    ) -> Path:
        """Create the annotation directory of one source and release.

        :param taxa_id: Taxa ID
        :param source: Annotation source e.g. "ensembl"
        :param release: Annotation release
        :param assembly_name: Assembly name. If None, it is inferred
        from the current assembly version.
        :raise FileExistsError: If the directory already exists
        :return: Path to annotation release directory
        """
        path = self.get_annotation_release_dir(
            taxa_id, source, release, assembly_name=assembly_name
        )
        if path.exists():
            raise FileExistsError(
                f"Annotation release directory exists: '{path}'.",
            )
        self._create_folder(path)
        return path

    def open_annotation_targets_file(
        self, taxa_id: int, target_type: TargetsFileType, chrom: str
    ) -> TextIO:
        """Open a target annotation file for reading.

        :param taxa_id: Taxa ID
        :param target_type: Which file to open
        :param chrom: Chromosome (for split targets file)
        :return: File handle
        """
        path = Path(
            self.get_annotation_dir(taxa_id),
            target_type.value(chrom=chrom),
        )
        return open(path, "r")

    def _get_annotation_parent_dir(self) -> Path:
        return Path(self._data_path, self.ANNOTATION_DEST)

    # Cache

    def get_gene_cache(self, selection_id: int) -> Iterable[str]:
        """Retrieve gene list for a given selection.

        :param selection_id: Selection ID
        :returns: The genes of the selection
        """
        with self.open_file_for_reading(
            Path(self._get_gene_cache_dir(), str(selection_id))
        ) as fh:
            return fh.read().strip().split()

    def update_gene_cache(
        self,
        selection_id: int,
        genes: Iterable[str],
    ) -> None:
        """Update gene cache for a selection ID.

        :param selection_id: The selection_id in question.
        :param genes: The gene names
        """
        self._update_cache_file(
            self._get_gene_cache_dir(),
            str(selection_id),
            (f"{gene}\n" for gene in genes),
        )

    def delete_gene_cache(self, selection_id: int) -> None:
        """Remove a gene cache file for a given selection.

        :param selection_id: Selection ID
        """
        path = Path(self._get_gene_cache_dir(), str(selection_id))
        path.unlink()

    def open_index_cache(self, cache: IndexCacheType, name: str) -> TextIO:
        """Open a file of the index cache for reading.

        The file name is chosen by the caller (the service that owns the
        content), this service only knows the cache directory.

        :param cache: The cache the file belongs to
        :param name: File name
        :raises CacheNotAvailableException: If the file was never generated
        :return: Opened file handle for reading
        """
        try:
            return self.open_file_for_reading(
                Path(self._get_index_cache_dir(), name),
            )
        except FileNotFoundError as exc:
            raise CacheNotAvailableException(cache) from exc

    def update_index_cache(self, name: str, generator: Iterable[str]) -> None:
        """Update a file of the index cache.

        :param name: File name
        :param generator: Content to be written to file.
        """
        self._update_cache_file(
            self._get_index_cache_dir(), name, generator, PRIVATE_MODE
        )

    def run_index_update(
        self, cache: IndexCacheType, do_it: Callable[[], None]
    ) -> None:
        """Perform an update of a cache of the index.

        See :meth:`_run_cache_update`. Each cache has its own lock,
        so that different caches may be updated at the same time.

        :param cache: The cache to update
        :param do_it: Callable to perform the update
        :raises CacheUpdateAlreadyRunning: If another process is already
        running the update, which will also take care of this request
        """
        self._run_cache_update(self._get_index_cache_dir(), cache.value, do_it)

    @staticmethod
    def _update_cache_file(
        cache_dir: Path,
        name: str,
        chunks: Iterable[str],
        mode: int = DEFAULT_MODE,
    ) -> None:
        """Atomically replace the content of a cache file.

        The content is written to a temporary file in the same directory, and
        then moved into place with os.replace (atomic on POSIX when
        source and destination are on the same file system). Readers that
        open the previous file keep reading it, and subsequent readers get
        the new one. On failure, the temporary file is removed, the cache file
        is not modified, and the error is raised.

        The permissions of the new file are set when it is created.
        """
        final_path = Path(cache_dir, name)
        temporary_path = Path(cache_dir, f".{name}.{uuid4().hex}.tmp")
        try:
            with open(
                temporary_path, "x", opener=partial(_write_opener, mode=mode)
            ) as fh:
                for chunk in chunks:
                    fh.write(chunk)
            replace(temporary_path, final_path)
        except BaseException:
            temporary_path.unlink(missing_ok=True)
            raise

    @staticmethod
    def _run_cache_update(
        cache_dir: Path, name: str, do_it: Callable[[], None]
    ) -> None:
        """Perform a cache update.

        This function will run the routine passed as long as someone
        requests it. If another processes is already executing this routine,
        the duty is passed to that processes, and a CacheUpdateAlreadyRunning
        exception is raised.

        A lock file '<name>.lock' ensures that only one instance is active
        at any time. The '<name>.update_marker' file is used to signal
        that another run is required. Everyone may touch the marker. Only
        the instance holding the lock may remove it, promising another run.
        """
        lock_file = Path(cache_dir, f"{name}.lock")
        update_marker = Path(cache_dir, f"{name}.update_marker")
        update_marker.touch(exist_ok=True)
        with open(lock_file, "w") as fh:
            try:
                lockf(fh, LOCK_EX | LOCK_NB)
            except OSError as exc:
                if exc.errno in (EACCES, EAGAIN):
                    raise CacheUpdateAlreadyRunning() from exc
                raise
            while isfile(update_marker):
                update_marker.unlink()
                do_it()
            lockf(fh, LOCK_UN)

    def _get_gene_cache_dir(self) -> Path:
        return Path(self._data_path, self.GENE_CACHE_DEST)

    def _get_index_cache_dir(self) -> Path:
        return Path(self._data_path, self.INDEX_CACHE_DEST)

    # Project related

    def create_project_metadata_file(self, project_id: str) -> TextIO:
        """Open a metadata file for writing.

        :param project_id: Sci-ModoM ID (SMID)
        :return: File handle
        """
        metadata_file = Path(self._get_project_metadata_dir(), f"{project_id}.json")
        return open(metadata_file, "w", opener=_write_opener)

    def delete_project_metadata_file(self, project_id: str) -> None:
        """Remove a metadata file.

        :param project_id: Sci-ModoM ID (SMID)
        """
        path = Path(self._get_project_metadata_dir(), f"{project_id}.json")
        path.unlink()

    def create_project_request_file(self, request_uuid) -> TextIO:
        """Open a metadata (request) file for writing.

        :param request_uuid: Request ID
        :type request_uuid: str
        :returns: File handle
        :rtype: TextIO
        """
        path = Path(self._get_project_request_file_path(request_uuid))
        logger.info(f"Writing project request to {path}...")
        return open(path, "w", opener=_write_opener)

    def open_project_request_file(self, request_uuid) -> TextIO:
        """Open a metadata (request) file for reading.

        :param request_uuid: Request ID
        :type request_uuid: str
        :returns: File handle
        :rtype: TextIO
        """
        path = Path(self._get_project_request_file_path(request_uuid))
        return open(path, "r")

    def delete_project_request_file(self, request_uuid) -> None:
        """Remove a metadata (request) file.

        :param request_uuid: Request ID
        :type request_uuid: str
        """
        path = self._get_project_request_file_path(request_uuid)
        path.unlink()

    def _get_project_metadata_dir(self) -> Path:
        return Path(self._data_path, self.METADATA_DEST)

    def _get_project_request_file_path(self, request_uuid) -> Path:
        return Path(self._get_project_request_dir(), f"{request_uuid}.json")

    def _get_project_request_dir(self) -> Path:
        return Path(self._get_project_metadata_dir(), self.REQUEST_DEST)

    # Assembly

    def get_assembly_file_path(
        self,
        taxa_id: int,
        file_type: AssemblyFileType,
        assembly_name: str | None = None,
        chrom: str | None = None,
        target_assembly_name: str | None = None,
    ) -> Path:
        """Construct an assembly file path for a given taxon.

        Chain files are stored with their target assembly, under
        CHAIN_DEST. A chain file at its former location, with its source
        assembly, is returned if there is none at the current location.

        :param taxa_id: Taxa ID
        :param file_type: Type of assembly file
        :param assembly_name: Assembly name. For a chain file, the source
        assembly (required). For any other file, the assembly the file
        belongs to; if None, the current assembly.
        :param chrom: Required if file_type is DNA, DNA_IDX, or DNA_BGZ.
        :param target_assembly_name: Chain file only, the target assembly.
        If None, the current assembly.
        :raise ValueError: If missing or unexpected arguments
        :return: Full path to file
        """
        if AssemblyFileType.is_chain(file_type):
            if assembly_name is None:
                raise ValueError("Missing required parameter 'assembly_name'.")
            path = self._get_chain_file_path(
                taxa_id, assembly_name, target_assembly_name
            )
            if not path.is_file():
                legacy_path = self._get_legacy_chain_file_path(
                    taxa_id, assembly_name, target_assembly_name
                )
                if legacy_path.is_file():
                    return legacy_path
            return path

        if target_assembly_name is not None:
            raise ValueError(
                "Unexpected parameter 'target_assembly_name' (chain file only)."
            )
        if assembly_name is None:
            assembly_name = self._get_current_assembly_name_from_taxa_id(taxa_id)
        file_name = file_type.value
        if AssemblyFileType.is_fasta(file_type):
            if chrom is None:
                raise ValueError("Missing required parameter 'chrom'.")
            organism = self._get_dir_name_from_organism(
                self._get_organism_from_taxa_id(taxa_id)
            )
            file_name = file_type.value(
                organism=organism, assembly=assembly_name, chrom=chrom
            )
        return Path(self._get_assembly_dir(taxa_id, assembly_name), file_name)

    def open_assembly_file(
        self,
        taxa_id: int,
        file_type: AssemblyFileType,
        assembly_name: str | None = None,
    ) -> TextIO:
        """Open an assembly file for reading.

        :param taxa_id: Taxa ID
        :param file_type: Type of assembly file (CHROM, INFO, RELEASE)
        :param assembly_name: Assembly name. If None, the current assembly.
        :raise NotImplementedError: If file_type is CHAIN,
        DNA, DNA_IDX, DNA_BGZ.
        :return: Opened file handle for reading
        """
        if AssemblyFileType.is_chain(file_type) or AssemblyFileType.is_fasta(file_type):
            raise NotImplementedError()
        path = self.get_assembly_file_path(
            taxa_id, file_type, assembly_name=assembly_name
        )
        return open(path)

    def create_assembly_file(
        self,
        taxa_id: int,
        file_type: AssemblyFileType,
        assembly_name: str | None = None,
    ) -> TextIO:
        """Open an assembly file for writing.

        If missing, the parent directory is created.
        For chain files, use create_chain_file().
        For DNA sequence files, use create_dna_sequence_file().

        :param taxa_id: Taxa ID
        :param file_type: Type of assembly file (CHROM, INFO, RELEASE)
        :param assembly_name: Assembly name. If None, the current assembly.
        :raise NotImplementedError: If file_type is CHAIN,
        DNA, DNA_IDX, DNA_BGZ.
        :return: Opened file handle for writing
        """
        if AssemblyFileType.is_chain(file_type) or AssemblyFileType.is_fasta(file_type):
            raise NotImplementedError()
        path = self.get_assembly_file_path(
            taxa_id, file_type, assembly_name=assembly_name
        )
        self._create_folder(path.parent)
        return open(path, "x", opener=_write_opener)

    def create_chain_file(
        self,
        taxa_id: int,
        assembly_name: str,
        target_assembly_name: str | None = None,
    ) -> BinaryIO:
        """Create chain file for writing (binary mode).

        The file is created with its target assembly, under CHAIN_DEST.
        If missing, the parent directory is created.

        :param taxa_id: Taxa ID
        :type taxa_id: int
        :param assembly_name: Source assembly name
        :type assembly_name: str
        :param target_assembly_name: Target assembly name. If None, the
        current assembly.
        :type target_assembly_name: str | None
        :return: Opened file handle for writing
        :rtype: BinaryIO
        """
        path = self._get_chain_file_path(taxa_id, assembly_name, target_assembly_name)
        self._create_folder(path.parent)
        return open(path, "xb", opener=_write_opener)

    def delete_chain_file(
        self,
        taxa_id: int,
        assembly_name: str,
        target_assembly_name: str | None = None,
    ) -> None:
        """Remove a chain file created by create_chain_file.

        Only the file at the current location is removed: a chain file
        at its former location, and any directory, are left untouched.

        :param taxa_id: Taxa ID
        :param assembly_name: Source assembly name
        :param target_assembly_name: Target assembly name. If None, the
        current assembly.
        :raises FileNotFoundError: If there is no chain file
        """
        self._get_chain_file_path(taxa_id, assembly_name, target_assembly_name).unlink()

    def create_dna_sequence_file(
        self, taxa_id: int, chrom: str, assembly_name: str | None = None
    ) -> BinaryIO:
        """Create DNA sequence file for writing (binary mode).

        If missing, the parent directory is created.
        If fails, the file is deleted.

        :param taxa_id: Taxa ID
        :type taxa_id: int
        :param chrom: Chromosome
        :type chrom: str
        :param assembly_name: Assembly name. If None, the current assembly.
        :type assembly_name: str | None
        :return: Opened file handle for writing
        :rtype: BinaryIO
        """
        path = self.get_assembly_file_path(
            taxa_id,
            AssemblyFileType.DNA,
            assembly_name=assembly_name,
            chrom=chrom,
        )
        self._create_folder(path.parent)
        return self._safe_create_file(path, "xb", opener=_write_opener)

    def index_dna_sequence_file(
        self, taxa_id: int, chrom: str, assembly_name: str | None = None
    ) -> None:
        """Index a DNA sequence file.

        Use pysam (tabix for bgzip,
        samtools for faidx).

        :param taxa_id: Taxa ID
        :type taxa_id: int
        :param chrom: Chromosome
        :type chrom: str
        :param assembly_name: Assembly name. If None, the current assembly.
        :type assembly_name: str | None
        """
        gz_dna_sequence_file = self.get_assembly_file_path(
            taxa_id,
            AssemblyFileType.DNA,
            assembly_name=assembly_name,
            chrom=chrom,
        )
        dna_sequence_file = gz_dna_sequence_file.with_suffix("")
        self._gunzip(gz_dna_sequence_file, dna_sequence_file)
        pysam.tabix_compress(dna_sequence_file, gz_dna_sequence_file)
        pysam.samtools.faidx(gz_dna_sequence_file.as_posix())
        dna_sequence_file.unlink()

    def delete_assembly(self, taxa_id: int, assembly_name: str) -> None:
        """Remove assembly directory structure.

        :param taxa_id: Taxa ID
        :type taxa_id: int
        :param assembly_name: Assembly name
        :type assembly_name: str
        """
        rmtree(self._get_assembly_dir(taxa_id, assembly_name))

    def check_if_assembly_exists(
        self, taxa_id: int, assembly_name: str | None = None
    ) -> bool:
        """Check if directory structure and files exist for a given assembly.

        The current assembly is expected to be complete
        (manifest, chrom.sizes, and all DNA sequence files), any
        other assembly only needs its chain file. The file content
        is not validated.

        :param taxa_id: Taxa ID
        :param assembly_name: Assembly name. If None, or if it is the
        name of the current assembly, the current assembly is checked.
        :raise FileExistsError: If the directory of the current
        assembly is not empty, but files are missing. The missing
        files are given as notes.
        :return: True if all required files exist, else False. A
        missing or empty assembly directory returns False.
        """
        current_assembly_name = self._get_current_assembly_name_from_taxa_id(
            taxa_id,
        )
        if assembly_name is None or assembly_name == current_assembly_name:
            return self._check_if_current_assembly_exists(
                taxa_id, current_assembly_name
            )
        return self.get_assembly_file_path(
            taxa_id, AssemblyFileType.CHAIN, assembly_name=assembly_name
        ).is_file()

    def _check_if_current_assembly_exists(
        self, taxa_id: int, assembly_name: str
    ) -> bool:
        assembly_dir = self._get_assembly_dir(taxa_id, assembly_name)
        if not assembly_dir.is_dir() or not any(assembly_dir.iterdir()):
            return False
        missing = [
            p
            for p in self._get_expected_current_files(taxa_id, assembly_name)
            if not p.is_file()
        ]
        if missing:
            exc = FileExistsError(
                f"Files exist for assembly '{assembly_name}'.",
            )
            for path in missing:
                exc.add_note(f"Missing: {path}")
            raise exc
        return True

    def _get_expected_current_files(
        self, taxa_id: int, assembly_name: str
    ) -> list[Path]:
        paths = [
            self.get_assembly_file_path(taxa_id, file_type, assembly_name=assembly_name)
            for file_type in AssemblyFileType.common()
        ]
        chrom_path = self.get_assembly_file_path(
            taxa_id, AssemblyFileType.CHROM, assembly_name=assembly_name
        )
        if chrom_path.is_file():
            with self.open_assembly_file(
                taxa_id, AssemblyFileType.CHROM, assembly_name=assembly_name
            ) as fh:
                chroms = [line.split()[0] for line in fh if line.strip()]
            paths.extend(
                self.get_assembly_file_path(
                    taxa_id, file_type, assembly_name=assembly_name, chrom=chrom
                )
                for chrom in chroms
                for file_type in AssemblyFileType.fasta()
            )
        return paths

    @staticmethod
    def _get_dir_name_from_organism(organism) -> str:
        return "_".join(organism.lower().split()).capitalize()

    def _get_assembly_parent_dir(self) -> Path:
        return Path(self._data_path, self.ASSEMBLY_DEST)

    def _get_assembly_dir(self, taxa_id: int, assembly_name: str) -> Path:
        organism = self._get_organism_from_taxa_id(taxa_id)
        return Path(
            self._get_assembly_parent_dir(),
            self._get_dir_name_from_organism(organism),
            assembly_name,
        )

    def _get_chain_file_path(
        self, taxa_id: int, assembly_name: str, target_assembly_name: str | None
    ) -> Path:
        if target_assembly_name is None:
            target_assembly_name = self._get_current_assembly_name_from_taxa_id(taxa_id)
        return Path(
            self._get_assembly_dir(taxa_id, target_assembly_name),
            self.CHAIN_DEST,
            AssemblyFileType.CHAIN.value(
                source_assembly=assembly_name,
                target_assembly=target_assembly_name,
            ),
        )

    def _get_legacy_chain_file_path(
        self, taxa_id: int, assembly_name: str, target_assembly_name: str | None
    ) -> Path:
        # former location, with the source assembly
        if target_assembly_name is None:
            target_assembly_name = self._get_current_assembly_name_from_taxa_id(taxa_id)
        return Path(
            self._get_assembly_dir(taxa_id, assembly_name),
            AssemblyFileType.CHAIN.value(
                source_assembly=assembly_name,
                target_assembly=target_assembly_name,
            ),
        )

    def _get_organism_from_taxa_id(self, taxa_id: int) -> str:
        return self._session.execute(
            select(Taxa.name).filter_by(id=taxa_id)
        ).scalar_one()

    def _get_current_assembly_name_from_taxa_id(self, taxa_id: int) -> str:
        return self._session.execute(
            select(Assembly.name)
            .join(CurrentAssembly, CurrentAssembly.assembly_id == Assembly.id)
            .where(CurrentAssembly.taxa_id == taxa_id)
        ).scalar_one()

    # uploaded files

    @staticmethod
    def _handle_upload_error(exception, path) -> None:
        logger.warning(
            f"Failed to create file '{path}': {str(exception)} - discarding file."
        )
        try:
            unlink(path)
        except Exception as unlink_e:
            logger.warning(f"Failed to delete '{path}': {str(unlink_e)}.")
        raise exception

    def upload_tmp_file(self, stream, max_file_size) -> str:
        fp, path = mkstemp(dir=self._upload_path)
        close(fp)
        file_id = basename(path)
        if not self.VALID_FILE_ID_REGEXP.match(file_id):
            raise Exception(
                f"Internal Error: Tmp file basename ({file_id}) is not valid!"
            )
        self._stream_to_file(stream, path, max_file_size, overwrite_is_ok=True)
        return file_id

    def open_tmp_upload_file_by_id(self, file_id: str) -> TextIO:
        if not self.VALID_FILE_ID_REGEXP.match(file_id):
            raise ValueError("open_tmp_file_by_id called with bad file_id")
        path = join(self._upload_path, file_id)
        return open(path)

    def check_tmp_upload_file_id(self, file_id: str) -> bool:
        path = join(self._upload_path, file_id)
        return isfile(path)

    def _stream_to_file(
        self, data_stream, path, max_size, overwrite_is_ok=False
    ) -> None:
        if exists(path) and not overwrite_is_ok:
            raise Exception(
                f"FileService._stream_to_file(): Refusing to overwrite existing file: '{path}'!"
            )
        self._create_folder(dirname(path))
        try:
            bytes_written = 0
            with open(path, "wb", opener=_write_opener) as fp:
                while True:
                    buffer = data_stream.read(self.BUFFER_SIZE)
                    if len(buffer) == 0:
                        break
                    fp.write(buffer)
                    bytes_written += len(buffer)
                    if max_size is not None and bytes_written > max_size:
                        raise FileTooLarge(
                            f"The file is too large (max {max_size} bytes)"
                        )
        except Exception as exc:
            self._handle_upload_error(exc, path)

    # intermediate files

    def create_temp_file(self, suffix="") -> str:
        fp, path = mkstemp(dir=self._temp_path, suffix=suffix)
        close(fp)
        return path

    @staticmethod
    def read_sequence_context(fasta_file: str) -> str:
        try:
            with open(fasta_file, "r") as fh:
                sequence = fh.readlines()[1].strip()
        except IndexError:
            sequence = ""
        return sequence

    # BAM file

    @staticmethod
    def remove_files(paths: Iterable[Path]) -> None:
        """Remove files from the file system, as clean-up after a commit.

        This never raises: the data was already committed, and a file
        that cannot be removed is only logged. A missing file is fine.

        :param paths: Paths of files to remove
        """
        for path in paths:
            try:
                unlink(path)
            except FileNotFoundError:
                pass
            except OSError as exc:
                logger.warning(f"Failed to delete '{path}': {exc}")

    def create_or_update_bam_file(
        self,
        dataset: Dataset,
        name: str,
        data_stream: IO[bytes],
        max_size: Optional[int],
    ) -> _Status:
        """Create (or update) a BAM file.

        For update, only the content is changed;
        not the database record, unless there is an
        unexpected failure, in which case the record
        is deleted.
        """
        try:
            bam_file = self.get_bam_file(dataset, name)
            self._update_bam_file(bam_file, data_stream, max_size)
            return _Status.UPDATED
        except NoResultFound:
            self._create_bam_file(dataset, name, data_stream, max_size)
            return _Status.CREATED

    def get_bam_file(self, dataset: Dataset, name: str) -> BamFile:
        """Get BAM record by dataset and file name.

        :param dataset: Dataset
        :param name: Original file name
        :return: BamFile
        """
        return self._session.scalars(
            select(BamFile).where(
                and_(
                    BamFile.dataset_id == dataset.id, BamFile.original_file_name == name
                )
            )
        ).one()

    def open_bam_file(self, bam_file: BamFile) -> IO[bytes]:
        """Open a BAM file for writing.

        :param bam_file: BamFile object
        :return: Opened handle
        """
        path = self._get_bam_file_path(bam_file)
        return open(path, "rb")

    def get_bam_info_list(self, dataset: Dataset) -> list[dict[str, Any]]:
        """Get all BAM files attachment info for the given dataset.

        :param dataset: Dataset instance
        :return: BAM file stat and name for each attachment
        """
        return [
            self._get_bam_file_info(bam) for bam in self._get_dataset_bam_list(dataset)
        ]

    def delete_bam_file_records(self, dataset: Dataset) -> list[Path]:
        """Delete the BAM file records (attachments) of a dataset.

        The caller commits, and only then removes the files
        from the file system with 'remove_files', so that a failure
        cannot leave records without their files.

        :param dataset: Dataset instance
        :return: Paths of the stored BAM files to remove after commit
        """
        paths = []
        for bam in self._get_dataset_bam_list(dataset):
            paths.append(Path(self._get_bam_file_path(bam)))
            self._session.delete(bam)
        return paths

    def remove_bam_file(self, bam_file: BamFile) -> None:
        """Remove a BAM file (attachment): record, then file.

        The record is deleted and committed first. If this fails the
        file is kept, and is still referenced.

        :param bam_file: BAM file instance
        """
        path = Path(self._get_bam_file_path(bam_file))
        try:
            self._session.delete(bam_file)
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise
        self.remove_files([path])

    # Upgrade reports

    def create_upgrade_dir(self, upgrade_id: int) -> Path:
        """Create the report directory of an upgrade.

        :param upgrade_id: Upgrade ID
        :raise FileExistsError: If it exists, e.g. left over by an
        upgrade of a database restored from a backup
        :return: Directory path
        """
        path = self.get_upgrade_dir(upgrade_id)
        path.mkdir()
        return path

    def get_upgrade_dir(self, upgrade_id: int) -> Path:
        """Get the report directory of an upgrade.

        :param upgrade_id: Upgrade ID
        :return: Directory path
        """
        return Path(self._get_upgrade_parent_dir(), str(upgrade_id))

    def write_upgrade_report(self, upgrade_id: int, name: str, content: str) -> Path:
        """Write a report file of an upgrade, replacing it if it exists.

        :param upgrade_id: Upgrade ID
        :param name: File name, e.g. plan.json
        :param content: File content
        :return: File path
        """
        path = Path(self.get_upgrade_dir(upgrade_id), name)
        tmp = path.with_name(f".{name}.tmp")
        tmp.write_text(content)
        os.replace(tmp, path)
        return path

    def _get_upgrade_parent_dir(self) -> Path:
        return Path(self._data_path, self.UPGRADE_DEST)

    def _get_bam_files_parent_dir(self) -> Path:
        return Path(self._data_path, self.BAM_DEST)

    def _update_bam_file(
        self,
        bam_file: BamFile,
        data_stream: IO[bytes],
        max_size: Optional[int],
    ) -> None:
        tmp_path = self._get_bam_file_tmp_path(bam_file)
        path = self._get_bam_file_path(bam_file)
        self._stream_to_file(data_stream, tmp_path, max_size)
        try:
            unlink(path)
        except FileNotFoundError:
            pass
        try:
            rename(tmp_path, path)
        except Exception as exc:
            logger.error(
                f"Failed to move '{tmp_path}' to '{path}': {str(exc)} - discarding database entry!"
            )
            self._session.delete(bam_file)
            raise exc

    def _get_bam_file_tmp_path(self, bam_file: BamFile) -> str:
        return join(
            self._get_bam_files_parent_dir().as_posix(),
            f"tmp.{bam_file.storage_file_name}",
        )

    def _get_bam_file_path(self, bam_file: BamFile) -> str:
        return join(
            self._get_bam_files_parent_dir().as_posix(), bam_file.storage_file_name
        )

    def _create_bam_file(
        self,
        dataset: Dataset,
        name: str,
        data_stream: IO[bytes],
        max_size: Optional[int],
    ) -> None:
        bam_file = BamFile(
            dataset_id=dataset.id,
            original_file_name=name,
            storage_file_name=f"{dataset.id}_{uuid4()}_{name}"[:256],
        )
        path = self._get_bam_file_path(bam_file)
        self._stream_to_file(data_stream, path, max_size)
        self._session.add(bam_file)
        self._session.commit()

    def _get_dataset_bam_list(self, dataset: Dataset) -> list[BamFile]:
        return self._session.scalars(
            select(BamFile).where(BamFile.dataset_id == dataset.id)
        ).all()

    def _get_bam_file_info(self, bam_file: BamFile) -> dict[str, Any]:
        path = self._get_bam_file_path(bam_file)
        stat_info = stat(path)
        return {
            "original_file_name": bam_file.original_file_name,
            "size_in_bytes": stat_info.st_size,
            "mtime_epoch": stat_info.st_mtime,
        }


def _write_opener(path, flags, mode=DEFAULT_MODE):
    """Open new files, with permissions independent of the process umask.

    To be used as `open(path, "w", opener=_write_opener)`, or with
    another mode: `opener=partial(_write_opener, mode=PRIVATE_MODE)`.
    """
    old_umask = umask(0o07)
    try:
        return os.open(path, flags, mode)
    finally:
        umask(old_umask)


@cache
def get_file_service() -> FileService:
    """Instantiate a FileService object by injecting its dependencies.

    :returns: File service instance
    :rtype: FileService
    """
    config = get_config()
    return FileService(
        get_session(),
        data_path=config.DATA_PATH,
        temp_path=config.BEDTOOLS_TMP_PATH,
        upload_path=config.UPLOAD_PATH,
        import_path=config.IMPORT_PATH,
    )

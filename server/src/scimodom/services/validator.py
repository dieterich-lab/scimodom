from dataclasses import dataclass, field
from functools import cache
import logging
import re
import csv
from typing import Generator

from sqlalchemy import select, func, exists
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from scimodom.database.database import get_session
from scimodom.database.models import (
    Dataset,
    DatasetModificationAssociation,
    DetectionTechnology,
    Modomics,
    Modification,
    Organism,
    Project,
    ProjectSelection,
)
from scimodom.services.annotation import get_annotation_service, AnnotationService
from scimodom.services.assembly import (
    get_assembly_service,
    AssemblyService,
)
from scimodom.services.bedtools import get_bedtools_service, BedToolsService
from scimodom.utils.importer.bed_importer import EufImporter
from scimodom.utils.dtos.bedtools import EufRecord
from scimodom.utils.specs.euf import (
    EUF_COMPATIBLE_VERSIONS,
    EUF_HEADERS,
    EUF_REQUIRED_HEADERS,
)
from scimodom.utils.specs.enums import AnnotationSource

logger = logging.getLogger(__name__)


@dataclass
class _ReadOnlyImportContext:
    taxa_id: int
    assembly_id: int

    is_liftover: bool = False
    chromosomes: dict[str, str | int] = field(default_factory=dict)
    modification_names: dict[str, dict[str, str | int]] = field(default_factory=dict)


@dataclass(kw_only=True)
class _DatasetImportContext(_ReadOnlyImportContext):
    project_id: str
    dataset_id: str
    title: str
    modification_ids: list[int]
    organism_id: int
    technology_id: int
    annotation_source: AnnotationSource
    dry_run_flag: bool
    update_flag: bool
    # the assembly the records are stored on: the current assembly of
    # the taxon, after liftover if needed. Without liftover, this is
    # assembly_id; it goes with the liftover on upload (patch 3)
    data_assembly_id: int | None = None


class SpecsError(Exception):
    """Exception for handling specification errors."""

    pass


class DatasetHeaderError(Exception):
    """Exception for bedRMod header.

    Handles mismatch between dataset header and input values.
    """

    pass


class DatasetImportError(Exception):
    """Exception for bedRMod import.

    Handles general import errors associated with
    the import context.
    """

    pass


class SelectionNotFoundError(Exception):
    """Exception for inconsistent import.

    Handles Dataset instantiation with a choice of
    modification, organism, and technology (selection)
    that is not available for the project.
    """

    pass


class DatasetExistsError(Exception):
    """Exception for handling Dataset instantiation.

    e.g. suspected duplicate entries.
    """

    pass


class DatasetUpdateError(Exception):
    """Exception for handling data records update.

    For existing dataset.
    """

    pass


class ValidatorService:
    """Provide a validator service for data import.

    Provide an import context and helper methods to
    perform validation and, where relevant, lift over
    during data import (EU-formatted or bedRMod files).

    :param session: SQLAlchemy ORM session
    :param annotation_service: Annotation service instance
    :param assembly_service: Assembly service instance
    :param bedtools_service: BedTools service instance
    :param data_service: Data service instance
    """

    FILE_FORMAT_VERSION_REGEXP = re.compile(r".*?([0-9.]+)\Z")
    # optional header fields that are also Dataset fields;
    # they must be validated on update
    UPDATE_HEADER_FIELDS = EUF_HEADERS.keys() - EUF_REQUIRED_HEADERS
    MODIFICATION_NAMES_REGEXP = re.compile(
        r"^([A-Za-z0-9]+):([A-Za-z0-9_\-\(\)\+,']+):([A-Za-z]+)$"
    )

    def __init__(
        self,
        session: Session,
        annotation_service: AnnotationService,
        assembly_service: AssemblyService,
        bedtools_service: BedToolsService,
    ):
        self._session = session
        self._annotation_service = annotation_service
        self._assembly_service = assembly_service
        self._bedtools_service = bedtools_service

        self._ro_context: _ReadOnlyImportContext
        self._context: _DatasetImportContext
        self._read_header: dict[str, str]
        self._name_map: dict[str, dict[str, str]]

    def create_read_only_import_context(
        self, importer: EufImporter, taxa_id: int, **kwargs
    ) -> None:
        """Create a minimal context for data import.

        To be used for importing data when writing
        to the database is not intended. This is used
        e.g. to import data for the Comparison View.

        The assembly of the file header must exist: assemblies
        are added by administrators (flask assembly add), never
        as a side effect of an import.

        :param importer: BED importer
        :type importer: EufImporter
        :param taxa_id: Taxonomy ID
        :type taxa_id: int
        :raises DatasetImportError: If the assembly does not exist
        """
        self._sanitize_header(importer)
        self._sanitize_taxa_id(taxa_id)
        assembly_name = self._read_header["assembly_name"]
        try:
            assembly = self._assembly_service.get_by_taxa_and_name(
                taxa_id, assembly_name
            )
        except NoResultFound as exc:
            raise DatasetImportError(
                f"Unknown assembly '{assembly_name}' for organism '{taxa_id}'."
            ) from exc
        kwargs = {**kwargs, "taxa_id": taxa_id, "assembly_id": assembly.id}
        self._ro_context = _ReadOnlyImportContext(**kwargs)
        self._sanitize_read_only_import_context()

    def create_import_context(self, importer: EufImporter, **kwargs) -> None:
        """Create and validate import context.

        To be used for importing data into the database.

        :param importer: BED importer
        :type importer: EufImporter
        """
        self._sanitize_header(importer)
        taxa_id = self._get_validated_taxa_id(
            kwargs["assembly_id"], kwargs["organism_id"]
        )
        kwargs = {**kwargs, "taxa_id": taxa_id}
        self._context = _DatasetImportContext(**kwargs)
        self._sanitize_import_context()

    def get_read_only_context(self) -> _ReadOnlyImportContext | None:
        """Return read-only context if exists.

        :returns: Read-only context
        :rtype: _ReadOnlyImportContext | None
        """
        try:
            return self._ro_context
        except AttributeError:
            return None

    def get_import_context(self) -> _DatasetImportContext | None:
        """Return dataset import context if exists.

        :returns: Dataset import context
        :rtype: _DatasetImportContext | None
        """
        try:
            return self._context
        except AttributeError:
            return None

    def get_validated_header(self) -> dict[str, str] | None:
        """Return imported header as dict if exists.

        :returns: bedRMod header as dict
        :rtype: ditc[str, str] | None
        """
        try:
            return self._read_header
        except AttributeError:
            return None

    def get_validated_records(
        self,
        importer: EufImporter,
        context: _ReadOnlyImportContext | _DatasetImportContext,
    ) -> Generator[EufRecord, None, None]:
        """Parse, eventually lift over, and return records.

        This method provides additional validation, i.e. in
        addition to model validation performed by the importer.

        :param importer: BED importer
        :type importer: EufImporter
        :param context: Import context
        :type 2context: _ReadOnlyImportContext | _DatasetImportContext
        """
        if context.is_liftover:
            for record in self._do_lift_over(importer, context):
                yield record
        else:
            for record in self._do_direct_import(importer, context):
                yield record

    @staticmethod
    def _check_euf_record(record, importer, context, check_range: bool = False) -> bool:
        if record.chrom not in context.chromosomes:
            importer.report_error(
                f"Unrecognized chrom: {record.chrom}. Ignore this warning "
                "for scaffolds and contigs, otherwise this could be due to misformatting!"
            )
            return False
        if record.name not in context.modification_names:
            importer.report_error(f"Unrecognized name: {record.name}.")
            return False
        if check_range:
            # only for coordinates of the current assembly
            if record.end > context.chromosomes.get(record.chrom):
                importer.report_error(
                    f"Invalid coordinates: chromEnd {record.end} is greater "
                    f"than the size of chromosome {record.chrom}."
                )
                return False
        if record.thick_start != record.start or record.thick_end != record.end:
            importer.report_error(
                "Invalid coordinates: thickStart and thickEnd must be identical "
                "to chromStart and chromEnd respectively."
            )
            return False
        return True

    @staticmethod
    def _is_valid_primary_base(
        primary_base: str, reference_base: str, all_reference_bases: set[str]
    ) -> bool:
        # a known reference base, incl. T - N not allowed
        base = primary_base.upper()
        if reference_base.upper() in ("A", "C", "G", "U"):
            expected = {reference_base.upper()}
            if "U" in expected:
                expected.add("T")
            return base in expected
        # X and QtRNA are success...
        return primary_base in {b for b in all_reference_bases}

    def _sanitize_header(
        self,
        importer: EufImporter,
    ) -> None:
        file_format = importer.get_header("fileformat")
        if file_format is None:
            raise SpecsError("Failed to parse version from header (1).")
        match = self.FILE_FORMAT_VERSION_REGEXP.match(file_format)
        if match is None:
            raise SpecsError("Failed to parse version from header (2).")
        version = match.group(1)
        if version not in EUF_COMPATIBLE_VERSIONS:
            raise SpecsError(f"Unknown or outdated version {version}.")

        read_header = {}
        for header_tag, column in EUF_HEADERS.items():
            value = importer.get_header(header_tag)
            if value is None:
                raise SpecsError(f"Required header '{header_tag}' is missing.")
            if header_tag in EUF_REQUIRED_HEADERS and value == "":
                raise SpecsError(f"Required header '{header_tag}' is empty.")
            read_header[column] = value

        self._read_header = read_header
        self._sanitize_modification_names()

    def _sanitize_modification_names(self) -> None:
        reference_bases = self._get_reference_bases_by_short_name()
        modification_names = next(
            csv.reader(
                [self._read_header["modification_names"]], delimiter=",", quotechar='"'
            )
        )
        name_map = {}
        for name in modification_names:
            match = self.MODIFICATION_NAMES_REGEXP.match(name)
            if match is None:
                raise SpecsError("Failed to parse 'modification_names' from header.")
            name, short_name, primary_base = match.groups()
            if short_name not in reference_bases:
                raise SpecsError(f"Unrecognized short name: {short_name}.")
            if not self._is_valid_primary_base(
                primary_base, reference_bases[short_name], set(reference_bases.values())
            ):
                raise SpecsError(
                    f"Unrecognized primary base for {short_name}: {primary_base}. "
                    f"Expected {reference_bases[short_name]}."
                )
            name_map[short_name] = {
                "name": name,
                "primary_base": primary_base,
            }
        self._name_map = name_map

    def _sanitize_taxa_id(self, input_taxa_id: int) -> None:
        taxa_id = self._read_header["taxa_id"]
        if taxa_id != str(input_taxa_id):
            raise DatasetHeaderError(
                f"Expected {input_taxa_id} for 'organism'; got {taxa_id} from file header."
            )

    def _sanitize_assembly(
        self, context: _ReadOnlyImportContext | _DatasetImportContext
    ) -> tuple[bool, list[str], dict[str, int]]:
        assembly = self._assembly_service.get_by_id(context.assembly_id)
        assembly_name = self._read_header["assembly_name"]
        if assembly.name != assembly_name:
            raise DatasetHeaderError(
                f"Expected {assembly.name} for 'assembly'; got {assembly_name} from file header."
            )
        is_liftover = not self._assembly_service.is_current_assembly(assembly)
        chromosomes = {
            chrom["chrom"]: chrom["size"]
            for chrom in self._assembly_service.get_chroms(assembly.taxa_id)
        }
        return is_liftover, chromosomes

    def _sanitize_read_only_import_context(self) -> None:
        (
            self._ro_context.is_liftover,
            self._ro_context.chromosomes,
        ) = self._sanitize_assembly(self._ro_context)
        # dict value (int) unused for read-only import context
        self._ro_context.modification_names = {
            name_map["name"]: {
                "short_name": short_name,
                "id": hash(short_name),
            }
            for short_name, name_map in self._name_map.items()
        }

    def _sanitize_import_context(self) -> None:
        (
            self._context.is_liftover,
            self._context.chromosomes,
        ) = self._sanitize_assembly(self._context)
        self._context.data_assembly_id = self._assembly_service.get_current(
            self._context.taxa_id
        ).id
        is_found = self._session.query(
            exists().where(Project.id == self._context.project_id)
        ).scalar()
        if not is_found:
            raise DatasetImportError(f"No such SMID: {self._context.project_id}.")
        self._sanitize_modification_ids()
        try:
            _ = self._get_technology(self._context.technology_id)
        except NoResultFound:
            raise DatasetImportError(
                f"No such technology ID: {self._context.technology_id}."
            )
        self._check_project_selections()
        if self._context.update_flag:
            self._check_dataset_update()
        else:
            self._check_for_duplicate_dataset()

    def _sanitize_modification_ids(self) -> None:
        if len(set(self._context.modification_ids)) != len(
            self._context.modification_ids
        ):
            raise DatasetImportError("Repeated modification IDs.")
        for mid in self._context.modification_ids:
            try:
                short_name = self._modification_id_to_name(mid)
                name_map = self._name_map[short_name]
                self._context.modification_names[name_map["name"]] = {
                    "short_name": short_name,
                    "id": mid,
                }
            except NoResultFound:
                raise DatasetImportError(f"No such modification ID: {mid}.")
            except KeyError:
                raise DatasetImportError(
                    f"Expected '{short_name}' for short name; "
                    "missing from 'modification_names'."
                )
        selected = sorted(n["short_name"] for n in self._selected_modifications())
        declared = sorted(self._name_map)
        if selected != declared:
            raise DatasetHeaderError(
                f"Modifications from header 'modification_names' {declared} "
                f"do not match the selection {selected}."
            )
        if not self._annotation_service.check_annotation_source(
            self._context.annotation_source, self._context.modification_ids
        ):
            raise DatasetImportError("Inconsistent source!")

    def _check_project_selections(self) -> None:
        """Validate the selections of a dataset against its project.

        Datasets can only be added to a project for the combinations of
        modification, organism, and technology that are declared for
        the project (project selection). The corresponding selection
        itself is created on import, if needed.
        """
        found = set(
            self._session.execute(
                select(ProjectSelection.modification_id).where(
                    ProjectSelection.project_id == self._context.project_id,
                    ProjectSelection.organism_id == self._context.organism_id,
                    ProjectSelection.technology_id == self._context.technology_id,
                    ProjectSelection.modification_id.in_(
                        self._context.modification_ids
                    ),
                )
            )
            .scalars()
            .all()
        )
        missing = sorted(
            n["short_name"]
            for n in self._selected_modifications()
            if n["id"] not in found
        )
        if missing:
            technology = self._get_technology(self._context.technology_id)
            organism = self._get_organism(self._context.organism_id)
            raise SelectionNotFoundError(
                f"Selection with {', '.join(missing)}, {organism.cto}, and "
                f"{technology.tech} ({organism.taxa_id}) is not available "
                f"for project '{self._context.project_id}'."
            )

    def _check_for_duplicate_dataset(self) -> None:
        dataset_id = self._session.execute(
            select(func.distinct(Dataset.id))
            .join(
                DatasetModificationAssociation,
                Dataset.associations,
                isouter=True,
            )
            .where(
                Dataset.project_id == self._context.project_id,
                Dataset.title == self._context.title,
                DatasetModificationAssociation.modification_id.in_(
                    self._context.modification_ids
                ),
                Dataset.organism_id == self._context.organism_id,
                Dataset.technology_id == self._context.technology_id,
            )
        ).scalar_one_or_none()
        if dataset_id:
            raise DatasetExistsError(
                f"Suspected duplicate dataset '{dataset_id}' "
                f"(SMID '{self._context.project_id}'), "
                f"and title '{self._context.title}'."
            )

    def _check_dataset_update(self) -> None:
        try:
            dataset = self._session.get_one(Dataset, self._context.dataset_id)
        except NoResultFound:
            raise DatasetUpdateError(
                f"No such dataset: '{self._context.dataset_id}'."
            ) from None

        mismatches = []

        def _compare(column, stored, given) -> None:
            if stored != given:
                mismatches.append(
                    f"{column}: Dataset has '{stored}', got '{given}'",
                )

        context_fields = {
            "project_id": self._context.project_id,
            "title": self._context.title,
            "organism_id": self._context.organism_id,
            "technology_id": self._context.technology_id,
        }
        for column, value in context_fields.items():
            _compare(column, getattr(dataset, column), value)

        # proxy for modification_names cf. _sanitize_modification_ids
        stored_ids = sorted(self._get_modification_associations(dataset.id))
        _compare(
            "modifications",
            stored_ids,
            sorted(self._context.modification_ids),
        )

        # empty strings stored as NULL on dataset creation
        for header_tag in self.UPDATE_HEADER_FIELDS:
            column = EUF_HEADERS[header_tag]
            _compare(
                column,
                getattr(dataset, column) or "",
                self._read_header[column],
            )

        if mismatches:
            raise DatasetUpdateError(
                f"Cannot update records for dataset '{dataset.id}'. "
                f"The metadata has changed. {'; '.join(mismatches)}."
            )

    def _selected_modifications(self) -> dict[str, str | int]:
        yield from self._context.modification_names.values()

    def _modification_id_to_name(self, idx: int) -> str:
        return self._session.execute(
            select(Modomics.short_name)
            .join(Modification, Modomics.modifications)
            .where(Modification.id == idx)
        ).scalar_one()

    def _get_reference_bases_by_short_name(self) -> dict[str, str]:
        return dict(
            self._session.execute(
                select(Modomics.short_name, Modomics.reference_nucleobase)
            ).all()
        )

    def _get_modification_associations(self, dataset_id: str) -> list[int]:
        return (
            self._session.execute(
                select(DatasetModificationAssociation.modification_id).filter_by(
                    dataset_id=dataset_id
                )
            )
            .scalars()
            .all()
        )

    def _get_technology(self, idx: int) -> DetectionTechnology:
        return self._session.get_one(DetectionTechnology, idx)

    def _get_organism(self, idx: int) -> Organism:
        return self._session.get_one(Organism, idx)

    def _get_validated_taxa_id(self, assembly_id: int, organism_id: int) -> int:
        try:
            assembly = self._assembly_service.get_by_id(assembly_id)
        except NoResultFound:
            raise DatasetImportError(f"No such assembly ID: {assembly_id}.")
        try:
            organism = self._get_organism(organism_id)
        except NoResultFound:
            raise DatasetImportError(f"No such organism ID: {organism_id}.")
        if assembly.taxa_id != organism.taxa_id:
            raise DatasetImportError(
                f"No such assembly {assembly.name} for organism {organism.taxa_id}."
            )
        taxa_id = assembly.taxa_id
        self._sanitize_taxa_id(taxa_id)
        return taxa_id

    def _do_direct_import(
        self,
        importer: EufImporter,
        context: _ReadOnlyImportContext | _DatasetImportContext,
    ) -> Generator[EufRecord, None, None]:
        for record in importer.parse():
            if self._check_euf_record(record, importer, context, check_range=True):
                yield record

    def _do_lift_over(
        self,
        importer: EufImporter,
        context: _ReadOnlyImportContext | _DatasetImportContext,
    ) -> Generator[EufRecord, None, None]:
        def generator():
            for record in importer.parse():
                if self._check_euf_record(record, importer, context):
                    yield record

        assembly = self._assembly_service.get_by_id(context.assembly_id)
        current_assembly_name = self._assembly_service.get_name_for_version(
            assembly.taxa_id
        )
        logger.info(
            f"Lifting over from {assembly.name} to {current_assembly_name}. "
            "Overwriting thick coordinates with new start and end values."
        )
        raw_file = self._bedtools_service.create_temp_euf_file(generator())
        with self._assembly_service.create_lifted_file(assembly, raw_file) as fh:
            lifted_importer = EufImporter(stream=fh, source=fh.name)
            for lifted_record in lifted_importer.parse():
                # CrossMap updates "chrom", "start", "end", and "strand" only
                lifted_record.thick_start = lifted_record.start
                lifted_record.thick_end = lifted_record.end
                if self._check_euf_record(
                    lifted_record, lifted_importer, context, check_range=True
                ):
                    yield lifted_record


@cache
def get_validator_service() -> ValidatorService:
    """Instantiate a ValidatorService object by injecting its dependencies.

    :returns: Import service instance
    :rtype: ValidatorService
    """
    return ValidatorService(
        session=get_session(),
        annotation_service=get_annotation_service(),
        assembly_service=get_assembly_service(),
        bedtools_service=get_bedtools_service(),
    )

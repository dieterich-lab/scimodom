Change log
^^^^^^^^^^

All notable changes to scimodom will be documented in this file.
The format is based on `Keep a Changelog <http://keepachangelog.com>`_, and this project adheres to `Semantic Versioning <http://semver.org>`_.

[Unreleased] - 2025-05
""""""""""""""""""""""

**Fixed**

- Liftover of thick coordinates :issue:`122`
- Add unique constraint to data records
- OverflowError :issue:`180`
- Modification site: records of other taxa and of the other strand are no longer reported :issue:`214`
- Search by chromosome window: the start is bounded by the window end (same results, smaller index range) :issue:`214`
- Modification site table: only records of other datasets with the same modification (name) are listed :issue:`214`
- Annotation of organisms whose gene identifiers are imported by Ensembl (FlyBase, WormBase) :issue:`157`
- Explicit assembly name ignored for assembly files other than chain files :issue:`157`
- Duplicate dataset check: no longer fails with overlapping sets of modifications :issue:`214`

**Changed**

- Update to euf-specs v2 :issue:`167`, :issue:`175`
- Database migration :issue:`167`
- Display of missing coverage and frequency for BED6
- API: ``strand`` is required for ``/modifications/sites``, ``/sites/context`` and ``/sites/targets`` :issue:`214`
- API: the record identifier in ``/modifications/records`` is ``data_id`` (was ``id``) :issue:`214`
- Gene identifiers of an annotation are validated against known formats; the intergenic sentinel is read from the database :issue:`157`
- Database sessions use REPEATABLE READ explicitly (MySQL/MariaDB) :issue:`157`
- Chain files are stored with their target assembly, under ``chain/``; existing chain files must be moved once (see *Database*); a failed chain download no longer removes other assembly files :issue:`157`
- Assemblies are no longer added on the fly by an import (upload, Compare): an unknown assembly is rejected, assemblies are added by administrators only :issue:`157`
- Ensembl REST over https; release 116 (jun2026) is read from rest.ensembl.org, which has no archive host :issue:`157`
- Ensembl 116 GTF files of non-vertebrates (fly, worm) are named after the Ensembl Genomes release (63) :issue:`157`
- The current annotation is recorded per assembly and source (``current_annotation``); ``annotation_version`` is removed, the annotation release is a string :issue:`214`
- Genes are keyed by an integer; ``data_annotation`` references it (``genomic_annotation_id``) :issue:`214`
- Datasets and selections record the assembly of their records :issue:`214`
- API: the annotation ``release`` is a string :issue:`214`
- bedRMod export: the header assembly and annotation version come from the dataset :issue:`214`
- No current assembly: ``assembly_version`` and ``assembly.version`` are removed; records are stored, searched, and compared on the assembly they were submitted on; an assembly accepts records once it has a current annotation :issue:`214`
- Upload: no liftover; the header assembly must be the assembly of the form, with a current annotation for the source of the RNA type :issue:`214`
- Compare: records are compared on the assembly of the reference datasets (one assembly); comparison datasets must be on it; an uploaded bedRMod file is lifted over to it if needed :issue:`214`
- Duplicate dataset: same project, title, organism, technology, assembly, and set of modifications :issue:`214`
- ``flask assembly add`` adds the assembly of an Ensembl release, and chain files to it; ``flask annotation add`` adds the first annotation of a source to an assembly, which becomes current (checked before the confirmation, refused if the assembly has one); ``flask assembly list`` shows assemblies with their current annotations :issue:`214`
- Project selections name their assembly (``project_selection.assembly_id``), which must have a current annotation for the source of the RNA type; ``flask project add-selection`` takes ``--assembly`` :issue:`214`
- ``flask setup upsert`` reads seed data only: assemblies and annotations are added by command :issue:`214`
- API: ``assembly`` (name, exact match) is required for ``/catalogs/chromosomes``, ``/modifications/records``, ``/sites``, ``/sites/context`` and ``/sites/targets``, which no longer take ``taxaId``; a missing assembly is a *400*, an unknown one a *404*; ``taxaId`` is no longer a parameter of comparisons :issue:`214`
- API: ``/catalogs/assemblies`` is removed: the available assemblies are those with a current annotation; ``/catalogs/annotations`` takes optional ``assembly``, ``rnaType`` (the source of its annotations, *i.e.* the assemblies available for it), and ``state`` (``live``: annotations of datasets, ``ready``: none yet), and each annotation carries its ``state`` :issue:`214`
- API: selections, project selections, datasets, and records carry their assembly (records: ``assembly_name``, also in the CSV export) :issue:`214`
- Client: organisms are selected with their assembly, *e.g.* "HeLa · H. sapiens (GRCh38)"; the upload form offers the project selections with their assembly; the project request form offers the assemblies available for the RNA type; Browse shows the assembly :issue:`214`
- Site counts: a site is distinct per assembly (the same coordinates on two assemblies of a taxon are two sites); the aggregates are kept per taxon, assembly, and modification; API: ``/modifications/records/count``, ``/sites/count``, and ``/datasets/count`` take an optional ``assembly`` :issue:`214`
- Index ``ix_data_dataset_coords`` (dataset_id, chrom, start, end) replaces ``ix_data_dataset_id``: search by gene or chromosome window reads only the window :issue:`214`

**Added**

- Validation of thick coordinates for import (not in DTOs or ORM models)
- Tests on MariaDB (``-m mariadb``, deselected by default) :issue:`157`
- Migration round trip tested on MariaDB; downgrades restore exactly or refuse :issue:`214`
- Tests with two assemblies of one taxon through search, gene cache, and counts (SQLite and MariaDB) :issue:`214`

**Removed**

- Offending datasets (Nm-Mut-seq, m7G-seq)

[4.0.2] - 2025-04-30
""""""""""""""""""""

**Fixed**

- Form (date validation) :issue:`162`
- Database schema/migration and :issue:`166`
- CLI (project delete) :issue:`178`
- Vitest vulnerability

**Changed**

- Documentation

**Added**

- Favicon

**Removed**

- RBP logos-related code

[4.0.1] - 2025-03-26
""""""""""""""""""""

**Fixed**

- :issue:`165`

[4.0.0] - 2025-03-10
""""""""""""""""""""

**Fixed**

- Gene cache query missing filter for modification.

**Changed**

- CLI
- Documentation

**Added**

- CLI tests

[3.1.1] - 2025-01-15
""""""""""""""""""""

**Fixed**

- ValidationError for IntersectResponse in ``/api/v0/modification/target/RBP?`` (Bed6Record DTO).
- EUFID link in ModificationSiteTable.

**Changed**

- dev and tests dependencies
- node/npm version

[3.1.0] - 2025-01-08
""""""""""""""""""""

**Fixed**

- URL constructor
- Gene cache management
- EUF toggle in Comparison
- SMID/EUFID length validation

**Changed**

- API version management
- utils
- Error handling
- Documentation

**Added**

- bedRMod validation in Comparison (:issue:`92`)
- TypeScript

[3.0.0] 2024-09-25
""""""""""""""""""

**Fixed**

- Missing query for chromosome end
- Annotation: missing records (:issue:`141`)
- Annotation: feature, gene, and biotype association (:issue:`139`)

**Changed**

- Search API
- Minor changes to the web interface (info button)
- Link to matched Ensembl version (110)

**Added**

- Search table full export (:issue:`151`)
- Search query modalities (gene search)
- Link to Ensembl gene table (:issue:`140`)
- Chart data caching, CLI-related utilities, and update on import

[2.0.6] 2024-08-15
""""""""""""""""""

First release.

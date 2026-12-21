.. _database_overview:

Data model and design
=====================

Nomenclature
------------

The nomenclature for RNA types (table ``rna_type``), modifications (table ``modomics``), technologies (table ``method``), and taxa (tables ``taxonomy`` and ``ncbi_taxa``) is fixed. Assembly and annotation follow the Ensembl format specification.

The classification of detection technologies is taken from this `paper <https://www.nature.com/articles/s12276-022-00821-0>`_ *.e.g.* NGS 2nd generation is subclassified into direct sequencing, chemical-assisted sequencing (m6A-SAC-seq, RiboMeth-seq, ...), Antibody-based (m6A-seq/MeRIP, ...), enzyme/protein-assisted (DART-seq, MAZTER-seq, ...).

Dates are formatted as: YYYY-MM-DD (ISO 8601).

Data management
---------------

This section presents a general explanation how projects are created and how datasets are associated with projects. It is assumed
that the application is already up and running, see `Flask CLI Initialization <https://dieterich-lab.github.io/scimodom/flask.html#initialization>`_.

Consult the `Data Management <https://scimodom.dieterichlab.org/documentation/management>`_ section of the Documentation for examples.

Project creation
^^^^^^^^^^^^^^^^

To create a project request, go to *User menu* > *Data* > *Project template*. Upon successful submission, a draft template is
created. The project is not immediately available; the request template must first be reviewed by the system administrator.

.. admonition:: For maintainers

   Project templates can be created from a CSV file using the CLI command ``flask project create-template``. The actual project creation and
   user-project association are also handled by ``flask`` commands, see `Flask CLI Project and data management <https://dieterich-lab.github.io/scimodom/flask.html#project-and-data-management>`_ for details.

Each project is assigned a **Sci-ModoM** identifier or **SMID**. This identifier is permanent. Once a project is created, a user is associated
with the newly created project, and can see it under *User menu* > *Settings*. Users are then allowed to upload dataset (bedRMod) and to attach BAM files to a dataset.

Project template
""""""""""""""""

In the background, the following standard template is created:

.. code-block:: json

    {
        "title": "Project Title",
        "summary": "Project Summary",
        "contact_name": "Surname, Forename",
        "contact_institution": "Institution",
        "contact_email": "email@example.com",
        "date_published": "2024-06-11T00:00:00",
        "external_sources": [
            {
                "doi": "10.XXXX/...",
                "pmid": null
            }
        ],
        "metadata": [
            {
                "rna": "WTS",
                "modomics_id": "2000000006A",
                "tech": "m6A-SAC-seq",
                "method_id": "e00d694d",
                "organism": {"taxa_id": 9606, "cto": "HeLa", "assembly_name": "GRCh38", "assembly_id": 1},
                "note": "Note"
            },
            {
                "rna": "WTS",
                "modomics_id": "2000000006A",
                "tech": "m6A-SAC-seq",
                "method_id": "e00d694d",
                "organism": {"taxa_id": 9606, "cto": "HEK293", "assembly_name": "GRCh38", "assembly_id": null},
                "note": ""
            }
        ]
    }

``"external_sources": []`` and ``"date_published": null`` are allowed (no public sources). If there is at least one source, one of DOI or PMID must be defined, *i.e.* they cannot be both ``"doi": null`` and ``"pmid": null``. DOI format includes only the prefix and suffix, without the doi.org proxy server. ``"metadata"`` is a list of entries with at least one entry. All keys are required, ``"assembly_id"`` and ``"note"`` are optional. Each ``"metadata"`` entry provides information for a given dataset (bedRMod file). A single dataset may also require two or more entries for ``metadata`` *e.g.* if two or more modifications are given in the same bedRMod file.


.. admonition:: For maintainers

   The combinations of modification, organism, technology, and assembly given in ``metadata`` are the *selections* of the project: a dataset can only be
   added to the project for one of these combinations (additional selections can be added using the CLI command ``flask project add-selection``).
   The assembly of a selection must have a current annotation for the source of its RNA type.

Dataset upload
^^^^^^^^^^^^^^

This is done using the upload forms (*Upload bedRMod*, *Attach BAM files*) under *User menu* > *Data* > *Dataset upload*.
Upon successful upload, a dataset is assigned a EUF identifier or **EUFID**. This identifier is permanent. A given project (**SMID**) can
have one or more dataset (**EUFID**) attached to it.

On upload, dataset are immediately made public. You cannot change or delete projects and datasets. You can however decide to upload and/or remove dataset attachments (BAM files).


.. admonition:: For maintainers

   Datasets can be added one at a time or in batch, and records can be updated for an existing dataset. Consult the
   `Flask CLI Project and data management <https://dieterich-lab.github.io/scimodom/flask.html#project-and-data-management>`_ section.


.. important::

    A given dataset or bedRMod file can contain more than one modification, as reported in column 4 (MODOMICS short name), but this should
    be for the same RNA type. A dataset or bedRMod file can only contain ONE RNA type, ONE technology, ONE organism (incl. cell type, tissue,
    or organ), and records from the same assembly. The best way to handle treatment and/or conditions is to have as many bedRMod
    files as required to describe the experimental protocol, and provide a meaningful title for each file.

.. attention::

    The terminology for RNA types is built around the concept of sequencing method rather than the biological definition of RNA species.
    **Sci-ModoM** currently only supports the following type: RNAs obtained from *WTS* or *whole transcriptome sequencing*. We plan
    to include additional types, such as *tRNA* or *transfer RNA* in a very near future. If you use a general sequencing method and your
    data contains *mRNAs* and *non-coding RNAs* (mostly long, but also short such as *mt-RNAs*, residual *rRNAs*, *etc.*), then *WTS* is
    the right RNA type.

.. caution::

    Dataset upload will fail if there are too many skipped records *e.g.* due to inconsistent or wrong data formatting. Consult the
    `bedRMod format specification <https://dieterich-lab.github.io/scimodom/bedrmod.html>`_ for details, and the
    the `Data Management (Dataset upload errors) <https://scimodom.dieterichlab.org/documentation/management>`_ section of the
    Documentation for examples.

    In practice, a threshold is set at 5%, *i.e.* up to 5% of your records can be discarded silently before upload fails. This
    allows *e.g.* to upload dataset where a small number of entries are from contigs or scaffolds, *etc.*

    Dataset that are of a different assembly version are lifted over before being written to the database. Unmapped features
    are discarded. The threshold is currently set a 30%, *i.e.* up to 30% of your records are allowed to de discarded
    silently before upload fails.

    The thresholds are defined in *scimodom.utils.specs.enums.ImportLimits*.


Assembly and annotation
-----------------------

This section presents a general explanation how assemblies and annotations are handled by the application, and how they are created.
This is currently only valid for Ensembl releases. The current release and destinations for Ensembl services are defined in an Ensembl
enumeration in `scimodom.utils.specs.enums.Ensembl <https://github.com/dieterich-lab/scimodom/blob/23e7d2bc872343517e981613d5f847a4cfa2292e/server/src/scimodom/utils/specs/enums.py>`_.

Assemblies and annotations are added by command, see `Flask CLI Setup <https://dieterich-lab.github.io/scimodom/flask.html#assembly-and-annotation>`_.

Assembly
^^^^^^^^

Several assemblies of an organism may exist, and none is *current*: records are stored, searched, and compared on the
assembly they were submitted on. The Ensembl snapshot the files of an assembly were obtained from is recorded in its
manifest. An assembly exists in the database only once its files exist.

How does it work?

* An assembly accepts records once it has a current annotation for the source of their RNA type (see below). Adding
  it is the responsibility of the administrator (``flask annotation add``; ``flask assembly list`` shows the current
  annotations of each assembly). Project selections (project template, ``flask project add-selection``) and dataset
  upload require it, and it is checked there; search, comparison, and browsing use datasets and selections, which only
  exist on such assemblies.

* The API does not list assemblies, but current annotations (``GET /catalogs/annotations``): an assembly is available for
  an RNA type if it has a current annotation for its source (``rnaType``), and the project request form only offers
  those. An assembly without any current annotation, *e.g.* a legacy row, is not listed. The ``state`` of an annotation
  is ``live`` if it annotates datasets (on its assembly, of an RNA type using its source), ``ready`` if not yet. Each project selection names its assembly: the upload form offers the organisms of the
  project selections with their assembly, *e.g.* "HeLa · H. sapiens (GRCh38)".

* On upload, the ``#assembly`` header of the bedRMod file must be the assembly of the selected project selection, and
  that assembly must have a current annotation for the source of the RNA type. Records are not lifted over on upload.

* In the comparison view, the reference datasets must be on one assembly, the assembly of the comparison. Comparison
  datasets must be on it. An uploaded bedRMod file on another assembly of the organism is lifted over to it, which
  requires a chain file to that assembly; a BED6 file is taken to be on it.

* Chain files are stored with their target assembly, under ``chain/``, *e.g.*
  ``assembly/Homo_sapiens/GRCh38/chain/GRCh37_to_GRCh38.chain.gz``, and are added with it (``flask assembly add``). If a
  download fails, only the file being created is removed. Chain files at their former location, with their source
  assembly (*e.g.* ``assembly/Homo_sapiens/GRCh37/GRCh37_to_GRCh38.chain.gz``), are not used, and must be moved once,
  *e.g.* from the data directory:

  .. code-block:: bash

      cd assembly
      for f in */*/*_to_*.chain.gz; do
          organism="${f%%/*}"
          name="${f##*/}"
          target="${name#*_to_}"
          target="${target%.chain.gz}"
          mkdir -p "${organism}/${target}/chain"
          mv -n "${f}" "${organism}/${target}/chain/${name}"
      done
      # left over: none expected
      ls */*/*_to_*.chain.gz 2>/dev/null

  Source assembly directories left empty can then be removed (``find . -mindepth 2 -maxdepth 2 -type d -empty -delete``).

* During data upload, records from contigs/scaffolds are discarded (only records from chromosomes are kept).

* Assembly records left from the former schema, kept only to lift over from (*e.g.* GRCh37 without files), have no
  current annotation and no datasets. They can be removed once no dataset, selection, or annotation
  references them, *e.g.*

  .. code-block:: mysql

      delete from assembly
      where id not in (select assembly_id from current_annotation)
        and id not in (select assembly_id from annotation)
        and id not in (select assembly_id from dataset)
        and id not in (select assembly_id from selection);

  The files of an assembly, if any, are not removed by this query.

.. important::

    Chromosomes must be formatted following the Ensembl short format *e.g.* 1 and not chr1, or MT and not chrM. The ``#assembly`` header
    entry from the bedRMod file must match exactly the chosen assembly from the database, and must follow the Ensembl nomenclature *e.g.*
    GRCh38 for human.

Annotation
^^^^^^^^^^

An assembly has one current annotation per source, recorded in ``current_annotation``. Several annotations (releases)
of a source may exist for an assembly; the one the assembly points to is used. A composite foreign key makes the pointer
name an annotation of its own assembly and source; it references ``annotation (id, assembly_id, source)``, a unique key
that is redundant as a rule (``id`` is unique) but required as the target of a foreign key. An annotation references the assembly it
is in the coordinate system of, so that dependency is recorded in the database rather than left to the file system. The
release is a property of the annotation (a string): nothing requires every organism, or every assembly, to be on the
same one.

Genes are keyed by an integer (``genomic_annotation.id``); the gene identifier of the source (*e.g.* Ensembl) is
``genomic_annotation.gene_id``, unique within an annotation, so that the same gene identifier may be in two annotations
(*e.g.* of two assemblies). ``data_annotation.genomic_annotation_id`` references the integer key. Datasets and selections
record the assembly of their records (``assembly_id``).

How does it work?

* Upon creation of a new annotation, features (Exon, CDS, 3'UTR, 5'UTR, introns, and intergenic regions) are extracted and written to disk. The ``genomic_annotation`` table is updated.
  All gene identifiers must share one known format and prefix (Ensembl, or FlyBase and WormBase as imported by Ensembl, cf. ``scimodom.utils.specs.geneids``), otherwise the annotation is not created.
  Intergenic regions are recorded under one *sentinel* gene per annotation, named after that prefix *e.g.* ``ENSIntergenic``, ``ENSMUSIntergenic``, ``FBgIntergenic``.
  Data records are annotated with the sentinel stored in ``genomic_annotation``, it is not derived again.

* During data upload, records are annotated *on the fly* to ``data_annotation``. A given modification can thus be annotated *e.g.* as Exon,
  3'UTR, and CDS, possibly with different ``gene_name`` or ``gene_id``, resulting in more than one entry in ``data_annotation``.

* Finally, upon successful upload and annotation, the gene cache is updated. This cache consist of sets of gene symbols
  (``genomic_annotation.name``) coming from ``data_annotation`` for all dataset associated with a given *selection* (RNA modification,
  organism, and technology). These gene sets are used to feed the gene selection ``AutoComplete`` in the Search View.


Migrations
^^^^^^^^^^

Migrations are run with Alembic, *e.g.* ``alembic upgrade head`` under the *server* directory. Every migration checks the
database before its first change: MariaDB does not roll back schema changes, so a check that fails halfway would leave the
database half-migrated.

A downgrade restores exactly what the upgrade found, or refuses with a message naming the cause; it never invents
values. Some data cannot be represented in an older schema, *e.g.* once an assembly has two annotations of a source, or
an organism has records on two assemblies. From then on, the downgrade refuses, and the way back is the backup taken
before upgrading: always back up the database (and the data directory) before upgrading production.

Downgrading below the current annotation pointer (revision ``467b6ad166f3``) requires the annotation version tag of the
former schema, *e.g.* that of the setup file *annotation_version.csv*:

.. code-block:: bash

    alembic -x annotation_version=cp6qKL4t4Wws downgrade 7c1f2b9ad540

It refuses if an annotation is not current, if records are on an assembly that is not the current one of their taxon,
or if a release is not an integer. Downgrading below the integer gene key (revision ``d16c5eac3093``) refuses if a gene
identifier is in more than one annotation.

Downgrading below the removal of the current assembly (revision ``c93dc0cd7eee``) requires the assembly version tag of
the former schema, *e.g.* that of the setup file *assembly_version.csv*, unless there is no assembly:

.. code-block:: bash

    alembic -x assembly_version=K9FeTPiZ4abQ downgrade d16c5eac3093

The upgrade gives each project selection the current assembly of its taxon (``project_selection.assembly_id``), and
refuses if a taxon with project selections has no current assembly, or more than one. On downgrade, the assemblies
with a current annotation, a dataset, a selection, or a project selection get the tag (they are *current*); the others
get the placeholder ``NOTCURRENT00``. It refuses if an organism has more than one such assembly, or if a project
selection is declared on more than one assembly.

The round trip of these revisions is tested on MariaDB (``-m mariadb``, *tests/integration/migrations*).

Database upgrade
^^^^^^^^^^^^^^^^

.. admonition:: For maintainers

  It is currently not possible to perform a database upgrade. A method implementation is described below.


* Give the Ensembl release and archive to the upgrade method; they are no longer held in the Ensembl enumeration.
* Update ``assembly_version``, ``assembly``, ``annotation_version``, and ``annotation``, or only the latter two tables if performing
  an annotation-only upgrade.
* Update ``genomic_annotation`` and ``data_annotation``.

For an annotation-only upgrade, neither the assembly manifest nor the assembly data files (``chrom.sizes``, FASTA and
CHAIN files) change: the manifest records which Ensembl snapshot those files were obtained from, and they are not
re-downloaded. Only the annotation files and the annotation records change. A general liftover is not necessary, but data records need to be re-annotated.
Since the PK of ``genomic_annotation`` is ``gene_id``, before calling ``create_current_annotation``, ``data_annotation`` must be deleted, then
the old ``annotation_id`` from ``GenomicAnnotation`` must be deleted *e.g.*

.. code-block:: mysql

    delete from data_annotation where gene_id like 'ENSMUS%';
    delete from genomic_annotation where annotation_id = 2;

For a full upgrade, assemblies and data files need to be re-created. In addition to the above, all ``data`` records have to be re-added
(lifted over and re-annotated). Which annotations belong to which assembly is now a foreign key, so the records to re-create can be
identified from the database rather than inferred from the directory layout.


.. _data_model:

Database schema
---------------

One way to get the database schema is to

.. code-block:: bash

  # get a shell in the running container...
  podman exec -it docker_scimodom_db_dev_1 bash
  # ... and dump the schema
  mariadb-dump -u root -p --no-data scimodom > backup/schema.sql

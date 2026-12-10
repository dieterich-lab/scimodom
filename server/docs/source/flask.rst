.. _flask:

Flask CLI
=========

.. admonition:: For maintainers

  How to initialize or update the database and manage projects and data. Most commands ask for confirmation; use ``--yes`` to skip and ``--traceback`` to show the full traceback of an error.

.. _data_setup:

Initialization
--------------

Data import
^^^^^^^^^^^

The command ``flask setup upsert [FILE_NAME]...`` performs an ``INSERT... ON DUPLICATE KEY UPDATE`` using a list of files defined in ``SetupService``:

.. code-block:: python

    FILE_NAME_TO_DB_TABLE_MAP = {
        "rna_type.csv": RNAType,
        "modomics.csv": Modomics,
        "taxonomy.csv": Taxonomy,
        "ncbi_taxa.csv": Taxa,
        "method.csv": DetectionMethod,
    }

.. caution::

   The order is load-bearing: a table must come after the tables it references. Also note that for rows that are later
   intentionally modified, it's not a no-op, it's a revert, *e.g.* ``run_flask`` call ``flask setup upsert --yes`` on every
   container start, so any divergence between a seeded row and the database gets undone on the next restart. This is why
   assemblies and annotations are not seeded, see *Assembly and annotation* below.

These files provide seed data to populate the database, establishing a standard terminology for the application. They must exist and be located under ``IMPORT_PATH`` (development) or ``HOST_IMPORT_DIR`` (production). By default, this path is located under *server/import*, and can be specified in the environment file. The import format is *CSV*, and the header must match the column names (including *id*) from each of the corresponding database table.

For example, *ncbi_taxa.csv* with column names taken from the corresponding declarative model *Taxa*

.. code-block:: bash

    id,name,short_name,taxonomy_id
    9606,Homo sapiens,H. sapiens,8128e900
    10090,Mus musculus,M. musculus,8128e900

Other files in that directory are ignored, *e.g.* *assembly.csv*, *annotation_release.csv*, and *annotation.csv*, which seeded
assemblies and annotations formerly; they can be removed.

The models are defined in `scimodom.database.models <https://github.com/dieterich-lab/scimodom/blob/master/server/src/scimodom/database/models.py>`_.

.. important::

   The command is idempotent, and must be run after the database schema was created or upgraded, and whenever the files change. The app does not do this on startup: this is done in the production container before the server is started, and must be called before starting the development server.


Assembly and annotation
^^^^^^^^^^^^^^^^^^^^^^^

Assemblies and annotations are recorded in the database, and their data files are created, with

.. code-block:: bash

    flask assembly add [OPTIONS] --release RELEASE --archive ARCHIVE TAXA_ID


.. code-block:: bash

    flask annotation add [OPTIONS] --source [ensembl|gtrnadb] --release RELEASE --archive ARCHIVE TAXA_ID

For example, to set up a new organism, human, on an empty database

.. code-block:: bash

    flask assembly add --release 110 --archive jul2023 --alt-name hg38 9606
    flask annotation add --source ensembl --release 110 --archive jul2023 9606

where ``TAXA_ID=9606`` matches the value from *Taxa*, as initially specified in *ncbi_taxa.csv*.

* If the taxon has no current assembly, ``flask assembly add`` records the assembly the release is built on, as reported by
  Ensembl, and makes it current (``current_assembly``); ``--alt-name`` (*e.g.* hg38) is only used then. Otherwise it sets up the
  current assembly; files that exist must have been installed from the same release and archive. In both cases, it then
  downloads the chain files of the other assemblies of the taxon.
* If the taxon has no current annotation of that source, ``flask annotation add`` records the release (``annotation_release``)
  and an annotation on the current assembly, and makes it current (``current_annotation``): the current assembly must be
  installed (``flask assembly add``), the archive must serve the release, and the release must be built on the current assembly. Otherwise it sets up the current annotation, which must be of that
  release and archive.

Exactly one assembly of a taxon, and one annotation per source, is current; there is no way to provision others. If the
set-up of a new assembly or annotation fails, the records created for it are removed, so that the command can be run again,
*e.g.* with another release. Files that exist, but are incomplete, are never removed: remove them, and run the command again.
Changing the current assembly or annotation of a taxon is an upgrade.

An annotation references the assembly it is in the coordinate system of, not a taxa: the taxa is reached through the assembly.
The *archive* of a release records where the provider serves it; Ensembl publishes the mapping of a release onto its archive
as an HTML list only, so it cannot be derived. It may be empty for a provider that serves no per-release archive.

Data is written to ``DATA_PATH`` (development) or ``HOST_DATA_DIR`` (production).

Nothing is inferred from the code: which snapshot to install is stated once, when it is installed. The release is validated
against the archive before anything is downloaded, and both are recorded in the assembly manifest (``manifest.json``),
together with the assembly information reported by the REST API. Everything that needs to know which snapshot is installed
reads it from there, so it stays true after an upgrade changes what is current.

.. note::

    ``manifest.json`` supersedes ``info.json`` and ``release.json``. For an installation created before it existed, write it
    from the files already on the system with

    .. code-block:: bash

        flask assembly migrate-manifest [OPTIONS] TAXA_ID

    Nothing is downloaded and the current assembly is not touched. The release and archive are recorded as given, so they must
    match the files actually installed. The legacy files are left in place and can be removed once the application has been
    verified against the manifest.


Upgrade
^^^^^^^

An upgrade moves the taxa of an annotation source to a new release, and some of them to a new assembly, while the site stays
up. Its steps are recorded in the database (``upgrade``), one upgrade at a time; from its creation until it is switched or
aborted, writes are frozen. One upgrade at a time is checked when an upgrade is created, not locked: two administrators must
not run upgrades at the same time on the same database. The state of an upgrade is the last step it completed:

* ``planned``: created; staging writes only to the staging tables (``upgrade_*``), new directories, and new rows nothing points
  to yet. Each dataset is staged in its own transaction; a failed dataset is recorded, and staging moves on.
* ``staged``: every dataset is staged.
* ``validated``: the staged rows were validated against live.
* ``switched``: live was switched in one transaction; writes are no longer frozen.
* ``completed``: the upgrade was cleaned up after the switch (*e.g.* the gene cache moved into place, the staging tables
  emptied). A failed cleanup can be resumed until the upgrade is completed.
* ``aborted``: before the switch, what the upgrade created that nothing points to was deleted, and the staging tables were emptied; live was never
  involved. Files are left in place.

A step that fails leaves the state unchanged, and records an error code; its details are logged to ``upgrade.log`` in the
report directory, ``DATA_PATH/upgrade/<id>/``, which also holds ``plan.json`` and ``per_dataset.tsv``.

.. code-block:: bash

    flask upgrade list
    flask upgrade status [UPGRADE_ID]
    flask upgrade abort [OPTIONS] UPGRADE_ID

``flask upgrade status`` shows the state of an upgrade (by default, the one in progress), its datasets, the error, and what to
do next. An upgrade can be aborted at any time before the switch. No other upgrade can start until it is completed or aborted.

While writes are frozen (``planned``, ``staged``, ``validated``), the commands and requests that change data are refused:
``dataset add`` and ``dataset batch`` (not with ``--dry-run``), ``project add``, ``project delete``, ``assembly add``,
``annotation add``, and dataset upload (the API returns 503 with ``Retry-After``). A write that started just before the
upgrade was created is caught by its validation.


.. _project_data_setup:

Project and data management
---------------------------

Projects-related sub-commands are called using the ``project`` command.

To add a project

.. code-block:: bash

    flask project add [OPTIONS] REQUEST_UUID

To add a user to the project use the option ``--add-user``. The email address given in the template associated with the ``REQUEST_UUID`` must match a valid user. The metadata entries of the template define the project selections, *i.e.* the combinations of modification, organism, and technology for which datasets can be added to this project. A dataset (``dataset add``, ``dataset batch``, or upload via the web interface) is rejected if its combination is not a selection of its project.

.. note::
  The corresponding selection, which makes the data available for search, is automatically created when the first dataset is added, and removed with the last dataset. The table ``project_selection`` has no foreign key to ``selection``, so the two keep their separate life cycles.

To add a selection to an existing project

.. code-block:: bash

    flask project add-selection [OPTIONS] --rna-type TEXT --modification TEXT --taxid INTEGER --cto TEXT --method TEXT --technology TEXT SMID

After project creation, a dataset can be added with

.. code-block:: bash

    flask dataset add [OPTIONS] --assembly-id INTEGER --rna-type TEXT --modification-ids INTEGER --organism-id INTEGER --technology-id INTEGER SMID TITLE FILENAME

Dataset upload is normally done via POST request upon login to the running application, accessible through *User menu* > *Data* > *Dataset upload*.

These steps, *i.e.* project creation and dataset upload, can be done all at once with

.. code-block:: bash

    flask dataset batch [OPTIONS] REQUEST_UUID INPUT_DIRECTORY

The ``note`` from the standard project metadata template must contain the dataset file name and title as follows: ``file=filename.bedrmod, title=title``. All bedRMod files must be under ``INPUT_DIRECTORY``. The RNA type of a dataset is taken from the template, and must be the same for all its modifications. The request and all files are validated first (use ``--dry-run`` to only validate), and nothing is written if there is a problem. Datasets are then imported one by one: a dataset that fails is skipped, the command exits with an error, and the dataset can be added afterwards with ``flask dataset add``.

To facilitate batch upload, project templates can be created from a tabulated list of datasets with

.. code-block:: bash

    flask project create-template [OPTIONS] --title TEXT --summary TEXT --surname TEXT --forename TEXT --institution TEXT --email TEXT DATASET_CSV

For a detailed description of DATASET_CSV format, use the ``--help`` flag, *e.g.* ``flask project create-template --help``.

Permissions can be updated with

.. code-block:: bash

    flask project add-user [OPTIONS] USERNAME SMID

If required, a project and all associated data can be removed with

.. code-block:: bash

    flask project delete [OPTIONS] SMID

Datasets are deleted one by one, and the project last. If the command fails part way, what was deleted stays deleted, and it can be run again to resume with the remaining datasets.

Cached data for the main page (the *index*: the data for the sunburst charts, and the aggregates, *i.e.* the number of records and sites per taxon and modification) is updated in the background after datasets or projects have been added or removed. To force an update, run

.. code-block:: bash

    flask cache update [OPTIONS]

or only ``flask cache update-sunburst`` or ``flask cache update-aggregates``. The cached files are stored in ``cache/index`` (``sunburst_search.json``, ``sunburst_browse.json``, ``modification_aggregates.json``) and are replaced atomically, so that requests are served from the previous version until the update is complete. Only one update of each kind runs at a time, an update requested while another is running is run once the running update has finished. This cache is never generated within a request (it can take longer than a request is allowed to run): until it has been generated for the first time (*e.g.* after an upgrade, as it replaces ``cache/sunburst``, which is no longer used and can be removed), the affected endpoints respond with *503* (*Service Unavailable*, with a *Retry-After* header), and request the update of this cache. The page has to be reloaded once the update is complete. To avoid this, run ``flask cache update`` after the upgrade.


Audit trail
^^^^^^^^^^^

Commands that add or remove datasets, projects and project selections (``dataset add``, ``dataset batch``, ``project add``, ``project add-user``, ``project add-selection``, ``project delete``) write two records to the logger ``scimodom.audit``: *started* (before any confirmation), and *finished* with the outcome (*success*, *aborted* if the confirmation was refused, *interrupted*, or *failed* with the error). A record contains the time (UTC), the OS user, the command and its arguments, *e.g.*

.. code-block:: text

    2026-11-04T06:09:04Z [AUDIT] event=project.delete phase=started user=app uid=1000 command="flask project delete" params={"smid": "12345678", "traceback": false, "yes": true}

Records are written to *stderr*. For a persistent trail, set ``AUDIT_LOG_FILE`` in the environment file to a file path: only audit records are written to this file (appended; opened when the first record is written, and reopened if the file is rotated). Other logging is not affected. If the file cannot be written, a warning is shown on *stderr*, and the command is not affected (the records are still written to *stderr*).

In the production container, ``AUDIT_LOG_FILE`` is ``/logs/audit.log``, and the directory is mounted from ``HOST_LOG_DIR``. The file is created at container startup, owned by the application user, and is also used by commands run with ``docker exec``.

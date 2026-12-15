.. _installation:

Installation
============

General setup
-------------

Consult the `Flask CLI - Initialization <https://dieterich-lab.github.io/scimodom/flask.html#initialization>`_ section of the documentation for additional details.

Data import
^^^^^^^^^^^

The command ``flask setup upsert`` uses files defined in ``SetupService`` to populate the database. These files **must** exist and be located under ``IMPORT_PATH`` (development) or ``HOST_IMPORT_DIR`` (production). By default, this path is located under *server/import*, and can be specified in the environment file.

Project and data management
^^^^^^^^^^^^^^^^^^^^^^^^^^^

When the application is up and running, assembly and annotation files must be added before any modification data can be uploaded to the database.
Modification data is organised into projects and datasets, and must be formatted according to the `bedRMod specifications <https://dieterich-lab.github.io/scimodom/bedrmod.html>`_. Consult the `Data management <https://dieterich-lab.github.io/scimodom/database.html#data-management>`_ section of the documentation for more details.

Dependencies
^^^^^^^^^^^^

Sci-ModoM depends on `Bedtools <https://bedtools.readthedocs.io/en/latest/>`_ v2.31.1. There is nothing to do for production. The version is specified in the `Dockerfile <https://github.com/dieterich-lab/scimodom/blob/master/docker/app_container/Dockerfile>`_. For development, it is recommended to use `pre-compiled binaries <https://bedtools.readthedocs.io/en/latest/content/installation.html#downloading-a-pre-compiled-binary>`_ with the correct version number. In Debian 13 (Trixie), bedtools is also available in the official repositories as version 2.31.1.

Production setup
----------------

The recommended way to run Sci-ModoM in production is to use Podman to create, manage, and deploy the application and the database containers, see `Container setup <https://dieterich-lab.github.io/scimodom/containers.html>`_ for details.

Production hints
^^^^^^^^^^^^^^^^

Worker was sent SIGKILL! Perhaps out of memory?
"""""""""""""""""""""""""""""""""""""""""""""""
This may be the underlying cause of a ``Failed to post dataset: HTTP status 500``, *cf.* :issue:`169`. Adjust default settings in the *.env* file, *e.g.*

.. code-block:: bash

    HTTP_WORKER_PROCESSES=16
    HTTP_WORKER_TIMEOUT=900

See `env_example <https://github.com/dieterich-lab/scimodom/blob/master/server/env_example>`_.

Development setup
-----------------

Database setup
^^^^^^^^^^^^^^

Set up a MariaDB database. One way to do this is to run a MariaDB container image, see `Container setup <https://dieterich-lab.github.io/scimodom/containers.html>`_, in particular the *General* and *Development setup* sections.

Server setup
^^^^^^^^^^^^

Create a Python3 virtual environment and activate it:

.. code-block:: bash

  python3 -m venv ~/.venv/scimodom
  source ~/.venv/scimodom/bin/activate

Get the source code and install:

.. code-block:: bash

  git clone https://github.com/dieterich-lab/scimodom.git
  cd scimodom/server
  pip install --upgrade pip setuptools
  pip --verbose install -e . --group dev 2>&1 | tee install.log
  # or uv pip install -e . --group dev

``--group dev`` installs tests by default, ``docs`` must be installed separately.

.. note::

  The package depends on `mysqlclient <https://pypi.org/project/mysqlclient/>`_. You may have to install MySQL development headers and libraries!

Set up your environment configuration in *server/.env*:


.. code-block:: bash

  DATABASE_URI=mysql+mysqldb://scimodom:PASSWORD@127.0.0.1:3307/scimodom
  SECRET_KEY=SECRET_KEY
  SESSION_COOKIE_SAMESITE=None
  SESSION_COOKIE_SECURE=True
  SMTP_SERVER=mail-server.my-site.org
  SMTP_FROM_ADDRESS=scimodom@my-site.org
  NOTIFICATION_ADDRESS=scimodom@my-site.org
  HTTP_PUBLIC_URL=http://localhost:5173/
  UPLOAD_PATH=/path/to/upload
  DATA_PATH=/path/to/data
  BEDTOOLS_TMP_PATH=/path/to/tmp
  # optional, audit trail of the CLI commands
  AUDIT_LOG_FILE=/path/to/audit.log

where ``PASSWORD`` is the password for the scimodom user for the MariaDB database in *docker/secrets/mariadb-scimodom*, ``3307`` is the ``MARIADB_DEV_PORT`` (we recommend to use a non-standard port *e.g.* 3307 to avoid clashes with a local MariaDB/MySQL installation), and ``SECRET_KEY`` is the key found in *docker/secrets/flask-secret*, see `Container setup <https://dieterich-lab.github.io/scimodom/containers.html>`_ for details. You need to adjust the paths, and make sure they are valid and exist.

.. hint::

  If the host name *localhost* is used in the ``DATABASE_URI``, the database driver will assume that the database is contacted using a named
  socket. That will not work if a container is used!

You can also create a *server/.flaskenv* file with Flask-only variables:

.. code-block:: bash

  FLASK_APP=src/scimodom/app
  FLASK_DEBUG=True

Running the application
"""""""""""""""""""""""

Start the database container under the *docker* directory, see `Container setup - Development setup <https://dieterich-lab.github.io/scimodom/containers.html#development-setup>`_.
Under the *server* directory, initialize the database schema:

.. code-block:: bash

  alembic upgrade head
  flask setup upsert

and start the API backend:

.. code-block:: bash

  flask run

Most Python IDEs can run this process in the integrated debugger. You are now ready to add assemblies, annotations, projects, and data (see
General setup above).

Email functionality, local login and registration
"""""""""""""""""""""""""""""""""""""""""""""""""

To register in development mode, use the *Sign up* button. This requires a functional email server. You first need build the frontend (see Client setup below). Once you receive a link via email, click on this link, but change the frontend server address to that of the Flask development server URL, *e.g.* change *http://localhost:5173/* to *http://localhost:5000*. This is only necessary if you run the database using a container and connect it with the local Flask application.

Note that email functionality may be limited, as your mail server must be willing to relay emails for your ``SMTP_FROM_ADDRESS``, *e.g.* Google or Gmail addresses will most likely not work. This may be problematic if you wish to register, as registration is done via a link sent by email. One way to avoid this problem is to patch the database. Open a python console under your environment and do the following

.. code-block:: python

  from werkzeug.security import generate_password_hash
  generate_password_hash("mypassword", method="pbkdf2")
  # this will return e.g. 'pbkdf2:sha256:600000$vpYjirPAT8xBuPHo$1001474730f96085cdafbf0f159d12e20ec36342b4faddbf226d637c695ee642'

Then go to the database, see *e.g.* `Container setup - Manual database connection <https://dieterich-lab.github.io/scimodom/containers.html#manual-database-connection>`_ and do the following:

.. code-block:: mysql

  INSERT INTO user (email, state, password_hash) VALUES ('test@uni-heidelberg', 'active', 'pbkdf2:sha256:600000$vpYjirPAT8xBuPHo$1001474730f96085cdafbf0f159d12e20ec36342b4faddbf226d637c695ee642');


A new user is now registered, and you can login using whatever email address you used *e.g.* *"test@uni-heidelberg"* with the chosen password *e.g.* *"mypassword"*.

Client setup
^^^^^^^^^^^^

The first time, you need to install the local packages that the project needs, go to the *client* directory and execute:

.. code-block:: bash

  npm install

This creates a *node_modules* folder. Now set up your environment configuration in *client/.env*:

.. code-block:: bash

  VITE_API_BASE_URL=http://127.0.0.1:5000/api/v0/

See also `API URL and version <https://dieterich-lab.github.io/scimodom/installation.html#api-url-and-version>`_.

You are now ready to bring up the frontend

.. code-block:: bash

  npm run dev

The application is now available at *http://localhost:5173/*, and any change you make *e.g.* to the HTML code will be reflected in the page you see in your browser.

To test the bundled frontend, run:

.. code-block:: bash

  npm run build


This will populate the folder *dist* with the bundled static HTML/JavaScript code as it should be deployed in production.
The server can now also serve this code. The complete application is now also available under the Flask development server URL *e.g.* at *http://127.0.0.1:5000*.

Development hints
^^^^^^^^^^^^^^^^^

Pre-commit and static type checker
""""""""""""""""""""""""""""""""""

Under the *server* directory:

.. code-block:: bash

  # the first time, you might have to
  pre-commit install
  # the first time pre-commit runs on a file it will automatically download, install, and run the hook
  # runs on all file at commit or run manually
  pre-commit run --all-files
  # to run individual hooks use pre-commit run <hook_id>

  # run static type checker
  mypy -p scimodom

Tests
"""""

**OpenAPI specs**

The OpenAPI specs are hand-written fragments in *server/docs/source/openapi*. ``docs/source/include_swagger_api_spec.py`` merges them into the git-ignored *_include/*, and ``openapi-spec-validator`` checks them. Sphinx renders the same files for the docs, and every later step reads them.

.. code-block:: bash

  cd server/docs && make html
  openapi-spec-validator source/openapi/_include/*.yaml

**Server (Python) tests**

The tests are grouped by structural hierarchy and functional type, with the exception of API and CLI tests. The API tests include *contract tests* (*_schema.py*): ``openapi-core`` validates each 2XX response against the merged specs.

To execute the tests, run under the *server* directory:

.. code-block:: bash

  pytest tests

The backend contract tests fail if the merged specs look older than the fragments (an mtime check that can false-alarm; re-generate the docs if this ever happens). To run the deselected test that validates assembly creation, use the ``-m network`` flag. This test takes several minutes to complete as it relies on successful download from Ensembl.

Tests using the ``DialectSession`` fixture (*tests/integration/services/conftest.py*) run on SQLite, and also on MariaDB with the ``-m mariadb`` flag; the migration tests (*tests/integration/migrations*) run on MariaDB only. Both need an empty database in ``SCIMODOM_TEST_MARIADB_URI`` (a database with tables is refused, never touched). They are deselected by default. The simplest is a throwaway container, separate from the development database, kept in memory only, and removed when stopped:

.. code-block:: bash

  docker run --rm -d --name scimodom-test-db \
    -p 127.0.0.1:3308:3306 --tmpfs /var/lib/mysql \
    -e MARIADB_RANDOM_ROOT_PASSWORD=1 \
    -e MARIADB_DATABASE=test -e MARIADB_USER=test -e MARIADB_PASSWORD=test \
    docker.io/mariadb:11.2
  # wait until this succeeds
  docker exec scimodom-test-db healthcheck.sh --connect --innodb_initialized
  SCIMODOM_TEST_MARIADB_URI='mysql+mysqldb://test:test@127.0.0.1:3308/test' \
    pytest -m mariadb tests/integration
  docker stop scimodom-test-db

The password is not a secret: the user exists only in this container, reachable from the local host only.

**Client tests**

``npm run test:unit`` cover the services and utils; ``npm run test:openapi`` generates TypeScript types from the merged specs with ``openapi-typescript`` into git-ignored *tests/api/.schemas*. The *contract.test-d.ts* file is then type-checked against the hand-written interfaces (vitest does not run *.test-d.ts files*, so CI must run type-check). The frontend generation fails if *_include* is missing (re-generate the docs if this ever happens).

**Know limitations**

* **Specs and routes** The specs are written by hand. Any change in the API source code needs to be reflected straightaway in the specs. Only endpoints with a test are checked. An undocumented new route isn't flagged, and neither is a documented operation without a test.
* **Contract test depth** Mostly success responses; request bodies are not checked against the specs. Empty arrays pass any array schema, so each test needs a non-empty assertion. These are complemented by extended API tests.
* **Frontend checks** They compare types only. Axios does not validate responses at runtime. Where the client is narrower than the spec, a looser ``toExtend`` is used.
* **Error format** Flask-JWT's 401 and 422 bodies ``{"msg": ...}`` are outside the Error schema.
* **Test isolation** `@cached` service providers are patched at their call sites. A new unpatched provider call would silently reuse a stale service.

Test automation
"""""""""""""""

The `Jenkinsfile <https://github.com/dieterich-lab/scimodom/blob/master/Jenkinsfile>`_ is self-explanatory.

Documentation
"""""""""""""

.. code-block:: bash

  # install docs dependencies
  pip --verbose install -e . --group docs
  # or uv pip install -e . --group docs
  cd server/docs && make html
  # serve the docs
  python3 -m http.server 8000

Open ``http://localhost:8000/build/html/`` (or whichever page) in your local browser.

The Swagger docs OpenAPI follow the blueprint structure, except for project, which is further divided into browse and project request per se, to align with the GUI and make the structure visually easier for the user.

Build info
""""""""""

To generate a mock build info locally for ``/api/v1/info``

.. code-block:: bash

   python server/scripts/include_build_info.py --tag "tag" --commit "commit" --commit-date "today"

See `build.sh <https://github.com/dieterich-lab/scimodom/blob/master/docker/app_container/build.sh>`_ and `Dockerfile <https://github.com/dieterich-lab/scimodom/blob/master/docker/app_container/Dockerfile>`_ in production.

Database schema updates
"""""""""""""""""""""""

The database schema is tracked using Alembic. Changes to the database must be coded at two locations:

- The model must be updated in *server/src/scimodom/database/models.py*
- An Alembic migration script under *server/migrations/versions*

Any change to the schema is generally tracked with:

.. code-block:: bash

  alembic revision [--autogenerate] -m "message"
  alembic upgrade head

CORS and debug mode
"""""""""""""""""""

In development mode, the Flask app uses CORS to process backend calls (usually port 5000) from the
Vite dev server (usually port 5173). Unhandled exceptions will be interrupted in the
backend *before* the CORS header is attached to the response. This will never
matter in production. To reproduce and test such cases correctly the DEBUG mode of
Flask must be **disabled**, *e.g.* by updating *server/.flaskenv* with:

.. code-block:: bash

  FLASK_DEBUG=False

API URL and version
"""""""""""""""""""

The client uses the API VERSION defined in *client/.env* in development mode. The value
of ``VITE_API_BASE_URL`` must match that of the Flask development server URL. This does
not matter in production.

The API version is defined in *client/src/services/API.ts* and */server/src/scimodom/services/url.py*.
The value of ``API_VERSION`` must **always** match, *cf.* ``Check API version`` in `Jenkinsfile <https://github.com/dieterich-lab/scimodom/blob/master/Jenkinsfile>`_.

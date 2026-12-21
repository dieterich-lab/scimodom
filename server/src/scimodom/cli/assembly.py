"""Provide a CLI for assembly provisioning."""

import click
from flask import Blueprint
from sqlalchemy.exc import NoResultFound

from scimodom.cli.helpers import (
    audited,
    DOCS_URL,
    CliResponseException,
    confirm,
    register_cli_errors,
)
from scimodom.services.administration.assembly.provision import (
    AssemblyProvisioningError,
    get_assembly_provisioning_service,
)
from scimodom.services.annotation import get_annotation_service
from scimodom.services.assembly import get_assembly_service

assembly_cli = Blueprint("assembly", __name__)

EPILOG = f"Consult {DOCS_URL}#assembly-and-annotation"


@assembly_cli.cli.command(
    "add",
    epilog=EPILOG,
)
@register_cli_errors
@click.option(
    "--yes",
    is_flag=True,
    help="Confirm the action without prompting",
)
@click.option("--traceback", is_flag=True, help="Show traceback")
@click.option(
    "--release",
    type=click.INT,
    required=True,
    help="Ensembl release",
)
@click.option(
    "--archive",
    type=click.STRING,
    required=True,
    help="Ensembl archive",
)
@click.option(
    "--alt-name",
    type=click.STRING,
    required=False,
    help="Alternative assembly name, e.g. hg38",
)
@click.argument(
    "taxa-id",
    type=click.INT,
    help="Must reference a valid NCBI taxon",
)
def add_assembly(
    yes: bool,
    traceback: bool,
    release: int,
    archive: str,
    alt_name: str | None,
    taxa_id: int,
):
    """Provision an assembly.

    Set up the assembly of the Ensembl RELEASE for TAXA_ID: prepare
    the reference sequences and chromosomes, then download the chain
    files from the other assemblies Ensembl maps onto it (if served).

    The snapshot to install from Ensembl is determined by
    RELEASE and ARCHIVE. The release is validated against
    the archive, and is recorded in the assembly manifest.
    No assembly is "current": add an annotation to it to accept
    records, cf. `flask annotation add`.
    """
    provisioning_service = get_assembly_provisioning_service()

    try:
        plan = provisioning_service.plan(
            taxa_id,
            release=release,
            archive=archive,
            alt_name=alt_name,
        )
    except NoResultFound as exc:
        raise CliResponseException(f"No such taxon '{taxa_id}'") from exc

    click.secho(
        f"Provisioning assembly '{plan.assembly_name}' for taxon "
        f"'{plan.taxa_id}' from Ensembl release {plan.release} ({plan.archive}). "
        "Files already in place are kept; downloading the others will take "
        "a few minutes...",
        fg="yellow",
    )
    confirm("Continue?", skip=yes)

    try:
        result = provisioning_service.execute(plan)
    except AssemblyProvisioningError as exc:
        raise CliResponseException(str(exc)) from exc

    click.secho(
        f"   ... done with assembly '{result.assembly_name}'.",
        fg="green",
    )
    for name in result.added:
        click.secho(f"   ... done with chain from {name}.", fg="green")
    for name in result.missing:
        click.secho(f"   ... no chain from {name} (not served).", fg="yellow")
    if result.failed:
        for name, exc in result.failed.items():
            click.secho(f"Failed to provision chain from {name}. {exc}", fg="red")
        raise CliResponseException(
            f"Provisioning failed for {len(result.failed)} chain(s). "
            "Run the command again to retry."
        )
    click.secho("   ... done.", fg="green")
    click.secho(
        f"Records can be added to '{result.assembly_name}' once it has a current "
        "annotation for their source, cf. `flask annotation add` and "
        "`flask assembly list`.",
        fg="yellow",
    )


@assembly_cli.cli.command(
    "list",
    epilog=EPILOG,
)
@register_cli_errors
@click.option("--traceback", is_flag=True, help="Show traceback")
@click.argument(
    "taxa-id",
    type=click.INT,
    required=False,
)
def list_assemblies(traceback: bool, taxa_id: int | None):
    """List assemblies.

    For each assembly (of TAXA_ID, if given): the release its files
    come from, and its current annotations, by source. Records can be
    added to an assembly once it has a current annotation for their
    source: an assembly without any is not offered for new projects
    (GET /catalogs/annotations lists current annotations only).
    """
    assemblies = get_assembly_service().get_assemblies(taxa_id)
    if not assemblies:
        click.secho("No assemblies.", fg="yellow")
        return
    current: dict[int, list[str]] = {}
    for annotation in get_annotation_service().get_annotations(taxa_id):
        current.setdefault(annotation["assembly_id"], []).append(
            f"{annotation['source']} {annotation['release']}"
        )
    for assembly in assemblies:
        name = assembly["name"]
        if assembly["alt_name"]:
            name = f"{name} ({assembly['alt_name']})"
        source = assembly["source"]
        files = (
            f"{source['provider']} {source['release']} ({source['archive']})"
            if source
            else "not recorded"
        )
        annotations = current.get(assembly["id"], [])
        listed = (
            ", ".join(annotations)
            if annotations
            else "none (not offered for new projects)"
        )
        click.secho(
            f"{name}, taxon {assembly['taxa_id']}: files {files}; "
            f"current annotations: {listed}",
            fg="green" if source and annotations else "yellow",
        )


@assembly_cli.cli.command(
    "migrate-manifest",
    epilog=EPILOG,
)
@register_cli_errors
@audited("assembly.migrate-manifest")
@click.option(
    "--yes",
    is_flag=True,
    help="Confirm the action without prompting",
)
@click.option("--traceback", is_flag=True, help="Show traceback")
@click.option(
    "--release",
    type=click.INT,
    required=True,
    help="Ensembl release",
)
@click.option(
    "--archive",
    type=click.STRING,
    required=True,
    help="Ensembl archive",
)
@click.option(
    "--assembly",
    "assembly_name",
    type=click.STRING,
    required=True,
    help="Assembly name, e.g. GRCh38",
)
@click.argument(
    "taxa-id",
    type=click.INT,
    help="Must reference a valid NCBI taxon",
)
def migrate_manifest(
    yes: bool,
    traceback: bool,
    release: int,
    archive: str,
    assembly_name: str,
    taxa_id: int,
):
    """Write the assembly manifest of an existing installation.

    For assemblies created before the manifest superseded 'info.json'
    and 'release.json'. Nothing is downloaded: the manifest is written
    from the files already on the system. The legacy files are left
    in place.
    """
    assembly_service = get_assembly_service()
    try:
        assembly = assembly_service.get_by_name(assembly_name)
    except NoResultFound:
        assembly = None
    if assembly is None or assembly.taxa_id != taxa_id:
        raise CliResponseException(
            f"No assembly '{assembly_name}' for taxon '{taxa_id}'"
        )

    click.secho(
        f"Writing the manifest of '{assembly_name}' (taxon '{taxa_id}'), recording "
        f"Ensembl release {release} ({archive}) as the source of the existing "
        "reference files...",
        fg="yellow",
    )
    click.secho(
        "Check that these match the files actually installed: they are "
        "recorded as fact and are not verified against Ensembl.",
        fg="yellow",
    )
    confirm("Continue?", skip=yes)

    try:
        path = assembly_service.migrate_manifest(assembly, release, archive)
    except FileNotFoundError as exc:
        raise CliResponseException(
            f"No legacy assembly files for '{assembly_name}'. {exc}"
        ) from exc
    except FileExistsError as exc:
        raise CliResponseException(
            f"A manifest already exists for '{assembly_name}'. {exc}"
        ) from exc

    click.secho(f"   ... done. Wrote '{path}'.", fg="green")

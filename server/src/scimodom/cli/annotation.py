"""Provide a CLI for annotation provisioning."""

import click
from flask import Blueprint

from scimodom.cli.helpers import (
    DOCS_URL,
    CliResponseException,
    confirm,
    register_cli_errors,
)
from scimodom.services.administration.annotation.provision import (
    AnnotationProvisioningError,
    get_annotation_provisioning_service,
)
from scimodom.utils.specs.enums import AnnotationSource

annotation_cli = Blueprint("annotation", __name__)

EPILOG = f"Consult {DOCS_URL}#assembly-and-annotation"


@annotation_cli.cli.command(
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
@click.argument(
    "taxa-id",
    type=click.INT,
    help="Must reference a valid NCBI taxon",
)
@click.option(
    "--source",
    required=True,
    type=click.Choice(["ensembl", "gtrnadb"], case_sensitive=False),
    help="Annotation source",
)
@click.option(
    "--release",
    type=click.STRING,
    required=True,
    help="Release of the source",
)
@click.option(
    "--archive",
    type=click.STRING,
    required=True,
    help="Archive of the source serving the release",
)
def add_annotation(
    yes: bool,
    traceback: bool,
    taxa_id: int,
    source: str,
    release: str,
    archive: str,
):
    """Provision annotations.

    Set up the current annotation of SOURCE for TAXA_ID, on the
    current assembly. The snapshot is determined by RELEASE and
    ARCHIVE; for a current annotation, they must be those it was
    set up from. If TAXA_ID has no current annotation of SOURCE yet,
    the release is validated against the archive and the current
    assembly, and it is recorded first.
    """
    provisioning_service = get_annotation_provisioning_service()

    try:
        plan = provisioning_service.plan(
            AnnotationSource(source), taxa_id, release, archive
        )
    except AnnotationProvisioningError as exc:
        raise CliResponseException(str(exc)) from exc

    if plan.is_new:
        click.secho(
            f"Taxon '{plan.taxa_id}' has no current {source} annotation: "
            f"release {plan.release} will be recorded as current.",
            fg="yellow",
        )
    click.secho(
        f"Provisioning {source} annotation release {plan.release} "
        f"({plan.archive}) for '{plan.assembly_name}' (taxon {plan.taxa_id})...",
        fg="yellow",
    )
    confirm("Continue?", skip=yes)

    try:
        provisioning_service.execute(plan)
    except AnnotationProvisioningError as exc:
        raise CliResponseException(str(exc)) from exc
    click.secho("   ... done.", fg="green")

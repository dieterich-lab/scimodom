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
    "--assembly",
    "assembly_name",
    required=True,
    type=click.STRING,
    help="Assembly name, e.g. GRCh38",
)
@click.option(
    "--source",
    required=True,
    type=click.Choice(["ensembl", "gtrnadb"], case_sensitive=False),
    help="Annotation source",
)
@click.option(
    "--release",
    required=True,
    type=click.STRING,
    help="Annotation release, e.g. 116",
)
@click.option(
    "--archive",
    required=True,
    type=click.STRING,
    help="Archive the release is served from",
)
def add_annotation(
    yes: bool,
    traceback: bool,
    taxa_id: int,
    assembly_name: str,
    source: str,
    release: str,
    archive: str,
):
    """Add annotation.

    Set up the annotation RELEASE of SOURCE on ASSEMBLY, for TAXA_ID,
    and make it current. The assembly must have been added before, cf.
    `flask assembly add`, and must have no current annotation of this
    source: replacing one is an upgrade.
    """
    provisioning_service = get_annotation_provisioning_service()
    try:
        plan = provisioning_service.plan(
            AnnotationSource(source), taxa_id, assembly_name, release, archive
        )
    except AnnotationProvisioningError as exc:
        raise CliResponseException(str(exc)) from exc

    click.secho(
        f"Provisioning {plan.source.value} annotation release {plan.release} "
        f"({plan.archive}) for '{plan.assembly_name}' (taxon {plan.taxa_id}). "
        "This will take a few minutes to download data...",
        fg="yellow",
    )
    confirm("Continue?", skip=yes)

    try:
        result = provisioning_service.execute(plan)
    except AnnotationProvisioningError as exc:
        raise CliResponseException(str(exc)) from exc
    click.secho(
        f"   ... done: release {result.release} is the current "
        f"{result.source.value} annotation of '{result.assembly_name}'.",
        fg="green",
    )

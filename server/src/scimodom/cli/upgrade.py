"""Provide a CLI for assembly and annotation upgrades (#157)."""

import click
from flask import Blueprint

from scimodom.cli.helpers import (
    audited,
    DOCS_URL,
    CliResponseException,
    confirm,
    register_cli_errors,
)
from scimodom.services.administration.upgrade import (
    UpgradeError,
    UpgradeNotFoundError,
    UpgradeStatus,
    get_upgrade_orchestrator,
)

upgrade_cli = Blueprint("upgrade", __name__)

EPILOG = f"Consult {DOCS_URL}#upgrade"


@upgrade_cli.cli.command("list", epilog=EPILOG)
def list_upgrades():
    """List upgrades, the latest first."""
    orchestrator = get_upgrade_orchestrator()
    upgrades = orchestrator.get_upgrades()
    if not upgrades:
        click.echo("No upgrades.")
    for upgrade in upgrades:
        error = "" if upgrade.error_code is None else f" ({upgrade.error_code})"
        click.echo(
            f"{upgrade.id}\t{upgrade.source} {upgrade.release}\t"
            f"{upgrade.state}{error}\t{upgrade.updated_at:%Y-%m-%d %H:%M}"
        )


@upgrade_cli.cli.command("status", epilog=EPILOG)
@register_cli_errors
@click.option("--traceback", is_flag=True, help="Show traceback")
@click.argument("upgrade-id", type=click.INT, required=False)
def show_status(traceback: bool, upgrade_id: int | None):
    """Show the state of an upgrade, and what to do next.

    Without UPGRADE_ID, the upgrade in progress.
    """
    orchestrator = get_upgrade_orchestrator()
    if upgrade_id is None:
        upgrade = orchestrator.get_in_progress()
        if upgrade is None:
            click.echo("No upgrade in progress.")
            return
        upgrade_id = upgrade.id
    try:
        status = orchestrator.get_status(upgrade_id)
    except UpgradeNotFoundError as exc:
        raise CliResponseException(str(exc)) from exc
    _echo_status(status)


@upgrade_cli.cli.command("abort", epilog=EPILOG)
@register_cli_errors
@audited("upgrade.abort")
@click.option(
    "--yes",
    is_flag=True,
    help="Confirm the action without prompting",
)
@click.option("--traceback", is_flag=True, help="Show traceback")
@click.argument("upgrade-id", type=click.INT)
def abort_upgrade(yes: bool, traceback: bool, upgrade_id: int):
    """Abort an upgrade, at any time before the switch.

    What UPGRADE_ID created that nothing points to is deleted, and its
    staging tables are emptied; live data is never involved. Files are
    left in place, and the reports are kept.
    """
    orchestrator = get_upgrade_orchestrator()
    try:
        status = orchestrator.get_status(upgrade_id)
    except UpgradeNotFoundError as exc:
        raise CliResponseException(str(exc)) from exc
    _echo_status(status)
    confirm(f"Abort upgrade {upgrade_id}?", skip=yes)
    try:
        orchestrator.abort(upgrade_id)
    except UpgradeError as exc:
        raise CliResponseException(str(exc)) from exc
    click.secho(f"Upgrade {upgrade_id} aborted.", fg="green")


def _echo_status(status: UpgradeStatus) -> None:
    click.echo(
        f"Upgrade {status.upgrade_id}: {status.source} release {status.release}"
        f" ({status.archive})"
    )
    click.echo(f"State: {status.state.value}")
    if status.next_step is not None:
        click.echo(f"Next step: {status.next_step.value}")
    if status.datasets:
        counts = ", ".join(
            f"{state.value} {count}"
            for state, count in sorted(
                status.datasets.items(), key=lambda item: item[0].value
            )
        )
        click.echo(f"Datasets: {counts}")
    click.echo(f"Reports: {status.report_dir}")
    if status.error_code is not None:
        click.secho(f"Error ({status.error_code.value}): {status.message}", fg="red")
        click.echo(f"Details: {status.report_dir}/upgrade.log")
        if status.action is not None:
            click.secho(status.action, fg="yellow")

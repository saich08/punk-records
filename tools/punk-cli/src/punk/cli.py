"""Click entry point for punk."""

# third-party
import click

# internal
from punk import setup
from punk.core import config as app_config


@click.group(
    invoke_without_command=True,
    help="The punk command-line interface.",
)
@click.version_option(package_name="punk-records", prog_name="punk")
@click.pass_context
def main(ctx: click.Context) -> None:
    """Run the CLI, initializing defaults only for ordinary startup.

    Args:
        ctx: Click context identifying the requested subcommand.
    """

    # let configuration and setup commands control their own initialization.
    if ctx.invoked_subcommand not in ("config", "init"):
        path, created = app_config.init_config()
        if created:
            click.echo(f"Created config at {path}")

    # bare startup must initialize defaults before showing help.
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


@main.command(
    "init",
    help="Set up the runtime, models, and harness from configuration.",
)
def initialize() -> None:
    """Set up everything requested by the saved configuration."""

    # validate saved settings before invoking any external setup tools.
    config = app_config.load_config()

    # run external setup only after the saved configuration has been validated.
    click.echo(f"Using configuration at {app_config.get_config_path()}")
    setup.setup(config)


@main.group()
def config() -> None:
    """Manage application configuration."""


@config.command(help="Create configuration, or replace it with --force.")
@click.option(
    "--runtime",
    type=click.Choice(app_config.RUNTIMES),
    default="ollama",
    show_default=True,
    help="Runtime that downloads and serves models.",
)
@click.option(
    "--harness",
    type=click.Choice((*app_config.HARNESSES, "none")),
    default="pi",
    show_default=True,
    help="Coding agent to install and connect to the runtime.",
)
@click.option(
    "--model",
    "models",
    multiple=True,
    help=("Model to use. Repeat to configure multiple models. "
          "llama.cpp needs owner/repository:quantization. "
          "Defaults to a small model for the chosen runtime."),
)
@click.option(
    "--force",
    is_flag=True,
    help="Replace existing config with the supplied options and defaults.",
)
def init(
    runtime: str,
    harness: str,
    models: tuple[str, ...],
    force: bool,
) -> None:
    """Create configuration, or replace it with --force.

    Args:
        runtime: Model runtime to record in configuration.
        harness: Coding agent to record, or "none" to skip it.
        models: Model names to download during setup.
        force: Whether to replace the entire existing configuration.

    Raises:
        click.UsageError: A model name is blank or invalid for the runtime.
    """

    # reject blank names before any configuration file is written.
    if any(not model.strip() for model in models):
        raise click.UsageError("Model names must not be blank.")

    # catch model names that the selected runtime would reject during setup.
    error = app_config.model_name_error(runtime, models)
    if error is not None:
        raise click.UsageError(error)

    # forced initialization replaces all settings rather than merging them.
    path, written = app_config.init_config(
        runtime,
        models or None,
        harness=None if harness == "none" else harness,
        force=force,
    )

    # distinguish preserved settings from a successful configuration write.
    if written:
        action = "Wrote" if force else "Created"
        click.echo(f"{action} config at {path}")
    else:
        click.echo(f"Config already exists at {path}; left unchanged. "
                   "Use --force to replace it.")

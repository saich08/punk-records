"""Install and initialize the configured runtime and harness."""

# third-party
import click

# internal
from punk.harnesses import pi
from punk.runtimes import ollama
from punk.runtimes import llama_cpp
from punk.core import config as app_config


def setup(config: app_config.AppConfig) -> None:
    """Initialize the configured runtime, models, and harness.

    Args:
        config: Validated application settings.

    Raises:
        click.ClickException: Options are unsupported or a setup step fails.
    """

    # unsupported runtimes must fail before any executable discovery.
    if config.runtime not in app_config.RUNTIMES:
        raise click.ClickException(
            f"Unsupported runtime {config.runtime!r}. "
            f"Supported: {', '.join(app_config.RUNTIMES)}.")

    # unsupported harnesses must also fail before any side effects.
    if config.harness not in (None, *app_config.HARNESSES):
        raise click.ClickException(
            f"Unsupported harness {config.harness!r}. "
            f"Supported: {', '.join(app_config.HARNESSES)}.")

    # hand-edited model names may not suit the configured runtime.
    error = app_config.model_name_error(config.runtime, config.models)
    if error is not None:
        raise click.ClickException(error)

    # finish harness prompts and checks before the long model downloads.
    if config.harness == "pi":
        pi.check_files()
        pi.ensure_installed()

    # prepare the runtime and record how the harness can reach each model.
    contexts: dict[str, int] = {}
    if config.runtime == "ollama":
        ollama.setup(config.models)
        base_url = f"{ollama.ollama_url().rstrip('/')}/v1"
        if config.harness is not None:
            contexts = {
                model: ollama.ollama_context(model) for model in config.models
            }
    else:
        contexts = llama_cpp.setup(config.models)
        base_url = f"{llama_cpp.SERVER_URL}/v1"

    # connect the harness only after every model is known to load.
    if config.harness == "pi":
        pi.configure(base_url, contexts)

    # report completion only after all requested setup steps have succeeded.
    click.echo("Punk setup complete.")

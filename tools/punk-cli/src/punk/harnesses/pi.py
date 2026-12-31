"""Install the Pi coding agent and connect it to a model runtime."""

# builtin
import os
import sys
import json
import shutil
import pathlib

# third-party
import click

# internal
from punk.core import tools
from punk.core import config as app_config

# own a single provider entry so all other pi settings stay untouched.
PROVIDER = "punk"

# pi reserves 16k tokens for replies and keeps 20k when compacting history.
RECOMMENDED_CONTEXT = 32768


def agent_dir() -> pathlib.Path:
    """Return the directory that holds Pi's user-level configuration."""

    # pi reads this override before falling back to its default directory.
    override = os.environ.get("PI_CODING_AGENT_DIR")
    if override:
        return pathlib.Path(override).expanduser()

    return pathlib.Path.home() / ".pi" / "agent"


def find_pi() -> str | None:
    """Return the Pi executable from PATH or its installer's directories."""

    # the official installer cannot change the current shell's path.
    candidates = (
        "pi",
        str(agent_dir() / "bin" / "pi"),
        str(pathlib.Path.home() / ".local" / "bin" / "pi"),
    )

    return next(filter(None, map(shutil.which, candidates)), None)


def ensure_installed() -> str:
    """Install Pi if it is missing.

    Returns:
        The Pi executable's path.

    Raises:
        click.ClickException: Installation is unsupported or unsuccessful.
    """

    # never reinstall or upgrade an existing copy.
    executable = find_pi()
    if executable is not None:
        return executable

    # the shell installer supports only linux and macos.
    if sys.platform not in ("linux", "darwin"):
        raise click.ClickException(
            "Automatic Pi installation is supported only on Linux and macOS. "
            "Install Pi from https://pi.dev and rerun punk init.")

    # captured output keeps the installer from launching pi when it finishes.
    # its questions, such as installing node.js, still reach the terminal.
    tools.run_installer("https://pi.dev/install.sh", "Pi", capture_output=True)

    # declining an installer prompt also exits successfully.
    executable = find_pi()
    if executable is None:
        raise click.ClickException(
            "Pi was not installed. Install it from https://pi.dev, "
            "or set harness to null, and rerun punk init.")

    # explain how to run a copy that the shell cannot find by name.
    if shutil.which("pi") is None:
        click.echo(f"Pi is not on PATH; add {pathlib.Path(executable).parent}.")

    return executable


def read_object(path: pathlib.Path) -> dict[str, object]:
    """Read one of Pi's JSON files.

    Args:
        path: File to read.

    Returns:
        The file's content, or an empty object if it does not exist.

    Raises:
        click.ClickException: The file cannot be read as a JSON object.
    """

    # a missing file is normal before pi has been configured.
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise click.ClickException(
            f"Could not read Pi settings at {path}: {error}") from error

    # refuse to replace content that punk does not understand.
    if not isinstance(data, dict):
        raise click.ClickException(
            f"Invalid Pi settings at {path}: expected a JSON object.")

    return data


def check_files() -> tuple[dict[str, object], dict[str, object]]:
    """Read Pi's models and settings, rejecting files Punk cannot update.

    Returns:
        The content of models.json and settings.json.

    Raises:
        click.ClickException: Either file is unreadable or malformed.
    """

    # provider entries are merged, so their container must be an object.
    models = read_object(agent_dir() / "models.json")
    if not isinstance(models.get("providers", {}), dict):
        raise click.ClickException(
            f"Invalid Pi settings at {agent_dir() / 'models.json'}: "
            "providers must be a JSON object.")

    return models, read_object(agent_dir() / "settings.json")


def configure(base_url: str, contexts: dict[str, int]) -> None:
    """Register runtime models with Pi, preserving unrelated settings.

    Args:
        base_url: OpenAI-compatible endpoint of the runtime.
        contexts: Context sizes in tokens, keyed by model identifier.

    Raises:
        click.ClickException: Pi's settings cannot be read or written.
    """

    # replace only punk's provider, dropping models that were deconfigured.
    models, settings = check_files()
    models.setdefault("providers", {})[PROVIDER] = {
        "baseUrl":
            base_url,
        "api":
            "openai-completions",
        "apiKey":
            "local",
        "models": [{
            "id": model,
            "contextWindow": context,
            "maxTokens": min(16384, context // 4),
        } for model, context in contexts.items()],
    }

    # keep a default chosen by the user, including another punk model.
    provider = settings.get("defaultProvider")
    update_default = provider is None or (
        provider == PROVIDER and settings.get("defaultModel") not in contexts)
    if update_default:
        settings["defaultProvider"] = PROVIDER
        settings["defaultModel"] = next(iter(contexts))

    # resolve links so dotfile managers keep control of the real files.
    directory = agent_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        app_config.replace_file((directory / "models.json").resolve(),
                                json.dumps(models, indent=2) + "\n")
        if update_default:
            app_config.replace_file((directory / "settings.json").resolve(),
                                    json.dumps(settings, indent=2) + "\n")
    except OSError as error:
        raise click.ClickException(
            f"Could not write Pi settings in {directory}: {error}") from error

    # small contexts work, but force pi to summarize almost constantly.
    for model, context in contexts.items():
        click.echo(f"Connected Pi to {model} ({context} token context).")
        if context < RECOMMENDED_CONTEXT:
            click.echo(
                f"Warning: Pi needs about {RECOMMENDED_CONTEXT} tokens or more "
                "to work well. Raise the runtime's context size (for Ollama, "
                "OLLAMA_CONTEXT_LENGTH) and rerun punk init.")

    # an existing default means plain pi will not use these models.
    if provider not in (None, PROVIDER):
        click.echo(f"Kept Pi's default provider {provider!r}; "
                   f"use pi --model '{PROVIDER}/{next(iter(contexts))}'.")

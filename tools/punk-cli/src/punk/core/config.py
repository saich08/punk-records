"""Application configuration initialization."""

# builtin
import re
import json
import pathlib
import tempfile
import dataclasses

# third-party
import click

# list default models per runtime because their naming schemes differ.
DEFAULT_MODELS = {
    "ollama": ("llama3.2",),
    "llama.cpp": ("ggml-org/gemma-3-4b-it-GGUF:Q4_K_M",),
}
RUNTIMES = tuple(DEFAULT_MODELS)
HARNESSES = ("pi",)


@dataclasses.dataclass(frozen=True)
class AppConfig:
    """Validated application settings.

    Attributes:
        runtime: Model runtime that downloads and serves models.
        models: Model names to download.
        harness: Coding agent connected to the runtime, or None to skip it.
    """

    # the harness is optional so a runtime can be set up on its own.
    runtime: str
    models: tuple[str, ...]
    harness: str | None = None


def get_config_path() -> pathlib.Path:
    """Return the configuration path in the platform's application directory."""

    # delegate platform-specific config placement to click.
    return pathlib.Path(click.get_app_dir("punk")) / "config.json"


def model_name_error(runtime: str, models: tuple[str, ...]) -> str | None:
    """Explain why a runtime cannot use the configured model names.

    Args:
        runtime: Model runtime to check against.
        models: Configured model names.

    Returns:
        A user-facing explanation, or None if every name is usable.
    """

    # only llama.cpp requires a specific naming scheme.
    if runtime != "llama.cpp":
        return None

    # an explicit quantization identifies exactly one downloaded model.
    for model in models:
        if not re.fullmatch(r"[^-/:\s][^/:\s]*/[^/:\s]+:[^/:\s]+", model):
            return (f"Invalid llama.cpp model {model!r}: use a Hugging Face "
                    "name such as owner/repository:Q4_K_M.")

    return None


def replace_file(path: pathlib.Path, content: str) -> None:
    """Atomically replace a text file, leaving no partial content behind.

    Args:
        path: File to create or replace.
        content: Complete new content.

    Raises:
        OSError: The file cannot be written or replaced.
    """

    # keep the original file intact until its replacement is complete.
    temporary_file = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    )
    temporary_path = pathlib.Path(temporary_file.name)
    try:
        with temporary_file as temporary_stream:
            temporary_stream.write(content)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def init_config(
    runtime: str = "ollama",
    models: tuple[str, ...] | None = None,
    *,
    harness: str | None = "pi",
    force: bool = False,
) -> tuple[pathlib.Path, bool]:
    """Write defaults and options, preserving existing settings unless forced.

    Args:
        runtime: Model runtime to record.
        models: Model names to record, or None for the runtime's default.
        harness: Coding agent to record, or None to skip it.
        force: Whether to replace existing configuration atomically.

    Returns:
        The configuration path and whether a file was written.

    Raises:
        click.ClickException: The configuration cannot be written.
    """

    # serialize the complete replacement before touching the destination file.
    path = get_config_path()
    if models is None:
        models = DEFAULT_MODELS[runtime]
    content = json.dumps(
        {
            "runtime": runtime,
            "harness": harness,
            "models": list(models),
        },
        indent=2,
    ) + "\n"

    # exclusive creation and atomic replacement protect existing settings.
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if force:
            replace_file(path, content)
        else:
            # exclusive creation preserves configuration written by another run.
            with path.open("x", encoding="utf-8") as config_file:
                config_file.write(content)
    except FileExistsError as error:
        if not force and path.is_file():
            return path, False

        raise click.ClickException(
            f"Config path is not a file: {path}") from error
    except OSError as error:
        raise click.ClickException(
            f"Could not initialize config at {path}: {error}") from error

    return path, True


def load_config() -> AppConfig:
    """Load and validate configuration, creating defaults if missing.

    Returns:
        Validated settings with the harness disabled if it is not set.

    Raises:
        click.ClickException: Configuration cannot be read or is invalid.
    """

    # read defaults through the same initialization path used by the cli.
    path, _ = init_config()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise click.ClickException(
            f"Could not read config at {path}: {error}") from error

    # validate the container shape before accessing individual settings.
    if not isinstance(data, dict):
        raise click.ClickException(
            f"Invalid config at {path}: expected a JSON object.")

    # collect raw values so each one can be validated separately.
    runtime = data.get("runtime")
    harness = data.get("harness")
    models = data.get("models")

    # require a usable runtime name before exposing configuration to setup.
    if not isinstance(runtime, str) or not runtime.strip():
        raise click.ClickException(
            f"Invalid config at {path}: runtime must be a nonblank string.")

    # null disables the harness, but any other value must name one.
    if harness is not None and (not isinstance(harness, str)
                                or not harness.strip()):
        raise click.ClickException(f"Invalid config at {path}: "
                                   "harness must be null or a nonblank string.")

    # reject empty lists and invalid individual names before pulling models.
    if (not isinstance(models, list) or not models
            or any(not isinstance(model, str) or not model.strip()
                   for model in models)):
        raise click.ClickException(
            f"Invalid config at {path}: "
            "models must be a nonempty list of nonblank strings.")

    # expose immutable model names only after all stored fields are validated.
    return AppConfig(
        runtime=runtime,
        models=tuple(models),
        harness=harness,
    )

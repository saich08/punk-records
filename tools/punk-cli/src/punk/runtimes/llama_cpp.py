"""Install and initialize the llama.cpp runtime."""

# builtin
import sys
import time
import shutil
import pathlib

# third-party
import click

# internal
from punk.core import tools

# match the llama.cpp default address so other clients can find the server.
SERVER_HOST = "127.0.0.1"
SERVER_PORT = "9931"
SERVER_URL = f"http://{SERVER_HOST}:{SERVER_PORT}"


def find_llama() -> str | None:
    """Return the llama executable from PATH or its installer's directory."""

    # the official installer does not add its directory to an existing shell.
    installed = pathlib.Path.home() / ".local" / "bin" / "llama"

    return shutil.which("llama") or shutil.which(str(installed))


def install_llama() -> str:
    """Install llama.cpp on Linux and return its executable path.

    Returns:
        The installed executable's path.

    Raises:
        click.ClickException: Installation is unsupported or unsuccessful.
    """

    # match the platforms supported by automatic ollama installation.
    if sys.platform != "linux":
        raise click.ClickException(
            "Automatic llama.cpp installation is currently supported only on "
            "Linux. Install it from https://llama.app and rerun punk init.")

    # the installer selects a build that matches the available gpu.
    tools.run_installer("https://llama.app/install.sh", "llama.cpp")

    # a successful script must also have produced a usable executable.
    executable = find_llama()
    if executable is None:
        raise click.ClickException(
            "llama.cpp installation finished, but llama was not found. "
            "Add its installation directory to PATH and rerun punk init.")

    return executable


def list_models(*, reload: bool = False) -> list[dict[str, object]]:
    """List the models known to the running server.

    Args:
        reload: Whether the server should rescan downloaded models first.

    Returns:
        The server's model entries.

    Raises:
        click.ClickException: The server cannot be reached.
    """

    # rescanning is needed only after another process downloads a model.
    query = "?reload=1" if reload else ""
    data = tools.request_json(f"{SERVER_URL}/models{query}",
                              f"Contacting llama.cpp at {SERVER_URL}")

    return data.get("data") or []


def ensure_server(executable: str) -> None:
    """Reuse a running llama.cpp server or start its background service.

    Args:
        executable: Path to the llama executable.

    Raises:
        click.ClickException: The service cannot be started or contacted.
    """

    # preserve servers that were started outside this cli invocation.
    try:
        list_models()
        return
    except click.ClickException:
        click.echo("Starting the llama.cpp background service...")

    # one loaded model at a time leaves the most gpu memory for context.
    tools.run_command([
        executable, "service", "start", "--host", SERVER_HOST, "--port",
        SERVER_PORT, "--models-max", "1"
    ], "Starting llama.cpp")

    # an existing service on another port also reports a successful start.
    list_models()


def load_model(model: str, timeout: float = 600) -> tuple[str, int]:
    """Load a downloaded model and read the context size it received.

    Args:
        model: Hugging Face name including its quantization.
        timeout: Maximum loading time in seconds.

    Returns:
        The server's identifier for the model and its context size in tokens.

    Raises:
        click.ClickException: The model is missing, fails, or takes too long.
    """

    # the server's spelling can differ from the configured name in case.
    names = [str(entry.get("id")) for entry in list_models(reload=True)]
    matches = [name for name in names if name.lower() == model.lower()]
    if not matches:
        raise click.ClickException(
            f"llama.cpp does not list {model!r} after downloading it. "
            f"Available: {', '.join(names) or 'none'}.")

    # poll because the load request returns before the model is ready.
    click.echo(f"Loading {model} to read its context size...")
    requested = False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        entry = next(
            (item for item in list_models() if item.get("id") == matches[0]),
            {})
        status = entry.get("status") or {}

        # the context is final only once memory has been allocated for it.
        if (status.get("value") in ("loaded", "sleeping")
                and entry.get("context_length")):
            return matches[0], int(entry["context_length"])

        # ignore failures that were recorded before this load request.
        if requested and status.get("failed"):
            raise click.ClickException(
                f"llama.cpp could not load {model!r}. It may not fit in "
                "memory; see ~/.llama/service.log.")

        # request loading once, unless another client already did.
        if not requested and status.get("value") == "unloaded":
            tools.request_json(f"{SERVER_URL}/models/load",
                               f"Loading model {model!r}",
                               payload={"model": matches[0]},
                               timeout=60)
        requested = True
        time.sleep(1)

    raise click.ClickException(
        f"llama.cpp did not finish loading {model!r} within "
        f"{timeout:.0f} seconds; see ~/.llama/service.log.")


def setup(models: tuple[str, ...]) -> dict[str, int]:
    """Install and start llama.cpp if needed, then prepare each model.

    Args:
        models: Hugging Face names including their quantization.

    Returns:
        Context sizes in tokens, keyed by the server's model identifiers.

    Raises:
        click.ClickException: Any setup step fails.
    """

    # reuse existing tools and servers before downloading models.
    executable = find_llama() or install_llama()
    ensure_server(executable)

    # preserve the configured model order and stop at the first failure.
    contexts = {}
    for model in models:
        click.echo(f"Downloading model {model}...")
        tools.run_command([executable, "download", "-hf", model],
                          f"Downloading model {model!r}")
        name, context = load_model(model)
        contexts[name] = context

    return contexts

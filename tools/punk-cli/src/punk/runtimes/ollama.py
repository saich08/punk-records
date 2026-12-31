"""Install and initialize the Ollama runtime."""

# builtin
import os
import sys
import time
import shutil
import subprocess
import urllib.parse

# third-party
import click

# internal
from punk.core import tools
from punk.core import config as app_config


def install_ollama() -> str:
    """Install Ollama on Linux and return its executable path.

    Returns:
        The installed executable's path as discovered on the host PATH.

    Raises:
        click.ClickException: Installation is unsupported or unsuccessful.
    """

    # the official automated installer is supported only on linux.
    if sys.platform != "linux":
        raise click.ClickException(
            "Automatic Ollama installation is currently supported only on "
            "Linux. Install Ollama from https://ollama.com/download and "
            "rerun punk init.")

    # the official script may prompt for sudo, so its output stays visible.
    tools.run_installer("https://ollama.com/install.sh", "Ollama")

    # installation can succeed without making the executable discoverable.
    executable = shutil.which("ollama")
    if executable is None:
        raise click.ClickException(
            "Ollama installation finished, but ollama is not on PATH. "
            "Add its installation directory to PATH and rerun punk init.")

    return executable


def server_status(executable: str, timeout: float) -> tuple[bool, str]:
    """Check whether the Ollama server responds.

    Args:
        executable: Path to the Ollama executable.
        timeout: Maximum probe time in seconds.

    Returns:
        Whether the probe succeeded and its diagnostic output.
    """

    # a failed probe is expected while the server is still starting.
    try:
        result = subprocess.run(
            [executable, "list"],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=tools.command_env(),
        )
    except subprocess.TimeoutExpired:
        return False, "Timed out waiting for Ollama to respond."

    return result.returncode == 0, (result.stderr.strip()
                                    or result.stdout.strip())


def ensure_server(executable: str) -> None:
    """Reuse a running Ollama server or start one and wait for readiness.

    Args:
        executable: Path to the Ollama executable.

    Raises:
        click.ClickException: The server cannot be contacted or started.
    """

    # preserve servers that were started outside this cli invocation.
    try:
        ready, _ = server_status(executable, timeout=5)
        if ready:
            return

        # detach only a new server and retain its output for diagnosis.
        log_path = app_config.get_config_path().parent / "ollama.log"
        click.echo(f"Starting Ollama in the background; logs: {log_path}")
        with log_path.open("ab") as log:
            process = subprocess.Popen(
                [executable, "serve"],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=tools.command_env(),
            )

        # bound each probe by the remaining startup deadline.
        deadline = time.monotonic() + 30
        error = "Ollama did not become ready."
        ready = False
        try:
            while time.monotonic() < deadline:
                remaining = deadline - time.monotonic()
                ready, error = server_status(executable,
                                             timeout=max(
                                                 0.01, min(5, remaining)))
                if ready:
                    return
                if process.poll() is not None:
                    break
                time.sleep(min(0.5, max(0, deadline - time.monotonic())))
        finally:
            # failed startup must terminate only this run's new process.
            if not ready and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

        raise click.ClickException(
            f"Could not start Ollama: {error} See {log_path}.")
    except OSError as error:

        raise click.ClickException(
            f"Could not start or contact Ollama: {error}") from error


def ollama_url() -> str:
    """Return a reachable Ollama address based on OLLAMA_HOST.

    Returns:
        The server's base URL, including any configured path.

    Raises:
        click.ClickException: OLLAMA_HOST is not a valid HTTP(S) address.
    """

    # accept ollama's shorthand host syntax before parsing it as a url.
    host = os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
    if host.startswith(":"):
        host = f"127.0.0.1{host}"

    # like ollama, use its own port only when no scheme implies another one.
    default_port = None
    if "://" not in host:
        host = f"http://{host}"
        default_port = 11434

    # reject credentials and unsupported schemes before composing the endpoint.
    try:
        url = urllib.parse.urlsplit(host)
        hostname = url.hostname
        port = url.port or default_port
        if (url.scheme not in ("http", "https") or not hostname
                or url.username is not None):
            raise ValueError("expected an HTTP(S) host")

        # wildcard listen addresses must become reachable loopback destinations.
        if hostname == "0.0.0.0":
            hostname = "127.0.0.1"
        elif hostname == "::":
            hostname = "::1"

        # url authorities require brackets around ipv6 address literals.
        if ":" in hostname:
            hostname = f"[{hostname}]"

        # an omitted port leaves the scheme's standard port in effect.
        netloc = hostname if port is None else f"{hostname}:{port}"
    except ValueError as error:
        raise click.ClickException(f"Invalid OLLAMA_HOST: {error}") from error

    return urllib.parse.urlunsplit((url.scheme, netloc, url.path, "", ""))


def ollama_context(model: str) -> int:
    """Load an Ollama model and return the context size it is served with.

    Args:
        model: Configured model name, with or without a tag.

    Returns:
        The context size in tokens.

    Raises:
        click.ClickException: The model cannot be loaded or inspected.
    """

    # only a loaded model reports the context the server really allocated.
    click.echo(f"Loading {model} to read its context size...")
    server = ollama_url().rstrip("/")
    tools.request_json(f"{server}/api/generate",
                       f"Loading model {model!r}",
                       payload={
                           "model": model,
                           "stream": False
                       },
                       timeout=600)
    data = tools.request_json(f"{server}/api/ps", "Listing loaded models")

    # ollama lists untagged models under the implicit latest tag.
    name = model if ":" in model.rsplit("/", 1)[-1] else f"{model}:latest"
    for entry in data.get("models") or []:
        if entry.get("name") == name and entry.get("context_length"):
            return int(entry["context_length"])

    raise click.ClickException(
        f"Ollama did not report a context size for {model!r}. "
        "Update Ollama and rerun punk init.")


def setup(models: tuple[str, ...]) -> None:
    """Install and start Ollama if needed, then pull each model.

    Args:
        models: Model names to pull, in order.

    Raises:
        click.ClickException: Installation, startup, or a pull fails.
    """

    # reuse existing tools and servers before pulling each configured model.
    executable = shutil.which("ollama")
    if executable is None:
        executable = install_ollama()

    # a responsive server is required before any configured model can be pulled.
    ensure_server(executable)

    # preserve the configured model order and stop at the first failed pull.
    for model in models:
        click.echo(f"Pulling model {model}...")
        tools.run_command([executable, "pull", "--", model],
                          f"Pulling model {model!r}")

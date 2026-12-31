"""Helpers for running external programs and calling local servers."""

# builtin
import os
import sys
import json
import shutil
import pathlib
import tempfile
import subprocess
import http.client
import urllib.error
import urllib.request

# third-party
import click


def command_env() -> dict[str, str]:
    """Return an environment suitable for invoking external programs.

    Returns:
        A copy of the host environment with bundled library overrides removed.
    """

    # do not expose pyinstaller's bundled libraries to external programs.
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if original is None:
            env.pop("LD_LIBRARY_PATH", None)
        else:
            env["LD_LIBRARY_PATH"] = original

    return env


def run_command(
    command: list[str],
    action: str,
    *,
    capture_output: bool = False,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run an external command, reporting actionable CLI errors.

    Args:
        command: Executable and arguments.
        action: Human-readable action used in error messages.
        capture_output: Whether to capture standard output and error.
        timeout: Maximum run time in seconds, or None for no limit.

    Returns:
        The completed process, including any captured output.

    Raises:
        click.ClickException: The process cannot start, fails, or times out.
    """

    # child processes need the host environment, not bundled library overrides.
    try:

        return subprocess.run(
            command,
            check=True,
            env=command_env(),
            text=True,
            capture_output=capture_output,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as error:
        # retain captured diagnostics that would be absent from cli errors.
        detail = str(error)
        if isinstance(error, subprocess.CalledProcessError):
            output = (error.stderr or error.stdout or "").strip()
            detail = f"{detail}: {output}" if output else detail

        raise click.ClickException(f"{action} failed: {detail}") from error


def run_installer(url: str, name: str, *, capture_output: bool = False) -> None:
    """Download and run an official shell installer.

    Args:
        url: Address of the installer script.
        name: Product name used in messages.
        capture_output: Whether to hide output unless the installer fails.

    Raises:
        click.ClickException: The installer cannot be downloaded or fails.
    """

    # remove the downloaded installer after both successful and failed runs.
    click.echo(f"Installing {name} using {url} (may require sudo).")
    try:
        with tempfile.TemporaryDirectory(prefix="punk-install-") as directory:
            installer = pathlib.Path(directory) / "install.sh"
            with urllib.request.urlopen(url, timeout=60) as response:
                with installer.open("wb") as output:
                    shutil.copyfileobj(response, output)
            run_command(["sh", str(installer)],
                        f"{name} installation",
                        capture_output=capture_output)
    except (OSError, urllib.error.URLError) as error:
        raise click.ClickException(
            f"Could not download/run the {name} installer: {error}") from error


def request_json(
    url: str,
    action: str,
    *,
    payload: dict[str, object] | None = None,
    timeout: float = 10,
) -> dict[str, object]:
    """Call a local JSON API.

    Args:
        url: Endpoint to call.
        action: Human-readable action used in error messages.
        payload: JSON body to POST, or None to send a GET request.
        timeout: Maximum wait in seconds.

    Returns:
        The decoded JSON object.

    Raises:
        click.ClickException: The request fails or returns something else.
    """

    # a body makes urllib send a post request instead of a get request.
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        # servers explain rejected requests in the response body.
        detail = error.read().decode("utf-8", "replace").strip()
        raise click.ClickException(
            f"{action} failed: {error}: {detail}") from error
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise click.ClickException(f"{action} failed: {error}") from error

    # callers read named fields, so any other json type is unusable.
    if not isinstance(data, dict):
        raise click.ClickException(f"{action} failed: expected a JSON object.")

    return data

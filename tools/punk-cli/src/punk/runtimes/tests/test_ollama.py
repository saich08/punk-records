"""Tests for Ollama installation and server management."""

# builtin
import io
import pathlib
import tempfile
import unittest
import contextlib
import subprocess
import urllib.error
from unittest import mock

# third-party
import click

# internal
from punk.core import tools
from punk.runtimes import ollama


class OllamaTests(unittest.TestCase):
    """Exercise Ollama installation and server lifecycle boundaries."""

    def test_existing_ollama_pulls_all_configured_models(self) -> None:
        # mock external tools while preserving the ordered model-pull contract.
        with mock.patch.object(ollama.shutil,
                               "which",
                               return_value="/bin/ollama"):
            with mock.patch.object(ollama, "install_ollama") as install:
                with mock.patch.object(ollama, "ensure_server") as server:
                    with mock.patch.object(tools, "run_command") as run:
                        with contextlib.redirect_stdout(io.StringIO()):
                            ollama.setup(("one", "two"))

        # reuse the installed tool and retain the configured model-pull order.
        install.assert_not_called()
        server.assert_called_once_with("/bin/ollama")
        self.assertEqual(
            run.call_args_list,
            [
                mock.call(["/bin/ollama", "pull", "--", "one"],
                          "Pulling model 'one'"),
                mock.call(["/bin/ollama", "pull", "--", "two"],
                          "Pulling model 'two'"),
            ],
        )

    def test_missing_ollama_is_installed_before_setup(self) -> None:
        # subsequent setup steps must use the newly installed executable.
        with mock.patch.object(ollama.shutil, "which", return_value=None):
            with mock.patch.object(ollama,
                                   "install_ollama",
                                   return_value="/bin/ollama") as install:
                with mock.patch.object(ollama, "ensure_server") as server:
                    with mock.patch.object(tools, "run_command") as run:
                        with contextlib.redirect_stdout(io.StringIO()):
                            ollama.setup(("one",))

        # server startup and model pulls must use the installed executable.
        install.assert_called_once_with()
        server.assert_called_once_with("/bin/ollama")
        run.assert_called_once_with(["/bin/ollama", "pull", "--", "one"],
                                    "Pulling model 'one'")

    def test_ollama_context_uses_the_loaded_model(self) -> None:
        # untagged names must match the implicit tag reported by the server.
        loaded = {
            "models": [
                {
                    "name": "other:latest",
                    "context_length": 1
                },
                {
                    "name": "one:latest",
                    "context_length": 16384
                },
            ]
        }
        with contextlib.redirect_stdout(io.StringIO()):
            with mock.patch.object(tools,
                                   "request_json",
                                   side_effect=[{}, loaded]):
                self.assertEqual(ollama.ollama_context("one"), 16384)

            # guessing a context size would make the harness overflow it.
            with mock.patch.object(tools, "request_json", return_value={}):
                with self.assertRaisesRegex(click.ClickException,
                                            "context size"):
                    ollama.ollama_context("one")

    def test_installer_downloads_official_script_and_cleans_up(self) -> None:
        # keep the installer local to a temporary directory that is cleaned up.
        response = io.BytesIO(b"#!/bin/sh\n")
        with mock.patch.object(ollama.sys, "platform", "linux"):
            with mock.patch.object(tools.urllib.request,
                                   "urlopen",
                                   return_value=response) as download:
                with mock.patch.object(ollama.shutil,
                                       "which",
                                       return_value="/bin/ollama"):
                    with mock.patch.object(tools, "run_command") as run:
                        with contextlib.redirect_stdout(io.StringIO()):
                            executable = ollama.install_ollama()

        # use the official installer and remove its temporary directory.
        self.assertEqual(executable, "/bin/ollama")
        download.assert_called_once_with("https://ollama.com/install.sh",
                                         timeout=60)
        command = run.call_args.args[0]
        self.assertEqual(command[0], "sh")
        self.assertFalse(pathlib.Path(command[1]).parent.exists())

    def test_installer_download_failure_is_reported(self) -> None:
        # an offline download must not attempt to execute a missing installer.
        with mock.patch.object(ollama.sys, "platform", "linux"):
            with mock.patch.object(
                    tools.urllib.request,
                    "urlopen",
                    side_effect=urllib.error.URLError("offline")):
                with mock.patch.object(tools, "run_command") as run:
                    with contextlib.redirect_stdout(io.StringIO()):
                        with self.assertRaisesRegex(click.ClickException,
                                                    "offline"):
                            ollama.install_ollama()

        # failed downloads must not invoke an installer command.
        run.assert_not_called()

    def test_installer_failure_stops_setup(self) -> None:
        # failed installation must prevent server startup.
        with mock.patch.object(ollama.shutil, "which", return_value=None):
            with mock.patch.object(
                    ollama,
                    "install_ollama",
                    side_effect=click.ClickException("install failed")):
                with mock.patch.object(ollama, "ensure_server") as server:
                    with self.assertRaisesRegex(click.ClickException,
                                                "install failed"):
                        ollama.setup(("one",))

        # installation failure must prevent any server startup attempt.
        server.assert_not_called()

    def test_installer_reports_missing_binary_after_install(self) -> None:
        # successful script execution alone does not establish a usable install.
        with mock.patch.object(ollama.sys, "platform", "linux"):
            with mock.patch.object(tools.urllib.request,
                                   "urlopen",
                                   return_value=io.BytesIO(b"script")):
                with mock.patch.object(tools, "run_command"):
                    with mock.patch.object(ollama.shutil,
                                           "which",
                                           return_value=None):
                        with contextlib.redirect_stdout(io.StringIO()):
                            with self.assertRaisesRegex(click.ClickException,
                                                        "not on PATH"):
                                ollama.install_ollama()

    def test_unsupported_install_platform_has_actionable_error(self) -> None:
        # unsupported platforms should receive the manual download location.
        with mock.patch.object(ollama.sys, "platform", "darwin"):
            with self.assertRaisesRegex(click.ClickException,
                                        "https://ollama.com/download"):
                ollama.install_ollama()

    def test_running_server_is_reused(self) -> None:
        # a responsive server must not cause another process to be launched.
        with mock.patch.object(ollama, "server_status",
                               return_value=(True, "")):
            with mock.patch.object(ollama.subprocess, "Popen") as start:
                ollama.ensure_server("/bin/ollama")

        # a successful readiness probe must not spawn a replacement server.
        start.assert_not_called()

    def test_server_status_checks_and_timeout(self) -> None:
        # both unsuccessful probes and timeouts must retain useful diagnostics.
        with mock.patch.object(ollama.subprocess,
                               "run",
                               return_value=mock.Mock(returncode=1,
                                                      stderr="offline",
                                                      stdout="")) as run:
            self.assertEqual(ollama.server_status("/bin/ollama", 5),
                             (False, "offline"))
        self.assertEqual(run.call_args.args[0], ["/bin/ollama", "list"])
        with mock.patch.object(ollama.subprocess,
                               "run",
                               side_effect=subprocess.TimeoutExpired(
                                   "ollama", 5)):
            ready, error = ollama.server_status("/bin/ollama", 5)
        self.assertFalse(ready)
        self.assertIn("Timed out", error)

    def test_stopped_server_starts_and_waits_until_ready(self) -> None:
        # startup must retain a log and leave a ready server running.
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(ollama.app_config,
                                   "get_config_path",
                                   return_value=pathlib.Path(directory) /
                                   "config.json"):
                with mock.patch.object(ollama,
                                       "server_status",
                                       side_effect=[(False, "offline"),
                                                    (True, "")]):
                    with mock.patch.object(ollama.subprocess, "Popen") as start:
                        with contextlib.redirect_stdout(io.StringIO()):
                            ollama.ensure_server("/bin/ollama")

            # startup logs must exist before their temporary path disappears.
            self.assertTrue((pathlib.Path(directory) / "ollama.log").is_file())
        self.assertEqual(start.call_args.args[0], ["/bin/ollama", "serve"])
        self.assertTrue(start.call_args.kwargs["start_new_session"])
        start.return_value.terminate.assert_not_called()

    def test_server_exit_is_reported_with_log_path(self) -> None:
        # an early process exit must direct the user to the startup log.
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(ollama.app_config,
                                   "get_config_path",
                                   return_value=pathlib.Path(directory) /
                                   "config.json"):
                with mock.patch.object(ollama,
                                       "server_status",
                                       return_value=(False, "offline")):
                    with mock.patch.object(ollama.subprocess, "Popen") as start:
                        start.return_value.poll.return_value = 1
                        with contextlib.redirect_stdout(io.StringIO()):
                            with self.assertRaisesRegex(click.ClickException,
                                                        "ollama.log"):
                                ollama.ensure_server("/bin/ollama")

    def test_server_timeout_terminates_only_the_started_process(self) -> None:
        # the startup deadline must clean up only the process it created.
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(ollama.app_config,
                                   "get_config_path",
                                   return_value=pathlib.Path(directory) /
                                   "config.json"):
                with mock.patch.object(ollama,
                                       "server_status",
                                       return_value=(False, "offline")):
                    with mock.patch.object(ollama.time,
                                           "monotonic",
                                           side_effect=[0, 31]):
                        with mock.patch.object(ollama.subprocess,
                                               "Popen") as start:
                            start.return_value.poll.return_value = None
                            with contextlib.redirect_stdout(io.StringIO()):
                                with self.assertRaisesRegex(
                                        click.ClickException,
                                        "Could not start Ollama"):
                                    ollama.ensure_server("/bin/ollama")

        # timeout cleanup must target the new process and wait for its exit.
        start.return_value.terminate.assert_called_once_with()
        start.return_value.wait.assert_called_once_with(timeout=5)

    def test_ollama_host_settings(self) -> None:
        # normalize shorthand and wildcard addresses into reachable endpoints.
        for host, expected in (
            ("localhost:12345", "http://localhost:12345"),
            ("http://0.0.0.0:11434", "http://127.0.0.1:11434"),
            ("http://[::]:11434", "http://[::1]:11434"),
            ("https://remote.example:443", "https://remote.example:443"),
            (":11435", "http://127.0.0.1:11435"),
            ("remote.example", "http://remote.example:11434"),
            ("http://remote.example", "http://remote.example"),
            ("https://remote.example", "https://remote.example"),
            ("https://remote.example/base", "https://remote.example/base"),
            ("https://[2001:db8::1]", "https://[2001:db8::1]"),
        ):
            with self.subTest(host=host):
                with mock.patch.dict(ollama.os.environ, {"OLLAMA_HOST": host}):
                    self.assertEqual(ollama.ollama_url(), expected)

    def test_invalid_ollama_host_is_explicit(self) -> None:
        # invalid ports must be reported before any request is made.
        with mock.patch.dict(ollama.os.environ,
                             {"OLLAMA_HOST": "http://localhost:bad"}):
            with self.assertRaisesRegex(click.ClickException,
                                        "Invalid OLLAMA_HOST"):
                ollama.ollama_url()

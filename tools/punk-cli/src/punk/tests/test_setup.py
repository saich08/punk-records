"""Tests for runtime and harness orchestration."""

# builtin
import io
import unittest
import contextlib
import subprocess
from unittest import mock

# third-party
import click

# internal
from punk import setup
from punk.core import tools
from punk.core import config


class SetupTests(unittest.TestCase):
    """Exercise setup order across runtimes and harnesses."""

    def test_harness_is_connected_to_each_runtime(self) -> None:
        # pi must be ready before downloads and configured only after them.
        for runtime, model, url in (
            ("ollama", "one", "http://127.0.0.1:11434/v1"),
            ("llama.cpp", "owner/repo:Q4", "http://127.0.0.1:9931/v1"),
        ):
            with self.subTest(runtime=runtime):
                steps = mock.Mock()
                steps.context.return_value = 40960
                steps.llama.return_value = {model: 40960}
                with contextlib.ExitStack() as stack:
                    for target, name, step in (
                        (setup.pi, "check_files", steps.check),
                        (setup.pi, "ensure_installed", steps.install),
                        (setup.pi, "configure", steps.configure),
                        (setup.ollama, "setup", steps.ollama),
                        (setup.ollama, "ollama_context", steps.context),
                        (setup.llama_cpp, "setup", steps.llama),
                    ):
                        stack.enter_context(
                            mock.patch.object(target, name, step))
                    stack.enter_context(
                        mock.patch.dict(setup.ollama.os.environ, clear=True))
                    stack.enter_context(
                        contextlib.redirect_stdout(io.StringIO()))
                    setup.setup(
                        config.AppConfig(runtime, (model,), harness="pi"))
                self.assertEqual(
                    steps.mock_calls[:2],
                    [mock.call.check(), mock.call.install()])
                self.assertEqual(steps.mock_calls[-1],
                                 mock.call.configure(url, {model: 40960}))

    def test_model_failure_stops_setup(self) -> None:
        # a failed pull must prevent later pulls and the completion message.
        with mock.patch.object(setup.ollama.shutil,
                               "which",
                               return_value="/bin/ollama"):
            with mock.patch.object(setup.ollama, "ensure_server"):
                with mock.patch.object(
                        tools.subprocess,
                        "run",
                        side_effect=subprocess.CalledProcessError(
                            1, "pull")) as run:
                    with contextlib.redirect_stdout(io.StringIO()) as output:
                        with self.assertRaisesRegex(
                                click.ClickException,
                                "Pulling model 'one' failed"):
                            setup.setup(
                                config.AppConfig("ollama", ("one", "two")))

        # a failed pull must suppress later pulls and the completion message.
        run.assert_called_once()
        self.assertNotIn("setup complete", output.getvalue())

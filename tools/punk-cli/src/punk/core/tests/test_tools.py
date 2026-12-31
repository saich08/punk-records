"""Tests for external program helpers."""

# builtin
import unittest
import subprocess
from unittest import mock

# third-party
import click

# internal
from punk.core import tools


class ToolsTests(unittest.TestCase):
    """Exercise external command execution and error reporting."""

    def test_missing_executable_error_is_explicit(self) -> None:
        # convert process-launch errors into actionable cli failures.
        with mock.patch.object(tools.subprocess,
                               "run",
                               side_effect=FileNotFoundError("missing")):
            with self.assertRaisesRegex(click.ClickException,
                                        "failed: missing"):
                tools.run_command(["missing"], "Test")

    def test_frozen_binary_restores_external_library_environment(self) -> None:
        # external programs must not inherit the standalone bundle's libraries.
        with mock.patch.object(tools.sys, "frozen", True, create=True):
            with mock.patch.dict(
                    tools.os.environ,
                {
                    "LD_LIBRARY_PATH": "/bundle",
                    "LD_LIBRARY_PATH_ORIG": "/original"
                },
                    clear=True,
            ):
                self.assertEqual(tools.command_env(),
                                 {"LD_LIBRARY_PATH": "/original"})
            with mock.patch.dict(tools.os.environ,
                                 {"LD_LIBRARY_PATH": "/bundle"},
                                 clear=True):
                self.assertEqual(tools.command_env(), {})

    def test_captured_command_errors_are_reported(self) -> None:
        # captured stderr must survive conversion to a cli exception.
        failure = subprocess.CalledProcessError(1,
                                                "tool",
                                                stderr="permission denied")
        with mock.patch.object(tools.subprocess, "run", side_effect=failure):
            with self.assertRaisesRegex(click.ClickException,
                                        "permission denied"):
                tools.run_command(["tool", "info"],
                                  "Checking tool",
                                  capture_output=True)

    def test_command_timeout_is_reported(self) -> None:
        # surface subprocess timeouts through the same cli error boundary.
        with mock.patch.object(tools.subprocess,
                               "run",
                               side_effect=subprocess.TimeoutExpired(
                                   "tool", 10)):
            with self.assertRaisesRegex(click.ClickException, "timed out"):
                tools.run_command(["tool", "info"], "Checking tool", timeout=10)

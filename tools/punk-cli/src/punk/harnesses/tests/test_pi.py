"""Tests for Pi installation and configuration."""

# builtin
import io
import os
import json
import pathlib
import tempfile
import unittest
import contextlib
from unittest import mock

# third-party
import click

# internal
from punk.harnesses import pi

URL = "http://127.0.0.1:11434/v1"


class PiTests(unittest.TestCase):
    """Exercise Pi setup against an isolated agent directory."""

    def setUp(self) -> None:
        # redirect pi's configuration so tests never touch real settings.
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.agent_dir = pathlib.Path(directory.name) / "agent"
        environment = mock.patch.dict(
            os.environ, {"PI_CODING_AGENT_DIR": str(self.agent_dir)})
        environment.start()
        self.addCleanup(environment.stop)

    def write(self, name: str, content: object) -> None:
        # store existing user settings before running the code under test.
        self.agent_dir.mkdir(exist_ok=True)
        (self.agent_dir / name).write_text(json.dumps(content),
                                           encoding="utf-8")

    def read(self, name: str) -> dict:
        # decode a file that the code under test has written.
        return json.loads((self.agent_dir / name).read_text(encoding="utf-8"))

    def configure(self, contexts: dict[str, int]) -> str:
        # capture messages so tests can check what the user is told.
        with contextlib.redirect_stdout(io.StringIO()) as output:
            pi.configure(URL, contexts)

        return output.getvalue()

    def test_new_configuration(self) -> None:
        # the first configured model becomes the default.
        output = self.configure({"one": 65536, "two": 16384})
        provider = self.read("models.json")["providers"]["punk"]
        self.assertEqual(provider["baseUrl"], URL)
        self.assertEqual(provider["models"], [
            {
                "id": "one",
                "contextWindow": 65536,
                "maxTokens": 16384
            },
            {
                "id": "two",
                "contextWindow": 16384,
                "maxTokens": 4096
            },
        ])
        self.assertEqual(self.read("settings.json"), {
            "defaultProvider": "punk",
            "defaultModel": "one"
        })

        # only the model with a small context deserves a warning.
        self.assertEqual(output.count("Warning"), 1)

    def test_existing_user_settings_are_preserved(self) -> None:
        # other providers, unknown keys, and the chosen default must survive.
        other = {"baseUrl": "http://other"}
        self.write("models.json", {
            "providers": {
                "other": other,
                "punk": {
                    "models": []
                }
            },
            "x": 1
        })
        settings = {"defaultProvider": "other", "theme": "dark"}
        self.write("settings.json", settings)
        output = self.configure({"one": 65536})
        models = self.read("models.json")
        self.assertEqual(models["providers"]["other"], other)
        self.assertEqual(models["x"], 1)
        self.assertEqual(models["providers"]["punk"]["baseUrl"], URL)
        self.assertEqual(self.read("settings.json"), settings)
        self.assertIn("--model 'punk/one'", output)

    def test_punk_default_changes_only_when_its_model_is_removed(self) -> None:
        # keep a selected punk model until it leaves the configuration.
        self.write("settings.json", {
            "defaultProvider": "punk",
            "defaultModel": "two"
        })
        self.configure({"one": 65536, "two": 65536})
        self.assertEqual(self.read("settings.json")["defaultModel"], "two")
        self.configure({"one": 65536})
        self.assertEqual(self.read("settings.json")["defaultModel"], "one")

    def test_malformed_files_are_never_replaced(self) -> None:
        # files that punk cannot parse may still hold valuable settings.
        self.agent_dir.mkdir()
        path = self.agent_dir / "models.json"
        for content in ("{ // comment\n}", "[]", '{"providers": []}'):
            with self.subTest(content=content):
                path.write_text(content, encoding="utf-8")
                with self.assertRaises(click.ClickException):
                    self.configure({"one": 65536})
                self.assertEqual(path.read_text(encoding="utf-8"), content)

    def test_linked_settings_keep_their_link(self) -> None:
        # replacing a link would disconnect settings from a dotfile manager.
        self.agent_dir.mkdir()
        target = self.agent_dir.parent / "dotfile.json"
        target.write_text("{}", encoding="utf-8")
        (self.agent_dir / "models.json").symlink_to(target)
        self.configure({"one": 65536})
        self.assertTrue((self.agent_dir / "models.json").is_symlink())
        self.assertIn("punk", target.read_text(encoding="utf-8"))

    def test_installation(self) -> None:
        # existing copies are reused, and missing ones are installed quietly.
        with mock.patch.object(pi.tools, "run_installer") as install:
            with mock.patch.object(pi, "find_pi", return_value="/bin/pi"):
                self.assertEqual(pi.ensure_installed(), "/bin/pi")
            install.assert_not_called()

            # uncaptured output would let the installer start pi interactively.
            with mock.patch.object(pi, "find_pi", side_effect=[None, "/x/pi"]):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(pi.ensure_installed(), "/x/pi")
            install.assert_called_once_with("https://pi.dev/install.sh",
                                            "Pi",
                                            capture_output=True)

            # a declined prompt exits successfully without installing pi.
            with mock.patch.object(pi, "find_pi", return_value=None):
                with self.assertRaisesRegex(click.ClickException,
                                            "was not installed"):
                    pi.ensure_installed()

"""Tests for llama.cpp installation, startup, and model loading."""

# builtin
import io
import unittest
import contextlib
from unittest import mock

# third-party
import click

# internal
from punk.runtimes import llama_cpp

MODEL = "owner/repo:q4_k_m"
NAME = "owner/repo:Q4_K_M"


def entry(value: str, **fields: object) -> list[dict[str, object]]:
    # imitate a server listing with one model in the requested state.
    return [{"id": NAME, "status": {"value": value, **fields}}]


class LlamaCppTests(unittest.TestCase):
    """Exercise llama.cpp setup without external effects."""

    def setUp(self) -> None:
        # silence progress output and avoid real polling delays.
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        sleep = mock.patch.object(llama_cpp.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_running_server_is_reused(self) -> None:
        # a responsive server must not be reconfigured or restarted.
        with mock.patch.object(llama_cpp, "list_models", return_value=[]):
            with mock.patch.object(llama_cpp.tools, "run_command") as run:
                llama_cpp.ensure_server("/bin/llama")
        run.assert_not_called()

    def test_stopped_server_is_started_and_verified(self) -> None:
        # a second failed probe means the service is unusable at our address.
        error = click.ClickException("refused")
        for after, context in (
            ([], contextlib.nullcontext()),
            (error, self.assertRaises(click.ClickException)),
        ):
            with self.subTest(after=after):
                with mock.patch.object(llama_cpp,
                                       "list_models",
                                       side_effect=[error, after]):
                    with mock.patch.object(llama_cpp.tools,
                                           "run_command") as run:
                        with context:
                            llama_cpp.ensure_server("/bin/llama")
                command = run.call_args.args[0]
                self.assertEqual(command[:3],
                                 ["/bin/llama", "service", "start"])
                self.assertIn("127.0.0.1", command)

    def test_load_waits_for_context_and_ignores_old_failures(self) -> None:
        # an earlier failure must not be mistaken for the new attempt.
        loaded = entry("loaded")
        loaded[0]["context_length"] = 40960
        states = [
            entry("unloaded"),
            entry("unloaded", failed=True),
            entry("loading"), loaded
        ]
        with mock.patch.object(llama_cpp, "list_models", side_effect=states):
            with mock.patch.object(llama_cpp.tools, "request_json") as request:
                self.assertEqual(llama_cpp.load_model(MODEL), (NAME, 40960))

        # the server's own spelling must be used in requests.
        request.assert_called_once()
        self.assertEqual(request.call_args.kwargs["payload"], {"model": NAME})

    def test_load_failures_are_reported(self) -> None:
        # cover missing models, crashed instances, and expired deadlines.
        for states, timeout, message in (
            ([[]], 600, "does not list"),
            ([entry("unloaded")] * 2 + [entry("unloaded", failed=True)], 600,
             "could not load"),
            ([entry("loading")], 0, "did not finish"),
        ):
            with self.subTest(message=message):
                with mock.patch.object(llama_cpp,
                                       "list_models",
                                       side_effect=states):
                    with mock.patch.object(llama_cpp.tools, "request_json"):
                        with self.assertRaisesRegex(click.ClickException,
                                                    message):
                            llama_cpp.load_model(MODEL, timeout)

    def test_setup_downloads_before_loading(self) -> None:
        # returned names must match the identifiers accepted by the server.
        with mock.patch.object(llama_cpp, "find_llama", return_value="/llama"):
            with mock.patch.object(llama_cpp, "ensure_server"):
                with mock.patch.object(llama_cpp.tools, "run_command") as run:
                    with mock.patch.object(llama_cpp,
                                           "load_model",
                                           return_value=(NAME, 8192)):
                        contexts = llama_cpp.setup((MODEL,))
        self.assertEqual(contexts, {NAME: 8192})
        self.assertEqual(run.call_args.args[0],
                         ["/llama", "download", "-hf", MODEL])

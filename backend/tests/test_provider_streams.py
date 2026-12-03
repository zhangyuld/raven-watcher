"""Nullable Spark increments and content-free model failure diagnostics."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app.modules.providers.diagnostics import record_failure
from app.modules.providers.langchain_model import tool_deltas


class ProviderStreamTests(unittest.TestCase):
    """Validate compatibility without coercing broken tool payloads into executable calls."""

    def test_null_and_fragment_fields(self) -> None:
        """Null denotes no increment; identifiers from previous fragments remain intact."""
        lengths: dict[int, int] = {}
        self.assertEqual(tool_deltas({"tool_calls": None}, lengths), [])
        self.assertEqual(tool_deltas({}, lengths), [])
        call = tool_deltas({"tool_calls": [{"index": 0, "id": None, "function": {"name": None, "arguments": None}}]}, lengths)
        self.assertEqual(call, [{"index": 0, "id": None, "name": None, "args": ""}])
        self.assertEqual(tool_deltas({"tool_calls": [{"index": 0, "function": None}]}, lengths), call)

    def test_malformed_fields_are_not_coerced(self) -> None:
        """Reject wrong container, index and argument types with actionable field errors."""
        cases = [({}, "index"), ({"index": True}, "index"), ({"index": -1}, "index"),
                 ({"index": 0, "function": []}, "function"),
                 ({"index": 0, "id": 3}, "id/name"),
                 ({"index": 0, "function": {"name": {}}}, "id/name"),
                 ({"index": 0, "function": {"arguments": {}}}, "JSON")]
        for call, expected in cases:
            with self.subTest(call=call), self.assertRaisesRegex(ValueError, expected):
                tool_deltas({"tool_calls": [call]}, {})
        with self.assertRaisesRegex(ValueError, "数组"):
            tool_deltas({"tool_calls": {}}, {})

    def test_argument_and_call_limits_survive_nullable_support(self) -> None:
        """Keep existing accumulated argument and number-of-calls bounds."""
        lengths = {0: 100000}
        with self.assertRaisesRegex(ValueError, "超出限制"):
            tool_deltas({"tool_calls": [{"index": 0, "function": {"arguments": "x"}}]}, lengths)
        with self.assertRaisesRegex(ValueError, "超出限制"):
            tool_deltas({"tool_calls": [{"index": i} for i in range(17)]}, {})

    def test_diagnostics_redact_values_and_rotate(self) -> None:
        """Keep exception locations, excluding messages, locals, absolute paths and source text."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            secret = "private-key-and-prompt"
            try:
                raise TypeError(secret)
            except TypeError as error:
                record_failure(directory, "run-id", error)
            path = directory / "logs/model-errors.jsonl"
            text = path.read_text(encoding="utf-8")
            row = json.loads(text)
            self.assertEqual(row["exception"], "TypeError")
            self.assertEqual(row["run_id"], "run-id")
            self.assertEqual(row["frames"][-1]["file"], "test_provider_streams.py")
            for value in (secret, temporary, "raise TypeError", "secret ="):
                self.assertNotIn(value, text)
            path.write_text("x" * (1024 * 1024), encoding="utf-8")
            record_failure(directory, "next-run", ValueError(secret))
            self.assertEqual((path.parent / "model-errors.1.jsonl").stat().st_size, 1024 * 1024)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["run_id"], "next-run")
            with patch.object(Path, "mkdir", side_effect=OSError("disk unavailable")):
                record_failure(directory, "ignored", ValueError(secret))

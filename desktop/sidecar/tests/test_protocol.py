from __future__ import annotations

import unittest
from typing import Any

from autotest_core.errors import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
)
from autotest_core.params import Params
from autotest_core.registry import Registry

from .helpers import make_context, new_temp_dir, response_for, run_lines


def _registry() -> Registry:
    registry = Registry()

    @registry.method("echo", summary="echo", positional=("text",))
    def echo(context: Any, params: Params) -> dict[str, Any]:
        return {"text": params.as_str("text", default="")}

    @registry.method("boom")
    def boom(context: Any, params: Params) -> Any:
        raise ValueError("boom")

    @registry.method("unserializable")
    def unserializable(context: Any, params: Params) -> Any:
        return {1, 2, 3}

    @registry.method("shutdown")
    def shutdown(context: Any, params: Params) -> dict[str, Any]:
        context.shutdown.set()
        return {"ok": True}

    return registry


class ProtocolTests(unittest.TestCase):
    def run_lines(self, lines: list[str]) -> list[dict[str, Any]]:
        return run_lines(lines, context=make_context(new_temp_dir()), registry=_registry())

    def test_single_request(self) -> None:
        frames = self.run_lines(['{"jsonrpc":"2.0","id":1,"method":"echo","params":{"text":"hi"}}'])
        response = response_for(frames, 1)
        self.assertEqual(response["result"], {"text": "hi"})
        self.assertEqual(response["jsonrpc"], "2.0")

    def test_string_id(self) -> None:
        frames = self.run_lines(['{"jsonrpc":"2.0","id":"abc","method":"echo","params":{"text":"x"}}'])
        self.assertEqual(response_for(frames, "abc")["result"], {"text": "x"})

    def test_null_id_is_a_request_not_a_notification(self) -> None:
        frames = self.run_lines(['{"jsonrpc":"2.0","id":null,"method":"echo","params":{"text":"x"}}'])
        response = response_for(frames, None)
        self.assertEqual(response["result"], {"text": "x"})

    def test_notification_has_no_response(self) -> None:
        frames = self.run_lines(['{"jsonrpc":"2.0","method":"echo","params":{"text":"x"}}'])
        self.assertEqual(frames, [])

    def test_parse_error(self) -> None:
        frames = self.run_lines(["{not json"])
        self.assertEqual(frames[0]["id"], None)
        self.assertEqual(frames[0]["error"]["code"], PARSE_ERROR)

    def test_invalid_request(self) -> None:
        frames = self.run_lines(['{"id":1,"method":"echo"}'])
        self.assertEqual(frames[0]["error"]["code"], INVALID_REQUEST)

    def test_invalid_notification_is_silent(self) -> None:
        frames = self.run_lines(['{"jsonrpc":"2.0","method":"echo","params":"bad"}'])
        self.assertEqual(frames, [])

    def test_method_not_found(self) -> None:
        frames = self.run_lines(['{"jsonrpc":"2.0","id":2,"method":"nope"}'])
        self.assertEqual(frames[0]["error"]["code"], METHOD_NOT_FOUND)

    def test_invalid_params(self) -> None:
        frames = self.run_lines(['{"jsonrpc":"2.0","id":3,"method":"echo","params":{"text":1}}'])
        self.assertEqual(frames[0]["error"]["code"], INVALID_PARAMS)

    def test_positional_params(self) -> None:
        frames = self.run_lines(['{"jsonrpc":"2.0","id":4,"method":"echo","params":["hi"]}'])
        self.assertEqual(frames[0]["result"], {"text": "hi"})

    def test_internal_error(self) -> None:
        frames = self.run_lines(['{"jsonrpc":"2.0","id":5,"method":"boom"}'])
        self.assertEqual(frames[0]["error"]["code"], INTERNAL_ERROR)
        data = frames[0]["error"]["data"]
        # One stable token; exception type/message stay in the log so they
        # cannot leak absolute paths to the client.
        self.assertEqual(data["code"], "E_INTERNAL")
        self.assertEqual(data["message"], "内部错误")
        self.assertIsNone(data["detail"])

    def test_non_serializable_result_becomes_internal_error(self) -> None:
        frames = self.run_lines(['{"jsonrpc":"2.0","id":6,"method":"unserializable"}'])
        self.assertEqual(frames[0]["error"]["code"], INTERNAL_ERROR)

    def test_batch_mixed(self) -> None:
        frames = self.run_lines(
            [
                '[{"jsonrpc":"2.0","id":7,"method":"echo","params":{"text":"a"}},'
                '{"jsonrpc":"2.0","method":"echo","params":{"text":"b"}},'
                '{"jsonrpc":"2.0","id":8,"method":"nope"}]'
            ]
        )
        self.assertEqual(len(frames), 1)
        batch = frames[0]
        self.assertIsInstance(batch, list)
        self.assertEqual(len(batch), 2)
        self.assertEqual(batch[0]["id"], 7)
        self.assertEqual(batch[1]["id"], 8)

    def test_empty_batch_is_invalid_request(self) -> None:
        frames = self.run_lines(["[]"])
        self.assertEqual(frames[0]["error"]["code"], INVALID_REQUEST)

    def test_batch_of_only_notifications_is_silent(self) -> None:
        frames = self.run_lines(['[{"jsonrpc":"2.0","method":"echo","params":{"text":"a"}}]'])
        self.assertEqual(frames, [])

    def test_shutdown_responds_then_stops(self) -> None:
        frames = self.run_lines(
            [
                '{"jsonrpc":"2.0","id":9,"method":"shutdown"}',
                '{"jsonrpc":"2.0","id":10,"method":"echo","params":{"text":"after"}}',
            ]
        )
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]["id"], 9)
        self.assertTrue(frames[0]["result"]["ok"])

    def test_shutdown_notification_is_silent_but_stops(self) -> None:
        frames = self.run_lines(
            [
                '{"jsonrpc":"2.0","method":"shutdown"}',
                '{"jsonrpc":"2.0","id":14,"method":"echo","params":{"text":"after"}}',
            ]
        )
        self.assertEqual(frames, [])

    def test_batch_shutdown_responds_then_stops(self) -> None:
        frames = self.run_lines(
            [
                '[{"jsonrpc":"2.0","id":11,"method":"echo","params":{"text":"a"}},'
                '{"jsonrpc":"2.0","id":12,"method":"shutdown"}]',
                '{"jsonrpc":"2.0","id":13,"method":"echo","params":{"text":"after"}}',
            ]
        )
        self.assertEqual(len(frames), 1)
        batch = frames[0]
        self.assertIsInstance(batch, list)
        self.assertEqual([item["id"] for item in batch], [11, 12])
        self.assertTrue(batch[1]["result"]["ok"])


if __name__ == "__main__":
    unittest.main()

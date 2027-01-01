"""A subprocess entry point for testing cancellation during a synthetic request."""

import json
import os
import sys
from unittest.mock import patch

from polya.cli import research as cli


def hold_mock_request():
    """In a disposable child, block on a pipe after the reservation commits."""

    def post(key, body, cancelled, timeout):
        assert body["text"]["format"]["name"] == "literature"
        print("reserved", flush=True)
        sys.stdin.readline()
        message = dict(
            type="message",
            role="assistant",
            content=[dict(type="output_text", text=json.dumps(dict(summary="No sources.", evidence=[])))],
        )
        return 200, dict(
            status="completed", output=[message], usage=dict(input_tokens=10, output_tokens=10, total_tokens=20)
        )

    with (
        patch("polya.cli.research.load_project_env"),
        patch("polya.providers.openai_api._post", side_effect=post),
        patch("socket.create_connection", side_effect=AssertionError("no network")),
        patch.dict(os.environ, OPENAI_API_KEY="offline-placeholder"),
    ):
        return cli.main(["run", "--workspace", sys.argv[1]])

"""AudioStreamClient reconnects when a connection stays open but goes silent."""

from __future__ import annotations

import socket
import threading
import time

from rnk_agent.audio_stream_client import AudioStreamClient
from rnk_agent.config import AudioStreamConfig


def test_silent_connection_is_dropped_and_reopened():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    port = server.getsockname()[1]
    accepted = []

    def serve():
        server.settimeout(5)
        while len(accepted) < 2:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            accepted.append(conn)
            conn.sendall(b"\x00\x00" * 100)  # one chunk, then silence (kept open)

    threading.Thread(target=serve, daemon=True).start()
    chunks = []
    config = AudioStreamConfig(host="127.0.0.1", port=port, data_timeout_s=0.5, reconnect_interval_s=0.1)
    client = AudioStreamClient(config, on_chunk=chunks.append)
    client.start()
    try:
        deadline = time.monotonic() + 5
        while len(accepted) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert len(accepted) == 2, "client never gave up on the silent connection"
        assert chunks
    finally:
        client.stop()
        for conn in accepted:
            conn.close()
        server.close()

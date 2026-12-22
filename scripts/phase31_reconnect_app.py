from __future__ import annotations

from fastapi import HTTPException

from app.main import app, runtime


@app.post("/_test/reconnect/{channel}")
async def reconnect_test_channel(channel: str) -> dict:
    """Test-process-only hook; this module is never loaded by the production launcher."""
    socket = runtime.ws.active_sockets.get(channel)
    if socket is None:
        raise HTTPException(404, "No active socket for this test channel")
    before = runtime.ws.channel_generations.get(channel, 0)
    streams = runtime.ws.subscriptions.get(channel, [])
    await socket.close(code=1012, reason="phase31 controlled reconnect gate")
    return {
        "channel": channel,
        "generation_before": before,
        "affected_symbols": len({stream.split("@", 1)[0] for stream in streams}),
        "reason": "controlled_test_close_1012",
    }

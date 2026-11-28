import asyncio

import websockets

from mcz_gateway.stove import StoveClient

from test_protocol import FRAME


def test_client_polls_and_sends_commands():
    async def scenario():
        received: list[str] = []

        async def fake_stove(ws):
            async for message in ws:
                received.append(message)
                if message == "C|RecuperoInfo":
                    await ws.send(FRAME)

        async with websockets.serve(fake_stove, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            frames: list[str] = []
            statuses: list[bool] = []

            async def on_message(message):
                frames.append(message)

            async def on_status(connected):
                statuses.append(connected)

            client = StoveClient("127.0.0.1", port, poll_interval=0.2, on_message=on_message, on_status=on_status)
            task = asyncio.create_task(client.run())
            for _ in range(50):
                if len(frames) >= 2:
                    break
                await asyncio.sleep(0.05)
            await client.send("C|WriteParametri|41|1")
            await asyncio.sleep(0.2)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return received, frames, statuses

    received, frames, statuses = asyncio.run(scenario())
    assert len(frames) >= 2 and frames[0] == FRAME
    assert "C|WriteParametri|41|1" in received
    assert statuses[0] is True

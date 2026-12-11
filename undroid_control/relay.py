"""Private Wisp v1 adapter for the local Undroid renderer."""
import asyncio
import ipaddress
import socket
import struct
from aiohttp import WSMsgType, web


async def public_connection(host, port):
    if port not in (80, 443):
        raise ValueError("web ports only")
    addresses = await asyncio.get_running_loop().getaddrinfo(
        host, port, family=socket.AF_INET, type=socket.SOCK_STREAM)
    for _, _, _, _, (address, _) in addresses:
        if ipaddress.ip_address(address).is_global and not ipaddress.ip_address(address).is_multicast:
            return await asyncio.open_connection(address, port)
    raise ValueError("public web addresses only")


async def relay(request, *, origin="http://127.0.0.1:8793"):
    if request.headers.get("Origin") != origin:
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(max_msg_size=65536, heartbeat=45)
    await ws.prepare(request)
    streams = {}
    pumps = set()
    window = struct.pack("<I", 128)

    async def send(kind, ident, data):
        await ws.send_bytes(struct.pack("<BI", kind, ident) + data)

    async def pump(ident, reader, writer):
        try:
            while data := await reader.read(60000):
                await send(2, ident, data)
        except (ConnectionError, OSError):
            pass
        finally:
            if streams.get(ident) is writer:
                streams.pop(ident)
                if not ws.closed:
                    await send(4, ident, b"\x02")
            writer.close()

    await send(3, 0, window)
    try:
        async for msg in ws:
            if msg.type != WSMsgType.BINARY or len(msg.data) < 5:
                break
            kind, ident = struct.unpack_from("<BI", msg.data)
            body = msg.data[5:]
            if kind == 1:
                if len(body) < 4 or body[0] != 1 or ident in streams or len(streams) >= 48:
                    await send(4, ident, b"\x41")
                    continue
                try:
                    host = body[3:].decode("ascii")
                    reader, writer = await asyncio.wait_for(public_connection(host, int.from_bytes(body[1:3], "little")), 5)
                except (ValueError, OSError, TimeoutError):
                    await send(4, ident, b"\x42")
                    continue
                streams[ident] = writer
                task = asyncio.create_task(pump(ident, reader, writer))
                pumps.add(task)
                task.add_done_callback(pumps.discard)
            elif kind == 2 and ident in streams:
                writer = streams[ident]
                try:
                    writer.write(body)
                    await writer.drain()
                    await send(3, ident, window)
                except (ConnectionError, OSError):
                    writer.close()
            elif kind == 4 and ident in streams:
                streams.pop(ident).close()
    finally:
        for writer in streams.values():
            writer.close()
        for task in list(pumps):
            task.cancel()
        await asyncio.gather(*pumps, return_exceptions=True)
    return ws

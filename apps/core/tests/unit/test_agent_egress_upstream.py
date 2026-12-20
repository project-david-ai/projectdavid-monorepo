"""The agent egress plane's connections to a destination (spec 017, research section 10).

The plane passes on each write of Core's client as it comes. Without ``TCP_NODELAY`` the kernel
holds a request's second write (its body after its head) until the destination acknowledges the
first, which a server delays by up to 40 ms: every MCP request through the plane paid that wait
in the measurements of the build.
"""

import asyncio
import socket

from src.api.entities_api.agentegress.plane import open_destination


def test_the_plane_connects_to_the_numeric_address_without_nagles_delay():
    async def scenario():
        received = asyncio.Queue()

        async def serve(reader, writer):
            await received.put(await reader.readexactly(8))
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            reader, writer = await open_destination("127.0.0.1", port)
            sock = writer.get_extra_info("socket")
            no_delay = sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY)
            peer = sock.getpeername()
            writer.write(b"head")
            writer.write(b"body")
            await writer.drain()
            data = await asyncio.wait_for(received.get(), 5)
            writer.close()
            return no_delay, peer, data
        finally:
            server.close()
            await server.wait_closed()

    no_delay, peer, data = asyncio.run(scenario())
    assert no_delay != 0
    assert peer[0] == "127.0.0.1"
    assert data == b"headbody"

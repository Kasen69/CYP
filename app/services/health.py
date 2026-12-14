from __future__ import annotations

import asyncio
import logging


async def _handle_health_client(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    try:
        await asyncio.wait_for(reader.read(1024), timeout=2.0)
        body = b'{"status":"ok","service":"unibridge"}'
        response = (
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: application/json\r\n"
            b"Connection: close\r\n"
            + f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
            + body
        )
        writer.write(response)
        await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def start_healthcheck_server(port: int) -> asyncio.AbstractServer:
    """Start a minimal async HTTP server for platform readiness/health probes."""
    server = await asyncio.start_server(_handle_health_client, host="0.0.0.0", port=port)
    logging.info("Healthcheck HTTP-сервер запущено на 0.0.0.0:%s", port)
    return server

from __future__ import annotations

import asyncio
import importlib
import os
import tempfile
import unittest


class TestNorthflankConfig(unittest.TestCase):
    def test_env_parsing_and_nested_db_dir(self) -> None:
        prev = {
            k: os.environ.get(k)
            for k in ("BOT_TOKEN", "ADMIN_IDS", "ADMIN_ID", "DATABASE_PATH", "PORT")
        }
        try:
            with tempfile.TemporaryDirectory() as td:
                nested_db = os.path.join(td, "data", "sub", "unibridge.db")
                os.environ["BOT_TOKEN"] = '"111:abc"'
                os.environ["ADMIN_IDS"] = "[11111, 22222; 33333]"
                os.environ["DATABASE_PATH"] = nested_db
                os.environ["PORT"] = "8080"

                import app.config as cfg

                importlib.reload(cfg)
                self.assertEqual(cfg.BOT_TOKEN, "111:abc")
                self.assertEqual(cfg.ADMIN_IDS, [11111, 22222, 33333])
                self.assertEqual(cfg.DB_NAME, nested_db)
                self.assertTrue(os.path.isdir(os.path.dirname(nested_db)))
                self.assertEqual(cfg.PORT, 8080)

                os.environ["ADMIN_IDS"] = ""
                os.environ["ADMIN_ID"] = "44444"
                importlib.reload(cfg)
                self.assertEqual(cfg.ADMIN_IDS, [44444])
        finally:
            for k, v in prev.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            import app.config as cfg

            importlib.reload(cfg)


class TestHealthcheckServer(unittest.IsolatedAsyncioTestCase):
    async def test_healthcheck_returns_200_json(self) -> None:
        from app.services.health import start_healthcheck_server

        server = await start_healthcheck_server(0)
        port = server.sockets[0].getsockname()[1]
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n")
            await writer.drain()
            raw = await reader.read(4096)
            writer.close()
            await writer.wait_closed()
            self.assertIn(b"HTTP/1.1 200 OK", raw)
            self.assertIn(b'{"status":"ok","service":"unibridge"}', raw)
        finally:
            server.close()
            await server.wait_closed()

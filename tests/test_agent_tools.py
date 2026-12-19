import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from scripts.agents_hub.agent_tools import index_health, investigate
from scripts.agents_hub.db import connect
from scripts.agents_hub.ingest import ingest
from scripts.agents_hub.mcp_server import dispatch
from scripts.agents_hub.web import Handler


def record(text, role, minute):
    return {"type": "response_item", "timestamp": f"2026-10-27T10:{minute:02}:00Z",
            "payload": {"type": "message", "role": role,
                        "content": [{"type": "input_text", "text": text}]}}


class AgentToolsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        source = root / "logs"
        source.mkdir()
        self.database = root / "history.db"
        records = [
            {"type": "session_meta", "timestamp": "2026-10-27T10:00:00Z",
             "payload": {"id": "drag-session", "cwd": "E:/Project"}},
            record("перетаскивание окон тормозит", "user", 1),
            record("DWM перезапущен, проверь результат", "assistant", 2),
            record("не изменилось", "user", 3),
            record("Исправление не подтверждено", "assistant", 4),
        ]
        (source / "drag.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
            encoding="utf-8")
        other = [
            {"type": "session_meta", "timestamp": "2026-10-27T11:00:00Z",
             "payload": {"id": "noise-session", "cwd": "E:/Other"}},
            record("другая задача", "user", 5),
            record("перетаскивание окон упоминается в коде", "assistant", 6),
        ]
        (source / "noise.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in other) + "\n",
            encoding="utf-8")
        ingest(dict(database=str(self.database), sources=[str(source)],
                    chunk_chars=600, chunk_overlap=100, batch_lines=5,
                    max_record_bytes=1024 * 1024))
        con = connect(self.database)
        with con:
            con.execute("UPDATE messages SET channel='final' WHERE text LIKE 'DWM перезапущен%' OR text LIKE 'Исправление не подтверждено%'")
        con.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_investigation_prefers_user_and_keeps_later_feedback(self):
        found = investigate(self.database, "перетаскивание окон", limit=2)
        self.assertEqual(found["stories"][0]["match"]["role"], "user")
        self.assertEqual(found["stories"][0]["strategy"], "literal_user")
        self.assertTrue(found["stories"][0]["later_user_message_in_tail"])
        self.assertIn("не изменилось", [r["text"] for r in found["stories"][0]["session_tail"]])
        self.assertIn("проверь результат", found["stories"][0]["nearby_text"][0]["text"])
        self.assertEqual(len({s["match"]["session_id"] for s in found["stories"]}), 2)
        self.assertTrue(found["stories"][0]["match"]["path"].endswith("drag.jsonl"))

    def test_fast_health_and_mcp_dispatch(self):
        health = index_health(self.database)
        self.assertIn("last_run", health)
        self.assertIn("sources", health)
        self.assertNotIn("projects", health)
        init = dispatch({"method": "initialize", "params": {"protocolVersion": "2025-11-25"}}, self.database)
        self.assertEqual(init["protocolVersion"], "2025-11-25")
        names = [t["name"] for t in dispatch({"method": "tools/list"}, self.database)["tools"]]
        self.assertIn("investigate_history", names)
        result = dispatch({"method": "tools/call", "params": {
            "name": "investigate_history", "arguments": {"query": "перетаскивание окон", "limit": 1}}}, self.database)
        self.assertEqual(result["structuredContent"]["stories"][0]["match"]["role"], "user")

    def test_http_routes(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, database=self.database))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/api/health", timeout=5) as response:
                self.assertIn("age_seconds", json.load(response))
            url = base + "/api/investigate?" + urlencode({"q": "перетаскивание окон", "limit": 1})
            with urlopen(url, timeout=5) as response:
                self.assertEqual(json.load(response)["stories"][0]["match"]["role"], "user")
        finally:
            server.shutdown()
            server.server_close()
            worker.join(5)

    def test_mcp_stdio_round_trip(self):
        config = Path(self.tmp.name) / "config.json"
        config.write_text(json.dumps({"database": str(self.database), "agents": {}}), encoding="utf-8")
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "investigate_history",
                        "arguments": {"query": "перетаскивание окон", "limit": 1}}},
        ]
        payload = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in requests)
        env = dict(os.environ, AGENT_LOGS_CONFIG=str(config), PYTHONIOENCODING="utf-8")
        result = subprocess.run(
            [sys.executable, "-m", "scripts.agents_hub.mcp_server"], input=payload,
            text=True, encoding="utf-8", capture_output=True, timeout=10,
            cwd=Path(__file__).resolve().parent.parent, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(replies[2]["result"]["structuredContent"]["stories"][0]["match"]["role"], "user")


if __name__ == "__main__":
    unittest.main()

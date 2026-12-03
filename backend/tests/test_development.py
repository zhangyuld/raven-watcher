"""Development CORS permits one explicit local renderer while retaining token authentication."""
import sys
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import create_app

ROOT = Path(__file__).resolve().parents[2]


class DevelopmentOriginTests(unittest.TestCase):
    """Verify preflight and normal requests in development and ordinary desktop modes."""

    def test_development_services_use_the_staged_skill_and_tool_sources(self) -> None:
        """Load curated resources from the snapshot and keep account skills discoverable."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            snapshot, data = root / "runtime", root / "account"
            shutil.copytree(ROOT / "tools", snapshot / "tools", ignore=shutil.ignore_patterns("__pycache__", "generated"))
            skill = snapshot / "skills" / "runtime-fixture"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: runtime-only\n---\nSnapshot skill", encoding="utf-8")
            custom = data / "skills" / "custom"
            custom.mkdir(parents=True)
            (custom / "SKILL.md").write_text("---\nname: account-only\n---\nAccount skill", encoding="utf-8")
            catalog = snapshot / "tools" / "catalog.json"
            manifest = json.loads(catalog.read_text(encoding="utf-8"))
            next(item for item in manifest["tools"] if item["name"] == "read_text_file")["description"] = "snapshot catalog entry"
            catalog.write_text(json.dumps(manifest), encoding="utf-8")
            app = create_app(data, "token", ROOT, sys.executable, runtime_sources=snapshot)
            with TestClient(app, headers={"Authorization": "Bearer token"}) as client:
                self.assertEqual({item["name"] for item in client.get("/skills").json()}, {"runtime-only", "account-only"})
                tools = client.get("/tools").json()
                self.assertEqual(next(item for item in tools if item["name"] == "read_text_file")["description"], "snapshot catalog entry")

    def test_incomplete_runtime_snapshot_does_not_fall_back_to_the_checkout(self) -> None:
        """Reject startup before initializing account state when the copy is missing."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(ValueError, "运行副本不完整"):
                create_app(root / "account", "token", ROOT, sys.executable, runtime_sources=root / "missing")
            self.assertFalse((root / "account" / "raven-watcher.sqlite3").exists())

    def test_local_origin_keeps_auth_and_rejects_other_origins(self) -> None:
        """Allow only the chosen Vite origin; a CORS permission never replaces the token."""
        with tempfile.TemporaryDirectory() as temporary:
            app = create_app(Path(temporary), 'dev-token', ROOT, sys.executable, 'http://127.0.0.1:5173')
            with TestClient(app) as client:
                headers = {'Origin': 'http://127.0.0.1:5173', 'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Headers': 'authorization,content-type'}
                result = client.options('/runs', headers=headers)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.headers['access-control-allow-origin'], headers['Origin'])
                self.assertEqual(client.get('/health', headers={'Origin': headers['Origin']}).status_code, 401)
                result = client.get('/health', headers={'Origin': headers['Origin'], 'Authorization': 'Bearer dev-token'})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.headers['access-control-allow-origin'], headers['Origin'])
                for origin in ('http://127.0.0.1:5174', 'https://example.com', 'null'):
                    denied = client.options('/runs', headers={**headers, 'Origin': origin})
                    self.assertEqual(denied.status_code, 400)
                    self.assertNotIn('access-control-allow-origin', denied.headers)

    def test_regular_mode_has_no_cors_allowance(self) -> None:
        """Built-asset startup remains same-origin even when a page supplies an Origin header."""
        with tempfile.TemporaryDirectory() as temporary:
            with TestClient(create_app(Path(temporary), 'token', ROOT, sys.executable)) as client:
                result = client.get('/health', headers={'Origin': 'http://127.0.0.1:5173', 'Authorization': 'Bearer token'})
                self.assertEqual(result.status_code, 200)
                self.assertNotIn('access-control-allow-origin', result.headers)

    def test_invalid_origin_fails_before_storage_initialization(self) -> None:
        """Reject public hosts, credentials and URL paths instead of broadening development permissions."""
        with tempfile.TemporaryDirectory() as temporary:
            for origin in ('https://127.0.0.1:5173', 'http://localhost:5173', 'http://example.com:5173', 'http://127.0.0.1', 'http://user@127.0.0.1:5173', 'http://127.0.0.1:5173/path', 'http://127.0.0.1:5173?x=1'):
                with self.assertRaises(ValueError):
                    create_app(Path(temporary), 'token', ROOT, sys.executable, origin)
            self.assertFalse((Path(temporary) / 'raven-watcher.sqlite3').exists())

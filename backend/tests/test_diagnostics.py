"""Local diagnostics retention and task-safe development restart admission."""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.infrastructure.diagnostics import Diagnostics
from app.main import create_app
from app.modules.runs.service import RunManager

ROOT = Path(__file__).resolve().parents[2]


class DiagnosticTests(unittest.TestCase):
    """Keep error evidence useful without retaining private model payloads."""

    def test_retention_and_exception_privacy(self):
        """Delete the eighth calendar date and retain stack locations without exception text."""
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'RAVEN_DIAGNOSTIC_ROOT': temporary}):
            diagnostics = Diagnostics(Path(temporary))
            day = datetime.now(timezone.utc)
            old = diagnostics.folder / f'backend-123-{(day-timedelta(days=7)):%Y-%m-%d}-0.jsonl'
            valid = diagnostics.folder / f'backend-123-{(day-timedelta(days=6)):%Y-%m-%d}-0.jsonl'
            old.write_text('old'); valid.write_text('valid')
            diagnostics.cleanup()
            self.assertFalse(old.exists()); self.assertTrue(valid.exists())
            try:
                raise ValueError('private prompt and private API key')
            except ValueError as error:
                diagnostics.exception('test_failure', error, run_id='test-run')
            data = next(diagnostics.folder.glob(f'backend-{os.getpid()}-*.jsonl')).read_text(encoding='utf-8')
            self.assertNotIn('private prompt', data)
            record = json.loads(data)
            self.assertEqual(record['error_type'], 'ValueError')
            self.assertTrue(record['stack'])

    def test_restart_waits_for_followup_then_reserves_idle_backend(self):
        """Busy queries remain usable; acknowledged idle state rejects new writes until replacement."""
        captured = []
        def capture(*args, **kwargs):
            """Keep the real run manager available to hold one asynchronous test task."""
            manager = RunManager(*args, **kwargs); captured.append(manager); return manager
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'RAVEN_DEV_MANAGED': '1', 'RAVEN_DIAGNOSTIC_ROOT': temporary}), patch('app.main.RunManager', side_effect=capture):
            application = create_app(Path(temporary), 'test-token', ROOT, sys.executable)
            with TestClient(application, headers={'Authorization': 'Bearer test-token'}) as client:
                manager = captured[0]
                async def hold():
                    """Hold a follow-up owned by the live backend event loop."""
                    await asyncio.gather(*list(manager.knowledge.tasks.values()), return_exceptions=True)
                    manager.followups['test'] = asyncio.create_task(asyncio.sleep(3600))
                client.portal.call(hold)
                self.assertTrue(client.post('/diagnostics/restart').json()['busy'])
                self.assertEqual(client.post('/conversations', json={'title': 'Still usable'}).status_code, 200)
                async def release():
                    """Complete the held task before requesting the idle gate."""
                    task = manager.followups.pop('test'); task.cancel(); await asyncio.gather(task, return_exceptions=True)
                client.portal.call(release)
                self.assertFalse(client.post('/diagnostics/restart').json()['busy'])
                self.assertEqual(client.post('/conversations', json={'title': 'Blocked'}).status_code, 503)
                self.assertEqual(client.get('/health').status_code, 200)

    def test_restart_endpoint_is_not_available_in_normal_launch(self):
        """Release builds do not expose a development write gate."""
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'RAVEN_DEV_MANAGED': '', 'RAVEN_DIAGNOSTIC_ROOT': temporary}):
            application = create_app(Path(temporary), 'test-token', ROOT, sys.executable)
            with TestClient(application, headers={'Authorization': 'Bearer test-token'}) as client:
                self.assertEqual(client.post('/diagnostics/restart').status_code, 404)

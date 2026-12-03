"""Seven-day local lifecycle records; no prompts, tool arguments or provider payloads."""
import json
import os
import re
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path


class Diagnostics:
    """Bound each backend's structured log and clean expired dates on startup and hourly."""

    def __init__(self, directory: Path) -> None:
        """Keep diagnostics beside account data rather than watched application source."""
        self.folder = Path(os.environ.get('RAVEN_DIAGNOSTIC_ROOT', str(directory))) / 'logs'
        self.segment, self.day, self.checked = 0, '', 0.0
        self.cleanup()

    def cleanup(self) -> None:
        """Keep seven UTC calendar dates, including today; ignore unrelated files and links."""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            cutoff = (datetime.now(timezone.utc) - timedelta(days=6)).strftime('%Y-%m-%d')
            for item in self.folder.iterdir():
                match = re.fullmatch(r'backend-\d+-(\d{4}-\d{2}-\d{2})-\d+\.(?:jsonl|log)', item.name)
                if match and match[1] < cutoff and item.is_file() and not item.is_symlink():
                    item.unlink()
            self.checked = time.monotonic()
        except OSError:
            pass

    def write(self, event: str, **fields: object) -> None:
        """Write only caller-supplied lifecycle metadata with a two-megabyte file limit."""
        try:
            stamp = datetime.now(timezone.utc).isoformat()
            if self.day != stamp[:10]:
                self.day, self.segment = stamp[:10], 0
            if time.monotonic() - self.checked > 3600:
                self.cleanup()
            target = self.folder / f'backend-{os.getpid()}-{self.day}-{self.segment}.jsonl'
            if target.exists() and target.stat().st_size >= 2 * 1024 * 1024:
                self.segment = (self.segment + 1) % 4
                target = self.folder / f'backend-{os.getpid()}-{self.day}-{self.segment}.jsonl'
                target.write_text('', encoding='utf-8')
            with target.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'time': stamp, 'pid': os.getpid(), 'event': event, **fields}, ensure_ascii=False, default=str) + '\n')
        except OSError:
            pass

    def exception(self, event: str, error: BaseException, **fields: object) -> None:
        """Keep stack locations and exception type without exception payloads or source literals."""
        self.write(event, **fields, error_type=type(error).__name__, stack=[{'file': frame.filename, 'line': frame.lineno, 'function': frame.name} for frame in traceback.extract_tb(error.__traceback__)])

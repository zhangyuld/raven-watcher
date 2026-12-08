"""File operations shared by the version-setting and Android build commands."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def version_lock(root: Path) -> Iterator[None]:
    """Hold an OS-released lock while reading or updating release versions."""
    path = root / ".cache" / "release-version.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise OSError("无法锁定版本文件，请确认没有其他构建或版本设置正在运行。") from error
        yield


@contextmanager
def stage_file(path: Path, content: bytes) -> Iterator[Path]:
    """Prepare a replacement beside the destination for a single atomic write."""
    with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as temporary:
        staged = Path(temporary.name)
        try:
            temporary.write(content)
            temporary.close()
            staged.chmod(path.stat().st_mode)
            yield staged
        finally:
            temporary.close()
            staged.unlink(missing_ok=True)

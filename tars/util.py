"""Small shared helpers."""
import os
import tempfile


def temp_path(suffix: str, prefix: str = "tars_") -> str:
    """A fresh, private temp file path. Unlike tempfile.mktemp (deprecated:
    another process can claim the name between generation and use) the
    file is created atomically with mode 0600; callers overwrite it."""
    fd, path = tempfile.mkstemp(suffix=suffix, prefix=prefix)
    os.close(fd)
    return path


def discard(path: str | None):
    """Best-effort removal of a temp file; never raises."""
    if path:
        try:
            os.unlink(path)
        except OSError:
            pass


def nonempty(path: str | None) -> bool:
    """True if the file exists and has content - how producers that write
    into a pre-created temp file signal success."""
    try:
        return bool(path) and os.path.getsize(path) > 0
    except OSError:
        return False


def atomic_write_json(path, data, indent=None):
    """Crash-safe JSON save: write a sibling temp file, fsync it, then
    os.replace() it over the target. A power cut leaves either the old
    file or the new one - never a truncated one. The temp name is unique
    per process+thread, so concurrent saves can't interleave."""
    import json
    import threading
    from pathlib import Path
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=indent, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        discard(str(tmp))
        raise


def read_json(path, default):
    """Load JSON. Missing file -> default. Corrupt file -> renamed aside to
    '<name>.corrupt-<unix time>' and default returned, so the next save
    cannot silently overwrite the only copy of the data."""
    import json
    import logging
    import time
    from pathlib import Path
    path = Path(path)
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        bad = path.with_name(f"{path.name}.corrupt-{int(time.time())}")
        try:
            os.replace(path, bad)
            where = f"moved to {bad.name}"
        except OSError:
            where = "could not be moved aside"
        logging.getLogger("tars.util").warning(
            "%s is unreadable (%s); %s - starting from defaults", path.name, e, where)
        return default

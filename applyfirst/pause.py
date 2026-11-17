"""The V1 on/off switch, shared by V1 and Agad.

The switch is one small file. When it exists, V1 is off: it keeps checking onlinejobs.ph so
it stays up to date, but it sends no emails and makes no AI calls. Agad's owner page creates
or deletes the file. No path set means the switch does not exist and V1 is always on.
"""

from __future__ import annotations

from pathlib import Path


def is_paused(path: str | None) -> bool:
    """True when the switch file exists. Never raises, so a cycle cannot break on it."""
    if not path:
        return False
    try:
        return Path(path).exists()
    except OSError:
        return False


def set_paused(path: str, paused: bool) -> None:
    """Turn V1 off (create the file) or back on (delete it)."""
    p = Path(path)
    if paused:
        p.write_text("off\n", encoding="utf-8")
    else:
        p.unlink(missing_ok=True)

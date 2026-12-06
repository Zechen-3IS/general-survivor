"""球员头像落盘工具。"""

from __future__ import annotations

import subprocess
from pathlib import Path


def save_image(raw: bytes, dest: Path) -> bool:
    if not raw or len(raw) < 200:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp.png")
    tmp.write_bytes(raw)
    try:
        subprocess.run(
            ["sips", "-Z", "256", str(tmp), "--out", str(dest)],
            check=True,
            capture_output=True,
        )
        tmp.unlink(missing_ok=True)
        return dest.is_file() and dest.stat().st_size > 200
    except Exception:
        try:
            dest.write_bytes(raw)
            tmp.unlink(missing_ok=True)
            return True
        except Exception:
            tmp.unlink(missing_ok=True)
            return False

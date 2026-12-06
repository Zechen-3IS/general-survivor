"""【已废弃】请使用 scripts.sync_qiu_photos（仅丘网头像源）。"""

from __future__ import annotations

import sys


def main() -> None:
    print(
        "download_player_photos 已停用。请运行:\n"
        "  python -m scripts.sync_qiu_photos",
        file=sys.stderr,
    )
    raise SystemExit(1)


if __name__ == "__main__":
    main()

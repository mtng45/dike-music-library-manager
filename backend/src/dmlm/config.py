"""設定と DB 配置の安全チェック。"""

from __future__ import annotations

import os
from pathlib import Path

DB_ENV_VAR = "DMLM_DB_PATH"

# macOS の慣習に従いアプリデータ領域に置く。リポジトリ内に置かないのは、
# 実ライブラリのパス一覧（=個人情報）を誤ってコミットしないため。
DEFAULT_DB_PATH = Path.home() / "Library" / "Application Support" / "dmlm" / "dmlm.sqlite3"

FORBIDDEN_DB_PREFIXES: tuple[Path, ...] = (Path("/Volumes"),)


class UnsafeDbPathError(ValueError):
    pass


def resolve_db_path(cli_value: str | None = None) -> Path:
    raw = cli_value or os.environ.get(DB_ENV_VAR)
    return Path(raw).expanduser() if raw else DEFAULT_DB_PATH


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def validate_db_path(
    db_path: Path,
    scan_roots: tuple[Path, ...] = (),
    forbidden_prefixes: tuple[Path, ...] = FORBIDDEN_DB_PREFIXES,
) -> Path:
    """DB を外部ボリューム・スキャン対象内に置くことを拒否する。

    - NAS(SMB) 上の SQLite はロックが信頼できず破損しやすい（Notion 設計: SQLite は NAS に置かない）
    - スキャン対象内に置くと「読み取り専用」の前提が崩れ、自分自身を索引してしまう
    """
    p = Path(os.path.abspath(db_path.expanduser()))  # noqa: PTH100
    for prefix in forbidden_prefixes:
        if _is_within(p, prefix):
            raise UnsafeDbPathError(f"database must not be placed under {prefix}: {p}")
    for root in scan_roots:
        if _is_within(p, Path(os.path.abspath(root))):  # noqa: PTH100
            raise UnsafeDbPathError(f"database must not be placed inside a scan root: {p}")
    return p

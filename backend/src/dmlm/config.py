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
    """DB を外部ボリューム・スキャン対象内に置くことを拒否し、検査済みの実パスを返す。

    - NAS(SMB) 上の SQLite はロックが信頼できず破損しやすい（Notion 設計: SQLite は NAS に置かない）
    - スキャン対象内に置くと「読み取り専用」の前提が崩れ、自分自身を索引してしまう

    比較は両辺とも resolve() した実パスで行う。abspath() は文字列を整えるだけで
    シンボリックリンクを辿らないため、`~/state -> /Volumes/NAS` のようなリンク経由の
    パスが素通りしてしまう。返り値も解決済みパスにして、SQLite が検査したのと同じ
    実体を開くようにする（呼び出し側で元のリンク付きパスを使い直さないこと）。
    """
    p = _real(db_path)
    for prefix in forbidden_prefixes:
        if _is_within(p, _real(prefix)):
            raise UnsafeDbPathError(f"database must not be placed under {prefix}: {p}")
    for root in scan_roots:
        if _is_within(p, _real(root)):
            raise UnsafeDbPathError(f"database must not be placed inside a scan root: {p}")
    return p


def _real(path: Path) -> Path:
    # strict=False: DB ファイルや親ディレクトリが未作成（初回起動）でも、存在する部分の
    # リンクは解決される。存在しない末尾はそのまま連結されるだけなので安全側に倒れる。
    return path.expanduser().resolve(strict=False)

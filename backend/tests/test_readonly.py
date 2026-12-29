"""読み取り専用保証の回帰テスト。

スキャン前後でライブラリの「名前・内容・サイズ・mtime」が1バイトも変わらないことを確認する。
安全要件の中核なので、実装を変えても必ずこのテストが通る状態を保つ。
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from dmlm.scanner.service import run_scan

Snapshot = dict[str, tuple[str, int, int]]


def snapshot(root: Path) -> Snapshot:
    out: Snapshot = {}
    for p in sorted(root.rglob("*")):
        st = p.lstat()
        digest = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
        out[str(p.relative_to(root))] = (digest, st.st_size, st.st_mtime_ns)
    return out


def test_scan_does_not_modify_library(conn: sqlite3.Connection, library: Path) -> None:
    before = snapshot(library)
    run_scan(conn, "ssd", library)
    run_scan(conn, "ssd", library)
    assert snapshot(library) == before


def test_scan_creates_nothing_inside_root(conn: sqlite3.Connection, library: Path) -> None:
    names_before = {p.name for p in library.rglob("*")}
    run_scan(conn, "ssd", library)
    assert {p.name for p in library.rglob("*")} == names_before

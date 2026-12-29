"""同一ルートの同時スキャンと、running の扱い（PR #1 レビュー指摘）。

修正前は、2つ目のスキャンが実行中の1つ目を aborted にし、その後1つ目が
completed で上書きしていた（aborted → completed という不正な遷移）。
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from dmlm.cli import main
from dmlm.scanner.service import ScanInProgressError, root_lock_path, run_scan
from dmlm.scanner.walker import DirIdentity, WalkEvent, walk
from dmlm.storage import db
from dmlm.storage.lock import LockHeldError, exclusive_lock


def fixed_clock() -> str:
    return "2026-12-29T00:00:00+00:00"


def _statuses(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    return [(r[0], r[1]) for r in conn.execute("SELECT id, status FROM scan_runs ORDER BY id")]


def _db_file(conn: sqlite3.Connection) -> Path:
    return Path(conn.execute("PRAGMA database_list").fetchone()[2])


def test_second_scan_for_same_root_is_refused_while_first_is_running(
    conn: sqlite3.Connection, library: Path
) -> None:
    refused: list[ScanInProgressError] = []

    def walker_that_starts_second_scan(
        root: str, expected: DirIdentity | None
    ) -> Iterator[WalkEvent]:
        yield from walk(root, expected)
        other = db.connect(_db_file(conn))  # 別プロセスの CLI と同じく、別の接続から開始する
        try:
            run_scan(other, "ssd", library, clock=fixed_clock)
        except ScanInProgressError as exc:
            refused.append(exc)
        finally:
            other.close()

    out = run_scan(conn, "ssd", library, clock=fixed_clock, walker=walker_that_starts_second_scan)

    assert len(refused) == 1
    assert out.status == "completed"
    # 2つ目は実行記録を作らず、1つ目は aborted にされていない
    assert _statuses(conn) == [(out.scan_id, "completed")]


def test_scans_for_different_roots_do_not_block_each_other(
    conn: sqlite3.Connection, library: Path
) -> None:
    def walker_that_scans_other_root(
        root: str, expected: DirIdentity | None
    ) -> Iterator[WalkEvent]:
        yield from walk(root, expected)
        other = db.connect(_db_file(conn))
        try:
            assert run_scan(other, "nas", library, clock=fixed_clock).status == "completed"
        finally:
            other.close()

    out = run_scan(conn, "ssd", library, clock=fixed_clock, walker=walker_that_scans_other_root)
    assert out.status == "completed"


# 別プロセスがロックを保持している状況を作る。ロックを取得したら "locked" を出力し、
# 標準入力が閉じられるまで待つ（= テスト側が kill するまで所有者として生き続ける）
_HOLDER = """
import sys
from pathlib import Path
from dmlm.storage.lock import exclusive_lock
with exclusive_lock(Path(sys.argv[1])):
    print("locked", flush=True)
    sys.stdin.read()
"""


def _start_lock_holder(lock_path: Path) -> subprocess.Popen[str]:
    proc = subprocess.Popen(  # noqa: S603 - 固定のスクリプトを自分の Python で実行するだけ
        [sys.executable, "-c", _HOLDER, str(lock_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == "locked"
    return proc


def test_running_run_is_aborted_only_after_its_owner_process_stops(
    conn: sqlite3.Connection, library: Path
) -> None:
    """ロックの保持者が生きている間は aborted にせず、プロセス終了後にだけ aborted にする。"""
    root_id = db.upsert_root(conn, "ssd", str(library), fixed_clock())
    orphan = db.start_run(conn, root_id, str(library), fixed_clock())  # 別プロセスの実行中の記録
    holder = _start_lock_holder(root_lock_path(conn, "ssd"))
    try:
        with pytest.raises(ScanInProgressError):
            run_scan(conn, "ssd", library, clock=fixed_clock)
        assert _statuses(conn) == [(orphan, "running")]
    finally:
        holder.kill()  # 異常終了でも OS がロックを解放する
        holder.wait()

    out = run_scan(conn, "ssd", library, clock=fixed_clock)
    assert _statuses(conn) == [(orphan, "aborted"), (out.scan_id, "completed")]


def test_finish_run_never_overwrites_a_terminal_status(conn: sqlite3.Connection) -> None:
    root_id = db.upsert_root(conn, "ssd", "/x", fixed_clock())
    scan_id = db.start_run(conn, root_id, "/x", fixed_clock())
    assert db.finish_run(conn, scan_id, "aborted", fixed_clock(), "stale")
    assert not db.finish_run(conn, scan_id, "completed", fixed_clock())
    assert _statuses(conn) == [(scan_id, "aborted")]


def test_exclusive_lock_is_reacquirable_after_release(tmp_path: Path) -> None:
    lock = tmp_path / "x.lock"
    # 保持中に同じパスを別のオープンでロックすると失敗する（同一プロセス内でも排他）
    with exclusive_lock(lock), pytest.raises(LockHeldError), exclusive_lock(lock):
        pass
    with exclusive_lock(lock):
        pass


def test_cli_exits_3_when_scan_is_already_running(
    tmp_path: Path, library: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "state" / "dmlm.sqlite3"
    conn = db.connect(db_path)
    try:
        lock_path = root_lock_path(conn, "ssd")
    finally:
        conn.close()

    with exclusive_lock(lock_path):
        code = main(["--db", str(db_path), "scan", "--label", "ssd", "--root", str(library)])
    assert code == 3
    assert "already running" in capsys.readouterr().err

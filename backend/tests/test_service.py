from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from dmlm.scanner.preflight import PreflightResult, check_root
from dmlm.scanner.service import run_scan
from dmlm.scanner.walker import DirIdentity, ScanErrorEvent, WalkEvent, walk
from dmlm.storage import db


def fixed_clock() -> str:
    return "2026-12-29T00:00:00+00:00"


def test_completed_scan_is_summarized(conn: sqlite3.Connection, library: Path) -> None:
    out = run_scan(conn, "ssd", library, clock=fixed_clock)
    assert out.status == "completed"

    run = db.latest_completed_run(conn, "ssd")
    assert run is not None
    s = db.summarize(conn, run)
    assert s.audio_files == 6
    assert s.audio_bytes == 100 + 150 + 500 + 400 + 800 + 250
    assert s.audio_by_extension == {"aif": 1, "aiff": 1, "m4a": 1, "mp3": 2, "wav": 1}
    assert s.other_files == 2  # cover.jpg, README
    assert s.excluded == {"apple_double": 1, "hidden": 1, "nas_system": 2}
    assert s.error_count == 0


def test_preflight_failure_records_failed_run_without_entries(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    out = run_scan(conn, "ssd", tmp_path / "missing", clock=fixed_clock)
    assert out.status == "failed"
    assert out.message and "preflight failed" in out.message
    assert db.latest_completed_run(conn, "ssd") is None
    n = conn.execute("SELECT COUNT(*) FROM scan_entries").fetchone()[0]
    assert n == 0


def test_failed_scan_does_not_replace_last_completed(
    conn: sqlite3.Connection, library: Path, tmp_path: Path
) -> None:
    """未接続時のスキャン失敗で、前回の完了結果が「最新」から外れないこと。"""
    first = run_scan(conn, "ssd", library, clock=fixed_clock)
    run_scan(conn, "ssd", tmp_path / "unplugged", clock=fixed_clock)
    latest = db.latest_completed_run(conn, "ssd")
    assert latest is not None and latest.id == first.scan_id


def test_volume_lost_during_scan_is_not_trusted(conn: sqlite3.Connection, library: Path) -> None:
    calls = iter([True, False])

    def flaky(root: Path) -> PreflightResult:
        ok = next(calls)
        base = check_root(root)
        return base if ok else PreflightResult(False, base.root, None, ("volume disappeared",))

    out = run_scan(conn, "ssd", library, clock=fixed_clock, preflight=flaky)
    assert out.status == "failed"
    assert out.message and "volume disappeared" in out.message


def test_root_unreadable_is_not_completed(conn: sqlite3.Connection, library: Path) -> None:
    def broken(_root: str, _expected: DirIdentity | None) -> Iterator[WalkEvent]:
        yield ScanErrorEvent("", 13, "Permission denied")

    out = run_scan(conn, "ssd", library, clock=fixed_clock, walker=broken)
    assert out.status == "failed"


def test_partial_errors_still_complete(conn: sqlite3.Connection, library: Path) -> None:
    def some_errors(root: str, expected: DirIdentity | None) -> Iterator[WalkEvent]:
        yield from walk(root, expected)
        yield ScanErrorEvent("Artist B", 13, "Permission denied")

    out = run_scan(conn, "ssd", library, clock=fixed_clock, walker=some_errors)
    assert (out.status, out.errors) == ("completed", 1)


def test_unexpected_exception_marks_failed_and_reraises(
    conn: sqlite3.Connection, library: Path
) -> None:
    def explode(_root: str, _expected: DirIdentity | None) -> Iterator[WalkEvent]:
        raise RuntimeError("boom")
        yield  # pragma: no cover

    with pytest.raises(RuntimeError):
        run_scan(conn, "ssd", library, clock=fixed_clock, walker=explode)
    (status, msg) = conn.execute("SELECT status, error_message FROM scan_runs").fetchone()
    assert status == "failed" and "boom" in msg


def test_stale_running_run_is_aborted(conn: sqlite3.Connection, library: Path) -> None:
    root_id = db.upsert_root(conn, "ssd", str(library), fixed_clock())
    stale = db.start_run(conn, root_id, str(library), fixed_clock())
    run_scan(conn, "ssd", library, clock=fixed_clock)
    status = conn.execute("SELECT status FROM scan_runs WHERE id = ?", (stale,)).fetchone()[0]
    assert status == "aborted"


def test_batches_larger_than_batch_size(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dmlm.scanner.service.BATCH_SIZE", 3)
    lib = tmp_path / "many"
    lib.mkdir()
    for i in range(10):
        (lib / f"{i:02}.mp3").write_bytes(b"1")
    out = run_scan(conn, "ssd", lib, clock=fixed_clock)
    assert out.entries == 10


def test_stale_volume_via_symlink_never_becomes_completed_empty_scan(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """未接続 SSD の空ディレクトリをリンク経由で指定しても、0件の completed を作らない。"""
    fake_volumes = tmp_path / "Volumes"
    (fake_volumes / "SSD" / "Music").mkdir(parents=True)
    (tmp_path / "ssd").symlink_to(fake_volumes / "SSD", target_is_directory=True)

    out = run_scan(
        conn,
        "ssd",
        tmp_path / "ssd" / "Music",
        clock=fixed_clock,
        preflight=lambda r: check_root(r, volumes_dir=fake_volumes),
    )
    assert out.status == "failed"
    assert db.latest_completed_run(conn, "ssd") is None


# ---- ルートの差し替え（preflight と walker の間 / 走査中） --------------------------


def _replace_with_empty_dir(library: Path, tmp_path: Path) -> None:
    """同じパスに空ディレクトリを置く。SSD 未接続時に残る空ディレクトリと同じ状況。"""
    library.rename(tmp_path / "moved-away")
    library.mkdir()


def test_root_replaced_between_preflight_and_walk_is_not_completed(
    conn: sqlite3.Connection, library: Path, tmp_path: Path
) -> None:
    calls = 0

    def swap_after_first_check(root: Path) -> PreflightResult:
        nonlocal calls
        result = check_root(root)
        calls += 1
        if calls == 1:
            _replace_with_empty_dir(library, tmp_path)
        return result

    out = run_scan(conn, "ssd", library, clock=fixed_clock, preflight=swap_after_first_check)
    assert out.status == "failed"
    assert out.message and "root changed after preflight" in out.message
    assert out.entries == 0
    assert db.latest_completed_run(conn, "ssd") is None


def test_root_replaced_during_walk_is_not_completed(
    conn: sqlite3.Connection, library: Path, tmp_path: Path
) -> None:
    def walk_then_swap(root: str, expected: DirIdentity | None) -> Iterator[WalkEvent]:
        yield from walk(root, expected)
        _replace_with_empty_dir(library, tmp_path)

    out = run_scan(conn, "ssd", library, clock=fixed_clock, walker=walk_then_swap)
    assert out.status == "failed"
    assert out.message and "root changed during scan" in out.message
    assert db.latest_completed_run(conn, "ssd") is None


# ---- 相対パスのルート（PR #1 レビュー指摘） ----------------------------------------


def _recorded_paths(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    rows = conn.execute(
        "SELECT t.path, r.root_path FROM scan_runs r JOIN roots t ON t.id = r.root_id ORDER BY r.id"
    ).fetchall()
    return [(row[0], row[1]) for row in rows]


def test_relative_root_is_recorded_as_absolute(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """別のカレントディレクトリから `--root Music` で走査しても、記録が区別できること。"""
    for name in ("mac-a", "mac-b"):
        (tmp_path / name / "Music").mkdir(parents=True)

    monkeypatch.chdir(tmp_path / "mac-a")
    run_scan(conn, "lib-a", Path("Music"), clock=fixed_clock)
    monkeypatch.chdir(tmp_path / "mac-b")
    run_scan(conn, "lib-b", Path("Music"), clock=fixed_clock)

    (a_path, a_run), (b_path, b_run) = _recorded_paths(conn)
    assert Path(a_run).is_absolute() and Path(b_run).is_absolute()
    assert a_run != b_run
    assert (a_path, b_path) == (a_run, b_run)


def test_relative_root_is_absolute_even_when_preflight_fails(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 失敗した実行も履歴として残るので、どこを見に行って失敗したのか分かる必要がある
    monkeypatch.chdir(tmp_path)
    out = run_scan(conn, "ssd", Path("missing/Music"), clock=fixed_clock)
    assert out.status == "failed"
    [(_, run_path)] = _recorded_paths(conn)
    assert Path(run_path).is_absolute()


# ---- preflight の例外で running を残さない（PR #1 Copilot 指摘 #2） -------------------


def _run_statuses(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT status FROM scan_runs ORDER BY id")]


def test_volume_vanishing_mid_preflight_fails_the_run(
    conn: sqlite3.Connection, vanishing_volume: tuple[Path, Path]
) -> None:
    volumes, root = vanishing_volume
    out = run_scan(
        conn,
        "ssd",
        root,
        clock=fixed_clock,
        preflight=lambda r: check_root(r, volumes_dir=volumes),
    )

    assert out.status == "failed"
    assert out.message and "root inspection failed" in out.message
    assert _run_statuses(conn) == ["failed"]


@pytest.mark.parametrize("failing_call", [1, 2], ids=["開始時の preflight", "終了時の preflight"])
def test_unexpected_preflight_error_marks_run_failed_and_reraises(
    conn: sqlite3.Connection, library: Path, failing_call: int
) -> None:
    calls = 0

    def exploding_preflight(root: Path) -> PreflightResult:
        nonlocal calls
        calls += 1
        if calls == failing_call:
            raise RuntimeError("boom in preflight")
        return check_root(root)

    with pytest.raises(RuntimeError, match="boom in preflight"):
        run_scan(conn, "ssd", library, clock=fixed_clock, preflight=exploding_preflight)

    (status, msg) = conn.execute("SELECT status, error_message FROM scan_runs").fetchone()
    assert status == "failed"
    assert "boom in preflight" in msg

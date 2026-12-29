"""スキャン実行のオーケストレーション。

walker（読む）と storage（記録する）をつなぐ唯一の場所。
状態遷移: preflight 失敗 → failed / 走査中の致命的失敗 → failed / 終了時に再確認 OK → completed
completed 以外の実行結果は「比較に使わない」ことで、未接続・途中失敗を消失と誤認しない。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path

from dmlm.scanner.preflight import PreflightResult, check_root
from dmlm.scanner.walker import FileObserved, ScanErrorEvent, WalkEvent, walk
from dmlm.storage import db

BATCH_SIZE = 1000

Clock = Callable[[], str]
Preflight = Callable[[Path], PreflightResult]
Walker = Callable[[str], Iterable[WalkEvent]]


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True, slots=True)
class ScanOutcome:
    scan_id: int
    status: str
    entries: int
    errors: int
    message: str | None


def _batched(events: Iterable[WalkEvent], size: int) -> Iterator[list[WalkEvent]]:
    it = iter(events)
    while batch := list(islice(it, size)):
        yield batch


def run_scan(
    conn: sqlite3.Connection,
    label: str,
    root: Path,
    *,
    clock: Clock = utc_now,
    preflight: Preflight = check_root,
    walker: Walker = walk,
) -> ScanOutcome:
    """1ルートをスキャンして結果を記録する。

    clock / preflight / walker を注入可能にしているのは、時刻固定・未マウント再現・
    途中切断再現をテストで行うため（実ボリュームを抜き差しせずに検証できる）。
    """
    root_id = db.upsert_root(conn, label, str(root), clock())
    db.abort_stale_runs(conn, root_id, clock())
    scan_id = db.start_run(conn, root_id, str(root), clock())

    pre = preflight(root)
    if not pre.ok:
        msg = "preflight failed: " + "; ".join(pre.problems)
        db.finish_run(conn, scan_id, "failed", clock(), msg)
        return ScanOutcome(scan_id, "failed", 0, 0, msg)

    n_entries = n_errors = 0
    root_unreadable = False
    try:
        for batch in _batched(walker(str(pre.root)), BATCH_SIZE):
            files = [e for e in batch if isinstance(e, FileObserved)]
            errors = [e for e in batch if isinstance(e, ScanErrorEvent)]
            db.insert_entries(conn, scan_id, files)
            db.insert_errors(conn, scan_id, errors)
            n_entries += len(files)
            n_errors += len(errors)
            # ルート直下が読めない = 中身を何も信頼できないので完了扱いにしない
            root_unreadable = root_unreadable or any(e.rel_path == "" for e in errors)
    except Exception as exc:  # 予期しない失敗も必ず failed として記録してから再送出
        db.finish_run(conn, scan_id, "failed", clock(), f"{type(exc).__name__}: {exc}")
        raise

    # 走査中にボリュームが外れた可能性があるため、終了時にもう一度確認する
    post = preflight(root)
    if root_unreadable or not post.ok:
        reason = "root directory unreadable" if root_unreadable else "; ".join(post.problems)
        msg = f"scan not trusted: {reason}"
        db.finish_run(conn, scan_id, "failed", clock(), msg)
        return ScanOutcome(scan_id, "failed", n_entries, n_errors, msg)

    db.finish_run(conn, scan_id, "completed", clock())
    return ScanOutcome(scan_id, "completed", n_entries, n_errors, None)

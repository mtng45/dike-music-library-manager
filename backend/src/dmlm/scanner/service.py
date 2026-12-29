"""スキャン実行のオーケストレーション。

walker（読む）と storage（記録する）をつなぐ唯一の場所。
状態遷移: preflight 失敗 → failed / 走査中の致命的失敗 → failed / 終了時に再確認 OK → completed
completed 以外の実行結果は「比較に使わない」ことで、未接続・途中失敗を消失と誤認しない。
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path

from dmlm.scanner.preflight import PreflightResult, check_root
from dmlm.scanner.walker import DirIdentity, FileObserved, ScanErrorEvent, WalkEvent, walk
from dmlm.storage import db

BATCH_SIZE = 1000

Clock = Callable[[], str]
Preflight = Callable[[Path], PreflightResult]
# 第2引数は preflight が確認したルートの実体。walker はこれと照合してから走査する
Walker = Callable[[str, DirIdentity | None], Iterable[WalkEvent]]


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


def _untrusted_reason(
    root_error: str | None, pre: PreflightResult, post: PreflightResult
) -> str | None:
    """スキャン結果を completed として信頼できない理由。信頼できるなら None。"""
    if root_error is not None:
        return f"root directory not traversed: {root_error}"
    if not post.ok:
        return "; ".join(post.problems)
    # walker がルートを開いた後にパスごと差し替えられた場合、走査した実体と
    # 今そのパスにある実体が違う。どちらが「本物」か判断できないので信頼しない
    if post.identity != pre.identity:
        return "root changed during scan"
    return None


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
    # 保存より先に絶対パスへ正規化する。相対パスのまま保存すると、別のカレント
    # ディレクトリから `--root Music` で走査した別ライブラリが同じ root_path になり、
    # 過去のスナップショットがどこを指していたか分からなくなる。
    # resolve() ではなく abspath() にするのは、利用者が指定した場所（リンク経由なら
    # リンク側のパス）をそのまま記録するため。リンク解決後の実体は preflight が扱う。
    root = Path(os.path.abspath(root))  # noqa: PTH100
    root_id = db.upsert_root(conn, label, str(root), clock())
    db.abort_stale_runs(conn, root_id, clock())
    scan_id = db.start_run(conn, root_id, str(root), clock())

    pre = preflight(root)
    if not pre.ok:
        msg = "preflight failed: " + "; ".join(pre.problems)
        db.finish_run(conn, scan_id, "failed", clock(), msg)
        return ScanOutcome(scan_id, "failed", 0, 0, msg)

    n_entries = n_errors = 0
    root_error: str | None = None
    try:
        for batch in _batched(walker(str(pre.root), pre.identity), BATCH_SIZE):
            files = [e for e in batch if isinstance(e, FileObserved)]
            errors = [e for e in batch if isinstance(e, ScanErrorEvent)]
            db.insert_entries(conn, scan_id, files)
            db.insert_errors(conn, scan_id, errors)
            n_entries += len(files)
            n_errors += len(errors)
            # ルート直下が読めない・照合に失敗した = 中身を何も信頼できないので完了扱いにしない
            if root_error is None:
                root_error = next((e.message for e in errors if e.rel_path == ""), None)
    except Exception as exc:  # 予期しない失敗も必ず failed として記録してから再送出
        db.finish_run(conn, scan_id, "failed", clock(), f"{type(exc).__name__}: {exc}")
        raise

    # 走査中にボリュームが外れた・ルートが差し替えられた可能性があるため、終了時にも確認する
    post = preflight(root)
    reason = _untrusted_reason(root_error, pre, post)
    if reason is not None:
        msg = f"scan not trusted: {reason}"
        db.finish_run(conn, scan_id, "failed", clock(), msg)
        return ScanOutcome(scan_id, "failed", n_entries, n_errors, msg)

    db.finish_run(conn, scan_id, "completed", clock())
    return ScanOutcome(scan_id, "completed", n_entries, n_errors, None)

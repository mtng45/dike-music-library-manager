"""スキャン実行のオーケストレーション。

walker（読む）と storage（記録する）をつなぐ唯一の場所。
状態遷移: preflight 失敗 → failed / 走査中の致命的失敗 → failed / 終了時に再確認 OK → completed
completed 以外の実行結果は「比較に使わない」ことで、未接続・途中失敗を消失と誤認しない。
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path

from dmlm.scanner.preflight import PreflightResult, check_root
from dmlm.scanner.walker import DirIdentity, FileObserved, ScanErrorEvent, WalkEvent, walk
from dmlm.storage import db
from dmlm.storage.lock import LockHeldError, exclusive_lock

BATCH_SIZE = 1000

Clock = Callable[[], str]
Preflight = Callable[[Path], PreflightResult]
# 第2引数は preflight が確認したルートの実体。walker はこれと照合してから走査する
Walker = Callable[[str, DirIdentity | None], Iterable[WalkEvent]]


class ScanInProgressError(RuntimeError):
    """同じラベルのスキャンが別プロセス（または同一プロセス内の別接続）で実行中。"""


def root_lock_path(conn: sqlite3.Connection, label: str) -> Path:
    """ラベルごとのスキャンロックファイル。DB と同じローカルディレクトリに置く。

    ファイル名にラベルを直接使わないのは、`/` や `..` を含むラベルでも
    locks ディレクトリの外を指さないようにするため。
    """
    digest = hashlib.sha256(label.encode("utf-8")).hexdigest()[:32]
    return db.database_dir(conn) / "locks" / f"scan-{digest}.lock"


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

    同じラベルのスキャンはプロセス間ロックで直列化する。ロックを取れなければ
    ScanInProgressError を送出し、DB には何も書かない（実行記録も作らない）。
    """
    # 保存より先に絶対パスへ正規化する。相対パスのまま保存すると、別のカレント
    # ディレクトリから `--root Music` で走査した別ライブラリが同じ root_path になり、
    # 過去のスナップショットがどこを指していたか分からなくなる。
    # resolve() ではなく abspath() にするのは、利用者が指定した場所（リンク経由なら
    # リンク側のパス）をそのまま記録するため。リンク解決後の実体は preflight が扱う。
    root = Path(os.path.abspath(root))  # noqa: PTH100
    with ExitStack() as stack:
        # ロック取得だけを try で囲む。走査中に起きた別の LockHeldError を
        # 「実行中」と取り違えないため
        try:
            stack.enter_context(exclusive_lock(root_lock_path(conn, label)))
        except LockHeldError as exc:
            raise ScanInProgressError(f"a scan for '{label}' is already running") from exc
        return _run_locked(conn, label, root, clock=clock, preflight=preflight, walker=walker)
    raise AssertionError("unreachable")  # pragma: no cover - mypy に戻り値の網羅を示す


def _finish(
    conn: sqlite3.Connection, scan_id: int, status: str, now: str, msg: str | None = None
) -> None:
    """running から終了状態へ遷移させる。遷移できなければ不変条件違反として送出する。"""
    if not db.finish_run(conn, scan_id, status, now, msg):
        raise RuntimeError(f"scan run #{scan_id} is no longer running; refusing to overwrite")


def _run_locked(
    conn: sqlite3.Connection,
    label: str,
    root: Path,
    *,
    clock: Clock,
    preflight: Preflight,
    walker: Walker,
) -> ScanOutcome:
    """ロック保持下でのスキャン本体。"""
    root_id = db.upsert_root(conn, label, str(root), clock())
    # ロックを取れた = 同じラベルの以前の所有者は停止済み。残った running は孤児と確定できる
    db.abort_stale_runs(conn, root_id, clock())
    scan_id = db.start_run(conn, root_id, str(root), clock())
    try:
        return _scan(conn, scan_id, root, clock=clock, preflight=preflight, walker=walker)
    except Exception as exc:
        # preflight・走査・記録のどこで想定外の失敗が起きても running のまま残さない。
        # 以前は走査部分だけを囲んでいたため、preflight の例外で running が残っていた。
        # ここでは _finish を使わない: 遷移できなくても元の例外を隠さず送出したいため
        db.finish_run(conn, scan_id, "failed", clock(), f"{type(exc).__name__}: {exc}")
        raise


def _scan(
    conn: sqlite3.Connection,
    scan_id: int,
    root: Path,
    *,
    clock: Clock,
    preflight: Preflight,
    walker: Walker,
) -> ScanOutcome:
    """実行記録（running）作成後の本体。例外は呼び出し側が failed として記録する。"""
    pre = preflight(root)
    if not pre.ok:
        msg = "preflight failed: " + "; ".join(pre.problems)
        _finish(conn, scan_id, "failed", clock(), msg)
        return ScanOutcome(scan_id, "failed", 0, 0, msg)

    n_entries = n_errors = 0
    root_error: str | None = None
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

    # 走査中にボリュームが外れた・ルートが差し替えられた可能性があるため、終了時にも確認する
    post = preflight(root)
    reason = _untrusted_reason(root_error, pre, post)
    if reason is not None:
        msg = f"scan not trusted: {reason}"
        _finish(conn, scan_id, "failed", clock(), msg)
        return ScanOutcome(scan_id, "failed", n_entries, n_errors, msg)

    _finish(conn, scan_id, "completed", clock())
    return ScanOutcome(scan_id, "completed", n_entries, n_errors, None)

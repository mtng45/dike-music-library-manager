"""SQLite への接続と読み書き。

SQL はすべてこのモジュールに集約し、上位層は関数とデータクラスだけを扱う。
クエリは必ずプレースホルダを使う（パス名にクォート等が含まれても安全なように）。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from dmlm.scanner.walker import FileObserved, ScanErrorEvent

SCHEMA_VERSION = 1


def connect(db_path: Path) -> sqlite3.Connection:
    """DB を開き、スキーマを適用する。DB の親ディレクトリだけは作成する。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL: API が読んでいる最中でもスキャンが書き込めるようにする（ローカルディスク前提）
    conn.execute("PRAGMA journal_mode = WAL")
    apply_schema(conn)
    return conn


def apply_schema(conn: sqlite3.Connection) -> None:
    sql = resources.files("dmlm.storage").joinpath("schema.sql").read_text(encoding="utf-8")
    with conn:
        conn.executescript(sql)
        row = conn.execute("SELECT version FROM schema_version").fetchone()
        if row is None:
            conn.execute("INSERT INTO schema_version(version) VALUES (?)", (SCHEMA_VERSION,))
        elif row["version"] != SCHEMA_VERSION:
            raise RuntimeError(f"unsupported schema version {row['version']}")


# ---- roots ---------------------------------------------------------------


def upsert_root(conn: sqlite3.Connection, label: str, path: str, now: str) -> int:
    with conn:
        conn.execute(
            "INSERT INTO roots(label, path, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(label) DO UPDATE SET path = excluded.path",
            (label, path, now),
        )
    row = conn.execute("SELECT id FROM roots WHERE label = ?", (label,)).fetchone()
    return int(row["id"])


# ---- scan runs -----------------------------------------------------------


def database_dir(conn: sqlite3.Connection) -> Path:
    """接続している DB ファイルのディレクトリ。ロックファイルの置き場所に使う。"""
    row = conn.execute("PRAGMA database_list").fetchone()
    if row is None or not row["file"]:
        # メモリ DB ではプロセス間で共有するものが無く、ロックの置き場所も決まらない
        raise RuntimeError("scan requires a file-backed database")
    return Path(row["file"]).parent


def abort_stale_runs(conn: sqlite3.Connection, root_id: int, now: str) -> int:
    """所有者が停止済みの running を aborted にする。

    呼び出し側は、そのルートのスキャンロックを保持していること。running という状態だけでは
    「所有プロセスが終了した」とは言えない（実行中かもしれない）。ロックを取れたことが、
    以前の所有者が停止済みであることの根拠になる。
    """
    with conn:
        cur = conn.execute(
            "UPDATE scan_runs SET status = 'aborted', finished_at = ?, "
            "error_message = 'process ended before completion' "
            "WHERE root_id = ? AND status = 'running'",
            (now, root_id),
        )
    return cur.rowcount


def start_run(conn: sqlite3.Connection, root_id: int, root_path: str, now: str) -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO scan_runs(root_id, root_path, started_at, status) "
            "VALUES (?, ?, ?, 'running')",
            (root_id, root_path, now),
        )
    # assert は -O で消えるため、本番コードでは明示的に検査する
    if cur.lastrowid is None:
        raise RuntimeError("failed to create scan run")
    return cur.lastrowid


def finish_run(
    conn: sqlite3.Connection, scan_id: int, status: str, now: str, error_message: str | None = None
) -> bool:
    """running の実行を終了状態にする。更新できたら True。

    WHERE status = 'running' で、終了状態（completed / failed / aborted）の上書きを防ぐ。
    ロックで直列化していても、状態遷移の不変条件は DB 側でも守る（多層防御）。
    """
    with conn:
        cur = conn.execute(
            "UPDATE scan_runs SET status = ?, finished_at = ?, error_message = ? "
            "WHERE id = ? AND status = 'running'",
            (status, now, error_message, scan_id),
        )
    return cur.rowcount == 1


def insert_entries(conn: sqlite3.Connection, scan_id: int, entries: Iterable[FileObserved]) -> None:
    with conn:
        conn.executemany(
            "INSERT INTO scan_entries(scan_id, rel_path, kind, reason, extension, size, "
            "mtime_ns, is_dir) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    scan_id,
                    e.rel_path,
                    e.kind.value,
                    e.reason.value if e.reason else None,
                    e.extension,
                    e.size,
                    e.mtime_ns,
                    int(e.is_dir),
                )
                for e in entries
            ),
        )


def insert_errors(conn: sqlite3.Connection, scan_id: int, errors: Iterable[ScanErrorEvent]) -> None:
    with conn:
        conn.executemany(
            "INSERT INTO scan_errors(scan_id, rel_path, errno, message) VALUES (?, ?, ?, ?)",
            ((scan_id, e.rel_path, e.errno, e.message) for e in errors),
        )


# ---- read models ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RunInfo:
    id: int
    root_label: str
    root_path: str
    status: str
    started_at: str
    finished_at: str | None
    error_message: str | None


@dataclass(frozen=True, slots=True)
class ScanSummary:
    run: RunInfo
    audio_files: int
    audio_bytes: int
    other_files: int
    excluded: dict[str, int]  # reason -> count
    audio_by_extension: dict[str, int]
    error_count: int


def _run_from_row(row: sqlite3.Row) -> RunInfo:
    return RunInfo(
        id=row["id"],
        root_label=row["label"],
        root_path=row["root_path"],
        status=row["status"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        error_message=row["error_message"],
    )


_RUN_SELECT = (
    "SELECT r.id, t.label, r.root_path, r.status, r.started_at, r.finished_at, r.error_message "
    "FROM scan_runs r JOIN roots t ON t.id = r.root_id "
)


def list_runs(conn: sqlite3.Connection, limit: int = 50) -> list[RunInfo]:
    rows = conn.execute(_RUN_SELECT + "ORDER BY r.id DESC LIMIT ?", (limit,)).fetchall()
    return [_run_from_row(r) for r in rows]


def latest_completed_run(conn: sqlite3.Connection, label: str) -> RunInfo | None:
    row = conn.execute(
        _RUN_SELECT + "WHERE t.label = ? AND r.status = 'completed' ORDER BY r.id DESC LIMIT 1",
        (label,),
    ).fetchone()
    return _run_from_row(row) if row else None


def summarize(conn: sqlite3.Connection, run: RunInfo) -> ScanSummary:
    sid = run.id
    audio = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(size), 0) AS b FROM scan_entries "
        "WHERE scan_id = ? AND kind = 'audio'",
        (sid,),
    ).fetchone()
    other = conn.execute(
        "SELECT COUNT(*) AS n FROM scan_entries WHERE scan_id = ? AND kind = 'other'",
        (sid,),
    ).fetchone()
    excluded = conn.execute(
        "SELECT reason, COUNT(*) AS n FROM scan_entries WHERE scan_id = ? AND kind = 'excluded' "
        "GROUP BY reason ORDER BY reason",
        (sid,),
    ).fetchall()
    by_ext = conn.execute(
        "SELECT extension, COUNT(*) AS n FROM scan_entries WHERE scan_id = ? AND kind = 'audio' "
        "GROUP BY extension ORDER BY n DESC, extension",
        (sid,),
    ).fetchall()
    errors = conn.execute(
        "SELECT COUNT(*) AS n FROM scan_errors WHERE scan_id = ?",
        (sid,),
    ).fetchone()
    return ScanSummary(
        run=run,
        audio_files=int(audio["n"]),
        audio_bytes=int(audio["b"]),
        other_files=int(other["n"]),
        excluded={str(r["reason"]): int(r["n"]) for r in excluded},
        audio_by_extension={str(r["extension"]): int(r["n"]) for r in by_ext},
        error_count=int(errors["n"]),
    )

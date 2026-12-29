"""コマンドライン入口。

argparse（標準ライブラリ）を使うのは、Phase 1 の CLI が小さく依存を増やす価値がないため。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from dmlm.config import UnsafeDbPathError, resolve_db_path, validate_db_path
from dmlm.scanner.service import ScanInProgressError, run_scan
from dmlm.storage import db


def _human_bytes(n: int) -> str:
    size = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"  # pragma: no cover - ループ内で必ず return する


def _cmd_scan(args: argparse.Namespace) -> int:
    root = Path(args.root)
    db_path = validate_db_path(resolve_db_path(args.db), (root,))
    conn = db.connect(db_path)
    try:
        outcome = run_scan(conn, args.label, root)
    except ScanInProgressError as exc:
        print(f"error: {exc}", file=sys.stderr)
        # 3 = 実行中で拒否。failed(2) と区別し、定期実行で「重複起動」を判別できるように
        return 3
    finally:
        conn.close()
    print(
        f"scan #{outcome.scan_id} [{outcome.status}] entries={outcome.entries} "
        f"errors={outcome.errors}"
    )
    if outcome.message:
        print(outcome.message, file=sys.stderr)
    # failed は終了コード 2: シェルスクリプトや将来の定期実行で検知できるように
    return 0 if outcome.status == "completed" else 2


def _cmd_summary(args: argparse.Namespace) -> int:
    conn = db.connect(validate_db_path(resolve_db_path(args.db)))
    try:
        run = db.latest_completed_run(conn, args.label)
        if run is None:
            print(f"no completed scan for '{args.label}'", file=sys.stderr)
            return 1
        s = db.summarize(conn, run)
    finally:
        conn.close()
    if args.json:
        print(json.dumps(asdict(s), ensure_ascii=False, indent=2))
        return 0
    print(f"root: {s.run.root_label}  scan #{s.run.id}  finished {s.run.finished_at}")
    print(f"audio: {s.audio_files} files, {_human_bytes(s.audio_bytes)}")
    for ext, n in s.audio_by_extension.items():
        print(f"  {ext:>5}: {n}")
    print(f"other: {s.other_files}  errors: {s.error_count}")
    for reason, n in s.excluded.items():
        print(f"  excluded {reason}: {n}")
    return 0


def _cmd_runs(args: argparse.Namespace) -> int:
    conn = db.connect(validate_db_path(resolve_db_path(args.db)))
    try:
        for r in db.list_runs(conn, args.limit):
            print(
                f"#{r.id} {r.root_label} {r.status} {r.started_at} {r.error_message or ''}".rstrip()
            )
    finally:
        conn.close()
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn  # serve 以外では読み込まない（起動を軽くする）

    from dmlm.api.app import create_app

    app = create_app(validate_db_path(resolve_db_path(args.db)))
    # host は固定。外部公開オプションをあえて用意しない
    uvicorn.run(app, host="127.0.0.1", port=args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dmlm", description="DIKE Music Library Manager (read-only)")
    p.add_argument("--db", help="SQLite path (default: ~/Library/Application Support/dmlm/)")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("scan", help="read-only scan of a library root")
    s.add_argument("--label", required=True, help="root label, e.g. ssd / nas")
    s.add_argument("--root", required=True, help="directory to scan")
    s.set_defaults(func=_cmd_scan)

    m = sub.add_parser("summary", help="summary of the latest completed scan")
    m.add_argument("--label", required=True)
    m.add_argument("--json", action="store_true")
    m.set_defaults(func=_cmd_summary)

    r = sub.add_parser("runs", help="list scan runs")
    r.add_argument("--limit", type=int, default=20)
    r.set_defaults(func=_cmd_runs)

    v = sub.add_parser("serve", help="start the read-only API on 127.0.0.1")
    v.add_argument("--port", type=int, default=8765)
    v.set_defaults(func=_cmd_serve)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        code: int = args.func(args)
    except UnsafeDbPathError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return code


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

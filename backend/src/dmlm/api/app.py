"""localhost 限定の読み取り専用 API。

Phase 1 では GET のみ提供し、スキャン起動も API からはできない（CLI のみ）。
ブラウザ経由で実ファイル操作が起動される経路を、最初から作らないため。

DB 接続の扱い:
接続の生成・クエリ・クローズは、必ず1つのエンドポイント関数の中で完結させる。
FastAPI は同期の依存性（Depends の yield 前後）とエンドポイント本体を別々の
スレッドプール呼び出しで実行するため、依存性で開いた接続をエンドポイントで使うと
スレッドがずれ、sqlite3 の check_same_thread により ProgrammingError になる。
同期エンドポイントの本体は1回のスレッドプール呼び出しで実行されるので、この中に
閉じ込めれば同一スレッドが保証される。check_same_thread=False で回避しないのは、
将来誤って接続を共有したときに、この検査で検出できるようにするため。
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from dmlm.storage import db

# DNS rebinding 対策: 悪意あるサイトが自ドメインを 127.0.0.1 に向けても Host ヘッダで弾く
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]


def create_app(db_path: Path) -> FastAPI:
    app = FastAPI(title="DMLM API", version="0.1.0")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

    def open_conn() -> closing[sqlite3.Connection]:
        # sqlite3.Connection の with は「トランザクション」であって close しないため、
        # closing() で包んで with を抜けたら確実に閉じる
        return closing(db.connect(db_path))

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "mode": "read-only"}

    @app.get("/api/runs")
    def runs(limit: int = 50) -> list[dict[str, Any]]:
        with open_conn() as conn:
            return [asdict(r) for r in db.list_runs(conn, min(max(limit, 1), 500))]

    @app.get("/api/roots/{label}/summary")
    def summary(label: str) -> dict[str, Any]:
        with open_conn() as conn:
            run = db.latest_completed_run(conn, label)
            if run is None:
                raise HTTPException(404, "no completed scan for this root")
            return asdict(db.summarize(conn, run))

    return app

"""localhost 限定の読み取り専用 API。

Phase 1 では GET のみ提供し、スキャン起動も API からはできない（CLI のみ）。
ブラウザ経由で実ファイル操作が起動される経路を、最初から作らないため。
"""

# 注意: このモジュールでは `from __future__ import annotations` を使わない。
# 注釈が文字列化されると、create_app 内ローカルの `Conn` を FastAPI が解決できず
# 依存性ではなくクエリパラメータとして扱ってしまう（422 になる）。
import sqlite3
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from dmlm.storage import db

# DNS rebinding 対策: 悪意あるサイトが自ドメインを 127.0.0.1 に向けても Host ヘッダで弾く
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]


def create_app(db_path: Path) -> FastAPI:
    app = FastAPI(title="DMLM API", version="0.1.0")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

    def get_conn() -> Iterator[sqlite3.Connection]:
        # sqlite3.Connection はスレッド間共有できないため、リクエストごとに開閉する
        conn = db.connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    Conn = Annotated[sqlite3.Connection, Depends(get_conn)]

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "mode": "read-only"}

    @app.get("/api/runs")
    def runs(conn: Conn, limit: int = 50) -> list[dict[str, Any]]:
        return [asdict(r) for r in db.list_runs(conn, min(max(limit, 1), 500))]

    @app.get("/api/roots/{label}/summary")
    def summary(label: str, conn: Conn) -> dict[str, Any]:
        run = db.latest_completed_run(conn, label)
        if run is None:
            raise HTTPException(404, "no completed scan for this root")
        return asdict(db.summarize(conn, run))

    return app

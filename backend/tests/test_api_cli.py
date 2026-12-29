from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dmlm.api.app import create_app
from dmlm.cli import main


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "state" / "dmlm.sqlite3"


def _client(db_path: Path) -> TestClient:
    # TrustedHostMiddleware を通すため、Host を localhost にする
    return TestClient(create_app(db_path), base_url="http://localhost")


def test_cli_scan_then_summary(
    db_path: Path, library: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--db", str(db_path), "scan", "--label", "ssd", "--root", str(library)]) == 0
    capsys.readouterr()
    assert main(["--db", str(db_path), "summary", "--label", "ssd", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["audio_files"] == 6


def test_cli_failed_scan_exit_code(db_path: Path, tmp_path: Path) -> None:
    code = main(
        ["--db", str(db_path), "scan", "--label", "ssd", "--root", str(tmp_path / "missing")]
    )
    assert code == 2


def test_cli_rejects_db_inside_root(library: Path) -> None:
    code = main(["--db", str(library / "x.db"), "scan", "--label", "ssd", "--root", str(library)])
    assert code == 1
    assert not (library / "x.db").exists()


def test_api_health_and_summary(db_path: Path, library: Path) -> None:
    client = _client(db_path)
    assert client.get("/api/health").json() == {"status": "ok", "mode": "read-only"}
    assert client.get("/api/roots/ssd/summary").status_code == 404

    main(["--db", str(db_path), "scan", "--label", "ssd", "--root", str(library)])
    body = client.get("/api/roots/ssd/summary").json()
    assert body["audio_files"] == 6
    assert body["run"]["status"] == "completed"
    assert client.get("/api/runs").json()[0]["root_label"] == "ssd"


def test_api_rejects_foreign_host(db_path: Path) -> None:
    client = TestClient(create_app(db_path), base_url="http://evil.example")
    assert client.get("/api/health").status_code == 400


def test_api_has_no_write_endpoints(db_path: Path) -> None:
    app = create_app(db_path)
    methods = {m for r in app.routes for m in getattr(r, "methods", set())}
    assert methods <= {"GET", "HEAD"}


def test_cli_relative_root_is_recorded_as_absolute(
    db_path: Path,
    library: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(library.parent)
    assert main(["--db", str(db_path), "scan", "--label", "ssd", "--root", library.name]) == 0
    capsys.readouterr()
    main(["--db", str(db_path), "summary", "--label", "ssd", "--json"])
    root_path = json.loads(capsys.readouterr().out)["run"]["root_path"]
    assert Path(root_path).is_absolute()


def test_api_handles_concurrent_requests(db_path: Path, library: Path) -> None:
    """接続の生成・クエリ・クローズが別スレッドに分かれると ProgrammingError になる（PR #1 指摘）。

    FastAPI は同期の依存性とエンドポイントを別々のスレッドプール呼び出しで実行するため、
    並行リクエストを流すとスレッドがずれる。修正前は 400 件中ほぼ全件が失敗していた。
    """
    main(["--db", str(db_path), "scan", "--label", "ssd", "--root", str(library)])
    client = _client(db_path)

    def call(path: str) -> int:
        # TestClient の型情報が不完全で status_code が Any になるため、int に確定させる
        return int(client.get(path).status_code)

    paths = ["/api/roots/ssd/summary", "/api/runs"] * 100
    with client, ThreadPoolExecutor(max_workers=16) as pool:
        codes = list(pool.map(call, paths))
    assert codes == [200] * len(paths)

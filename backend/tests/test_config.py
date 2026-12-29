from __future__ import annotations

from pathlib import Path

import pytest

from dmlm.config import (
    DEFAULT_DB_PATH,
    UnsafeDbPathError,
    resolve_db_path,
    validate_db_path,
)


def test_resolve_db_path_precedence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DMLM_DB_PATH", raising=False)
    assert resolve_db_path() == DEFAULT_DB_PATH
    monkeypatch.setenv("DMLM_DB_PATH", str(tmp_path / "env.db"))
    assert resolve_db_path() == tmp_path / "env.db"
    assert resolve_db_path(str(tmp_path / "cli.db")) == tmp_path / "cli.db"


def test_rejects_db_on_external_volume() -> None:
    with pytest.raises(UnsafeDbPathError):
        validate_db_path(Path("/Volumes/MusicLibrary/dmlm.sqlite3"))


def test_rejects_db_inside_scan_root(library: Path) -> None:
    with pytest.raises(UnsafeDbPathError):
        validate_db_path(library / "sub" / "dmlm.sqlite3", (library,))


def test_accepts_local_path(tmp_path: Path, library: Path) -> None:
    p = tmp_path / "state" / "db.sqlite3"
    assert validate_db_path(p, (library,)) == p.resolve()


# ---- シンボリックリンク経由の回避を防ぐ -------------------------------------------
# abspath() ではリンクを辿らず、以下はすべて素通りしていた（PR #1 レビュー指摘）。


def test_rejects_symlinked_dir_pointing_into_scan_root(tmp_path: Path, library: Path) -> None:
    state = tmp_path / "state"
    state.symlink_to(library / "Artist A", target_is_directory=True)
    with pytest.raises(UnsafeDbPathError, match="scan root"):
        validate_db_path(state / "dmlm.sqlite3", (library,))


def test_rejects_db_file_symlink_into_scan_root(tmp_path: Path, library: Path) -> None:
    link = tmp_path / "dmlm.sqlite3"
    link.symlink_to(library / "planted.sqlite3")  # リンク先が未作成でも解決される
    with pytest.raises(UnsafeDbPathError, match="scan root"):
        validate_db_path(link, (library,))


def test_rejects_symlinked_dir_pointing_into_forbidden_prefix(tmp_path: Path) -> None:
    volumes = tmp_path / "Volumes"
    (volumes / "NAS").mkdir(parents=True)
    state = tmp_path / "state"
    state.symlink_to(volumes / "NAS", target_is_directory=True)
    with pytest.raises(UnsafeDbPathError, match="must not be placed under"):
        validate_db_path(state / "dmlm.sqlite3", forbidden_prefixes=(volumes,))


def test_resolves_scan_root_given_via_symlink(tmp_path: Path, library: Path) -> None:
    root_link = tmp_path / "root-link"
    root_link.symlink_to(library, target_is_directory=True)
    with pytest.raises(UnsafeDbPathError, match="scan root"):
        validate_db_path(library / "dmlm.sqlite3", (root_link,))


def test_resolves_forbidden_prefix_given_via_symlink(tmp_path: Path) -> None:
    real = tmp_path / "real-volumes"
    real.mkdir()
    prefix_link = tmp_path / "Volumes"
    prefix_link.symlink_to(real, target_is_directory=True)
    with pytest.raises(UnsafeDbPathError):
        validate_db_path(real / "dmlm.sqlite3", forbidden_prefixes=(prefix_link,))


def test_returns_resolved_path(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert validate_db_path(link / "db.sqlite3") == real.resolve() / "db.sqlite3"

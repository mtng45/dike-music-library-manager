"""テスト共通 fixture。

実音源は一切使わず、tmp_path 上にダミーバイトでライブラリ構造を再現する。
Phase 1 は中身を読まないので、拡張子とサイズがあれば十分。
"""

from __future__ import annotations

import errno
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from dmlm.storage import db

# (相対パス, サイズ)。Notion に記録された実ライブラリの特徴（AppleDouble・#recycle・
# 大文字拡張子・日本語名）を、匿名化したダミー名で再現している。
FIXTURE_FILES: tuple[tuple[str, int], ...] = (
    ("Artist A/Album 1/01 Track.mp3", 100),
    ("Artist A/Album 1/02 Track.MP3", 150),
    ("Artist A/Album 1/._01 Track.mp3", 4),
    ("Artist A/Album 1/cover.jpg", 30),
    ("Artist B/Single.aiff", 500),
    ("Artist B/Single (Remix).aif", 400),
    ("Artist B/.DS_Store", 6),
    ("アーティストC/曲.wav", 800),
    ("Compilations/Mix.m4a", 250),
    ("#recycle/deleted.mp3", 999),
    ("@eaDir/thumb.jpg", 10),
    ("README", 3),
)


def build_library(root: Path) -> Path:
    for rel, size in FIXTURE_FILES:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\0" * size)
    return root


@pytest.fixture
def library(tmp_path: Path) -> Path:
    return build_library(tmp_path / "library")


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = db.connect(tmp_path / "state" / "dmlm.sqlite3")
    yield c
    c.close()


@pytest.fixture
def vanishing_volume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """確認の途中でボリュームが外れる状況。(volumes_dir, root) を返す。

    volumes 配下への最初の os.stat（存在確認）は成功し、以降は EIO で失敗させる。
    is_dir() は通ったが、st_dev 比較の時点でボリュームが外れた、という競合を再現する。
    os.path.isdir ではなく os.stat の回数で切り替えるのは、Python 3.12 の Path.is_dir() が
    os.path.isdir を経由せず os.stat を直接呼ぶため（3.12 / 3.14 のどちらでも再現させる）。
    マウントは再現できないので ismount は常に True にする。
    """
    volumes = tmp_path / "Volumes"
    root = volumes / "SSD" / "Music"
    root.mkdir(parents=True)

    real_stat = os.stat
    seen = {"n": 0}

    # os.stat の引数（dir_fd, follow_symlinks 等）はそのまま本物へ渡すだけなので Any で受ける
    def stat(path: str | os.PathLike[str], *args: Any, **kwargs: Any) -> os.stat_result:
        if str(path).startswith(str(volumes)):
            seen["n"] += 1
            if seen["n"] > 1:
                raise OSError(errno.EIO, "Input/output error", str(path))
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    monkeypatch.setattr(os.path, "ismount", lambda _p: True)
    return volumes, root

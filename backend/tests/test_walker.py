from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from dmlm.scanner.rules import EntryKind, ExcludeReason
from dmlm.scanner.walker import (
    ROOT_CHANGED_AFTER_PREFLIGHT,
    DirIdentity,
    FileObserved,
    ScanErrorEvent,
    WalkEvent,
    walk,
)


def _files(root: Path) -> dict[str, FileObserved]:
    return {e.rel_path: e for e in walk(str(root)) if isinstance(e, FileObserved)}


def test_classifies_fixture_library(library: Path) -> None:
    files = _files(library)
    audio = {p for p, e in files.items() if e.kind is EntryKind.AUDIO}
    assert audio == {
        "Artist A/Album 1/01 Track.mp3",
        "Artist A/Album 1/02 Track.MP3",
        "Artist B/Single.aiff",
        "Artist B/Single (Remix).aif",
        "アーティストC/曲.wav",
        "Compilations/Mix.m4a",
    }
    assert files["Artist A/Album 1/._01 Track.mp3"].reason is ExcludeReason.APPLE_DOUBLE
    assert files["Artist B/.DS_Store"].reason is ExcludeReason.HIDDEN
    assert files["Artist A/Album 1/02 Track.MP3"].extension == "mp3"
    assert files["Artist B/Single.aiff"].size == 500


def test_does_not_descend_into_nas_system_dirs(library: Path) -> None:
    files = _files(library)
    assert files["#recycle"].is_dir
    assert files["#recycle"].reason is ExcludeReason.NAS_SYSTEM
    assert not any(p.startswith("#recycle/") or p.startswith("@eaDir/") for p in files)


def test_does_not_follow_symlinks(library: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.mp3").write_bytes(b"x")
    (library / "link-dir").symlink_to(outside, target_is_directory=True)
    (library / "loop").symlink_to(library, target_is_directory=True)

    files = _files(library)
    assert files["link-dir"].reason is ExcludeReason.SYMLINK
    assert files["loop"].reason is ExcludeReason.SYMLINK
    assert not any("secret.mp3" in p for p in files)


def test_order_is_deterministic(library: Path) -> None:
    first = [e.rel_path for e in walk(str(library))]
    assert first == [e.rel_path for e in walk(str(library))]


def test_deep_nesting_does_not_recurse(tmp_path: Path) -> None:
    d = tmp_path / "deep"
    p = d
    for i in range(200):
        p = p / f"d{i}"
    p.mkdir(parents=True)
    (p / "x.mp3").write_bytes(b"1")
    assert sum(1 for e in walk(str(d)) if isinstance(e, FileObserved)) == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")
def test_unreadable_directory_is_reported_and_scan_continues(library: Path) -> None:
    locked = library / "Artist B"
    locked.chmod(0o000)
    try:
        events = list(walk(str(library)))
    finally:
        locked.chmod(0o755)
    errors = [e for e in events if isinstance(e, ScanErrorEvent)]
    assert [e.rel_path for e in errors] == ["Artist B"]
    assert any(isinstance(e, FileObserved) and e.rel_path == "Compilations/Mix.m4a" for e in events)


# ---- 走査中のすり替え（TOCTOU）（PR #1 レビュー指摘） ------------------------------
# 親を一覧した後、子ディレクトリを開く前にパスを差し替えられても、ルート外を読まないこと。


def _walk_and_swap_after(root: Path, trigger: str, swap: Callable[[], None]) -> list[WalkEvent]:
    """trigger のイベントを受け取った直後（= 親の一覧済み・子は未走査）に swap を実行する。"""
    events: list[WalkEvent] = []
    for e in walk(str(root)):
        events.append(e)
        if e.rel_path == trigger:
            swap()
    return events


def test_dir_swapped_for_symlink_during_walk_is_not_followed(library: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.mp3").write_bytes(b"x")

    def swap() -> None:
        (library / "Artist B").rename(tmp_path / "moved")
        (library / "Artist B").symlink_to(outside, target_is_directory=True)

    # README はルート直下で Artist B より後に一覧されるので、この時点で Artist B は積まれている
    events = _walk_and_swap_after(library, "README", swap)

    assert not any("secret" in e.rel_path for e in events)
    errors = [e for e in events if isinstance(e, ScanErrorEvent)]
    assert [e.rel_path for e in errors] == ["Artist B"]


def test_dir_swapped_for_another_directory_during_walk_is_not_traversed(
    library: Path, tmp_path: Path
) -> None:
    impostor = tmp_path / "impostor"
    impostor.mkdir()
    (impostor / "planted.mp3").write_bytes(b"x")

    def swap() -> None:
        (library / "Artist B").rename(tmp_path / "moved")
        impostor.rename(library / "Artist B")  # リンクではない別の実ディレクトリ

    events = _walk_and_swap_after(library, "README", swap)

    assert not any("planted" in e.rel_path for e in events)
    errors = [e for e in events if isinstance(e, ScanErrorEvent)]
    assert [e.rel_path for e in errors] == ["Artist B"]
    assert errors[0].message.startswith("directory changed during scan")


def test_root_replaced_by_symlink_is_not_followed(library: Path, tmp_path: Path) -> None:
    real = tmp_path / "real-lib"
    library.rename(real)
    library.symlink_to(real, target_is_directory=True)
    events = list(walk(str(library)))
    assert [type(e) for e in events] == [ScanErrorEvent]
    assert events[0].rel_path == ""


def _open_fd_count() -> int:
    # 計測自体も一時的に fd を1つ使うが、毎回同じなので差分比較には影響しない
    return sum(1 for _ in Path("/dev/fd").iterdir())


def test_no_fd_leak_after_full_or_abandoned_walk(library: Path) -> None:
    before = _open_fd_count()
    list(walk(str(library)))
    assert _open_fd_count() == before

    gen = walk(str(library))
    next(gen)
    next(gen)  # 走査途中で放棄する
    gen.close()
    assert _open_fd_count() == before


def test_open_fds_are_bounded_by_depth_not_sibling_count(tmp_path: Path) -> None:
    """数千のアーティストフォルダが並んでも、同時に開く fd は兄弟数に比例しない。"""
    wide = tmp_path / "wide"
    for i in range(300):  # macOS の既定 fd 上限 256 を超える兄弟数
        (wide / f"artist{i:03}" / "album").mkdir(parents=True)
    before = _open_fd_count()
    peak = 0
    for _ in walk(str(wide)):
        peak = max(peak, _open_fd_count() - before)
    assert peak <= 4  # ルート + artist + album（+ 余裕 1）


# ---- preflight で確認したルート実体との照合 ----------------------------------------


def test_walk_refuses_root_that_differs_from_expected(library: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    st = other.stat()
    events = list(walk(str(library), DirIdentity(st.st_dev, st.st_ino)))
    assert events == [ScanErrorEvent("", None, ROOT_CHANGED_AFTER_PREFLIGHT)]


def test_walk_proceeds_when_root_matches_expected(library: Path) -> None:
    st = library.stat()
    with_check = list(walk(str(library), DirIdentity(st.st_dev, st.st_ino)))
    assert with_check == list(walk(str(library)))

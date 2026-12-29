from __future__ import annotations

import os
from pathlib import Path

import pytest

from dmlm.scanner.rules import EntryKind, ExcludeReason
from dmlm.scanner.walker import FileObserved, ScanErrorEvent, walk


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

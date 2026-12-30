from __future__ import annotations

import pytest

from dmlm.scanner.rules import (
    EntryKind,
    ExcludeReason,
    classify_file,
    exclude_reason_for_name,
    extension_of,
)


@pytest.mark.parametrize(
    ("name", "ext"),
    [
        ("a.mp3", "mp3"),
        ("A.MP3", "mp3"),
        ("a.b.AIFF", "aiff"),
        ("noext", ""),
        (".hidden", ""),  # ドットファイルの "hidden" は拡張子ではない
        ("trailing.", ""),
    ],
)
def test_extension_of(name: str, ext: str) -> None:
    assert extension_of(name) == ext


@pytest.mark.parametrize(
    ("name", "is_dir", "reason"),
    [
        ("._track.mp3", False, ExcludeReason.APPLE_DOUBLE),
        (".DS_Store", False, ExcludeReason.HIDDEN),
        ("#recycle", True, ExcludeReason.NAS_SYSTEM),
        ("#Recycle", True, ExcludeReason.NAS_SYSTEM),
        ("@eaDir", True, ExcludeReason.NAS_SYSTEM),
        ("#recycle", False, None),  # 同名ファイルは NAS 管理領域ではない
        ("Artist", True, None),
    ],
)
def test_exclude_reason_for_name(name: str, is_dir: bool, reason: ExcludeReason | None) -> None:
    assert exclude_reason_for_name(name, is_dir=is_dir) == reason


def test_classify_file() -> None:
    assert classify_file("x.wav").kind is EntryKind.AUDIO
    assert classify_file("cover.jpg").kind is EntryKind.OTHER
    c = classify_file("._x.wav")
    assert (c.kind, c.reason) == (EntryKind.EXCLUDED, ExcludeReason.APPLE_DOUBLE)

"""読み取り専用のディレクトリ走査。

使う OS API は os.scandir と DirEntry.stat(follow_symlinks=False) のみ。
open() すらしない（Phase 1 はハッシュもタグも読まない）ので、音源ファイルの
atime 以外は変化しえない。書き込み系 API をこのモジュールに持ち込まないこと。

副作用（I/O）はここに閉じ込め、結果は不変のイベント列として返す。
保存方法（SQLite）を知らないので、テストでは list() するだけで検証できる。
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

from dmlm.scanner.rules import (
    Classification,
    EntryKind,
    ExcludeReason,
    classify_file,
    exclude_reason_for_name,
    extension_of,
)


@dataclass(frozen=True, slots=True)
class FileObserved:
    rel_path: str  # ルートからの POSIX 相対パス。OS が返した表記のまま（NFD 等を正規化しない）
    kind: EntryKind
    reason: ExcludeReason | None
    extension: str
    size: int
    mtime_ns: int
    is_dir: bool = False


@dataclass(frozen=True, slots=True)
class ScanErrorEvent:
    rel_path: str
    errno: int | None
    message: str


WalkEvent = FileObserved | ScanErrorEvent


def _rel(parent: str, name: str) -> str:
    return name if parent == "" else str(PurePosixPath(parent) / name)


def _error(rel_path: str, exc: OSError) -> ScanErrorEvent:
    return ScanErrorEvent(rel_path=rel_path, errno=exc.errno, message=exc.strerror or str(exc))


def _excluded(
    rel_path: str, name: str, st: os.stat_result, reason: ExcludeReason, *, is_dir: bool
) -> FileObserved:
    return FileObserved(
        rel_path=rel_path,
        kind=EntryKind.EXCLUDED,
        reason=reason,
        extension="" if is_dir else extension_of(name),
        size=0 if is_dir else st.st_size,
        mtime_ns=st.st_mtime_ns,
        is_dir=is_dir,
    )


def walk(root: str) -> Iterator[WalkEvent]:
    """root 配下を深さ優先・名前順で走査する。

    - 再帰ではなく明示スタックを使う: 深い階層で RecursionError にならないように
    - 名前順に並べる: 同じ内容なら同じ順序になり、テストと差分比較が安定する
    - 個々の失敗はイベントとして返し走査は継続する。中断判断は呼び出し側に委ねる
    """
    stack: list[str] = [""]
    while stack:
        rel_dir = stack.pop()
        abs_dir = os.path.join(root, rel_dir) if rel_dir else root  # noqa: PTH118
        try:
            with os.scandir(abs_dir) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            yield _error(rel_dir, exc)
            continue

        subdirs: list[str] = []
        for entry in entries:
            rel_path = _rel(rel_dir, entry.name)
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as exc:
                yield _error(rel_path, exc)
                continue

            if stat.S_ISLNK(st.st_mode):
                yield _excluded(rel_path, entry.name, st, ExcludeReason.SYMLINK, is_dir=False)
            elif stat.S_ISDIR(st.st_mode):
                reason = exclude_reason_for_name(entry.name, is_dir=True)
                if reason is not None:
                    # 除外ディレクトリはそれ自体を1件記録し、配下は辿らない
                    yield _excluded(rel_path, entry.name, st, reason, is_dir=True)
                else:
                    subdirs.append(rel_path)
            elif stat.S_ISREG(st.st_mode):
                c: Classification = classify_file(entry.name)
                yield FileObserved(
                    rel_path=rel_path,
                    kind=c.kind,
                    reason=c.reason,
                    extension=extension_of(entry.name),
                    size=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                )
            else:
                yield _excluded(rel_path, entry.name, st, ExcludeReason.SPECIAL, is_dir=False)

        # スタックは LIFO なので逆順に積み、名前順に処理されるようにする
        stack.extend(reversed(subdirs))

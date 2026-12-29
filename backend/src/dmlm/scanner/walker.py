"""読み取り専用のディレクトリ走査。

使う OS API は次の3つだけ:
- os.open(O_RDONLY | O_DIRECTORY | O_NOFOLLOW): ディレクトリを一覧のために開く
- os.scandir(fd) / DirEntry.stat(follow_symlinks=False): 親ハンドル基準で一覧・stat
- os.fstat(fd): 開いたディレクトリが一覧時と同一か照合
通常ファイルは開かない（Phase 1 はハッシュもタグも読まない）ので、音源ファイルの
atime 以外は変化しえない。書き込み系 API をこのモジュールに持ち込まないこと。

なぜパス名ではなくハンドルで辿るのか（TOCTOU 対策）:
親を一覧してから子を開くまでの間に、子ディレクトリをシンボリックリンクや別の
ディレクトリにすり替えられると、パス名で開く方式ではルート外を読んでしまう。
そこで子は「親のハンドル基準・リンク非追従」で開き、一覧時の (st_dev, st_ino) と
一致しなければ辿らない。同時に開くハンドルは祖先の分（深さ + 1）だけに抑える。
キュー投入時に全兄弟を開く方式だと、数千のアーティストフォルダで fd 上限を超える。

副作用（I/O）はここに閉じ込め、結果は不変のイベント列として返す。
保存方法（SQLite）を知らないので、テストでは list() するだけで検証できる。
"""

from __future__ import annotations

import os
import stat
from collections.abc import Generator, Iterator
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


@dataclass(frozen=True, slots=True)
class DirIdentity:
    """ディレクトリの実体を識別する (st_dev, st_ino)。パス名が同じでも実体が違えば別物。"""

    dev: int
    ino: int

    @classmethod
    def of(cls, st: os.stat_result) -> DirIdentity:
        return cls(st.st_dev, st.st_ino)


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


# O_CLOEXEC: 将来 subprocess（rsync 等）を使うときに fd が子プロセスへ漏れないように
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC

CHANGED_DURING_SCAN = "directory changed during scan; not traversed"
ROOT_CHANGED_AFTER_PREFLIGHT = "root changed after preflight; not traversed"


@dataclass(frozen=True, slots=True)
class _PendingDir:
    """一覧時点で「リンクではない実ディレクトリ」と確認できた子。"""

    name: str
    rel_path: str
    dev: int
    ino: int


@dataclass(slots=True)
class _Frame:
    """走査中のディレクトリ。fd は子を開き終えるまで保持する（= 親ハンドルの保持）。"""

    fd: int
    pending: Iterator[_PendingDir]


def _list_dir(fd: int, rel_dir: str) -> tuple[list[WalkEvent], list[_PendingDir]]:
    """開いたディレクトリを名前順に一覧し、イベントと未走査の子ディレクトリを返す。"""
    events: list[WalkEvent] = []
    subdirs: list[_PendingDir] = []
    try:
        # scandir(fd) は fd を複製して使うので、元の fd は呼び出し側が引き続き所有する
        with os.scandir(fd) as it:
            entries = sorted(it, key=lambda e: e.name)
    except OSError as exc:
        return [_error(rel_dir, exc)], []

    for entry in entries:
        rel_path = _rel(rel_dir, entry.name)
        try:
            # fd 基準の scandir なので fstatat(dir_fd) になり、パス名の再解決は起きない
            st = entry.stat(follow_symlinks=False)
        except OSError as exc:
            events.append(_error(rel_path, exc))
            continue

        if stat.S_ISLNK(st.st_mode):
            events.append(_excluded(rel_path, entry.name, st, ExcludeReason.SYMLINK, is_dir=False))
        elif stat.S_ISDIR(st.st_mode):
            reason = exclude_reason_for_name(entry.name, is_dir=True)
            if reason is not None:
                # 除外ディレクトリはそれ自体を1件記録し、配下は辿らない
                events.append(_excluded(rel_path, entry.name, st, reason, is_dir=True))
            else:
                subdirs.append(_PendingDir(entry.name, rel_path, st.st_dev, st.st_ino))
        elif stat.S_ISREG(st.st_mode):
            c: Classification = classify_file(entry.name)
            events.append(
                FileObserved(
                    rel_path=rel_path,
                    kind=c.kind,
                    reason=c.reason,
                    extension=extension_of(entry.name),
                    size=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                )
            )
        else:
            events.append(_excluded(rel_path, entry.name, st, ExcludeReason.SPECIAL, is_dir=False))
    return events, subdirs


def _open_child(parent_fd: int, d: _PendingDir) -> int | ScanErrorEvent:
    """親ハンドル基準・リンク非追従で子を開き、一覧時と同一のディレクトリか照合する。"""
    try:
        # すり替え先がリンクなら O_NOFOLLOW により ELOOP で失敗する
        fd = os.open(d.name, _DIR_FLAGS, dir_fd=parent_fd)
    except OSError as exc:
        return _error(d.rel_path, exc)
    try:
        st = os.fstat(fd)
    except OSError as exc:
        os.close(fd)
        return _error(d.rel_path, exc)
    if (st.st_dev, st.st_ino) != (d.dev, d.ino):
        # リンクではない別ディレクトリへのすり替え（rename 等）。中身を信頼できない
        os.close(fd)
        return ScanErrorEvent(rel_path=d.rel_path, errno=None, message=CHANGED_DURING_SCAN)
    return fd


def _enter(stack: list[_Frame], fd: int, rel_dir: str) -> Iterator[WalkEvent]:
    # 一覧より先に積む: 一覧中に例外が出ても walk() の finally で必ず close されるように
    frame = _Frame(fd, iter(()))
    stack.append(frame)
    events, subdirs = _list_dir(fd, rel_dir)
    frame.pending = iter(subdirs)
    yield from events


def walk(root: str, expected: DirIdentity | None = None) -> Generator[WalkEvent, None, None]:
    """root 配下を深さ優先・名前順で走査する。

    - 再帰ではなく明示スタックを使う: 深い階層で RecursionError にならないように
    - 名前順に並べる: 同じ内容なら同じ順序になり、テストと差分比較が安定する
    - 個々の失敗はイベントとして返し走査は継続する。中断判断は呼び出し側に委ねる
    - ルート自体もリンク非追従で開く。preflight 後にリンクへすり替えられた場合は
      rel_path="" のエラーになり、service がスキャンを failed にする
    - expected（preflight が確認したルートの実体）を渡すと、開いたルートを fstat して照合する。
      preflight と walk の間に別ディレクトリ（未接続時の空ディレクトリ等）へ差し替えられても、
      確認していない実体を走査しない。子ディレクトリの照合と同じ考え方をルートにも適用する
    """
    try:
        root_fd = os.open(root, _DIR_FLAGS)
    except OSError as exc:
        yield _error("", exc)
        return
    if expected is not None:
        try:
            actual = DirIdentity.of(os.fstat(root_fd))
        except OSError as exc:
            os.close(root_fd)
            yield _error("", exc)
            return
        if actual != expected:
            os.close(root_fd)
            yield ScanErrorEvent(rel_path="", errno=None, message=ROOT_CHANGED_AFTER_PREFLIGHT)
            return

    stack: list[_Frame] = []
    try:
        yield from _enter(stack, root_fd, "")
        while stack:
            top = stack[-1]
            d = next(top.pending, None)
            if d is None:
                os.close(stack.pop().fd)  # 子をすべて開き終えたので親ハンドルを手放す
                continue
            opened = _open_child(top.fd, d)
            if isinstance(opened, ScanErrorEvent):
                yield opened
            else:
                yield from _enter(stack, opened, d.rel_path)
    finally:
        # 呼び出し側が途中で反復をやめた（generator.close()）場合も fd を漏らさない
        for frame in reversed(stack):
            os.close(frame.fd)

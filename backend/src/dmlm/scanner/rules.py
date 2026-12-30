"""音源索引の除外・分類ルール。

ファイルシステムに触れない純粋関数だけを置く。理由:
- ルールは仕様そのものなので、fixture なしの単体テストで網羅したい
- バックアップ対象ルール（Phase 2）とは別に設計する方針（Notion 安全要件）のため、
  ここは「音源として数えるか」だけを決め、コピー対象の判断には使わない
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class EntryKind(StrEnum):
    AUDIO = "audio"
    OTHER = "other"  # 画像・プレイリストなど。音源集計には含めないが記録はする
    EXCLUDED = "excluded"


class ExcludeReason(StrEnum):
    APPLE_DOUBLE = "apple_double"  # ._foo — exFAT/SMB 上で macOS が作るメタデータ
    HIDDEN = "hidden"  # .DS_Store など
    NAS_SYSTEM = "nas_system"  # #recycle, @eaDir など NAS が管理する領域
    SYMLINK = "symlink"  # 辿らない（ループ・ルート外参照を防ぐ）
    SPECIAL = "special"  # FIFO・ソケット等


AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {"mp3", "aiff", "aif", "wav", "m4a", "flac", "wma", "aac", "ogg", "opus", "alac"}
)

# 名前一致で除外するディレクトリ。大文字小文字は NAS 実装で揺れるため比較時に casefold する。
NAS_SYSTEM_DIRS: frozenset[str] = frozenset({"#recycle", "@eadir", "#snapshot", "@recycle"})


@dataclass(frozen=True, slots=True)
class Classification:
    kind: EntryKind
    reason: ExcludeReason | None = None


def extension_of(name: str) -> str:
    """小文字化した拡張子（ドットなし）。拡張子なし・ドットファイルは空文字。"""
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        return ""
    return ext.lower()


def exclude_reason_for_name(name: str, *, is_dir: bool) -> ExcludeReason | None:
    """名前だけで決まる除外理由。ディレクトリにも適用し、配下を丸ごと辿らないために使う。"""
    # AppleDouble は hidden の部分集合だが、件数を別に把握したい課題なので先に判定する
    if name.startswith("._"):
        return ExcludeReason.APPLE_DOUBLE
    if name.startswith("."):
        return ExcludeReason.HIDDEN
    if is_dir and name.casefold() in NAS_SYSTEM_DIRS:
        return ExcludeReason.NAS_SYSTEM
    return None


def classify_file(name: str) -> Classification:
    """通常ファイルの分類。

    シンボリックリンク等の判定は walker 側で行う（stat 情報が必要なため）。
    """
    reason = exclude_reason_for_name(name, is_dir=False)
    if reason is not None:
        return Classification(EntryKind.EXCLUDED, reason)
    if extension_of(name) in AUDIO_EXTENSIONS:
        return Classification(EntryKind.AUDIO)
    return Classification(EntryKind.OTHER)

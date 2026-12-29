"""スキャン直前のルート確認。

最大の危険は「SSD が外れていて /Volumes/DIKE_SSD_1 が起動ディスク上の空ディレクトリ
として残っている」状態で走査し、0件 = 全曲消失と誤認すること。
そのため /Volumes 配下のルートは、マウントポイントが実際にマウントされていて、
かつルートがそのボリューム上にある（st_dev が一致する）ことを必須にする。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

VOLUMES_DIR = Path("/Volumes")


@dataclass(frozen=True, slots=True)
class PreflightResult:
    ok: bool
    root: Path
    mount_point: Path | None
    problems: tuple[str, ...]


def mount_point_for(root: Path, volumes_dir: Path = VOLUMES_DIR) -> Path | None:
    """/Volumes/<name>/... なら /Volumes/<name> を返す。それ以外は None。"""
    try:
        rel = root.relative_to(volumes_dir)
    except ValueError:
        return None
    return volumes_dir / rel.parts[0] if rel.parts else None


def check_root(
    root: Path, *, volumes_dir: Path = VOLUMES_DIR, require_mount: bool | None = None
) -> PreflightResult:
    """ルートが走査可能か確認する。副作用なし（stat のみ）。

    require_mount=None のときは /Volumes 配下かどうかで自動判定する。
    テストではマウントを再現できないため、volumes_dir を差し替えて検証する。
    """
    # resolve() はシンボリックリンクを解決してしまうので使わず、absolute で正規化だけ行う
    root = Path(os.path.abspath(root))  # noqa: PTH100
    mount = mount_point_for(root, volumes_dir)
    must_mount = (mount is not None) if require_mount is None else require_mount
    problems: list[str] = []

    if root.is_symlink():
        problems.append("root is a symlink; refusing to follow")
    elif not root.is_dir():
        problems.append("root does not exist or is not a directory")

    if must_mount:
        if mount is None:
            problems.append("root is not under a mount point")
        elif not os.path.ismount(mount):
            problems.append(f"{mount} is not mounted (stale directory?)")
        elif not problems and os.stat(root).st_dev != os.stat(mount).st_dev:  # noqa: PTH116
            problems.append("root is not on the expected volume")

    return PreflightResult(ok=not problems, root=root, mount_point=mount, problems=tuple(problems))

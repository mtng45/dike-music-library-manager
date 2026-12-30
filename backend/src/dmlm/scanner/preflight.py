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

from dmlm.scanner.walker import DirIdentity

VOLUMES_DIR = Path("/Volumes")


@dataclass(frozen=True, slots=True)
class PreflightResult:
    ok: bool
    root: Path
    mount_point: Path | None
    problems: tuple[str, ...]
    # 確認できたルートの実体。walker と終了時チェックで「同じものか」を照合するために渡す
    identity: DirIdentity | None = None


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

    パスは2段階で扱う:
    - given（未解決）: 「ルート自体がシンボリックリンクなら拒否」の判定にだけ使う。
      resolve() 後はリンクでなくなるので、この判定は解決前でないとできない。
    - real（解決済み）: マウント判定・存在確認・返り値に使う。未解決のままだと
      `~/ssd -> /Volumes/SSD` 経由の指定が /Volumes 配下と判定されずマウント確認を
      素通りし、未接続時の空ディレクトリが「0件の completed」になってしまう。
    返り値の root は real なので、walker は検査済みの実体を走査する。
    """
    given = Path(os.path.abspath(root))  # noqa: PTH100
    real = given.resolve(strict=False)
    volumes_real = volumes_dir.resolve(strict=False)
    mount = mount_point_for(real, volumes_real)
    must_mount = (mount is not None) if require_mount is None else require_mount
    problems: list[str] = []

    # 確認の途中でボリュームが外れると stat 系が OSError（EIO 等）を投げうる。
    # 例外を漏らすと呼び出し側の実行記録が running のまま残るため、確認失敗として返す。
    # Python 3.12 の Path.is_dir()/is_symlink() は ENOENT 等以外を送出するので、st_dev 比較
    # だけでなく確認全体を囲む。
    try:
        if given.is_symlink():
            problems.append("root is a symlink; refusing to follow")
        elif not real.is_dir():
            problems.append("root does not exist or is not a directory")

        if must_mount:
            if mount is None:
                problems.append("root is not under a mount point")
            elif not os.path.ismount(mount):
                problems.append(f"{mount} is not mounted (stale directory?)")
            elif not problems and os.stat(real).st_dev != os.stat(mount).st_dev:  # noqa: PTH116
                problems.append("root is not on the expected volume")
    except OSError as exc:
        problems.append(f"root inspection failed: {exc.strerror or exc}")

    identity: DirIdentity | None = None
    if not problems:
        try:
            # real は解決済みなので lstat で十分（最後の要素がリンクなら上で拒否済み）
            identity = DirIdentity.of(os.lstat(real))
        except OSError as exc:  # is_dir() 確認直後に消えた場合など
            problems.append(f"root disappeared during preflight: {exc.strerror or exc}")
    return PreflightResult(
        ok=not problems,
        root=real,
        mount_point=mount,
        problems=tuple(problems),
        identity=identity,
    )

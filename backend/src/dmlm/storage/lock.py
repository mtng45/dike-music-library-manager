"""プロセス間の排他ロック。

fcntl.flock を使う理由:
- ロックはファイルのオープンに紐づき、プロセスが異常終了しても OS が必ず解放する。
  そのため「ロックを取れた = 以前の保持者は停止済み」と確実に判断できる。
  PID をDBに書いて生存確認する方式は、PID の再利用や別ホストでの誤判定がありうる。
- DB は validate_db_path によりローカルディスク上にあるので、ロックファイルも
  ローカルに置ける（SMB 上の flock は信頼できない）。
"""

from __future__ import annotations

import fcntl
import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path


class LockHeldError(RuntimeError):
    """他の保持者（別プロセス、または同一プロセス内の別のオープン）がロック中。"""


@contextmanager
def exclusive_lock(path: Path) -> Generator[None, None, None]:
    """path の排他ロックを待たずに取得する。取れなければ LockHeldError。

    戻り値の型を Iterator ではなく Generator にしている理由: @contextmanager は内部で
    ジェネレータの throw()/close() を使って with ブロック内の例外を伝えるため、
    Iterator 注釈は不正確として typeshed で非推奨になった。

    待たない（LOCK_NB）のは、スキャンは数分かかりうるため、2つ目の CLI を黙って
    待たせるより「実行中」とすぐ伝えるほうが利用者に分かりやすいから。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # ロックファイルの中身は使わない。0o600 にするのは他ユーザーに触らせないため
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LockHeldError(f"lock is held: {path}") from exc
        yield
    finally:
        # close でロックも解放される。ロックファイルは消さない: 消すと、待機中の別プロセスが
        # 古い inode をロックし、新しく作られたファイルとの間で排他が崩れるため
        os.close(fd)

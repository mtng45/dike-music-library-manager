# Safety requirements

Notion 設計書「安全要件」を、実装上どう担保しているかの対応表。

| 要件 | 担保方法 | テスト |
|---|---|---|
| デフォルト読み取り専用 | walker はディレクトリを `O_RDONLY` で開いて一覧・stat するだけ。通常ファイルは開かない | `test_readonly.py`（前後で名前・SHA-256・サイズ・mtime が一致） |
| 未接続を消失と扱わない | `/Volumes/<name>` が実マウントか・同一 `st_dev` かを開始時と終了時に確認。判定はルートを `resolve()` した実パスで行い、`~/ssd -> /Volumes/SSD` のような中間リンク経由でもマウント確認を必ず通す。失敗は `failed` | `test_preflight.py::test_stale_volume_directory_is_rejected`, `test_stale_volume_reached_via_intermediate_symlink_is_rejected`, `test_service.py::test_volume_lost_during_scan_is_not_trusted`, `test_stale_volume_via_symlink_never_becomes_completed_empty_scan` |
| 途中失敗を消失と扱わない | 実行ごとのスナップショット。集計・比較は最新 `completed` のみ | `test_failed_scan_does_not_replace_last_completed` |
| 同時スキャンで状態を壊さない | 同じラベルのスキャンを `flock` で直列化。`running` の `aborted` 化はロック取得後（= 所有者停止が確定）のみ。終了状態は上書き不可 | `test_concurrency.py` |
| シンボリックリンクを辿らない | `follow_symlinks=False`、リンクは `symlink` として除外記録。ルート自体がリンクなら拒否（中間ディレクトリのリンクは解決して実パスを走査） | `test_does_not_follow_symlinks`, `test_symlink_root_is_rejected` |
| 走査中のすり替え（TOCTOU）でルート外を読まない | 子ディレクトリは親の fd 基準・`O_NOFOLLOW` で開き、一覧時の `(st_dev, st_ino)` と照合。不一致・リンクなら辿らずエラー記録。ルートも `O_NOFOLLOW` で開く。保持する fd は祖先分（深さ + 1）のみ | `test_dir_swapped_for_symlink_during_walk_is_not_followed`, `test_dir_swapped_for_another_directory_during_walk_is_not_traversed`, `test_root_replaced_by_symlink_is_not_followed`, `test_no_fd_leak_after_full_or_abandoned_walk`, `test_open_fds_are_bounded_by_depth_not_sibling_count` |
| preflight で確認したルートだけを走査する | preflight がルートの `(st_dev, st_ino)` を記録。walker はルートを開いた直後に `fstat` で照合し、不一致なら走査せずルートエラー → `failed`。終了時の preflight でも開始時と同じ実体か照合し、走査中の差し替えも `failed` | `test_walk_refuses_root_that_differs_from_expected`, `test_root_replaced_between_preflight_and_walk_is_not_completed`, `test_root_replaced_during_walk_is_not_completed` |
| 隠しファイル・AppleDouble・#recycle を集計から除外 | `rules.py`。除外ディレクトリ配下は辿らない | `test_rules.py`, `test_does_not_descend_into_nas_system_dirs` |
| SQLite を NAS に置かない | `validate_db_path` が `/Volumes` 配下とスキャン対象内を拒否。DB パス・禁止プレフィックス・スキャン対象を `resolve()` した実パスで比較し、シンボリックリンク経由の回避を防ぐ。解決済みパスを返し、それで DB を開く | `test_config.py`（symlink ケース含む）, `test_cli_rejects_db_inside_root` |
| ブラウザ経由の操作を防ぐ | API は GET のみ、127.0.0.1 固定、Host ヘッダ検証 | `test_api_has_no_write_endpoints`, `test_api_rejects_foreign_host` |
| 個人データを公開しない | DB は `~/Library/Application Support/dmlm/`、`.gitignore` で DB・ログ・音源拡張子を除外 | — |
| SQL インジェクション | 全クエリでプレースホルダ使用 | — |

## Phase 2 以降で守ること（未実装）

- コピー・上書きは明示承認後のみ。`rsync --delete` 禁止。
- 実行直前に SSD と NAS のマウント・同一性・空き容量・パス・競合を確認し、満たさなければ中止。
- バックアップ先は既存 NAS アーカイブと混ぜない専用領域（候補 `/Volumes/MusicLibrary/Backup/iTunes/Music`、未確定）。
- 実データの前にテスト用ディレクトリで検証。復元テストまでを「完了」とする。
- ハッシュ一致でも自動削除しない。NAS にしかない音源は統合候補であり削除対象ではない。
- 音源索引の除外規則（`rules.py`）とバックアップ対象規則は別に設計する。

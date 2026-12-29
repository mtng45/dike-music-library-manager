# Safety requirements

Notion 設計書「安全要件」を、実装上どう担保しているかの対応表。

| 要件 | 担保方法 | テスト |
|---|---|---|
| デフォルト読み取り専用 | walker は `os.scandir` / `stat(follow_symlinks=False)` のみ使用。`open()` もしない | `test_readonly.py`（前後で名前・SHA-256・サイズ・mtime が一致） |
| 未接続を消失と扱わない | `/Volumes/<name>` が実マウントか・同一 `st_dev` かを開始時と終了時に確認。判定はルートを `resolve()` した実パスで行い、`~/ssd -> /Volumes/SSD` のような中間リンク経由でもマウント確認を必ず通す。失敗は `failed` | `test_preflight.py::test_stale_volume_directory_is_rejected`, `test_stale_volume_reached_via_intermediate_symlink_is_rejected`, `test_service.py::test_volume_lost_during_scan_is_not_trusted`, `test_stale_volume_via_symlink_never_becomes_completed_empty_scan` |
| 途中失敗を消失と扱わない | 実行ごとのスナップショット。集計・比較は最新 `completed` のみ | `test_failed_scan_does_not_replace_last_completed` |
| シンボリックリンクを辿らない | `follow_symlinks=False`、リンクは `symlink` として除外記録。ルート自体がリンクなら拒否（中間ディレクトリのリンクは解決して実パスを走査） | `test_does_not_follow_symlinks`, `test_symlink_root_is_rejected` |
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

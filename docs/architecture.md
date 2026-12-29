# Architecture

## 全体像

```
                 ┌──────────────────────────── backend (Python / dmlm) ───────────────────────────┐
 SSD (exFAT) ──▶ │ preflight ─▶ walker ──(WalkEvent 列)──▶ service ─▶ storage.db ─▶ SQLite (local) │
 NAS (SMB)   ──▶ │  マウント確認   fd 基準の読み取り       状態遷移管理      SQL 集約                     │
                 │                                                     ▲                          │
                 │                                   cli (argparse) ───┤                          │
                 │                                   api (FastAPI, GET only, 127.0.0.1) ──────────┤
                 └────────────────────────────────────────────────────────────────────────────────┘
                                                               ▲
                                        frontend (Phase 2: React + TS + Vite) ── localhost
```

### 層ごとの責務

| モジュール | 責務 | 副作用 |
|---|---|---|
| `scanner/rules.py` | 音源 / その他 / 除外 の分類 | なし（純粋関数） |
| `scanner/walker.py` | ディレクトリ走査、イベント生成 | 読み取り I/O のみ（ディレクトリ fd を `O_NOFOLLOW` で開き、fd 基準で `scandir` / `fstatat`） |
| `scanner/preflight.py` | マウント・同一ボリューム確認 | `stat` のみ |
| `scanner/service.py` | スキャン実行の状態遷移 | DB 書き込み（ローカル） |
| `storage/db.py` | SQL の集約、読み出しモデル | DB I/O |
| `cli.py` / `api/app.py` | 入口 | — |

walker は「保存先」を知らず、service は「走査方法」を知らない。両者はイベント（不変データクラス）だけでつながる。
これにより walker 単体・service 単体（walker を差し替え）でテストできる。

## データモデル（SQLite, schema v1）

- `roots` — スキャン対象（label 一意。例: `ssd`, `nas`）
- `scan_runs` — 実行1回ごと。`status ∈ {running, completed, failed, aborted}`
- `scan_entries` — 実行ごとのスナップショット（`rel_path`, `kind`, `reason`, `extension`, `size`, `mtime_ns`, `is_dir`）
- `scan_errors` — 実行ごとの個別エラー（`errno`, `message`）

**スナップショット追記型** にしている理由: 最新状態テーブルを上書きする方式だと、失敗したスキャンで
既存の観測結果が壊れる / 欠損が「削除」に見える。実行単位で保存し、比較には `completed` のみ使う。
2 万ファイル × 数十回でも数百万行程度で、SQLite で十分扱える。古い実行の間引きは Phase 2 以降で検討。

## スキャンの状態遷移

```
start ─▶ running ─┬─ preflight NG ───────────────────────────────▶ failed
                  ├─ 例外 ────────────────────────────────────────▶ failed（再送出）
                  ├─ 走査完了 ─┬─ ルート直下が読めない / 終了時 preflight NG ─▶ failed
                  │           └─ OK ─────────────────────────────▶ completed
                  └─ プロセス終了（次回実行時に検出）─────────────────▶ aborted
```

### 同時実行と running の扱い

- 同じラベルのスキャンは、DB と同じディレクトリの `locks/scan-<sha256(label)>.lock` に対する
  `fcntl.flock`（排他・非待機）で直列化する。取れなければ DB に何も書かず `ScanInProgressError`（CLI 終了コード 3）。
- `running` という状態だけでは所有プロセスの停止を意味しない。ロックを取れたこと（= 以前の保持者が停止し、
  OS がロックを解放した）を根拠に、残った `running` を `aborted` にする。
- `finish_run` は `status = 'running'` の行だけを更新する。終了状態（completed / failed / aborted）は上書きしない。

個々のサブディレクトリの読み取り失敗は `scan_errors` に記録し、スキャン自体は `completed` とする
（部分的な権限エラーで全体を捨てないため）。ルート直下が読めない場合は内容を信頼できないので `failed`。

## パスの扱い

- 保存するのはルートからの POSIX 相対パス。ルートの絶対パスは `scan_runs.root_path` に記録。
  `--root` に相対パスを渡しても、保存前に `run_scan` の入口で絶対パスへ正規化する（実行場所が違う別ライブラリを区別するため）。
  記録するのは利用者が指定したパス（`abspath`、リンクは解決しない）で、走査した実体（`resolve` 後）とは異なる場合がある。
- Unicode 正規化（NFC/NFD）はしない。OS が返した表記のまま保存する。exFAT / SMB での表記差は
  Phase 2（バックアップ差分）で検証してから正規化キーを導入する（[未解決事項](#未解決事項)）。

## API（Phase 1）

| Method | Path | 内容 |
|---|---|---|
| GET | `/api/health` | 稼働確認 |
| GET | `/api/runs?limit=` | 実行履歴 |
| GET | `/api/roots/{label}/summary` | 最新 completed の集計 |

- `127.0.0.1` に固定バインド、`TrustedHostMiddleware` で Host を `localhost` / `127.0.0.1` に限定（DNS rebinding 対策）。
- スキャンの起動は CLI のみ。ブラウザから実ファイル操作を起動する経路を持たない。
- DB 接続はエンドポイント関数内で開閉する（`Depends` で渡さない）。FastAPI は同期の依存性と本体を別スレッドで実行しうるため、
  SQLite の `check_same_thread` に抵触する。検査自体は無効化せず、接続共有の誤りを検出できる状態を保つ。

## 未解決事項

- ボリュームの同一性: 現在はマウント有無と `st_dev` 一致のみ。別の同名ボリュームを区別できない
  （Volume UUID / SMB サーバ名の照合を Phase 2 で検討）。
- macOS 15 の `/usr/bin/rsync` は **openrsync**（protocol 29）。GNU rsync とオプション・挙動が異なるため、
  Phase 2 で採用可否（Homebrew rsync 3.x / Python 実装）を比較する。
- exFAT の mtime 精度（2 秒→10ms）、SMB の名前・メタデータ差異。
- Unicode 正規化キー。

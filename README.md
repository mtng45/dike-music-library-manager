# DIKE Music Library Manager (DMLM)

DJ 用の音楽ライブラリ（外付け SSD + NAS）を **安全に把握・保全する** ためのローカルツールです。
Apple Music / rekordbox を置き換えるものではなく、その外側で「何がどこにあるか」「バックアップは
本当に取れているか」を可視化します。

> **Status:** Phase 1（読み取り専用スキャナー）実装済み。バックアップ機能は未実装です。

## 解決したい課題

- 約 2 万ファイル・500 GiB 超の音源が外付け SSD（exFAT、使用率約 90%）にあり、バックアップが未検証
- NAS には SSD に無い独自音源が混在しており、手動コピーで管理している
- AppleDouble (`._*`)・NAS のゴミ箱 (`#recycle`) などがファイル数の集計を歪める

## 設計原則

1. **デフォルト読み取り専用** — 実ファイルのコピー・削除・移動・改名・タグ変更は行わない
2. **未接続を消失と扱わない** — マウント確認に失敗した、または途中で失敗したスキャンは比較に使わない
3. **既存アプリの DB を書き換えない** — Apple Music / rekordbox のライブラリには触れない
4. **個人データをリポジトリに含めない** — DB・ログ・実パスは `~/Library/Application Support/dmlm/` に置く

詳細は [docs/safety.md](docs/safety.md) を参照してください。

## 構成

```
backend/        Python パッケージ (dmlm) — スキャナー / SQLite / CLI / 読み取り専用 API
  src/dmlm/
    scanner/    rules（純粋関数）, walker（読み取りI/O）, preflight（マウント確認）, service
    storage/    SQLite スキーマと読み書き
    api/        FastAPI（GET のみ・127.0.0.1 限定）
  tests/        pytest（fixture は tmp_path に動的生成）
docs/           設計・安全要件・テスト方針・ADR
frontend/       （Phase 2 以降）React + TypeScript + Vite ダッシュボード
```

## Quick start

前提: macOS, Python 3.12+, [uv](https://docs.astral.sh/uv/)

```sh
cd backend
uv sync
uv run pytest                     # テスト
uv run dmlm scan --label ssd --root /path/to/Music   # 読み取り専用スキャン
uv run dmlm summary --label ssd   # 最新の完了スキャンの集計
uv run dmlm runs                  # 実行履歴（failed / aborted も表示）
uv run dmlm serve                 # http://127.0.0.1:8765/api/health
```

DB の場所は `--db` または環境変数 `DMLM_DB_PATH` で変更できます。`/Volumes` 配下とスキャン対象の内側は拒否されます。

## 開発

```sh
cd backend
uv run ruff check . && uv run ruff format --check .
uv run mypy          # strict
uv run pytest --cov=dmlm
```

## Roadmap

| Phase | 内容 | 状態 |
|---|---|---|
| 0 | 開発環境・リポジトリ・ドキュメント | ✅ |
| 1 | Library Scanner（読み取り専用） | ✅ |
| 2 | Safe Backup（ドライラン・差分・承認・検証） + ダッシュボード | — |
| 3 | Duplicate Finder（サイズ絞り込み + SHA-256） | — |
| 4 | Metadata Manager（表記ゆれ・タグ提案） | — |
| 5 | Library Organizer（NAS 独自音源の分類支援） | — |
| 6 | DJ Integration（Music / rekordbox DB の参照照合） | — |
| 7 | Notion Integration | — |
| 8 | Automation | — |

## Documents

- [docs/architecture.md](docs/architecture.md) — 構成・データモデル・状態遷移
- [docs/safety.md](docs/safety.md) — 安全要件と実装上の担保
- [docs/testing.md](docs/testing.md) — テスト方針
- [docs/adr/](docs/adr/) — 設計判断の記録
- [AGENTS.md](AGENTS.md) — AI エージェント向け作業ルール

## License

未定（公開可否と合わせて決定する）

# Testing strategy

## 方針

- **実データを使わない。** fixture は `tests/conftest.py` がテストごとに `tmp_path` へダミーバイトで生成する。
  実ライブラリの特徴（AppleDouble、`#recycle`、`@eaDir`、大文字拡張子、日本語名）は匿名化した名前で再現する。
- **外部状態は注入で再現する。** マウント抜け・途中切断・例外は `preflight` / `walker` / `clock` を差し替えて
  再現する。実ボリュームの抜き差しはしない。
- **安全要件には必ず回帰テストを付ける。** 対応表は [safety.md](safety.md)。

## レイヤー

| 種類 | 対象 | 例 |
|---|---|---|
| 単体（純粋関数） | `rules.py` | 拡張子・除外理由の parametrize |
| 単体（I/O） | `walker.py`, `preflight.py` | tmp_path 上のツリー、symlink、権限 000 |
| 結合 | `service.py` + SQLite | 状態遷移、集計値 |
| 入口 | CLI / API | `main([...])`, FastAPI `TestClient` |
| 保証 | 読み取り専用 | スキャン前後のスナップショット一致 |

## 実行

```sh
cd backend
uv run pytest --cov=dmlm --cov-report=term-missing
```

CI（GitHub Actions）では macOS 上で ruff / mypy / pytest を実行する。

## 実データでの検証（手動・要承認）

実ライブラリへのスキャンはユーザーの明示的な許可を得てから行い、件数・所要時間などの実測値だけを Notion に記録する
（パス一覧は記録しない）。

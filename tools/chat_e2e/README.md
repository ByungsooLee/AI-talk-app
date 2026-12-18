# tools/chat_e2e — teatender テキスト会話 E2E（conversation-review-v2 C8）

実無料 Gemini で `app.AppState` 経由のフリートークを回すランナー。
ブラウザの `play.js` 待ち規則（`awaiting_guest`）を ClientSim で模擬する。

## 実行

```bash
# リポジトリルートから
export GEMINI_API_KEY=...   # 無料キーのみ。表示・ログ・コミットしない
python3 tools/chat_e2e/run_all.py --judge --repeat 2
# 単体
python3 tools/chat_e2e/chat_e2e.py tools/chat_e2e/scenarios/ja_05_echo.json --out tools/chat_e2e/transcripts --judge
```

環境変数:
- `GEMINI_API_KEY`（必須・無料のみ）
- `TEATENDER_REPO`（省略時は本リポジトリルート）

## 役割分担

| ツール | 用途 |
|---|---|
| `tools/chat_e2e/` | 実 LLM・自動チェック R1〜R15・合否ゲート |
| `freetalk/conversation_harness.py` | モック LLM のユニット／構造回帰 |

## 出力

`transcripts/<scenario>.md` / `.json`（ホスト文・phase・LLM呼び出し数・自動判定・judge）
`transcripts/` は gitignore。

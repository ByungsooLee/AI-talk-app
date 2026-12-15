# 試す版（/play）の使い方

詳しい手順はリポジトリ直下の README.md を見てください。

## 手元のPCで動かす
1. Mac: `start_mac.command` をダブルクリック（またはターミナルで `./start_mac.command`）
   Windows: `start_windows.bat` をダブルクリック（Python 3 が必要）
2. Chrome で http://127.0.0.1:8768/play が開く → マイクを「許可」→「▶ 番組を始める」
- 返事のAIは Gemini 無料枠（環境変数 GEMINI_API_KEY がある場合）。無い・混雑・上限のときは自動でモックの返事。
- 声の既定はブラウザの読み上げ。AivisSpeech（無料アプリ）を起動して fumifumi / Lux を入れておくと、⚙設定の「声」で選べる。

## Linux サーバーで動かす（任意）
`./run_play.sh`（アプリ :8768。`AIVIS_ENGINE_DIR` に AivisSpeech Engine のフォルダを指定するとエンジンも起動。cloudflared があれば一時的な公開URLも作る）。合言葉は run/passcode に自動生成。止める: `./stop_play.sh`

## 画面
- ⚙ 設定：BGMの選曲（dandy / classic / M1 / M2 / M3）、声、オープニングの型（A夜 / B朝 / C話から）、「teatender」と名乗る、確認待ちの台本も出す、返事の型、マイク自動、割り込みの感度、会話を待つ秒数、往復の上限
- 🎙 話す：押すとAIが止まって聞き取り、もう一度押すと送信。文字入力でも話しかけられる
- ↩ 台本に戻る：会話を切り上げて戻る

## 流れ
語り → 話しかけ（マイク音量＋音声認識、ボタン、文字）→ AIの声が止まる・BGMを下げる → 返事（hold）→ 会話待ち（既定6秒）→ 黙ったら戻りの一言（問いかけへの答えなら return_line、途中なら mid_return_line）→ 言いかけの行から台本の続き

## Algieba の作り置き
`python3 tools/make_algieba_clips.py "文" ...`（GEMINI_API_KEY が必要。1回3本まで・1日8回の目安で止まる・失敗したら再試行しない）

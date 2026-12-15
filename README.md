# AI-talk-app（teatender）— 話しかけられる AI ラジオ

ブラウザで聴く日本語の AI ラジオです。AI のホストが BGM の上で台本を語り、場面に合わせて効果音を入れます。
聴いている人がいつでも声（または文字）で話しかけると、AI は語りを止めて返事をし、会話が落ち着いたら**言いかけた台本の行**に自然に戻ります。

- サーバーは **Python 3（標準ライブラリだけ）**。追加のパッケージは不要です。
- 既定は**モック**で動きます（有料APIは呼びません）。`GEMINI_API_KEY` があれば、返事に Gemini の無料枠を使います。
- 声の既定はブラウザの読み上げです。無料の AivisSpeech を入れると、より自然な声で読めます。
- BGM・効果音はすべて自作の音で、ブラウザの Web Audio でその場で鳴らします。

## 動かし方

前提：**Python 3.8 以上**と **Google Chrome**（音声認識がいちばん安定します）。**イヤホン推奨**です（スピーカーだと AI の声をマイクが拾い、話しかけと誤認することがあります）。

### Mac
1. このリポジトリを clone します。
2. （任意）`.env.example` を `.env` にコピーし、`GEMINI_API_KEY` などを書きます。`.env` は Git に入りません。
3. `start_mac.command` をダブルクリックします（ターミナルなら `./start_mac.command`）。
   初回に「開発元を確認できない」と出たら、右クリック →「開く」で起動してください。
4. Chrome で http://127.0.0.1:8768/play が開きます。マイクを許可して「▶ 番組を始める」を押します。

### Windows
1. このリポジトリを clone します。Python 3 を入れておきます（`py` か `python` で起動できる状態）。
2. （任意）`GEMINI_API_KEY` を Windows の環境変数に設定します（例：`setx GEMINI_API_KEY "（キー）"` のあと、新しいウィンドウを開く）。
3. `start_windows.bat` をダブルクリックします。
4. Chrome で http://127.0.0.1:8768/play が開きます。マイクを許可して「▶ 番組を始める」を押します。

### ターミナルから直接
```bash
python3 app.py --port 8768 --llm mock      # 完全モック（ネット接続なし）
python3 app.py --port 8768 --llm gemini    # 返事に Gemini 無料枠（GEMINI_API_KEY が必要。無い・上限のときは自動でモック）
```
終了は Ctrl+C。`http://127.0.0.1:8768/` は旧 v1 の画面、`/play` が試す版の画面です。

### 環境変数
変数名の一覧は `.env.example` にあります。**キーやトークンの値はコミットしないでください。**
- `GEMINI_API_KEY`：返事のAI（任意）
- `NOTION_TEATENDER_TOKEN` ＋ `TEATENDER_NOTION_DATA_SOURCE_ID` / `TEATENDER_NOTION_DATABASE_ID`：Notion の台本DBから「使用OK」の台本を取り込む（任意・読み取り専用）。未設定なら同梱の `scripts_json/` を使います。
- `TEATENDER_PASSCODE`：設定すると合言葉つきで起動します（外から開ける URL で使うとき用）。

## AivisSpeech（任意・無料の声）
1. [AivisSpeech](https://aivis-project.com/) をインストールして起動します（エンジンが `http://127.0.0.1:10101` で待ち受けます）。
2. AivisSpeech の中で、使う声のモデル（fumifumi / Lux。どちらも ACML 1.0 で商用可）を入れておきます。
3. アプリの「⚙ 設定」→「声」で `AivisSpeech fumifumi` か `AivisSpeech Lux` を選びます。
- 別のアドレスで動かすときは `TEATENDER_AIVIS_URL` で指定します。
- 合成した音は `voice_cache/` に保存して使い回します（Git には入りません）。
- 「声: Algieba」は、`tools/make_algieba_clips.py` で事前に作った Gemini TTS のクリップがある文だけ Algieba で読み、無い文は予備の声で読みます（アプリから Gemini TTS は呼びません）。

## 設定パネル（画面右上の「⚙ 設定」）
まだ決めていない項目は、ここでいつでも切り替えられます。
- **BGM の選曲**：dandy / classic / M1 / M2 / M3
- **声**：ブラウザの読み上げ / AivisSpeech fumifumi / AivisSpeech Lux / Algieba（作り置きのみ）
- **オープニングの型**：A 夜 / B 朝 / C 話から入る
- **冒頭で「teatender」と名乗るか**
- **確認待ちの台本も出すか**
- **返事の型**（会話向け / 厳しめ）
- マイク自動、割り込みの感度、会話を待つ秒数、往復の上限

画面のボタン：
- 🎙 話す：押すと AI が止まって聞き取り、もう一度押すと送信。文字の入力欄からも話しかけられます。
- ↩ 台本に戻る：会話を切り上げて台本に戻ります。

流れ：語り → 話しかけ（マイク音量＋音声認識、ボタン、文字）→ AI の声が止まり BGM が下がる → 返事 → 会話待ち（既定6秒）→ 黙ったら戻りの一言 → 言いかけた行から台本の続き。

## テスト
```bash
python3 -m unittest discover -s tests
```
- ネットワークにも有料APIにもつながずに動きます。`demo/`（試聴ファイル置き場。リポジトリには含めていません）が無いと、一部のテストはスキップされます。
- `tests/e2e_play.py` はブラウザを使う手動の通し確認です（Playwright が必要。unittest の対象外）。

## フォルダ構成（主なもの）
```
app.py              サーバー（HTTP + API）。/play が試す版の画面
llm_provider.py     返事のAI（mock / gemini）
voice.py            読み上げの声（ブラウザ / AivisSpeech / Algieba の作り置き）
notion_import.py    Notion 台本DBからの取り込み（読み取り専用）
narrator/           台本・セッション・選曲・効果音カタログ
pipeline/           旧 v1 のマルチエージェント
static/             画面（play.html / play.js / mixer.js ほか）と効果音・BGM（static/sfx/）
assets/             旧 v1 用のプレースホルダー音
scripts_json/       台本（JSON）と manifest.json
docs/               設計メモ・調べもの（v1 の説明は docs/ARCHITECTURE_v1.md）
tests/              unittest
tools/              補助スクリプト
```

## 音のライセンス
**このリポジトリに入っている BGM・効果音は、すべて本プロジェクトで合成した自作の音です。第三者の素材は1つも同梱していません。**
- `static/sfx/self/*.wav`：`static/sfx/self/generate_sfx.py`・`gen_lazy_theme.py`・`gen_lazy_melody.py`・`gen_theme_variants.py`・`gen_theme_dandy.py`・`gen_theme_motif.py`（旧版は `archive/`）で合成。既存曲の引用・模倣なし。
- `assets/sfx`・`assets/bgm`：`python3 -m narrator.make_placeholders` で作った単純なプレースホルダー音。
- 一覧と各音の出典・ライセンスは `static/sfx/catalog.json`（ブラウザで `/static/sfx/catalog.html`）にあります。

### 第三者の音を追加するとき
`docs/sfx_licenses.md`（確認日 2026-12-14）で、アプリに組み込める候補を確認済みです。追加するときは `static/sfx/catalog.json` に `source`（URL）・`license`・`credit_required`・`checked_date` を書きます（条件を満たさないと起動時の検証で拒否されます）。使う前に、音ごとに配布ページの文面を再確認してください。
| 素材 | ライセンス | クレジット |
|---|---|---|
| [Freesound](https://freesound.org/) の CC0 の音のみ | CC0 | 不要（音ごとにライセンスが違うので、1つずつ CC0 を確認） |
| [Kenney](https://kenney.nl/) のオーディオ | CC0 | 不要 |
| [OpenGameArt](https://opengameart.org/) の CC0 の項目のみ | CC0 | 不要（項目ごとに確認） |
| [OtoLogic](https://otologic.jp/) | CC BY 4.0 | **必要**。アプリの画面と README に次のように表記します：「使用した音素材：OtoLogic(https://otologic.jp)」または「効果音提供 オトロジック(CC BY 4.0)」 |

使わないもの：Pixabay・Sonniss・Mixkit・魔王魂・効果音ラボ・DOVA-SYNDROME（アプリでのファイル配布が規約上グレー、または対象外のため）。Spotify などの配信音源は BGM・効果音に使わず、声とも重ねません（[Spotify Developer Policy](https://developer.spotify.com/policy)）。

### 声
- AivisSpeech の fumifumi / Lux：ACML 1.0（商用可・クレジット任意）。声のファイルはリポジトリに含めていません。

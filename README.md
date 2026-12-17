# AI-talk-app（teatender）— 話しかけられる AI ラジオ

ブラウザで聴く日本語の AI ラジオです。AI のホストが BGM の上で台本を語り、場面に合わせて効果音を入れます。
聴いている人がいつでも声（または文字）で話しかけると、AI は語りを止めて返事をし、会話が落ち着いたら**言いかけた台本の行**に自然に戻ります。

- サーバーは **Python 3（標準ライブラリだけ）**。追加のパッケージは不要です。
- 既定は**モック**で動きます（有料APIは呼びません）。`GEMINI_API_KEY` があれば、返事に Gemini の無料枠を使います。
- 声の既定は事前読み上げの **阿井田 茂**（`static/voice/aida/`、課金なし）です。無い文や「端末の声」設定時はブラウザの読み上げにフォールバックします。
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
終了は Ctrl+C。`http://127.0.0.1:8768/` は `/play`（フリートーク）へリダイレクトします。旧台本画面は `/legacy` です。

### 環境変数
変数名の一覧は `.env.example` にあります。**キーやトークンの値はコミットしないでください。** キーはすべてサーバー（Render）側だけに置き、ブラウザには出しません。
- `GEMINI_API_KEY`：無料枠の LLM（任意）。**無料枠の入出力は Google の製品改善に使われる場合があります。** 個人情報は話さないでください。
- `GEMINI_PAID_API_KEY`：ガチ用の有料プロジェクトキー（任意）。学習利用なし想定。未設定なら有料 LLM は選べず無料に戻ります。
- `GROQ_API_KEY`：任意の LLM（既定モデル `qwen/qwen3.8-27b`）。
- `GOOGLE_TTS_API_KEY`：Chirp 3 HD（Google Cloud Text-to-Speech）。未設定なら有料 TTS は端末の声へ。
- `TEATENDER_GEMINI_TTS=1`：Gemini TTS を有効化（任意）。
- 残枠：`TEATENDER_FREE_DAILY_LLM_CALLS` / `TEATENDER_FREE_DAILY_TTS_REQUESTS` / `TEATENDER_PAID_DAILY_LLM_CALLS` / `TEATENDER_PAID_DAILY_TTS_CHARS` / `TEATENDER_PAID_MONTHLY_BUDGET_JPY`（既定 1500）。サーバー集計は**メモリのみ**で、Render 再起動でリセットされます（画面は端末集計と大きい方を表示）。
- `NOTION_TEATENDER_TOKEN` ＋ `TEATENDER_NOTION_DATA_SOURCE_ID` / `TEATENDER_NOTION_DATABASE_ID`：Notion の台本DBから「使用OK」の台本を取り込む（任意・読み取り専用）。未設定なら同梱の `scripts_json/` を使います。
- `TEATENDER_PASSCODE`：設定すると合言葉つきで起動します（外から開ける URL で使うとき用）。`HOST` が `127.0.0.1` / `localhost` / `::1` 以外のときは必須です。
- `HOST`：待ち受けアドレス（既定 `127.0.0.1`。Render などでは `0.0.0.0`）
- `PORT`：待ち受けポート（既定 `8765`。`--port` で上書き可。Render は自動で注入）

### 無料／ガチ（有料）の切替
`/play` の ⚙ でキーレーンを明示選択します。「開発・テスト（無料キー）」は `GEMINI_API_KEY` のみ、「本番ゲスト（有料キー）」は `GEMINI_PAID_API_KEY` のみ（両キー併用も手動切替・自動では有料へ上がりません）。番組開始時または途中の「ガチ」トグルでも切替でき、会話は消えません。日次上限やアプリ月予算（既定 ¥1,200）に達したとき、または 402 のときは有料呼び出しを止め／番組を穏やかに締めます（別の有料 API への自動切替はしません）。残枠は `/api/usage` と画面の「AI残枠」に出ます（推定。Chirp は月100万文字の残りも表示）。

## Chirp 3 HD Algieba 聞き比べ

有料 TTS の既定は **Chirp 3 HD Algieba**（ja / en / ko）。Gemini TTS の **dandy_algieba** は ⚙ で A/B 聞き比べ用に残せます（実音声の一括生成はしない・手動の「▶ 試す」のみ）。

1. `/play` を開き、右上の **⚙** を開く。
2. キーレーンを **本番ゲスト（有料キー）**（または両キー併用）にし、声（有料）を **Chirp 3 HD（既定 Algieba）** にする。
3. 「Chirp 3 HD の声」で **Algieba** が選ばれていることを確認し、▶ 試す（サンプル文は言語ごと）。
4. 比較用に声を **Gemini TTS** にし、スタイル **ダンディー（Algieba）** で同じサンプルを ▶ 試す。
5. Chirp は speakingRate のみ（SSML スタイルなし）。既定レートは約 **0.95**（Gemini／端末のテンポとは別）。

サンプル文（`VOICE_COMPARE_LINES`）:
- ja: きょうはティーテンダーの時間です。短い意見を、ひとつ聞かせてください。
- en: This is Tea Tender. Tell me one short thought of yours.
- ko: 오늘은 티텐더 시간이에요. 짧은 생각 하나만 들려주세요.

## Renderで自分専用URLにする（無料）

持ち主のスマホ／iPad からだけ使うための、Render 無料 Web Service 向け手順です（一般公開用ではありません）。クレジットカード不要の Free プランで足ります。

1. [Render](https://render.com/) に GitHub アカウントで登録し、このリポジトリ（`AI-talk-app`）を接続します。
2. Dashboard で **New → Blueprint**（または Web Service）を選び、リポジトリ `AI-talk-app` を指定します。ルートの `render.yaml` が読まれます。
3. プランは **Free** のままにします。
4. Environment で次を入力します（値はダッシュボードだけに置き、**リポジトリには絶対に書かない**）：
   - `GEMINI_API_KEY` … 返事用の Gemini 無料枠キー
   - `TEATENDER_PASSCODE` … 自分だけが知る合言葉（必須。未設定だと外部向け HOST では起動しません）
5. デプロイ後、`https://<サービス名>.onrender.com/`（または `/play`）を開き、合言葉を入れて使います。

注意：
- 無料枠は約15分アイドルするとスリープし、次のアクセスで **約1分** 起き上がります。
- 再起動のたびにディスク上の `logs/` などは消えます（永続ディスクはありません）。
- `GEMINI_API_KEY` や合言葉はコミットしないでください（`.env` も同様）。

Render 上でも阿井田の事前 MP3 はそのまま使えます。ローカルの AivisSpeech エンジン（fumifumi / Lux のライブ合成）には届かないので、それらを選んだときは端末の声に落ちます。

## 阿井田 茂（既定・事前読み上げ）
台本行・定型の返事・沈黙時の一言を、AivisSpeech で事前合成した MP3 として同梱しています。
- 置き場：`static/voice/aida/`（`manifest.json` + `<key>.mp3`）
- **クレジット：** AivisSpeech 阿井田 茂（AivisHub `47e53151-a378-46f3-abee-ce13aa07feb1`, ACML 1.0）
- キー：`sha1(NFKC正規化＋前後空白除去した発話文)` の先頭16桁
- マニフェストに無い文は端末の Web Speech にフォールバックします

## 返事の方式（既定：用意した返事）
- **用意した返事（既定）**：LLM を呼ばず、`reply_pool` / `silence_pool` の定型を再生（課金ゼロ）
- **AIが考える**：Gemini 無料枠などで返事を生成（読み上げは端末の声）

## AivisSpeech（任意・ライブ合成）
1. [AivisSpeech](https://aivis-project.com/) をインストールして起動します（エンジンが `http://127.0.0.1:10101` で待ち受けます）。
2. AivisSpeech の中で、使う声のモデル（fumifumi / Lux。どちらも ACML 1.0 で商用可）を入れておきます。
3. アプリの「⚙ 設定」→「声」で `AivisSpeech fumifumi` か `AivisSpeech Lux` を選びます。
- 別のアドレスで動かすときは `TEATENDER_AIVIS_URL` で指定します。
- 合成した音は `voice_cache/` に保存して使い回します（Git には入りません）。
- 「声: Algieba」は、`tools/make_algieba_clips.py` で事前に作った Gemini TTS のクリップがある文だけ Algieba で読み、無い文は予備の声で読みます（アプリから Gemini TTS は呼びません）。

## 設定パネル（画面右上の「⚙ 設定」）
まだ決めていない項目は、ここでいつでも切り替えられます。
- **BGM の選曲**：dandy / classic / M1 / M2 / M3
- **声**：阿井田 茂（既定） / 端末の声 / AivisSpeech fumifumi / Lux / Algieba（作り置きのみ）
- **返事の方式**：用意した返事（既定） / AIが考える（Gemini無料枠）
- **オープニングの型**：A 夜 / B 朝 / C 話から入る
- **冒頭で「teatender」と名乗るか**
- **確認待ちの台本も出すか**
- **返事の型**（AIが考えるとき：会話向け / 厳しめ）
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
app.py              サーバー（HTTP + API）。/ → /play、旧台本 UI は /legacy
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
- AivisSpeech 阿井田 茂（事前読み上げ・同梱）：ACML 1.0（AivisHub `47e53151-a378-46f3-abee-ce13aa07feb1`）。詳細は `static/voice/aida/README.md`。
- AivisSpeech の fumifumi / Lux（ライブ合成）：ACML 1.0（商用可・クレジット任意）。声のファイルはリポジトリに含めていません。

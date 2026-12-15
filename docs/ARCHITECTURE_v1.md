# teatender v1 — ブラウザで聴く AI ラジオ（日本語）
> 旧 v1 の説明です（当時の README）。今の使い方はリポジトリ直下の README.md を見てください。文中の demo/ はリポジトリに含めていません。


AIホストが台本どおりに語り（約9割は一人語り）、リスナーはいつでも割り込めるラジオ風アプリです。割り込みには短く反応し（質問は最大1つ・禁止パターンなし）、脱線は預かってから**同じ行**へ戻ります。効果音・自作BGMはキューと音響監督が扱い、おすすめ曲は **Spotify 検索リンクのカードだけ**（自動再生なし）。

**依存は Python 3.8+ の標準ライブラリのみ**（追加パッケージ不要）。既定は完全モックで、有料APIは呼びません。

## 起動（これだけ）

```bash
python3 app.py
```

ブラウザで http://127.0.0.1:8765 を開く。終了は Ctrl+C。

```bash
python3 app.py --open          # ブラウザも開く
python3 app.py --port 9000
python3 -m unittest discover -s tests
```

## アーキテクチャ

```mermaid
flowchart TB
  subgraph Browser
    UI[字幕・キューバッジ・リンクカード]
    WA[Web Audio ミキサー<br/>voice+SFX+BGM ducking]
    WS[Web Speech API<br/>STT / TTS / barge-in]
  end
  subgraph Server["Python stdlib server (app.py)"]
    ORCH[Session Orchestrator]
    subgraph Roles
      TK[topic_keeper]
      AD[narrator_advancer]
      SD[sound_director]
      JG[judge + cue_guard]
      CL[closer]
      MEM[memory / taste]
    end
    LLM[LLM Gateway<br/>MockLLM 既定 / LiveLLM スタブ]
    LIB[SoundLibrary<br/>KeywordTagMatcher]
    EXP[shortform export]
  end
  UI -->|text / interrupt| ORCH
  WS -->|transcript| UI
  ORCH --> TK --> AD --> SD --> JG --> CL
  MEM --> ORCH
  SD --> LIB
  ORCH --> LLM
  ORCH -->|events| UI
  UI --> WA
  ORCH --> EXP
```

| 役 | 仕事 |
|---|---|
| topic_keeper | ランダウン、割り込み判定、預かり、戻り文句 |
| narrator_advancer | 短い反応の複数案 |
| sound_director | `play_sfx(tag, intensity)` / タグ照合の動的SFX |
| judge + cue_guard | 禁止パターン検査、SFXは最大2/分・重い話題では無音 |
| closer | 預かりを1つだけ回収 |
| memory / taste | 匿名記憶と好み（mood / JA\|EN\|KO / アーティスト）。PIIなし・「覚えないで」対応 |
| MusicProvider | 候補と Spotify 検索URL文字列のみ。`play()` は listener-side only |

## モックとライブ

| 層 | 既定 | ライブに必要なもの |
|---|---|---|
| LLM | MockLLM（ルール／テンプレ） | `XAI_API_KEY` + `python3 app.py --live --max-live-calls N`（既定1・最大5） |
| 音声 STT/TTS | ブラウザ Web Speech API | サーバ側 `LiveSTTAdapter` / `LiveTTSAdapter` は **無効スタブ**。`TEATENDER_LIVE_SPEECH=1` と明示フラグが無いと起動拒否 |
| 音 | `assets/` の自作 WAV | 商用ストリーミングは使わない |
| 曲 | リンクカードのみ | Spotify API 操作・自動再生・声との重ねはしない（[Developer Policy](https://developer.spotify.com/policy)） |

**10分番組あたりの費用目安（推定）**: ライブ LLM を本格運用した場合、画面表示の目安は約 **¥120 / 10分**（トークン仮定・USD単価・為替150円換算に基づく**推定**。モデル・呼び出し回数・為替で変動。モック実行中は課金ゼロ）。

## 番組の動き（語りモード）

1. オープニングで「基本は一人でしゃべる。いつでも話しかけてよい」と示す  
2. 台本の `[効果音: …]` / `[BGM: …]` がプレースホルダー音を鳴らす  
3. テキスト（または対応ブラウザではマイク）で割り込み → 短く反応 → 動的SFX（sound_director）→ 同じ行へ復帰  
4. `[MUSIC: pick]` で好みプロファイルから1曲紹介 → リンクカード（**自動再生しない**）  
5. 締めで預かりを1つ回収  
6. ショート書き出しは曲区間を切り、`[ここでアプリ内の曲を追加: …]` 目印を残す  

```bash
python3 run_narrator.py --script scripts/sample_narrator_music.md \
  --session-log scripts/sample_session_log.json --export shortform --max-seconds 60
```

## ディレクトリ

```
teatender/
├── app.py                 # 起動エントリ（HTTP + API）
├── radio.py               # single エンジン
├── run_narrator.py / run_pipeline.py
├── static/                # index.html / app.js / styles.css
├── narrator/              # 台本・セッション・taste・sound_library・export
├── pipeline/              # マルチエージェント + banned.py + sound_director + cue_guard
├── speech/                # Web Speech 用ヒント + ライブ無効スタブ
├── prompts/               # システム／各ロールのプロンプト
├── docs/radio_craft.md
├── scripts/               # サンプル台本
├── assets/                # sfx/bgm WAV + mapping.json + sfx_library.json
└── tests/                 # 既存 + sound_director / taste / no-autoplay
```

## 制約（守っていること）

- モック優先。テスト・デモ・CI で有料APIを呼ばない  
- シークレットをコミットしない  
- テレメトリなし  
- 炎上・差別・有害コンテンツを避ける  
- 記憶に名前を残さない（既定）。メール・電話・URLは保存しない。「覚えないで」で破棄  

## ライセンス・音源

`assets/` の音はプレースホルダー（`python3 -m narrator.make_placeholders` で再生成可）。商用利用できるフリー素材や自作音に差し替えてください。著作物の音源は同梱しません。

## アプリ内の効果音・BGM（ライブ再生）
- 音はブラウザの Web Audio でその場で鳴る（動画用の後付けではない）。0円。カタログ: `static/sfx/catalog.json`（一覧ページ `/static/sfx/catalog.html`）
- 音は全部自作（`static/sfx/self/generate_sfx.py` で再生成）。第三者素材のライセンス確認は `docs/sfx_licenses.md`
- 台本のキュー（type=bgm/sfx + mood）→ カタログから毎回同じ音を選ぶ。番組開始・場面転換・締めの音と、BGMのフェードは自動
- リスナーへの返事：Gemini の JSON に任意の `sfx`（「反応」ショートリストのIDだけ有効。無効なら既定のやわらかいピン）。モックは判定に応じた音
- 鳴らした音は区切りごとの時間ログ（`sounds`: seg_id・sfx_id・at_sec・played）に記録
- テスト: `python3 -m unittest tests.test_sfx`

### 番組テーマBGM（bgm_lazy_theme）
- `static/sfx/self/gen_lazy_theme.py` で合成した完全オリジナル曲（v6：AIのしゃべりを邪魔しない下敷き。90BPM・Fメジャー・8小節≒21.3秒ループ。フィル・高音・はじくアタックなし、音量一定。メロディなし・声の帯域1〜4kHzを-5dB。旧版は static/sfx/self/archive/。声との重ねチェックは demo/voice_overlay.py）。
- cue の mood に「ゆるい」「脱力」「ダラダラ」「まったり」「ゆるいジャズベース」などが入ると選ばれる（catalog.json の mood_aliases.lazy）。
- 試聴用: `demo/bgm_lazy_theme_preview.m4a`（約45秒、ループ＋フェードアウト）。

- ナレーション中のBGMダッキング：BGMを 0.25 倍に下げ、同時に BGM バスのローパスを 900Hz まで下げて声の帯域をあける（下げ 0.15 秒・戻し 0.6 秒でなめらかに）。効果音は 0.7 倍のまま。定数は static/app.js の DUCK_BGM / DUCK_LP_HZ。
  **低い男性声向けにハイパスも追加**：しゃべり中だけ BGM を 240Hz のハイパスに（普段は 20Hz＝素通し。声の胸の響き 80〜300Hz をあける）。定数は DUCK_HP_HZ / OPEN_HP_HZ。

### テーマのメロディ（ステム）とジングル
- 口ずさめる自作メロディ（F メジャー・8小節）を、下敷きとは別ファイル **bgm_lazy_theme_melody.wav**（下敷きと同じ長さ）にした。声の帯域とぶつかるので、AI がしゃべっていない間だけ、下敷きと同期して重ねる。
  しゃべり始めで 0.3 秒かけて消し、しゃべり終わって 1.2 秒以上静かなら 0.8 秒かけて戻す（static/app.js の MELODY_OUT / MELODY_IN / MELODY_MIN_SILENCE_MS）。
- テーマ曲の cue イベントに stem_url が付き、Mixer が同じ時刻に 2 本を再生する。ステムは reserved（cue や mood からは選ばれない）。長さが違うと catalog の検証で弾く。
- **jingle_theme.wav**（約4.8秒）：番組の頭と締めの自動の音。catalog.json の theme_jingle で sting_corner / chime_close から差し替わる（アプリのセッションだけ。NarratorSession の theme_jingle=False なら従来どおり）。
- 譜面メモ：docs/theme_melody.md ／ 調べもの：docs/melody_research.md ／ 生成：static/sfx/self/gen_lazy_melody.py
- 確認用：demo/theme_melody_demo.py（試聴ファイルと指標）、demo/melody_gate_check.py（ブラウザで出入りを確認）
- **インパクト案 A/B/C**（テンポ＋シンコペ／決めフレーズ＋ブレイク／ボケとツッコミ）：どれも自作で、ステムとジングルに**ウクレレの明るいストロークとアコギ（フックをなぞる・ハンマリング／スライド風）**を入れた。しゃべり用の下敷きは v6 と同じ「声を遮らない」作り。
  catalog.json の `themes`（default / a / b / c）から、環境変数 `TEATENDER_THEME=a|b|c`（なければ `active_theme`）で選ぶ。選ぶと「ゆるい」の BGM が theme_x_bed（＋ステム theme_x_melody）に、番組の頭・締めがジングル jingle_x に替わる。知らない名前は default に戻す。
  標準は変えていない（default）。生成：static/sfx/self/gen_theme_variants.py ／ 譜面と理由：docs/theme_melody.md ／ 試聴：demo/theme_variants_demo.py → demo/theme_{a,b,c}_preview.m4a、jingle_{a,b,c}.m4a、theme_abc_compare.m4a
- **シーン選曲（標準）**：A/B/C と過去版（v1〜v5）・既存の曲を、場面（番組の頭／区切りの切り替わり／締め）と区切りの雰囲気で使い分ける。しゃべりの下には speech=safe の曲だけ、gap_only の曲はAIが黙っている間（声の前の数秒）だけ。
  catalog.json の `scenes` で編集でき、起動時に検証する。`TEATENDER_THEME=a|b|c|default` を指定するとシーン選曲は使わず、そのテーマだけで流す。選曲の理由は時間ログ（segments[].scene）に残る。
- **ダンディー版（低くて深い男性ラジオ声 Algieba 向け・標準の選曲プロファイル dandy）**：下敷きから低音（ベース・キック）を外し 280Hz のハイパスで 80〜300Hz をあけた D1「スモーキー・シャッフル」（88BPM・Aメジャー）／ D2「サンセット・ストロール」（104BPM・E♭メジャー）。ジャジーな7thのコード、ウクレレ・アコギ、エレピ風。低音とメロディはステム側（しゃべり中は消える）。
  選曲プロファイル：catalog.json の scene_profiles.dandy（標準＝active_scene_profile）。従来の選曲は scenes＝classic のまま残してあり、環境変数 TEATENDER_SCENE_PROFILE=classic で戻せる（TEATENDER_THEME は従来どおり優先。dandy_a / dandy_b も指定できる）。
- **ソニックロゴ案 M1/M2/M3（決めのモチーフ1つから、テーマ・ジングル・場面転換3種・しゃべり用の下敷きまでを作る。低くて深い男性ラジオ声 Algieba 向け）**：M1「ティー・テン・ダー」（Gメジャー・100BPM・カズー風）／ M2「ポ・ポ・ポーン」（Fメジャー・112BPM・口笛風）／ M3「しみじみ・ひとやすみ」（Dメジャー・84BPM・エレピ風）。コール（4音・約2秒）→ アンサー（着地）の形で、しゃべりの下の下敷きはモチーフのリズムだけをウクレレのスタブで写す（低音なし・280Hzハイパス）。メロディとフルのテーマ（gap_only）は声のないすき間だけ。
  選ぶ：環境変数 TEATENDER_SCENE_PROFILE=motif_m1（m2 / m3）。標準は dandy のまま（聞き比べてから決める）。1テーマ固定は TEATENDER_THEME=motif_m1。
  調べもの・譜面（音名とリズム）・測定：docs/motif_design.md ／ 生成：static/sfx/self/gen_theme_motif.py ／ デモ：demo/motif_demo.py（motif_compare.m4a・motif_stings.m4a・motif_with_voice_{ja,en}.m4a）／ テスト：tests/test_motif.py
  詳しくは docs/dandy_voice.md（測定・何を変えたか）／ 生成：static/sfx/self/gen_theme_dandy.py ／ 測定：demo/dandy_metrics.py ／ デモ：demo/algieba_scene_mix.py（algieba_scene_mix_{ja,en}.m4a・algieba_compare_{ja,en}.m4a）／ テスト：tests/test_dandy.py
  詳しくは docs/scenes.md ／ 分類の測定：demo/speech_safety.py ／ デモ：demo/scene_mix_demo.py（scene_mix_demo.m4a・scene_mix_timeline.md）／ ブラウザ確認：demo/gap_gate_check.py

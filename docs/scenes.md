# シーン選曲（場面に合わせて A/B/C と過去版を使い分ける）

**選曲プロファイル**：標準は dandy（低くて深い男性ラジオ声 Algieba 向け。しゃべりの下はベース・キックのない dandy_a / dandy_b だけ。詳細は docs/dandy_voice.md）。以下の表と moods は従来の classic（catalog.json の scenes）の内容で、TEATENDER_SCENE_PROFILE=classic でそのまま使える。
ほかに、ソニックロゴ案の選曲プロファイル motif_m1 / motif_m2 / motif_m3 もある（TEATENDER_SCENE_PROFILE=motif_m1 など。しゃべりの下はその案の下敷きだけ、場面転換は bright / funny / shimi の3種。docs/motif_design.md）。

標準の動き（catalog.json の scenes.mode=scenes）。環境変数 TEATENDER_THEME=a|b|c|default を指定すると、シーン選曲は使わず、そのテーマ1つだけで流す（従来の動き）。
実装：narrator/scenes.py（選曲）／ narrator/session.py（イベントを出す・時間ログ）／ static/app.js（鳴らす・声で消す）。設定は catalog.json の scenes（編集可・起動時に検証）。

## 曲の分類（speech）：測って決めた
demo/speech_safety.py（Open JTalk の声を RMS -20dBFS で重ねて、声のある区間の「声÷音楽」を測る）。**speech_snr_db ＝ダッキングなしでの 1〜4kHz と 300〜3500Hz の低いほう**（ダッキングが効かなくても声が勝てるか）。
**gap_only ＝ リード（メロディ）入り（v1〜v3）、または speech_snr_db < 10dB。** それ以外は safe。結果：static/sfx/self/speech_safety.json、catalog.json の各 BGM の speech / speech_snr_db。

| 曲 | 声÷音楽(dB) | 分類 | メモ |
|---|---|---|---|
| bgm_lazy_theme_v3 | -1.5 | gap_only | リード入り |
| bgm_lazy_theme_v1 | 8.0 | gap_only | リード入り |
| bgm_lazy_theme_v5 | 8.1 | gap_only | 10dB未満。当初の想定（safe）と違う。v5 は「高い音で声が聞こえにくい」と言われて v6 に直した版なので、測定とも合う |
| theme_c_bed | 9.6 | gap_only | 10dB未満（わずかに届かず）。ステム付きで、すき間BGMとして使う |
| theme_b_bed | 10.1 | safe | |
| bgm_bright | 10.5 | safe | |
| bgm_lazy_theme（v6） | 11.1 | safe | |
| bgm_lazy_theme_v2 | 11.7 | gap_only | リード入りと宣言したので gap_only（測定だけなら safe） |
| theme_a_bed | 11.9 | safe | |
| bgm_lazy_theme_v4 | 12.3 | safe | |
| bgm_nostalgic | 13.9 | safe | |
| bgm_calm | 24.3 | safe | |

過去版 v1〜v5 は archive/ の wav（v1・v2 は archive/gen_lazy_theme_v1・v2.py から再生成）をカタログに登録（自作・checked_date 2026-12-14・reserved＝cue からは選ばれない）。

## 場面の決め方（毎回同じ・乱数なし）
- **番組の頭**：ジングルB → テーマのメロディ（v6の下敷き＋ステム）を、最初のひと言の前に4秒。
- **区切りの切り替わり**：区切りの見出し＋キュー（BGM・効果音）の言葉から雰囲気を決める（scenes.moods を上から順に。合わなければ default）。ジングルは前回と同じにならないよう回す。すき間BGMは声の前の2.5〜3秒だけ（なしもある）。しゃべりの下の曲は safe だけ。
  - 笑い・あるある：ジングルC／A ＋ theme_c_bed（gap）→ 下敷き v6／theme_b
  - 気づき・本題：ジングルB／C → theme_b／v4
  - 明るい・テンポ：ジングルA／B ＋ v5（gap）→ theme_a／bright
  - しみじみ・懐かしい：テーマジングル／B ＋ v2（gap）→ v4／nostalgic
  - 落ち着き：テーマジングル／B → calm／nostalgic
  - ゆるい：ジングルC／A／B ＋ v3（gap）→ v6／v4
- **締め**：しゃべり出す前に v1（gap_only）を4秒 → 最後のひと言のあとにテーマジングル → フェードアウト。
- 台本の BGM キューは、その区切りで決めた下敷き（safe）に置き換わる。

## gap_only を声の下に流さない仕組み（3か所）
1. サーバー：下敷き（bed）は safe の曲だけ（起動時の検証で弾く）。台本のキューからは gap_only も reserved も選ばれない。gap_only を action=start で出そうとすると CatalogBackend が例外にする。gap は action=gap（hold_sec 付き）でだけ出て、割り込み返答には出ない。
2. アプリ：Mixer.startGap は、しゃべっている間は鳴らさない。声（文字送り・読み上げ・バージイン）が始まったら 0.3 秒で消して止め、**戻さない**。しゃべりが来なくても待ち時間のあとに自分で消える。ジングル・gap の hold_sec のあいだは次の行を始めない。
3. テスト（tests/test_scenes.py）＋ブラウザ確認（demo/gap_gate_check.py）。

## 時間ログ
segments[].scene（場面・雰囲気・一致した言葉・ジングル・gap・bed・理由）、sound_events[]（scene・action・speech・why つき）、CSV の music_scene 列。

## デモ
demo/scene_mix_demo.py → demo/scene_mix_demo.m4a（約83秒）と demo/scene_mix_timeline.md（どの音が・いつ・なぜ）。

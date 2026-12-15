# アプリ内で鳴らす音のライセンス確認（確認日 2026-12-14）

オーナーの決定：効果音・BGM は **アプリの中でライブで鳴らす**（動画だけの音は不可）。0円。
ここでの「アプリ組み込み」は、公開Webアプリが音のファイルをブラウザへ配り、Web Audio で再生する使い方を指す。
ラベル：【確認済み】= 公式ページを今回開いて文面を確認 / 【未確認】= 読めていない・解釈が分かれる。
**第三者素材は1つもダウンロードしていない・同梱していない。カタログは自作音のみ。**

| 候補 | アプリ組み込み | クレジット | 根拠（URL・確認日） | 判定 |
|---|---|---|---|---|
| Freesound の **CC0** の音 | ○ 【確認済み】CC0 は「ほぼ何をしてもよい（作者を名乗るのは不可）」 | 不要 | https://freesound.org/help/faq/ ・ https://creativecommons.org/publicdomain/zero/1.0/（12/14）。音ごとにライセンスが違い、CC BY / CC BY-NC の音も混在 → **ファイルごとにCC0を確認**。ダウンロードにログインが必要【未確認：APIの規約】 | 使える（CC0の音だけ。個別URLを catalog に記録） |
| Freesound の CC BY / CC BY-NC | CC BY は条件つき○、**NC は不可**（営利の可能性があるため） | CC BY は必要 | 同上 | CC0 以外は使わない |
| **Pixabay** 効果音（Content License） | 【未確認】明記なし。禁止事項「**Standalone**（手を加えず元の形のまま）で販売・配布」。アプリがwavをそのままURLで配る形は Standalone 配布に当たりうる。複数素材を組み合わせて「新しい作品」にすれば Standalone ではない、と書かれている | 不要 | https://pixabay.com/service/license-summary/ ・ https://pixabay.com/service/terms/（最終更新 2026-10-20、12/14） | **アプリでは使わない**（グレー）。動画に混ぜる用途は可 |
| **OtoLogic** | ○ 【確認済み】CC BY 4.0。メディア・営利・改変の制限なし。FAQ に「ゲームやアプリなら画面内に表記」とある | **必要**（例：「使用した音素材：OtoLogic(https://otologic.jp)」「効果音提供 オトロジック(CC BY 4.0)」）。アプリの画面・Readme・ストア説明でも可 | https://otologic.jp/free/license.html ・ https://otologic.jp/free/faq.html（12/14）。クレジット用の公式「フォーム」は見つからず、FAQの例文のみ【未確認】。クレジット不要の有償ライセンスもある | 使える（クレジット表示つき）。catalog に credit_required=true |
| **Kenney** のオーディオ | ○ 【確認済み】公式サポートで「全アセットは CC0、商用可、表記不要」 | 不要 | https://kenney.nl/support ・ https://kenney.nl/assets/interface-sounds（「CC0 License」表示、12/14）。パックごとの同梱ライセンスは個別に見る【未確認：他パック】 | 使える（Interface Sounds などCC0表示のパック） |
| **Sonniss GDC バンドル**（v2.0, 2026-08-27 発効） | 【未確認・グレー】アプリ・インタラクティブ作品での同期利用は可。ただし「効果音そのものをファイルや装置・サービスの出力として供給する」利用は対象外、第三者への配布も不可。さらに「AI の学習・開発・強化に使うことは禁止」 | 不要 | https://sonniss.com/gdc-bundle-license/（12/14）。公開Webアプリが音のファイルを配る形はファイル供給とみなされる恐れ。AI連携アプリで「AI利用」条項の解釈も不明 | **使わない**（動画・ゲームの完成物に組み込む使い方向け） |
| Mixkit 効果音（Sound Effects Free License） | 【未確認】Web・ゲーム内での利用は可だが「**ツールやテンプレート**での単体再配布は不可」。アプリが当たるかは User Terms 次第で未読 | 不要 | https://mixkit.co/license/modal/sfxFree/（12/14） | アプリでは使わない（未確認） |
| OpenGameArt の **CC0** の項目 | ○（項目ごとにCC0・CC BY・GPL が混在） | CC0は不要 | https://opengameart.org/content/faq（12/14）。ライセンスは作品ごと | 個別に確認すれば使える（今回は未使用） |
| 魔王魂（楽曲） | 【未確認】商用可・表記は任意だが「曲そのものを素材として再配布」「AIによるアレンジ・学習」は禁止。アプリがファイルを配る形はグレー | 任意 | https://maou.audio/rule/（12/14） | 使わない |
| 効果音ラボ / DOVA-SYNDROME | ✕（オーナー指定で除外） | – | 利用規約上、アプリ利用・利用者が取り出せる形に制限あり | アプリでは使わない（動画用のみ） |

## 2026-12-15 追加（AI効果音・冒頭くじ）

すべて `generate_sfx.py` の自作合成。第三者ダウンロードなし。声の「やったー」は CC0 の適切なものが見つからなかったため、**やわらかい上昇チャイム（sfx_yay）で代用**。

| ID | ファイル | 用途 | source | license | 備考 |
|---|---|---|---|---|---|
| sfx_yay | self/sfx_yay.wav | うれしい知らせ | self | 自作 | 声はや使わず Cheerful チャイム |
| sfx_topic_change | self/sfx_topic_change.wav | 話題転換 | self | 自作 | 短い2音 |
| sfx_wow | self/sfx_wow.wav | おどろき | self | 自作 | ガラス質にしないベル |
| sfx_applause | self/sfx_applause.wav | 達成 | self | 自作 | 木琴タップ連打（ブザーなし） |
| lottery_rattle | self/lottery_rattle.wav | おみくじガラガラ | self | 自作 | シェイカー風ピンクノイズ粒 |
| lottery_tada | self/lottery_tada.wav | おみくじジャーン | self | 自作 | 短いファンファーレ風 |

除外方針は従来どおり：Pixabay / Sonniss / Mixkit / 魔王魂 / 効果音ラボ / DOVA は使わない。

## 結論
- **今回のカタログは全部「自作」**（`static/sfx/self/generate_sfx.py` が numpy で合成）。権利は本プロジェクトのもの、クレジット不要、0円。
- 第三者素材を足すなら、**CC0（Kenney・Freesound の CC0・OGA の CC0）** を第一候補にする。OtoLogic は CC BY 4.0 なので、画面内に表記を出す仕組みが必要。
- 追加するときは `static/sfx/catalog.json` に `source`（URL）・`license`（CC0 / CC BY 4.0 / Public Domain のみ受付）・`credit_required`・`checked_date` を書く。**条件を満たさないと起動時の検証（`narrator/sfx_catalog.py`）が拒否する**。
- 本物の弁護士の見解ではない。公開前に、使う音ごとにそのページの文面を再確認すること。

"""開口→名乗り→話題→往復の E2E ハーネス回帰。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from freetalk import lottery_topics  # noqa: E402
from freetalk.conversation_harness import ConversationHarness  # noqa: E402
from speech.echo import is_echo  # noqa: E402


SONG_TOPIC = {
    "id": "t_song",
    "title": "思春期の歌は、20代後半からの方が響く",
    "summary": "",
    "viewpoints": [], "questions": [], "tags": [], "neta": [],
    "source": "notion",
}


class StructuralNameJudgeTests(unittest.TestCase):
    def test_rejects_polite_and_ack_forms(self):
        bad = [
            "分かりました", "分かりましたよ", "はいはい", "オッケーです",
            "お願いします", "大丈夫です", "えーっと",
            "OK", "sure", "got it", "네", "알겠습니다",
            "D", "か", "とか よく聞いてた",
        ]
        for raw in bad:
            self.assertTrue(lottery_topics.is_not_a_name(raw, "ja"), raw)
            self.assertIsNone(lottery_topics.extract_guest_name(raw, "ja"), raw)

    def test_extracts_name_patterns(self):
        self.assertEqual(lottery_topics.extract_guest_name("みどりです", "ja"), "みどり")
        self.assertEqual(lottery_topics.extract_guest_name("みどりって呼んで", "ja"), "みどり")
        self.assertEqual(lottery_topics.extract_guest_name("みどりでお願いします", "ja"), "みどり")
        self.assertEqual(lottery_topics.extract_guest_name("Call me Alex", "en"), "Alex")
        self.assertEqual(lottery_topics.extract_guest_name("준이라고 불러 주세요", "ko"), "준이")

    def test_llm_parse_none(self):
        self.assertIsNone(lottery_topics.parse_llm_name_reply("NONE"))
        self.assertIsNone(lottery_topics.parse_llm_name_reply("分かりました"))
        self.assertEqual(lottery_topics.parse_llm_name_reply("みどり"), "みどり")


class ConversationHarnessE2ETests(unittest.TestCase):
    def test_wakari_mashita_nudge_then_default(self):
        h = ConversationHarness(SONG_TOPIC, lang="ja", llm="mock", lottery=False)
        out = h.run_opening_to_exchanges(
            ["分かりました", "分かりました"],
            ["学生のころよく聴いてた曲があります", "スピッツが好きでした"],
            expect_default_name=True,
        )
        self.assertEqual(out["guest_name"], "あなた")
        host = "\n".join(h.host_lines())
        self.assertIn("呼び名を一言で", host)
        self.assertNotIn("分かりましたさん", host)
        self.assertIn("思春期の歌", host)
        self.assertIn("聴いてた曲", host)
        self.assertRegex(host, r"[？?]")

    def test_short_fragments_do_not_become_names(self):
        h = ConversationHarness(SONG_TOPIC, lang="ja", llm="mock", lottery=False)
        h.run_opening_to_exchanges(
            ["D", "か"],
            ["とか よく聞いてた", "朝の通勤中ですね"],
            expect_default_name=True,
        )
        self.assertEqual(h.session.guest_name, "あなた")
        self.assertNotIn("Dさん", "\n".join(h.host_lines()))
        self.assertNotIn("かさん", "\n".join(h.host_lines()))

    def test_real_name_then_topic_question(self):
        h = ConversationHarness(SONG_TOPIC, lang="ja", llm="mock", lottery=False)
        h.run_opening_to_exchanges(
            ["みどり"],
            ["スピッツの空も飛べるはず", "高校のころ毎日聴いてました"],
            expect_name="みどり",
        )
        host = "\n".join(h.host_lines())
        self.assertIn("みどりさん", host)
        self.assertIn("きょうの話", host)
        self.assertIn("思春期の歌", host)
        self.assertIn("？", host)

    def test_llm_assist_used_when_ambiguous(self):
        """ルールで落とせず曖昧なときだけ無料 LLM。モッククライアントを注入。"""
        client = MagicMock()
        client.key_present = True
        client.generate.return_value = {"text": "NONE"}

        h = ConversationHarness(SONG_TOPIC, lang="ja", llm="mock", lottery=False)
        # ルールで拒否される文は LLM に行かない
        self.assertIsNone(h.session._resolve_guest_name("分かりました"))
        client.generate.assert_not_called()

        # 曖昧扱いの短文だけ LLM（ここではテスト用に is_not_a_name をすり抜けにくいので
        # _llm_extract_guest_name を直接）
        with mock.patch("llm_provider.llm_key_present", return_value=True), \
             mock.patch("llm_provider.make_llm_client", return_value=client):
            got = h.session._llm_extract_guest_name("ミド")
            self.assertIsNone(got)
            client.generate.assert_called()
            sys_prompt = client.generate.call_args[0][0]
            self.assertIn("NONE", sys_prompt)


class OpeningEchoGateTests(unittest.TestCase):
    def test_opening_lines_in_echo_window(self):
        open1 = "ティーテンダー。"
        open2 = "どうも。AIが司会の、十分くらいのラジオです。いつでもやめて大丈夫です。"
        open3 = "偽名でも本名でも、好きなように自分を名乗ってください。私も好きに呼びます。"
        recent = [open1, open2, open3]
        # ホスト文そのものはエコー
        self.assertTrue(is_echo(open3, open3, recent))
        # 開口の少し前の文も窓に残る
        self.assertTrue(is_echo(open2, open3, recent))
        # 「分かりました」はホストに無いのでエコーではない（名前誤判定の原因は別）
        self.assertFalse(is_echo("分かりました", open3, recent))

    def test_play_js_opening_gate_constants(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("ECHO_COMPARE_LIMIT = 4", js)
        self.assertIn("AI_SPEAK_GATE_END_OPENING_MS", js)
        self.assertIn("AI_SPEAK_GATE_END_MS = 900", js)
        self.assertIn("isPartialPhraseEcho", js)
        self.assertIn("openingStage", js)
        self.assertIn("applyChunkMeta", js)


class HostEchoNeverBecomesGuestTurnTests(unittest.TestCase):
    """オーナー再現：ゲスト無言なのにホストが自分の質問断片で会話を進める問題。"""

    def test_partial_host_phrases_rejected_server_side(self):
        h = ConversationHarness(SONG_TOPIC, lang="ja", llm="mock", lottery=False)
        h.start()
        h.guest("みどり")
        before = [t for t in h.session.turns if t.get("role") == "listener"]
        # ホストが聞いた選択肢・語幹をそのまま返す → エコー拒否、listener 増えない
        for fake in ("違う感じ", "変わった", "重なるところ"):
            # 直近ホスト文にそれらが含まれるよう、明示的にホスト文を積む
            h.session.turns.append({
                "role": "host",
                "text": "いま聴き直すと、昔と同じ気持ちになりますか？それとも違う感じですか？"
                        "受け取り方はどう変わりましたか？重なるところは何かありますか？",
                "phase": "invite",
            })
            pack = h.session.next_chunk(listener=fake)
            self.assertTrue(pack.get("echo_ignored") or pack.get("keep_waiting"), fake)
            self.assertTrue(pack.get("awaiting_listener"), fake)
        after = [t for t in h.session.turns if t.get("role") == "listener"]
        self.assertEqual(len(after), len(before))
        host_blob = "\n".join(t.get("text") or "" for t in h.session.turns if t.get("role") == "host")
        self.assertNotIn("違う感じ、ですか", host_blob)
        self.assertNotIn("重なるところ、ですね", host_blob)

    def test_silence_does_not_invent_guest_answer(self):
        h = ConversationHarness(SONG_TOPIC, lang="ja", llm="mock", lottery=False)
        h.start()
        h.guest("みどり")
        listeners_before = [t.text for t in h.turns if t.role == "guest"]
        nudge = h.silence()
        self.assertTrue(nudge.get("invite_nudge") or "ゆっくり" in (nudge.get("text") or ""))
        again = h.silence()
        self.assertTrue(again.get("keep_waiting") or (again.get("hum") or {}).get("played"))
        self.assertTrue(again.get("awaiting_listener"))
        # 沈黙で listener ターンが増えない・ホストが受け取り台詞を作らない
        listeners = [t for t in h.session.turns if t.get("role") == "listener"]
        self.assertEqual([t["text"] for t in listeners], ["みどり"])
        self.assertEqual(listeners_before, ["みどり"])
        for t in h.session.turns:
            if t.get("role") == "host":
                self.assertNotRegex(t.get("text") or "", r"^(あるよ|違う感じ|変わった|重なるところ)、")

    def test_real_guest_reply_still_accepted(self):
        h = ConversationHarness(SONG_TOPIC, lang="ja", llm="mock", lottery=False)
        h.start()
        h.guest("みどり")
        pack = h.guest("高校のころスピッツを毎朝聴いてました")
        self.assertFalse(pack.get("echo_ignored"))
        self.assertEqual(h.session.turns[-2]["role"], "listener")
        self.assertIn("スピッツ", h.session.turns[-2]["text"])


if __name__ == "__main__":
    unittest.main()

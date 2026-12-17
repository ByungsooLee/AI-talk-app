"""AI効果音ゲートと冒頭くじ（モックのみ・ネットなし）。"""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from freetalk import FreeTalkSession, SYSTEM_PROMPT  # noqa: E402
from freetalk import ai_sfx as ai_sfx_mod  # noqa: E402
from freetalk import lottery_topics  # noqa: E402
import topics  # noqa: E402


class AiSfxGateTests(unittest.TestCase):
    def test_allowlist_and_aliases(self):
        self.assertEqual(ai_sfx_mod.normalize_tag("yay"), "yay")
        self.assertEqual(ai_sfx_mod.normalize_tag("happy"), "yay")
        self.assertEqual(ai_sfx_mod.normalize_tag("buzzer"), "none")
        self.assertEqual(ai_sfx_mod.normalize_tag("fail"), "none")
        self.assertNotIn("buzzer", ai_sfx_mod.ALLOWLIST)

    def test_soft_limits_default(self):
        g = ai_sfx_mod.AiSfxGate(mode="soft", clock=lambda: 100.0)
        lim = g.limits()
        self.assertEqual(lim["max_per_show"], 3)
        self.assertEqual(lim["cooldown_sec"], 90)
        self.assertEqual(lim["first_sec"], 30)

    def test_normal_limits(self):
        g = ai_sfx_mod.AiSfxGate(mode="normal", clock=lambda: 100.0)
        lim = g.limits()
        self.assertEqual(lim["max_per_show"], 5)
        self.assertEqual(lim["cooldown_sec"], 60)

    def test_off_mode(self):
        g = ai_sfx_mod.AiSfxGate(mode="off", clock=lambda: 100.0)
        d = g.decide("yay", "happy", guest_text="やった", show_elapsed_sec=60)
        self.assertFalse(d["played"])
        self.assertEqual(d["skip_cause"], "mode_off")

    def test_too_early(self):
        g = ai_sfx_mod.AiSfxGate(mode="normal", clock=lambda: 10.0)
        d = g.decide("wow", "surprise", guest_text="えっ", show_elapsed_sec=10)
        self.assertFalse(d["played"])
        self.assertEqual(d["skip_cause"], "too_early")

    def test_sensitive_force_none(self):
        g = ai_sfx_mod.AiSfxGate(mode="normal", clock=lambda: 100.0)
        d = g.decide("yay", "news", guest_text="病気が治った", show_elapsed_sec=60)
        self.assertFalse(d["played"])
        self.assertEqual(d["skip_cause"], "sensitive_topic")

    def test_mocking_force_none(self):
        g = ai_sfx_mod.AiSfxGate(mode="normal", clock=lambda: 100.0)
        d = g.decide("applause", "joke", guest_text="あいつはバカだ", show_elapsed_sec=60)
        self.assertFalse(d["played"])
        self.assertEqual(d["skip_cause"], "mocking_or_sarcasm")

    def test_cooldown_same_tag(self):
        t = [100.0]

        def clock():
            return t[0]

        g = ai_sfx_mod.AiSfxGate(mode="normal", clock=clock)
        d1 = g.decide("yay", "happy", guest_text="合格した", show_elapsed_sec=60)
        self.assertTrue(d1["played"])
        t[0] = 130.0  # 30s later < 60s cooldown
        d2 = g.decide("yay", "again", guest_text="また合格", show_elapsed_sec=90)
        self.assertFalse(d2["played"])
        self.assertEqual(d2["skip_cause"], "cooldown_same_tag")
        t[0] = 170.0
        d3 = g.decide("yay", "later", guest_text="うれしい", show_elapsed_sec=120)
        self.assertTrue(d3["played"])

    def test_show_cap_soft(self):
        t = [100.0]

        def clock():
            return t[0]

        g = ai_sfx_mod.AiSfxGate(mode="soft", clock=clock)
        tags = ("yay", "wow", "applause", "topic_change")
        for i, tag in enumerate(tags):
            t[0] = 100.0 + i * 100
            d = g.decide(tag, "ok", guest_text="よかった", show_elapsed_sec=60 + i * 100)
            if i < 3:
                self.assertTrue(d["played"], tag)
            else:
                self.assertFalse(d["played"])
                self.assertEqual(d["skip_cause"], "show_cap")

    def test_prompt_mentions_sfx_schema(self):
        self.assertIn('"sfx"', SYSTEM_PROMPT)
        self.assertIn("sfx_reason", SYSTEM_PROMPT)
        self.assertIn("applause", SYSTEM_PROMPT)


class LotteryTopicsTests(unittest.TestCase):
    def test_about_thirty_per_lang(self):
        for lang in ("ja", "en", "ko"):
            items = lottery_topics.list_topics(lang)
            self.assertGreaterEqual(len(items), 28, lang)
            self.assertLessEqual(len(items), 35, lang)
            self.assertTrue(all(t["source"] == "builtin_lottery" for t in items))

    def test_no_repeat_until_exhausted(self):
        rng = __import__("random").Random(0)
        seen = set()
        for _ in range(30):
            t = lottery_topics.draw("ja", exclude_ids=seen, rng=rng)
            self.assertNotIn(t["id"], seen)
            seen.add(t["id"])

    def test_intro_has_no_real_name_push(self):
        intro = lottery_topics.intro_lines("ja")
        self.assertIn("偽名でも本名でも、好きなように自分を名乗ってください。私も好きに呼びます。", intro["text"])
        self.assertNotIn("本名はいりません", intro["text"])
        self.assertNotIn("本名はいらなくて", intro["text"])
        self.assertTrue(intro["invite"])
        for lang in ("ja", "en", "ko"):
            blob = lottery_topics.intro_lines(lang)["text"]
            for bad in lottery_topics.FORBIDDEN_NAME_PHRASES:
                self.assertNotIn(bad, blob)

    def test_extract_guest_name(self):
        self.assertEqual(lottery_topics.extract_guest_name("たろうです", "ja"), "たろう")
        self.assertEqual(lottery_topics.extract_guest_name("Call me Alex", "en"), "Alex")
        self.assertIsNone(lottery_topics.extract_guest_name("スキップで", "ja"))
        self.assertIsNone(lottery_topics.extract_guest_name("分かった", "ja"))
        self.assertIsNone(lottery_topics.extract_guest_name("はい", "ja"))


class FreeTalkLotterySessionTests(unittest.TestCase):
    def setUp(self):
        self.topic = {
            "id": "warmup", "title": "雑談", "summary": "",
            "viewpoints": [], "questions": [], "tags": ["warmup"], "neta": [],
            "source": "warmup",
        }

    def test_start_lottery_intro(self):
        sess = FreeTalkSession(self.topic, lang="ja", llm="mock", lottery=True, lottery_chat_sec=60)
        pack = sess.start()
        self.assertEqual(pack["phase"], "opening")
        self.assertEqual(pack["lottery"]["stage"], "warmup")
        self.assertEqual(pack.get("opening_stage"), "await_name")
        self.assertIn("十分", pack["text"])
        self.assertIn("ティーテンダー", pack["text"])
        self.assertIn("偽名でも本名でも", pack["text"])
        self.assertNotIn("本名はいりません", pack["text"])
        kinds = [e["kind"] for e in pack["events"]]
        self.assertEqual(kinds[0], "jingle")
        self.assertIn("jingle_dandy_a", pack["events"][0].get("url") or "")
        self.assertAlmostEqual(pack["events"][0].get("wait_sec"), 4.8, places=1)
        speeches = [e["text"] for e in pack["events"] if e.get("kind") == "speech"]
        self.assertTrue(any("ティーテンダー" in (t or "") for t in speeches))

    def test_guest_name_then_first_question(self):
        sess = FreeTalkSession(self.topic, lang="ja", llm="mock", lottery=True, lottery_chat_sec=60)
        sess.start()
        from tests.freetalk_helpers import give_name
        pack = give_name(sess, "みどりです")
        self.assertEqual(sess.guest_name, "みどり")
        self.assertEqual(sess.opening_stage, "done")
        self.assertIn("みどり", pack["text"])
        # lottery warmup 中は ambient、実話題なら話題導入
        self.assertTrue(
            "どんな音" in pack["text"]
            or "今日の話題" in pack["text"]
            or "きょうの話題" in pack["text"]
            or "きょうの話" in pack["text"]
        )
        self.assertEqual(pack.get("guest_name"), "みどり")

    def test_name_silence_nudge_then_skip(self):
        sess = FreeTalkSession(self.topic, lang="ja", llm="mock", lottery=True, lottery_chat_sec=60)
        sess.start()
        nudge = sess.next_chunk(silence=True)
        self.assertTrue(
            nudge.get("invite_nudge")
            or "呼べ" in nudge["text"]
            or "呼" in nudge["text"]
            or "一言" in nudge["text"]
        )
        self.assertEqual(sess.opening_stage, "await_name")
        q = sess.next_chunk(silence=True)
        self.assertEqual(sess.opening_stage, "done")
        self.assertTrue("どんな音" in q["text"] or "今日の話題" in q["text"] or "きょうの話" in q["text"])
        self.assertIn(sess.guest_name, (None, ""))

    def test_lottery_warn_then_draw(self):
        clock = {"t": 0.0}

        def now():
            return clock["t"]

        sess = FreeTalkSession(
            self.topic, lang="ja", llm="mock", lottery=True, lottery_chat_sec=30, clock=now,
        )
        sess.start()
        clock["t"] = 5.0
        from tests.freetalk_helpers import give_name
        give_name(sess, "たろう")
        clock["t"] = 22.0  # warn at 20
        warn = sess.next_chunk(listener="きょうは晴れですね")
        self.assertEqual(warn["lottery"]["stage"], "warn")
        self.assertIn("そろそろ", warn["text"])
        self.assertFalse(warn["lottery"].get("drawn"))
        clock["t"] = 35.0
        pack = sess.next_chunk(listener="空がきれい")
        self.assertTrue(pack["lottery"]["drawn"])
        kinds = [e["kind"] for e in pack["events"]]
        self.assertIn("sfx", kinds)
        self.assertIn("lottery_reveal", kinds)
        urls = [e.get("url") for e in pack["events"] if e.get("kind") == "sfx"]
        self.assertTrue(any("lottery_rattle" in (u or "") for u in urls))
        self.assertTrue(any("lottery_tada" in (u or "") for u in urls))
        title = pack["lottery"]["title"]
        self.assertTrue(title)
        self.assertTrue(any(e.get("kind") == "lottery_reveal" and e.get("title") == title for e in pack["events"]))

    def test_redraw_no_duplicate_until_pool_empty(self):
        sess = FreeTalkSession(self.topic, lang="ja", llm="mock", lottery=True, lottery_chat_sec=1)
        sess.start()
        first = sess.redraw_lottery()
        second = sess.redraw_lottery()
        self.assertNotEqual(first["lottery"]["topic_id"], second["lottery"]["topic_id"])

    def test_lottery_off_skips_warmup_box(self):
        snap = topics.load_snapshot()["topics"][0]
        sess = FreeTalkSession(snap, lang="ja", llm="mock", lottery=False)
        pack = sess.start()
        self.assertFalse(pack.get("lottery", {}).get("enabled", True) if "lottery" in pack else True)
        # lottery disabled: stage off, no builtin lottery draw on start
        self.assertEqual(sess.lottery_stage, "off")

    def test_invite_nudge_then_keeps_waiting(self):
        sess = FreeTalkSession(self.topic, lang="ja", llm="mock", lottery=False, target_min=10)
        sess.start()
        # ラジオ開口の名乗りを済ませてから、質問後の促しを検証
        from tests.freetalk_helpers import give_name
        give_name(sess, "みどり")
        nudge = sess.next_chunk(silence=True)
        self.assertTrue(nudge.get("invite_nudge") or "ゆっくり" in nudge["text"])
        self.assertTrue(nudge.get("awaiting_listener"))
        cont = sess.next_chunk(silence=True)
        # 沈黙ではゲストの代わりに答えず待ち続ける（develop へ勝手に進まない）
        self.assertTrue(cont.get("keep_waiting") or (cont.get("hum") or {}).get("played"))
        self.assertTrue(cont.get("awaiting_listener"))
        listener_turns = [t for t in sess.turns if t.get("role") == "listener"]
        # みどり + 名前確認の「はい」。沈黙で捏造しない
        self.assertEqual([t.get("text") for t in listener_turns], ["みどり", "はい"])


class FreeTalkAiSfxSessionTests(unittest.TestCase):
    def setUp(self):
        self.topic = topics.load_snapshot()["topics"][0]

    def test_guest_reply_can_play_ai_sfx(self):
        clock = {"t": 0.0}

        def now():
            return clock["t"]

        sess = FreeTalkSession(
            self.topic, lang="ja", llm="mock", lottery=False, ai_sfx_mode="normal", clock=now,
        )
        sess.start()
        from tests.freetalk_helpers import give_name
        give_name(sess, "ゆき")
        clock["t"] = 60.0

        def mock_chunk(phase, wrap_mode="none"):
            return {
                "text": "合格おめでとう。いちばんうれしかった瞬間はいつですか？",
                "phase": "react", "invite": True, "lang": "ja",
                "summary_update": "guest passed exam",
                "sfx": "yay", "sfx_reason": "happy news",
            }

        with mock.patch.object(sess, "_mock_chunk", side_effect=mock_chunk):
            pack = sess.next_chunk(listener="試験に合格しました")
        self.assertTrue(pack["ai_sfx"]["played"])
        self.assertEqual(pack["ai_sfx"]["tag"], "yay")
        self.assertTrue(any(e.get("kind") == "ai_sfx" for e in pack["events"]))
        kinds = [e["kind"] for e in pack["events"]]
        self.assertLess(kinds.index("ai_sfx"), kinds.index("speech"))

    def test_sensitive_guest_skips(self):
        clock = {"t": 0.0}

        def now():
            return clock["t"]

        sess = FreeTalkSession(
            self.topic, lang="ja", llm="mock", lottery=False, ai_sfx_mode="normal", clock=now,
        )
        sess.start()
        from tests.freetalk_helpers import give_name
        give_name(sess, "ゆき")
        clock["t"] = 60.0

        def mock_chunk(phase, wrap_mode="none"):
            return {
                "text": "つらいときもありますよね。いまはどんな感じですか？",
                "phase": "react", "invite": True, "lang": "ja",
                "summary_update": "illness",
                "sfx": "yay", "sfx_reason": "should be forced none",
            }

        with mock.patch.object(sess, "_mock_chunk", side_effect=mock_chunk):
            pack = sess.next_chunk(listener="病気で入院していました")
        self.assertFalse(pack["ai_sfx"]["played"])
        self.assertEqual(pack["ai_sfx"]["skip_cause"], "sensitive_topic")

    def test_wav_files_exist(self):
        for name in (
            "sfx_yay.wav", "sfx_topic_change.wav", "sfx_wow.wav", "sfx_applause.wav",
            "lottery_rattle.wav", "lottery_tada.wav",
        ):
            p = ROOT / "static" / "sfx" / "self" / name
            self.assertTrue(p.is_file(), name)
            self.assertGreater(p.stat().st_size, 500)


if __name__ == "__main__":
    unittest.main()

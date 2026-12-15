"""継続（途中切れのつなぎ合わせ）のオフラインテスト。urlopenを差し替え、実ネットワークは使わない。"""
import io
import json
import sys
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import radio  # noqa: E402


class FakeResp:
    def __init__(self, text, finish, pt, ct):
        self.body = json.dumps({"choices": [{"message": {"content": text}, "finish_reason": finish}],
                                "usage": {"prompt_tokens": pt, "completion_tokens": ct}}).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_urlopen(responses):
    it = iter(responses)
    def _open(req, timeout=None):
        r = next(it)
        if isinstance(r, Exception):
            raise r
        return r
    return mock.MagicMock(side_effect=_open)


MSGS = [{"role": "system", "content": "sys"}, {"role": "user", "content": "冒頭をどうぞ"}]


class ContinuationTests(unittest.TestCase):
    def run_complete(self, responses, max_calls, max_cont=2):
        client = radio.LiveClient(max_calls, max_cont, api_key="test-key")
        opener = fake_urlopen(responses)
        err = io.StringIO()
        with mock.patch("radio.urllib.request.urlopen", opener), redirect_stderr(err):
            result = client.complete(MSGS, 300)
        return result, opener, err.getvalue()

    def test_cap1_skips_continuation(self):
        (text, tin, tout, est, calls), opener, err = self.run_complete(
            [FakeResp("こんにちは。今日は雨の", "length", 100, 300)], max_calls=1)
        self.assertEqual(text, "こんにちは。今日は雨の")
        self.assertEqual(opener.call_count, 1)
        self.assertEqual((calls, tin, tout, est), (1, 100, 300, False))
        self.assertIn("継続はスキップ", err)

    def test_cap3_stitches(self):
        (text, tin, tout, est, calls), opener, err = self.run_complete(
            [FakeResp("こんにちは。今日は雨の", "length", 100, 300),
             FakeResp("日の話をします。", "stop", 420, 50)], max_calls=3)
        self.assertEqual(text, "こんにちは。今日は雨の日の話をします。")
        self.assertEqual(opener.call_count, 2)
        self.assertEqual((calls, tin, tout, est), (2, 520, 350, False))
        # 継続リクエストには部分応答と継続指示が含まれる
        sent = json.loads(opener.call_args_list[1].args[0].data)
        self.assertEqual(sent["messages"][-2], {"role": "assistant", "content": "こんにちは。今日は雨の"})
        self.assertEqual(sent["messages"][-1]["content"], radio.CONTINUE_MSG)
        self.assertLessEqual(sent["max_tokens"], radio.LIVE_MAX_TOKENS)

    def test_unnatural_ending_triggers_without_length(self):
        (text, *_r), opener, _ = self.run_complete(
            [FakeResp("それでは", "stop", 10, 5), FakeResp("始めましょう。", "stop", 20, 5)], max_calls=2)
        self.assertEqual(text, "それでは始めましょう。")

    def test_max_continuations_and_repeat_and_empty_guards(self):
        (text, *_r), opener, err = self.run_complete(
            [FakeResp("一。二の", "length", 1, 1), FakeResp("二の", "length", 1, 1)], max_calls=5)
        self.assertEqual(text, "一。二の")
        self.assertIn("繰り返し", err)
        (text, *_r), opener, err = self.run_complete(
            [FakeResp("一の", "length", 1, 1), FakeResp("  ", "length", 1, 1)], max_calls=5)
        self.assertIn("空", err)
        (text, *_r), opener, err = self.run_complete(
            [FakeResp("一の", "length", 1, 1), FakeResp("二の", "length", 1, 1),
             FakeResp("三の", "length", 1, 1)], max_calls=5, max_cont=2)
        self.assertEqual(text, "一の二の三の")
        self.assertEqual(opener.call_count, 3)
        self.assertIn("継続回数の上限", err)

    def test_hard_max(self):
        self.assertEqual(radio.LiveClient(99, api_key="k").max_calls, radio.LIVE_CALLS_HARD_MAX)

    def run_main(self, responses, extra=()):
        opener = fake_urlopen(responses)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("radio.urllib.request.urlopen", opener), \
             mock.patch.dict("os.environ", {"XAI_API_KEY": "test-key"}), \
             mock.patch("sys.stdin", io.StringIO("猫動画\n終わり\n")), \
             redirect_stdout(out), redirect_stderr(err):
            tracker = radio.main(["--topic", "雨", "--live", "--quiet-payload", *extra])
        return tracker, opener, out.getvalue(), err.getvalue()

    def test_main_urlerror_falls_back_with_summary(self):
        tracker, opener, out, err = self.run_main([urllib.error.URLError("no route")])
        self.assertEqual(opener.call_count, 1)
        self.assertIn("モックに切り替え", err)
        self.assertIn("[セッション合計]", err)
        self.assertEqual(tracker.turns, 3)

    def test_main_httperror_and_timeout_keep_summary(self):
        for exc in (urllib.error.HTTPError(radio.API_URL, 401, "Unauthorized", {}, io.BytesIO(b"bad key")),
                    TimeoutError("timed out")):
            tracker, opener, out, err = self.run_main([exc])
            self.assertIn("[セッション合計]", err)
            self.assertEqual(tracker.turns, 3)

    def test_main_cap1_live_opening_then_mock(self):
        tracker, opener, out, err = self.run_main([FakeResp("こんにちは。（間）", "stop", 1500, 200)])
        self.assertEqual(opener.call_count, 1)
        self.assertIn("以降はモック", err)
        sent = json.loads(opener.call_args_list[0].args[0].data)
        self.assertIn(f"約{int(radio.LIVE_MAX_TOKENS * radio.LIVE_CHARS_PER_TOKEN)}字", sent["messages"][-1]["content"])
        self.assertEqual(sent["max_tokens"], radio.LIVE_MAX_TOKENS)


class MockTests(unittest.TestCase):
    def test_pick_word_cap_and_quit(self):
        self.assertLessEqual(len(radio.pick_word("あ" * 50)), radio.QUOTE_MAX_CHARS + 1)
        for s in ("終わりにして", "おわり", "止めてください", "stop", "/quit"):
            self.assertEqual(radio.classify(s), "quit", s)
        self.assertEqual(radio.classify("別の話にして"), "switch")
        self.assertEqual(radio.classify(""), "listen")

    def test_deterministic_and_varied(self):
        a = radio.mock_opening("雨", 500)
        self.assertEqual(a, radio.mock_opening("雨", 500))
        self.assertNotEqual(a, radio.mock_opening("旅", 500))
        segs = {radio.mock_segment("猫動画", "reply", "雨", n) for n in range(6)}
        self.assertGreater(len(segs), 1)
        for s in segs:
            self.assertLessEqual(s.count("？") + s.count("?"), 1)
            self.assertIn("（モック）", s)


class TeatenderTests(unittest.TestCase):
    def run_mock(self, args, stdin):
        out, err = io.StringIO(), io.StringIO()
        opener = mock.MagicMock(side_effect=AssertionError("network must not be used in mock"))
        with mock.patch("radio.urllib.request.urlopen", opener), \
             mock.patch("sys.stdin", io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
            tracker = radio.main(["--quiet-payload", *args])
        self.assertEqual(opener.call_count, 0)
        return tracker, out.getvalue(), err.getvalue()

    def test_weather_given_and_no_news_fabrication(self):
        t, out, err = self.run_mock(["--film", "ローマの休日", "--weather", "晴れ", "--opening-chars", "600"], "終わり\n")
        self.assertIn("「晴れ」", out)
        self.assertTrue(any(x[:12] in out for x in radio.NEWS_NONE))
        self.assertIn("「ローマの休日」", out)
        self.assertIn("ニュース: （なし", err)

    def test_no_weather_uses_generic(self):
        op = radio.mock_opening("雨", 300)
        self.assertTrue(any(x[:12] in op for x in radio.WEATHER_NONE))
        op2 = radio.mock_opening("雨", 300, news="駅前に新しい店")
        self.assertIn("駅前に新しい店", op2)

    def test_opening_instruction_inputs(self):
        ins = radio.opening_instruction("x", 240)
        self.assertIn("天気の情報：未提供", ins)
        self.assertIn("ニュースの情報：未提供", ins)
        ins = radio.opening_instruction("x", 240, "晴れ", "N1", "F", "explore")
        for k in ("天気の情報：晴れ", "ニュースの情報：N1", "映画「F」", "explore"):
            self.assertIn(k, ins)

    def test_film_question_once_and_tone(self):
        for pat in radio.PATTERNS:
            for topic in ("ローマの休日", "雨", "旅"):
                op = radio.mock_opening(topic, 900, film=topic, pattern=pat)
                self.assertEqual(op.count("？") + op.count("?"), 1, op)
                for bad in ("承知しました", "お手伝い"):
                    self.assertNotIn(bad, op)

    def test_share_pattern_reflects(self):
        s = radio.mock_segment("昔、テレビで一回だけ観たかも", "reply", "ローマの休日", 1, "share")
        self.assertIn("一回だけ観たかも」", s)
        self.assertLessEqual(s.count("？"), 1)

    def test_parse_speaker(self):
        self.assertEqual(radio.parse_speaker("Aさん: ジェラート"), ("Aさん", "ジェラート"))
        self.assertEqual(radio.parse_speaker("Bさん：スクーター"), ("Bさん", "スクーター"))
        self.assertEqual(radio.parse_speaker("ジェラート"), (None, "ジェラート"))
        self.assertEqual(radio.classify("Aさん: 終わり"), "quit")

    def test_explore_pattern_summarizes_and_proposes(self):
        t, out, err = self.run_mock(["--topic", "ローマの休日", "--pattern", "explore", "--opening-chars", "300"],
                                    "Aさん: ジェラート\nBさん: スクーター\n終わり\n")
        self.assertIn("Aさんが「ジェラート」、Bさんが「スクーター」", out)
        self.assertIn("ジェラートとスクーター", out)
        self.assertIn("仮の答え" if "仮の答え" in out else "みんなの答え", out)

    def test_explore_instruction_lists_participants(self):
        ins = radio.reply_instruction("スクーター", "reply", 240, "explore", "Bさん",
                                      [("Aさん", "ジェラート"), ("Bさん", "スクーター")])
        self.assertIn("Aさん「ジェラート」、Bさん「スクーター」", ins)
        self.assertIn("リスナー（Bさん）", ins)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""マルチエージェント・パイプラインのテスト（モックのみ。ネットワーク・実APIは使わない）。"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import radio  # noqa: E402
import run_pipeline  # noqa: E402
from pipeline import LiveLLM, MockLLM, PipelineSession, banned  # noqa: E402
from pipeline import phrases  # noqa: E402
from pipeline.agents.judge import Judge  # noqa: E402


def new_session(tmp, **kw):
    kw.setdefault("memory_path", str(Path(tmp) / "mem.json"))
    kw.setdefault("opening_chars", 500)
    return PipelineSession(kw.pop("topic", "ローマの休日"), llm=kw.pop("llm", MockLLM()), **kw)


class BannedTests(unittest.TestCase):
    def ids(self, t, **kw):
        return {h["id"] for h in banned.check(t, **kw)}

    def test_detects_templates(self):
        self.assertIn("jitsu_gyaku_onaji", self.ids("猫と犬は実は同じなんです。"))
        self.assertIn("jitsu_gyaku_onaji", self.ids("朝と夜は実は逆です。"))
        self.assertIn("jaa_dou", self.ids("じゃあ旅はどうですか？"))
        self.assertIn("assistant_phrases", self.ids("承知しました。"))
        self.assertIn("rhetorical_stack", self.ids("どうでしょう？ なぜでしょう？"))
        self.assertIn("desu_yone_chain", self.ids("そうですよね。たしかにそうですよね。"))
        self.assertIn("over_summary", self.ids("つまり、そういうことです。"))
        self.assertIn("unsupported_numbers", self.ids("気温は20度です。"))
        self.assertNotIn("unsupported_numbers", self.ids("気温は20度です。", weather_given=True))

    def test_pools_are_clean(self):
        """言い回しの引き出し自体が、禁止パターン（hard/medium）に触れない。"""
        for key, pool in phrases.POOLS.items():
            for line in pool:
                text = line.format(t="旅", w="音", dest="行き先", mem="前に別の方が「音」と", f="映画", weather="晴れ", news="N",
                                   summary="Aは「音」", common="近いもの", joined="音と色", new="朝")
                hits = [h for h in banned.check(text, weather_given=True) if h["severity"] != "soft"]
                self.assertEqual(hits, [], (key, text))


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_flow(self, s, replies):
        out = [s.opening()]
        for r in replies:
            if s.ended:
                break
            out.append(s.reply(r))
        return out

    def test_no_network_and_deterministic(self):
        with mock.patch("radio.LiveClient._call_once", side_effect=AssertionError("no network")):
            a = self.run_flow(new_session(self.tmp.name, use_memory=False), ["ジェラート", "", "別の話", "終わり"])
            b = self.run_flow(new_session(self.tmp.name, use_memory=False), ["ジェラート", "", "別の話", "終わり"])
        self.assertEqual([x["text"] for x in a], [x["text"] for x in b])
        self.assertTrue(all(x["source"] == "mock" and x["cost"]["estimated"] for x in a))

    def test_candidates_scored_and_control_rejected(self):
        res = self.run_flow(new_session(self.tmp.name, use_memory=False), ["ジェラート", "スクーター"])
        for r in res[1:]:
            cands = r["debug"]["candidates"]
            self.assertGreaterEqual(len(cands), 3)
            self.assertGreater(len({c["plan_id"] for c in cands}), 2)  # 構造プランが違う
            ctrl = next(c for c in cands if c["plan_id"] == "control_ai_style")
            self.assertTrue(ctrl["banned"])
            self.assertNotEqual(r["debug"]["judge"]["pick_plan"], "control_ai_style")
            self.assertNotIn("実は同じ", r["text"])
            # ルーブリックだけならコントロール案は高得点＝禁止パターンの減点が効いている
            self.assertGreater(ctrl["rubric"], ctrl["total"])

    def test_judge_prefers_listener_word_and_destination(self):
        j = Judge(MockLLM())
        ctx = {"kind": "reply", "word": "ジェラート", "keywords": ["旅"], "last_plan": None, "recent_openings": [],
               "recent_sentences": [], "stage": "collect", "pattern": "share", "n_participants": 1, "weather_given": False}
        cands = [{"id": "A", "plan_id": "a", "text": "別の話をします。（間）朝の台所の音です。私は好きです。"},
                 {"id": "B", "plan_id": "b", "text": "「ジェラート」か。（間）行き先は、旅の一言を集めること。私は夕方の道を思い出しました。"}]
        r = j.run(ctx, cands)
        self.assertEqual(r["pick"], "B")
        self.assertTrue(any(f["code"] == "no_destination" for f in
                            j.run(ctx, [cands[0]])["feedback"]))

    def test_memory_not_repeated_every_turn(self):
        path = str(Path(self.tmp.name) / "m.json")
        self.run_flow(new_session(self.tmp.name, memory_path=path), ["ジェラート", "終わり"])
        s = new_session(self.tmp.name, memory_path=path)
        res = self.run_flow(s, ["ジェラート好き", "スクーター", "夏", "朝"])
        used = ["別の方" in r["text"] for r in res]
        self.assertTrue(any(used))
        self.assertFalse(all(used[1:]))

    def test_feedback_reaches_next_advancer(self):
        s = new_session(self.tmp.name, use_memory=False)
        s.opening()
        r1 = s.reply("ジェラート")
        self.assertTrue(s.feedback_codes)  # 却下された型などが次ターンに渡る
        self.assertTrue(any(c.startswith("avoid_") for c in r1["debug"]["judge"]["feedback"][0]["code"].split()) or
                        any(f["code"].startswith("avoid_") for f in r1["debug"]["judge"]["feedback"]))

    def test_destination_in_opening_and_no_fabrication(self):
        s = new_session(self.tmp.name, use_memory=False, film="ローマの休日")
        r = s.opening()
        self.assertIn("行き先", r["text"])
        self.assertIn("観たことありますか", r["text"])
        self.assertEqual(r["text"].count("？") + r["text"].count("?"), 1)
        self.assertEqual([h for h in banned.check(r["text"].replace("（モック）", "")) if h["severity"] != "soft"], [])
        self.assertTrue("天気は、今日は手元に" in r["text"] or "天気の話は、確かな情報" in r["text"] or "天気" not in r["text"])
        s2 = new_session(self.tmp.name, use_memory=False, weather="晴れ")
        self.assertIn("「晴れ」", s2.opening()["text"])

    def test_topic_keeper_drift_flag(self):
        s = new_session(self.tmp.name, use_memory=False)
        s.opening()
        st = s.keeper.state(1, 0, "全然関係のない天気の話だけをしました。", False)
        self.assertTrue(st["drift"])
        self.assertIn("ローマの休日", st["nudge"])
        self.assertFalse(s.keeper.state(1, 0, "ローマの休日の話です。", False)["drift"])
        self.assertTrue(s.keeper.check("関係ない話")["drift"])

    def test_closer_lands_on_quit_and_at_max_turns(self):
        s = new_session(self.tmp.name, use_memory=False)
        s.opening()
        s.reply("ジェラート")
        r = s.reply("終わり")
        self.assertTrue(r["ended"])
        self.assertTrue(r["debug"]["closer"]["land"])
        self.assertIn("「ジェラート」", r["text"])
        self.assertEqual(r["debug"]["candidates"], [])  # quitでは候補を作らない
        s2 = new_session(self.tmp.name, use_memory=False, max_turns=4)
        res = self.run_flow(s2, ["a", "bb", "cc", "dd", "ee"])
        self.assertTrue(res[-1]["ended"])
        self.assertEqual(res[-1]["debug"]["closer"]["land"], True)
        self.assertFalse(res[1]["ended"])
        self.assertFalse(res[1]["debug"]["closer"]["land"])

    def test_listen_has_no_question_and_switch_changes_topic(self):
        s = new_session(self.tmp.name, use_memory=False)
        s.opening()
        r = s.reply("")
        self.assertEqual(r["kind"], "listen")
        self.assertEqual(r["text"].count("？"), 0)
        r = s.reply("別の話")
        self.assertEqual(r["kind"], "switch")
        self.assertNotEqual(s.keeper.topic, "ローマの休日")

    def test_explore_summarizes_participants(self):
        s = new_session(self.tmp.name, use_memory=False, pattern="explore")
        res = self.run_flow(s, ["Aさん: ジェラート", "Bさん: スクーター"])
        self.assertIn("仮", res[-1]["text"])
        self.assertIn("Aさん", res[-1]["text"])

    def test_memory_recall_across_sessions_and_anonymity(self):
        path = str(Path(self.tmp.name) / "m.json")
        s1 = new_session(self.tmp.name, memory_path=path)
        self.run_flow(s1, ["Aさん: ジェラート", "Bさん: スクーター", "終わり"])
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual({ln["who"] for e in data["entries"] for ln in e["lines"]}, {"ある参加者"})  # 名前は保存しない
        self.assertNotIn("Aさん", Path(path).read_text(encoding="utf-8"))
        s2 = new_session(self.tmp.name, memory_path=path)
        op = s2.opening()
        self.assertTrue(op["debug"]["memory"]["hit"])
        self.assertRegex(op["text"], r"別の方.*「(ジェラート|スクーター)」|「(ジェラート|スクーター)」.*別の方")
        r = s2.reply("ジェラート")
        self.assertTrue(r["debug"]["memory"]["hit"])
        self.assertNotIn("Aさん", r["debug"]["memory"]["line"])

    def test_memory_skip_options_and_pii(self):
        path = str(Path(self.tmp.name) / "m.json")
        s = new_session(self.tmp.name, memory_path=path, use_memory=False)  # --no-memory
        self.run_flow(s, ["ジェラート", "終わり"])
        self.assertFalse(Path(path).exists())
        s = new_session(self.tmp.name, memory_path=path)
        s.opening()
        s.reply("ジェラート")
        self.assertTrue(Path(path).exists())
        r = s.reply("覚えないで")  # 保存済みの分も消える
        self.assertEqual(r["kind"], "forget")
        s.reply("スクーター")
        self.assertEqual(json.loads(Path(path).read_text(encoding="utf-8"))["entries"], [])
        s = new_session(self.tmp.name, memory_path=path)
        s.opening()
        s.reply("連絡は foo@example.com まで")  # 個人情報らしきものは保存しない
        self.assertEqual(json.loads(Path(path).read_text(encoding="utf-8"))["entries"], [])
        s = new_session(self.tmp.name, memory_path=path, remember_names=True)
        s.opening()
        s.reply("Cさん: 白黒")
        self.assertIn("Cさん", Path(path).read_text(encoding="utf-8"))  # 明示したときだけ名前を保存

    def test_cost_total_merges_calls(self):
        res = self.run_flow(new_session(self.tmp.name, use_memory=False), ["ジェラート"])
        self.assertEqual(res[-1]["total"]["turns"], 2)
        self.assertEqual(res[-1]["total"]["tokens_in"], sum(r["cost"]["tokens_in"] for r in res))
        self.assertGreater(res[0]["cost"]["requests"], 3)


class LiveSafetyTests(unittest.TestCase):
    def test_live_requires_explicit_enable(self):
        with self.assertRaises(RuntimeError):
            LiveLLM(radio.LiveClient(1, 0, api_key="k"))

    def test_live_cap_falls_back_to_mock(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        client = radio.LiveClient(1, 0, api_key="k")
        body = json.dumps({"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 10, "completion_tokens": 5}}).encode()
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = body
        opener = mock.MagicMock(return_value=resp)
        with mock.patch("radio.urllib.request.urlopen", opener):  # 実ネットワークは使わない
            s = new_session(tmp.name, llm=LiveLLM(client, enabled=True), use_memory=False)
            r = s.opening()
        calls = opener.call_args_list
        self.assertEqual(len(calls), 1)  # 上限1回を超えて呼ばない
        self.assertTrue(r["text"])
        self.assertTrue(any("上限" in n for n in r["notes"]))
        self.assertEqual(r["live_remaining"], 0)


class CliTests(unittest.TestCase):
    def test_cli_debug_and_two_sessions(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        mem = str(Path(tmp.name) / "m.json")
        outs = []
        for stdin in ("Aさん: ジェラート\n終わり\n", "\n終わり\n"):
            out, err = io.StringIO(), io.StringIO()
            with mock.patch("sys.stdin", io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
                run_pipeline.main(["--topic", "ローマの休日", "--debug", "--memory-path", mem])
            outs.append(out.getvalue())
        self.assertIn("topic_keeper.state", outs[0])
        self.assertIn("advancer 候補", outs[0])
        self.assertIn("judge", outs[0])
        self.assertIn("memory.recall      : ヒット", outs[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)

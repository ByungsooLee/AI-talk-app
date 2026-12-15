"""LLM層。MockLLM（既定・オフライン・決定的）と LiveLLM（明示的に有効化したときだけ）。

どちらも同じ complete(role, system, payload) を持つので、エージェントの配線はモックでもライブでも同じ。
LiveLLM は radio.LiveClient を使うため、呼び出し回数の上限（--max-live-calls、既定1、最大5）が全エージェントの
呼び出しの合計に効く。上限や通信エラーのときは、そのエージェントのモック処理に切り替えて続ける。
"""
import json

import radio


class BaseLLM:
    is_live = False

    def __init__(self):
        self.handlers = {}   # role -> mock関数(payload)->str
        self.log = []        # 呼び出しごとの記録（コスト集計用）
        self.notes = []      # 画面に出す注意（上限到達など）

    def register(self, role, fn):
        self.handlers[role] = fn

    def drain(self):
        log, self.log = self.log, []
        notes, self.notes = self.notes, []
        return log, notes

    def _mock(self, role, payload, system, source="mock"):
        out = self.handlers[role](payload)
        user = json.dumps(payload, ensure_ascii=False)
        self.log.append({"role": role, "source": source, "estimated": True,
                         "tin": radio.estimate_tokens(system + user), "tout": radio.estimate_tokens(out),
                         "cin": len(system) + len(user), "cout": len(out)})
        return out

    @property
    def remaining(self):
        return None


class MockLLM(BaseLLM):
    """ネットワークに一切接続しない。各エージェントが登録したルールベースの処理で応答する。"""

    def complete(self, role, system, payload, max_tokens=600):
        return self._mock(role, payload, system)


class LiveLLM(BaseLLM):
    is_live = True

    def __init__(self, client, *, enabled=False):
        if not enabled:
            raise RuntimeError("LiveLLM は enabled=True を明示したときだけ使えます（--live）")
        super().__init__()
        self.client = client

    @property
    def remaining(self):
        return self.client.remaining

    def complete(self, role, system, payload, max_tokens=600):
        user = json.dumps(payload, ensure_ascii=False)
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            text, pt, ct = self.client.single(messages, max_tokens)
        except radio.CapReached:
            self.notes.append(f"[LIVE] API呼び出し上限({self.client.max_calls}回)のため、{role} はモックで処理しました。")
            return self._mock(role, payload, system, "mock-fallback")
        except radio.LiveError as e:
            self.notes.append(f"[LIVE] {role}: エラーのためモックで処理しました: {e}")
            return self._mock(role, payload, system, "mock-fallback")
        est = pt is None or ct is None
        self.log.append({"role": role, "source": "live", "estimated": est,
                         "tin": pt if pt is not None else radio.estimate_tokens(system + user),
                         "tout": ct if ct is not None else radio.estimate_tokens(text),
                         "cin": len(system) + len(user), "cout": len(text)})
        return text


def parse_json(text, default=None):
    """LLMの返答からJSONオブジェクトを取り出す（前後の説明文やコードフェンスに寛容）。"""
    try:
        a, b = text.index("{"), text.rindex("}")
        return json.loads(text[a:b + 1])
    except (ValueError, json.JSONDecodeError):
        return default

"""模擬 STT を開口→名乗り→話題→往復まで通す会話ハーネス。

本番の FreeTalkSession.next_chunk をそのまま使い、ホスト発話の健全性を検証する。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from freetalk import FreeTalkSession
from freetalk import lottery_topics


def _question_marks(text: str) -> int:
    return len(re.findall(r"[？?]", text or ""))


def _host_texts(pack: dict) -> list[str]:
    speeches = [e.get("text") or "" for e in (pack.get("events") or []) if e.get("kind") == "speech"]
    if speeches:
        return [s for s in speeches if str(s).strip()]
    t = (pack.get("text") or "").strip()
    return [t] if t else []


@dataclass
class Turn:
    role: str
    text: str
    meta: dict[str, Any] = field(default_factory=dict)


class ConversationHarness:
    """模擬ゲスト発話を順に流し、ホスト応答を記録・検証する。"""

    def __init__(
        self,
        topic: dict,
        *,
        lang: str = "ja",
        llm: str = "mock",
        lottery: bool = False,
        cost_mode: str = "free",
        session_factory: Callable[..., FreeTalkSession] | None = None,
    ):
        factory = session_factory or FreeTalkSession
        self.session = factory(
            topic, lang=lang, llm=llm, lottery=lottery, cost_mode=cost_mode,
        )
        self.lang = lang
        self.turns: list[Turn] = []
        self.last_pack: dict | None = None

    def start(self) -> dict:
        pack = self.session.start()
        self.last_pack = pack
        for t in _host_texts(pack):
            self.turns.append(Turn("host", t, {"phase": pack.get("phase"), "opening_stage": pack.get("opening_stage")}))
        return pack

    def guest(self, text: str) -> dict:
        self.turns.append(Turn("guest", text))
        pack = self.session.next_chunk(listener=text)
        self.last_pack = pack
        for t in _host_texts(pack):
            self.turns.append(Turn(
                "host", t,
                {
                    "phase": pack.get("phase"),
                    "opening_stage": pack.get("opening_stage"),
                    "guest_name": pack.get("guest_name"),
                    "invite": pack.get("invite"),
                    "name_state": getattr(self.session, "name_state", None),
                },
            ))
        return pack

    def silence(self) -> dict:
        pack = self.session.next_chunk(silence=True)
        self.last_pack = pack
        for t in _host_texts(pack):
            self.turns.append(Turn("host", t, {"silence": True, "phase": pack.get("phase")}))
        return pack

    def host_lines(self) -> list[str]:
        return [t.text for t in self.turns if t.role == "host"]

    def guest_lines(self) -> list[str]:
        return [t.text for t in self.turns if t.role == "guest"]

    def assert_no_fabricated_name(self, guest_utterances: list[str] | None = None) -> None:
        """ゲストの非名前発話を『〇〇さん』にしていないこと。"""
        guests = guest_utterances if guest_utterances is not None else self.guest_lines()
        host_blob = "\n".join(self.host_lines())
        default = lottery_topics.default_guest_name(self.lang)
        for g in guests:
            g = (g or "").strip()
            if not g:
                continue
            if lottery_topics.extract_guest_name(g, self.lang):
                continue  # 本物の名乗りは呼んでよい
            # 承認・断片などを名前扱いしていない
            compact = re.sub(r"[\s　]+", "", g)
            if not compact:
                continue
            if f"{compact}さん" in host_blob or f"{compact} 님" in host_blob:
                raise AssertionError(f"fabricated name from guest {g!r}: {host_blob!r}")
            if compact != default and compact in (self.session.guest_name or ""):
                if lottery_topics.is_not_a_name(g, self.lang):
                    raise AssertionError(f"guest_name set from non-name {g!r}")

    def assert_one_question_per_host_turn(self, *, after_opening: bool = True) -> None:
        """ホストの各ターンは質問を多くても1つ（名乗り依頼の開口は除外可）。"""
        host_turns: list[str] = []
        buf: list[str] = []
        for t in self.turns:
            if t.role == "host":
                buf.append(t.text)
            elif t.role == "guest" and buf:
                host_turns.append("".join(buf))
                buf = []
        if buf:
            host_turns.append("".join(buf))
        start = 1 if after_opening and host_turns else 0
        for i, chunk in enumerate(host_turns[start:], start=start):
            n = _question_marks(chunk)
            if n > 1:
                raise AssertionError(f"host turn {i} has {n} questions: {chunk!r}")

    def assert_awaits_reply_when_invite(self) -> None:
        if not self.last_pack:
            return
        if self.last_pack.get("invite"):
            if not self.last_pack.get("awaiting_listener", True):
                raise AssertionError("invite turn should await listener")

    def assert_no_repeated_host_sentence(self) -> None:
        lines = [re.sub(r"\s+", "", t) for t in self.host_lines() if t.strip()]
        for i in range(1, len(lines)):
            if lines[i] and lines[i] == lines[i - 1] and len(lines[i]) >= 8:
                raise AssertionError(f"repeated host sentence: {lines[i]!r}")

    def run_opening_to_exchanges(
        self,
        name_attempts: list[str],
        replies: list[str],
        *,
        expect_default_name: bool = False,
        expect_name: str | None = None,
    ) -> dict:
        """開口（あいさつ＋第一質問）→ 初回ゲスト発話 → replies 往復。

        name_attempts は互換のため残す。名乗り依頼はしないので、短い自発名乗りなら
        guest_name に載り、それ以外は通常の会話ターンとして扱う。
        """
        open_pack = self.start()
        packs = [open_pack]
        # 開口時点で話題の第一質問が出ていること
        if self.session.opening_stage != "done":
            raise AssertionError("opening_stage should be done at start")
        open_text = open_pack.get("text") or ""
        topic_title = (self.session.topic or {}).get("title") or ""
        if topic_title and lottery_topics.topic_is_real(self.session.topic):
            if (
                topic_title not in open_text
                and "きょうの話" not in open_text
                and "Today's topic" not in open_text
                and "오늘의 화제" not in open_text
            ):
                raise AssertionError(f"topic not in opening: {open_text!r}")
        if _question_marks(open_text) < 1 and "？" not in open_text and "?" not in open_text:
            if lottery_topics.topic_is_real(self.session.topic) or (self.session.topic or {}).get("source") == "warmup":
                raise AssertionError(f"opening should ask one question: {open_text!r}")
        for banned in ("名乗って", "呼び名を一言", "what should I call", "호칭을"):
            if banned in open_text:
                raise AssertionError(f"opening must not ask for a name: {banned!r}")
        for raw in name_attempts:
            packs.append(self.guest(raw))
        if expect_name:
            if self.session.guest_name != expect_name:
                raise AssertionError(f"expected guest_name={expect_name!r}, got {self.session.guest_name!r}")
        if expect_default_name:
            # 名乗りを聞かないので名前は空のまま（自発名乗りが無い限り）
            if self.session.guest_name not in (None, ""):
                # 短い断片が誤って名前になったら失敗
                if any(lottery_topics.is_not_a_name(x, self.lang) for x in name_attempts):
                    raise AssertionError(
                        f"expected empty guest_name when guests were non-names, got {self.session.guest_name!r}"
                    )
        for raw in replies:
            packs.append(self.guest(raw))
        self.assert_no_fabricated_name(name_attempts)
        self.assert_one_question_per_host_turn(after_opening=True)
        self.assert_no_repeated_host_sentence()
        self.assert_awaits_reply_when_invite()
        return {"packs": packs, "guest_name": self.session.guest_name, "turns": self.turns}

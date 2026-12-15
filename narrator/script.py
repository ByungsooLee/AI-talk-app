"""台本のパーサー。セグメント → 行 → 項目（話す文／（間）／[効果音]／[BGM]／[おすすめ曲]）に分ける。

台本の書き方（scripts/sample_narrator.md が見本）：
  **見出し**                … セグメントの始まり（オープニング／ネタN：…／クロージング）。最初の「---」より前は前書きで読み飛ばす
  [効果音: …]  [BGM: …]    … インラインのキュー。BGM は 止まる/止める=stop、フェードアウト=fade_out、それ以外=start
  [おすすめ曲: …] [MUSIC: pick] … 曲紹介スロット（曲は MusicProvider が候補を出し、リスナーがリンクを自分で開く）
  （間）                    … 間
  「何か思い出すことあります？ なければ…」型の行 … リスナーの一言を待つ“ピックアップ行”（1セグメントに1回まで）
"""
import re
from dataclasses import dataclass, field

TOKEN_RE = re.compile(r"(\[(?:効果音|BGM|おすすめ曲|MUSIC)\s*[:：]\s*[^\]]*\]|（間）)")
CUE_RE = re.compile(r"\[(効果音|BGM|おすすめ曲|MUSIC)\s*[:：]\s*([^\]]*)\]")
HEADING_RE = re.compile(r"^\*\*(.+?)\*\*$")
PICKUP_RE = re.compile(r"思い出(?:すこと|したら|せる)|なければ.{0,12}(?:次|締め|そのまま)")
META_PREFIXES = ("本番の仕組み",)
STOP_RE = re.compile(r"止まる|止める|ストップ|停止")
FADE_RE = re.compile(r"フェードアウト")
QUIET_RE = re.compile(r"小さめ|小さく")


@dataclass
class Item:
    type: str              # speech / pause / sfx / bgm / music
    text: str = ""         # speech の本文
    label: str = ""        # キューの中身
    action: str = ""       # bgm: start / stop / fade_out、music: pick / hint
    volume: float = 1.0
    sec: float = 0.0       # pause の長さ（0 なら既定）
    card: dict = None      # music_card（リンクカード）の中身
    tag: str = ""          # 由来の印（music=曲紹介スロット）。ショート動画の書き出しで使う

    def to_dict(self):
        return {k: v for k, v in self.__dict__.items() if v not in ("", 0, 0.0) or k == "type"}


@dataclass
class Line:
    idx: int = -1                  # 台本全体での通し番号（0始まり）。ランダウン・ポインタはこれ
    seg: int = 0
    raw: str = ""
    items: list = field(default_factory=list)
    pickup: bool = False
    skipped: bool = False          # 1セグメント1回の上限を超えたピックアップ行
    first_in_seg: bool = False
    synthetic: bool = False        # 割り込みの回収などで足した行

    @property
    def text(self):
        return "".join(i.text for i in self.items if i.type == "speech")

    @property
    def display(self):
        out = []
        for i in self.items:
            if i.type == "speech":
                out.append(i.text)
            elif i.type == "pause":
                out.append("（間）")
            elif i.type == "sfx":
                out.append(f"[効果音: {i.label}]")
            elif i.type == "bgm":
                out.append(f"[BGM: {i.label}]")
            elif i.type == "music":
                out.append(f"[MUSIC: {i.label or 'pick'}]")
        return "".join(out)

    @property
    def is_speech(self):
        return bool(self.text.strip())


@dataclass
class Segment:
    index: int
    title: str
    kind: str                      # opening / riff / closing / section
    topic: str = ""
    lines: list = field(default_factory=list)
    return_line: str = ""          # JSON台本の「戻る一言」（あれば割り込み後の戻りに使う）
    seg_id: str = ""               # JSON台本の区切りID
    mid_return_line: str = ""      # JSON台本：区切りの途中で割り込まれたときの戻る一言（任意）


@dataclass
class Script:
    title: str
    segments: list
    lines: list                    # 全セグメントの行（フラット）
    meta_notes: list = field(default_factory=list)

    def segment_of(self, pos):
        return self.segments[self.lines[pos].seg]

    def outline(self):
        return [{"index": s.index, "title": s.title, "kind": s.kind, "topic": s.topic,
                 "start": s.lines[0].idx if s.lines else None, "end": s.lines[-1].idx if s.lines else None}
                for s in self.segments]


def derive_topic(title, kind):
    """区切りの話題名。見出し（ネタN：…）のラベルを優先し、途中で切らない。"""
    if kind == "opening":
        return "オープニング"
    if kind == "closing":
        return "締め"
    t = re.sub(r"^ネタ\s*\d+\s*[：:]\s*", "", title or "").strip()
    if not t:
        return (title or "話題").strip() or "話題"
    # 旧実装の t[:8] は「今はどんな歌を聞」のように語の途中で切れていた
    return t


def _kind(title):
    if "オープニング" in title:
        return "opening"
    if "クロージング" in title:
        return "closing"
    if re.match(r"ネタ\s*\d+", title):
        return "riff"
    if title.startswith(META_PREFIXES):
        return "meta"
    return "section"


def _bgm_action(label):
    if STOP_RE.search(label):
        return "stop"
    if FADE_RE.search(label):
        return "fade_out"
    return "start"


def _parse_line(raw):
    items = []
    for tok in TOKEN_RE.split(raw):
        if not tok:
            continue
        if tok == "（間）":
            items.append(Item("pause"))
            continue
        m = CUE_RE.fullmatch(tok)
        if m:
            name, label = m.group(1), m.group(2).strip()
            if name == "効果音":
                items.append(Item("sfx", label=label))
            elif name == "BGM":
                act = _bgm_action(label)
                items.append(Item("bgm", label=label, action=act, volume=0.4 if QUIET_RE.search(label) and act == "start" else 1.0))
            else:
                hint = "" if label in ("", "pick", "おすすめ") else label
                items.append(Item("music", label=label or "pick", action="hint" if hint else "pick"))
            continue
        txt = tok.replace("**", "").strip()
        if txt:
            items.append(Item("speech", text=txt))
    return items


def parse(text):
    raw_lines = text.splitlines()
    title, start = "", 0
    if any(l.strip() == "---" for l in raw_lines):
        cut = next(i for i, l in enumerate(raw_lines) if l.strip() == "---")
        for l in raw_lines[:cut]:
            m = HEADING_RE.match(l.strip())
            if m and not title:
                title = m.group(1)
        start = cut + 1
    segments, pending, cur, meta = [], [], None, []
    for l in raw_lines[start:]:
        s = l.strip()
        if not s or s == "---":
            continue
        m = HEADING_RE.match(s)
        if m:
            kind = _kind(m.group(1))
            cur = Segment(len(segments), m.group(1), kind, derive_topic(m.group(1), kind))
            segments.append(cur)
            cur.lines.extend(pending)
            pending = []
            continue
        if cur is None:
            pending.append(s)
        elif cur.kind == "meta":
            meta.append(s)
        else:
            cur.lines.append(s)
    segs = [sg for sg in segments if sg.kind != "meta"]
    flat = []
    for i, sg in enumerate(segs):
        sg.index = i
        built = []
        for raw in sg.lines:
            built.append(Line(raw=raw, items=_parse_line(raw), seg=i))
        sg.lines = built
        used = 0
        for ln in built:
            if ln.is_speech and PICKUP_RE.search(ln.text):
                if used == 0:
                    ln.pickup = True
                else:
                    ln.skipped = True        # 1セグメントにつきピックアップ行は1つだけ
                used += 1
        for j, ln in enumerate(built):
            ln.first_in_seg = j == 0
            ln.idx = len(flat)
            flat.append(ln)
    return Script(title or "（無題）", segs, flat, meta)


def load_script(path):
    with open(path, encoding="utf-8") as f:
        return parse(f.read())

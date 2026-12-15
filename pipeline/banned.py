"""避けたい言い回し（AIっぽさ）の検出。judge の減点と、テストで共有する。

severity: hard=-4 / medium=-2 / soft=-1。docs/radio_craft.md の「禁止パターン」と対応。
"""
import re

WEIGHT = {"hard": 4, "medium": 2, "soft": 1}

# (id, 表示名, severity, 正規表現)
REGEX_RULES = [
    ("jitsu_gyaku_onaji", "「XとYは実は逆／実は同じ」型", "hard",
     r"実は(?:むしろ)?(?:逆|同じ|一緒|表裏)|と[^。！？\n]{1,16}は(?:実は|むしろ)?(?:逆|同じ|表裏一体|紙一重)"),
    ("jaa_dou", "「じゃあ〇〇はどうですか？」型の問い", "hard",
     r"(?:じゃあ|では|それなら|だったら)[^。！？\n]{1,24}(?:は|って|なら)[^。！？\n]{0,6}(?:どう|いかが|どんな)[^。！？\n]{0,8}[？?]"),
    ("generic_return_q", "「あなたはどうですか？」型の返し", "hard",
     r"(?:あなた|みなさん|皆さん)は(?:どう|いかが)[^。！？\n]{0,8}[？?]"),
    ("assistant_phrases", "案内係・チャットボット口調", "hard",
     r"承知(?:しました|いたしました)|お手伝い|ご質問|何かあれば|お役に立て|参考になれば|いかがでしょうか"),
    ("markdown", "箇条書き・見出し・マークダウン", "hard", r"(?m)^\s*(?:[-*・●■]\s|\d+[.)．]\s|#)|\*\*"),
    ("rhetorical_stack", "問いかけの連続", "medium", r"[？?][^。！？?\n]{0,40}[？?]"),
    ("symmetric_contrast", "対称的な対比の型", "medium",
     r"(?:でもあり|でもあって)[^。！？\n]{1,20}でもある|というより[^。！？\n]{1,20}(?:です|ですね)|光と(?:影|闇)|表と裏|一方で[^。！？\n]{1,30}他方"),
    ("enumeration", "まず/次に/最後に・第一に等の列挙", "medium",
     r"まず[^。]*次に[^。]*(?:最後に|そして)|第一に|第二に|ポイントは(?:[3-9]|三|四|五)つ"),
    ("over_praise", "大げさなほめ言葉", "soft", r"素晴らしい|すばらしい|とても興味深い|いい質問"),
    ("acknowledge_only", "「なるほど/いいですね」始まり", "soft", r"^(?:なるほど|いいですね|そうなんですね|確かに)[。、！]"),
]
NUMBER_RULE = ("unsupported_numbers", "入力にない天気の数字・予報", "medium",
               r"\d+\s*(?:℃|度|％|%)|最高気温|最低気温|降水確率")
SUMMARY_RE = re.compile(r"つまり|要するに|まとめると|結局のところ")
YONE_RE = re.compile(r"(?:です|ます)よね")
LABELS = {r[0]: r[1] for r in REGEX_RULES + [NUMBER_RULE]}
LABELS.update({"desu_yone_chain": "「〜ですよね」の連発", "over_summary": "言い換えのまとめ（つまり/要するに）"})


def check(text, *, weather_given=False, allow_summary=False):
    """text に含まれる禁止パターンを [{id,label,severity,weight}] で返す。"""
    hits = []

    def add(i, sev):
        hits.append({"id": i, "label": LABELS[i], "severity": sev, "weight": WEIGHT[sev]})

    for i, _label, sev, rx in REGEX_RULES:
        if re.search(rx, text):
            add(i, sev)
    if not weather_given and re.search(NUMBER_RULE[3], text):
        add(NUMBER_RULE[0], NUMBER_RULE[2])
    n = len(YONE_RE.findall(text))
    if n >= 3:
        add("desu_yone_chain", "hard")
    elif n == 2:
        add("desu_yone_chain", "medium")
    if not allow_summary:
        n = len(SUMMARY_RE.findall(text))
        if n >= 2:
            add("over_summary", "medium")
        elif n == 1:
            add("over_summary", "soft")
    return hits


def penalty(hits):
    return sum(h["weight"] for h in hits)


def has_hard(hits):
    return any(h["severity"] == "hard" for h in hits)

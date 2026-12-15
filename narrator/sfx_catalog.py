"""アプリ内効果音・BGMのカタログ（static/sfx/catalog.json）の検証と選択。

方針（オーナーの決定）：音はアプリの中でライブで鳴らす。0円。第三者素材は、アプリ組み込みを明確に許すライセンス
（CC0 / CC BY 4.0 など）だけを、出どころURL・ライセンス・クレジット要否・確認日つきで登録する。
  * 台本のキュー（type=bgm/sfx + mood）→ type と mood から、安定して（同じキューは毎回同じ音）カタログの音を選ぶ
  * リスナーへの返事 → Gemini の JSON の任意項目 "sfx" を「反応」ショートリストのIDだけに限って検証する（同じ1回の呼び出し）
    無効なID→既定のやわらかいピン／無い・null→クラス（答え・話題・脱線…）に応じた音（モックもこれ）
ネットワークには触れない。標準ライブラリのみ。
"""
import hashlib
import os
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from .cues import LocalFileBackend, describe

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CATALOG = ROOT / "static" / "sfx" / "catalog.json"
URL_PREFIX = "/static/sfx/"
USES = ("気づき", "場面転換", "反応", "ジングル", "締め", "間", "AI効果音", "おみくじ")
KINDS = ("sfx", "bgm")
# アプリへの組み込みを明確に許すライセンスだけ（第三者素材）。自作は source="self"
APP_OK_LICENSES = ("CC0", "CC BY 4.0", "Public Domain")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^[a-z0-9_]{2,40}$")
REQUIRED = ("id", "file", "kind", "use", "mood", "source", "license", "credit_required", "checked_date")


class CatalogError(ValueError):
    pass


@dataclass
class SoundEntry:
    id: str
    file: str
    kind: str
    use: List[str]
    mood: List[str]
    source: str
    license: str
    credit_required: bool
    checked_date: str
    hint: str = ""
    gain: float = 1.0
    loop: bool = False
    reserved: bool = False      # True の音は cue（台本）や mood からは選ばれない（ステム・テーマジングル用）
    stem: str = ""              # この BGM と同期して重ねるステム（別の BGM エントリのID）
    speech: str = ""            # BGMだけ。safe=しゃべりの下に流してよい／gap_only=AIが黙っている間だけ（demo/speech_safety.py で測って決める）
    speech_snr_db: float = 0.0  # 測った『声÷音楽』(dB)（ダッキングなし・1〜4kHzと300〜3500Hzの低いほう）
    lead: bool = False          # リード（メロディ）入りの曲（v1〜v3）。True なら必ず gap_only

    @property
    def url(self):
        return URL_PREFIX + self.file


def _frames(path) -> int:
    import wave
    with wave.open(str(path)) as w:
        return w.getnframes()


def validate_catalog(data, base_dir=None) -> List[str]:
    """問題点を文字列のリストで返す（空なら OK）。"""
    errs = []
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list) or not data["entries"]:
        return ["entries がありません"]
    base = Path(base_dir) if base_dir else DEFAULT_CATALOG.parent
    seen = set()
    by_id = {}
    for i, e in enumerate(data["entries"]):
        where = f"entries[{i}]"
        if not isinstance(e, dict):
            errs.append(f"{where} がオブジェクトではありません")
            continue
        for k in REQUIRED:
            if k not in e or e[k] in (None, ""):
                if k == "use" and e.get("kind") == "bgm" and k in e:
                    continue          # BGM は use が空でよい
                if k in ("credit_required",) and isinstance(e.get(k), bool):
                    continue
                errs.append(f"{where}.{k} がありません")
        sid = e.get("id")
        if sid is not None:
            if not isinstance(sid, str) or not ID_RE.match(sid):
                errs.append(f"{where}.id が不正です: {sid!r}")
            elif sid in seen:
                errs.append(f"{where}.id が重複しています: {sid}")
            seen.add(sid)
            by_id[sid] = e
        if e.get("kind") not in KINDS:
            errs.append(f"{where}.kind は sfx か bgm: {e.get('kind')!r}")
        for u in e.get("use") or []:
            if u not in USES:
                errs.append(f"{where}.use に不明なタグ: {u}")
        if e.get("kind") == "sfx" and not e.get("use"):
            errs.append(f"{where}: 効果音には use タグが必要です")
        if not isinstance(e.get("mood"), list) or not e.get("mood"):
            errs.append(f"{where}.mood は1つ以上のリスト")
        if not isinstance(e.get("credit_required"), bool):
            errs.append(f"{where}.credit_required は true/false")
        cd = e.get("checked_date")
        if cd is not None and not (isinstance(cd, str) and DATE_RE.match(cd)):
            errs.append(f"{where}.checked_date は YYYY-MM-DD")
        f = e.get("file")
        if isinstance(f, str):
            if ".." in Path(f).parts or f.startswith("/"):
                errs.append(f"{where}.file が不正なパス: {f}")
            elif not (base / f).is_file():
                errs.append(f"{where}.file が見つかりません: {f}")
        src = e.get("source")
        if src != "self":
            # 第三者素材：出どころURL・アプリ組み込みを許すライセンス・クレジット要否の整合
            if not (isinstance(src, str) and src.startswith("https://")):
                errs.append(f"{where}.source は 'self' か https:// のURL")
            if e.get("license") not in APP_OK_LICENSES:
                errs.append(f"{where}: 第三者素材のライセンスは {APP_OK_LICENSES} のいずれか（アプリ組み込みが明確に許されるもの）")
            if e.get("license") == "CC BY 4.0" and e.get("credit_required") is not True:
                errs.append(f"{where}: CC BY 4.0 は credit_required=true が必要です")
        if e.get("kind") == "bgm" and e.get("loop") is not True:
            errs.append(f"{where}: BGM は loop=true")
        if "reserved" in e and not isinstance(e["reserved"], bool):
            errs.append(f"{where}.reserved は true/false")
    if data.get("scenes") is not None:
        stem_ids = {e.get("stem") for e in by_id.values() if e.get("stem")}
        for sid, e in by_id.items():
            if e.get("kind") != "bgm" or sid in stem_ids:
                continue
            if e.get("speech") not in ("safe", "gap_only"):
                errs.append(f"{sid}.speech は safe か gap_only（BGMはしゃべりとの相性を測って決める）")
            if not isinstance(e.get("speech_snr_db"), (int, float)) or isinstance(e.get("speech_snr_db"), bool):
                errs.append(f"{sid}.speech_snr_db は測った数値")
            if e.get("lead") is True and e.get("speech") != "gap_only":
                errs.append(f"{sid}: リード入り（lead=true）の曲は gap_only")
        errs += _validate_scenes(data["scenes"], by_id)
        profiles = data.get("scene_profiles") or {}
        if not isinstance(profiles, dict) or "classic" in profiles:
            errs.append("scene_profiles はオブジェクト（classic は scenes 自体の名前なので使えません）")
        else:
            for pn, pv in profiles.items():            # 声に合わせた選曲プロファイル（例：dandy）。classic ＝ scenes（従来）に戻せる
                errs += [f"scene_profiles.{pn}: {x}" for x in _validate_scenes(pv, by_id)]
            if data.get("active_scene_profile") not in (None, "classic", *profiles):
                errs.append(f"active_scene_profile が scene_profiles にありません: {data.get('active_scene_profile')!r}")
    for sid, e in by_id.items():                      # ステム：同じ長さの、cue から選ばれない BGM であること
        st = e.get("stem")
        if st in (None, ""):
            continue
        t = by_id.get(st)
        if e.get("kind") != "bgm" or t is None or t.get("kind") != "bgm" or t.get("reserved") is not True:
            errs.append(f"{sid}.stem は reserved=true の BGM のID: {st!r}")
            continue
        try:
            n = [_frames(base / x["file"]) for x in (e, t)]
            if n[0] != n[1]:
                errs.append(f"{sid}.stem の長さが違います（同期できません）: {n[0]} != {n[1]} フレーム")
        except Exception:
            errs.append(f"{sid}.stem のファイルを読めません")
    for role, sid in (data.get("theme_jingle") or {}).items():
        if role not in ("show_start", "segment_change", "closing") or sid not in by_id or by_id[sid].get("kind") != "sfx":
            errs.append(f"theme_jingle.{role} は役割名とsfxのIDの組: {sid!r}")
    themes = data.get("themes") or {}
    for tn, t in themes.items():                      # テーマ（下敷き＋ステム＋ジングルの組）
        bed, jg = by_id.get((t or {}).get("bed")), by_id.get((t or {}).get("jingle"))
        if not (bed and bed.get("kind") == "bgm" and bed.get("stem")) or not (jg and jg.get("kind") == "sfx"):
            errs.append(f"themes.{tn} は bed（ステム付きBGMのID）と jingle（sfxのID）の組")
    if themes and "default" not in themes:
        errs.append("themes に default が必要です")
    if data.get("active_theme") not in (None, *themes):
        errs.append(f"active_theme が themes にありません: {data.get('active_theme')!r}")
    roles = data.get("roles") or {}
    for role, sid in roles.items():
        if sid not in by_id:
            errs.append(f"roles.{role} のIDがカタログにありません: {sid}")
    r = data.get("reaction") or {}
    d = r.get("default")
    if d not in by_id or "反応" not in (by_id[d].get("use") or []):
        errs.append(f"reaction.default は「反応」タグの音: {d!r}")
    for cls, sid in (r.get("by_class") or {}).items():
        if sid is not None and (sid not in by_id or "反応" not in (by_id[sid].get("use") or [])):
            errs.append(f"reaction.by_class.{cls} は「反応」タグの音: {sid!r}")
    return errs


def _validate_scenes(sc, by_id) -> List[str]:
    """scenes（場面ごとの選曲）の検証：IDの存在・種類、しゃべりの下に流す曲は safe だけ、待ち時間の上限。"""
    errs = []
    if not isinstance(sc, dict):
        return ["scenes がオブジェクトではありません"]
    if sc.get("mode") not in ("scenes", "single"):
        errs.append("scenes.mode は scenes か single")

    def need(where, sid, kind=None, speech=None, allow_none=False):
        if sid is None and allow_none:
            return
        e = by_id.get(sid)
        if e is None:
            errs.append(f"{where}: IDがカタログにありません: {sid!r}")
            return
        if kind and e.get("kind") != kind:
            errs.append(f"{where}: {sid} は {kind} ではありません")
        if speech and e.get("speech") != speech:
            errs.append(f"{where}: {sid} は speech={e.get('speech')!r}（しゃべりの下に流せるのは {speech} の曲だけ）")

    def hold(where, v):
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not (0 <= v <= 8):
            errs.append(f"{where} は 0〜8 秒: {v!r}")
    o, c, d = sc.get("open") or {}, sc.get("closing") or {}, sc.get("default") or {}
    need("scenes.open.jingle", o.get("jingle"), "sfx"); need("scenes.open.bed", o.get("bed"), "bgm", "safe"); hold("scenes.open.hold_sec", o.get("hold_sec"))
    need("scenes.closing.gap", c.get("gap"), "bgm"); need("scenes.closing.jingle", c.get("jingle"), "sfx"); hold("scenes.closing.gap_hold_sec", c.get("gap_hold_sec"))
    seen = set()
    for m in list(sc.get("moods") or []) + [dict(d, mood="default")]:
        w = f"scenes.moods[{m.get('mood')}]"
        if m.get("mood") in seen:
            errs.append(f"{w}: mood が重複しています")
        seen.add(m.get("mood"))
        if m.get("mood") != "default" and not (m.get("keywords") and all(isinstance(k, str) and k for k in m["keywords"])):
            errs.append(f"{w}.keywords は空でない文字列のリスト")
        if not m.get("jingles"):
            errs.append(f"{w}.jingles が空です")
        for j in m.get("jingles") or []:
            need(f"{w}.jingles", j, "sfx")
        if not m.get("bed"):
            errs.append(f"{w}.bed が空です")
        for b in m.get("bed") or []:
            need(f"{w}.bed", b, "bgm", "safe")                       # しゃべりの下に流す曲は safe だけ
        need(f"{w}.gap", m.get("gap"), "bgm", allow_none=True)
        hold(f"{w}.gap_hold_sec", m.get("gap_hold_sec", 0))
        if m.get("gap") is None and m.get("gap_hold_sec"):
            errs.append(f"{w}: gap がないのに gap_hold_sec があります")
    return errs


def _h(s: str) -> int:
    return int(hashlib.sha1(s.encode("utf-8")).hexdigest()[:8], 16)


class SfxCatalog:
    def __init__(self, data, base_dir=None, theme=None, scene_profile=None):
        self.base_dir = Path(base_dir) if base_dir else DEFAULT_CATALOG.parent
        errs = validate_catalog(data, base_dir)
        if errs:
            raise CatalogError("カタログが不正です: " + " / ".join(errs[:6]))
        self.data = data
        self.entries = [SoundEntry(**{k: e[k] for k in SoundEntry.__dataclass_fields__ if k in e}) for e in data["entries"]]
        self.by_id = {e.id: e for e in self.entries}
        self.roles = dict(data.get("roles") or {})
        self.theme_jingle = dict(data.get("theme_jingle") or {})
        # テーマの選択：引数 > 環境変数 TEATENDER_THEME > カタログの active_theme > default。知らない名前は default に戻して理由を残す
        self.themes = {k: dict(v) for k, v in (data.get("themes") or {}).items()}
        want = theme or os.environ.get("TEATENDER_THEME") or data.get("active_theme") or "default"
        self.theme_error = ""
        if self.themes and want not in self.themes:
            self.theme_error = f"テーマ {want!r} はありません（{', '.join(self.themes)}）。default を使います"
            want = "default"
        self.active_theme = want if self.themes else "default"
        self.bgm_swap = {}
        if self.themes and self.active_theme != "default":
            t = self.themes[self.active_theme]
            self.bgm_swap = {self.themes["default"]["bed"]: t["bed"]}
            self.theme_jingle = {role: t["jingle"] for role in (self.theme_jingle or {"show_start": 0, "closing": 0})}
        # シーン選曲：scenes があり mode=scenes で、テーマを指定していない（引数 theme／環境変数 TEATENDER_THEME が空）ときだけ
        # 選曲プロファイル：引数 > 環境変数 TEATENDER_SCENE_PROFILE > カタログの active_scene_profile > classic。classic ＝ scenes（従来の選曲）。知らない名前は classic に戻して理由を残す
        self.scene_profiles = {k: v for k, v in (data.get("scene_profiles") or {}).items()}
        wp = scene_profile or os.environ.get("TEATENDER_SCENE_PROFILE") or data.get("active_scene_profile") or "classic"
        self.scene_profile_error = ""
        if wp != "classic" and wp not in self.scene_profiles:
            self.scene_profile_error = f"選曲プロファイル {wp!r} はありません（classic, {', '.join(self.scene_profiles)}）。classic を使います"
            wp = "classic"
        self.scene_profile = wp
        self.scenes = data.get("scenes") if wp == "classic" else self.scene_profiles[wp]
        self.scene_mode = bool(self.scenes and self.scenes.get("mode") == "scenes" and not theme and not os.environ.get("TEATENDER_THEME"))
        if self.scene_mode:
            self.theme_jingle, self.bgm_swap = {}, {}              # 1テーマ固定のしくみは使わない
        rx = data.get("reaction") or {}
        self.default_reaction = rx["default"]
        self.reaction_by_class = dict(rx.get("by_class") or {})
        self.use_aliases = {k: list(v) for k, v in (data.get("use_aliases") or {}).items()}
        self.mood_aliases = {k: list(v) for k, v in (data.get("mood_aliases") or {}).items()}

    @classmethod
    def load(cls, path=None, theme=None, scene_profile=None):
        p = Path(path) if path else DEFAULT_CATALOG
        return cls(json.loads(p.read_text(encoding="utf-8")), p.parent, theme=theme, scene_profile=scene_profile)

    def duration(self, e: SoundEntry) -> float:
        """音の長さ（秒）。wav から読む。"""
        import wave
        with wave.open(str(self.base_dir / e.file)) as w:
            return w.getnframes() / w.getframerate()

    # ---- 反応（リスナーへの返事）----
    def reaction_ids(self) -> List[str]:
        return [e.id for e in self.entries if "反応" in e.use]

    def reaction_choices(self) -> List[dict]:
        """Gemini に渡す「反応」ショートリスト（IDと一言の説明）。"""
        return [{"id": e.id, "hint": e.hint} for e in self.entries if "反応" in e.use]

    def validate_reaction(self, raw) -> Optional[str]:
        """Gemini が返した sfx を検証。反応ショートリストのIDなら返し、それ以外は None。"""
        if not isinstance(raw, str):
            return None
        sid = raw.strip()
        return sid if sid in self.reaction_ids() else None

    def reaction_for_class(self, cls: str) -> Optional[str]:
        sid = self.reaction_by_class.get(cls, self.default_reaction if cls not in ("end", "declined") else None)
        return sid

    def resolve_reaction(self, raw, cls: str, from_ai: bool):
        """(sfx_id | None, how)。how: ai / ai_invalid / ai_none / class。
        - AI が有効なIDを返した → そのID
        - AI が無効なIDを返した（反応リストに無い・文字列でない）→ 既定のやわらかいピン
        - AI が "none" と返した → 鳴らさない
        - AI の項目なし / null、AIなし（モック）→ クラスに応じた音"""
        if from_ai and raw is not None:
            if isinstance(raw, str) and raw.strip().lower() in ("none", "null", ""):
                return None, "ai_none"
            ok = self.validate_reaction(raw)
            if ok:
                return ok, "ai"
            return self.default_reaction, "ai_invalid"
        return self.reaction_for_class(cls), "class"

    # ---- 台本のキュー ----
    def _score(self, e: SoundEntry, text: str) -> float:
        s = 0.0
        for use in e.use:
            for a in self.use_aliases.get(use, []):
                i = text.find(a)
                if i >= 0:
                    s += 3 + 1.0 / (1 + i)
        for m in e.mood:
            for a in self.mood_aliases.get(m, []):
                i = text.find(a)
                if i >= 0:
                    s += 1 + 1.0 / (1 + i)
        return s

    def pick_cue(self, kind: str, mood: str, key: str = "") -> Optional[SoundEntry]:
        """台本のキュー（type=bgm/sfx, mood）に合う音を、毎回同じに選ぶ。
        スコアが最大の候補が複数あるときは、(kind, mood[, key]) のハッシュで1つに決める（乱数なし）。
        BGM は key を使わない（同じ mood なら同じ曲 → 区切りをまたいでも曲が変わらない）。"""
        mood = mood or ""
        if kind == "bgm":
            pool = [e for e in self.entries if e.kind == "bgm" and not e.reserved and e.speech != "gap_only"]
        else:
            pool = [e for e in self.entries if e.kind == "sfx" and not e.reserved and any(u != "反応" for u in e.use)]
        if not pool:
            return None
        scored = [(self._score(e, mood), e) for e in pool]
        best = max(s for s, _ in scored)
        if best <= 0:
            if kind == "sfx":
                cands = [e for e in pool if "気づき" in e.use] or pool
            else:
                cands = pool
        else:
            cands = [e for s, e in scored if s == best]
        cands = sorted(cands, key=lambda e: e.id)
        seed = f"{kind}|{mood}" + (f"|{key}" if kind == "sfx" else "")
        e = cands[_h(seed) % len(cands)]
        return self.by_id.get(self.bgm_swap.get(e.id), e)           # 選んだテーマの下敷きに差し替える

    def role_entry(self, role: str, theme: bool = False) -> Optional[SoundEntry]:
        """自動で鳴らす音。theme=True なら、theme_jingle に登録された役割はテーマジングルに差し替える。"""
        if theme and self.theme_jingle.get(role) in self.by_id:
            return self.by_id[self.theme_jingle[role]]
        return self.by_id.get(self.roles.get(role) or "")

    def stem_url(self, e: SoundEntry) -> Optional[str]:
        t = self.by_id.get(e.stem) if e.stem else None
        return t.url if t else None

    def play_dict(self, e: SoundEntry, source: str = "cue", duration_sec: float = None) -> dict:
        return {"kind": e.kind, "label": e.id, "sfx_id": e.id, "file": e.file, "url": e.url, "intensity": e.gain,
                "loop": e.loop, "source": source, "autoplay_music": False, "duration_sec": duration_sec}


class CatalogBackend(LocalFileBackend):
    """台本のキュー（sfx / bgm start）をカタログの音に対応づける。再生はブラウザ（Web Audio）。"""
    name = "catalog"

    def __init__(self, catalog: SfxCatalog, **kw):
        super().__init__(**kw)
        self.catalog = catalog
        self.director = None            # SceneDirector（シーン選曲のとき、セッションが入れる）

    def handle(self, ev):
        k = ev.get("kind")
        if k in ("sfx", "bgm") and ev.get("action", "start") in ("start", "") and ev.get("source") != "sound_director" \
                and not ev.get("sfx_id"):
            key = f"{ev.get('seg')}|{ev.get('line')}|{ev.get('label')}"
            if k == "bgm" and self.director is not None and ev.get("seg") is not None:
                e = self.director.bed_for_segment(ev["seg"])             # シーン選曲：BGMキューは、その区間で決めた（しゃべりの下に流せる）下敷きに
            else:
                e = self.catalog.pick_cue(k, ev.get("label") or "", key)
            if e:
                ev.update(sfx_id=e.id, file=e.file, url=e.url, intensity=e.gain, loop=e.loop, source=ev.get("source") or "cue")
                if e.stem:
                    ev["stem_url"] = self.catalog.stem_url(e)          # メロディのステム（しゃべっていない間だけ重ねる）
            else:
                ev.update(file=None, url=None)
        if ev.get("kind") == "bgm" and ev.get("action", "start") == "start" and ev.get("sfx_id"):
            ent = self.catalog.by_id.get(ev["sfx_id"])
            if ent is not None and ent.speech == "gap_only":              # しゃべりの下に流してはいけない曲（すき間BGMは action=gap だけ）
                raise ValueError(f"{ent.id} は gap_only の曲です。しゃべりの下の BGM（start）にはできません")
        self.log.append(describe(ev))
        return ev

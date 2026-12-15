"""構造プラン（advancerが候補ごとに使う話の組み立て）。moves は phrases.POOLS のキー。"""
import radio

REPLY_PLANS = {
    "echo_detail": ["accept", "everyday_detail", "link_topic", "destination_nudge", "gentle_question"],
    "tangent_story": ["accept", "self_tangent", "pickup_word", "destination_nudge"],
    "memory_echo": ["accept", "mem_echo", "reflect", "destination_nudge", "gentle_question"],
    "signpost_first": ["destination_nudge", "pickup_word", "everyday_detail", "signpost_next"],
    "quiet_question": ["pickup_word", "self_tangent", "gentle_question"],
}
EXPLORE_PLANS = {
    "explore_sum_answer": ["accept", "explore_summary", "explore_answer", "destination_nudge"],
    "explore_sum_tangent": ["accept", "explore_summary", "self_tangent", "explore_answer"],
    "explore_gather": ["accept", "explore_gather", "pickup_word", "gentle_question"],
}
LISTEN_PLANS = {
    "listen_detail": ["listen_tangent", "everyday_detail", "link_topic", "signpost_next"],
    "listen_tangent": ["listen_tangent", "self_tangent", "destination_nudge"],
    "listen_quiet": ["listen_tangent", "everyday_detail", "destination_nudge"],
}
SWITCH_PLANS = {
    "switch_detail": ["switch_open", "everyday_detail", "destination_nudge", "gentle_question"],
    "switch_tangent": ["switch_open", "self_tangent", "destination_nudge"],
}
OPEN_BLOCK = "block"


def opening_plans(nblocks, has_memory, has_film):
    tail = (["film_aside"] if has_film else []) + ["open_tail"]
    mem = ["mem_echo"] if has_memory else []
    return {
        "open_weather_first": ["greet", "weather", "news", "concept_intro"] + mem + [OPEN_BLOCK] * nblocks + tail,
        "open_concept_first": ["greet", "concept_intro", "weather", "news"] + [OPEN_BLOCK] * nblocks + mem + tail,
        "open_split": ["greet", "weather", "concept_intro", "news"] + [OPEN_BLOCK] * max(1, nblocks - 1)
                      + mem + [OPEN_BLOCK] + tail,
    }


def choose(kind, pattern, n_participants, has_memory, last_plan, seed, n=3, nblocks=4, has_film=False):
    """seed から決定的に n 個のプランを選ぶ。直前に使ったプランは、他に選べるなら避ける。"""
    rng = radio.stable_rng("plans", seed)
    if kind == "opening":
        pool = opening_plans(nblocks, has_memory, has_film)
    elif kind == "listen":
        pool = dict(LISTEN_PLANS)
    elif kind == "switch":
        pool = dict(SWITCH_PLANS)
    else:
        pool = dict(REPLY_PLANS)
        if not has_memory:
            pool.pop("memory_echo")
        if pattern == "explore":
            pool = dict(EXPLORE_PLANS) if n_participants >= 2 else {
                "explore_gather": EXPLORE_PLANS["explore_gather"], **{k: v for k, v in pool.items()
                                                                     if k in ("tangent_story", "echo_detail")}}
            if n_participants < 2:
                pool.pop("explore_sum_answer", None)
    ids = sorted(pool)
    rng.shuffle(ids)
    fresh = [i for i in ids if i != last_plan] or ids
    # メモリがあるときは memory_echo を必ず候補に入れる（配線を確認しやすくするため）
    if has_memory and "memory_echo" in pool and "memory_echo" not in fresh[:n]:
        fresh = ["memory_echo"] + [i for i in fresh if i != "memory_echo"]
    return [{"id": i, "moves": list(pool[i])} for i in fresh[:n]]

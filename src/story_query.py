"""Local bilingual query planning and evidence selection within one visible route."""

import re
import logging
from dataclasses import dataclass
from statistics import median

from .ranking import EARLY, LATE, rank
from .story_text import normalize, terms, KANA

INTENTS = {
    "place": (
        r"去哪里|在哪儿|在哪里|どこ|何処",
        "去 前往 到达 车站 学校 行く 着く 場所",
    ),
    "promise": (
        r"约定|約束|承诺|兑现|履约|说好|果たす",
        "约定 说好 承诺 兑现 約束 果たす",
    ),
    "relationship": (
        r"関係|关系|信任|信頼|恋人|朋友|友達|仲直り|和好|告白",
        "关系 信任 和好 朋友 関係 信頼 仲直り 友達",
    ),
    "cause": (r"为什么|原因|为何|なぜ|どうして|理由", "因为 所以 原因 理由 から ため"),
    "thread": (
        r"伏笔|伏線|线索|未解|手がかり|谜团|謎",
        "伏笔 线索 谜团 伏線 手がかり 謎",
    ),
    "goal": (r"目标|梦想|愿望|目標|夢|願い", "目标 梦想 愿望 目標 夢 願い"),
}
# A relationship change is more specific than a generic relationship mention.
CHANGES = (
    ("和好", "和解", "重归于好", "冰释前嫌", "言归于好", "仲直り", "仲を取り戻"),
    ("决裂", "绝交", "断绝关系", "絶交", "仲違い", "縁を切"),
    ("信任", "信赖", "信頼", "信用", "心を開"),
    ("告白", "表白", "表明心意", "想いを伝え", "気持ちを伝え"),
)
PRONOUN = re.compile(r"她(?!们)|他(?!们)|彼女(?!たち)|彼(?!女|ら)|あの人")
STOP = {
    "因为",
    "所以",
    "个人",
    "两个",
    "理由",
    "原因",
    "ため",
    "から",
    "当时",
    "现在",
    "已经",
    "我们",
    "什么",
    "这个",
    "那个",
    "可以",
    "还是",
    "怎么",
    "一个",
    "他们",
    "的是",
    "どこ",
    "いつ",
    "する",
    "した",
    "です",
    "ます",
    "いる",
    "った",
    "って",
    "こと",
    "その",
    "あの",
}


@dataclass(frozen=True)
class Plan:
    queries: tuple
    people: tuple
    intents: tuple
    time: str
    topics: tuple
    changes: tuple


def understand(query, actors=(), aliases=(), memories=()):
    q = normalize(query).strip()
    people = tuple(a for a in actors if normalize(a) in q)
    variants = [query]
    if not people and len(actors) == 1 and PRONOUN.search(q):
        people = tuple(actors)
        variants.append(PRONOUN.sub(lambda _: actors[0], query))
    for alias, main in sorted(aliases):
        if alias in q and alias != main:
            variants.append(q.replace(alias, main))
            break
    intents = tuple(k for k, (rx, _) in INTENTS.items() if re.search(rx, q))
    time = (
        "early"
        if EARLY.search(q)
        else "late"
        if LATE.search(q)
        else "past"
        if re.search("当时|以前|あの時|当時", q)
        else "any"
    )
    changes = next((family for family in CHANGES if any(t in q for t in family)), ())
    if changes:
        variants.append(" ".join(changes))
    for key in intents[:2]:
        if key == "cause" or (changes and key == "relationship"):
            # Generic connective words alone match unrelated explanations.
            continue
        variants.append(" ".join((*people, INTENTS[key][1])))
    labels = {"promise": "未履行约定", "thread": "未解线索", "goal": "最近目标"}
    targets = {labels[i] for i in intents if i in labels}
    topics = []
    for m in memories:
        if m["status"] not in targets or (people and m["name"] not in people):
            continue
        topics.append(m.get("topic") or m["text"])
        variants.append(m["name"] + " " + topics[-1])
        if len(topics) == 2:
            break
    return Plan(
        tuple(dict.fromkeys(variants)), people, intents, time, tuple(topics), changes
    )


def features(text):
    return {t for t in terms(text) if len(t) > 1 and t not in STOP}


def shortlist(plan, hits, lexicon, names, limit, db=None, encoder=None, vector=None):
    """Fuse independent queries, then rescore a bounded number of short excerpts."""
    query = plan.queries[0]
    keys = features(query) | lexicon.expand(query)
    resolved = {normalize(a) for a in plan.people}
    order = {}
    scores = {}
    distances = {id(r): v for r, v in hits if v is not None}
    pool = max(30, limit * 5)
    for j, variant in enumerate(plan.queries):
        candidates = hits if j == 0 else [(r, None) for r, _ in hits]
        for n, r in enumerate(rank(variant, candidates, pool, names, lexicon=lexicon)):
            k = id(r)
            order[k] = r
            scores[k] = scores.get(k, 0) + (
                1 if not j else 0.12 if plan.time == "any" else 0.03
            ) * 10 / (10 + n)
    # Independently compare the query with one focused utterance per candidate.
    # Treat both sides as queries, dropping speaker labels and batching duplicates.
    focus_scores = {}
    encode = getattr(encoder, "queries", None)
    if vector is not None and db is not None and encode:
        pending = {}
        for k, r in sorted(order.items(), key=lambda kv: -scores[kv[0]]):
            lines = r["text"].splitlines()
            if not lines:
                continue
            focus = max(lines[:24], key=lambda s: len(keys & features(s[:512])))
            if r.get("level") in (0, 2, "history") and "：" in focus:
                focus = focus.split("：", 1)[1]
            if focus.strip():
                pending.setdefault(focus[:512], []).append(k)
            if len(pending) == 12:
                break
        if pending:
            try:
                encoded = encode(list(pending))
                for ids, v in zip(pending.values(), encoded, strict=True):
                    d = db.execute(
                        "SELECT vec_distance_cosine(?,?)", (v, vector)
                    ).fetchone()[0]
                    if d is not None:
                        focus_scores.update(dict.fromkeys(ids, 1 - d))
            except Exception:
                logging.warning("Excerpt reranking unavailable")
    raw = [v for _, v in hits if v is not None]
    baseline = median(raw) if raw else 0
    focus_base = median(focus_scores.values()) if focus_scores else 0
    japanese = bool(KANA.search(query))
    peak = max(raw, default=0)
    results = []
    for k, r in order.items():
        text = normalize(r["text"])
        exact = normalize(query).strip() in text
        overlap = any(t in text for t in keys) or bool(keys & features(text))
        change = any(t in text for t in plan.changes)
        intent = change or any(
            i != "cause"
            and not (plan.changes and i == "relationship")
            and re.search(INTENTS[i][0], text)
            for i in plan.intents
        )
        if "place" in plan.intents and re.search(
            r"去[^哪]|前往|到达|駅|公園|に行|へ行", text
        ):
            intent = True
        topic = any(normalize(t) in text for t in plan.topics)
        similarity = distances.get(k, 0)
        # E5 distributions differ between monolingual and cross-language pairs.
        cross = japanese != bool(KANA.search(text))
        floor = (0.725 if japanese else 0.80) if cross else (0.80 if japanese else 0.87)
        focus = focus_scores.get(k, 0)
        semantic = similarity >= floor and (
            similarity >= 0.875
            or (len(raw) >= 4 and similarity >= max(peak - 0.03, baseline - 0.008))
        )
        if not semantic and focus >= floor + 0.015 and focus > focus_base + 0.015:
            semantic = True
        reference = bool(
            resolved
            and not plan.intents
            and any(a in text for a in resolved)
            and PRONOUN.search(query)
        )
        if not (exact or overlap or intent or topic or semantic or reference):
            continue
        confidence = (
            "direct" if exact or overlap else "semantic" if semantic else "context"
        )
        bonus = max(0, min(1, (focus - focus_base) / 0.05)) if focus else 0
        score = (
            scores[k]
            + 0.32 * topic
            + 0.55 * change
            + 0.14 * bonus
            + 0.025 * intent
            + 0.025 * any(normalize(p) in text for p in plan.people)
        )
        results.append(dict(r, confidence=confidence, _score=score))
    return sorted(results, key=lambda r: -r["_score"])

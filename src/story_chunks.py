"""In-memory narrative units over verified, 1-based inclusive reading ranges."""

import logging
import math
import re
from dataclasses import dataclass

from .story_text import in_scope


@dataclass(frozen=True, slots=True)
class Chunk:
    id: str
    level: int
    scene: str
    first: int
    last: int
    text: str
    parent: str | None = None
    refs: tuple[int, ...] = ()
    source: str = ""
    offset: int = 0

    def materialize(self, book, ranges):
        """Recheck the current cursor before resolving a lazy window or scene."""
        if not any(
            scene == self.scene and lo <= self.first <= self.last <= hi
            for scene, lo, hi in ranges
        ):
            raise ValueError("片段不在当前已读范围内")
        if self.level not in (1, 3):
            return self.text
        return "\n".join(
            f"{speaker}：{body}"
            for speaker, body in book[self.scene][self.first - 1 : self.last]
        )


# Only narrative cues and explicit script markers can force a scene change.
TRANSITION = re.compile(
    r"^(?:翌日|翌朝|翌晩|次の日|その翌日|次日|次の朝|第二天|几天后|多年后|翌年|(?:数|[零一二两三四五六七八九十百0-9]+)(?:小时|分钟|天|个月|年|日|時間|分|か月)[後后])(?:[、，。\s…：:の]|$)"
)
MARKER = re.compile(
    r"^(?:【(?:场景|場面|選択肢|选项|章节|シーン)[：:】]|\[(?:scene|choice|chapter)\b)",
    re.I,
)
SHORT = re.compile(
    r"^(?:嗯+|好|是吗|哦+|啊+|唔+|诶|是|不|对|はい|うん|えっ|そう)[。！？!?…～~、\s]*$"
)


def scene_boundary(speaker, body):
    body = body.strip()
    return MARKER.match(body) or (
        speaker in ("", "旁白", "地の文", "ナレーション", "叙述")
        and TRANSITION.match(body)
    )


def _semantic(lines, encoder, window=None, informative=None):
    """Find valleys between local context windows, ignoring short reactions."""
    if encoder is None or len(lines) < 16:
        return {}
    if informative is None:
        informative = [
            (i, t)
            for i, (_, t) in enumerate(lines)
            if len(t.strip()) >= 4 and not SHORT.fullmatch(t.strip())
        ]
    if window:
        lo, hi = window
        from bisect import bisect_left

        first = bisect_left(informative, (lo - 3,))
        last = bisect_left(informative, (hi + 4,))
        informative = informative[max(0, first - 3) : last + 3]
    if len(informative) < 6:
        return {}
    try:
        encode = getattr(encoder, "queries", encoder)
        vectors = []
        for start in range(0, len(informative), 12):
            batch = informative[start : start + 12]
            for (i, _), v in zip(batch, encode([t for _, t in batch]), strict=True):
                if isinstance(v, bytes):
                    v = memoryview(v).cast("f")
                vectors.append((i, v))
        scores = {}
        for pos in range(3, len(vectors) - 2):
            i = vectors[pos][0]
            if (
                i < 8
                or len(lines) - i < 8
                or lines[i - 1][1].rstrip().endswith(("？", "?"))
            ):
                continue
            left, right = (
                [sum(col) for col in zip(*(v for _, v in group), strict=True)]
                for group in (vectors[pos - 3 : pos], vectors[pos : pos + 3])
            )
            norm = math.hypot(*left) * math.hypot(*right)
            if norm:
                scores[i] = sum(a * b for a, b in zip(left, right, strict=True)) / norm
        return {
            i: s
            for i, s in scores.items()
            if s < 0.94
            and s == min(scores.get(j, 1) for j in range(i - 2, i + 3))
            and (
                s < 0.86
                or max(scores.get(j, s) for j in range(i - 3, i + 4)) - s >= 0.012
            )
        }
    except Exception:
        if getattr(encoder, "strict", False):
            raise
        logging.warning("Semantic segmentation unavailable, using dialogue boundaries")
        return {}


def _pieces(text, budget, size):
    start = 0
    while size(text[start:]) > budget:
        lo, hi = start, len(text)
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if size(text[start:mid]) <= budget:
                lo = mid
            else:
                hi = mid
        if lo == start:
            raise ValueError("分块预算不足以容纳一个字符")
        yield start, text[start:lo]
        start = lo
    yield start, text[start:]


def _passages(lines, encoder, budget, size, base, previous):
    prior, lo, hi, state = previous or ({}, 0, 0, {})
    # A changed line affects three neighbours in score space, and six
    # informative utterances in either direction. Short reactions can be sparse.
    left, right = lo - base - 11, hi - base + 11
    informative = None
    if prior:
        informative = [
            (i, t)
            for i, (_, t) in enumerate(lines)
            if len(t.strip()) >= 4 and not SHORT.fullmatch(t.strip())
        ]
        useful = [i for i, _ in informative]
        from bisect import bisect_left, bisect_right

        i = bisect_left(useful, lo - base)
        j = bisect_right(useful, hi - base)
        left = min(left, useful[i - 6] - 3 if i >= 6 else -1)
        right = max(right, useful[j + 5] + 3 if j + 5 < len(useful) else len(lines))
    covered = -1
    start = 0
    while start < len(lines):
        old = prior.get(base + start)
        if old:
            last = old[0] - base
            if last < len(lines) and (last < left or start > right):
                state["stable"] += 1
                yield start, last, 0, old[1]
                start = last + 1
                continue
        if start + 24 > covered:
            covered = start + 48 if prior else len(lines) + 24
            cuts = _semantic(
                lines, encoder, (start, covered) if prior else None, informative
            )
        speaker, body = lines[start]
        text = f"{speaker}：{body}"
        if size(text) > budget:
            for offset, part in _pieces(text, budget, size):
                yield start, start, offset, part
            start += 1
            continue
        end = start + 1
        while end < len(lines) and end - start < 24:
            if end - start >= 8 and end in cuts:
                break
            speaker, body = lines[end]
            candidate = text + "\n" + speaker + "：" + body
            if size(candidate) > budget:
                break
            text = candidate
            end += 1
        if (
            end < len(lines)
            and end - start > 1
            and lines[end - 1][1].rstrip().endswith(("？", "?"))
        ):
            end -= 1
            text = "\n".join(f"{w}：{t}" for w, t in lines[start:end])
        yield start, end - 1, 0, text
        start = end


def segment(
    book, ranges, rows=(), *, encoder=None, budget=320, size=len, previous=None
):
    """L3 is a range, L0/L1 point to it, L2 stores bounded model input, L4 keeps evidence."""
    if budget < 1:
        raise ValueError("分块预算必须为正数")
    result = []
    facts = [
        r
        for r in rows
        if r["kind"] in ("约定", "变化", "事件", "关系", "事实")
        and r.get("origin") != "ledger"
    ]
    for visit, (scene, first, last) in enumerate(ranges):
        if not 1 <= first <= last <= len(book[scene]):
            raise ValueError("分块范围超出剧本")
        prefix = f"{visit}:{scene}:"
        boundaries = (
            [first]
            + [
                n
                for n in range(first + 1, last + 1)
                if scene_boundary(*book[scene][n - 1])
            ]
            + [last + 1]
        )
        parents = {}
        for a, stop in zip(boundaries, boundaries[1:]):
            root = prefix + f"scene:{a}"
            result.append(Chunk(root, 3, scene, a, stop - 1, ""))
            lines = book[scene][a - 1 : stop - 1]
            for i, j, offset, text in _passages(
                lines, encoder, budget, size, a, previous
            ):
                result.append(
                    Chunk(
                        prefix + f"passage:{a + i}:{offset}",
                        2,
                        scene,
                        a + i,
                        a + j,
                        text,
                        root,
                        offset=offset,
                    )
                )
            for n, (speaker, body) in enumerate(lines, a):
                parents[n] = root
                result.append(
                    Chunk(
                        prefix + f"line:{n}", 0, scene, n, n, f"{speaker}：{body}", root
                    )
                )
                lo, hi = max(a, n - 3), min(stop - 1, n + 3)
                # Store the range only. Materialize windows on demand.
                result.append(
                    Chunk(prefix + f"window:{n}", 1, scene, lo, hi, "", root, (n,))
                )
        for row in facts:
            if in_scope(row, [(scene, first, last)]):
                refs = tuple(sorted(set(row.get("lines") or [row["line"]])))
                parent = (
                    parents[refs[0]] if parents[refs[0]] == parents[refs[-1]] else None
                )
                result.append(
                    Chunk(
                        prefix + "fact:" + row["id"],
                        4,
                        scene,
                        refs[0],
                        refs[-1],
                        row["text"],
                        parent,
                        refs,
                        row["id"],
                    )
                )
    return result

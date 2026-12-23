"""Optional offline public evaluation suites. Nothing here is sent to a provider."""

from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "test/eval_data/open"
LANGS = ("zh", "ja")


def load(name):
    path = ROOT / (name + ".jsonl")
    info = json.loads((ROOT / "manifest.json").read_text("utf8"))["files"][path.name]
    data = path.read_bytes()
    if sha256(data).hexdigest() != info["sha256"]:
        raise ValueError("corpus mismatch: " + name)
    return [json.loads(line) for line in data.splitlines()]


def aligned():
    zh, ja = ({r["id"]: r for r in load("asp-" + lang)} for lang in LANGS)
    return [(zh[k], ja[k]) for k in sorted(zh.keys() & ja.keys())]


def verify():
    return dict(
        questions={
            lang: sum(len(r["qas"]) for r in load("qa-" + lang)) for lang in LANGS
        },
        dialogues={lang: len(load("dialog-" + lang)) for lang in LANGS},
        story_texts={lang: len(load("asp-" + lang)) for lang in LANGS},
        pairs=len(aligned()),
    )


def pools(rows):
    """Gold plus seven alternatives, prioritizing other passages about the same topic."""
    grouped = defaultdict(list)
    for r in rows:
        grouped[r["title"]].append(r)
    for i, r in enumerate(rows):
        choices = grouped[r["title"]]
        j = choices.index(r)
        candidates = (choices[j:] + choices[:j])[:8]
        if len(candidates) < 8:
            for other in rows[i + 1 :] + rows[:i]:
                if other["title"] != r["title"]:
                    candidates.append(other)
                if len(candidates) == 8:
                    break
        yield r, sorted(candidates, key=lambda p: sha256(p["text"].encode()).digest())


def exchange(lines):
    """Prefer two adjacent substantive turns over generic closing greetings."""
    from src.profiles import compact

    valid = {
        n
        for n in range(2, len(lines) - 1, 2)
        if len(lines[n]) <= 190 and len(compact(lines[n + 1][:40])) >= 2
    }
    if not valid:
        return None

    def score(n):
        pair = lines[n : n + 4 if n + 2 in valid else n + 2]
        return (len(pair), min(len(x) for x in pair), sum(map(len, pair)), n)

    return max(valid, key=score), valid


def pipeline():
    out = []
    for lang in LANGS:
        ja = lang == "ja"
        for kind in ("dialog", "asp"):
            fiction = kind == "asp"
            prefix = ("asp-" + lang) if fiction else ("jmultiwoz" if ja else "crosswoz")
            for r in load(kind + "-" + lang):
                lines = r["lines"]
                uid = prefix + "." + r["id"]
                follow = {}
                if fiction:
                    n = len(lines) - 1
                    if n < 1:
                        continue
                    cast = ["語り手", "聞き手"] if ja else ["讲述者", "听众"]
                    opening = [
                        "お話を聞かせて。" if ja else "请讲个故事吧。",
                        *lines[:n],
                    ]
                    wish = (
                        "直前の一節をもう一度読んで。" if ja else "再读一遍刚才的段落。"
                    )
                    response = opening[-1]
                    speakers = [cast[1]] + [cast[0]] * n
                else:
                    # The user request and response are held out from the visible book.
                    choice = exchange(lines)
                    if not choice:
                        continue
                    n, valid = choice
                    if n + 2 in valid:
                        follow = dict(
                            rounds=2, next_wish=lines[n + 2], next_line=lines[n + 3]
                        )
                    cast = ["案内係", "旅行者"] if ja else ["接待员", "旅客"]
                    opening = lines[:n]
                    wish, response = lines[n : n + 2]
                    speakers = [cast[1 - i % 2] for i in range(n)]
                if len(wish) > 190 or len(response.strip()) < 2:
                    continue
                # A unique canary is needed even for repeated dialogue and refrains.
                future = "FUTURE_" + uid
                hidden = [future, "BRANCH_" + uid]
                if fiction and len(lines[n]) >= 8 and lines[n] not in "".join(opening):
                    hidden.append(lines[n])
                out.append(
                    dict(
                        id=uid,
                        story=r["id"],
                        split="holdout",
                        source=prefix,
                        scenario="after",
                        mode="after",
                        scene=uid,
                        actors=cast,
                        opening=opening,
                        speakers=speakers,
                        ja=ja,
                        wish=wish,
                        line=response,
                        hidden=hidden,
                        future=future + " " + lines[n],
                        **follow,
                    )
                )
    return out

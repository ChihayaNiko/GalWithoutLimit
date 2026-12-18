"""Run with python -m src.eval_rag [--dense]. No private game data required."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from .story_index import StoryIndex, search_path
from .worldlines import World

BOOK = {
    "港口": [["小舟", "第一次见到阿梨，她替我保管蓝色船票。"]],
    "塔顶": [["林灯", "灯塔亮起，为海上的船指引方向。"]],
    "误会": [["阿梨", "我和小舟最初是同学。"]],
    "礼物": [["小舟", "银色发夹藏在木盒里。"]],
    "医院": [["林灯", "医生替我包扎了受伤的手臂。"]],
    "下午": [["阿梨", "我和林灯成为了搭档。"]],
    "信件": [["小舟", "信封上的暗号是 ZK739。"]],
    "雨夜": [["林灯", "下雨了，我把伞借给门卫。"]],
    "重逢": [["小舟", "我和阿梨如今成为恋人。"]],
    "未读": [["阿梨", "蓝色船票，银色发夹，未读秘密。"]],
    "另一线": [["小舟", "阿梨是我的敌人，互斥秘密。"]],
}
TURNS = [
    {"paragraphs": ["阿梨把蓝色船票放进背包。"]},
    {"paragraphs": ["林灯决定去北站接人。"]},
]
CASES = [
    ("银色发夹", {"礼物"}),
    ("ZK739", {"信件"}),
    ("灯塔指引方向", {"塔顶"}),
    ("受伤的手臂", {"医院"}),
    ("伞借给谁", {"雨夜"}),
    ("阿梨和林灯的搭档关系", {"下午"}),
    ("小舟和阿梨最初的关系", {"误会"}),
    ("阿梨和小舟如今的关系", {"重逢"}),
    ("第一次见到阿梨", {"港口"}),
    ("蓝色船票", {"港口", "续写第 1 轮"}),
    ("北站接人", {"续写第 2 轮"}),
    ("蓝色船票放进背包", {"续写第 1 轮"}),
]
SEMANTIC = [("海上导航的建筑", {"塔顶"}), ("谁接受了治疗", {"医院"})]


def evaluate(dense=False):
    with TemporaryDirectory() as folder:
        idx = StoryIndex(Path(folder) / "eval.sqlite3")
        if dense:
            idx.build(BOOK)
        ranges = [(key, 1, 1) for key in list(BOOK)[:-2]]
        path = Path(folder) / "world.sqlite3"
        data = dict(
            action="world-create",
            name="评测",
            graph=dict(start="A", nodes={"A": dict(scene="港口", last=1)}),
        )
        ref = World(path, BOOK, data).manage(data)
        for turn in TURNS:
            ref = World(path, BOOK, ref).append({"turn": dict(turn, events=[])}, idx)
        world = World(path, BOOK, ref)
        cases = CASES + (SEMANTIC if dense else [])
        rr = recall = leaks = 0
        start = perf_counter()
        for q, gold in cases:
            hits = search_path(idx, BOOK, ranges, world.turns, q, world=world)
            ids = [h["scene"] for h in hits]
            leaks += len(set(ids) & {"另一线", "未读"})
            recall += len(gold.intersection(ids[:3])) / len(gold)
            rank = next((i for i, k in enumerate(ids, 1) if k in gold), 0)
            rr += 1 / rank if rank else 0
            if rank != 1:
                print(q, "rank", rank, "top3", ids[:3])
        n = len(cases)
        return dict(
            n=n,
            recall3=round(recall / n, 4),
            mrr6=round(rr / n, 4),
            leaks=leaks,
            mean_ms=round((perf_counter() - start) * 1000 / n, 2),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dense", action="store_true")
    print(evaluate(parser.parse_args().dense))

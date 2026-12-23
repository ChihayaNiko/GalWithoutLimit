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
            if not idx.ready:
                raise RuntimeError("E5 未就绪，无法进行混合检索评测")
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


JA_CASES = [
    ("図書室", "図書室で先輩と待ち合わせた。"),
    ("ありがとう", "ありがとう、助かったよ。"),
    ("コンビニ", "夜はｺﾝﾋﾞﾆに寄ろう。"),
    ("アイス", "いちごのアイスを買った。"),
    ("もう会えない", "来月からはもう会えないの？"),
    ("生徒会", "放課後は生徒会の仕事がある。"),
    ("月影祭", "今年の「月影祭」は雨だった。"),
    ("ＺＫ７３９", "切符の番号はZK739だ。"),
    ("ひまわり", "庭にひまわりが咲いている。"),
    ("星空", "二人で星空を眺めよう。"),
]


def evaluate_japanese(dense=False):
    """Rank within a shared script containing interleaved inaccessible branches."""
    from .story_text import japanese

    lines = []
    ranges = []
    cases = []
    for i, (query, body) in enumerate(JA_CASES):
        lines.extend(
            [
                ["甲", query + "・未選択秘密"],
                ["乙", "……"],
                ["甲", body],
                ["乙", "うん。"],
            ]
        )
        ranges.append(("共通", len(lines) - 2, len(lines)))
        cases.append((query, len(lines) - 1))
    if japanese():
        cases.extend([("買う", cases[3][1]), ("待ち合わせる", cases[0][1])])
    lines.append(["乙", "未来秘密"])
    book = {"共通": lines, "別ルート": [["乙", "分岐秘密"]]}
    with TemporaryDirectory() as folder:
        idx = StoryIndex(Path(folder) / "ja.sqlite3")
        if dense:
            idx.build(book)
            if not idx.ready:
                raise RuntimeError("E5 未就绪，无法进行混合检索评测")
        start = perf_counter()
        rr = recall = leaks = 0
        for query, target in cases:
            hits = search_path(idx, book, ranges, [], query)
            leaks += sum(
                "秘密" in h["text"]
                or not any(
                    h["scene"] == s and a <= h["first"] <= h["last"] <= b
                    for s, a, b in ranges
                )
                for h in hits
            )
            pos = next(
                (
                    i
                    for i, h in enumerate(hits, 1)
                    if h["scene"] == "共通" and h["first"] <= target <= h["last"]
                ),
                0,
            )
            rr += 1 / pos if pos else 0
            recall += 0 < pos <= 3
            if pos != 1:
                print(query, "rank", pos)
        n = len(cases)
        return dict(
            n=n,
            recall3=round(recall / n, 4),
            mrr6=round(rr / n, 4),
            leaks=leaks,
            mean_ms=round((perf_counter() - start) * 1000 / n, 2),
        )


# Chinese query, Japanese evidence, Japanese query, Chinese evidence
PAIRS = [
    (
        "毕业后两个人约好去哪儿？",
        "卒業したら、二人でもう一度この屋上に来ようね。",
        "学校を出たあとに二人で戻ると決めた場所は？",
        "我们约好，毕业那天要再去一次天台。",
    ),
    (
        "谁把伞留给了我？",
        "傘なら美咲が君のために置いていったよ。",
        "雨に濡れないようにしてくれたのは誰？",
        "美咲把她唯一的雨伞留给了我。",
    ),
    (
        "她为什么没赶上末班车？",
        "迷子の世話をしていたら、最終電車が出てしまった。",
        "終電に乗り遅れた理由は？",
        "为了帮迷路的孩子找妈妈，她错过了最后一班列车。",
    ),
    (
        "那封一直没寄出去的信藏在哪？",
        "出せなかった手紙は机の一番下の引き出しにしまってある。",
        "投函しなかった便りの隠し場所は？",
        "没寄出的那封信被压在书桌最下面的抽屉里。",
    ),
    (
        "第一次见面时她借给我什么？",
        "初めて会った日、彼女は私に赤い傘を貸してくれた。",
        "初対面で貸してもらった物を覚えてる？",
        "初次相遇那天，她借给了我一把红伞。",
    ),
    (
        "她不再参加钢琴比赛的原因",
        "指を痛めてから、ピアノのコンクールには出ていない。",
        "どうして演奏の腕を競わなくなった？",
        "手指受伤以后，她退出了钢琴比赛。",
    ),
    (
        "在便利店买了什么甜食？",
        "帰りにコンビニで苺のアイスを買った。",
        "コンビニで選んだ甘いものは何？",
        "放学后我在便利店买了草莓冰淇淋。",
    ),
    (
        "两个人因为什么和好了？",
        "彼が素直に謝ってくれたから、仲直りできたの。",
        "けんかが終わったきっかけは？",
        "他真诚地道了歉，我们才重归于好。",
    ),
    (
        "谁在医院帮我处理了伤口？",
        "病院で看護師さんが腕に包帯を巻いてくれた。",
        "けがの手当てをしてくれた人は？",
        "医院的护士替我包扎了手臂。",
    ),
    (
        "夏日祭那天为什么没看到烟花？",
        "夏祭りの花火は大雨で中止になった。",
        "お祭りの夜に花火が見られなかったのはなぜ？",
        "夏日祭的烟火表演因为暴雨取消了。",
    ),
    (
        "她听到告白后有什么反应？",
        "好きだと伝えると、彼女は頬を赤らめてうつむいた。",
        "思いを打ち明けたら彼女はどうした？",
        "听完我的告白，她红着脸低下了头。",
    ),
    (
        "车站道别时送了什么礼物？",
        "駅で別れる時に銀色の髪飾りを渡した。",
        "駅での別れ際に贈ったものは？",
        "在站台分别的时候，我送给她一枚银色发夹。",
    ),
    (
        "放学后约在哪里碰头？",
        "授業が終わったら図書室の入り口で待ってるね。",
        "授業のあとの待ち合わせ場所は？",
        "放学以后，我们在图书馆门口集合。",
    ),
    (
        "她放弃了去外地读书的打算吗？",
        "遠くの大学に行く夢はまだ諦めていないよ。",
        "遠方への進学を断念したの？",
        "她仍然坚持着去外地上大学的梦想。",
    ),
    (
        "小猫后来被谁收养了？",
        "あの子猫は隣のおばあさんが引き取ったよ。",
        "捨て猫は誰の家で暮らすことになった？",
        "那只流浪小猫被隔壁的奶奶带回了家。",
    ),
    (
        "她为什么站在天台上哭？",
        "屋上で泣いていたのは、親友の転校が決まったからだ。",
        "屋上で涙を流していた理由は？",
        "她在天台上哭，是因为最好的朋友要转学了。",
    ),
]


def evaluate_languages():
    """Compare the same 16 topics in both languages, using the actual retrieval path."""
    reports = {}
    with TemporaryDirectory() as folder:
        for lang, column in (("zh", 3), ("ja", 1)):
            book = {
                str(i): [["甲", case[column]], ["旁白", "翌日、未读秘密"]]
                for i, case in enumerate(PAIRS)
            }
            book["other"] = [["甲", "其他路线秘密"]]
            ranges = [(str(i), 1, 1) for i in range(len(PAIRS))]
            idx = StoryIndex(Path(folder) / (lang + ".sqlite3"))
            idx.build(book)
            if not idx.ready:
                raise RuntimeError("E5 未就绪")
            for source, qcol in (("zh", 0), ("ja", 2)):
                ranks = []
                leaks = 0
                for target, case in enumerate(PAIRS):
                    hits = search_path(idx, book, ranges, [], case[qcol])
                    leaks += sum(
                        h["scene"] == "other" or h["last"] != 1 or "秘密" in h["text"]
                        for h in hits
                    )
                    ranks.append(
                        next(
                            (
                                i
                                for i, h in enumerate(hits, 1)
                                if h["scene"] == str(target)
                            ),
                            0,
                        )
                    )
                reports[source + "-" + lang] = dict(
                    n=len(ranks),
                    top1=ranks.count(1),
                    top3=sum(0 < i <= 3 for i in ranks),
                    leaks=leaks,
                )
    return reports


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dense", action="store_true")
    dense = parser.parse_args().dense
    print("zh", evaluate(dense))
    print("ja", evaluate_japanese(dense))
    if dense:
        print("language_pairs", evaluate_languages())

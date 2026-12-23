"""Exercise incremental publication on temporary, synthetic bilingual dialogue."""

import argparse
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from .story_index import StoryIndex


def benchmark(count):
    with tempfile.TemporaryDirectory() as folder:
        index = StoryIndex(Path(folder) / "vectors.sqlite3")
        lines = [
            [
                "小林",
                f"第{i}天，在图书馆一起整理旧照片。"
                if i % 2
                else f"{i}日目、駅で手紙を待っている。",
            ]
            for i in range(count)
        ]
        book = {"chapter": lines}

        def run(label, force=False):
            index.build(book, force=force)
            if not index.ready:
                raise RuntimeError("请先完成 E5 与检索组件配置")
            stats = index.state
            print(
                json.dumps(
                    dict(
                        case=label,
                        **{
                            k: stats[k]
                            for k in (
                                "elapsed_ms",
                                "sentences",
                                "passages",
                                "stable",
                                "writes",
                                "cache_bytes",
                                "hit_rate",
                            )
                        },
                    ),
                    ensure_ascii=False,
                )
            )

        def rows():
            with closing(sqlite3.connect(index.path)) as db:
                return db.execute(
                    "SELECT id,first,last,offset,parent,body FROM rag_units ORDER BY id"
                ).fetchall()

        run("首次")
        run("重扫")
        lines.append(["小林", "我们明天再去一趟吧。"])
        run("追加")
        lines[count // 2] = ["绫", "今度は海に行きたい。"]
        run("改写")
        lines.pop(count // 4)
        run("删除")
        lines.append(lines[0])
        run("重复")
        actual = rows()
        run("强制重建", True)
        if rows() != actual:
            raise AssertionError("增量和重建分块不一致")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--lines", type=int, default=120)
    args = parser.parse_args()
    if args.lines < 24:
        parser.error("至少 24 句")
    benchmark(args.lines)

"""Resolve identities only over the selected, already-read route prefix."""

import unicodedata
from .profiles import EXCLUDED


def normalized(name):
    return " ".join(unicodedata.normalize("NFKC", name).split())


class Perspective:
    def __init__(self, book, key, n, route=None, *, ranges=None):
        route = {} if route is None else route
        if not isinstance(route, dict):
            raise ValueError("路线格式无效。")
        scenes = route.get("scenes", [])
        aliases = route.get("aliases", {})
        if (
            not isinstance(scenes, list)
            or not all(isinstance(s, str) and s in book for s in scenes)
            or len(set(scenes)) != len(scenes)
            or not isinstance(aliases, dict)
        ):
            raise ValueError("请检查路线，场景必须存在且不能重复。")
        if scenes and key not in scenes:
            raise ValueError("当前场景不在所选路线，请切换路线或使用单场景。")
        prefix = scenes[: scenes.index(key)] if scenes else []
        limits = route.get("limits", {})
        if not isinstance(limits, dict) or any(
            s not in scenes or type(i) is not int or i < 1 for s, i in limits.items()
        ):
            raise ValueError("路线行号无效。")
        self.path = [
            (s, min(limits.get(s, len(book[s])), len(book[s]))) for s in prefix
        ] + [(key, n)]
        self.ranges = ranges or [(s, 1, end) for s, end in self.path]
        self.path = [(s, end) for s, _, end in self.ranges]
        links = {}
        for alias, main in aliases.items():
            if not all(
                isinstance(x, str) and normalized(x) not in EXCLUDED and len(x) <= 100
                for x in (alias, main)
            ):
                raise ValueError("别名和本名须为具名人物。")
            alias, main = normalized(alias), normalized(main)
            if alias == main:
                continue
            if alias in links and links[alias] != main:
                raise ValueError("同一别名不能指向不同人物。")
            links[alias] = main
        if set(links) & set(links.values()):
            raise ValueError("请把所有别名直接指向同一个本名，避免链式或循环映射。")
        seen = {}
        for scene, start, end in self.ranges:
            for w, _ in book[scene][start - 1 : end]:
                label = normalized(w)
                if label not in EXCLUDED:
                    seen.setdefault(label, w)
        # Never reveal a configured true name before it appears.
        self.names = {}
        labels = {}
        for label, raw in seen.items():
            main = links.get(label, label)
            self.names[label] = labels.setdefault(main, seen.get(main, raw))
        self.cast = list(
            dict.fromkeys(
                self.canonical(w)
                for scene, start, end in reversed(self.ranges)
                for w, _ in reversed(book[scene][start - 1 : end])
                if normalized(w) not in EXCLUDED
            )
        )

    def canonical(self, name):
        return self.names.get(normalized(name), name)


def confirmed_route(book, key, n, route, *, final=False):
    """Only accept the chosen prefix, with the exact cutoffs the player supplied."""
    from .continuation import DEMO

    view = Perspective(book, key, n, route)
    if route:
        scenes = route.get("scenes", [])
        limits = route.get("limits", {})
        if (
            DEMO in scenes
            or any(limit > len(book[s]) for s, limit in limits.items())
            or n > limits.get(key, len(book[key]))
            or (
                final
                and (
                    not scenes
                    or scenes[-1] != key
                    or n != limits.get(key, len(book[key]))
                )
            )
        ):
            raise ValueError("路线或截止行已变化，请核对所选进度。")
    return view

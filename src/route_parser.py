"""Static scene graph suggestions. Never execute script expressions or mark lines read."""

import re
import posixpath
from collections import defaultdict


def split_menus(text):
    """Expand simple inline menu bodies into local nodes before counting dialogue."""
    from .game_sources import parse

    lines = text.expandtabs(4).splitlines()

    def indent(s):
        return len(s) - len(s.lstrip())

    i = 0
    while i < len(lines):
        row = lines[i]
        i += 1
        yield row
        if row.strip() != "menu:":
            continue
        end = i
        choices = []
        nested = False
        while end < len(lines):
            line = lines[end]
            if line.strip() and not line.lstrip().startswith("#"):
                if indent(line) <= indent(row):
                    break
                if line.strip() == "menu:":
                    nested = True
                if re.fullmatch(r"""["'].+["']\s*:""", line.strip()):
                    choices.append(end)
            end += 1
        if (
            not choices
            or nested
            or any(indent(lines[c]) != indent(lines[choices[0]]) for c in choices)
        ):
            continue
        bounds = [*choices, end]
        bodies = [lines[a + 1 : b] for a, b in zip(bounds, bounds[1:])]
        if not all(any(list(parse(line, ".rpy")) for line in body) for body in bodies):
            continue
        if any(" if " in line and line.strip().endswith(":") for line in lines[i:end]):
            continue
        yield from lines[i : choices[0]]
        prefix = f"__gwl_local_menu_{i}_"
        for k, c in enumerate(choices):
            yield lines[c]
            yield "jump " + prefix + str(k)
        for k, body in enumerate(bodies):
            yield "label " + prefix + str(k) + ":"
            yield from body
            if not any(s.strip().startswith(("jump ", "return")) for s in body):
                if end == len(lines):
                    yield "return"
                elif lines[end].strip().startswith("label "):
                    yield "jump " + lines[end].strip().split()[1].rstrip(":")
                else:
                    yield "jump " + prefix + "merge"
        if end < len(lines) and not lines[end].strip().startswith("label "):
            yield "label " + prefix + "merge:"
        i = end


def sections(text, ext, count):
    from .game_sources import parse

    parts = []
    offset = 0
    option = ""

    def begin(label):
        return dict(label=label, first=offset + 1, links=[], stop=False, review=False)

    current = begin("")
    for raw in split_menus(text) if ext == ".rpy" else text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";", "//")):
            continue
        label = re.match(
            r"label\s+([\w.]+)\s*(?:\([^)]*\))?\s*:"
            if ext == ".rpy"
            else r"\*([^|\s]+)",
            line,
        )
        if label:
            if offset >= current["first"]:
                parts.append(dict(current, last=offset))
                current = begin(label[1])
            else:
                if current["label"] or current["links"]:
                    current["review"] = True
                current["label"] = label[1]
            option = ""
            continue
        if ext == ".rpy":
            choice = re.match(r"""["'](.+?)["']\s*(?:if .+)?\s*:\s*(?:#.*)?$""", line)
            if choice:
                option = choice[1]
                if " if " in line:
                    current["review"] = True
                if current.get("choice_line", offset) != offset:
                    current["review"] = True
                current["choice_line"] = offset
                continue
            jump = re.fullmatch(r"jump\s+([\w.]+)\s*(?:#.*)?", line)
            if jump and jump[1] != "expression":
                current["links"].append(("", jump[1], option or jump[1]))
                option = ""
                continue
            if line.startswith(("if ", "elif ", "else:", "call ", "jump ", "python:")):
                current["review"] = True
            if line.startswith("return"):
                current["stop"] = True
        else:
            for tag in re.finditer(
                r"(?:@|\[)(jump|link|glink|button)\b([^\]]*)", line, re.I
            ):
                attrs = dict(re.findall(r"""(\w+)\s*=\s*["']?([^\s"'\]]+)""", tag[2]))
                target = attrs.get("target", "").lstrip("*")
                file = attrs.get("storage", "")
                if target or file:
                    current["links"].append(
                        (file, target, attrs.get("text") or target or file)
                    )
                else:
                    current["review"] = True
                if "cond" in attrs:
                    current["review"] = True
        for _, body in parse(raw, ext):
            if len(body) <= 2000:
                if current["links"] or current["stop"]:
                    current["review"] = True
                offset += 1
    if offset >= current["first"]:
        parts.append(dict(current, last=offset))
    if offset != count:
        return [dict(first=1, last=count, label="", links=[], stop=True, review=True)]
    return parts


def draft(routes, book, scene, line):
    from .worldlines import validate

    if not isinstance(scene, str) or scene not in routes or type(line) is not int:
        raise ValueError("请选择已扫描的 KS 或 RPY 场景")
    index = defaultdict(list)
    parts = {}
    for file, items in routes.items():
        for i, item in enumerate(items):
            parts[file, i] = item
            if item["label"]:
                index[item["label"]].append((file, i))
    start = next(
        (
            (scene, i)
            for i, p in enumerate(routes[scene])
            if p["first"] <= line <= p["last"]
        ),
        None,
    )
    if start is None:
        raise ValueError("起点超出剧本范围")
    ids = {start: "1"}
    queue = [start]
    nodes = {}
    warnings = []
    for file, i in queue:
        key = ids[file, i]
        p = parts[file, i]
        node = nodes[key] = dict(
            scene=file, first=p["first"], last=p["last"], next=[], facts=[]
        )
        if p["review"]:
            warnings.append(f"节点 {key} 含条件、空标签或段内分支，请手动拆分并核对")
        edges = []
        for storage, label, title in p["links"]:
            if file.lower().endswith(".rpy"):
                targets = [
                    t
                    for t in index[label]
                    if t[0].lower().endswith(".rpy")
                    and (not label.startswith("__gwl_local_menu_") or t[0] == file)
                ]
            else:
                dest = (
                    posixpath.normpath(
                        posixpath.join(
                            posixpath.dirname(file), storage.replace("\\", "/")
                        )
                    )
                    if storage
                    else file
                )
                targets = (
                    [t for t in index[label] if t[0] == dest] if label else [(dest, 0)]
                )
            if len(targets) != 1 or targets[0] not in parts:
                warnings.append(f"节点 {key} 无法唯一定位 {title[:80]}")
                continue
            edges.append((targets[0], title))
        if (
            not p["links"]
            and not p["stop"]
            and not p["review"]
            and (file, i + 1) in parts
        ):
            edges.append(((file, i + 1), "继续"))
        for target, title in edges:
            if target not in ids:
                ids[target] = str(len(ids) + 1)
                queue.append(target)
            if len(ids) > 1000 or len(edges) > 300:
                raise ValueError("剧情图过大，请选择更小的起始段")
            node["next"].append(
                dict(
                    id=f"e{key}_{len(node['next'])}",
                    to=ids[target],
                    label=title.strip()[:160] or "继续",
                )
            )
    graph = dict(start="1", nodes=nodes)
    validate(graph, book)
    for node in nodes.values():
        node.pop("digest", None)
    return dict(
        graph=graph,
        warnings=warnings[:30],
        endpoints=[k for k, v in nodes.items() if not v["next"]],
    )

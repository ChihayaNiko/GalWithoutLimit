"""Offline lexical analysis. Game vocabulary never mutates a shared tokenizer."""

import re
import threading
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from .profiles import EXCLUDED

KANA = re.compile(r"[ぁ-ヿｦ-ﾟ]")
RUN = re.compile(r"[㐀-鿿々ぁ-ヿ]+|[a-z0-9_]+")
QUOTED = re.compile(r"[「『《【“]([\wー・]{2,24})[」』》】”]")
# Conservative script cues for unquoted names. Never infer an identity from prose.
NAMED = re.compile(
    r"(?:^|[,、。!?\s])(?:明天|今天|昨天)?(?:参加|前往|来到|去|在|到|加入|向|从)?"
    r"([㐀-鿿々ァ-ヿ]{1,6}?(?:校舍|校舎|天台|学园|学園|神社|车站|公园|公園|部室|祭|社团|研究会|図書館|图书馆))"
    r"(?=$|[,。!?、\s的了でにへをとの])"
)
_thread = threading.local()


def named_terms(text):
    text = normalize(text)
    yield from QUOTED.findall(text)
    yield from NAMED.findall(text)


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


@lru_cache(maxsize=1)
def chinese():
    try:
        import jieba

        tokenizer = jieba.Tokenizer()
        tokenizer.initialize()
        return tokenizer
    except (ImportError, OSError, ValueError, RuntimeError):
        return None


@lru_cache(maxsize=1)
def japanese():
    try:
        from sudachipy import Dictionary, SplitMode

        return Dictionary(dict="small"), (SplitMode.C, SplitMode.A)
    except (ImportError, OSError, ValueError, RuntimeError):
        return None


def _morphology(text):
    if KANA.search(text):
        config = japanese()
        if config:
            dictionary, modes = config
            thread = _thread
            if not hasattr(thread, "tokenizer"):
                thread.tokenizer = dictionary.tokenizer()
            for mode in modes:
                for m in thread.tokenizer.tokenize(text, mode):
                    for form in (m.surface(), m.dictionary_form(), m.normalized_form()):
                        yield normalize(form)
    elif not text.isascii():
        tokenizer = chinese()
        if tokenizer:
            yield from tokenizer.cut_for_search(text)


@lru_cache(maxsize=4096)
def _analyze(run):
    # Keep character bigrams for unknown names and installations without dictionaries.
    if run.isascii() or len(run) == 1:
        return (run,)
    words = {run[i : i + 2] for i in range(len(run) - 1)}
    if KANA.search(run) and len(run) <= 32:
        words.add(run)
    try:
        words.update(_morphology(run))
    except (ValueError, RuntimeError, OSError, OverflowError):
        pass
    return tuple(sorted(words))


def terms(text):
    for match in RUN.finditer(normalize(text)):
        word = match[0]
        for start in range(0, len(word), 1024):
            yield from _analyze(word[start : start + 1024])


@dataclass(frozen=True)
class Lexicon:
    words: frozenset[str]
    aliases: tuple[tuple[str, str], ...]

    @classmethod
    def visible(cls, book, ranges, view=None, rows=(), cache=None):
        people = set()
        names = set()
        for scene, first, last in ranges:
            lines = book[scene][first - 1 : last]
            key = None
            entry = None
            if cache is not None and len(lines) >= 48:
                from .story_pages import signature

                key = signature(lines)
                with cache.cache_lock:
                    entry = cache.lexicon_cache.get(key)
                    if entry:
                        cache.lexicon_cache.move_to_end(key)
            if not entry:
                speakers = set()
                terms_here = set()
                for speaker, text in lines:
                    if speaker not in EXCLUDED:
                        speakers.add(normalize(speaker).strip())
                    terms_here.update(named_terms(text))
                entry = (speakers, terms_here)
                if key:
                    with cache.cache_lock:
                        cache.lexicon_cache[key] = entry
                        if len(cache.lexicon_cache) > 64:
                            cache.lexicon_cache.popitem(last=False)
            people.update(entry[0])
            names.update(entry[1])
        for r in rows:
            if r["kind"] in (
                "事件",
                "变化",
                "约定",
                "关系",
                "事实",
                "档案",
            ) and in_scope(r, ranges):
                names.update(named_terms(r["text"]))
        aliases = []
        if view:
            for raw, main in getattr(view, "names", {}).items():
                a, b = normalize(raw), normalize(main)
                if a in people and b in people and a != b:
                    aliases.append((a, b))
        return cls(frozenset(people | names), tuple(sorted(aliases)))

    def expand(self, text):
        text = normalize(text)
        matched = {w for w in self.words if w and w in text}
        roots = {b for a, b in self.aliases if a in matched}
        return (
            matched | roots | {a for a, b in self.aliases if b in matched or b in roots}
        )


def in_scope(row, ranges):
    refs = [row["line"], *row.get("lines", ())]
    return any(
        row["scene"] == scene and all(first <= n <= last for n in refs)
        for scene, first, last in ranges
    )


def reset_tokenizers():
    global _thread
    _thread = threading.local()
    chinese.cache_clear()
    japanese.cache_clear()
    _analyze.cache_clear()


def check_tokenizers():
    if not chinese() or not japanese():
        raise RuntimeError("中日分词组件缺失，请重新运行完整配置")
    if "图书馆" not in set(terms("走进图书馆")) or "買う" not in set(
        terms("本を買った")
    ):
        raise RuntimeError("中日分词自检失败")

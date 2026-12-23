"""Rebuild the offline evaluation corpora from pinned upstream files."""

import argparse
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile
from urllib.request import urlopen

OUT = Path(__file__).resolve().parents[1] / "test/eval_data/open"
RAW = "https://raw.githubusercontent.com/"
SOURCES = {
    "zh.json": (
        RAW
        + "google-deepmind/xquad/7d30520c717524000f0d9d2f9c10a069acd9d285/xquad.zh.json",
        "691d0b3359bc6b8faa8de931dfdfe21d50a65861ae348e32a0d1a0190b0c8835",
        "CC-BY-SA-4.0",
    ),
    "ja.json": (
        RAW
        + "yahoojapan/JGLUE/6f071c09316baae89c3d083a90985b4b1cb9968c/datasets/jsquad-v1.3/valid-v1.3.json",
        "fb0a57a35281ff03bbe7f0e878cff5b577985fbe6fcb242e7e8ddb63d1c0ab11",
        "CC-BY-SA-4.0",
    ),
    "zh.zip": (
        RAW
        + "thu-coai/CrossWOZ/df82c9fdff91b9b130f2d6b89110d3870ba6260e/data/crosswoz/test.json.zip",
        "e57703894995211bba8638f130dc7df81e8992b71f3c05c10022ad23d6ca5310",
        "Apache-2.0",
    ),
    "ja.zip": (
        RAW
        + "nu-dialogue/jmultiwoz/a78dd334b907e12318b76bb23d0a9ed1498b8d15/dataset/JMultiWOZ_1.0.zip",
        "283dea36f5abeea8f016fea2bd4df4dfba67a40f89c4600e47ed701c57ea2bc2",
        "CC-BY-SA-4.0",
    ),
}
ASP = "37aa41c3bf929b09adaebbefb763d8c6770ff2bf"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def paragraphs(path):
    for article in json.loads(path.read_text("utf8"))["data"]:
        for p in article["paragraphs"]:
            text = p["context"]
            questions = []
            for q in p["qas"]:
                answers = sorted(
                    {
                        (a["answer_start"], a["text"])
                        for a in q["answers"]
                        if a["text"] and text.startswith(a["text"], a["answer_start"])
                    }
                )
                if not answers:
                    raise ValueError(q["id"])
                questions.append(dict(id=q["id"], query=q["question"], answers=answers))
            yield dict(
                id=questions[0]["id"], title=article["title"], text=text, qas=questions
            )


def conversations(path, ja):
    with ZipFile(path) as z:
        if ja:
            test = json.load(z.open("JMultiWOZ_1.0/split_list.json"))["test"]
            raw = json.load(z.open("JMultiWOZ_1.0/dialogues.json"))
            rows = {k: raw[k] for k in test}
        else:
            rows = json.load(z.open("test.json"))
        for key, d in sorted(rows.items()):
            lines = []
            for t in d["turns" if ja else "messages"]:
                role = t["speaker"] if ja else t["role"]
                user = role in ("USER", "usr")
                if user != (len(lines) % 2 == 0):
                    break
                s = t["utterance" if ja else "content"].strip()
                # Keep text only. Omit IDs of participants, structured addresses and booking metadata.
                s = re.sub(
                    r"[０-９0-9][０-９0-9 ()（）+ー－-]{5,}[０-９0-9]|[\w.+-]+@[\w.-]+",
                    "[連絡先]" if ja else "[联系方式]",
                    s,
                )
                if not s:
                    break
                lines.append(s)
            if len(lines) >= 6:
                yield dict(id=key, lines=lines)


def storybooks(path, lang):
    with ZipFile(path) as z:
        if z.comment.decode() != ASP:
            raise ValueError("Unexpected Global ASP revision")
        for name in sorted(z.namelist()):
            parts = name.split("/", 1)
            if len(parts) != 2 or not re.match(lang + r"/\d{4}_.*\.md$", parts[1]):
                continue
            body = z.read(name).decode().replace("\r", "")
            items = [p.strip() for p in re.split(r"(?m)^## *$", body)]
            if items[-1].splitlines()[0] != "* License: [CC-BY]":
                continue
            yield dict(
                id=parts[1].split("/")[1][:4],
                source=parts[1],
                title=items[0].lstrip("# "),
                lines=[s for s in items[1:-1] if s],
                credits=items[-1],
            )


def build(folder, download=False):
    files = {}
    sources = {}
    for name, (url, h, license) in SOURCES.items():
        path = folder / name
        if download and not path.exists():
            with urlopen(url, timeout=180) as stream:
                body = stream.read()
            if sha(body) != h:
                raise ValueError(name)
            path.write_bytes(body)
        if sha(path.read_bytes()) != h:
            raise ValueError(name)
        sources[name] = dict(url=url, sha256=h, license=license)
    url = f"https://codeload.github.com/global-asp/global-asp/zip/{ASP}"
    path = folder / "aszip"
    if download and not path.exists():
        with urlopen(url, timeout=180) as stream:
            path.write_bytes(stream.read())
    sources["aszip"] = dict(url=url, commit=ASP, license="CC-BY-3.0 (selected texts)")
    for lang in ("zh", "ja"):
        for prefix, rows in [
            ("qa", paragraphs(folder / (lang + ".json"))),
            ("dialog", conversations(folder / (lang + ".zip"), lang == "ja")),
            ("asp", storybooks(path, lang)),
        ]:
            data = list(rows)
            name = f"{prefix}-{lang}.jsonl"
            if not data or len({r["id"] for r in data}) != len(data):
                raise ValueError(name)
            payload = "".join(
                json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n"
                for r in data
            ).encode()
            files[name] = dict(rows=len(data), sha256=sha(payload))
            (OUT / name).write_bytes(payload)
    (OUT / "manifest.json").write_text(
        json.dumps(dict(version=1, sources=sources, files=files), indent=2) + "\n",
        "utf8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("runs/eval-downloads"))
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    args.cache.mkdir(exist_ok=True, parents=True)
    build(args.cache, args.download)

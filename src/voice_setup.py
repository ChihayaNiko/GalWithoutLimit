"""Explicit model installation. The player never downloads weights."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tarfile
from urllib.request import urlopen, Request
from time import sleep
from http.client import HTTPException

ROOT = Path(
    os.environ.get("GWL_VOICE_DIR")
    or Path(__file__).resolve().parents[1] / "runs/voice-models"
).resolve()
SENSE = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09"
REPOS = {
    "ecapa": "speechbrain/spkrec-ecapa-voxceleb",
    "qwen": "Qwen/Qwen3-TTS-12Hz-0.6B-Base",
}


def download(url, dest, sha, progress=None):
    for attempt in range(4):
        try:
            return transfer(url, dest, sha, progress)
        except (OSError, HTTPException, ValueError):
            if attempt == 3:
                raise
            sleep(2**attempt)


def transfer(url, dest, sha, progress=None):
    if progress:
        progress(dest.name, 0, 0)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        with dest.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() == sha:
                return
    print("下载", dest.name, flush=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    offset = tmp.stat().st_size if tmp.exists() else 0
    req = Request(url, headers={"Range": f"bytes={offset}-"} if offset else {})
    with urlopen(req, timeout=60) as res:
        with tmp.open("ab" if res.status == 206 else "wb") as out:
            total = (
                int(res.headers.get("Content-Length", 0)) + out.tell()
                if progress
                else 0
            )
            while chunk := res.read(128 * 1024):
                out.write(chunk)
                if progress:
                    progress(dest.name, out.tell(), total)
    with tmp.open("rb") as f:
        actual = hashlib.file_digest(f, "sha256").hexdigest()
    if actual != sha:
        tmp.unlink()
        raise ValueError(f"{dest.name} 校验失败")
    tmp.replace(dest)


def install(name, progress=None):
    if name == "sense":
        archive = ROOT / "sense.tar.bz2"
        download(
            f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{SENSE}.tar.bz2",
            archive,
            "7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63",
            progress,
        )
        target = ROOT / name
        target.mkdir(exist_ok=True)
        with tarfile.open(archive) as tar:
            for filename in ("model.int8.onnx", "tokens.txt"):
                member = tar.getmember(f"{SENSE}/{filename}")
                if not member.isfile():
                    raise ValueError(filename)
                with (
                    tar.extractfile(member) as src,
                    (target / filename).open("wb") as out,
                ):
                    shutil.copyfileobj(src, out)
        return
    repo = REPOS[name]
    weights = json.loads(Path(__file__).with_name("voice_weights.json").read_text())
    for path, sha in weights[name].items():
        download(
            f"https://modelscope.cn/models/{repo}/resolve/master/{path}",
            ROOT / name / path,
            sha,
            progress,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument(
        "--sample", type=Path, help="用获授权的中日文参考录音执行完整自检"
    )
    parser.add_argument("--only", choices=[*REPOS, "sense"])
    args = parser.parse_args()
    if args.check or args.sample:
        from .voice_models import Models

        models = Models(ROOT)
        print("四个本地模型已加载")
        if args.sample:
            raw = args.sample.read_bytes()
            profile = models.analyze(raw)
            if not profile:
                raise SystemExit("未识别到合格的参考语音")
            lang = profile["language"]
            text = {
                "zh": "今天的天气很好，我们一起出去走走吧。",
                "ja": "今日はいい天気ですね。一緒に散歩に行きましょう。",
            }[lang]
            audio = models.synthesize(raw, profile, text, lang, "check")
            report = models.verify(audio, profile, text, lang)
            if not report:
                raise SystemExit("合成结果未通过台词或声纹校验")
            print(lang, report)
    else:
        for name in [args.only] if args.only else [*REPOS, "sense"]:
            install(name)

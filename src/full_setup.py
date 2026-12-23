"""Fixed, local installation plan. No URLs, paths or commands come from the browser."""

import importlib
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from . import model_center as center

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / "runs" / ("full-v1-" + sys.implementation.cache_tag)
MODELS = {
    "e5": 135_137_323,
    "llm": 6577841376,
    "siglip": 1_540_000_000,
    "vl": 4_270_000_000,
    **center.visual_models.LIGHT,
    "sense": 240_000_000,
    "ecapa": 90_000_000,
    "qwen": 2_200_000_000,
}
CHECKS = ("e5", "llm", "siglip", "vl", "turbo", "pix2pix", "voice")
WHEELS = {
    ("Darwin", "arm64"): (
        "-metal",
        "macosx_11_0_arm64",
        "268bc30ee8eac4f8256b2702654436d968807529225d8c64f55e63a96208e62b",
    ),
    ("Windows", "amd64"): (
        "",
        "win_amd64",
        "8c6a06b7128cd9dff06e9c3d918e6a7a7f95b39554a1bec12e84537df9a4bdf4",
    ),
    ("Linux", "x86_64"): (
        "",
        "manylinux2014_x86_64.manylinux_2_17_x86_64",
        "9a27213ff2b65614f3a25d87cf1721829588ed475650e84ded16a8dedb033426",
    ),
    ("Linux", "aarch64"): (
        "",
        "manylinux2014_aarch64.manylinux_2_17_aarch64",
        "ba02704e16b02e2f6f85b0c9b01f6efcb86b8427385f825788493d949a80778a",
    ),
}


class SetupError(Exception):
    pass


def python():
    return ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def packages():
    return (
        ENV
        / (
            "Lib"
            if os.name == "nt"
            else f"lib/python{sys.version_info.major}.{sys.version_info.minor}"
        )
        / "site-packages"
    )


def wheel():
    return WHEELS.get((platform.system(), platform.machine().lower()))


def activate():
    if (
        not (ENV / "ready").is_file()
        or not (ENV / "deps").is_file()
        or not packages().is_dir()
        or not python().is_file()
    ):
        return False
    path = str(packages())
    if path not in sys.path:
        index = next(
            (
                i
                for i, p in enumerate(sys.path)
                if p.endswith(("site-packages", "dist-packages"))
            ),
            len(sys.path),
        )
        sys.path.insert(index, path)
        importlib.invalidate_caches()
    center.local_qwen.MANAGED = True
    return True


def has_lexical():
    return all(
        (packages() / path).is_file()
        for path in (
            "jieba/dict.txt",
            "sudachipy/__init__.py",
            "sudachidict_small/resources/system.dic",
        )
    )


def plan():
    remaining = 0
    for key, total in MODELS.items():
        paths = center.files(key)
        have = sum(center.size(p) for p in paths)
        if key == "sense":
            if all(center.size(p) for p in paths) and center.size(
                center.ROOT / "sense.tar.bz2"
            ):
                continue
            have = center.size(center.ROOT / "sense.tar.bz2.part")
        else:
            have += sum(center.size(p.with_suffix(p.suffix + ".part")) for p in paths)
        remaining += max(0, total - have)
    installed = python().is_file() and (ENV / "deps").is_file()
    lexical_missing = not has_lexical()
    extra = 0 if installed else (14 if sys.platform.startswith("linux") else 7) * 10**9
    return dict(
        total=sum(MODELS.values()),
        remaining=remaining,
        required=remaining
        + extra
        + 2_000_000_000
        + (190_000_000 if lexical_missing else 0),
        free=shutil.disk_usage(ROOT).free,
        lexical_missing=lexical_missing,
        ready=installed
        and not lexical_missing
        and (ENV / "ready").is_file()
        and all(center.size(p) for k in MODELS for p in center.files(k)),
        supported=bool(wheel()) and sys.version_info[:2] in ((3, 11), (3, 12)),
        deps=not installed or lexical_missing,
    )


def stop():
    if center.cancel.is_set():
        raise center.Cancelled


def command(args, timeout):
    stop()
    # Failures are described by stage, never relay package logs, credentials or local paths.
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("DEEPSEEK_API_KEY", "PYTHONPATH", "PYTHONHOME")
    }
    env.update(PYTHONNOUSERSITE="1", HF_HUB_OFFLINE="1")
    subprocess.run(
        [str(a) for a in args],
        cwd=ROOT,
        env=env,
        check=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    stop()


def prepare():
    if not python().is_file():
        command([sys.executable, "-I", "-m", "venv", ENV], 180)
    if (ENV / "deps").is_file():
        if not has_lexical():
            command(
                [
                    python(),
                    "-I",
                    "-m",
                    "pip",
                    "--isolated",
                    "install",
                    "--disable-pip-version-check",
                    "--force-reinstall",
                    "-r",
                    ROOT / "requirements-rag.txt",
                ],
                900,
            )
        try:
            command([python(), "-I", "-m", "pip", "check"], 120)
            return
        except subprocess.CalledProcessError:
            (ENV / "deps").unlink(missing_ok=True)
    tag, platform_tag, sha = wheel()
    filename = f"llama_cpp_python-0.3.38-py3-none-{platform_tag}.whl"
    target = ENV / filename
    center.voice_setup.download(
        f"https://github.com/abetlen/llama-cpp-python/releases/download/v0.3.38{tag}/{filename}",
        target,
        sha,
        center.progress,
    )
    with center.LOCK:
        center.job.update(filename="", message="安装运行组件，首次准备可能需要几分钟")
    command(
        [
            python(),
            "-I",
            "-m",
            "pip",
            "--isolated",
            "install",
            "--disable-pip-version-check",
            "--prefer-binary",
            "-r",
            ROOT / "requirements-full.txt",
            target,
        ],
        5400,
    )
    command([python(), "-I", "-m", "pip", "check"], 120)
    (ENV / "deps").touch()


def check(name):
    # Each process exits before the next loads, so model RAM does not accumulate.
    command([python(), "-m", "src.full_setup", name], 900)


def run():
    info = plan()
    if info["free"] < info["required"]:
        raise SetupError("磁盘空间不足，请清理空间后重试。")
    steps = [("准备独立运行环境", prepare)]
    for name in MODELS:
        steps.append(
            (
                "下载并校验 " + center.NAMES[name],
                lambda n=name: center.work("model-install", n),
            )
        )
    for name in CHECKS:
        steps.append(
            ("自检 " + center.NAMES.get(name, "中日配音"), lambda n=name: check(n))
        )
    for index, (label, task) in enumerate(steps, 1):
        stop()
        with center.LOCK:
            center.job.update(
                message=label,
                step=index,
                steps=len(steps),
                filename="",
                done=0,
                total=0,
            )
        try:
            task()
        except center.Cancelled:
            raise
        except Exception as exc:
            if index == 1:
                hint = "请检查网络和剩余空间，再点重试。"
            elif index <= len(MODELS) + 1:
                hint = "请检查网络和磁盘空间，重试会复用已下载文件。"
            else:
                hint = "请关闭占用内存的程序后重试。"
                (ENV / "deps").unlink(missing_ok=True)
            raise SetupError(label + "未完成。" + hint) from exc
    stop()
    ENV.mkdir(parents=True, exist_ok=True)
    (ENV / "ready").touch()
    if not activate():
        (ENV / "ready").unlink(missing_ok=True)
        raise SetupError("运行环境没有正确启用，请继续配置。")
    from .story_text import reset_tokenizers

    reset_tokenizers()
    # Retry indexing games which were opened before the models were available.
    from .game_library import catalog

    with catalog.lock:
        games = list(catalog.games.values())
    for game in games:
        if not game.stopped and game.sync_allowed:
            game.pending.set()
            game.knowledge.wake.set()
    from .story_index import index

    if index.available or (ROOT / "runs/senren.json").is_file():
        from .reading import library

        index.start(library)
    return "本地功能已配置并通过自检。"


if __name__ == "__main__":
    name = sys.argv[1]
    if name not in CHECKS:
        raise SystemExit(2)
    center.local_qwen.MANAGED = True
    center.work("model-check", name)

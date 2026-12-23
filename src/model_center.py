"""Fixed local model inventory and serialized background operations."""

import gc
import os
import platform
import shutil
import sys
import threading
from importlib.util import find_spec
from pathlib import Path
from . import local_qwen, voice_setup, visual_models
from .story_index import RUN

ROOT = voice_setup.ROOT
TEXT = {
    "e5": [
        (
            "Xenova/multilingual-e5-small/resolve/main/onnx/model_int8.onnx",
            "e5/model_int8.onnx",
            "4d24e2bc01a447951524466ef533e52944bf48509e6552810bcee1a2711cb02c",
        ),
        (
            "Xenova/multilingual-e5-small/resolve/main/tokenizer.json",
            "e5/tokenizer.json",
            "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
        ),
    ],
    "llm": [
        (
            "unsloth/Qwen3.5-9B-GGUF/resolve/main/" + local_qwen.WEIGHTS.name,
            local_qwen.WEIGHTS.name,
            "dc2a39aef291f91a9116ad214058da0d86eb648743a124bd8c333787c4b9c91c",
        )
    ],
}
LOCK = threading.Lock()
job = {}
cancel = threading.Event()


class Cancelled(Exception):
    pass


def progress(filename, done, total):
    if cancel.is_set():
        raise Cancelled
    with LOCK:
        job.update(filename=filename, done=done, total=total)


def hardware():
    info = [
        platform.system(),
        platform.machine(),
        f"Python {platform.python_version()}",
        f"{os.cpu_count()} 线程",
    ]
    try:
        if os.name == "nt":
            import ctypes

            status = (ctypes.c_ulonglong * 8)()
            status[0] = 64
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                info.append(f"{status[1] / 2**30:.1f} GB 内存")
        else:
            info.append(
                f"{os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE') / 2**30:.1f} GB 内存"
            )
    except (ValueError, OSError, AttributeError):
        pass
    torch = sys.modules.get("torch")
    if torch and hasattr(torch, "cuda") and torch.cuda.is_initialized():
        gpu = torch.cuda.get_device_properties(0)
        info.append(f"{gpu.name} · {gpu.total_memory / 2**30:.1f} GB 显存")
    return " · ".join(info)


NAMES = {
    "turbo": "SD-Turbo · 默认背景生成（2.58 GB）",
    "pix2pix": "InstructPix2Pix · 默认图片编辑（2.74 GB）",
    "zimage": "Z-Image Turbo · 选装背景生成（32.85 GB）",
    "edit": "Qwen-Image-Edit 2509 · 选装图片编辑（57.72 GB）",
    "siglip": "SigLIP 2 Base · 图片检索",
    "vl": "Qwen3-VL 2B · 图片理解",
    "cloud": "DeepSeek · 剧情生成",
    "llm": "Qwen3.5 9B · 资料分析",
    "e5": "Multilingual E5 Small INT8 · 中日分词与剧情检索",
    "vad": "Silero VAD · 人声检测",
    "sense": "SenseVoice INT8 · 转写",
    "ecapa": "ECAPA · 声纹",
    "qwen": "Qwen3-TTS 0.6B · 配音",
}
DEPS = {
    **{
        k: [
            "torch",
            "torchvision",
            "transformers",
            "diffusers",
            "accelerate",
            "sentencepiece",
        ]
        for k in visual_models.RENDER
    },
    "siglip": ["torch", "torchvision", "transformers", "sentencepiece"],
    "vl": ["torch", "torchvision", "transformers"],
    "llm": ["llama_cpp"],
    "e5": [
        "onnxruntime",
        "sqlite_vec",
        "tokenizers",
        "jieba",
        "sudachipy",
        "sudachidict_small",
    ],
    "vad": ["silero_vad", "onnxruntime", "torch"],
    "sense": ["sherpa_onnx"],
    "ecapa": ["speechbrain", "torchaudio"],
    "qwen": ["qwen_tts", "torch", "soundfile", "scipy", "numpy"],
}


def files(name):
    if name in visual_models.REPOS:
        return [visual_models.ROOT / name / f for f in visual_models.FILES[name]]
    if name in TEXT:
        return [RUN / rel for _, rel, _ in TEXT[name]]
    if name == "sense":
        return [ROOT / "sense/model.int8.onnx", ROOT / "sense/tokens.txt"]
    if name in voice_setup.REPOS:
        import json

        return [
            ROOT / name / f
            for f in json.loads(
                Path(voice_setup.__file__).with_name("voice_weights.json").read_text()
            )[name]
        ]
    return []


def size(p):
    try:
        return p.stat().st_size
    except OSError:
        return 0


def inventory(api_key):
    from . import voice, story_index, full_setup

    models = []
    for name, label in NAMES.items():
        paths = files(name)
        missing = [
            m
            for m in DEPS.get(name, [])
            if not find_spec(m)
            and not any(
                (RUN / f / m).is_dir()
                for f in ("qwen-cuda", "rag-runtime", "rag-tokenizer")
            )
        ]
        complete = all(size(p) > 0 for p in paths)
        if name == "llm":
            complete = size(local_qwen.WEIGHTS) == 6577841376
        partial = sum(size(p.with_suffix(p.suffix + ".part")) for p in paths)
        if name == "sense":
            partial = size(ROOT / "sense.tar.bz2.part")
        loaded = (
            {"llm": local_qwen.model, "e5": story_index.shared_encoder}.get(
                name, voice.engine
            )
            .cache_info()
            .currsize
        )
        if name in visual_models.REPOS:
            loaded = visual_models.loaded(name)
        state = (
            "已加载"
            if loaded
            else "缺少权重"
            if not complete
            else "缺少依赖"
            if missing
            else "待自检"
        )
        if name == "cloud":
            state = "已配置" if api_key else "未配置密钥"
        models.append(
            dict(
                id=name,
                label=label,
                state=state,
                missing=missing,
                bytes=sum(map(size, paths)),
                partial=partial,
                download=bool(paths),
            )
        )
    with LOCK:
        current = job.copy()
    return dict(
        setup=full_setup.plan(),
        models=models,
        job=current,
        host=hardware(),
        free=shutil.disk_usage(RUN.parent).free,
    )


def work(action, name):
    from . import voice

    if name in visual_models.REPOS:
        if action == "model-install":
            visual_models.install(name, progress)
            return "视觉模型权重已校验"
        if action == "model-unload":
            visual_models.unload(name)
            gc.collect()
            return "视觉模型已卸载"
        visual_models.load(name)
        return "视觉模型已加载"
    if action == "model-install":
        if name in TEXT:
            for url, rel, sha in TEXT[name]:
                if name == "e5":
                    try:
                        voice_setup.transfer(
                            "https://huggingface.co/" + url, RUN / rel, sha, progress
                        )
                    except (OSError, voice_setup.HTTPException, ValueError):
                        mirror = "https://modelscope.cn/models/" + url.replace(
                            "/resolve/main/", "/resolve/master/"
                        )
                        voice_setup.download(mirror, RUN / rel, sha, progress)
                else:
                    voice_setup.download(
                        "https://huggingface.co/" + url, RUN / rel, sha, progress
                    )
        else:
            voice_setup.install(name, progress)
        return "权重已校验，请检查依赖并加载自检"
    if name == "e5":
        from tempfile import TemporaryDirectory
        from .story_index import StoryIndex, search_path
        from .story_text import check_tokenizers

        for directory in () if local_qwen.MANAGED else ("rag-runtime", "rag-tokenizer"):
            path = str(RUN / directory)
            if path not in sys.path:
                sys.path.insert(0, path)
        check_tokenizers()
        with TemporaryDirectory() as folder:
            idx = StoryIndex(Path(folder) / "check.sqlite3")
            book = {
                "检索测试": [["甲", "図書室で本を買った。"], ["旁白", "翌日、未读"]],
                "干扰项": [["乙", "病院で看護師さんがけがの手当てをした。"]],
            }
            idx.build(book)
            hits = search_path(
                idx, book, [("检索测试", 1, 1), ("干扰项", 1, 1)], [], "去哪里看书？"
            )
            if (
                not idx.ready
                or not idx.search("检索测试", 2, "図書室")
                or not hits
                or hits[0]["scene"] != "检索测试"
                or "未读" in str(hits)
            ):
                raise RuntimeError("多粒度检索自检失败")
        return "E5 中日跨语言检索、多粒度索引和分词自检通过"
    lock, loader = (
        (local_qwen.LOCK, local_qwen.model)
        if name == "llm"
        else (voice.LOCK, voice.engine)
    )
    with lock:
        if action == "model-unload":
            loader.cache_clear()
            gc.collect()
            if "torch" in sys.modules and sys.modules["torch"].cuda.is_available():
                sys.modules["torch"].cuda.empty_cache()
            return "已释放模型缓存"
        loader()
        return "模型加载自检通过"


def run(action, name):
    from . import full_setup

    success = False
    try:
        message = full_setup.run() if action == "model-setup" else work(action, name)
        success = True
    except full_setup.SetupError as exc:
        message = str(exc)
    except Cancelled:
        message = "已暂停，重新下载可续传"
    except Exception as exc:
        message = f"失败 · {type(exc).__name__}。请检查网络、依赖和模型文件后重试"
        if str(exc).startswith("磁盘可用空间不足"):
            message = str(exc)
        if isinstance(exc, ModuleNotFoundError):
            message = f"缺少依赖 {exc.name}，请检查当前服务的 Python 环境"
    with LOCK:
        job.update(running=False, message=message, success=success, filename="")


def handle(data, api_key):
    action = data["action"]
    if action == "models":
        return inventory(api_key)
    if action == "model-cancel":
        with LOCK:
            if not job.get("running") or job.get("action") not in (
                "model-install",
                "model-setup",
            ):
                raise ValueError("没有正在下载的模型")
            cancel.set()
            job.update(message="当前步骤结束后暂停")
        return inventory(api_key)
    name = data.get("model")
    if action == "model-setup":
        from . import full_setup

        if not full_setup.plan()["supported"]:
            raise ValueError(
                "完整模式需要受支持的 64 位系统和 Python 3.11 或 3.12，仍可直接玩 GWL。"
            )
    allowed = {
        "model-setup": (None,),
        "model-install": ("e5", "llm", "sense", "qwen", "ecapa", *visual_models.REPOS),
        "model-check": ("llm", "voice", "e5", *visual_models.REPOS),
        "model-unload": ("voice", "llm", *visual_models.REPOS),
    }
    if name not in allowed.get(action, ()):
        raise ValueError("无效的模型操作")
    with LOCK:
        if job.get("running"):
            raise ValueError("已有模型任务正在运行")
        job.clear()
        cancel.clear()
        job.update(
            running=True,
            action=action,
            model=name,
            message={
                "model-setup": "检查磁盘与运行环境",
                "model-install": "下载并校验中",
                "model-check": "加载自检中",
                "model-unload": "正在释放",
            }[action],
        )
    threading.Thread(target=run, args=(action, name), daemon=True).start()
    return inventory(api_key)

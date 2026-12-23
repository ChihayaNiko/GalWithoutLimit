"""Local, opt-in renders. Requests identify a saved cue, never a prompt or a file."""

import base64
import json
import threading
from tempfile import NamedTemporaryFile
from pathlib import Path

from . import art_prompts, storage, visual, visual_models as models
from .media import Library, digest

ACTIVE = set()
GUARD = threading.Lock()


def infer(model, prompt, ref, seed):
    with models.RENDER_LOCK:
        pipe = models.load(model)
        import torch

        options = dict(
            prompt=prompt, generator=torch.Generator(device="cpu").manual_seed(seed)
        )
        if model == "turbo":
            options.update(
                width=640, height=360, num_inference_steps=2, guidance_scale=0.0
            )
        elif model == "pix2pix":
            from PIL import Image

            scale = 512 / max(ref.size)
            size = tuple(max(8, round(n * scale / 8) * 8) for n in ref.size)
            options.update(
                image=visual.rgb(ref).resize(size, Image.Resampling.LANCZOS),
                num_inference_steps=15,
                image_guidance_scale=1.6,
                guidance_scale=7.5,
            )
        elif model == "zimage":
            options.update(
                width=1024, height=576, num_inference_steps=9, guidance_scale=0.0
            )
        else:
            options.update(
                image=[visual.rgb(ref)],
                true_cfg_scale=4.0,
                negative_prompt=" ",
                num_inference_steps=40,
            )
        with torch.inference_mode():
            return pipe(**options).images[0]


class Rejected(ValueError):
    pass


def validate(im, ref, sprite):
    from PIL import Image, ImageChops, ImageStat

    if min(im.size) < 128 or im.width * im.height > 16_000_000:
        raise Rejected("输出尺寸异常")
    if ref is None and abs(im.width / im.height - 16 / 9) > 0.15:
        raise Rejected("背景比例异常")
    im = im.convert("RGBA")
    if not im.getchannel("A").getbbox():
        raise Rejected("画面透明")
    if ref is not None:
        if abs((im.width / im.height) / (ref.width / ref.height) - 1) > 0.12:
            raise Rejected("编辑构图偏移")
        im = im.resize(ref.size, Image.Resampling.LANCZOS)
        im.putalpha(ref.getchannel("A"))
        before, after = visual.rgb(ref), visual.rgb(im)
        delta = ImageStat.Stat(
            ImageChops.difference(before, after), mask=ref.getchannel("A")
        )
        if not 1 <= sum(delta.mean) / 3 <= (42 if sprite else 85):
            raise Rejected("参考图变化过大或没有变化")
        if models.loaded("siglip"):
            similarity = visual.cosine(
                models.encode_image(before), models.encode_image(after)
            )
            if similarity < (0.78 if sprite else 0.6):
                raise Rejected("参考图相似度不足")
    stats = ImageStat.Stat(im.convert("L"), mask=im.getchannel("A"))
    if stats.stddev[0] < 5 or not 5 < stats.mean[0] < 250:
        raise Rejected("画面过暗、过亮或缺少细节")
    return visual.png(im)


def write(path, raw):
    with storage.LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as f:
            f.write(raw)
        Path(f.name).replace(path)


def work(path, model, prompt, source, sprite):
    receipt = path.with_suffix(".json")
    attempts = 0
    try:
        ref = visual.image(source) if source else None
        for attempts in (1, 2):
            seed = int(path.stem[:15], 16) + attempts
            result = infer(model, prompt, ref, seed)
            try:
                raw = validate(result, ref, sprite)
                break
            except Rejected:
                if attempts == 2:
                    raise
        with storage.LOCK:
            write(path, raw)
            write(
                receipt,
                json.dumps(
                    dict(state="ready", model=model, attempts=attempts, sha=digest(raw))
                ).encode(),
            )
    except Exception as exc:
        reason = (
            str(exc)
            if isinstance(exc, Rejected) or str(exc).startswith("请在模型管理中心下载")
            else "请检查模型权重、推理依赖和可用内存"
        )
        write(
            receipt,
            json.dumps(
                dict(state="failed", attempts=attempts, message=reason)
            ).encode(),
        )
    finally:
        with GUARD:
            ACTIVE.discard(path)


def render(game, turn, view, plan, data):
    profile = data.get("profile", "light")
    line, op, start = (data.get(k) for k in ("line", "operation", "start"))
    if (
        not game
        or profile not in ("light", "original")
        or type(line) is not int
        or not 1 <= line <= len(turn["lines"])
        or type(start) is not bool
        or op not in ("generate", "background", "sprite")
        or any(k in data for k in ("prompt", "asset", "path", "seed"))
    ):
        raise ValueError("画面请求无效")
    stage = turn["presentation"]
    sprite = op == "sprite"
    model = "zimage" if op == "generate" else "edit"
    ident = None
    if sprite:
        speaker = turn["lines"][line - 1]["speaker"]
        ident = plan.get("lineSprites", [None] * len(turn["lines"]))[line - 1]
        if (
            not ident
            or speaker == "旁白"
            or view.items[ident]["labels"].get("character") != speaker
        ):
            raise ValueError("没有已匹配的同角色参考立绘")
    elif op == "background":
        ident = plan.get("background")
        if not ident and view.status == "ready":
            # The requested weather and time are editing targets, not prerequisites.
            from . import asset_agent

            match = asset_agent.evaluate(
                view, dict(kind="background", query={"location": stage["scene"]})
            )
            if match["decision"] == "reuse" and match["score"] == 1:
                ident = match["asset_id"]
        if not ident:
            raise ValueError("没有可编辑的已读背景")
    if profile == "light":
        model = "turbo" if op == "generate" else "pix2pix"
        prompt = art_prompts.prompt(stage, op, line)
    else:
        prompt = art_prompts.original(stage, op, line)
    # Two different scene names can collapse to the same English tag.
    version = (
        ["light1", stage["scene"] if not sprite else speaker]
        if profile == "light"
        else "art1"
    )
    key = digest(
        json.dumps(
            [version, models.VERSIONS[model], op, prompt, view.hashes.get(ident)]
        ).encode()
    )
    path = storage.bundle_path(game.folder, "assets/generated/art/" + key + ".png")
    receipt = storage.bundle_path(game.folder, "assets/generated/art/" + key + ".json")
    with GUARD:
        if path in ACTIVE:
            return dict(state="running")
        status = dict(state="missing")
        with storage.LOCK:
            try:
                record = json.loads(receipt.read_bytes())
                if record["state"] == "ready" and path.stat().st_size < 64_000_000:
                    raw = path.read_bytes()
                    if (
                        raw.startswith(b"\x89PNG\r\n\x1a\n")
                        and digest(raw) == record["sha"]
                    ):
                        return dict(
                            state="ready",
                            png=base64.b64encode(raw).decode(),
                            attempts=record["attempts"],
                        )
                elif record["state"] == "failed":
                    status = dict(state="failed", message=record["message"])
                elif record["state"] == "running":
                    status = dict(
                        state="interrupted", message="上次生成中断，可重新启动"
                    )
            except (OSError, ValueError, KeyError, TypeError):
                pass
        if not start:
            return status
        if ACTIVE:
            raise ValueError("另一张图片正在生成，请稍后再试")
        source = None
        if ident:
            lib = Library(game.root, game.folder)
            source = (
                visual.compose(lib, view, ident)
                if ident in view.recipes
                else lib.read(ident)
            )
            if ident not in view.recipes and digest(source) != view.hashes[ident]:
                raise ValueError("参考素材已变化，请重新扫描")
        write(receipt, b'{"state":"running"}')
        ACTIVE.add(path)
        try:
            threading.Thread(
                target=work, args=(path, model, prompt, source, sprite), daemon=True
            ).start()
        except RuntimeError:
            ACTIVE.discard(path)
            raise ValueError("无法启动绘图任务")
        return dict(state="running")

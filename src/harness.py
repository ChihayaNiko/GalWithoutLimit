"""Coordinate Galgame extraction and the upstream novel engine."""
from pathlib import Path
from subprocess import TimeoutExpired
from threading import BoundedSemaphore, Lock
from time import monotonic, sleep

from .cot import export_script
from .deepseek import DeepSeek, ProviderFailure
from .gal_import import build_markdown, extract_notes, scan_folder
from .novel import NovelFailure, find_chapters, write_novel


class CircuitOpen(RuntimeError):
    pass


class CircuitBreaker:
    def __init__(self, threshold=3, cooldown=30, clock=monotonic):
        self.threshold = threshold
        self.cooldown = cooldown
        self.clock = clock
        self.lock = Lock()
        self.failures = 0
        self.reopen_at = None
        self.probing = False
        self.epoch = 0

    def call(self, operation, is_transient):
        with self.lock:
            if self.reopen_at is not None:
                if self.clock() < self.reopen_at or self.probing:
                    raise CircuitOpen("服务暂时熔断。冷却后可重试，已有小说进度可以通过 resume 恢复。")
                self.probing = True
            epoch = self.epoch

        error = None
        try:
            return operation()
        except BaseException as caught:
            error = caught
            raise
        finally:
            self.finish(epoch, error, is_transient)

    def finish(self, epoch, error, is_transient):
        with self.lock:
            if epoch != self.epoch:
                return
            probe = self.probing
            self.probing = False
            if error is None:
                self.failures = 0
                self.reopen_at = None
            elif is_transient(error):
                self.failures += 1
                if probe or self.failures >= self.threshold:
                    self.reopen_at = self.clock() + self.cooldown
                    self.epoch += 1


def is_provider_transient(error):
    return isinstance(error, ProviderFailure) and error.transient


class ImportModel:
    def __init__(self, model, breaker, pause=sleep):
        self.model = model
        self.breaker = breaker
        self.pause = pause

    def complete(self, *args):
        for attempt in range(3):
            try:
                return self.breaker.call(lambda: self.model.complete(*args), is_provider_transient)
            except ProviderFailure as error:
                if not error.transient or attempt == 2 or error.retry_after > 15:
                    raise
                self.pause(max(2 ** attempt, error.retry_after))


class Harness:
    def __init__(self, api_key):
        self.api_key = api_key
        self.import_model = ImportModel(DeepSeek(api_key), CircuitBreaker())
        self.cot_model = ImportModel(DeepSeek(api_key), CircuitBreaker())
        self.novel_breaker = CircuitBreaker()
        self.novel_slot = BoundedSemaphore(1)

    def import_game(self, game, markdown, *, encoding=None, requirements=None):
        target = Path(markdown).expanduser().resolve()
        if target.exists():
            raise ValueError("目标 Markdown 已存在，请选择新文件名或先备份该文件。")
        if not self.api_key:
            raise ValueError("请在项目 .env 中配置 DEEPSEEK_API_KEY。")
        fragments, images, skipped = scan_folder(game, encoding)
        if not fragments:
            raise ValueError("没有找到可读取的剧情文本，请先导出游戏资源。可用 scan 检查。")
        extra = requirements.read_text(encoding="utf-8") if requirements else ""
        notes = extract_notes(self.import_model, fragments)
        content = build_markdown(game.expanduser().resolve().name, notes, fragments, images, skipped, extra)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as output:
            output.write(content)
        return target

    def run_game(self, game, markdown, workspace, *, encoding=None, requirements=None, on_import=None):
        brief = self.import_game(game, markdown, encoding=encoding, requirements=requirements)
        if on_import is not None:
            on_import(brief)
        return self.run_novel(workspace, brief)

    def export_gal(self, chapters, assets=(), *, branches=False):
        if not self.api_key:
            raise ValueError("请在项目 .env 中配置 DEEPSEEK_API_KEY。")
        return [export_script(self.cot_model, chapter, assets, branches=branches) for chapter in chapters]

    def run_novel(self, workspace, brief=None, *, timeout=None, log=None):
        if not self.novel_slot.acquire(blocking=False):
            raise RuntimeError("已有续写正在运行，完成后可开始下一次。")
        try:
            def run():
                output = write_novel(self.api_key, workspace, brief, timeout=timeout, output=log)
                if not find_chapters(output):
                    raise NovelFailure("ainovel-cli 已停止，但还没有提交章节。")
                return output

            # Upstream owns task retries and checkpoint replay. Never launch a second job automatically.
            return self.novel_breaker.call(run, lambda error: isinstance(error, (NovelFailure, TimeoutExpired)))
        finally:
            self.novel_slot.release()

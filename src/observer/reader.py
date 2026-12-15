"""Turn game-window OCR into a reviewable, source-linked reading."""
import json
import re

from ..skills import load_skill
from .memory import write_review


def clean(line):
    line = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", line)
    return re.sub(r" *([【】〖〗〔〕，。！？「」『』、]) *", r"\1", line).strip()


def read_frames(folder):
    with (folder / "frames.jsonl").open(encoding="utf-8-sig") as stream:
        for row in stream:
            frame = json.loads(row)
            record = {"frame": frame["frame"], "time_ms": frame["time_ms"],
                      "lines": [clean(line) for line in frame["lines"]]}
            if frame.get("scene_change"):
                record["scene_change"] = True
            if frame.get("dialogue"):
                record["dialogue"] = [clean(line) for line in frame["dialogue"] if line.strip() != "0"]
            yield record


def batches(frames):
    batch = []
    size = 0
    for frame in frames:
        length = sum(map(len, frame["lines"] + frame.get("dialogue", [])))
        if batch and (len(batch) >= 20 or size + length > 12000):
            yield batch
            batch = []
            size = 0
        batch.append(frame)
        size += length
    if batch:
        yield batch


def interpret(folder, model):
    prompt = load_skill("gal-reader")
    previous = ""
    reports = []
    for batch in batches(read_frames(folder)):
        context = {"frames": batch, "previous": previous}
        report = model.complete("文本理解 Agent", prompt, context, 4096)
        validate_report(report, batch)
        previous = report["summary"]
        reports.append(report)
    return save_reports(folder, reports)


def validate_report(report, frames):
    if not isinstance(report, dict):
        raise ValueError("文本理解结果应为对象。")
    if not isinstance(report.get("uncertain", []), list) or not all(
        isinstance(issue, str) for issue in report.get("uncertain", [])
    ):
        raise ValueError("疑点必须是文本列表。")
    allowed = {frame["frame"] for frame in frames}
    if not isinstance(report.get("summary"), str) or not isinstance(report.get("events"), list):
        raise ValueError("文本理解结果缺少摘要或事件。")
    for event in report["events"]:
        if not isinstance(event, dict) or event.get("kind") not in (
            "dialogue", "narration", "choice", "menu", "unknown"
        ) or not isinstance(event.get("text"), str):
            raise ValueError("文本理解结果中的事件格式无效。")
        sources = event.get("sources")
        if not isinstance(sources, list) or not sources or not all(
            isinstance(source, str) and source in allowed for source in sources
        ):
            raise ValueError("文本理解结果引用了未知截图。")
        if not isinstance(event.get("speaker", ""), str):
            raise ValueError("说话人应为文本。")


def save_reports(folder, reports):
    if isinstance(reports, dict):
        reports = [reports]
    if not isinstance(reports, list) or not reports:
        raise ValueError("没有可供分析的记录。")
    frames = list(read_frames(folder))
    for report in reports:
        validate_report(report, frames)
    write_review(folder, frames, reports)
    target = folder / "reading.json"
    target.write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")
    return target

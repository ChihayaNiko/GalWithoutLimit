import json
import os
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile

from .deepseek import ENDPOINT, MODEL
from .skills import novel_skills


ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "bin/ainovel-cli"


class NovelFailure(RuntimeError):
    pass


def write_novel(api_key, workspace, brief=None, *, binary=BINARY, timeout=None, output=None):
    """Run the bundled upstream engine; with no brief, resume this workspace."""
    if not api_key:
        raise ValueError("请在项目 .env 中配置 DEEPSEEK_API_KEY。")
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError("找不到项目内的 ainovel-cli，请按 README 编译本地源码。")

    workspace = workspace.expanduser().resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    command = [str(binary), "--headless"]
    if brief is not None:
        brief = brief.expanduser().resolve(strict=True)
        if not brief.is_file() or not brief.read_text(encoding="utf-8").strip():
            raise ValueError("续写设定需要是非空的 UTF-8 文本文件。")
        if (workspace / "output" / "novel").exists():
            raise ValueError("此目录已有写作任务，请使用 resume 或换一个新目录。")
        command += ["--prompt-file", str(brief)]

    config = {
        "provider": "deepseek",
        "model": MODEL,
        "reasoning_effort": "off",
        "providers": {
            "deepseek": {
                "api_key": api_key,
                "base_url": ENDPOINT.removesuffix("/chat/completions"),
                "models": [{"name": MODEL, "context_window": 1_048_576, "json_schema": False}],
                "extra_body": {"thinking": {"type": "disabled"}},
            }
        },
    }
    env = os.environ.copy()
    env.pop("DEEPSEEK_API_KEY", None)
    with (
        NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json") as settings,
        NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json") as skills,
    ):
        json.dump(config, settings)
        settings.flush()
        json.dump(novel_skills(), skills, ensure_ascii=False)
        skills.flush()
        env["GALWITHOUTLIMIT_AINOVEL_CONFIG"] = settings.name
        env["GALWITHOUTLIMIT_AINOVEL_SKILLS"] = skills.name
        completed = subprocess.run(
            command, cwd=workspace, env=env, timeout=timeout, stdout=output, stderr=output,
        )
    if completed.returncode:
        raise NovelFailure(f"ainovel-cli 退出码 {completed.returncode}，请查看运行日志。")
    return workspace / "output" / "novel"


def find_chapters(output):
    chapters = (path for path in output.rglob("chapters/*.md") if path.stem.isdecimal())
    return sorted(chapters, key=lambda path: (path.parent, int(path.stem)))


def preview_brief(fixture, instruction):
    lines = [f"# {fixture['title']}｜续写设定", "", fixture["summary"], "", "## 原剧情", ""]
    lines += [f"- {line['speaker']}：{line['text']}" for line in fixture["sourceScene"]["lines"]]
    lines += ["", "## 人物", ""]
    lines += [
        f"- {c['name']}：{c['personality']} 目标：{c['motivation']} 已知：{c['knowledge']}"
        for c in fixture["characters"]
    ]
    lines += ["", "## 剧情约束", "", *(f"- {rule}" for rule in fixture["canon"])]
    lines += ["", "## 插画库", ""]
    lines += [f"- {asset['id']}：{asset['location']}。{asset['description']}" for asset in fixture["assets"]]
    lines += [
        "", "## 当前创作要求", "", "写一篇只有一章的中文 Galgame 续篇，从原剧情结尾写起。用标明发言者的对白推进剧情，必要时用简短旁白交代动作和转场。",
        "正史和人物知情范围优先。遵守用户可行的剧情要求。",
        "若某张插画适合整章，在正文章节末尾另起一行写“插画：素材ID”。没有合适插画可省略。",
        "", instruction,
    ]
    return "\n".join(lines) + "\n"

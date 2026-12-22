import argparse
import json
import os
import subprocess
from pathlib import Path

from server import load_local_config
from src.gal_import import scan_folder
from src.harness import Harness
from src.novel import find_chapters


def main():
    parser = argparse.ArgumentParser(description="从 Galgame 文件夹导入设定并用原版 ainovel-cli 续写")
    commands = parser.add_subparsers(dest="command", required=True)
    observer = commands.add_parser("observe", help="本地采集 Windows 游戏窗口和文字")
    observer.add_argument("pid", type=int)
    observer.add_argument("--seconds", type=int, default=10)
    observer.add_argument("--audio", action="store_true", help="同时采集游戏进程音频")
    observer.add_argument("--analyze", action="store_true", help="采集后使用所选模型分析 OCR 文本")
    reader = commands.add_parser("read-observation", help="分析已采集的 OCR 文本")
    reader.add_argument("folder", type=Path)
    reader.add_argument("--response", type=Path, help="验证并导入独立文本 Agent 的 JSON 结果")
    for command in (observer, reader):
        command.add_argument("--reader", choices=("deepseek", "codex"), default="deepseek",
                             help="文本理解服务，默认 deepseek。codex 使用已登录的 Codex CLI")
    scan = commands.add_parser("scan", help="检查可读取的文本、插画和打包文件")
    scan.add_argument("game", type=Path)
    capture = commands.add_parser("import", help="提取人物、关系、剧情和写作要求到 Markdown")
    run = commands.add_parser("run", help="导入 Galgame，落盘 Markdown，然后启动写作引擎")
    for command in (capture, run):
        command.add_argument("game", type=Path)
        command.add_argument("markdown", type=Path)
        command.add_argument("--requirements", type=Path, help="用户补充写作要求，使用 UTF-8 Markdown")
    run.add_argument("workspace", type=Path)
    for command in (scan, capture, run):
        command.add_argument("--encoding", help="指定游戏文本编码，例如 cp932 或 gb18030")
    novel = commands.add_parser("write", help="用原版 ainovel-cli 读取 Markdown，启动新小说")
    novel.add_argument("markdown", type=Path)
    novel.add_argument("workspace", type=Path)
    resume = commands.add_parser("resume", help="续跑原版 ainovel-cli 的断点")
    resume.add_argument("workspace", type=Path)
    script = commands.add_parser("script", help="把已提交章节转换为 Galgame 四元组")
    script.add_argument("workspace", type=Path)
    script.add_argument("--fixture-assets", action="store_true", help="使用试玩故事的候车室和站台插画")
    script.add_argument("--branches", action="store_true", help="为适合的情节添加可汇回主线的短分支")
    args = parser.parse_args()
    load_local_config()

    try:
        if args.command in ("observe", "read-observation"):
            from src.observer import observe
            from src.observer.reader import interpret, save_reports
            from src.deepseek import DeepSeek

            if args.command == "observe":
                folder = observe(args.pid, args.seconds, args.audio)
                if not args.analyze:
                    return
            else:
                folder = args.folder
                if args.response:
                    reports = json.loads(args.response.read_text(encoding="utf-8-sig"))
                    print(save_reports(folder, reports))
                    return
            if args.reader == "codex":
                from src.observer.codex_reader import CodexReader
                print(interpret(folder, CodexReader()))
                return
            key = os.getenv("DEEPSEEK_API_KEY", "").strip()
            if not key:
                raise ValueError("请配置 DEEPSEEK_API_KEY 后再运行 read-observation。")
            print(interpret(folder, DeepSeek(key)))
            return

        harness = Harness(os.getenv("DEEPSEEK_API_KEY", "").strip())
        if args.command == "script":
            chapters = find_chapters(args.workspace / "output" / "novel")
            if not chapters:
                raise ValueError("此目录没有已提交的章节。")
            if args.fixture_assets:
                raise ValueError("当前版本未附带试玩插画，请去掉 --fixture-assets。")
            assets = ()
            for path, _ in harness.export_gal(chapters, assets, branches=args.branches):
                print(path)
            return

        if args.command in ("write", "resume"):
            output = harness.run_novel(args.workspace, getattr(args, "markdown", None))
            chapters = find_chapters(output)
            print(f"输出：{output}（{len(chapters)} 章）", flush=True)
            for path, _ in harness.export_gal(chapters):
                print(path)
            return

        if args.command == "scan":
            fragments, images, skipped = scan_folder(args.game, args.encoding)
            print(f"{len(fragments)} 个文本片段、{len(images)} 张插画、{len(skipped)} 个跳过文件")
            for fragment in fragments:
                print(f"{fragment['id']}  {fragment['path']}:{fragment['lines']}")
            for image in images:
                print("插画  " + image)
            for path, reason in skipped:
                print(f"跳过  {path} · {reason}")
            return

        options = {"encoding": args.encoding, "requirements": args.requirements}
        if args.command == "run":
            output = harness.run_game(
                args.game, args.markdown, args.workspace, **options,
                on_import=lambda brief: print(brief, flush=True),
            )
            chapters = find_chapters(output)
            print(f"输出：{output}（{len(chapters)} 章）", flush=True)
            for path, _ in harness.export_gal(chapters):
                print(path)
        else:
            print(harness.import_game(args.game, args.markdown, **options))
    except (OSError, RuntimeError, ValueError, LookupError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

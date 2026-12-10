import argparse
import os
import subprocess
from pathlib import Path

from server import load_local_config
from src.deepseek import DeepSeek
from src.gal_import import build_markdown, extract_notes, scan_folder
from src.novel import find_chapters, write_novel


def main():
    parser = argparse.ArgumentParser(description="从 Galgame 文件夹导入设定并用原版 ainovel-cli 续写")
    commands = parser.add_subparsers(dest="command", required=True)
    scan = commands.add_parser("scan", help="检查可读取的文本、插画和打包文件")
    scan.add_argument("game", type=Path)
    capture = commands.add_parser("import", help="提取人物、关系、剧情和写作要求到 Markdown")
    capture.add_argument("game", type=Path)
    capture.add_argument("markdown", type=Path)
    capture.add_argument("--requirements", type=Path, help="用户补充写作要求，使用 UTF-8 Markdown")
    for command in (scan, capture):
        command.add_argument("--encoding", help="指定游戏文本编码，例如 cp932 或 gb18030")
    novel = commands.add_parser("write", help="用原版 ainovel-cli 读取 Markdown，启动新小说")
    novel.add_argument("markdown", type=Path)
    novel.add_argument("workspace", type=Path)
    resume = commands.add_parser("resume", help="续跑原版 ainovel-cli 的断点")
    resume.add_argument("workspace", type=Path)
    args = parser.parse_args()
    load_local_config()

    try:
        key = os.getenv("DEEPSEEK_API_KEY", "").strip()
        if args.command in ("write", "resume"):
            output = write_novel(key, args.workspace, getattr(args, "markdown", None))
            chapters = find_chapters(output)
            print(f"输出：{output}（{len(chapters)} 章）")
            return

        fragments, images, skipped = scan_folder(args.game, args.encoding)
        if args.command == "scan":
            print(f"{len(fragments)} 个文本片段、{len(images)} 张插画、{len(skipped)} 个跳过文件")
            for fragment in fragments:
                print(f"{fragment['id']}  {fragment['path']}:{fragment['lines']}")
            for image in images:
                print("插画  " + image)
            for path, reason in skipped:
                print(f"跳过  {path} · {reason}")
            return

        if not fragments:
            raise ValueError("没有找到可读取的剧情文本，请先导出游戏资源。可用 scan 检查。")
        if not key:
            raise ValueError("请在项目 .env 中配置 DEEPSEEK_API_KEY。")
        target = args.markdown.expanduser().resolve()
        if target.exists():
            raise ValueError("目标 Markdown 已存在，请选择新文件名或先备份该文件。")
        requirements = args.requirements.read_text(encoding="utf-8") if args.requirements else ""
        notes = extract_notes(DeepSeek(key), fragments)
        markdown = build_markdown(args.game.resolve().name, notes, fragments, images, skipped, requirements)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as output:
            output.write(markdown)
        print(target)
    except (OSError, RuntimeError, ValueError, LookupError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

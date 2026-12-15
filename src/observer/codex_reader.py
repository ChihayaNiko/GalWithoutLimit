"""Optional text-only reader using a signed-in Codex CLI."""
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


class CodexReader:
    def complete(self, role, prompt, context, max_tokens):
        executable = shutil.which("codex")
        if not executable:
            raise ValueError("找不到 Codex CLI，请检查安装和登录状态。")
        instruction = (
            "只分析下面的 JSON 数据，不调用工具，不访问文件。只输出 JSON 对象，不使用代码块。\n"
            + prompt + "\n" + json.dumps(context, ensure_ascii=False)
        )
        with TemporaryDirectory(prefix="gal-reader-") as directory:
            result = Path(directory) / "result.json"
            command = [
                executable, "exec", "--ephemeral", "--ignore-user-config",
                "--skip-git-repo-check", "--sandbox", "read-only",
                "-o", "result.json", "-",
            ]
            completed = subprocess.run(
                command, cwd=directory, input=instruction.encode("utf-8"),
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=150,
            )
            if completed.returncode or not result.is_file():
                raise RuntimeError(f"{role}：Codex 调用失败，请检查 CLI 登录和网络。")
            return json.loads(result.read_text(encoding="utf-8-sig"))

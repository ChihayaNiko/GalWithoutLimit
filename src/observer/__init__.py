"""Local Windows game observation, with optional process-only audio."""
import os
import subprocess
import wave
from datetime import datetime
from pathlib import Path

from .reader import read_frames
from .memory import write_review

TOOLS = Path(__file__).resolve().parent


def observe(pid, seconds, audio):
    if os.name != "nt" or pid <= 0 or not 1 <= seconds <= 600:
        raise ValueError("需要 Windows、有效的游戏 PID 和 1 至 600 秒的采集时长。")
    folder = Path("runs").resolve() / datetime.now().strftime("observe-%Y%m%d-%H%M%S-%f")
    folder.mkdir(parents=True)
    print(folder, flush=True)
    raw = folder / "game.pcm"
    recorder = None
    if audio:
        recorder = subprocess.Popen(
            ["node", TOOLS / "audio.cjs", str(pid), str(seconds), raw],
            stdout=subprocess.PIPE, text=True,
        )
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "& ([scriptblock]::Create([IO.File]::ReadAllText($env:GAL_WINDOW_SCRIPT))) "
             "$env:GAL_WINDOW_PID $env:GAL_WINDOW_OUTPUT $env:GAL_WINDOW_SECONDS"],
            env=dict(os.environ, GAL_WINDOW_SCRIPT=str(TOOLS / "window.ps1"),
                     GAL_WINDOW_PID=str(pid), GAL_WINDOW_OUTPUT=str(folder),
                     GAL_WINDOW_SECONDS=str(seconds)),
            check=True, timeout=seconds + 30,
        )
        if recorder:
            started, _ = recorder.communicate(timeout=10)
            if recorder.returncode:
                print("进程录音失败，请检查 Node 和 loopback-capture。")
            elif raw.stat().st_size:
                with wave.open(str(folder / "game.wav"), "wb") as output:
                    output.setparams((2, 2, 48000, 0, "NONE", "NONE"))
                    with raw.open("rb") as source:
                        while chunk := source.read(65536):
                            output.writeframesraw(chunk)
                print(f"游戏音频 {raw.stat().st_size / 192000:.2f} 秒，开始时间 {started.strip()} ms")
                raw.unlink()
            else:
                raw.unlink()
                print("未收到游戏音频。")
    except subprocess.CalledProcessError as exc:
        raise RuntimeError("未能完成采集，请确认 PID 正确，且游戏窗口已从最小化恢复。") from exc
    finally:
        if recorder and recorder.poll() is None:
            recorder.kill()
            recorder.wait()

    frames = list(read_frames(folder))
    write_review(folder, frames)
    with (folder / "transcript.txt").open("w", encoding="utf-8") as transcript:
        for frame in frames:
            transcript.write(f"[{frame['time_ms']}] {frame['frame']}\n")
            transcript.write("\n".join(frame.get("dialogue") or frame["lines"]) + "\n")
    print("已保存窗口截图、OCR 原始记录及 transcript.txt，打开 review.html 回看。")
    return folder

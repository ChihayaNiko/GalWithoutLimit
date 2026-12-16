"""Local desktop picker. Only the chosen path is returned to the parent."""

import sys
import tkinter as tk
from tkinter import filedialog

root = tk.Tk()
root.withdraw()
root.attributes("-topmost", True)
if sys.argv[1] == "exe":
    path = filedialog.askopenfilename(
        parent=root,
        title="选择游戏窗口对应的 EXE（不会执行）",
        filetypes=[("游戏程序", "*.exe")],
    )
else:
    path = filedialog.askdirectory(
        parent=root, title="选择游戏的剧本目录", mustexist=True
    )
root.destroy()
print(path)

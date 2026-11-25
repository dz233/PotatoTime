"""只读检查 Git 跟踪内容和历史，不打印任何匹配到的密钥值。"""

from pathlib import Path
import re
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")
tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).decode("utf-8").split("\0")
history = subprocess.check_output(["git", "rev-list", "--objects", "--all"], cwd=root).decode("utf-8")
risky = re.compile(r"(^|/)(\.env($|\.)|\.venv/|dist/|releases/|artifacts/)|\.(sqlite3?|db|zip)(-(wal|shm))?$", re.I)
secret = re.compile(r"sk-(?:proj-)?[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9]{30,}")
issues = []
for name in filter(None, tracked):
    if risky.search(name):
        issues.append("高风险跟踪文件：" + name)
    path = root / name
    if path.is_file():
        content = path.read_bytes()
        if b"\0" not in content:
            for line, value in enumerate(content.decode("utf-8", errors="replace").splitlines(), 1):
                if secret.search(value):
                    issues.append(f"疑似密钥：{name}:{line}（值不显示）")
for entry in history.splitlines():
    _, _, name = entry.partition(" ")
    if name and risky.search(name):
        issues.append("历史高风险路径：" + name)
if issues:
    print("\n".join(sorted(set(issues))))
    raise SystemExit(1)
print("Git publication check passed: no tracked high-risk data paths or common key patterns; manual content review still required.")

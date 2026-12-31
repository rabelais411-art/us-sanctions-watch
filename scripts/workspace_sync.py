"""Build a source-only mirror without pruning a working repo or its data.

With no switches, copy sources and map the Actions templates. --check-secrets
alone is read-only. Combine it with --mirror-only or either build switch to
scan before copying. Run with an interpreter containing monitor/requirements.txt
for --run-python-tests, and with JDK 17 / Gradle 8.11.1 for --build-android.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TARGET = Path(
    os.environ.get("SANCTIONS_WATCH_WORK_DIR")
    or (Path.home() / "TempBuild" / "SanctionsWatch")
)
SKIP_DIRS = {
    ".git", ".github", ".idea", ".vscode", ".venv", "venv", ".tox", ".nox", ".eggs",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".gradle", ".kotlin",
    ".cxx", ".wrangler", "node_modules", "build", "dist", "out", "target", "htmlcov",
    "存档", "材料",
}
SKIP_FILES = {
    "local.properties", ".coverage", ".ds_store", "thumbs.db", "credentials.json",
    "secrets.json", "secrets.yaml", "secrets.yml", "keystore.properties", ".dev.vars",
    "agents.md", "claude.md", "decisions.md", "project_baseline.md",
}
SKIP_EXT = {
    ".pyc", ".pyo", ".log", ".tmp", ".bak", ".apk", ".aab", ".class", ".jks",
    ".keystore", ".pem", ".key", ".p12", ".sqlite", ".db", ".zip", ".whl", ".exe",
}

# Flag provider formats even in comments, and literal assignments in YAML,
# environment files, Python and Kotlin. Never log a matching line or value.
PROVIDER = re.compile(
    r"https?://(?:open\.(?:feishu\.cn|larksuite\.com)/open-apis/bot/v2/hook/|"
    r"(?:oapi|api)\.dingtalk\.com/robot/send\?[^\s]*access_token=)[\w-]{6,}|"
    r"\bsk-[a-z0-9_-]{16,}|\bSEC[a-f0-9]{24,}|"
    r"\b(?:ghp|gho|ghu|ghs|ghr)_[a-z0-9]{20,}|\bgithub_pat_[a-z0-9_]{20,}|"
    r"\b(?:api_key|access_token)=[\w.-]{12,}|"
    r"""\.login\(\s*[^,\n]+,\s*['"][a-z0-9]{16}['"]""", re.I,
)
SECRET_NAME = r"\b(?:SMTP_(?:PASS(?:WORD)?|AUTH_CODE)|(?:\w+_)?WEBHOOK_(?:SECRET|URL)|(?:\w+_)?API_KEY|GITHUB_TOKEN|TRIGGER_KEY)\b"
ASSIGNMENT = re.compile(
    rf"""(?:{SECRET_NAME}['"]?\]?\s*[:=]|(?:getenv|env\.get|environ\.get)\(\s*['"]{SECRET_NAME}['"]\s*,)"""
    r"""\s*(['"]?)([^\s'"\]\},;]+)\1""", re.I,
)


def _link(path: Path) -> bool:
    # Windows directory junctions are also unsafe to traverse.
    return path.is_symlink() or bool(
        getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _walk_error(error: OSError) -> None:
    raise error


def sources(root: Path):
    """Exclude runtime roots without losing the Android source package named data."""
    for folder, dirs, files in os.walk(root, onerror=_walk_error):
        parent = Path(folder)
        dirs[:] = sorted(
            d for d in dirs if d.lower() not in SKIP_DIRS and not d.endswith(".egg-info")
            and not (parent in (root, root / "monitor") and d.lower() in {"data", "feed"})
            and not _link(parent / d)
        )
        for name in sorted(files):
            path = parent / name
            if (name.lower() in SKIP_FILES or name.lower().startswith((".env", ".dev.vars"))
                    or path.suffix.lower() in SKIP_EXT or _link(path) or not path.is_file()):
                continue
            yield path


def scan_secrets(root: Path) -> list[tuple[Path, int]]:
    findings = []
    for path in sources(root):
        text = path.read_bytes().decode("utf-8-sig", errors="ignore")
        for number, line in enumerate(text.splitlines(), start=1):
            if PROVIDER.search(line):
                findings.append((path.relative_to(root), number))
                continue
            for match in ASSIGNMENT.finditer(line):
                quote, value = match.groups()
                if value.startswith(("$", "%", "<")):
                    continue
                if "tests" in path.relative_to(root).parts and re.fullmatch(
                    r"(?:sample|mock|stub|dummy)(?:-[a-z]{1,10})?", value
                ):
                    continue
                if not quote and (value.startswith(("os.", "env.", "env[", "settings.", "secrets."))
                                  or "(" in value):
                    continue
                if len(value) >= 8:
                    findings.append((path.relative_to(root), number))
                    break
    return findings


def mirror(root: Path, target: Path) -> int:
    root, target = root.resolve(), target.expanduser().resolve()
    if (not str(target).isascii() or target.is_relative_to(root) or root.is_relative_to(target)
            or target == Path(target.anchor)):
        raise ValueError("镜像目录须为与源码互不包含的独立 ASCII 路径")
    copied = 0
    for path in sources(root):
        relative = path.relative_to(root)
        outputs = [relative]
        if relative.parent == Path("ci_workflows") and relative.suffix in {".yml", ".yaml"}:
            outputs.append(Path(".github/workflows") / path.name)
        elif relative == Path("ci_workflows/gitignore.template"):
            outputs.append(Path(".gitignore"))
        for output in outputs:
            destination = target / output
            if not destination.resolve().is_relative_to(target):
                raise ValueError("目标路径越出镜像目录")
            if destination.exists():
                if _link(destination) or destination.stat().st_nlink > 1:
                    raise ValueError("目标文件是链接，已中止镜像")
                if destination.read_bytes() == path.read_bytes():
                    continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            copied += 1
    return copied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="制作美国制裁监测项目的非同步盘源码镜像")
    parser.add_argument("--target", type=Path, default=DEFAULT_TARGET, help="独立的 ASCII 工作区")
    parser.add_argument("--mirror-only", action="store_true", help="只镜像，不构建")
    parser.add_argument("--run-python-tests", action="store_true", help="镜像后运行离线 pytest")
    parser.add_argument("--build-android", action="store_true", help="镜像后运行单测并构建 Debug APK")
    parser.add_argument("--check-secrets", action="store_true", help="静态扫描，单独使用时仅读取源码")
    args = parser.parse_args(argv)
    build = args.run_python_tests or args.build_android
    if args.mirror_only and build:
        parser.error("--mirror-only 不能与测试或构建选项合用")
    if args.check_secrets:
        issues = scan_secrets(ROOT)
        if issues:
            for path, line in issues:
                print(f"{path} 第 {line} 行疑似硬编码凭据", file=sys.stderr)
            return 1
        print("静态扫描未发现硬编码授权码、Webhook 或 API Key。")
        if not (args.mirror_only or build):
            return 0
    target = args.target.expanduser().resolve()
    print(f"镜像更新 {mirror(ROOT, target)} 个文件，目标 {target}", flush=True)
    if args.run_python_tests:
        python = sys.executable if Path(sys.executable).is_file() else "python"
        subprocess.run([python, "-B", "-m", "pytest", "-p", "no:cacheprovider"],
                       cwd=target / "monitor", env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                       check=True)
    if args.build_android:
        gradle = shutil.which("gradle")
        if not gradle:
            parser.error("未在 PATH 找到 Gradle，请使用 Gradle 8.11.1 和 JDK 17")
        subprocess.run([gradle, ":app:testDebugUnitTest", ":app:assembleDebug"],
                       cwd=target / "android", check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

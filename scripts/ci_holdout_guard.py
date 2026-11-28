"""Holdout 守卫（RUN-020 WP5-T6）：数据集只允许新增，不允许修改/删除已有样本。

用法：
    python scripts/ci_holdout_guard.py --base origin/main
    python scripts/ci_holdout_guard.py --base HEAD~1

规则：
- 允许：新增文件（A）；
- 拒绝：修改（M）/ 删除（D）/ 重命名（R）`benchmark/datasets/**/cases.jsonl`、
  `manifest.json`、`README.md` 等已冻结数据；
- 无法获取 diff（浅克隆/基础引用缺失）→ exit 2 并显式说明，**不静默通过**。

退出码：0 通过；1 违规；2 无法判定。
"""

from __future__ import annotations

import argparse
import subprocess

PROTECTED_PREFIX = "benchmark/datasets/"
PROTECTED_NAMES = ("cases.jsonl", "manifest.json", "README.md")
ALLOWED_STATUS = {"A"}


def _run(cmd: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return proc.returncode, proc.stdout, proc.stderr


def _changed_paths(base: str) -> list[tuple[str, str]]:
    code, out, err = _run(["git", "diff", "--name-status", "--diff-filter=ACMRD", base, "--"])
    if code != 0:
        raise RuntimeError(f"GIT_DIFF_FAILED: {err.strip()[:300]}")
    entries: list[tuple[str, str]] = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0].strip()
        path = parts[-1].strip()
        entries.append((status, path))
    return entries


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="holdout dataset guard")
    parser.add_argument("--base", default="origin/main")
    args = parser.parse_args(argv)

    try:
        entries = _changed_paths(args.base)
    except RuntimeError as exc:
        print(f"::error::{exc}")
        print("无法判定数据集是否被改写：请确保 CI checkout 包含 base 分支（fetch-depth: 0）。")
        return 2

    violations: list[str] = []
    additions: list[str] = []
    for status, path in entries:
        if not path.startswith(PROTECTED_PREFIX):
            continue
        name = path.rsplit("/", 1)[-1]
        if name not in PROTECTED_NAMES:
            continue
        if status in ALLOWED_STATUS:
            additions.append(path)
            continue
        violations.append(f"{status}\t{path}")

    if additions:
        print(f"新增数据集文件（允许）: {len(additions)}")
        for path in additions[:20]:
            print(f"  A  {path}")
    if violations:
        print("::error::HOLDOUT_MODIFIED: 已冻结的评测数据不得修改或删除")
        for item in violations:
            print(f"  {item}")
        print("如需新数据，请新增数据集版本目录（例如 diagnosis-holdout-v4），不要改写历史。")
        return 1
    print(f"OK: 未发现被修改/删除的 holdout 文件（base={args.base}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

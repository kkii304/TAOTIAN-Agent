"""Install merchant-marketing-agent-v3 into QwenWork runtime copies.

Backs up every old merchant-marketing-agent copy to
~/.qwenworkcn/skill_archive_v3_20261227/live_copies/ with a RESTORE_MAP_V3_LIVE.json
manifest, then installs the v3 package and rewrites plugin.json skill paths.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "dist" / "merchant-marketing-agent-v3"
QW = Path(r"C:\Users\KIKI\.qwenworkcn")
ROAMING = Path(r"C:\Users\KIKI\AppData\Roaming\QwenWorkCN")
QUAR = QW / "skill_archive_v3_20261227" / "live_copies"
BINDING = "qwenwork-extension-c4688-merchant-marketing-agent-a9f9f56135"
NEW_NAME = "merchant-marketing-agent-v3"


def ps_move(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = (
        "Move-Item -LiteralPath '" + str(src).replace("'", "''") +
        "' -Destination '" + str(dst).replace("'", "''") + "' -Force"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"Move-Item failed: {src} -> {dst}: {r.stderr.strip()}")


def ps_remove(path: Path) -> None:
    cmd = "Remove-Item -LiteralPath '" + str(path).replace("'", "''") + "' -Recurse -Force"
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"Remove-Item failed: {path}: {r.stderr.strip()}")


def walk_writable(path: Path) -> None:
    for p in path.rglob("*"):
        try:
            if p.is_file():
                os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass


def patch_frontmatter(skill_md: Path) -> None:
    txt = skill_md.read_text(encoding="utf-8")
    txt = re.sub(r"(?m)^name: .*$", "name: " + BINDING, txt, count=1)
    skill_md.write_text(txt, encoding="utf-8")


def patch_plugin_json(root: Path) -> None:
    pj = root / ".qoder-plugin" / "plugin.json"
    if not pj.exists():
        return
    try:
        os.chmod(pj, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass
    data = json.loads(pj.read_text(encoding="utf-8"))
    data["skills"] = ["./skills/" + NEW_NAME]
    pj.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def collect_old_dirs() -> list[Path]:
    found: list[Path] = []
    bases = [
        QW / ".harness" / "flash-cli" / "config",
        ROAMING / "Cache" / "identity-extension-plugins-v6",
        ROAMING / "agent-runtime" / "opencode-plugin-artifacts" / "v1" / "objects",
    ]
    for base in bases:
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if not p.is_dir() or "merchant-marketing-agent" not in p.name:
                continue
            if p.name == NEW_NAME:
                # already v3 (active root installed separately)
                continue
            if not (p / "SKILL.md").exists():
                continue
            s = p.as_posix()
            if "skill_archive_v3_20261227" in s or "skill_backups_out_of_skills" in s or "pycache" in s:
                continue
            found.append(p)
    return sorted(found, key=lambda x: str(x))


def main() -> None:
    assert SRC.exists(), f"missing v3 package: {SRC}"
    old_dirs = collect_old_dirs()
    items = []
    for old in old_dirs:
        rel = old.as_posix().lstrip("C:/").replace(":", "_")
        qdst = QUAR / rel
        if qdst.exists():
            ps_remove(qdst)
        ps_move(old, qdst)
        new = old.parent / NEW_NAME
        if new.exists():
            ps_remove(new)
        shutil.copytree(SRC, new)
        patch_frontmatter(new / "SKILL.md")
        patch_plugin_json(old.parent.parent)
        walk_writable(new)
        items.append({"old": str(old), "archived": str(qdst), "installed": str(new)})
        print("SYNCED", new)
    manifest = QUAR.parent / "RESTORE_MAP_V3_LIVE.json"
    manifest.write_text(json.dumps({
        "created": "2026-12-27",
        "version": "v3.0",
        "items": items,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("TOTAL", len(items), "MANIFEST", manifest)


if __name__ == "__main__":
    main()

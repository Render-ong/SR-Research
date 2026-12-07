#!/usr/bin/env python3
"""Local structural validation that does not require the WorkBuddy expert directory.

Three jobs:
1. plugin.json / agent / skill shape and required files
2. packaged-content hygiene: no paper attribution, no dev-machine paths,
   and no reference to a script that no longer exists (dead links)
3. `--deployed <dir>`: check an installed copy carries no development residue
   (.dev-* dirs, __pycache__, *.pyc, .pytest_cache)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parents[1]

# Mirrors VALID_CATEGORY_IDS in the official expert-manager validate_expert.py.
VALID_CATEGORY_IDS = {
    "01-ProductDesign", "02-Engineering", "03-GameSpatial", "04-DataAI",
    "05-MarketingGrowth", "06-ContentCreative", "07-SalesCommerce",
    "08-FinanceInvestment", "09-OperationsHR", "10-ProjectQuality",
    "11-SecurityCompliance", "12-IndustryConsultant",
}

SEMVER = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")

SCRIPTS = ["validate.py", "run_survey.py", "collect_interviews.py", "score_ssr.py",
           "run_store.py", "compare_stimuli.py", "calibrate.py"]
REMOVED = [
    "setup_" + "env.py", "pre" + "flight.py", "generate_" + "personas.py",
    "research_" + "personas.py", "make_" + "report.py", "compare_" + "concepts.py",
]

REQUIRED_SKILL_FILES = [
    "references/SSR_METHODOLOGY.md",
    "references/STUDY_PLAN.md",
    "references/EMBEDDING_SETUP.md",
    "references/PERSONA_DESIGN.md",
    "references/PROMPT_TEMPLATES.md",
    "references/HUMAN_VALIDATION.md",
    "references/RESEARCH_AUGMENTATION.md",
    "references/RESEARCH_PLAYBOOKS.md",
    "references/REPORT_BLUEPRINTS.md",
    "templates/research_brief.md",
    "templates/persona_dimensions.generic.json",
    "templates/persona_dimensions.json",
    "templates/personas.csv",
    "templates/concept_card.md",
    "templates/report.md",
    "templates/research_pack.example.json",
    "templates/anchors/pricing-v2.json",
    "templates/disclosure.json",
    "templates/personas_meta.json",
    "templates/calibration_baseline.example.json",
    "templates/guide.json",
    "examples/product_concept_test.md",
    "examples/pricing_research.md",
    *[f"scripts/{name}" for name in SCRIPTS],
]


def check(condition: bool, message: str, errors: List[str]) -> None:
    if not condition:
        errors.append(message)


def png_size(path: Path) -> Tuple[int, int]:
    """Pixel size straight from the PNG IHDR chunk, so this needs no Pillow.

    Returns (0, 0) for formats it does not parse (JPEG) or unreadable files.
    """
    try:
        with path.open("rb") as handle:
            head = handle.read(24)
    except OSError:
        return (0, 0)
    if len(head) < 24 or not head.startswith(b"\x89PNG\r\n\x1a\n"):
        return (0, 0)
    return (int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big"))


def check_frontmatter_yaml(errors: List[str]) -> None:
    """Frontmatter must be real YAML.

    The marketplace rejects the whole package when one block fails to parse;
    "mapping values are not allowed here" is the usual symptom of an unquoted
    ": " inside a value (a colon in prose is enough to trigger it).
    """
    targets = [ROOT / "skills" / "ssr-market-research" / "SKILL.md"]
    targets += sorted((ROOT / "agents").glob("*.md"))
    try:
        import yaml  # optional: the shipped package never imports it
    except ImportError:  # pragma: no cover - PyYAML is present on dev machines
        yaml = None
    for path in targets:
        rel = path.relative_to(ROOT).as_posix()
        if not path.is_file():
            errors.append(f"frontmatter target missing: {rel}")
            continue
        body = path.read_text(encoding="utf-8")
        match = re.match(r"^---\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", body, re.S)
        if not match:
            errors.append(f"{rel}: file must start with a --- delimited YAML frontmatter block")
            continue
        block = match.group(1)
        if yaml is not None:
            try:
                parsed = yaml.safe_load(block) or {}
            except Exception as exc:
                mark = getattr(exc, "problem_mark", None)
                line = (mark.line + 2) if mark is not None else 0
                detail = str(exc).splitlines()[0]
                errors.append(f"{rel}:{line} YAML frontmatter does not parse: {detail}")
                continue
            if not isinstance(parsed, dict):
                errors.append(f"{rel}: frontmatter must be a key/value mapping")
                continue
            for key in ("name", "description"):
                if not str(parsed.get(key) or "").strip():
                    errors.append(f"{rel}: frontmatter is missing a non-empty '{key}'")
            continue
        # Without PyYAML, check the rule that actually bites: an unquoted value
        # containing ": " is parsed as a nested mapping and kills the whole block.
        for lineno, raw_line in enumerate(block.splitlines(), start=2):
            key, sep, value = raw_line.partition(":")
            if not sep:
                continue
            value = value.strip()
            if not value or value[0] in "\"'|>[{&*!":
                continue
            if ": " in value:
                errors.append(
                    f"{rel}:{lineno} unquoted ': ' inside the value of '{key.strip()}' "
                    "breaks YAML — wrap the whole value in double quotes")


def iter_packaged_files():
    scan_exts = {".md", ".py", ".json", ".txt", ".csv"}
    for file_path in ROOT.rglob("*"):
        if not file_path.is_file() or file_path.suffix.lower() not in scan_exts:
            continue
        rel_parts = file_path.relative_to(ROOT).parts
        if any(p.startswith(".") for p in rel_parts) or "__pycache__" in rel_parts:
            continue
        try:
            body = file_path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        yield file_path, body


def main() -> int:
    ap = argparse.ArgumentParser(description="Local structural validation for this expert package")
    ap.add_argument("--deployed", metavar="DIR", nargs="?", const="",
                    help="Also check an installed expert directory for development residue "
                         "(defaults to the standard my-experts plugin path when passed without a value)")
    args = ap.parse_args()
    errors: List[str] = []

    plugin_path = ROOT / ".codebuddy-plugin" / "plugin.json"
    check(plugin_path.exists(), "Missing .codebuddy-plugin/plugin.json", errors)
    if not plugin_path.exists():
        print("\n".join(errors))
        return 1

    plugin = json.loads(plugin_path.read_text(encoding="utf-8"))
    required = [
        "name", "version", "description", "expertType", "agentName",
        "displayName", "profession", "displayDescription", "avatar",
        "categoryId", "defaultInitPrompt", "tags", "quickPrompts",
        "agents", "skills",
    ]
    for key in required:
        check(key in plugin, f"Missing plugin.json field: {key}", errors)

    check(plugin.get("expertType") == "agent", "expertType must be agent", errors)
    check(len(plugin.get("tags", [])) == 3, "tags must contain exactly 3 items", errors)
    check(len(plugin.get("quickPrompts", [])) == 3, "quickPrompts must contain exactly 3 items", errors)
    check(
        plugin.get("defaultInitPrompt") == plugin.get("quickPrompts", [{}])[0],
        "defaultInitPrompt must equal first quickPrompt",
        errors,
    )

    # A single unparseable frontmatter block gets the whole upload rejected.
    check_frontmatter_yaml(errors)

    # Bilingual completeness: the marketplace renders both locales.
    for field in ("displayName", "profession", "displayDescription"):
        block = plugin.get(field) or {}
        for lang in ("zh", "en"):
            check(bool(str(block.get(lang) or "").strip()),
                  f"{field}.{lang} must be non-empty", errors)
    for i, item in enumerate(plugin.get("tags", [])):
        for lang in ("zh", "en"):
            check(bool(str((item or {}).get(lang) or "").strip()),
                  f"tags[{i}].{lang} must be non-empty", errors)
    for i, item in enumerate(plugin.get("quickPrompts", [])):
        for lang in ("zh", "en"):
            check(bool(str((item or {}).get(lang) or "").strip()),
                  f"quickPrompts[{i}].{lang} must be non-empty", errors)

    # Field-format checks that the official validator enforces.
    version = str(plugin.get("version") or "")
    check(bool(SEMVER.match(version)), f"version must be semver (got '{version}')", errors)
    category = str(plugin.get("categoryId") or "")
    check(category in VALID_CATEGORY_IDS,
          f"categoryId '{category}' is not in the official category list", errors)
    agent_name = str(plugin.get("agentName") or "")
    agents_list = plugin.get("agents") or []
    if agents_list:
        stem = Path(str(agents_list[0])).stem
        check(agent_name == stem,
              f"agentName '{agent_name}' must match agents[0] file stem '{stem}'", errors)

    # displayDescription.zh: the marketplace card truncates long text, and the
    # official guidance is 40-50 chars; this package intentionally ships ~59
    # chars (approved by the user), so the band stays 40-100.
    zh_desc = plugin.get("displayDescription", {}).get("zh", "")
    check(40 <= len(zh_desc) <= 100, "displayDescription.zh must be 40-100 chars", errors)
    check(
        plugin.get("displayName", {}).get("zh") == "生成式市场调研专家",
        "displayName.zh must be 生成式市场调研专家 (花名；专家中心「花名」标签读 displayName)",
        errors,
    )
    check(
        plugin.get("profession", {}).get("zh") == "模拟真人调研专家",
        "profession.zh must be 模拟真人调研专家 (正式名；专家中心卡片大标题读 profession)",
        errors,
    )
    check(plugin.get("plugin") == plugin.get("name"), "plugin must equal name", errors)

    agent_rel = plugin.get("agents", [""])[0].lstrip("./")
    agent_path = ROOT / agent_rel
    check(agent_path.exists(), f"Missing agent file: {agent_rel}", errors)
    if agent_path.exists():
        agent_text = agent_path.read_text(encoding="utf-8")
        check("tools:" not in agent_text.split("---")[1], "Agent frontmatter must not declare tools", errors)
        for section in ["完整工作流程", "人设生成逻辑", "回答与独立性逻辑", "语义相似度评分原理", "边界与局限", "核心特点"]:
            check(section in agent_text, f"Agent MD must document section: {section}", errors)
        for marker in ["validate.py", "run_survey.py", "collect_interviews.py", "score_ssr.py", "run_store.py",
                       "内置联网能力", "零配置", "EMBEDDING_SETUP.md", "STUDY_PLAN.md",
                       "--plan", "self_check", "plan.json"]:
            check(marker in agent_text, f"Agent MD must document: {marker}", errors)
        for marker in ["设计五问", "RESEARCH_PLAYBOOKS.md", "--questions", "01_brief"]:
            check(marker in agent_text, f"Agent MD must stay research-type agnostic: {marker}", errors)
        check("10 个 Python 脚本" not in agent_text, "Agent MD still advertises the old 10-script pipeline", errors)

    skill_rel = plugin.get("skills", [""])[0].lstrip("./")
    skill_path = ROOT / skill_rel / "SKILL.md"
    check(skill_path.exists(), f"Missing skill file: {skill_rel}/SKILL.md", errors)
    if skill_path.exists():
        skill_text = skill_path.read_text(encoding="utf-8")
        for marker in ["validate.py", "run_survey.py", "collect_interviews.py", "score_ssr.py", "run_store.py",
                       "EMBEDDING_SETUP.md", "BAAI/bge-small-zh-v1.5", "STUDY_PLAN.md",
                       "--plan", "plan.json", "【核实过】"]:
            check(marker in skill_text, f"SKILL.md must document: {marker}", errors)
        check("不是市场调研专用" in skill_text, "SKILL.md must state it is not market-research-only", errors)
        for marker in ["RESEARCH_PLAYBOOKS.md", "REPORT_BLUEPRINTS.md", "--questions", "01_brief"]:
            check(marker in skill_text, f"SKILL.md must stay research-type agnostic: {marker}", errors)
        for marker in ["研究档案目录结构", "run_store.py analyze", "run_store.py verify"]:
            check(marker in skill_text, f"SKILL.md must document archive/facts: {marker}", errors)

    for file_name in REQUIRED_SKILL_FILES:
        check((ROOT / skill_rel / file_name).exists(), f"Missing skill file: {file_name}", errors)

    # Examples must walk the current contract, not the pre-plan.json flow:
    # a stale example teaches the agent to skip the gate.
    for example in ("examples/product_concept_test.md", "examples/pricing_research.md"):
        ex_path = ROOT / skill_rel / example
        if not ex_path.exists():
            continue
        ex_text = ex_path.read_text(encoding="utf-8")
        for marker in ("--plan", "plan.json", "plan_check.json", "quota.json", "quality_review.md"):
            check(marker in ex_text, f"{example} must reference {marker}", errors)
        check("03_research/" in ex_text,
              f"{example} must place the research pack under 03_research/", errors)

    check(
        (ROOT / "docs" / "MARKETPLACE_DEPLOYMENT.md").exists(),
        "Missing docs/MARKETPLACE_DEPLOYMENT.md",
        errors,
    )

    # No reference to a script that no longer exists.
    for file_path, body in iter_packaged_files():
        if file_path == Path(__file__).resolve():
            continue
        for name in re.findall(r"scripts/([A-Za-z0-9_]+\.py)", body):
            check((ROOT / skill_rel / "scripts" / name).exists(),
                  f"Dead script reference '{name}' in {file_path.relative_to(ROOT)}", errors)
        for name in REMOVED:
            check(name not in body, f"Removed script '{name}' still referenced in {file_path.relative_to(ROOT)}", errors)

    # No paper/source attribution may leak into the packaged expert.
    # Assembled from escaped fragments so this validator never flags itself.
    paper = "\u8bba\u6587"
    banned_terms = [
        "ar" + "Xiv", "2510.0" + "8338", "PyMC " + "Labs", "Col" + "gate",
        "GPT-" + "4o", "Ge" + "mini",
        paper + "同款", paper + "结论", paper + "证据",
        paper + "声誉", paper + "发现", paper + "里的", paper + "中的", paper + "提出",
        "pymc_" + "official_embedding_mode", "pymc_" + "official_text_mode",
    ]
    for file_path, body in iter_packaged_files():
        for term in banned_terms:
            if term in body:
                errors.append(f"Banned source-attribution term '{term}' in {file_path.relative_to(ROOT)}")

    # No development-machine specific paths or environment names.
    machine_markers = [
        "D:/Ana" + "conda", "D:\\Ana" + "conda",
        "E:/APP_" + "develop", "E:\\APP_" + "develop",
        "C:/Users/825" + "55", "C:\\Users\\825" + "55", "ssr-" + "research",
        "D:/APP/work" + "buddy", "3.0" + "918", "3.13." + "18", "3.11." + "7",
        "541 " + "个包", "本机" + "已验证",
        "HF 缓存里" + "已有完整模型", "缓存" + "已有完整",
    ]
    # Whole-token match, not substring: the project's own repository name ends
    # with "er", so the dev-folder marker (same stem without that suffix) is a
    # prefix of it. A plain `in` test would flag every mention of the repo URL.
    for file_path, body in iter_packaged_files():
        for marker in machine_markers:
            pattern = r"(?<![A-Za-z0-9])" + re.escape(marker) + r"(?![A-Za-z0-9])"
            if re.search(pattern, body):
                errors.append(
                    f"Machine-specific config '{marker}' leaked into packaged file "
                    f"{file_path.relative_to(ROOT)}"
                )

    avatar_path = ROOT / plugin.get("avatar", "")
    check(avatar_path.exists(), f"Missing avatar: {avatar_path}", errors)
    if avatar_path.exists():
        check(avatar_path.stat().st_size <= 500 * 1024, "Avatar must be <= 500KB", errors)
        check(avatar_path.suffix.lower() in {".png", ".jpg", ".jpeg"},
              f"Avatar must be PNG or JPG, got '{avatar_path.suffix}'", errors)
        width, height = png_size(avatar_path)
        if width and height:
            # The marketplace spec is exactly 512x512; a larger source renders
            # fine locally but gets flagged on upload, and the 500KB ceiling is
            # easy to sit right on top of with a 1024px export.
            check((width, height) == (512, 512),
                  f"Avatar must be 512x512 px, got {width}x{height}", errors)

    # --- Deployed-copy hygiene (--deployed) ---
    if args.deployed is not None:
        target = Path(args.deployed) if args.deployed else (
            Path.home() / ".workbuddy" / "plugins" / "marketplaces" / "my-experts"
            / "plugins" / "ai-consumer-sim-researcher"
        )
        if not target.exists():
            errors.append(f"--deployed target does not exist: {target}")
        else:
            residue_dirs = []
            residue_files = []
            for item in target.rglob("*"):
                rel = item.relative_to(target).as_posix()
                name = item.name
                if item.is_dir():
                    if name in (".dev-only", ".dev-archive", "__pycache__", ".pytest_cache",
                                ".screenshots", ".git", ".workbuddy", "output", "runs"):
                        residue_dirs.append(rel)
                elif item.suffix in (".pyc", ".pyo", ".zip"):
                    residue_files.append(rel)
                elif rel == "04_interviews/qa_matrix.csv":
                    residue_files.append(rel)
                # `.pending-preview-session` is written by WorkBuddy itself while
                # the expert is open; the packager skips dotfiles, so it never
                # reaches the zip. Not residue, do not fail on it.
            for rel in sorted(set(residue_dirs)):
                errors.append(f"deployed copy carries development directory: {rel}")
            for rel in sorted(set(residue_files))[:10]:
                errors.append(f"deployed copy carries runtime artifact: {rel}")
            check((target / ".codebuddy-plugin" / "plugin.json").exists(),
                  f"deployed copy missing .codebuddy-plugin/plugin.json: {target}", errors)

    if errors:
        print("LOCAL VALIDATION FAILED")
        for err in errors:
            print(f" - {err}")
        return 1

    print("LOCAL VALIDATION OK")
    print(f" - plugin: {plugin['name']}")
    print(f" - scripts: {', '.join(SCRIPTS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

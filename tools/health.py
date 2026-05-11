#!/usr/bin/env python3
from __future__ import annotations
"""Deterministic health checks for an LLM Wiki.

Supports both the upstream in-repo layout and an external wiki selected with
``LLM_WIKI_PATH``/``WIKI_PATH``. No LLM/API calls.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path
from datetime import date

from wiki_paths import (
    WIKI_DIR,
    RAW_DIR,
    INDEX_FILE,
    LOG_FILE,
    display_path,
    iter_wiki_pages,
    content_dir_names,
    resolve_wikilink,
)

STUB_THRESHOLD_CHARS = 100
REQUIRED_KEYS_BY_STYLE = {
    "cody": ["title", "created", "updated", "type", "tags", "sources"],
    "upstream": ["title", "type", "tags", "sources"],
}


def read_file(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def strip_frontmatter(content: str) -> str:
    if content.startswith("---\n"):
        end = content.find("\n---", 4)
        if end != -1:
            return content[end + 5 :].strip()
    return content.strip()


def split_frontmatter(content: str) -> tuple[str | None, str]:
    if not content.startswith("---\n"):
        return None, content
    end = content.find("\n---", 4)
    if end == -1:
        return None, content
    return content[4:end], content[end + 5 :]


def parse_scalar_frontmatter(fm: str | None) -> dict[str, str]:
    data: dict[str, str] = {}
    if not fm:
        return data
    for line in fm.splitlines():
        if not line.strip() or line.startswith(" ") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        data[key.strip()] = value.strip().strip('"\'')
    return data


def parse_list_value(value: str) -> list[str]:
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [x.strip().strip('"\'') for x in inner.split(",") if x.strip()]
    return []


def taxonomy_tags(schema_text: str) -> set[str]:
    tags: set[str] = set()
    in_tax = False
    for line in schema_text.splitlines():
        if line.startswith("## Tag Taxonomy"):
            in_tax = True
            continue
        if in_tax and line.startswith("## "):
            break
        if in_tax and line.startswith("-") and ":" in line:
            _, rest = line.split(":", 1)
            tags.update(x.strip().strip("`") for x in rest.split(",") if x.strip())
    return tags


def wiki_style() -> str:
    """Detect frontmatter style: Cody uses created/updated; upstream uses last_updated."""
    if (WIKI_DIR / "SCHEMA.md").exists() or (WIKI_DIR / "queries").exists() or (WIKI_DIR / "comparisons").exists():
        return "cody"
    return "upstream"


# ── Index parsing ───────────────────────────────────────────────────

def parse_index_targets(index_content: str) -> list[str]:
    targets: list[str] = []
    targets.extend(re.findall(r"\[\[([^\]|#]+)", index_content))
    targets.extend(re.findall(r"\[[^\]]+\]\(([^)]+\.md)\)", index_content))
    return [t.strip() for t in targets]


def target_exists(target: str, pages: list[Path]) -> bool:
    target = target.split("#", 1)[0].strip()
    if target.endswith(".md"):
        return (WIKI_DIR / target).exists()
    return resolve_wikilink(target, pages) is not None


def page_is_indexed(page: Path, index_content: str) -> bool:
    rel = page.relative_to(WIKI_DIR).as_posix()
    stem = page.stem
    rel_no_ext = rel.removesuffix(".md")
    lowered = index_content.lower()
    return (
        rel.lower() in lowered
        or rel_no_ext.lower() in lowered
        or f"[[{stem.lower()}" in lowered
        or f"[[{rel_no_ext.lower()}" in lowered
    )


# ── Checks ──────────────────────────────────────────────────────────

def check_empty_files(pages: list[Path], threshold: int = STUB_THRESHOLD_CHARS) -> list[dict]:
    results = []
    for path in pages:
        raw = read_file(path)
        body = strip_frontmatter(raw)
        if len(body) < threshold:
            results.append({
                "path": display_path(path),
                "total_bytes": len(raw.encode("utf-8")),
                "body_bytes": len(body.encode("utf-8")),
                "status": "empty" if len(body) == 0 else "stub",
            })
    return sorted(results, key=lambda x: x["body_bytes"])


def check_index_sync(pages: list[Path]) -> dict:
    index_content = read_file(INDEX_FILE)
    stale_targets = [t for t in parse_index_targets(index_content) if not target_exists(t, pages)]
    missing_pages = [display_path(p) for p in pages if p.name != "overview.md" and not page_is_indexed(p, index_content)]
    return {
        "in_index_not_on_disk": sorted(set(stale_targets)),
        "on_disk_not_in_index": sorted(set(missing_pages)),
    }


def check_log_coverage() -> list[dict]:
    """Upstream-only check: wiki/sources pages should have ingest entries."""
    sources_dir = WIKI_DIR / "sources"
    if not sources_dir.exists():
        return []
    log_content = read_file(LOG_FILE)
    logged = set(
        m.group(1).strip().lower()
        for m in re.finditer(r"^## \[\d{4}-\d{2}-\d{2}\] ingest \| (.+)$", log_content, re.MULTILINE)
    )
    missing = []
    for path in sorted(sources_dir.glob("*.md")):
        slug = path.stem.lower().replace("-", " ").replace("_", " ")
        fm, _ = split_frontmatter(read_file(path))
        title = parse_scalar_frontmatter(fm).get("title", path.stem).lower()
        if slug not in logged and title not in logged:
            missing.append({"path": display_path(path), "slug": path.stem, "title": title})
    return missing


def check_frontmatter_and_tags(pages: list[Path]) -> list[dict]:
    issues: list[dict] = []
    schema_text = read_file(WIKI_DIR / "SCHEMA.md")
    allowed_tags = taxonomy_tags(schema_text)
    required = REQUIRED_KEYS_BY_STYLE[wiki_style()]
    for path in pages:
        if path.name == "overview.md":
            continue
        fm, _ = split_frontmatter(read_file(path))
        if fm is None:
            issues.append({"severity": "ERROR", "path": display_path(path), "issue": "missing YAML frontmatter"})
            continue
        data = parse_scalar_frontmatter(fm)
        for key in required:
            if not data.get(key):
                issues.append({"severity": "ERROR", "path": display_path(path), "issue": f"missing frontmatter key: {key}"})
        if "updated" not in data and "last_updated" not in data:
            issues.append({"severity": "WARN", "path": display_path(path), "issue": "missing updated/last_updated date"})
        if allowed_tags:
            for tag in parse_list_value(data.get("tags", "[]")):
                if tag not in allowed_tags:
                    issues.append({"severity": "WARN", "path": display_path(path), "issue": f"tag not in SCHEMA taxonomy: {tag}"})
    return issues


def check_broken_links_and_orphans(pages: list[Path]) -> dict:
    broken: list[dict] = []
    inbound = {p.resolve(): 0 for p in pages}
    for path in pages:
        _, body = split_frontmatter(read_file(path))
        links = re.findall(r"\[\[([^\]]+)\]\]", body)
        for link in links:
            target = resolve_wikilink(link, pages)
            if target is None:
                broken.append({"path": display_path(path), "link": link})
            elif target.resolve() in inbound and target.resolve() != path.resolve():
                inbound[target.resolve()] += 1
    orphan = [display_path(p) for p in pages if p.name != "overview.md" and len(pages) > 1 and inbound[p.resolve()] == 0]
    return {"broken_links": broken, "orphans": orphan}


def check_raw_hash_drift() -> list[str]:
    roots = []
    for root in {RAW_DIR, WIKI_DIR / "raw"}:
        if root.exists():
            roots.append(root)
    drift: list[str] = []
    seen: set[Path] = set()
    for root in roots:
        for path in sorted(root.rglob("*.md")):
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            text = read_file(path)
            fm, body = split_frontmatter(text)
            if fm is None:
                continue
            expected = parse_scalar_frontmatter(fm).get("sha256", "")
            if re.fullmatch(r"[0-9a-fA-F]{64}", expected):
                actual = hashlib.sha256(body.lstrip("\n").encode("utf-8")).hexdigest()
                if actual.lower() != expected.lower():
                    drift.append(display_path(path))
    return drift


def run_health() -> dict:
    pages = iter_wiki_pages(include_overview=True)
    link_results = check_broken_links_and_orphans(pages)
    return {
        "date": date.today().isoformat(),
        "wiki_dir": str(WIKI_DIR),
        "content_dirs": content_dir_names(),
        "total_pages": len(pages),
        "empty_files": check_empty_files(pages),
        "index_sync": check_index_sync(pages),
        "log_coverage": check_log_coverage(),
        "frontmatter": check_frontmatter_and_tags(pages),
        "broken_links": link_results["broken_links"],
        "orphans": link_results["orphans"],
        "raw_hash_drift": check_raw_hash_drift(),
    }


def format_report(results: dict) -> str:
    lines = [
        f"# Wiki Health Report — {results['date']}",
        "",
        f"Wiki: `{results['wiki_dir']}`",
        f"Scanned {results['total_pages']} wiki pages from: {', '.join(results['content_dirs'])}.",
        "Checks are deterministic (no LLM calls).",
        "",
    ]

    def section(title: str, items: list, ok: str, render):
        lines.append(f"## {title} ({len(items)} found)")
        lines.append("")
        if items:
            for item in items:
                lines.append(render(item))
        else:
            lines.append(ok)
        lines.append("")

    section("Empty / Stub Files", results["empty_files"], "All pages have content beyond frontmatter. ✅", lambda x: f"- `{x['path']}` — {x['status']} ({x['body_bytes']} body bytes)")

    isync = results["index_sync"]
    index_issues = isync["in_index_not_on_disk"] + isync["on_disk_not_in_index"]
    lines.append(f"## Index Sync ({len(index_issues)} issues)")
    lines.append("")
    if isync["in_index_not_on_disk"]:
        lines.append("### In index but missing on disk")
        lines.extend(f"- `{x}`" for x in isync["in_index_not_on_disk"])
        lines.append("")
    if isync["on_disk_not_in_index"]:
        lines.append("### On disk but missing from index")
        lines.extend(f"- `{x}`" for x in isync["on_disk_not_in_index"])
        lines.append("")
    if not index_issues:
        lines.append("index.md is in sync with disk. ✅")
        lines.append("")

    section("Frontmatter / Tags", results["frontmatter"], "Frontmatter and tags look valid. ✅", lambda x: f"- [{x['severity']}] `{x['path']}` — {x['issue']}")
    section("Broken Wikilinks", results["broken_links"], "No broken wikilinks found. ✅", lambda x: f"- `{x['path']}` → `[[{x['link']}]]`")
    section("Orphan Pages", results["orphans"], "No orphan pages found. ✅", lambda x: f"- `{x}`")
    section("Raw Hash Drift", results["raw_hash_drift"], "No raw source hash drift found. ✅", lambda x: f"- `{x}`")
    section("Log Coverage", results["log_coverage"], "No source log coverage issues. ✅", lambda x: f"- `{x['path']}` — {x['title']}")
    return "\n".join(lines).rstrip() + "\n"


def has_errors(results: dict) -> bool:
    if results["index_sync"]["in_index_not_on_disk"] or results["index_sync"]["on_disk_not_in_index"]:
        return True
    if results["broken_links"]:
        return True
    if any(i.get("severity") == "ERROR" for i in results["frontmatter"]):
        return True
    return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run deterministic LLM Wiki health checks")
    parser.add_argument("--save", action="store_true", help="Save report to <wiki>/health-report.md")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    parser.add_argument("--quiet-ok", action="store_true", help="Print nothing if no ERROR-level issues")
    args = parser.parse_args()

    results = run_health()
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        report = format_report(results)
        if not args.quiet_ok or has_errors(results):
            print(report)
        if args.save:
            report_path = WIKI_DIR / "health-report.md"
            report_path.write_text(report, encoding="utf-8")
            print(f"Saved: {display_path(report_path)}")
    raise SystemExit(1 if has_errors(results) else 0)

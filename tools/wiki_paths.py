#!/usr/bin/env python3
"""Shared path helpers for LLM Wiki Agent tools.

The upstream project assumes the wiki lives at ``<repo>/wiki`` and raw sources
live at ``<repo>/raw``. Cody's fork also supports an external wiki directory
(e.g. ``/Users/cody/wiki``) via ``LLM_WIKI_PATH`` or ``WIKI_PATH``.
"""
from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_WIKI_DIR = (REPO_ROOT / "wiki").resolve()


def _env_path(*names: str) -> Path | None:
    for name in names:
        value = os.getenv(name)
        if value:
            return Path(value).expanduser().resolve()
    return None


WIKI_DIR = (_env_path("LLM_WIKI_PATH", "WIKI_PATH") or _DEFAULT_WIKI_DIR).resolve()
USING_EXTERNAL_WIKI = WIKI_DIR != _DEFAULT_WIKI_DIR

RAW_DIR = (
    _env_path("LLM_WIKI_RAW_DIR")
    or ((WIKI_DIR / "raw") if USING_EXTERNAL_WIKI else (REPO_ROOT / "raw"))
).resolve()
GRAPH_DIR = (
    _env_path("LLM_WIKI_GRAPH_DIR")
    or ((WIKI_DIR / "graph") if USING_EXTERNAL_WIKI else (REPO_ROOT / "graph"))
).resolve()

INDEX_FILE = WIKI_DIR / "index.md"
LOG_FILE = WIKI_DIR / "log.md"
OVERVIEW_FILE = WIKI_DIR / "overview.md"


def _first_existing(paths: list[Path], fallback: Path) -> Path:
    for path in paths:
        if path.exists():
            return path
    return fallback


SCHEMA_FILE = _first_existing(
    [
        WIKI_DIR / "AGENTS.md",
        WIKI_DIR / "SCHEMA.md",
        REPO_ROOT / "CLAUDE.md",
        REPO_ROOT / "AGENTS.md",
    ],
    REPO_ROOT / "CLAUDE.md",
)

DEFAULT_CONTENT_DIRS = ("sources", "entities", "concepts", "comparisons", "queries", "syntheses")
META_FILENAMES = {
    "index.md",
    "log.md",
    "lint-report.md",
    "health-report.md",
    "SCHEMA.md",
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
}


def content_dir_names() -> list[str]:
    """Return wiki content directories to scan.

    Override with ``LLM_WIKI_CONTENT_DIRS=entities,concepts,queries``.
    Otherwise use whichever known directories exist. This lets one codebase work
    with both upstream's ``sources/syntheses`` layout and Cody's
    ``comparisons/queries`` layout.
    """
    value = os.getenv("LLM_WIKI_CONTENT_DIRS")
    if value:
        return [x.strip() for x in value.split(",") if x.strip()]
    existing = [name for name in DEFAULT_CONTENT_DIRS if (WIKI_DIR / name).exists()]
    return existing or list(DEFAULT_CONTENT_DIRS)


def iter_wiki_pages(include_overview: bool = True) -> list[Path]:
    """Return agent-owned wiki pages, excluding raw sources and meta files."""
    pages: list[Path] = []
    seen: set[Path] = set()

    if include_overview and OVERVIEW_FILE.exists():
        pages.append(OVERVIEW_FILE)
        seen.add(OVERVIEW_FILE.resolve())

    for dirname in content_dir_names():
        base = WIKI_DIR / dirname
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.md")):
            resolved = path.resolve()
            if path.name in META_FILENAMES or resolved in seen:
                continue
            pages.append(path)
            seen.add(resolved)
    return pages


def wiki_id(path: Path) -> str:
    """Graph/page id relative to the wiki root, without .md."""
    return path.resolve().relative_to(WIKI_DIR).as_posix().removesuffix(".md")


def display_path(path: Path) -> str:
    """Stable human-readable path for repo-local and external wiki files."""
    path = Path(path).resolve()
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        pass
    try:
        return "$WIKI/" + str(path.relative_to(WIKI_DIR))
    except ValueError:
        return str(path)


def normalize_link_target(link: str) -> str:
    """Normalize a [[wikilink]] target for lookup."""
    # Drop aliases and anchors: [[page#section|label]] -> page
    link = link.split("|", 1)[0].split("#", 1)[0].strip()
    if link.endswith(".md"):
        link = link[:-3]
    return link.strip("/")


def page_lookup(pages: list[Path] | None = None) -> dict[str, Path]:
    """Map common link forms to page paths."""
    pages = pages or iter_wiki_pages(include_overview=True)
    lookup: dict[str, Path] = {}
    for path in pages:
        rel = wiki_id(path)
        keys = {rel, rel.lower(), path.stem, path.stem.lower()}
        for key in keys:
            lookup.setdefault(key, path)
    return lookup


def resolve_wikilink(link: str, pages: list[Path] | None = None) -> Path | None:
    target = normalize_link_target(link)
    lookup = page_lookup(pages)
    return lookup.get(target) or lookup.get(target.lower()) or lookup.get(Path(target).stem.lower())

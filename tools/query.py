#!/usr/bin/env python3
"""Query the LLM Wiki.

Supports upstream in-repo wiki and external wiki selected with
``LLM_WIKI_PATH``/``WIKI_PATH``. Uses deterministic index/filename matching
first, then falls back to an LLM page-selection call if configured.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from datetime import date

from wiki_paths import (
    WIKI_DIR,
    INDEX_FILE,
    LOG_FILE,
    SCHEMA_FILE,
    GRAPH_DIR,
    display_path,
    iter_wiki_pages,
    resolve_wikilink,
    wiki_id,
)


def read_file(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def write_file(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    print(f"  saved: {display_path(path)}")


def call_llm(prompt: str, model_env: str, default_model: str, max_tokens: int = 4096) -> str:
    try:
        from litellm import completion
    except ImportError:
        print("Error: litellm not installed. Run: pip install litellm")
        sys.exit(1)

    model = os.getenv(model_env, default_model)
    response = completion(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=max_tokens,
    )
    return response.choices[0].message.content


def index_entries(index_content: str) -> list[tuple[str, str]]:
    """Return (title, target) pairs from markdown links and [[wikilinks]]."""
    entries: list[tuple[str, str]] = []
    entries.extend(re.findall(r"\[([^\]]+)\]\(([^)]+\.md)\)", index_content))
    for target in re.findall(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]", index_content):
        entries.append((Path(target).stem, target))
    # Deduplicate while preserving order.
    seen: set[tuple[str, str]] = set()
    unique: list[tuple[str, str]] = []
    for title, target in entries:
        key = (title.lower(), target.lower())
        if key not in seen:
            seen.add(key)
            unique.append((title, target))
    return unique


def title_matches_question(title: str, question: str) -> bool:
    title_lower = title.lower()
    q = question.lower()
    if title_lower in q:
        return True
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in title)
    if has_cjk:
        return any(
            title_lower[j:j + 2] in q
            for j in range(len(title_lower) - 1)
            if any("\u4e00" <= c <= "\u9fff" for c in title_lower[j:j + 2])
        )
    return any(word in q for word in re.split(r"\W+", title_lower) if len(word) > 2)


def resolve_index_target(target: str) -> Path | None:
    if target.endswith(".md"):
        path = WIKI_DIR / target
        return path if path.exists() else None
    return resolve_wikilink(target)


def add_graph_neighbors(relevant: list[Path]) -> list[Path]:
    graph_json = GRAPH_DIR / "graph.json"
    if not graph_json.exists() or not relevant:
        return relevant
    try:
        graph_data = json.loads(graph_json.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return relevant

    page_ids = {wiki_id(p) for p in relevant}
    neighbors: set[str] = set()
    for edge in graph_data.get("edges", []):
        if edge.get("confidence", 0) < 0.7:
            continue
        src, dst = edge.get("from"), edge.get("to")
        if src in page_ids:
            neighbors.add(dst)
        elif dst in page_ids:
            neighbors.add(src)
    for nid in neighbors:
        path = WIKI_DIR / f"{nid}.md"
        if path.exists() and path not in relevant:
            relevant.append(path)
    return relevant


def find_relevant_pages(question: str, index_content: str) -> list[Path]:
    relevant: list[Path] = []
    for title, target in index_entries(index_content):
        if title_matches_question(title, question) or title_matches_question(Path(target).stem, question):
            path = resolve_index_target(target)
            if path and path not in relevant:
                relevant.append(path)

    # Fallback: scan filenames and titles across all pages.
    if not relevant:
        for path in iter_wiki_pages(include_overview=False):
            text = read_file(path)[:500]
            title_match = re.search(r"^title:\s*[\"']?(.+?)[\"']?\s*$", text, re.MULTILINE)
            candidates = [path.stem, title_match.group(1) if title_match else ""]
            if any(c and title_matches_question(c, question) for c in candidates):
                relevant.append(path)

    relevant = add_graph_neighbors(relevant)

    overview = WIKI_DIR / "overview.md"
    if overview.exists() and overview not in relevant:
        relevant.insert(0, overview)
    return relevant[:15]


def append_log(entry: str):
    existing = read_file(LOG_FILE)
    LOG_FILE.write_text(entry.strip() + "\n\n" + existing, encoding="utf-8")


def query(question: str, save_path: str | None = None):
    today = date.today().isoformat()
    index_content = read_file(INDEX_FILE)
    if not index_content:
        print(f"Wiki index not found or empty: {display_path(INDEX_FILE)}")
        sys.exit(1)

    relevant_pages = find_relevant_pages(question, index_content)

    if not relevant_pages or (len(relevant_pages) == 1 and relevant_pages[0].name == "overview.md"):
        print("  selecting relevant pages via API...")
        prompt = (
            f"Given this wiki index:\n\n{index_content}\n\n"
            f"Which pages are most relevant to answering: {question!r}?\n\n"
            "Return ONLY a JSON array of relative file paths or wikilink names. Maximum 10 pages."
        )
        raw = call_llm(prompt, "LLM_MODEL_FAST", "claude-3-5-haiku-latest", max_tokens=512).strip()
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        try:
            targets = json.loads(raw)
            relevant_pages = []
            for target in targets:
                path = resolve_index_target(str(target))
                if path and path not in relevant_pages:
                    relevant_pages.append(path)
        except (json.JSONDecodeError, TypeError):
            pass

    pages_context = ""
    for path in relevant_pages:
        pages_context += f"\n\n### {display_path(path)}\n{read_file(path)}"
    if not pages_context:
        pages_context = f"\n\n### {display_path(INDEX_FILE)}\n{index_content}"

    schema = read_file(SCHEMA_FILE)
    print(f"  synthesizing answer from {len(relevant_pages)} pages...")
    prompt = f"""You are querying an LLM Wiki to answer a question. Use the wiki pages below to synthesize a thorough answer. Cite sources using [[PageName]] wikilink syntax.

Schema:
{schema}

Wiki pages:
{pages_context}

Question: {question}

Write a well-structured markdown answer with headers, bullets, and [[wikilink]] citations. At the end, add a ## Sources section listing the pages you drew from.
"""
    answer = call_llm(prompt, "LLM_MODEL", "claude-3-5-sonnet-latest", max_tokens=4096)
    print("\n" + "=" * 60)
    print(answer)
    print("=" * 60)

    if save_path is not None:
        if save_path == "":
            slug = input("\nSave as (slug, e.g. 'my-analysis'): ").strip()
            if not slug:
                print("Skipping save.")
                return
            save_path = f"syntheses/{slug}.md"

        full_save_path = WIKI_DIR / save_path
        frontmatter = f"""---
title: "{question[:80]}"
type: synthesis
tags: []
sources: []
last_updated: {today}
---

"""
        write_file(full_save_path, frontmatter + answer)

        index = read_file(INDEX_FILE)
        entry = f"- [{question[:60]}]({save_path}) — synthesis"
        if "## Syntheses" in index:
            index = index.replace("## Syntheses\n", f"## Syntheses\n{entry}\n")
        elif "## Queries" in index:
            index = index.replace("## Queries\n", f"## Queries\n{entry}\n")
        else:
            index += f"\n## Syntheses\n{entry}\n"
        INDEX_FILE.write_text(index, encoding="utf-8")
        print(f"  indexed: {save_path}")

    append_log(
        f"## [{today}] query | {question[:80]}\n\n"
        f"Synthesized answer from {len(relevant_pages)} pages."
        + (f" Saved to {save_path}." if save_path else "")
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Query the LLM Wiki")
    parser.add_argument("question", help="Question to ask the wiki")
    parser.add_argument("--save", nargs="?", const="", default=None, help="Save answer to wiki (optionally specify path)")
    args = parser.parse_args()
    query(args.question, args.save)

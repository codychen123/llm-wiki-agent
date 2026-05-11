#!/usr/bin/env python3
from __future__ import annotations
"""Lint the LLM Wiki for structural and semantic quality issues."""

import argparse
import json
import os
import re
import statistics
import sys
from pathlib import Path
from collections import defaultdict
from datetime import date

from wiki_paths import (
    WIKI_DIR,
    GRAPH_DIR,
    LOG_FILE,
    SCHEMA_FILE,
    display_path,
    iter_wiki_pages,
    resolve_wikilink,
    wiki_id,
)

GRAPH_JSON = GRAPH_DIR / "graph.json"


def read_file(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def call_llm(prompt: str, model_env: str, default_model: str, max_tokens: int = 4096) -> str:
    try:
        from litellm import completion
    except ImportError:
        print("Error: litellm not installed. Run: pip install litellm")
        sys.exit(1)
    model = os.getenv(model_env, default_model)
    response = completion(model=model, messages=[{"role": "user", "content": prompt}], max_tokens=max_tokens)
    return response.choices[0].message.content


def all_wiki_pages() -> list[Path]:
    return iter_wiki_pages(include_overview=True)


def extract_wikilinks(content: str) -> list[str]:
    return re.findall(r"\[\[([^\]]+)\]\]", content)


def page_name_to_path(name: str) -> list[Path]:
    path = resolve_wikilink(name)
    return [path] if path else []


def find_orphans(pages: list[Path]) -> list[Path]:
    inbound = defaultdict(int)
    for page in pages:
        for link in extract_wikilinks(read_file(page)):
            for resolved in page_name_to_path(link):
                inbound[resolved.resolve()] += 1
    return [p for p in pages if inbound[p.resolve()] == 0 and p.name != "overview.md"]


def find_broken_links(pages: list[Path]) -> list[tuple[Path, str]]:
    broken = []
    for page in pages:
        for link in extract_wikilinks(read_file(page)):
            if not page_name_to_path(link):
                broken.append((page, link))
    return broken


def find_missing_entities(pages: list[Path]) -> list[str]:
    mention_counts: dict[str, int] = defaultdict(int)
    existing_pages = {p.stem.lower() for p in pages} | {wiki_id(p).lower() for p in pages}
    for page in pages:
        for link in extract_wikilinks(read_file(page)):
            key = link.split("|", 1)[0].split("#", 1)[0].strip()
            if key.lower() not in existing_pages and Path(key).stem.lower() not in existing_pages:
                mention_counts[key] += 1
    return [name for name, count in mention_counts.items() if count >= 3]


def check_link_density(pages: list[Path], min_outbound: int = 2) -> list[dict]:
    results = []
    for page in pages:
        if page.name == "overview.md":
            continue
        links = {link.split("|", 1)[0].split("#", 1)[0].strip().lower() for link in extract_wikilinks(read_file(page))}
        if len(links) < min_outbound:
            results.append({"path": display_path(page), "outbound_links": len(links), "links": sorted(links)})
    return sorted(results, key=lambda x: x["outbound_links"])


# ── Graph-aware checks ──────────────────────────────────────────────

def load_graph_data() -> dict | None:
    if not GRAPH_JSON.exists():
        return None
    try:
        return json.loads(GRAPH_JSON.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, IOError):
        print("  [warn] graph.json is corrupted — skipping graph-aware checks")
        return None


def _build_degree_map(graph_data: dict) -> dict[str, int]:
    degrees: dict[str, int] = {node["id"]: 0 for node in graph_data.get("nodes", [])}
    for edge in graph_data.get("edges", []):
        degrees[edge["from"]] = degrees.get(edge["from"], 0) + 1
        degrees[edge["to"]] = degrees.get(edge["to"], 0) + 1
    return degrees


def _build_community_map(graph_data: dict) -> dict[str, int]:
    return {node["id"]: node.get("group", -1) for node in graph_data.get("nodes", [])}


def check_hub_stubs(graph_data: dict, pages: list[Path], min_content_chars: int = 500) -> list[dict]:
    degrees = _build_degree_map(graph_data)
    deg_values = list(degrees.values())
    if len(deg_values) < 2:
        return []
    threshold = statistics.mean(deg_values) + 2 * statistics.stdev(deg_values)
    node_to_path = {wiki_id(p): p for p in pages}
    results = []
    for node_id, deg in degrees.items():
        if deg <= threshold:
            continue
        path = node_to_path.get(node_id)
        if not path:
            continue
        content_len = len(read_file(path))
        if content_len < min_content_chars:
            results.append({"node_id": node_id, "degree": deg, "content_len": content_len, "path": display_path(path)})
    return sorted(results, key=lambda x: x["degree"], reverse=True)


def check_fragile_bridges(graph_data: dict) -> list[dict]:
    comm_map = _build_community_map(graph_data)
    cross_comm: dict[tuple[int, int], list[dict]] = {}
    for edge in graph_data.get("edges", []):
        ca = comm_map.get(edge["from"], -1)
        cb = comm_map.get(edge["to"], -1)
        if ca < 0 or cb < 0 or ca == cb:
            continue
        key = (min(ca, cb), max(ca, cb))
        cross_comm.setdefault(key, []).append(edge)
    return [
        {"comm_a": pair[0], "comm_b": pair[1], "bridge_from": edges[0]["from"], "bridge_to": edges[0]["to"]}
        for pair, edges in sorted(cross_comm.items()) if len(edges) == 1
    ]


def check_isolated_communities(graph_data: dict) -> list[dict]:
    comm_map = _build_community_map(graph_data)
    comm_members: dict[int, list[str]] = {}
    for node_id, comm_id in comm_map.items():
        if comm_id >= 0:
            comm_members.setdefault(comm_id, []).append(node_id)
    has_external = set()
    for edge in graph_data.get("edges", []):
        ca = comm_map.get(edge["from"], -1)
        cb = comm_map.get(edge["to"], -1)
        if ca >= 0 and cb >= 0 and ca != cb:
            has_external.add(ca); has_external.add(cb)
    return [
        {"community_id": cid, "node_count": len(members), "members": members[:10]}
        for cid, members in sorted(comm_members.items())
        if len(members) >= 2 and cid not in has_external
    ]


def run_lint(skip_semantic: bool = False):
    pages = all_wiki_pages()
    today = date.today().isoformat()
    if not pages:
        print("Wiki is empty. Nothing to lint.")
        return ""

    print(f"Linting {len(pages)} wiki pages...")
    orphans = find_orphans(pages)
    broken = find_broken_links(pages)
    missing_entities = find_missing_entities(pages)
    sparse_pages = check_link_density(pages)

    print(f"  orphans: {len(orphans)}")
    print(f"  broken links: {len(broken)}")
    print(f"  missing entity pages: {len(missing_entities)}")
    print(f"  sparse pages (< 2 outbound links): {len(sparse_pages)}")

    graph_data = load_graph_data()
    hub_stubs: list[dict] = []
    fragile_bridges: list[dict] = []
    isolated_comms: list[dict] = []
    if graph_data and graph_data.get("nodes") and graph_data.get("edges"):
        print("  running graph-aware checks...")
        hub_stubs = check_hub_stubs(graph_data, pages)
        fragile_bridges = check_fragile_bridges(graph_data)
        isolated_comms = check_isolated_communities(graph_data)
        print(f"    hub stubs: {len(hub_stubs)}")
        print(f"    fragile bridges: {len(fragile_bridges)}")
        print(f"    isolated communities: {len(isolated_comms)}")
    elif graph_data:
        print("  [skip] graph.json has no data — skipping graph-aware checks")
    else:
        print("  [skip] no graph.json — run build_graph.py first for graph-aware checks")

    semantic_report = "Semantic lint skipped (--no-semantic)."
    if not skip_semantic:
        sample = pages[:20]
        pages_context = ""
        for page in sample:
            pages_context += f"\n\n### {display_path(page)}\n{read_file(page)[:1500]}"
        print("  running semantic lint via API...")
        prompt = f"""You are linting an LLM Wiki. Review the pages below and identify:
1. Contradictions between pages (claims that conflict)
2. Stale content (summaries that newer sources have superseded)
3. Data gaps (important questions the wiki can't answer — suggest specific sources to find)
4. Concepts mentioned but lacking depth

Schema:
{read_file(SCHEMA_FILE)}

Wiki pages (sample of {len(sample)} pages):
{pages_context}

Return a markdown lint report with these sections:
## Contradictions
## Stale Content
## Data Gaps & Suggested Sources
## Concepts Needing More Depth

Be specific — name the exact pages and claims involved.
"""
        semantic_report = call_llm(prompt, "LLM_MODEL", "claude-3-5-sonnet-latest", max_tokens=3000)

    report_lines = [
        f"# Wiki Lint Report — {today}",
        "",
        f"Wiki: `{WIKI_DIR}`",
        f"Scanned {len(pages)} pages.",
        "",
        "## Structural Issues",
        "",
    ]

    if orphans:
        report_lines.append("### Orphan Pages (no inbound links)")
        report_lines.extend(f"- `{display_path(p)}`" for p in orphans)
        report_lines.append("")
    if broken:
        report_lines.append("### Broken Wikilinks")
        report_lines.extend(f"- `{display_path(page)}` links to `[[{link}]]` — not found" for page, link in broken)
        report_lines.append("")
    if missing_entities:
        report_lines.append("### Missing Entity Pages (mentioned 3+ times but no page)")
        report_lines.extend(f"- `[[{name}]]`" for name in missing_entities)
        report_lines.append("")
    if sparse_pages:
        report_lines.append(f"### Sparse Pages — Low Outbound Link Density ({len(sparse_pages)} pages)")
        report_lines.append("| Page | Outbound Links | Existing Links |")
        report_lines.append("|---|---|---|")
        for sp in sparse_pages:
            existing = ", ".join(f"`[[{l}]]`" for l in sp["links"]) if sp["links"] else "—"
            report_lines.append(f"| `{sp['path']}` | {sp['outbound_links']} | {existing} |")
        report_lines.append("")
    if not orphans and not broken and not missing_entities and not sparse_pages:
        report_lines.append("No structural issues found.\n")

    report_lines.extend(["## Graph-Aware Issues", ""])
    if not graph_data:
        report_lines.append("> [!tip]\n> Graph-aware checks were skipped. Run `python tools/build_graph.py --no-infer` first, then re-run lint.\n")
    elif not graph_data.get("nodes") or not graph_data.get("edges"):
        report_lines.append("> [!tip]\n> Graph data is empty. Ingest sources and run `python tools/build_graph.py` to populate.\n")
    else:
        report_lines.append(f"### Hub Pages with Insufficient Content ({len(hub_stubs)} pages)")
        if hub_stubs:
            report_lines.append("| Page | Degree | Content Length | Status |")
            report_lines.append("|---|---|---|---|")
            for hs in hub_stubs:
                status = "🔴 stub" if hs["content_len"] < 250 else "🟡 thin"
                report_lines.append(f"| `{hs['path']}` | {hs['degree']} | {hs['content_len']} chars | {status} |")
        else:
            report_lines.append("No hub stubs detected.")
        report_lines.append("")
        report_lines.append(f"### Fragile Bridges ({len(fragile_bridges)} community pairs)")
        if fragile_bridges:
            report_lines.extend(f"- Community {fb['comm_a']} ↔ Community {fb['comm_b']} via `{fb['bridge_from']}` → `{fb['bridge_to']}`" for fb in fragile_bridges)
        else:
            report_lines.append("No fragile bridges.")
        report_lines.append("")
        report_lines.append(f"### Isolated Communities ({len(isolated_comms)} communities)")
        if isolated_comms:
            report_lines.append("| Community | Nodes | Members |")
            report_lines.append("|---|---|---|")
            for ic in isolated_comms:
                members_str = ", ".join(ic["members"][:5]) + (", …" if ic["node_count"] > 5 else "")
                report_lines.append(f"| {ic['community_id']} | {ic['node_count']} | {members_str} |")
        else:
            report_lines.append("No isolated communities.")
        report_lines.append("")

    report_lines.extend(["---", "", semantic_report])
    report = "\n".join(report_lines)
    print("\n" + report)
    return report


def append_log(entry: str):
    existing = read_file(LOG_FILE)
    LOG_FILE.write_text(entry.strip() + "\n\n" + existing, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Lint the LLM Wiki")
    parser.add_argument("--save", action="store_true", help="Save lint report to wiki/lint-report.md")
    parser.add_argument("--no-semantic", action="store_true", help="Skip LLM-powered semantic lint")
    args = parser.parse_args()
    report = run_lint(skip_semantic=args.no_semantic)
    if args.save and report:
        report_path = WIKI_DIR / "lint-report.md"
        report_path.write_text(report, encoding="utf-8")
        print(f"\nSaved: {display_path(report_path)}")
    append_log(f"## [{date.today().isoformat()}] lint | Wiki health check\n\nRan lint. See lint-report.md for details.")

# Cody Personal Wiki Adaptation

This branch/fork keeps the upstream `SamurAIGPT/llm-wiki-agent` idea, but makes the tools usable as a companion toolkit for Cody's existing Markdown wiki at `/Users/cody/wiki`.

## What changed

- Added `tools/wiki_paths.py` as a shared path layer.
- Tools now support an external wiki via `LLM_WIKI_PATH` or `WIKI_PATH`.
- Graph/cache output can live inside the external wiki (`$WIKI/graph`) instead of the repo checkout.
- Health/lint/query/graph tools understand both layouts:
  - upstream: `wiki/sources`, `wiki/syntheses`
  - Cody wiki: `entities`, `concepts`, `comparisons`, `queries`, `raw`
- `tools/health.py` now performs deterministic checks for Cody-style frontmatter, index sync, broken wikilinks, orphan pages, and raw source hash drift.
- `tools/lint.py` has `--no-semantic` for cheap local structural linting.

## Usage with Cody's wiki

```bash
cd /Users/cody/work/llm-wiki-agent
LLM_WIKI_PATH=/Users/cody/wiki python3 tools/health.py
LLM_WIKI_PATH=/Users/cody/wiki python3 tools/build_graph.py --no-infer
LLM_WIKI_PATH=/Users/cody/wiki python3 tools/lint.py --no-semantic
```

For shell convenience:

```bash
export LLM_WIKI_PATH=/Users/cody/wiki
```

## Current verification

Verified on 2026-05-11:

```text
python3 -m py_compile tools/wiki_paths.py tools/health.py tools/ingest.py tools/query.py tools/refresh.py tools/heal.py tools/lint.py tools/build_graph.py tools/pdf2md.py

LLM_WIKI_PATH=/Users/cody/wiki python3 tools/health.py --json
# total_pages=7, index_issues=0, broken_links=0, orphans=1

LLM_WIKI_PATH=/Users/cody/wiki python3 tools/build_graph.py --no-infer
# 7 nodes, 16 edges written to /Users/cody/wiki/graph/

LLM_WIKI_PATH=/Users/cody/wiki python3 tools/lint.py --no-semantic
# only current structural note: queries/wiki-operating-model-for-hermes-openclaw.md has no inbound links
```

## GitHub auth / fork note

Local work is committed on branch `cody/personal-wiki-adaptation`.
Remote fork target is configured as:

```text
origin git@github.com:codychen123/llm-wiki-agent.git
upstream https://github.com/SamurAIGPT/llm-wiki-agent.git
```

The GitHub SSH key authenticates as `codychen123`, but the fork repo did not exist at the time of setup. Create/fork `codychen123/llm-wiki-agent`, then push:

```bash
cd /Users/cody/work/llm-wiki-agent
git push -u origin cody/personal-wiki-adaptation
```

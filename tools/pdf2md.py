#!/usr/bin/env python3
"""Convert PDF or arXiv sources to Markdown for the raw/ directory."""
from __future__ import annotations

import argparse
import importlib
import re
import subprocess
import sys
from pathlib import Path

from wiki_paths import REPO_ROOT, RAW_DIR, display_path

DEFAULT_OUTPUT_DIR = RAW_DIR / "papers"

ARXIV_PATTERNS = [
    re.compile(r"^(\d{4}\.\d{4,5})(v\d+)?$"),
    re.compile(r"arxiv\.org/abs/(\d{4}\.\d{4,5})(v\d+)?"),
    re.compile(r"arxiv\.org/pdf/(\d{4}\.\d{4,5})(v\d+)?"),
]


def extract_arxiv_id(source: str) -> str | None:
    for pattern in ARXIV_PATTERNS:
        match = pattern.search(source)
        if match:
            return match.group(1)
    return None


def check_dependency(package: str) -> bool:
    try:
        importlib.import_module(package)
        return True
    except ImportError:
        return False


def install_hint(pip_name: str) -> str:
    return f"  Install with: pip install {pip_name}"


def convert_arxiv(arxiv_id: str, output: Path) -> Path:
    pip_name = "arxiv2markdown"
    if not check_dependency("arxiv2md"):
        print(f"Error: arxiv2md not installed.\n{install_hint(pip_name)}")
        sys.exit(1)
    output.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["arxiv2md", arxiv_id, "-o", str(output)]
    print(f"  Running: {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"Error: arxiv2md failed:\n{result.stderr}")
        sys.exit(1)
    print(f"  ✓ Converted arXiv {arxiv_id} → {display_path(output)}")
    return output


def convert_marker(pdf_path: Path, output: Path) -> Path:
    pip_name = "marker-pdf"
    if not check_dependency("marker"):
        print(f"Error: marker not installed.\n{install_hint(pip_name)}")
        sys.exit(1)
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = output.parent / f".marker_tmp_{output.stem}"
    cmd = ["marker_single", str(pdf_path), "--output_dir", str(tmp_dir)]
    print(f"  Running: {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"Error: marker failed:\n{result.stderr}")
        sys.exit(1)
    md_files = list(tmp_dir.rglob("*.md"))
    if not md_files:
        print("Error: marker produced no markdown output.")
        sys.exit(1)
    md_files[0].rename(output)
    import shutil
    shutil.rmtree(tmp_dir, ignore_errors=True)
    print(f"  ✓ Converted {pdf_path.name} → {display_path(output)}")
    return output


def convert_pymupdf(pdf_path: Path, output: Path) -> Path:
    pip_name = "pymupdf4llm"
    if not check_dependency("pymupdf4llm"):
        print(f"Error: pymupdf4llm not installed.\n{install_hint(pip_name)}")
        sys.exit(1)
    import pymupdf4llm
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(pymupdf4llm.to_markdown(str(pdf_path)), encoding="utf-8")
    print(f"  ✓ Converted {pdf_path.name} → {display_path(output)}")
    return output


BACKENDS = {"arxiv2md": convert_arxiv, "marker": convert_marker, "pymupdf4llm": convert_pymupdf}


def slugify(name: str) -> str:
    name = Path(name).stem if "." in name else name
    name = re.sub(r"[^\w\s-]", "", name.lower())
    return re.sub(r"[\s_]+", "-", name).strip("-")


def resolve_output(source: str, arxiv_id: str | None, output_arg: str | None) -> Path:
    if output_arg:
        path = Path(output_arg)
        if path.is_absolute():
            return path
        parts = path.parts
        if parts and parts[0] == "raw":
            return RAW_DIR.joinpath(*parts[1:])
        return REPO_ROOT / path
    slug = slugify(arxiv_id or Path(source).stem)
    return DEFAULT_OUTPUT_DIR / f"{slug}.md"


def main():
    parser = argparse.ArgumentParser(description="Convert PDF/arXiv to Markdown for raw/")
    parser.add_argument("input", help="arXiv ID, arXiv URL, or path to a PDF file")
    parser.add_argument("-o", "--output", help="Output .md path (default: raw/papers/<slug>.md)")
    parser.add_argument("-b", "--backend", choices=["auto", "arxiv2md", "marker", "pymupdf4llm"], default="auto")
    args = parser.parse_args()

    arxiv_id = extract_arxiv_id(args.input)
    output = resolve_output(args.input, arxiv_id, args.output)
    backend = args.backend

    print("\npdf2md — LLM Wiki Agent")
    print(f"  Input:   {args.input}")
    print(f"  Output:  {display_path(output)}")

    if backend == "auto":
        if arxiv_id:
            backend = "arxiv2md"
        elif check_dependency("marker"):
            backend = "marker"
        elif check_dependency("pymupdf4llm"):
            backend = "pymupdf4llm"
        else:
            print("\nError: No conversion backend found.")
            print("Install one of:")
            print("  pip install arxiv2markdown   # for arXiv papers")
            print("  pip install marker-pdf       # for complex PDFs")
            print("  pip install pymupdf4llm      # for simple/fast PDF conversion")
            sys.exit(1)

    print(f"  Backend: {backend}\n")
    if backend == "arxiv2md":
        if not arxiv_id:
            print("Error: arxiv2md backend requires an arXiv ID or URL.")
            sys.exit(1)
        convert_arxiv(arxiv_id, output)
    else:
        pdf_path = Path(args.input)
        if not pdf_path.exists():
            print(f"Error: file not found: {args.input}")
            sys.exit(1)
        BACKENDS[backend](pdf_path, output)

    print("\nDone. Now ingest with:")
    print(f"  python tools/ingest.py {display_path(output)}")


if __name__ == "__main__":
    main()

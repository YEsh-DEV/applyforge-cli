"""CLI inspector for deterministic PDF text, layout, overflow, and PNG visual rendering.

Usage:
    python skills/applyforge/scripts/inspect_pdf.py --pdf resume.pdf --source-md resume.md --render-dir ./qa_pages
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from core.ats_validation import inspect_pdf_visual_layout


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="inspect_pdf.py",
        description="Inspect a generated PDF for ATS readability, layout/widows, blank pages, clipping, and render PNG pages for visual review.",
    )
    parser.add_argument("--pdf", type=Path, required=True, help="Path to generated PDF file.")
    parser.add_argument("--source-md", type=Path, default=None, help="Optional Markdown source to check keyword survival.")
    parser.add_argument(
        "--render-dir",
        type=Path,
        default=None,
        help="Directory to write page PNGs via pdftoppm for mandatory visual inspection.",
    )
    parser.add_argument("--max-pages", type=int, default=2, help="Expected maximum page count (default: 2).")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    source_text = args.source_md.read_text(encoding="utf-8") if args.source_md and args.source_md.is_file() else ""
    report = inspect_pdf_visual_layout(
        args.pdf,
        source_markdown=source_text,
        render_dir=args.render_dir,
        max_pages=args.max_pages,
    )
    print(json.dumps(report.model_dump(mode="json"), indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Create or extend eval/labels.jsonl with a draft row for every downloaded product.

Run from the repo root:   python scripts/make_drafts.py

Existing rows (checked or not) are never changed or removed; only new products are added.
Judgement fields (photo_quality, gold_vegetarian, off_text_wrong) are left empty for the owner.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from can_i_eat_this.config import DEFAULT_CONFIG_PATH, load_config
from can_i_eat_this.evalset.labels import LabelsError, make_drafts

ROOT = DEFAULT_CONFIG_PATH.parent


def _repo_path(path: Path) -> Path:
    return path if path.is_absolute() else ROOT / path


def main(argv: list[str] | None = None) -> int:
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    default_products = _repo_path(config.data.raw_dir) / "products.jsonl"
    parser.add_argument("--products", type=Path, default=default_products)
    parser.add_argument("--labels", type=Path, default=_repo_path(config.eval.labels_path))
    args = parser.parse_args(argv)
    try:
        result = make_drafts(args.products, args.labels)
    except LabelsError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"{args.labels}: added {result.added} draft rows, kept {result.kept} existing rows.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

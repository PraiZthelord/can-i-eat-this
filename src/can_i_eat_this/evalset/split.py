"""The dev/test split of the eval set, with a hash of every test row.

The test split is meant to be used once, after tuning on dev. The hashes make any later edit to a
test row detectable (`--verify`). The split is stratified by gold_vegetarian and photo_quality so
both halves have a similar mix.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sys
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from can_i_eat_this.config import DEFAULT_CONFIG_PATH, ConfigError, load_config
from can_i_eat_this.evalset.labels import LabelRow, LabelsError, load_rows

MIN_ROWS = 80


class SplitError(Exception):
    """The split cannot be made, or a split file is invalid."""


class Stratum(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gold_vegetarian: str
    photo_quality: str
    dev: int
    test: int


class SplitFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seed: int
    dev_fraction: float
    dev: list[str]
    test: list[str]
    test_hashes: dict[str, str]  # barcode -> SHA-256 of the canonical test row
    strata: list[Stratum]

    @model_validator(mode="after")
    def _consistent(self) -> SplitFile:
        if set(self.dev) & set(self.test):
            raise ValueError("dev and test overlap")
        if set(self.test_hashes) != set(self.test):
            raise ValueError("test_hashes must cover exactly the test rows")
        return self


def eligible_rows(rows: list[LabelRow]) -> list[LabelRow]:
    return [r for r in rows if r.checked_by_owner and r.photo_quality != "not_ingredients"]


def row_hash(row: LabelRow) -> str:
    canonical = json.dumps(
        row.model_dump(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def make_split(
    rows: list[LabelRow],
    dev_fraction: float = 0.6,
    seed: int = 42,
    min_rows: int = MIN_ROWS,
) -> SplitFile:
    if not 0 < dev_fraction < 1:
        raise SplitError(f"dev_fraction must be between 0 and 1, got {dev_fraction}")
    chosen = sorted(eligible_rows(rows), key=lambda r: r.barcode)
    if len(chosen) < min_rows:
        raise SplitError(
            f"Need at least {min_rows} rows checked by the owner (excluding not_ingredients); "
            f"found {len(chosen)}."
        )
    if len({r.barcode for r in chosen}) != len(chosen):
        raise SplitError("Duplicate barcodes in the labels file.")

    strata: dict[tuple[str, str], list[str]] = defaultdict(list)
    for row in chosen:
        strata[(row.gold_vegetarian or "", row.photo_quality or "")].append(row.barcode)
    keys = sorted(strata)

    # Largest-remainder allocation: each stratum gets floor(share) dev rows, and the leftover
    # dev rows go to the strata with the biggest fractional part, so the overall split is exact.
    total_dev = int(dev_fraction * len(chosen) + 0.5)
    dev_counts = {k: math.floor(dev_fraction * len(strata[k])) for k in keys}
    leftover = total_dev - sum(dev_counts.values())
    by_remainder = sorted(
        keys, key=lambda k: (-(dev_fraction * len(strata[k]) - dev_counts[k]), k)
    )
    for key in by_remainder:
        if leftover <= 0:
            break
        if dev_counts[key] < len(strata[key]):
            dev_counts[key] += 1
            leftover -= 1

    rng = random.Random(seed)
    dev: list[str] = []
    test: list[str] = []
    for key in keys:
        shuffled = list(strata[key])
        rng.shuffle(shuffled)
        dev.extend(shuffled[: dev_counts[key]])
        test.extend(shuffled[dev_counts[key] :])

    by_code = {r.barcode: r for r in chosen}
    test = sorted(test)
    return SplitFile(
        seed=seed,
        dev_fraction=dev_fraction,
        dev=sorted(dev),
        test=test,
        test_hashes={code: row_hash(by_code[code]) for code in test},
        strata=[
            Stratum(
                gold_vegetarian=k[0],
                photo_quality=k[1],
                dev=dev_counts[k],
                test=len(strata[k]) - dev_counts[k],
            )
            for k in keys
        ],
    )


def changed_test_rows(split: SplitFile, rows: list[LabelRow]) -> list[str]:
    """Barcodes of test rows that were edited, unchecked or removed since the split was made."""
    by_code = {r.barcode: r for r in rows}
    changed = []
    for code in split.test:
        row = by_code.get(code)
        if row is None or row_hash(row) != split.test_hashes[code]:
            changed.append(code)
    return changed


def load_split(path: Path | str) -> SplitFile:
    path = Path(path)
    if not path.is_file():
        raise SplitError(f"Split file not found: {path}")
    try:
        return SplitFile.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as exc:
        raise SplitError(f"Invalid split file {path}:\n{exc}") from exc


def write_split(path: Path | str, split: SplitFile) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    text = json.dumps(split.model_dump(), indent=2, ensure_ascii=False) + "\n"
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def _repo_path(path: Path) -> Path:
    return path if path.is_absolute() else DEFAULT_CONFIG_PATH.parent / path


def main(argv: list[str] | None = None) -> int:
    try:
        eval_cfg = load_config().eval
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 1
    parser = argparse.ArgumentParser(description="Make (or verify) the eval dev/test split.")
    parser.add_argument("--labels", type=Path, default=_repo_path(eval_cfg.labels_path))
    parser.add_argument("--split", type=Path, default=_repo_path(eval_cfg.split_path))
    parser.add_argument("--seed", type=int, default=eval_cfg.seed)
    parser.add_argument("--dev-fraction", type=float, default=eval_cfg.dev_fraction)
    parser.add_argument("--force", action="store_true", help="overwrite an existing split file")
    parser.add_argument("--verify", action="store_true", help="check test rows against hashes")
    args = parser.parse_args(argv)

    try:
        rows = load_rows(args.labels)
        if args.verify:
            changed = changed_test_rows(load_split(args.split), rows)
            if changed:
                message = "Test rows changed since the split was made: " + ", ".join(changed)
                print(message, file=sys.stderr)
                return 1
            print("All test rows match their hashes.")
            return 0
        if args.split.exists() and not args.force:
            print(
                f"{args.split} already exists. The test split is meant to stay fixed; "
                "pass --force only if you really want a new one.",
                file=sys.stderr,
            )
            return 1
        split = make_split(rows, dev_fraction=args.dev_fraction, seed=args.seed)
    except (SplitError, LabelsError) as exc:
        print(exc, file=sys.stderr)
        return 1
    write_split(args.split, split)
    print(f"Wrote {args.split}: {len(split.dev)} dev rows, {len(split.test)} test rows.")
    return 0

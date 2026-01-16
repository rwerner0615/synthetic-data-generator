from __future__ import annotations

import argparse
import csv
import datetime as dt
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import yaml


# helpers

def parse_date(x) -> dt.date:
    if isinstance(x, dt.date):
        return x
    if isinstance(x, str):
        return dt.date.fromisoformat(x)
    raise TypeError(f"Invalid date value: {x!r} (type={type(x)})")

def rand_date(start: dt.date, end: dt.date, rng: random.Random) -> dt.date:
    # inclusive range
    days = (end - start).days
    return start + dt.timedelta(days=rng.randint(0, days))

def weighted_choice(values: List[Any], weights: List[float], rng: random.Random) -> Any:
    # random.choices returns a list
    return rng.choices(values, weights=weights, k=1)[0]

def normalize_weights(weights: List[float]) -> List[float]:
    s = sum(weights)
    if s <= 0:
        raise ValueError("Weights must sum to a positive number.")
    return [w / s for w in weights]


# generators

def gen_id(prefix: str, width: int, idx: int) -> str:
    return f"{prefix}{idx:0{width}d}"

def gen_number(spec: Dict[str, Any], rng: random.Random) -> Union[int, float]:
    min_v = spec["min"]
    max_v = spec["max"]
    dist = spec.get("distribution", "uniform")

    if dist == "uniform":
        # float by default; cast later if integer
        return min_v + (max_v - min_v) * rng.random()

    if dist == "normal":
        mean = spec.get("mean", (min_v + max_v) / 2)
        stdev = spec.get("stdev", (max_v - min_v) / 6)  # ~99% inside bounds
        for _ in range(50):
            x = rng.normalvariate(mean, stdev)
            if min_v <= x <= max_v:
                return x
        return max(min(x, max_v), min_v)

    raise ValueError(f"Unsupported number distribution: {dist}")

def gen_integer(spec: Dict[str, Any], rng: random.Random) -> int:
    dist = spec.get("distribution", "uniform")
    if dist == "weighted":
        weights_map = spec.get("weights")
        if not isinstance(weights_map, dict) or not weights_map:
            raise ValueError("Integer weighted distribution requires a weights map.")
        vals = [int(k) for k in weights_map.keys()]
        wts = normalize_weights([float(v) for v in weights_map.values()])
        return int(weighted_choice(vals, wts, rng))

    # uniform / normal fallback
    x = gen_number(spec, rng)
    return int(round(x))

def gen_categorical(spec: Dict[str, Any], rng: random.Random) -> Any:
    values = spec["values"]
    weights = spec.get("weights")
    if weights is None:
        # uniform
        return values[rng.randint(0, len(values) - 1)]
    weights = normalize_weights([float(w) for w in weights])
    return weighted_choice(values, weights, rng)

def gen_date(spec: Dict[str, Any], rng: random.Random) -> str:
    start = parse_date(spec["start"])
    end = parse_date(spec["end"])
    return rand_date(start, end, rng).isoformat()


# rules

def rule_matches(row: Dict[str, Any], cond: Dict[str, Any]) -> bool:
    for k, v in cond.items():
        if row.get(k) != v:
            return False
    return True

def apply_then(row: Dict[str, Any], then_spec: Dict[str, Any], rng: random.Random) -> None:
    """
    then_spec examples:
      risk_severity: High
      risk_severity:
        type: categorical
        values: [...]
        weights: [...]
    """
    for field, action in then_spec.items():
        if isinstance(action, dict):
            # action describes how to generate replacement value
            t = action.get("type")
            if t == "categorical":
                row[field] = gen_categorical(action, rng)
            elif t == "date":
                row[field] = gen_date(action, rng)
            elif t == "integer":
                row[field] = gen_integer(action, rng)
            elif t == "number":
                row[field] = gen_number(action, rng)
            else:
                raise ValueError(f"Unsupported rule generator type: {t}")
        else:
            # action is a literal
            row[field] = action


# main generators

def load_spec(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)

def generate_rows(spec: Dict[str, Any], n_rows: int, rng: random.Random) -> Tuple[List[str], List[Dict[str, Any]]]:
    columns: Dict[str, Any] = spec["columns"]
    col_order = list(columns.keys())

    rows: List[Dict[str, Any]] = []
    for i in range(1, n_rows + 1):
        row: Dict[str, Any] = {}

        # base generation
        for col, col_spec in columns.items():
            t = col_spec.get("type")
            if t == "id":
                row[col] = gen_id(col_spec.get("prefix", ""), int(col_spec.get("width", 3)), i)
            elif t == "categorical":
                row[col] = gen_categorical(col_spec, rng)
            elif t == "date":
                row[col] = gen_date(col_spec, rng)
            elif t == "integer":
                row[col] = gen_integer(col_spec, rng)
            elif t == "number":
                row[col] = gen_number(col_spec, rng)
            else:
                raise ValueError(f"Unsupported column type: {t} for column {col}")

        # rule application pass (can overwrite)
        for rule in spec.get("rules", []) or []:
            cond = rule.get("if", {})
            then = rule.get("then", {})
            if rule_matches(row, cond):
                apply_then(row, then, rng)

        rows.append(row)

    return col_order, rows

def write_csv(path: Path, headers: List[str], rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=headers)
        w.writeheader()
        w.writerows(rows)

def main() -> None:
    ap = argparse.ArgumentParser(description="Generate synthetic CSV data from a YAML spec.")
    ap.add_argument("--spec", default="spec.yml", help="Path to YAML spec (default: spec.yml)")
    ap.add_argument("--rows", type=int, default=None, help="Override number of rows")
    ap.add_argument("--out", default=None, help="Output CSV path (default: output/<dataset_name>.csv)")
    args = ap.parse_args()

    spec_path = Path(args.spec)
    spec = load_spec(spec_path)

    seed = int(spec.get("seed", 42))
    rng = random.Random(seed)

    n_rows = int(args.rows if args.rows is not None else spec.get("rows", 100))
    dataset_name = str(spec.get("dataset_name", "dataset"))

    out_path = Path(args.out) if args.out else Path("output") / f"{dataset_name}.csv"

    headers, rows = generate_rows(spec, n_rows, rng)
    write_csv(out_path, headers, rows)

    print(f"Generated {n_rows} rows -> {out_path}")

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Closure-soundness scorer for user-supplied covergroups (standard library only).

A covergroup is a family of bins (sets of legal configurations).  Given each
fault's robust kill region K_f (the configurations that expose it whatever the
nuisance inputs), the scorer reports

  S         closure soundness: the fraction of faults with a revealing bin
            (a bin B with B <= K_f).  Every regression that closes the
            covergroup catches exactly these faults, whatever test it picks
            in each bin.
  H_touch   mean over faults of |{B : B <= K_f}| / |{B : B meets K_f}|
            (0 for a fault that no bin touches).
  coverage  |union of bins| / |universe| when a universe is given.

For partially observed spaces (simulation logs), pass `observed` and
`min_support=k`.  A bin then counts as revealing only if it holds at least k
observed configurations and all of them lie in K_f (support-gated WC>=k).

Configurations can be any hashable value (tuples, ints, strings).

JSON front end:
    {"universe": [...optional...],
     "bins": {"bin_name": [cfg, ...], ...},
     "kill_regions": {"fault_name": [cfg, ...], ...},
     "observed": [...optional...], "min_support": 1}
Lists inside configurations are converted to tuples.

Usage:
    python3 soundness_score.py model.json [--json-out result.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, Hashable, Iterable, List, Mapping, Optional


def _freeze(x: Any) -> Hashable:
    if isinstance(x, list):
        return tuple(_freeze(v) for v in x)
    return x


def score(
    bins: Mapping[str, Iterable[Hashable]],
    kill_regions: Mapping[str, Iterable[Hashable]],
    universe: Optional[Iterable[Hashable]] = None,
    observed: Optional[Iterable[Hashable]] = None,
    min_support: int = 1,
) -> Dict[str, Any]:
    """Score a covergroup against fault kill regions.

    Args:
      bins: bin name -> configurations in the bin (empty bins are ignored).
      kill_regions: fault name -> configurations that robustly expose the fault.
      universe: optional legal configuration space, used for coverage and to
        drop illegal configurations from bins and kill regions.
      observed: optional set of observed configurations (e.g. simulated runs).
        Bins and kill regions are then restricted to it.
      min_support: minimum number of (observed) configurations a bin needs to
        count as revealing.

    Returns:
      A dict with S, H_touch, coverage, n_bins, and per-fault details.
    """
    if min_support < 1:
        raise ValueError("min_support must be >= 1")
    uni = None if universe is None else frozenset(universe)
    obs = None if observed is None else frozenset(observed)

    def restrict(cfgs: Iterable[Hashable]) -> frozenset:
        s = frozenset(cfgs)
        if uni is not None:
            s &= uni
        if obs is not None:
            s &= obs
        return s

    bin_sets = {name: restrict(cfgs) for name, cfgs in bins.items()}
    bin_sets = {name: s for name, s in bin_sets.items() if s}
    per_fault: Dict[str, Dict[str, Any]] = {}
    guaranteed = 0
    h_sum = 0.0
    for fault, cfgs in kill_regions.items():
        k = restrict(cfgs)
        touching = [n for n, s in bin_sets.items() if s & k]
        revealing = [n for n in touching if bin_sets[n] <= k and len(bin_sets[n]) >= min_support]
        pure = [n for n in touching if bin_sets[n] <= k]
        h = len(pure) / len(touching) if touching else 0.0
        guaranteed += bool(revealing)
        h_sum += h
        per_fault[fault] = {
            "guaranteed": bool(revealing),
            "revealing_bins": sorted(revealing),
            "touching_bins": len(touching),
            "H_touch": round(h, 6),
        }
    n_f = len(per_fault)
    out: Dict[str, Any] = {
        "n_bins": len(bin_sets),
        "n_faults": n_f,
        "S": round(guaranteed / n_f, 6) if n_f else 0.0,
        "H_touch": round(h_sum / n_f, 6) if n_f else 0.0,
        "min_support": min_support,
        "faults": per_fault,
    }
    if uni is not None:
        covered = frozenset().union(*bin_sets.values()) if bin_sets else frozenset()
        out["coverage"] = round(len(covered & uni) / len(uni), 6) if uni else 0.0
    return out


def score_json(doc: Mapping[str, Any]) -> Dict[str, Any]:
    """Score a covergroup described by the JSON schema in the module docstring."""
    bins = {str(n): [_freeze(c) for c in cfgs] for n, cfgs in doc["bins"].items()}
    kills = {str(n): [_freeze(c) for c in cfgs] for n, cfgs in doc["kill_regions"].items()}
    uni = [_freeze(c) for c in doc["universe"]] if doc.get("universe") is not None else None
    obs = [_freeze(c) for c in doc["observed"]] if doc.get("observed") is not None else None
    return score(bins, kills, uni, obs, int(doc.get("min_support", 1)))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Score a covergroup's closure soundness.")
    ap.add_argument("model", help="JSON file with bins and kill_regions")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)
    with open(args.model) as fh:
        res = score_json(json.load(fh))
    line = f"bins={res['n_bins']} faults={res['n_faults']} S={100 * res['S']:.1f}% H_touch={100 * res['H_touch']:.1f}%"
    if "coverage" in res:
        line += f" coverage={100 * res['coverage']:.1f}%"
    print(line)
    for f, d in res["faults"].items():
        if not d["guaranteed"]:
            print(f"  escapes closure: {f}")
    if args.json_out:
        with open(args.json_out, "w") as fh:
            json.dump(res, fh, indent=1)
            fh.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

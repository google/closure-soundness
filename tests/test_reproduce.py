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

"""Reproduction tests for the closure-soundness artifact (standard library only).

Each evaluator is re-run from scratch and must regenerate the committed
reference output in results/ exactly (timing fields excluded); the tests then
check the summary invariants that the paper relies on.

Run:  python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import soundness_score  # noqa: E402

TIMING_KEYS = ("timing_sec", "runtime_sec")


def _strip(obj):
    if isinstance(obj, dict):
        return {k: _strip(v) for k, v in obj.items() if k not in TIMING_KEYS}
    if isinstance(obj, list):
        return [_strip(v) for v in obj]
    return obj


def _run(script: str, out: Path, *extra: str) -> dict:
    subprocess.run([sys.executable, str(ROOT / script), "--json-out", str(out), *extra],
                   check=True, capture_output=True, text=True, cwd=ROOT)
    return json.loads(out.read_text())


def _mcnemar_p(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2 ** n
    return min(1.0, 2.0 * tail)


class OpenSourceRtlTest(unittest.TestCase):
    """closure_soundness_eval.py on axi_addr, data_mover and 2d_transfer."""

    @classmethod
    def setUpClass(cls):
        cls.ref = json.loads((ROOT / "results" / "oss_summary.json").read_text())
        with tempfile.TemporaryDirectory() as td:
            cls.got = _run("closure_soundness_eval.py", Path(td) / "oss.json")

    def test_reproduces_committed_summary(self):
        self.assertEqual(_strip(self.got), _strip(self.ref))

    def test_mutant_accounting(self):
        tot = {"total": 0, "equiv": 0, "fragile_only": 0, "robust": 0, "trivial": 0}
        for bench, b in self.ref["benchmarks"].items():
            a = b["accounting"]
            self.assertEqual(a["equiv"] + a["fragile_only"] + a["robust"], a["total"], bench)
            self.assertEqual(len(a["trivial_ids"]), a["trivial"], bench)
            removed = sum(len(g) - 1 for g in a["duplicate_groups"])
            self.assertEqual(a["robust"] - a["trivial"] - removed, a["distinct_nontrivial"], bench)
            self.assertEqual(sum(a["fold_counts"]), a["distinct_nontrivial"], bench)
            self.assertEqual(a["family_counts"]["A"] + a["family_counts"]["B"], a["distinct_nontrivial"], bench)
            for k in tot:
                tot[k] += a[k]
        self.assertEqual(tot, {"total": 125, "equiv": 23, "fragile_only": 2, "robust": 100, "trivial": 30})

    def test_protocol_invariants(self):
        for bench, b in self.ref["benchmarks"].items():
            n_distinct = b["accounting"]["distinct_nontrivial"]
            for proto, models in b["protocols"].items():
                krp = models["KRP"]
                self.assertAlmostEqual(krp["space_cov_pct"], 100.0, places=6)
                for name, m in models.items():
                    if name.startswith("_"):
                        continue
                    self.assertEqual(m["n"], n_distinct, (bench, proto, name))
                    self.assertEqual(len(m["guaranteed_ids"]), m["hits"], (bench, proto, name))
                    self.assertAlmostEqual(m["pct"], round(100.0 * m["hits"] / m["n"], 4), places=3)
                    self.assertTrue(0.0 <= m["h_touch_pct"] <= 100.0)
                    g, k = set(m["guaranteed_ids"]), set(krp["guaranteed_ids"])
                    mc = m["mcnemar_vs_krp"]
                    self.assertEqual((mc["b"], mc["c"]), (len(k - g), len(g - k)), (bench, proto, name))
                    self.assertAlmostEqual(mc["p_exact"], _mcnemar_p(mc["b"], mc["c"]), places=4)


class StridedTileTest(unittest.TestCase):
    """stridedtile_pullback_eval.py (enumerates 1.35M configurations; ~2 min on 8 cores)."""

    @classmethod
    def setUpClass(cls):
        cls.ref = json.loads((ROOT / "results" / "stridedtile_summary.json").read_text())
        with tempfile.TemporaryDirectory() as td:
            cls.got = _run("stridedtile_pullback_eval.py", Path(td) / "st.json")
        cls.models = {m["model"]: m for m in cls.ref["models"]}

    def test_reproduces_committed_summary(self):
        self.assertEqual(_strip(self.got), _strip(self.ref))

    def test_space_and_populations(self):
        self.assertEqual(self.ref["total_legal_configs"], 1346816)
        self.assertEqual(self.models["PB_Id"]["bins"], self.ref["n_phi_classes"])
        for fam in ("F_CAT", "F_MIX", "F_USR"):
            self.assertEqual(self.ref["families"][fam]["n"], 250)

    def test_proposition_1(self):
        # Hardware-side defects (functions of the CSRs) are unions of Phi-fibers.
        for fam in ("F_CAT", "F_MIX"):
            self.assertEqual(self.models["PB_Id"]["families"][fam]["S_pct"], 100.0)
            self.assertEqual(self.models["PB_Id"]["families"][fam]["H_touch_pct"], 100.0)
        # F_CAT literals are resolved by the minimal pullback itself.
        self.assertEqual(self.models["PB_Min"]["families"]["F_CAT"]["S_pct"], 100.0)

    def test_pullback_frontier_is_monotone(self):
        levels = ["PB_Min", "PB_Coarse", "PB_Fine", "PB_Id"]
        bins = [self.models[l]["bins"] for l in levels]
        self.assertEqual(bins, sorted(bins))
        for fam in ("F_CAT", "F_MIX", "F_USR"):
            s = [self.models[l]["families"][fam]["S_pct"] for l in levels]
            self.assertEqual(s, sorted(s), fam)


class ScoreApiTest(unittest.TestCase):
    def test_toy_example(self):
        doc = json.loads((ROOT / "examples" / "toy_covergroup.json").read_text())
        res = soundness_score.score_json(doc)
        self.assertEqual(res["n_bins"], 5)
        self.assertEqual(res["S"], 0.5)  # the wrap fault escapes every 1D bin
        self.assertFalse(res["faults"]["wrap_len3_offbyone"]["guaranteed"])
        self.assertEqual(res["faults"]["fixed_burst_stuck"]["revealing_bins"], ["burst_fixed"])
        self.assertEqual(res["coverage"], 1.0)
        doc["bins"]["wrap_x_len3"] = [[2, 3]]
        self.assertEqual(soundness_score.score_json(doc)["S"], 1.0)

    def test_support_gate(self):
        bins = {"a": [1, 2], "b": [3]}
        kills = {"f": [1, 2, 3]}
        self.assertEqual(soundness_score.score(bins, kills)["S"], 1.0)
        gated = soundness_score.score(bins, kills, observed=[1, 3], min_support=2)
        self.assertEqual(gated["S"], 0.0)


if __name__ == "__main__":
    unittest.main()

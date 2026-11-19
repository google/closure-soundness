# Closure Soundness: reproduction artifact

This artifact reproduces the open-source tables and figures of *What Does 100% Functional
Coverage Guarantee? Measuring and Achieving Closure Soundness in RTL Verification*, and it
scores the closure soundness of your own covergroups.

A covergroup's **closure soundness** `S` is the fraction of faults for which it contains a
*revealing* bin: a bin in which every legal test exposes the fault. Every regression that
reaches 100% coverage catches exactly those faults, whatever test it picks in each bin.

Requirements: Python >= 3.10, standard library only (no third-party packages).

## Contents

| Path | What it does |
| --- | --- |
| `closure_soundness_eval.py` | Exact soundness of 7 covergroup models on 3 open-source RTL modules (paper Tables I-II, Fig. 2). Runs in under 30 s. |
| `data/oss_kill_regions.json` | 2QBF robust kill cubes for 125 single-site mutants of the three modules (integer bit masks over configuration-port bits). |
| `stridedtile_pullback_eval.py` | `StridedTile-6L`: a synthetic tiling compiler (1,346,816 legal configurations), 750 seeded random defects, and 14 user-space or pullback covergroups scored exactly (paper Table III, Fig. 3). Takes about 2 min on 8 cores (`--jobs N`). |
| `soundness_score.py` | `score(bins, kill_regions)`: S, touch homogeneity, coverage, and support-gated `WC>=k` for any finite covergroup (Python API and JSON CLI). |
| `examples/toy_covergroup.json` | A 10-configuration example for `soundness_score.py`. |
| `results/` | Committed reference outputs of both evaluators. |
| `tests/test_reproduce.py` | Regenerates both reference outputs from scratch and checks the invariants the paper relies on. |

## Reproduce

```bash
python3 closure_soundness_eval.py --json-out results/oss_summary.json
python3 stridedtile_pullback_eval.py --json-out results/stridedtile_summary.json
python3 -m unittest discover -s tests -v
```

Both evaluators print a summary table. They write JSON only when `--json-out` is given.

## Soundness leaderboard

**Open-source RTL** (5-fold site holdout; 45 distinct non-trivial faults after removing
30 always-killed mutants and duplicate kill regions; each cell is
`S` / median bins / legal-space coverage):

| Model | `axi_addr` (N=13) | bins | cov. | `data_mover` (N=21) | bins | cov. | `2d_transfer` (N=11) | bins | cov. |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Coarse-1D | 0/13 (0.0%) | 15 | 100.0% | 7/21 (33.3%) | 20 | 100.0% | 5/11 (45.5%) | 25 | 100.0% |
| Residue-1D | 0/13 (0.0%) | 32 | 100.0% | 7/21 (33.3%) | 24 | 100.0% | 9/11 (81.8%) | 34 | 100.0% |
| Pairwise SV cross | 5/13 (38.5%) | 319 | 100.0% | 18/21 (85.7%) | 232 | 100.0% | 11/11 (100.0%) | 497 | 100.0% |
| Pairwise SV, train-selected @K | 4/13 (30.8%) | 33 | 100.0% | 18/21 (85.7%) | 60 | 100.0% | 9/11 (81.8%) | 38 | 100.0% |
| Pinned 2-wise CA | 13/13 (100.0%) | 136 | 11.1% | 21/21 (100.0%) | 37 | 1.6% | 11/11 (100.0%) | 41 | 3.7% |
| Pinned CA, train-selected @K | 9/13 (69.2%) | 33 | 6.6% | 21/21 (100.0%) | 37 | 1.6% | 11/11 (100.0%) | 38 | 3.6% |
| **KRP (kill-region partitioning)** | 13/13 (100.0%) | 33 | 100.0% | 21/21 (100.0%) | 60 | 100.0% | 7/11 (63.6%) | 38 | 100.0% |

**StridedTile-6L** (exact over all 1,346,816 legal configurations; each cell is
`S` / `H_touch` on 250 random defects):

| Model | Bins | F_CAT | F_MIX | F_USR |
| --- | ---: | --- | --- | --- |
| Context only | 25 | 2.0% / 2.0% | 0.0% / 0.0% | 0.0% / 0.0% |
| User 1D marginals | 70 | 0.4% / 0.0% | 0.0% / 0.0% | 0.4% / 0.0% |
| 5 user dims (3-level) | 416 | 1.2% / 0.0% | 2.4% / 0.1% | 7.2% / 1.2% |
| Context x each dim | 1,449 | 25.6% / 4.3% | 6.0% / 0.7% | 24.4% / 1.5% |
| User 2D pairwise (28 pairs) | 1,929 | 16.8% / 0.1% | 2.8% / 0.0% | 28.8% / 0.2% |
| User 3D triples (56) | 2,036 | 11.2% / 0.2% | 2.0% / 0.0% | 11.6% / 0.1% |
| Context x coarse tile x 3-level dims | 2,492 | 40.0% / 11.4% | 18.4% / 3.3% | 26.8% / 6.0% |
| **Pullback pi_Min** | 2,753 | 100.0% / 100.0% | 39.2% / 11.2% | 86.8% / 34.4% |
| Expert: context x derived tail/wrap flags | 4,323 | 89.6% / 73.4% | 44.8% / 6.3% | 91.2% / 51.8% |
| Context x tile x 3-level dims | 9,300 | 57.2% / 14.8% | 41.2% / 6.4% | 40.0% / 11.4% |
| **Pullback pi_Coarse** | 11,777 | 100.0% / 100.0% | 62.8% / 24.5% | 96.4% / 43.1% |
| Context x exact dim pairs | 30,634 | 89.2% / 9.4% | 44.0% / 2.0% | 84.0% / 5.6% |
| **Pullback pi_Fine** | 97,792 | 100.0% / 100.0% | 95.6% / 78.9% | 98.0% / 56.1% |
| **Pullback pi_Id** | 185,089 | 100.0% / 100.0% | 100.0% / 100.0% | 99.2% / 69.6% |

To add a model to the leaderboard, express its bins as sets of configurations and call
`soundness_score.score` with the kill regions from `data/oss_kill_regions.json` or from
`stridedtile_pullback_eval.py`.

## Score your own covergroup

```python
from soundness_score import score
bins = {"wrap": [(2, 1), (2, 3)], "len_long": [(0, 3), (1, 3), (2, 3)]}
kills = {"wrap_len3_bug": [(2, 3)]}
print(score(bins, kills)["S"])  # 0.0: no bin is revealing, so closure can miss the bug
```

From the command line: `python3 soundness_score.py examples/toy_covergroup.json`.

## Data provenance

The kill cubes in `data/oss_kill_regions.json` were computed by formal analysis of single-site
mutants of three open-source Verilog modules: `axi_addr.v` (CHIPS Alliance Caliptra RTL,
derived from the wb2axip library; Apache-2.0) and `data_mover.v` and `2d_transfer.v` (Analog
Devices HDL library `axi_dmac`, as vendored in the Ettus Research UHD FPGA sources; ADI
BSD-style license). The artifact contains no RTL source code from these projects, only
integer cube masks over configuration-port bit positions. `StridedTile-6L` is fully synthetic.

See [third_party/README.md](third_party/README.md) for the upstream
projects, the analyzed revisions and their licenses.

## Citation

If you use this artifact, please cite:

```bibtex
@misc{mohan2026closuresoundness,
  title        = {What Does 100\% Functional Coverage Guarantee? Measuring and Achieving Closure Soundness in {RTL} Verification},
  author       = {Mohan, Veni},
  organization = {Google LLC},
  year         = {2026},
  howpublished = {\url{https://github.com/google/closure-soundness}},
  note         = {Code and data artifact}
}
```

## License

This project is licensed under the Apache License, Version 2.0; see
[LICENSE](LICENSE). See [CONTRIBUTING.md](CONTRIBUTING.md) for how to
contribute.

## Disclaimer

This is not an officially supported Google product.

Eligibility for the [Google Open Source Software Vulnerability Rewards Program](https://bughunters.google.com/open-source-security) is determined by the [Google Open Source Software Vulnerability Reward Program Rules](https://bughunters.google.com/about/rules/open-source/google-open-source-software-vulnerability-reward-program-rules).

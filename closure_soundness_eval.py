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

"""Exact closure-soundness evaluator for the open-source RTL kill-region dataset.

Standard library only (Python >= 3.10), deterministic, and free of sampling: every
metric is computed with exact big-integer bitsets (one bit per configuration point)
over the projected legal configuration space C_proj of each benchmark.

Pipeline, per benchmark:
  1. The robust kill region K_f of a mutant is the union of its robust cubes,
     intersected with C_proj over a fixed evaluation universe U of configuration bits.
  2. Accounting: EQUIV, fragile-only (no robust cube) and robust mutants. Trivial
     mutants (K_f contains all of C_proj) are reported and excluded from the training
     and evaluation of every model. Non-trivial mutants with identical K_f collapse
     into one canonical fault (lowest id), which keeps its own family group and fold,
     so every distinct K_f lies in exactly one family and one fold.
  3. Protocols: operator-family holdout (A_to_B, B_to_A) and 5-fold site holdout.
     Every distinct fault is tested exactly once per protocol.
  4. Models: Coarse_1D, Residue_1D, Pairwise_SV, Pairwise_SV_TrainSel@K, Pinned_CA,
     Pinned_CA_TrainSel@K and KRP (Kill-Region Partitioning). KRP atoms are built
     from training cubes only, over S_train (training-cube bits plus guard-field
     bits), and lifted to U as cylinders. K is the KRP atom count of the same split.
  5. Metrics, pooled over the N test faults of a protocol: guaranteed faults (some
     non-empty bin B is a subset of K_f), Wilson 95% interval, H_touch homogeneity,
     worst-case 1-rep and uniform-at-K detection probabilities, legal-space coverage,
     and paired exact McNemar tests of KRP against every other model.

Usage:
    python3 closure_soundness_eval.py [--data PATH] [--json-out PATH]
"""

from __future__ import annotations

import argparse
import heapq
import json
import math
import random
import statistics
import time
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Sequence, Set, Tuple

SCHEMA = "closure-soundness-oss/v3"
BENCHMARKS = ("axi_addr", "dmac_data_mover", "dmac_2d_transfer")
MODELS = (
    "Coarse_1D",
    "Residue_1D",
    "Pairwise_SV",
    "Pairwise_SV_TrainSel@K",
    "Pinned_CA",
    "Pinned_CA_TrainSel@K",
    "KRP",
)
N_FOLDS = 5
PROTOCOLS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("family_split", ("A_to_B", "B_to_A")),
    ("site_5fold", tuple(f"fold_{i}" for i in range(N_FOLDS))),
)
# Guard fields are always part of the support: the legality fields of axi_addr and
# dmac_data_mover, and the y_length / stall_mode / sync fields of dmac_2d_transfer.
GUARD_FIELDS: Dict[str, Tuple[str, ...]] = {
    "axi_addr": ("i_burst", "i_len"),
    "dmac_data_mover": ("num_bursts",),
    "dmac_2d_transfer": ("req_y_length", "stall_mode", "req_sync_transfer_start"),
}
# Benchmarks whose evaluation universe U is every configuration bit. For the others,
# U is the set of bits referenced by any mutant cube plus the guard-field bits.
FULL_UNIVERSE = ("axi_addr", "dmac_data_mover")
AXI_WRAP_LENS = (1, 3, 7, 15)


def require(cond: bool, msg: str) -> None:
    """Assertion that also holds under `python3 -O`."""
    if not cond:
        raise AssertionError(msg)


def r4(x: float) -> float:
    return round(float(x), 4)


def bits_of(mask: int) -> List[int]:
    out: List[int] = []
    while mask:
        low = mask & -mask
        out.append(low.bit_length() - 1)
        mask ^= low
    return out


def cube_bits(cubes: Sequence[Sequence[int]]) -> Set[int]:
    s: Set[int] = set()
    for mask, _ in cubes:
        s.update(bits_of(mask))
    return s


_MASKS: Dict[int, Tuple[List[int], List[int]]] = {}


def var_masks(n: int) -> Tuple[List[int], List[int]]:
    """(bit1, bit0) for an n-variable space: bitsets of the points whose bit i is 1 / 0."""
    if n not in _MASKS:
        npts = 1 << n
        full = (1 << npts) - 1
        bit1: List[int] = []
        bit0: List[int] = []
        for i in range(n):
            half = 1 << i
            pat = ((1 << half) - 1) << half
            step = half << 1
            while step < npts:
                pat |= pat << step
                step <<= 1
            bit1.append(pat)
            bit0.append(full ^ pat)
        _MASKS[n] = (bit1, bit0)
    return _MASKS[n]


class ExactSupportSpace:
    """Exact bitset universe over the configuration bits S (|S| <= 20)."""

    def __init__(self, bench: str, fields: List[Dict[str, Any]], support_bits: Sequence[int]):
        self.bench = bench
        self.fields = {d["name"]: (d["offset"], d["width"]) for d in fields}
        self.S = sorted(set(support_bits))
        self.pos = {b: i for i, b in enumerate(self.S)}
        self.n = len(self.S)
        self.N = 1 << self.n
        self.full = (1 << self.N) - 1
        self.bit1, self.bit0 = var_masks(self.n)
        self.legal = self._build_legal()
        self.n_legal = self.legal.bit_count()

    def cube(self, mask: int, val: int) -> int:
        """Points that match `val` on every bit of `mask` that lies in S."""
        bs = self.full
        for b in bits_of(mask):
            p = self.pos.get(b)
            if p is not None:
                bs &= self.bit1[p] if (val >> b) & 1 else self.bit0[p]
        return bs

    def kill_region(self, cubes: Sequence[Sequence[int]]) -> int:
        """Exact union of robust cubes over legal points. Every cube bit must lie in S."""
        bs = 0
        for mask, val in cubes:
            require(all(b in self.pos for b in bits_of(mask)), f"{self.bench}: cube bit outside S")
            bs |= self.cube(mask, val)
        return bs & self.legal

    def field_vals(self, field: str, vals: Sequence[int]) -> int:
        """Points whose field value, projected onto the field's bits in S, is in `vals`.

        A field's bits in S occupy a contiguous run of positions [q, q + w), so the set
        is a block of 2^(q + w) points (one run of 2^q points per projected value)
        repeated across the space.
        """
        off, width = self.fields[field]
        in_bits = [b for b in range(off, off + width) if b in self.pos]
        if not in_bits:
            return self.full if vals else 0
        q = self.pos[in_bits[0]]
        w = len(in_bits)
        require([self.pos[b] for b in in_bits] == list(range(q, q + w)), "non-contiguous field")
        run = (1 << (1 << q)) - 1
        block = 0
        seen: Set[int] = set()
        for v in vals:
            u = 0
            for k, b in enumerate(in_bits):
                if (v >> (b - off)) & 1:
                    u |= 1 << k
            if u not in seen:
                seen.add(u)
                block |= run << (u << q)
        period = 1 << (q + w)
        while period < self.N:
            block |= block << period
            period <<= 1
        return block

    def _build_legal(self) -> int:
        bs = self.full
        if self.bench == "axi_addr":
            # burst in {0, 1, 2}; if burst == 2 (WRAP), len in {1, 3, 7, 15}
            bs &= self.field_vals("i_burst", [0, 1, 2])
            wrap = self.field_vals("i_burst", [2])
            bad_len = self.field_vals("i_len", [v for v in range(16) if v not in AXI_WRAP_LENS])
            bs &= ~(wrap & bad_len)
        elif self.bench == "dmac_data_mover":
            bs &= self.field_vals("num_bursts", list(range(1, 11)))
        return bs & self.full

    def flip_invariant(self, bs: int, p: int) -> bool:
        """True iff `bs` is unchanged when the variable at position p is flipped."""
        return ((bs & self.bit1[p]) >> (1 << p)) == (bs & self.bit0[p])


def lift_cylinder(bs: int, sub: ExactSupportSpace, sup: ExactSupportSpace) -> int:
    """Lift a bitset over sub.S to the cylinder over sup.S (sub.S must be a subset of sup.S).

    The free variables of sup are inserted in ascending position order. Inserting a
    variable at position p spreads the 2^p-point chunks to stride 2^(p+1) and then
    duplicates every chunk into the gap, so the result ignores that variable.
    """
    sub_pos = {sup.pos[b] for b in sub.S}
    m = sub.n
    x = bs
    for p in range(sup.n):
        if p in sub_pos:
            continue
        _, bit0 = var_masks(m + 1)
        chunk = 1 << p
        for t in range(m - p - 1, -1, -1):
            x = (x | (x << (chunk << t))) & bit0[p + t]
        x |= x << chunk
        m += 1
    require(m == sup.n, "lift dimension mismatch")
    return x


def wilson95(k: int, n: int, z: float = 1.959963984540054) -> List[float]:
    """Wilson score interval for k/n, in percent."""
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)
    return [r4(100.0 * max(0.0, center - half)), r4(100.0 * min(1.0, center + half))]


def mcnemar_exact_p(b: int, c: int) -> float:
    """Two-sided exact McNemar p = min(1, 2 * sum_{i <= min(b, c)} C(b+c, i) / 2^(b+c))."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1))
    return float(min(Fraction(1), Fraction(2 * tail, 1 << n)))


def full_domains(bench: str) -> Dict[str, List[int]]:
    if bench == "axi_addr":
        return {"i_last_addr": list(range(4096)), "i_size": list(range(4)), "i_burst": list(range(3)), "i_len": list(range(16))}
    if bench == "dmac_2d_transfer":
        return {
            "req_dest_address": list(range(64)), "req_src_address": list(range(64)),
            "req_x_length": list(range(64)), "req_y_length": list(range(16)),
            "req_dest_stride": list(range(32)), "req_src_stride": list(range(32)),
            "req_sync_transfer_start": [0, 1], "stall_mode": [0, 1, 2, 3],
        }
    if bench == "dmac_data_mover":
        return {
            "req_last_burst_length": list(range(16)), "num_bursts": list(range(1, 11)),
            "sync_id_pulse": [0, 1], "m_ready_pattern": [0, 1, 2, 3],
            "s_valid_pattern": [0, 1, 2, 3], "disable_mid_xfer": [0, 1],
        }
    raise ValueError(bench)


def coarse_1d_spec(bench: str) -> Dict[str, List[List[int]]]:
    if bench == "axi_addr":
        return {
            "i_burst": [[0], [1], [2]], "i_size": [[0], [1], [2], [3]],
            "i_len": [[0], [1, 2, 3], list(range(4, 8)), list(range(8, 16))],
            "i_last_addr": [[0], list(range(1, 1024)), list(range(1024, 3072)), list(range(3072, 4096))],
        }
    if bench == "dmac_2d_transfer":
        return {
            "req_y_length": [[0], [1, 2, 3], list(range(4, 8)), list(range(8, 16))],
            "req_x_length": [[0], list(range(1, 16)), list(range(16, 64))],
            "req_dest_stride": [[0], list(range(1, 8)), list(range(8, 32))],
            "req_src_stride": [[0], list(range(1, 8)), list(range(8, 32))],
            "req_dest_address": [[0], list(range(1, 32)), list(range(32, 64))],
            "req_src_address": [[0], list(range(1, 32)), list(range(32, 64))],
            "req_sync_transfer_start": [[0], [1]], "stall_mode": [[0], [1], [2], [3]],
        }
    return {
        "req_last_burst_length": [[0], list(range(1, 8)), list(range(8, 15)), [15]],
        "num_bursts": [[1], [2, 3, 4], [5, 6, 7], [8, 9, 10]],
        "sync_id_pulse": [[0], [1]], "m_ready_pattern": [[0], [1], [2], [3]],
        "s_valid_pattern": [[0], [1], [2], [3]], "disable_mid_xfer": [[0], [1]],
    }


def residue_1d_spec(bench: str) -> Tuple[List[str], List[List[List[int]]]]:
    """Syntactic residue/threshold 1D bins (field names and per-field bin lists)."""
    if bench == "axi_addr":
        return (
            ["i_burst", "i_size", "i_len", "i_last_addr"],
            [
                [[0], [1], [2]],
                [[0], [1], [2], [3]],
                [[0], [1], [2], [3], [4, 5, 6], [7], [8, 9, 10, 11, 12, 13, 14], [15]],
                [[r + 16 * k for k in range(256)] for r in range(16)] + [list(range(4080, 4096))],
            ],
        )
    if bench == "dmac_2d_transfer":
        return (
            [
                "req_y_length", "req_x_length", "req_dest_stride", "req_src_stride",
                "req_dest_address", "req_src_address", "req_sync_transfer_start", "stall_mode",
            ],
            [
                [[0], [1], [2, 3], [4], [5, 6, 7], [8, 9, 10, 11, 12, 13, 14], [15]],
                [[0], [1, 2, 3], [4, 5, 6, 7], list(range(8, 32)), list(range(32, 64))],
                [[0], [1, 2, 3], [4], [5, 6, 7], list(range(8, 32))],
                [[0], [1, 2, 3], [4], [5, 6, 7], list(range(8, 32))],
                [[0], list(range(1, 32)), list(range(32, 64))],
                [[0], list(range(1, 32)), list(range(32, 64))],
                [[0], [1]],
                [[0], [1], [2], [3]],
            ],
        )
    return (
        [
            "req_last_burst_length", "num_bursts", "sync_id_pulse",
            "m_ready_pattern", "s_valid_pattern", "disable_mid_xfer",
        ],
        [
            [[0], [1], [2, 3], [4, 5, 6, 7], [8, 9, 10, 11, 12, 13, 14], [15]],
            [[1], [2], [3, 4], [5, 6, 7], [8], [9, 10]],
            [[0], [1]],
            [[0], [1], [2], [3]],
            [[0], [1], [2], [3]],
            [[0], [1]],
        ],
    )


def build_pinned_ca(bench: str, fields: List[str], dim_bins: List[List[List[int]]]) -> List[Dict[str, List[int]]]:
    """Deterministic greedy 2-wise covering array where every row pins all fields."""
    nd = len(dim_bins)
    uncovered: Set[Tuple[int, int, int, int]] = set()
    for i in range(nd):
        for j in range(i + 1, nd):
            for bi in range(len(dim_bins[i])):
                for bj in range(len(dim_bins[j])):
                    if bench == "axi_addr" and fields[i] == "i_burst" and fields[j] == "i_len":
                        if dim_bins[i][bi] == [2] and not any(v in AXI_WRAP_LENS for v in dim_bins[j][bj]):
                            continue
                    uncovered.add((i, bi, j, bj))
    rng = random.Random(42)
    rows: List[Tuple[int, ...]] = []
    while uncovered:
        best_row, best_gain = None, -1
        i0, bi0, j0, bj0 = min(uncovered)
        for trial in range(32):
            row = [0] * nd
            row[i0], row[j0] = bi0, bj0
            for d in range(nd):
                if d in (i0, j0):
                    continue
                if trial == 0:
                    best_b, best_s = 0, -1
                    for bd in range(len(dim_bins[d])):
                        if bench == "axi_addr":
                            if fields[d] == "i_len" and dim_bins[0][row[0]] == [2] and not any(v in AXI_WRAP_LENS for v in dim_bins[d][bd]):
                                continue
                            if fields[d] == "i_burst" and dim_bins[d][bd] == [2] and not any(v in AXI_WRAP_LENS for v in dim_bins[2][row[2]]):
                                continue
                        sc = sum(
                            1 for k in range(nd)
                            if (k < d and (k, row[k], d, bd) in uncovered) or (k > d and (d, bd, k, row[k]) in uncovered)
                        )
                        if sc > best_s:
                            best_s, best_b = sc, bd
                    row[d] = best_b
                else:
                    valid_bs = list(range(len(dim_bins[d])))
                    if bench == "axi_addr" and fields[d] == "i_len" and dim_bins[0][row[0]] == [2]:
                        valid_bs = [b for b in valid_bs if any(v in AXI_WRAP_LENS for v in dim_bins[d][b])]
                    if bench == "axi_addr" and fields[d] == "i_burst" and not any(v in AXI_WRAP_LENS for v in dim_bins[2][row[2]]):
                        valid_bs = [b for b in valid_bs if dim_bins[d][b] != [2]]
                    row[d] = rng.choice(valid_bs)
            tup = tuple(row)
            gain = sum(1 for a in range(nd) for b in range(a + 1, nd) if (a, tup[a], b, tup[b]) in uncovered)
            if gain > best_gain:
                best_gain, best_row = gain, tup
        require(best_row is not None, "covering-array construction failed")
        rows.append(best_row)
        for a in range(nd):
            for b in range(a + 1, nd):
                uncovered.discard((a, best_row[a], b, best_row[b]))
    cells = []
    for row in rows:
        cell = {fields[d]: list(dim_bins[d][row[d]]) for d in range(nd)}
        if bench == "axi_addr" and cell["i_burst"] == [2]:
            cell["i_len"] = [v for v in cell["i_len"] if v in AXI_WRAP_LENS]
        cells.append(cell)
    return cells


def static_bins(bench: str, sp: ExactSupportSpace) -> Dict[str, List[int]]:
    """Training-free bin sets: Coarse_1D, Residue_1D, Pairwise_SV and Pinned_CA."""
    doms = full_domains(bench)
    cache: Dict[Tuple[str, Tuple[int, ...]], int] = {}

    def cell_bs(cell: Dict[str, Sequence[int]]) -> int:
        bs = sp.legal
        for f, vals in cell.items():
            if len(vals) == len(doms[f]):
                continue
            key = (f, tuple(vals))
            if key not in cache:
                cache[key] = sp.field_vals(f, vals)
            bs &= cache[key]
        return bs

    coarse = [cell_bs({f: r}) for f, rs in coarse_1d_spec(bench).items() for r in rs]
    names, dims = residue_1d_spec(bench)
    residue = [cell_bs({names[i]: r}) for i in range(len(names)) for r in dims[i]]
    sv: List[int] = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            for bi in dims[i]:
                for bj in dims[j]:
                    if bench == "axi_addr" and names[i] == "i_burst" and names[j] == "i_len":
                        if bi == [2] and not any(v in AXI_WRAP_LENS for v in bj):
                            continue
                    sv.append(cell_bs({names[i]: bi, names[j]: bj}))
    ca = [cell_bs(c) for c in build_pinned_ca(bench, names, dims)]
    return {"Coarse_1D": coarse, "Residue_1D": residue, "Pairwise_SV": sv, "Pinned_CA": ca}


def build_krp_atoms(sp: ExactSupportSpace, train_k: Dict[str, int]) -> List[int]:
    """Kill-Region Partitioning: split C_proj by every training kill region, in id order."""
    atoms = [sp.legal]
    seen: Set[int] = set()
    for mid in sorted(train_k):
        kbs = train_k[mid]
        if not kbs or kbs in seen:
            continue
        seen.add(kbs)
        nxt: List[int] = []
        for a in atoms:
            in_k = a & kbs
            out_k = a & ~kbs
            if in_k:
                nxt.append(in_k)
            if out_k:
                nxt.append(out_k)
        atoms = nxt
    return atoms


class Fault:
    """A canonical (non-trivial, deduplicated) fault with its robust kill region K_f."""

    __slots__ = ("fid", "family", "fold", "cubes", "kbs")

    def __init__(self, fid: str, family: str, fold: int, cubes: Sequence[Sequence[int]], kbs: int):
        self.fid = fid
        self.family = family
        self.fold = fold
        self.cubes = tuple((int(c[0]), int(c[1])) for c in cubes)
        self.kbs = kbs


def krp_stage2(
    bench: str, fields: List[Dict[str, Any]], sp_u: ExactSupportSpace, train: Sequence[Fault], guard: Set[int]
) -> Tuple[List[int], int]:
    """KRP atoms from training cubes only, split over S_train and lifted to U.

    S_train = bits referenced by training cubes plus guard-field bits. The lifted atoms
    must equal the direct construction on U, partition C_proj, and be invariant under
    flipping any U bit outside S_train.
    """
    s_train = set(guard)
    for f in train:
        s_train |= cube_bits(f.cubes)
    require(s_train <= set(sp_u.S), f"{bench}: S_train not inside U")
    sp_s = ExactSupportSpace(bench, fields, sorted(s_train))
    require(lift_cylinder(sp_s.legal, sp_s, sp_u) == sp_u.legal, f"{bench}: legality is not a cylinder over S_train")
    train_s = {f.fid: sp_s.kill_region(f.cubes) for f in train}
    atoms = [lift_cylinder(a, sp_s, sp_u) for a in build_krp_atoms(sp_s, train_s)]
    direct = build_krp_atoms(sp_u, {f.fid: f.kbs for f in train})
    require(atoms == direct, f"{bench}: S_train atoms differ from the direct construction on U")
    union = 0
    for a in atoms:
        union |= a
    require(union == sp_u.legal and sum(a.bit_count() for a in atoms) == sp_u.n_legal, f"{bench}: atoms do not partition C_proj")
    free = [sp_u.pos[b] for b in sp_u.S if b not in s_train]
    for a in atoms:
        for p in free:
            require(sp_u.flip_invariant(a, p), f"{bench}: atom depends on a U bit outside S_train")
    return atoms, len(s_train)


def select_train_subset(sp: ExactSupportSpace, pool: Sequence[int], train_k: Dict[str, int], budget: int) -> List[int]:
    """Training-selected subset of `pool` with at most `budget` bins.

    Phase 1 greedily covers the training faults that some pool bin reveals (B inside
    K_f); phase 2 fills the remaining budget with the bins adding the most new legal
    points. Ties are broken by training purity, then by pool order.
    """
    valid = [b & sp.legal for b in pool if (b & sp.legal) != 0]
    mids = sorted(train_k)
    n_pool = len(valid)
    rev_sets, pure_counts, hit_sums, sizes = [], [], [], []
    all_rev: Set[int] = set()
    for b in valid:
        bc = b.bit_count()
        sizes.append(bc)
        rset: Set[int] = set()
        pc, hs = 0, 0.0
        for mi, mid in enumerate(mids):
            kc = (b & train_k[mid]).bit_count()
            if kc == 0:
                pc += 1
            elif kc == bc:
                pc += 1
                rset.add(mi)
                hs += 1.0
            else:
                hs += kc / bc
        rev_sets.append(rset)
        pure_counts.append(pc)
        hit_sums.append(hs)
        all_rev |= rset
    sel: List[int] = []
    chosen: Set[int] = set()
    cov: Set[int] = set()
    while len(sel) < min(budget, n_pool) and cov != all_rev:
        best_i, best_key = -1, None
        for i in range(n_pool):
            if i in chosen:
                continue
            g = len(rev_sets[i] - cov)
            if g == 0:
                continue
            key = (g, pure_counts[i], -sizes[i], -i)
            if best_key is None or key > best_key:
                best_key, best_i = key, i
        if best_i < 0:
            break
        sel.append(best_i)
        chosen.add(best_i)
        cov |= rev_sets[best_i]
    union_cov = 0
    for i in sel:
        union_cov |= valid[i]
    # Phase 2 maximizes (new legal points, pure count, hit sum, -index) over unchosen bins.
    # Lazy greedy: a bin's new-point count only shrinks as union_cov grows, so a stale
    # count is an upper bound, and the first bin popped with a fresh count (stamp equal
    # to len(sel)) is exactly the arg-max of a full scan.
    heap = [((valid[i] & union_cov).bit_count() - sizes[i], -pure_counts[i], -hit_sums[i], i, len(sel))
            for i in range(n_pool) if i not in chosen]
    heapq.heapify(heap)
    while len(sel) < min(budget, n_pool) and heap:
        neg_new, neg_pc, neg_hs, i, stamp = heapq.heappop(heap)
        if stamp != len(sel):
            fresh = (valid[i] & union_cov).bit_count() - sizes[i]
            heapq.heappush(heap, (fresh, neg_pc, neg_hs, i, len(sel)))
            continue
        sel.append(i)
        chosen.add(i)
        union_cov |= valid[i]
    return [valid[i] for i in sel]


def evaluate_model(sp: ExactSupportSpace, bins_in: Sequence[int], test_k: Dict[str, int]) -> Dict[str, Any]:
    """Exact per-fault guarantee, H_touch, 1-rep and uniform-at-K detection probability."""
    bins = [b & sp.legal for b in bins_in if (b & sp.legal) != 0]
    sizes = [b.bit_count() for b in bins]
    n_bins = len(bins)
    union = 0
    for b in bins:
        union |= b
    per_fault: Dict[str, Dict[str, Any]] = {}
    for fid in sorted(test_k):
        kbs = test_k[fid]
        touch = pure = 0
        log_miss = 0.0
        for b, bc in zip(bins, sizes):
            kc = (b & kbs).bit_count()
            if kc == 0:
                continue
            touch += 1
            if kc == bc:
                pure += 1
            else:
                log_miss += math.log1p(-kc / bc)
        if pure:
            p_1rep = 1.0
        elif touch:
            p_1rep = -math.expm1(log_miss)
        else:
            p_1rep = 0.0
        p_k = kbs.bit_count() / sp.n_legal
        per_fault[fid] = {
            "guaranteed": pure > 0,
            "h_touch": 100.0 * pure / touch if touch else 0.0,
            "p_1rep": p_1rep,
            "p_unif": 1.0 - (1.0 - p_k) ** n_bins,
        }
    return {"n_bins": n_bins, "space_cov_pct": 100.0 * union.bit_count() / sp.n_legal, "faults": per_fault}


def prepare(bench: str, binfo: Dict[str, Any]) -> Tuple[ExactSupportSpace, Dict[str, Any], List[Fault], Set[int]]:
    """Kill regions over U, accounting, trivial-mutant removal and K_f deduplication."""
    fields = binfo["fields"]
    fmap = {d["name"]: (d["offset"], d["width"]) for d in fields}
    muts = binfo["mutants"]
    guard: Set[int] = set()
    for name in GUARD_FIELDS[bench]:
        off, width = fmap[name]
        guard.update(range(off, off + width))
    if bench in FULL_UNIVERSE:
        n_bits = sum(d["width"] for d in fields)
        require(max(d["offset"] + d["width"] for d in fields) == n_bits, f"{bench}: fields are not packed")
        universe = set(range(n_bits))
    else:
        universe = set(guard)
        for m in muts:
            universe |= cube_bits(m["pos_cubes"])
    sp = ExactSupportSpace(bench, fields, sorted(universe))

    equiv: List[str] = []
    fragile: List[str] = []
    robust: Dict[str, int] = {}
    for m in muts:
        if m["status"] == "EQUIV":
            require(not m["pos_cubes"], f"{m['id']}: EQUIV mutant with kill cubes")
            equiv.append(m["id"])
            continue
        kbs = sp.kill_region(m["pos_cubes"])
        if kbs:
            robust[m["id"]] = kbs
        else:
            require(not m["pos_cubes"] and m["n_fragile_cubes"] > 0, f"{m['id']}: no robust kill region")
            fragile.append(m["id"])
    require(len(muts) == len(equiv) + len(fragile) + len(robust), f"{bench}: mutant accounting mismatch")

    # Trivial: K_f contains all of C_proj (every legal input kills the mutant).
    trivial = sorted(mid for mid, kbs in robust.items() if (kbs & sp.legal) == sp.legal)
    trivial_set = set(trivial)
    by_k: Dict[int, List[str]] = {}
    for mid in sorted(robust):
        if mid not in trivial_set:
            by_k.setdefault(robust[mid], []).append(mid)
    groups = sorted(by_k.values(), key=lambda g: g[0])
    by_id = {m["id"]: m for m in muts}
    faults: List[Fault] = []
    for g in groups:
        m = by_id[g[0]]
        require(m["family_group"] in ("A", "B") and m["fold_5"] in range(N_FOLDS), f"{g[0]}: bad split labels")
        faults.append(Fault(g[0], m["family_group"], m["fold_5"], m["pos_cubes"], robust[g[0]]))
    require(len({f.kbs for f in faults}) == len(faults), f"{bench}: duplicate K_f after dedup")
    require(len(trivial) + sum(len(g) for g in groups) == len(robust), f"{bench}: dedup accounting mismatch")

    accounting = {
        "loc": binfo["loc"],
        "n_fields": len(fields),
        "legal_proj": sp.n_legal,
        "support_bits": sp.n,
        "total": len(muts),
        "equiv": len(equiv),
        "fragile_only": len(fragile),
        "robust": len(robust),
        "trivial": len(trivial),
        "trivial_ids": trivial,
        "duplicate_groups": [g for g in groups if len(g) > 1],
        "distinct_nontrivial": len(faults),
        "family_counts": {fam: sum(1 for f in faults if f.family == fam) for fam in ("A", "B")},
        "fold_counts": [sum(1 for f in faults if f.fold == i) for i in range(N_FOLDS)],
    }
    return sp, accounting, faults, guard


def make_splits(faults: Sequence[Fault]) -> Dict[str, Tuple[List[Fault], List[Fault]]]:
    fam = {g: [f for f in faults if f.family == g] for g in ("A", "B")}
    splits = {"A_to_B": (fam["A"], fam["B"]), "B_to_A": (fam["B"], fam["A"])}
    for i in range(N_FOLDS):
        splits[f"fold_{i}"] = ([f for f in faults if f.fold != i], [f for f in faults if f.fold == i])
    for name, (train, test) in splits.items():
        require(not {f.fid for f in train} & {f.fid for f in test}, f"{name}: fault in train and test")
        require(not {f.kbs for f in train} & {f.kbs for f in test}, f"{name}: train->test duplicate K_f")
    for _, snames in PROTOCOLS:
        tested = sorted(f.fid for s in snames for f in splits[s][1])
        require(tested == sorted(f.fid for f in faults), "a fault is not tested exactly once per protocol")
    return splits


def run_benchmark(bench: str, binfo: Dict[str, Any]) -> Dict[str, Any]:
    sp, accounting, faults, guard = prepare(bench, binfo)
    static = static_bins(bench, sp)
    splits = make_splits(faults)
    per_split: Dict[str, Dict[str, Any]] = {}
    for sname, (train, test) in splits.items():
        krp, s_bits = krp_stage2(bench, binfo["fields"], sp, train, guard)
        train_k = {f.fid: f.kbs for f in train}
        test_k = {f.fid: f.kbs for f in test}
        k = len(krp)
        models = {
            "Coarse_1D": static["Coarse_1D"],
            "Residue_1D": static["Residue_1D"],
            "Pairwise_SV": static["Pairwise_SV"],
            "Pairwise_SV_TrainSel@K": select_train_subset(sp, static["Pairwise_SV"], train_k, k),
            "Pinned_CA": static["Pinned_CA"],
            "Pinned_CA_TrainSel@K": select_train_subset(sp, static["Pinned_CA"], train_k, k),
            "KRP": krp,
        }
        per_split[sname] = {
            "meta": {"n_train": len(train), "n_test": len(test), "krp_bins": k, "s_train_bits": s_bits},
            "models": {mn: evaluate_model(sp, models[mn], test_k) for mn in MODELS},
        }

    n_faults = len(faults)
    protocols: Dict[str, Any] = {}
    for pname, snames in PROTOCOLS:
        out: Dict[str, Any] = {}
        guaranteed: Dict[str, Set[str]] = {}
        for mn in MODELS:
            res: Dict[str, Dict[str, Any]] = {}
            for s in snames:
                res.update(per_split[s]["models"][mn]["faults"])
            require(len(res) == n_faults, f"{bench}/{pname}: expected {n_faults} test faults")
            g_ids = sorted(fid for fid, r in res.items() if r["guaranteed"])
            guaranteed[mn] = set(g_ids)
            hits = len(g_ids)
            out[mn] = {
                "median_bins": r4(statistics.median(per_split[s]["models"][mn]["n_bins"] for s in snames)),
                "space_cov_pct": r4(statistics.mean(per_split[s]["models"][mn]["space_cov_pct"] for s in snames)),
                "hits": hits,
                "n": n_faults,
                "pct": r4(100.0 * hits / n_faults),
                "wilson95": wilson95(hits, n_faults),
                "h_touch_pct": r4(statistics.mean(r["h_touch"] for r in res.values())),
                "worst_1rep": r4(min(r["p_1rep"] for r in res.values())),
                "worst_unif": r4(min(r["p_unif"] for r in res.values())),
                "guaranteed_ids": g_ids,
            }
        for mn in MODELS:
            b = len(guaranteed["KRP"] - guaranteed[mn])
            c = len(guaranteed[mn] - guaranteed["KRP"])
            out[mn]["mcnemar_vs_krp"] = {"b": b, "c": c, "p_exact": r4(mcnemar_exact_p(b, c))}
        out["_splits"] = {s: per_split[s]["meta"] for s in snames}
        protocols[pname] = out
    return {"accounting": accounting, "protocols": protocols}


def short(fid: str) -> str:
    return fid.rsplit("_", 1)[-1]


def print_benchmark(bench: str, res: Dict[str, Any]) -> None:
    a = res["accounting"]
    print(f"\n=== {bench}: {a['loc']} LOC, {a['n_fields']} fields, |U| = {a['support_bits']} bits, "
          f"|C_proj| = {a['legal_proj']:,} ===")
    print(f"  mutants: {a['total']} = {a['equiv']} equiv + {a['fragile_only']} fragile-only + {a['robust']} robust")
    print(f"  trivial (K_f = C_proj, excluded): {a['trivial']}  " + " ".join(short(t) for t in a["trivial_ids"]))
    groups = " ".join("{" + " ".join(short(x) for x in g) + "}" for g in a["duplicate_groups"]) or "none"
    print(f"  duplicate K_f groups (canonical first): {groups}")
    print(f"  distinct non-trivial faults N = {a['distinct_nontrivial']}  "
          f"(family A/B = {a['family_counts']['A']}/{a['family_counts']['B']}, "
          f"folds = {'/'.join(str(x) for x in a['fold_counts'])})")
    for pname, _ in PROTOCOLS:
        proto = res["protocols"][pname]
        print(f"\n  [{pname}]")
        print(f"    {'split':<8}{'n_train':>8}{'n_test':>8}{'KRP_bins':>10}{'|S_train|':>11}")
        for s, m in proto["_splits"].items():
            print(f"    {s:<8}{m['n_train']:>8}{m['n_test']:>8}{m['krp_bins']:>10}{m['s_train_bits']:>11}")
        print(f"    {'model':<24}{'bins':>7}{'space%':>8}{'hits/N':>8}{'pct':>7}{'Wilson95%':>17}"
              f"{'H_touch':>9}{'w_1rep':>8}{'w_unif':>8}{'KRP b/c':>9}{'p_exact':>9}")
        for mn in MODELS:
            r = proto[mn]
            mc = r["mcnemar_vs_krp"]
            ci = f"[{r['wilson95'][0]:5.1f}, {r['wilson95'][1]:5.1f}]"
            print(f"    {mn:<24}{r['median_bins']:>7.1f}{r['space_cov_pct']:>8.2f}{r['hits']:>4d}/{r['n']:<3d}"
                  f"{r['pct']:>7.1f}{ci:>17}{r['h_touch_pct']:>9.2f}{r['worst_1rep']:>8.4f}{r['worst_unif']:>8.4f}"
                  f"{mc['b']:>6d}/{mc['c']:<2d}{mc['p_exact']:>9.4f}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--data", type=Path, default=Path(__file__).resolve().parent / "data" / "oss_kill_regions.json")
    ap.add_argument("--json-out", type=Path, default=None, help="write the JSON summary to this path")
    args = ap.parse_args()
    t0 = time.perf_counter()
    ds = json.loads(args.data.read_text())
    summary: Dict[str, Any] = {"schema": SCHEMA, "benchmarks": {}}
    for bench in BENCHMARKS:
        res = run_benchmark(bench, ds["benchmarks"][bench])
        summary["benchmarks"][bench] = res
        print_benchmark(bench, res)
    print(f"\nAll checks passed in {time.perf_counter() - t0:.1f} s.")
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(summary, indent=2) + "\n")
        print(f"Wrote {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

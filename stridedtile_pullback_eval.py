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

"""StridedTile-6L: exact closure soundness of compiler-pullback vs. user-space covergroups.

A generic tensor-tiling "compiler" lowers eight user parameters
(layout, dst, dtype, tile_h, tile_w, H, W, C) into the control/status registers
(CSRs) of a synthetic six-loop strided tiling engine.  The script

  1. enumerates every legal configuration (no sampling),
  2. draws three seeded random defect populations over CSR and user predicates:
       F_CAT  2-3 literals that the minimal pullback resolves syntactically
              (categorical CSR values and zero/non-zero counter tests),
       F_MIX  1-2 such literals plus one counter-value literal that the
              minimal pullback does NOT resolve,
       F_USR  one CSR literal plus one user-arithmetic literal
              (compiler-like defects that need not be functions of the CSRs),
  3. scores user-space covergroups and a mechanical pullback family
     pi_Min / pi_Coarse / pi_Fine / pi_Id with exact closure soundness
     S (= WC>=1, since the evaluation set is the whole legal space) and
     touch homogeneity H_touch.

Every CSR field is either categorical (kept exactly by every pullback level) or
a counter.  Pullback levels differ only in one bucket function applied
uniformly to ALL counters: min(c,1), min(c,2), bit_length(c), c.

Usage:
    python3 stridedtile_pullback_eval.py [--jobs N] [--json-out PATH]

Standard library only (Python >= 3.10).
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import random
import re
import statistics
import sys
import time
from multiprocessing import get_context
from typing import Any, Dict, Iterator, List, Sequence, Tuple

BENCHMARK = "StridedTile-6L"
SEED = 20261118
N_PER_FAMILY = 250
DENSITY_RANGE = (0.001, 0.15)
FAMILIES = ("F_CAT", "F_MIX", "F_USR")

# ----------------------------------------------------------------------------
# User-visible configuration space
# ----------------------------------------------------------------------------
LAYOUTS = ("ROW", "TILE", "TRANSPOSE", "INTERLEAVE", "SWIZZLE")
DSTS = ("EXT", "LOCAL")
DTYPES = (8, 16, 32)
TILES = (4, 8, 16, 32)
EXTENTS = (1, 2, 3, 4, 5, 7, 8, 9, 12, 15, 16, 17, 24, 31, 32, 33, 48, 63, 64, 65)
CHANNELS = (4, 8, 12, 16, 20, 24, 32, 36, 48, 64, 96, 128)
USER_FIELDS = ("layout", "dst", "dtype", "tile_h", "tile_w", "H", "W", "C")

BEAT_BYTES = 32
BANKS = 16
BANK_ROWS = 128
FOOTPRINT_MAX = BANKS * BANK_ROWS * BEAT_BYTES  # 64 KiB staging buffer

# ----------------------------------------------------------------------------
# CSR schema of the synthetic six-loop tiling engine
# ----------------------------------------------------------------------------
CAT_FIELDS = ("dst_ext", "fmt_op", "pack_op", "tail_en", "bank_wrap", "buf_wrap")
CNT_FIELDS = (
    "loop_bounds[0]", "loop_bounds[1]", "loop_bounds[2]",
    "loop_bounds[3]", "loop_bounds[4]", "loop_bounds[5]",
    "tail_len[0]", "tail_len[1]", "bank_cnt",
)
N_CAT = len(CAT_FIELDS)
CSR_FIELDS = CAT_FIELDS + CNT_FIELDS

# User-arithmetic predicates used by the compiler-like family F_USR (fixed a priori).
USR_FEATURES = (
    "H mod tile_h = 1", "W mod tile_w = 1", "H = tile_h", "W = tile_w",
    "H odd", "W odd", "C mod 16 = 4", "C >= 64", "H*W >= 1024",
    "tile_h = tile_w", "H = W", "H < tile_h", "W < tile_w",
)

PULLBACK_LEVELS = ("PB_Min", "PB_Coarse", "PB_Fine", "PB_Id")
USER_MODELS = (
    "User_1D", "Context", "Dims_5D_coarse", "Ctx_x_1D", "User_2D_pairwise",
    "User_3D_triples", "Ctx_x_CoarseTile_x_Dim3", "Ctx_x_5D", "Ctx_x_2D_pairwise",
    "Ctx_x_Derived",
)
MODEL_ORDER = USER_MODELS + PULLBACK_LEVELS
PAIRS_8 = tuple(itertools.combinations(range(8), 2))
TRIPLES_8 = tuple(itertools.combinations(range(8), 3))
PAIRS_5 = tuple(itertools.combinations(range(5), 2))
COVERPOINTS = {
    "User_1D": 8, "Context": 1, "Dims_5D_coarse": 1, "Ctx_x_1D": 5,
    "User_2D_pairwise": len(PAIRS_8), "User_3D_triples": len(TRIPLES_8),
    "Ctx_x_CoarseTile_x_Dim3": 1, "Ctx_x_5D": 1, "Ctx_x_2D_pairwise": len(PAIRS_5),
    "Ctx_x_Derived": 1,
}


def is_legal(layout: str, dst: str, dtype: int, th: int, tw: int, H: int, W: int, C: int) -> bool:
    if layout == "INTERLEAVE" and (dtype == 8 or H % 2):
        return False
    if layout == "SWIZZLE" and (dst != "LOCAL" or tw < 8):
        return False
    if dst == "EXT" and dtype == 32 and tw > 16:
        return False
    return H * W * C * (dtype // 8) <= FOOTPRINT_MAX


def lower(layout: str, dst: str, dtype: int, th: int, tw: int, H: int, W: int, C: int) -> Tuple[int, ...]:
    """Firmware lowering Phi_fw: user configuration -> CSR tuple (CAT_FIELDS + CNT_FIELDS)."""
    epb = BEAT_BYTES // (dtype // 8)  # elements per beat
    c_beats = -(-C // epb)
    c_rem = C % epb
    if layout == "TRANSPOSE":  # the fast (inner) axis is H instead of W
        f_ext, f_tile, s_ext, s_tile = H, th, W, tw
    else:
        f_ext, f_tile, s_ext, s_tile = W, tw, H, th
    n_f = -(-f_ext // f_tile)
    n_s = -(-s_ext // s_tile)
    in_f = f_tile if n_f > 1 else f_ext
    in_s = s_tile if n_s > 1 else s_ext
    r_f = f_ext % f_tile if n_f > 1 else 0
    r_s = s_ext % s_tile if n_s > 1 else 0
    ext32 = dtype == 32 and dst == "EXT"
    passes = 2 if (layout == "INTERLEAVE" or ext32) else 1

    if layout == "INTERLEAVE":
        fmt_op = 5 if ext32 else 4
    elif layout == "TRANSPOSE":
        fmt_op = 6
    elif layout == "SWIZZLE":
        fmt_op = 7
    elif ext32:
        fmt_op = 3
    elif c_rem and dtype == 8:
        fmt_op = 1
    elif c_rem and dtype == 16:
        fmt_op = 2
    else:
        fmt_op = 0

    if layout == "SWIZZLE":
        pack_op = 3
    elif c_rem:
        pack_op = 2 if dst == "EXT" else 1
    else:
        pack_op = 0

    tail_en = (1 if r_f else 0) | (2 if r_s else 0)
    row_beats = c_beats * in_f
    bank_cnt = min(BANKS, row_beats) - 1
    bank_wrap = 1 if row_beats > BANKS else 0
    rows = -(-(row_beats * in_s * n_f * n_s) // BANKS)
    buf_wrap = 1 if rows >= BANK_ROWS else 0
    return (
        1 if dst == "EXT" else 0, fmt_op, pack_op, tail_en, bank_wrap, buf_wrap,
        c_beats - 1, in_f - 1, in_s - 1, n_f - 1, n_s - 1, passes - 1,
        (r_f - 1) if r_f else 0, (r_s - 1) if r_s else 0, bank_cnt,
    )


def user_features(th: int, tw: int, H: int, W: int, C: int) -> int:
    flags = (
        H % th == 1, W % tw == 1, H == th, W == tw, H % 2 == 1, W % 2 == 1,
        C % 16 == 4, C >= 64, H * W >= 1024, th == tw, H == W, H < th, W < tw,
    )
    v = 0
    for i, f in enumerate(flags):
        if f:
            v |= 1 << i
    return v


def bucket(level: str, c: int) -> int:
    if level == "PB_Min":
        return 1 if c else 0
    if level == "PB_Coarse":
        return c if c < 2 else 2
    if level == "PB_Fine":
        return c.bit_length()
    return c


def project(level: str, phi: Tuple[int, ...]) -> Tuple[int, ...]:
    if level == "PB_Id":
        return phi
    return phi[:N_CAT] + tuple(bucket(level, c) for c in phi[N_CAT:])


def _b3(v: int, lo: int, hi: int) -> int:
    return 0 if v <= lo else (1 if v <= hi else 2)


def tasks() -> List[Tuple[str, str, int, int]]:
    return [(l, d, t, th) for l in LAYOUTS for d in DSTS for t in DTYPES for th in TILES]


def iter_task(task: Tuple[str, str, int, int]) -> Iterator[Tuple[Any, ...]]:
    layout, dst, dtype, th = task
    for tw in TILES:
        for H in EXTENTS:
            for W in EXTENTS:
                for C in CHANNELS:
                    if is_legal(layout, dst, dtype, th, tw, H, W, C):
                        yield layout, dst, dtype, th, tw, H, W, C


# ----------------------------------------------------------------------------
# Pass 1: equivalence classes (Phi, user features) and saturation tiers
# ----------------------------------------------------------------------------
def pass1_worker(task: Tuple[str, str, int, int]) -> Tuple[Any, ...]:
    counts: Dict[Tuple[Tuple[int, ...], int], int] = {}
    tier_phi = {"small": set(), "mid": set()}
    tier_n = {"small": 0, "mid": 0}
    for cfg in iter_task(task):
        _, _, _, th, tw, H, W, C = cfg
        phi = lower(*cfg)
        key = (phi, user_features(th, tw, H, W, C))
        counts[key] = counts.get(key, 0) + 1
        if H <= 32 and W <= 32 and C <= 64:
            tier_n["mid"] += 1
            tier_phi["mid"].add(phi)
            if H <= 16 and W <= 16 and C <= 32:
                tier_n["small"] += 1
                tier_phi["small"].add(phi)
    return task, counts, tier_phi, tier_n


# ----------------------------------------------------------------------------
# Pass 2: user-space covergroups (bins accumulate [count, AND-mask, OR-mask])
# ----------------------------------------------------------------------------
def _upd(d: Dict[Any, List[int]], key: Any, m: int) -> None:
    st = d.get(key)
    if st is None:
        d[key] = [1, m, m]
    else:
        st[0] += 1
        st[1] &= m
        st[2] |= m


def pass2_worker(args: Tuple[Tuple[str, str, int, int], Dict[Tuple[Tuple[int, ...], int], int]]) -> Dict[str, List[Dict[Any, List[int]]]]:
    task, dm_of = args
    layout, dst, dtype, _ = task
    ctx = (layout, dst, dtype)
    epb = BEAT_BYTES // (dtype // 8)
    acc = {m: [dict() for _ in range(COVERPOINTS[m])] for m in USER_MODELS}
    u1, u2, u3 = acc["User_1D"], acc["User_2D_pairwise"], acc["User_3D_triples"]
    c1, c2 = acc["Ctx_x_1D"], acc["Ctx_x_2D_pairwise"]
    ctx_d, d5c = acc["Context"][0], acc["Dims_5D_coarse"][0]
    ctd, c5d, cdv = acc["Ctx_x_CoarseTile_x_Dim3"][0], acc["Ctx_x_5D"][0], acc["Ctx_x_Derived"][0]
    for cfg in iter_task(task):
        _, _, _, th, tw, H, W, C = cfg
        m = dm_of[(lower(*cfg), user_features(th, tw, H, W, C))]
        h3, w3, c3 = _b3(H, 8, 32), _b3(W, 8, 32), _b3(C, 16, 48)
        u = cfg
        uc = (layout, dst, dtype, th, tw, h3, w3, c3)
        d = (th, tw, H, W, C)
        for i in range(8):
            _upd(u1[i], u[i], m)
        for k, (a, b) in enumerate(PAIRS_8):
            _upd(u2[k], (u[a], u[b]), m)
        for k, (a, b, c) in enumerate(TRIPLES_8):
            _upd(u3[k], (uc[a], uc[b], uc[c]), m)
        for i in range(5):
            _upd(c1[i], (ctx, d[i]), m)
        for k, (a, b) in enumerate(PAIRS_5):
            _upd(c2[k], (ctx, d[a], d[b]), m)
        _upd(ctx_d, ctx, m)
        _upd(d5c, (th, tw, h3, w3, c3), m)
        _upd(ctd, (ctx, th > 8, tw > 8, h3, w3, c3), m)
        _upd(c5d, (ctx, th, tw, h3, w3, c3), m)
        cb = -(-C // epb)
        _upd(cdv, (ctx, W > tw, H > th, W % tw != 0, H % th != 0, W % tw == 1, H % th == 1,
                   C % epb != 0, cb * min(W, tw) > BANKS, cb * H * W >= BANKS * BANK_ROWS), m)
    return acc


def _merge(dst: Dict[Any, List[int]], src: Dict[Any, List[int]]) -> None:
    for k, st in src.items():
        d = dst.get(k)
        if d is None:
            dst[k] = list(st)
        else:
            d[0] += st[0]
            d[1] &= st[1]
            d[2] |= st[2]


# ----------------------------------------------------------------------------
# Literal vocabulary and seeded random defect populations
# ----------------------------------------------------------------------------
def build_literals(phis: Sequence[Tuple[int, ...]]) -> List[Dict[str, Any]]:
    """Literals: (kind, field index, op, value).  kind in {min, cnt, usr}."""
    observed = [sorted({p[i] for p in phis}) for i in range(len(CSR_FIELDS))]
    lits: List[Dict[str, Any]] = []
    for i in range(N_CAT):  # categorical equalities (resolved by every pullback level)
        for v in observed[i]:
            lits.append({"kind": "min", "field": i, "op": "==", "value": v})
    for i in range(N_CAT, len(CSR_FIELDS)):  # counter zero tests (resolved by pi_Min)
        if len(observed[i]) > 1 and observed[i][0] == 0:
            lits.append({"kind": "min", "field": i, "op": "==", "value": 0})
            lits.append({"kind": "min", "field": i, "op": ">=", "value": 1})
    for i in range(N_CAT, len(CSR_FIELDS)):  # counter literals beyond pi_Min's resolution
        vals = observed[i]
        pos = [v for v in vals if v >= 1]
        for v in pos:
            if pos != [v]:
                lits.append({"kind": "cnt", "field": i, "op": "==", "value": v})
        for t in vals:
            if t >= 2 and any(1 <= u < t for u in vals):
                lits.append({"kind": "cnt", "field": i, "op": ">=", "value": t})
    for k in range(len(USR_FEATURES)):
        lits.append({"kind": "usr", "field": k, "op": "is", "value": 1})
    for j, l in enumerate(lits):
        l["id"] = j
        if l["kind"] == "usr":
            l["text"] = USR_FEATURES[l["field"]]
        else:
            op = "=" if l["op"] == "==" else ">="
            l["text"] = f"{CSR_FIELDS[l['field']]}{op}{l['value']}"
    return lits


def literal_mask(phi: Tuple[int, ...], uf: int, lut: List[Dict[int, int]], usr_base: int) -> int:
    m = uf << usr_base
    for i, v in enumerate(phi):
        m |= lut[i].get(v, 0)
    return m


def _bitset(positions_by_lit: List[bytearray]) -> List[int]:
    return [int.from_bytes(bytes(b), "little") for b in positions_by_lit]


_ONES = re.compile(b"1")


def iter_bits_big(x: int) -> Iterator[int]:
    s = bin(x)[:1:-1].encode()
    for mt in _ONES.finditer(s):
        yield mt.start()


def iter_bits(x: int) -> Iterator[int]:
    while x:
        low = x & -x
        yield low.bit_length() - 1
        x ^= low


def generate_defects(lits: List[Dict[str, Any]], lit_bits: List[int], weight_planes: List[int], total: int,
                     seed: int, n_per_family: int) -> List[Dict[str, Any]]:
    rng = random.Random(seed)
    min_lits = [l for l in lits if l["kind"] == "min"]
    usr_lits = [l for l in lits if l["kind"] == "usr"]
    cnt_by_field: Dict[int, Dict[str, List[Dict[str, Any]]]] = {}
    for l in lits:
        if l["kind"] == "cnt":
            cnt_by_field.setdefault(l["field"], {}).setdefault(l["op"], []).append(l)
    cnt_fields = sorted(cnt_by_field)

    def weight(bs: int) -> int:
        return sum((bs & wp).bit_count() << k for k, wp in enumerate(weight_planes))

    def draw_min(k: int, banned: set) -> List[Dict[str, Any]] | None:
        pick = rng.sample(min_lits, k)
        fields = [l["field"] for l in pick]
        if len(set(fields)) != k or banned & set(fields):
            return None
        return pick

    defects: List[Dict[str, Any]] = []
    for fam in FAMILIES:
        seen: set = set()
        accepted = attempts = 0
        while accepted < n_per_family:
            attempts += 1
            if attempts > 200000:
                raise RuntimeError(f"could not draw {n_per_family} defects for {fam}")
            if fam == "F_CAT":
                pick = draw_min(rng.choice((2, 3)), set())
            elif fam == "F_MIX":
                fld = rng.choice(cnt_fields)
                op = rng.choice(sorted(cnt_by_field[fld]))
                cl = rng.choice(cnt_by_field[fld][op])
                base = draw_min(rng.choice((1, 2)), {fld})
                pick = None if base is None else base + [cl]
            else:
                base = draw_min(1, set())
                pick = None if base is None else base + [rng.choice(usr_lits)]
            if pick is None:
                continue
            bs = -1
            for l in pick:
                bs &= lit_bits[l["id"]]
            if bs <= 0:
                continue
            dens = weight(bs) / total
            if not (DENSITY_RANGE[0] <= dens <= DENSITY_RANGE[1]) or bs in seen:
                continue
            seen.add(bs)
            accepted += 1
            defects.append({
                "id": f"{fam}_{accepted:03d}", "family": fam,
                "literals": [l["text"] for l in pick], "density": dens, "_bits": bs,
            })
    return defects


# ----------------------------------------------------------------------------
# Scoring
# ----------------------------------------------------------------------------
def score_model(bins: Sequence[Sequence[int]], fam_idx: Dict[str, List[int]], n_def: int) -> Dict[str, Any]:
    g1 = 0
    touch = [0] * n_def
    pure = [0] * n_def
    for _, a, o in bins:
        g1 |= a
        for b in iter_bits(o):
            touch[b] += 1
        for b in iter_bits(a):
            pure[b] += 1
    out: Dict[str, Any] = {"bins": len(bins), "families": {}}
    for fam, idx in fam_idx.items():
        hits = sum((g1 >> b) & 1 for b in idx)
        hom = [100.0 * pure[b] / touch[b] if touch[b] else 0.0 for b in idx]
        out["families"][fam] = {
            "hits": hits, "n": len(idx),
            "S_pct": round(100.0 * hits / len(idx), 2),
            "H_touch_pct": round(sum(hom) / len(hom), 2),
        }
    return out


def run(jobs: int, seed: int, n_per_family: int) -> Dict[str, Any]:
    t0 = time.time()
    ctx_mp = get_context("spawn")
    with ctx_mp.Pool(jobs) as pool:
        p1 = pool.map(pass1_worker, tasks())
    counts: Dict[Tuple[Tuple[int, ...], int], int] = {}
    task_keys: Dict[Tuple[str, str, int, int], List[Tuple[Tuple[int, ...], int]]] = {}
    tier_phi: Dict[str, set] = {"small": set(), "mid": set()}
    tier_n = {"small": 0, "mid": 0}
    for task, cnt, tp, tn in p1:
        task_keys[task] = list(cnt)
        for k, n in cnt.items():
            counts[k] = counts.get(k, 0) + n
        for t in tier_phi:
            tier_phi[t] |= tp[t]
            tier_n[t] += tn[t]
    total = sum(counts.values())
    classes = sorted(counts)
    phis = sorted({k[0] for k in classes})
    t1 = time.time()

    # Literal vocabulary, per-class literal masks, and literal bitsets over literal-mask classes.
    lits = build_literals(phis)
    usr_base = next(l["id"] for l in lits if l["kind"] == "usr")
    lut: List[Dict[int, int]] = [dict() for _ in CSR_FIELDS]
    observed = [sorted({p[i] for p in phis}) for i in range(len(CSR_FIELDS))]
    for l in lits:
        if l["kind"] == "usr":
            continue
        i, op, v = l["field"], l["op"], l["value"]
        for x in observed[i]:
            if (op == "==" and x == v) or (op == ">=" and x >= v):
                lut[i][x] = lut[i].get(x, 0) | (1 << l["id"])
    lm_weight: Dict[int, int] = {}
    lm_of_class: Dict[Tuple[Tuple[int, ...], int], int] = {}
    for k in classes:
        lm = literal_mask(k[0], k[1], lut, usr_base)
        lm_of_class[k] = lm
        lm_weight[lm] = lm_weight.get(lm, 0) + counts[k]
    lms = sorted(lm_weight)
    lm_index = {lm: i for i, lm in enumerate(lms)}
    n_lm = len(lms)
    nbytes = (n_lm + 7) // 8
    lit_pos = [bytearray(nbytes) for _ in lits]
    for i, lm in enumerate(lms):
        byte, bit = i >> 3, 1 << (i & 7)
        for j in iter_bits(lm):
            lit_pos[j][byte] |= bit
    lit_bits = _bitset(lit_pos)
    max_w = max(lm_weight.values())
    planes = [bytearray(nbytes) for _ in range(max_w.bit_length())]
    for i, lm in enumerate(lms):
        w = lm_weight[lm]
        for k in iter_bits(w):
            planes[k][i >> 3] |= 1 << (i & 7)
    weight_planes = _bitset(planes)

    defects = generate_defects(lits, lit_bits, weight_planes, total, seed, n_per_family)
    n_def = len(defects)
    fam_idx = {fam: [i for i, d in enumerate(defects) if d["family"] == fam] for fam in FAMILIES}
    dm_lm = [0] * n_lm
    for f, d in enumerate(defects):
        bit = 1 << f
        for i in iter_bits_big(d.pop("_bits")):
            dm_lm[i] |= bit
    dm_of = {k: dm_lm[lm_index[lm_of_class[k]]] for k in classes}
    t2 = time.time()

    # Pullback models at class granularity.
    pb_bins: Dict[str, Dict[Tuple[int, ...], List[int]]] = {lvl: {} for lvl in PULLBACK_LEVELS}
    for k in classes:
        n, m = counts[k], dm_of[k]
        for lvl in PULLBACK_LEVELS:
            key = project(lvl, k[0])
            st = pb_bins[lvl].get(key)
            if st is None:
                pb_bins[lvl][key] = [n, m, m]
            else:
                st[0] += n
                st[1] &= m
                st[2] |= m

    # User-space models at configuration granularity (parallel over tasks).
    args = [(task, {k: dm_of[k] for k in task_keys[task]}) for task in tasks()]
    user_acc = {m: [dict() for _ in range(COVERPOINTS[m])] for m in USER_MODELS}
    with ctx_mp.Pool(jobs) as pool:
        for acc in pool.imap_unordered(pass2_worker, args, chunksize=1):
            for m in USER_MODELS:
                for i in range(COVERPOINTS[m]):
                    _merge(user_acc[m][i], acc[m][i])
    t3 = time.time()

    models: List[Dict[str, Any]] = []
    for m in USER_MODELS:
        bins = [st for d in user_acc[m] for st in d.values()]
        assert all(sum(st[0] for st in d.values()) == total for d in user_acc[m]), m
        models.append({"model": m, "kind": "user", "coverpoints": COVERPOINTS[m], **score_model(bins, fam_idx, n_def)})
    for lvl in PULLBACK_LEVELS:
        bins = list(pb_bins[lvl].values())
        assert sum(st[0] for st in bins) == total, lvl
        models.append({"model": lvl, "kind": "pullback", "coverpoints": 1, **score_model(bins, fam_idx, n_def)})

    # Proposition 1 sanity checks: hardware-side defects are unions of Phi-fibers.
    pb_id = next(x for x in models if x["model"] == "PB_Id")
    pb_min = next(x for x in models if x["model"] == "PB_Min")
    assert pb_id["families"]["F_CAT"]["S_pct"] == 100.0 and pb_id["families"]["F_CAT"]["H_touch_pct"] == 100.0
    assert pb_id["families"]["F_MIX"]["S_pct"] == 100.0 and pb_id["families"]["F_MIX"]["H_touch_pct"] == 100.0
    assert pb_min["families"]["F_CAT"]["S_pct"] == 100.0 and pb_min["families"]["F_CAT"]["H_touch_pct"] == 100.0

    phi_full = set(phis)
    saturation = {}
    for tier, n_cfg, pset in (("small", tier_n["small"], tier_phi["small"]), ("mid", tier_n["mid"], tier_phi["mid"]),
                              ("full", total, phi_full)):
        saturation[tier] = {"configs": n_cfg, **{lvl: len({project(lvl, p) for p in pset}) for lvl in PULLBACK_LEVELS}}

    fam_summary = {}
    for fam, idx in fam_idx.items():
        dens = sorted(defects[i]["density"] for i in idx)
        fam_summary[fam] = {
            "n": len(idx),
            "median_density_pct": round(100.0 * statistics.median(dens), 3),
            "min_density_pct": round(100.0 * dens[0], 3),
            "max_density_pct": round(100.0 * dens[-1], 3),
        }
    for d in defects:
        d["density"] = round(d["density"], 6)
    return {
        "schema": "closure-soundness-compiler/v3",
        "benchmark": BENCHMARK,
        "seed": seed,
        "density_range": list(DENSITY_RANGE),
        "total_legal_configs": total,
        "n_phi_classes": len(phis),
        "n_literals": {k: sum(1 for l in lits if l["kind"] == k) for k in ("min", "cnt", "usr")},
        "csr_schema": {"categorical": list(CAT_FIELDS), "counters": list(CNT_FIELDS)},
        "pullback_bucket_rule": {"PB_Min": "min(c,1)", "PB_Coarse": "min(c,2)", "PB_Fine": "bit_length(c)", "PB_Id": "c"},
        "families": fam_summary,
        "models": models,
        "saturation": saturation,
        "defects": defects,
        "timing_sec": {"enumerate": round(t1 - t0, 1), "defects": round(t2 - t1, 1),
                       "models": round(t3 - t2, 1), "total": round(time.time() - t0, 1)},
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--per-family", type=int, default=N_PER_FAMILY)
    ap.add_argument("--json-out", default=None, help="write the full summary JSON here")
    args = ap.parse_args()
    rep = run(max(1, args.jobs), args.seed, args.per_family)
    print(f"{BENCHMARK}: {rep['total_legal_configs']:,} legal configs, {rep['n_phi_classes']:,} distinct CSR tuples, "
          f"{len(rep['defects'])} defects, {rep['timing_sec']['total']}s")
    for fam, s in rep["families"].items():
        print(f"  {fam}: n={s['n']} median density {s['median_density_pct']}% "
              f"[{s['min_density_pct']}%, {s['max_density_pct']}%]")
    hdr = "  ".join(f"{f:>15s}" for f in FAMILIES)
    print(f"  {'model':26s} {'bins':>8s}  {hdr}   (S% / H_touch%)")
    for m in rep["models"]:
        cells = "  ".join(f"{m['families'][f]['S_pct']:6.1f} / {m['families'][f]['H_touch_pct']:5.1f}" for f in FAMILIES)
        print(f"  {m['model']:26s} {m['bins']:8,d}  {cells}")
    print("  saturation:", json.dumps(rep["saturation"]))
    if args.json_out:
        with open(args.json_out, "w") as fh:
            json.dump(rep, fh, indent=1)
            fh.write("\n")


if __name__ == "__main__":
    sys.exit(main())

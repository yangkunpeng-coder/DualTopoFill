<div align="center">
<h1>DualTopoFill</h1>
<p><strong>Dual-Perturbation XOR Scanline Rasterization for Priority-Resolved Hierarchical Polygon Labeling</strong></p>
<p>Paper companion code and experimental results</p>
<p><a href="./README.md">简体中文（默认）</a> · <a href="./LICENSE">MIT License</a></p>
<p>
<img src="https://img.shields.io/badge/Language-C17-00599C?style=flat-square" alt="C17">
<img src="https://img.shields.io/badge/Content-Paper%20%26%20Code-5267A8?style=flat-square" alt="Paper and Code">
<img src="https://img.shields.io/badge/Preprint-arXiv%20preparation-B7791F?style=flat-square" alt="arXiv preparation">
<img src="https://img.shields.io/badge/License-MIT-2F855A?style=flat-square" alt="MIT License">
</p>
</div>

---

## Paper and Problem

This repository accompanies the manuscript **“DualTopoFill: Dual-Perturbation XOR Scanline Rasterization for Priority-Resolved Hierarchical Polygon Labeling.”** It studies deterministic pixel-center labeling over nested simple polygon rings with explicit parent relationships.

Each ring has a parent, a `PAINT` or `HOLE` operation, and a class label. For a pixel center $p$, the winner is selected from all covering closed regions by the lexicographically largest priority key:

```math
\pi_i=(d_i,h_i,-\operatorname{id}_i),\qquad
h_i=
\begin{cases}
1,&\text{HOLE},\\
0,&\text{PAINT}.
\end{cases}
```

Greater depth wins; at equal depth, HOLE precedes PAINT; if both are equal, the smaller user ID wins. A `HOLE` is a zero-label candidate in this priority competition, not an irreversible geometric subtraction. A deeper `PAINT` descendant can therefore create a labeled region inside a hole.

## Core Contributions

### 1. Dual-Perturbation Decomposition

For a pixel center $p=(X,Y)$, define two anisotropic symbolic perturbations:

```math
p^\sigma_\varepsilon=
(X+\varepsilon,\;Y+\sigma\varepsilon^2),
\qquad \sigma\in\{+1,-1\},\quad \varepsilon>0.
```

Here $\varepsilon$ is a mathematical positive infinitesimal; the implementation does not evaluate it numerically or construct floating-point offset points.

The paper proves the closed-region candidate decomposition:

```math
\boxed{C(p)=I^+(p)\cup I^-(p)\cup E(p)}
```

The two strict-interior sets $I^+(p)$ and $I^-(p)$ recover horizontal-edge relative interiors from opposite sides. The exceptional set $E(p)$ contains candidates for hits on non-horizontal edges and polygon vertices.

### 2. Parent-Difference XOR Encoding

Under the validated containment-forest contract, the active strict-interior candidates are either empty or a complete ancestor chain. Assign each node an internal token and define its parent-difference token:

```math
u_i=i+1,\qquad u_\bot=0,
```

```math
\delta_i=u_i\oplus u_{\operatorname{parent}(i)}.
```

Along a complete chain, intermediate tokens cancel:

```math
\bigoplus_{j=0}^{k}\delta_{i_j}=u_{i_k}.
```

The scan can therefore recover the deepest active node without explicitly storing the full candidate set. This property relies on the validated forest and sibling-interior disjointness; it does not hold for arbitrary candidate sets.

### 3. Global Dual-State Scanline

A single global sweep maintains two XOR states and a separate boundary-candidate channel:

| Event | Role |
|:---:|---|
| `PLUS` | Updates the positive-perturbation state |
| `MINUS` | Updates the negative-perturbation state |
| `POINT` | Collects non-horizontal edge and vertex boundary candidates |

All events at the same column are aggregated before decoding. The two decoded states and the `POINT` candidate are resolved using the depth/operation/user-ID priority order. The paper proves the candidate decomposition, XOR cancellation, and correctness of the abstract scan.

### 4. Exact Numeric Predicates and C17 Implementation

The implementation uses exact geometric predicates over the dyadic values represented by binary64 coordinate bit patterns, a fixed-capacity 72-limb (2304-bit) integer representation, certified floating-point filters, and guarded fast paths for crossing-column computation. The paper analyzes the correspondence between the abstract scan and the C17 implementation under its stated geometric, floating-point, workspace, object-lifetime, and aliasing preconditions.

## Experimental Results

The paper compares DualTopoFill (DTF) with the current sequential-overwrite baseline, SequentialPolygonFill (SPF), through their **validated scan interfaces**. Each case has 30 paired measurements. We compute a median per case, form the case-level speedup $s_i=T_{S,i}/T_{D,i}$, and report the geometric mean across cases.

<div align="center">
<table>
<thead><tr><th align="center">PolyTopoBench</th><th align="center">Synthetic TRSB S01–S05</th><th align="center">TIGER</th></tr></thead>
<tbody><tr>
<td align="center"><h2>1.609×</h2><strong>4,616 cases</strong></td>
<td align="center"><h2>7.203×</h2><strong>516 cases</strong></td>
<td align="center"><h2>1.391×</h2><strong>928 cases</strong></td>
</tr></tbody>
</table>
</div>

**Aggregate results**

<table>
<thead>
<tr><th>Dataset</th><th align="right">Cases</th><th align="right">SPF scan median</th><th align="right">DTF scan median</th><th align="right">Geometric-mean speedup</th><th align="right">SPF wins / ties / DTF wins</th></tr>
</thead>
<tbody>
<tr><td><strong>PolyTopoBench</strong></td><td align="right">4,616</td><td align="right">0.089875 ms</td><td align="right">0.040775 ms</td><td align="right"><strong>1.609×</strong></td><td align="right">926 / 2 / 3,688</td></tr>
<tr><td><strong>Synthetic S01–S05</strong></td><td align="right">516</td><td align="right">0.125675 ms</td><td align="right">0.017600 ms</td><td align="right"><strong>7.203×</strong></td><td align="right">2 / 2 / 512</td></tr>
<tr><td><strong>TIGER</strong></td><td align="right">928</td><td align="right">2.093775 ms</td><td align="right">1.602550 ms</td><td align="right"><strong>1.391×</strong></td><td align="right">4 / 0 / 924</td></tr>
</tbody>
</table>

<sub>Time columns are the cross-case medians of the per-case 30-run medians. Speedups are computed per case and then summarized by a geometric mean; these are different aggregation procedures. Values above 1 favor DTF.</sub>

### Subgroup Speedup Breakdown

![Per-case geometric-mean scan speedups by dataset subgroup](./assets/performance_breakdown.svg)

### Case-Bootstrap Intervals

Cases are resampled with replacement 10,000 times per group, and the geometric mean of case-level speedups is recomputed:

<table>
<thead><tr><th>Dataset / stratum</th><th align="right">Cases</th><th align="right">95% percentile interval</th></tr></thead>
<tbody>
<tr><td>PolyTopoBench, all</td><td align="right">4,616</td><td align="right">[1.584, 1.634]</td></tr>
<tr><td>PolyTopoBench, empty</td><td align="right">657</td><td align="right">[0.635, 0.645]</td></tr>
<tr><td>PolyTopoBench, non-empty</td><td align="right">3,959</td><td align="right">[1.852, 1.898]</td></tr>
<tr><td>Synthetic S01–S05</td><td align="right">516</td><td align="right">[6.612, 7.856]</td></tr>
<tr><td>TIGER</td><td align="right">928</td><td align="right">[1.381, 1.401]</td></tr>
</tbody>
</table>

**Performance depends on input composition.** DTF is slower on the 657-case PolyTopoBench empty stratum (0.640×), but faster on the 3,959 non-empty cases (1.874×). The overall 1.609× result does not imply a uniform advantage across all inputs.

### Logical Pixel Writes

An independent counter build recorded the following logical pixel writes; these counters were collected separately from the timing runs.

<table>
<thead><tr><th>Dataset</th><th align="right">SPF writes</th><th align="right">DTF writes</th><th align="right">Reduction</th></tr></thead>
<tbody>
<tr><td>PolyTopoBench</td><td align="right">1,466,679,800</td><td align="right">1,210,056,704</td><td align="right"><strong>17.50%</strong></td></tr>
<tr><td>Synthetic S01–S05</td><td align="right">2,276,889,248</td><td align="right">122,029,952</td><td align="right"><strong>94.64%</strong></td></tr>
<tr><td>TIGER</td><td align="right">4,367,180,059</td><td align="right">3,288,156,160</td><td align="right"><strong>24.71%</strong></td></tr>
</tbody>
</table>

These are logical pixel-write counts, not CPU store-instruction counts, cache traffic, memory-bus transactions, or measured memory-bandwidth reductions.

### Scan-Workspace Cost

Workspace excludes input geometry and output rasters; it is not process RSS.

| Dataset | SPF median | DTF median | SPF maximum | DTF maximum |
|---|---:|---:|---:|---:|
| PolyTopoBench | 16,820 B | 16,428 B | 117,288 B | 149,560 B |
| Synthetic S01–S05 | 70,752 B | 89,184 B | 2,261,000 B | 2,850,824 B |
| TIGER | 6,070,428 B | 7,957,644 B | 294,670,072 B | 384,135,824 B |

DTF's maximum workspace is larger in all three groups; its median workspace is also larger on Synthetic and TIGER.

## Evaluation Protocol and Scope

- **Environment:** Windows 11 x64, MSVC 19.52.37029 (Toolset 14.52.37025), C17 Release, Ninja; 20 logical CPUs and one worker.
- **Timing boundary:** the measured functions are `dtf_rasterize_validated` and `spf_rasterize_validated`. Geometry validation, workspace queries and allocation, input loading and conversion, hashing, and independent reference rasterization are excluded. These are scan-time measurements, not end-to-end API or application speedups.
- **Coverage:** 6,060 timed cases. The frozen Synthetic suite contains 20,516 candidate cases, but only the 516 accepted S01–S05 cases were timed. S06 contributes correctness and counting evidence only.
- **Baseline and attribution:** the comparison is against the current complete DTF and SPF implementations. No enhanced SPF+ baseline or DTF component ablation was evaluated. The measured gains cannot be attributed to XOR encoding, caching, row replay, sorting, or any individual memory-write optimization in isolation.
- **External validity:** measurements come from one Windows/MSVC environment. Case-bootstrap intervals describe resampling variation across evaluated cases; they are not confidence intervals across machines, benchmark runs, or a population of independent inputs.

## Code and Reproduction

The repository contains the C17 implementation and evaluation entry points accompanying the paper:

- [DualTopoFill scan implementation](./src/dualtopofill/)
- [Exact geometry predicates and validation](./src/common/)
- [SequentialPolygonFill comparison implementation](./src/sequential_polygon_fill/)
- [Public C interfaces](./include/)
- [Evaluation runner](./run.py) · [Evaluation configuration](./config/README.md)
- [Frozen Synthetic TRSB suite](./datasets/synthetic/README.md)
- [PolyTopoBench data preparation](./real_data/README.md) · [TIGER data preparation](./real_data/TIGER_README.md)

Build and run the native tests:

```bash
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DDUALTOPOFILL_BUILD_COMPARISON=ON
cmake --build build
ctest --test-dir build --output-on-failure
```

The frozen Synthetic TRSB cases and references are included. PolyTopoBench validation annotations and TIGER source/prepared data must be obtained and prepared separately.

## Preprint Status

The manuscript is complete and being prepared for its first arXiv submission. The public preprint has not yet been posted, so no arXiv identifier or formal citation is available. The arXiv link, identifier, and BibTeX entry will be added after public release.

## License

The source code in this repository is distributed under the [MIT License](./LICENSE).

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

$$
\pi_i=(d_i,h_i,-\text{id}_i),\qquad
h_i=
\begin{cases}
1,&\text{HOLE},\\
0,&\text{PAINT}.
\end{cases}
$$

Greater depth wins; at equal depth, HOLE precedes PAINT; if both are equal, the smaller user ID wins. A `HOLE` is a zero-label candidate in this priority competition, not an irreversible geometric subtraction. A deeper `PAINT` descendant can therefore create a labeled region inside a hole.

## Core Contributions

### 1. Dual-Perturbation Decomposition

For a pixel center $p=(X,Y)$, define two anisotropic symbolic perturbations:

$$
p^\sigma_\varepsilon=
(X+\varepsilon,\;Y+\sigma\varepsilon^2),
\qquad \sigma\in\{+1,-1\},\quad \varepsilon>0.
$$

Here $\varepsilon$ is a mathematical positive infinitesimal; the implementation does not evaluate it numerically or construct floating-point offset points.

The paper proves the closed-region candidate decomposition:

$$
\boxed{C(p)=I^+(p)\cup I^-(p)\cup E(p)}
$$

The two strict-interior sets $I^+(p)$ and $I^-(p)$ recover horizontal-edge relative interiors from opposite sides. The exceptional set $E(p)$ contains candidates for hits on non-horizontal edges and polygon vertices.

### 2. Parent-Difference XOR Encoding

Under the validated containment-forest contract, the active strict-interior candidates are either empty or a complete ancestor chain. Assign each node an internal token and define its parent-difference token:

$$
u_i=i+1,\qquad u_\bot=0,
$$

$$
\delta_i=u_i\oplus u_{\text{parent}(i)}.
$$

Along a complete chain, intermediate tokens cancel:

$$
\bigoplus_{j=0}^{k}\delta_{i_j}=u_{i_k}.
$$

The scan can therefore recover the deepest active node without explicitly storing the full candidate set. This property relies on the validated forest and sibling-interior disjointness; it does not hold for arbitrary candidate sets.

### 3. Global Dual-State Scanline

A single global sweep maintains two XOR states and a separate boundary-candidate channel:

- **`PLUS`** updates the positive-perturbation state.
- **`MINUS`** updates the negative-perturbation state.
- **`POINT`** collects non-horizontal edge and vertex boundary candidates.

All events at the same column are aggregated before decoding. The two decoded states and the `POINT` candidate are resolved using the depth/operation/user-ID priority order. The paper proves the candidate decomposition, XOR cancellation, and correctness of the abstract scan.

### 4. Exact Numeric Predicates and C17 Implementation

The implementation uses exact geometric predicates over the dyadic values represented by binary64 coordinate bit patterns, a fixed-capacity 72-limb (2304-bit) integer representation, certified floating-point filters, and guarded fast paths for crossing-column computation. The paper analyzes the correspondence between the abstract scan and the C17 implementation under its stated geometric, floating-point, workspace, object-lifetime, and aliasing preconditions.

## Experimental Results

The paper compares DualTopoFill (DTF) with the current sequential-overwrite baseline, SequentialPolygonFill (SPF), through their **validated scan interfaces**. Each case has 30 paired measurements. We compute a median per case, form the case-level speedup $s_i=T_{S,i}/T_{D,i}$, and report the geometric mean across cases.

![Benchmark performance cards showing speedup, case count, scan medians, and wins](./assets/benchmark-performance-en.svg)

<sub>Time values are the cross-case medians of per-case 30-run medians. Speedups are computed per case and then summarized by geometric mean; these are different aggregation procedures. Values above 1 favor DTF.</sub>

### Subgroup Speedup Breakdown

![Per-case geometric-mean scan speedups by dataset subgroup](./assets/performance_breakdown.svg)

### Case-Bootstrap Intervals

Cases are resampled with replacement 10,000 times per group, and the geometric mean of case-level speedups is recomputed:

![95% case-bootstrap percentile intervals for case-level geometric-mean speedups](./assets/benchmark-bootstrap-en.svg)

**Performance depends on input composition.** DTF is slower on the 657-case PolyTopoBench empty stratum (0.640×), but faster on the 3,959 non-empty cases (1.874×). The overall 1.609× result does not imply a uniform advantage across all inputs.

### Logical Pixel Writes and Scan Workspace

![Logical pixel-write reductions and SPF/DTF median and maximum scan-workspace comparisons across the three datasets](./assets/benchmark-resources-en.svg)

“Writes” refers to logical pixel-write counts, not CPU store instructions, cache traffic, memory-bus transactions, or measured memory-bandwidth reductions. These counts come from an independent counter build, not hardware counters collected during the 30-run timing measurements.

Workspace excludes input geometry and output rasters; it is not process RSS. DTF's maximum workspace is larger in all three dataset groups, and its median workspace is also larger on Synthetic and TIGER.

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

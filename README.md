<div align="center">

# DualTopoFill

**Dual-Perturbation XOR Scanline Rasterization for Priority-Resolved Hierarchical Polygon Labeling**

*Paper companion repository · ISO C17 implementation*

<sub>Manuscript prepared for arXiv submission. The public preprint link and citation will be added after posting.</sub>

</div>

## Paper and Problem

This repository accompanies the manuscript **“DualTopoFill: Dual-Perturbation XOR Scanline Rasterization for Priority-Resolved Hierarchical Polygon Labeling.”**

The paper studies deterministic pixel-center labeling over validated forests of nested simple polygon rings. Each ring has an explicit parent, a `PAINT` or `HOLE` operation, and a class label. For every pixel center, the output is determined by the highest-priority closed-region candidate under the lexicographic order:

1. greater hierarchy depth;
2. `HOLE` before `PAINT` at equal depth;
3. smaller user identifier when depth and operation are equal.

A `HOLE` is a zero-label candidate in this priority competition, rather than an irreversible geometric subtraction. A deeper `PAINT` descendant can therefore produce a labeled island inside a hole.

## Core Contributions

### 1. Dual-Perturbation Decomposition

The method uses two anisotropic symbolic perturbations,

\[
(X+\varepsilon,\;Y+\varepsilon^2)
\qquad\text{and}\qquad
(X+\varepsilon,\;Y-\varepsilon^2),
\]

together with an exceptional candidate set for points on non-horizontal edges and at vertices. The paper proves the closed-region decomposition

\[
C(p)=I^+(p)\cup I^-(p)\cup E(p).
\]

The two perturbation states represent the relative interiors of horizontal-edge boundaries from opposite sides; the exceptional set restores the remaining boundary candidates.

### 2. Parent-Difference XOR Encoding

Under the validated containment-forest contract, the active strict-interior candidates at a perturbed point are either empty or a complete ancestor chain. Assign each node an internal token \(u_i=i+1\), and define its parent-difference token as

\[
\delta_i=u_i\oplus u_{\operatorname{parent}(i)}.
\]

XOR accumulation along an active ancestor chain cancels all intermediate tokens and leaves the token of its deepest node. This gives a compact representation of the deepest active region without explicitly maintaining the full candidate set at each sample.

### 3. Global Dual-State Scanline

A global event sweep maintains the two XOR states and a separate boundary-candidate channel:

- `PLUS` updates the positive-perturbation state;
- `MINUS` updates the negative-perturbation state;
- `POINT` contributes exceptional boundary candidates.

All events at the same column are aggregated before decoding. The decoded states and the boundary candidate are then resolved using the paper's depth/operation/identifier priority order.

### 4. Exact C17 Realization

The implementation uses exact predicates over the dyadic values represented by binary64 coordinates, a fixed-capacity 72-limb (2304-bit) integer representation, certified floating-point filters, and guarded fast paths for crossing-column computation. The paper establishes the correspondence between the abstract scan and the audited C17 implementation under its stated geometric, floating-point, workspace, lifetime, and aliasing preconditions.

## Experimental Results

The paper compares the validated scan interfaces of DualTopoFill (DTF) and the current SequentialPolygonFill (SPF) implementation. Each case has 30 paired measurements. The speedup is computed per case from the two 30-run medians, then summarized as a geometric mean across cases.

<table>
<thead>
<tr>
<th align="left">Dataset</th>
<th align="right">Timed cases</th>
<th align="right">SPF scan median</th>
<th align="right">DTF scan median</th>
<th align="right">Geometric-mean speedup</th>
<th align="right">DTF wins</th>
</tr>
</thead>
<tbody>
<tr>
<td>PolyTopoBench</td>
<td align="right">4,616</td>
<td align="right">0.089875 ms</td>
<td align="right">0.040775 ms</td>
<td align="right"><strong>1.609×</strong></td>
<td align="right">3,688 / 4,616</td>
</tr>
<tr>
<td>Synthetic TRSB (S01–S05)</td>
<td align="right">516</td>
<td align="right">0.125675 ms</td>
<td align="right">0.017600 ms</td>
<td align="right"><strong>7.203×</strong></td>
<td align="right">512 / 516</td>
</tr>
<tr>
<td>TIGER</td>
<td align="right">928</td>
<td align="right">2.093775 ms</td>
<td align="right">1.602550 ms</td>
<td align="right"><strong>1.391×</strong></td>
<td align="right">924 / 928</td>
</tr>
</tbody>
</table>

The corresponding 95% case-bootstrap percentile intervals for geometric-mean speedup are:

| Dataset / stratum | Cases | 95% interval |
|---|---:|---:|
| PolyTopoBench, all | 4,616 | [1.584, 1.634] |
| Synthetic TRSB S01–S05 | 516 | [6.612, 7.856] |
| TIGER | 928 | [1.381, 1.401] |
| PolyTopoBench, empty | 657 | [0.635, 0.645] |
| PolyTopoBench, non-empty | 3,959 | [1.852, 1.898] |

**Input dependence matters:** DTF is slower on the PolyTopoBench empty stratum (0.640×) but faster on its non-empty stratum (1.874×). The overall PolyTopoBench result should therefore not be interpreted as a uniform advantage across all inputs.

An independent counter build also recorded reductions in logical pixel writes relative to SPF:

| Dataset | Logical pixel-write reduction |
|---|---:|
| PolyTopoBench | 17.50% |
| Synthetic TRSB S01–S05 | 94.64% |
| TIGER | 24.71% |

These are logical write counts, not CPU store-instruction counts, cache traffic, or measured memory-bandwidth reductions.

## Evaluation Scope and Limitations

- **Timing boundary:** the reported numbers measure `dtf_rasterize_validated` and `spf_rasterize_validated`. Geometry validation, workspace queries and allocation, input loading and conversion, hashing, and independent reference generation are outside the timed interval. They are scan-time results, not end-to-end API or application speedups.
- **Environment:** Windows 11 x64, MSVC 19.52, 20 logical CPUs, one worker, and 30 paired measurements per timed case.
- **Baseline and attribution:** the comparison is against the current SPF implementation. No enhanced SPF+ baseline or DTF component ablation was evaluated; the measured gains cannot be attributed to XOR encoding or any individual optimization in isolation.
- **External validity:** measurements come from one machine and one compiler environment. They do not establish cross-platform performance.
- **Resource trade-off:** DTF's maximum scan workspace is larger in all three dataset groups; its median workspace is also larger on Synthetic and TIGER.

The case-bootstrap intervals describe variation across the evaluated cases. They are not confidence intervals across independent machines, benchmark runs, or a population of inputs.

## Code and Reproduction

The repository contains the C17 implementation and evaluation entry points used to study the method:

- [DualTopoFill scan implementation](./src/dualtopofill/)
- [Exact geometry predicates and validation](./src/common/)
- [SequentialPolygonFill comparison implementation](./src/sequential_polygon_fill/)
- [Public C interfaces](./include/)
- [Evaluation runner](./run.py) · [Evaluation configuration](./config/README.md)
- [Frozen Synthetic TRSB suite](./datasets/synthetic/README.md)
- [PolyTopoBench data preparation](./real_data/README.md) · [TIGER data preparation](./real_data/TIGER_README.md)

A minimal native build and test:

~~~bash
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DDUALTOPOFILL_BUILD_COMPARISON=ON
cmake --build build
ctest --test-dir build --output-on-failure
~~~

The frozen TRSB cases and references are included in the repository. PolyTopoBench validation annotations and TIGER source/prepared data must be obtained and prepared separately.

**Reproducibility note.** The manuscript records the timed build revision as `e4c7ac5e68c1b3c3d120e6602ee78e6e90706749`. This commit is not present in the current public GitHub history, so the current `main` branch should not be assumed to be byte-identical to the exact benchmark snapshot. The manuscript also does not claim that a complete public reproduction package is currently available. The exact evaluation snapshot and any additional redistribution-permitted data should be linked here when they are made available.

## Preprint and Citation

**Status:** manuscript prepared for arXiv submission; no public arXiv identifier has been assigned yet.

The arXiv link and BibTeX citation will be added here after the preprint is publicly posted.

## License

The source code in this repository is distributed under the [MIT License](./LICENSE).

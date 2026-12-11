<div align="center">

# DualTopoFill

**Dual-Perturbation XOR Scanline Rasterization for Hierarchical Polygon Labeling**

面向层级多边形标签栅格化的 ISO C17 算法研究项目

[项目简介](#project-overview) · [核心算法](#core-algorithm) · [层级语义](#hierarchical-topology-and-label-semantics) · [构建测试](#build-and-test) · [评测基准](#benchmark)

</div>

## Project Overview

DualTopoFill 面向具有显式父子拓扑关系的多边形环集合，将矢量几何转换为 `uint32_t` 像素标签栅格。每个环通过 `PAINT` 或 `HOLE` 操作表达区域类别与背景关系，输出依据像素中心及层级优先级确定。

项目的研究重点是**如何在扫描线栅格化中维护层级拓扑状态，并准确处理像素中心与多边形边界相交的情形**。

仓库提供两种实现用于研究与对照：

- **DualTopoFill**：基于双扰动状态与父链 XOR 差分的全局扫描算法。
- **SequentialPolygonFill**：按多边形顺序执行的参考基线。

两种实现共享几何验证和栅格数据契约。核心库采用 ISO C17 编写，通过 CMake 构建。

## Core Algorithm

DualTopoFill 的核心由三个相互配合的机制组成：

| 核心机制 | 方法说明 |
|---|---|
| **Dual Perturbation** | 在扫描过程中维护两套扰动状态，分别累计边事件对扫描状态的影响。 |
| **Parent-chain XOR Difference** | 将多边形与其父环之间的层级关系编码为 XOR 差分，在边事件处增量更新拓扑状态。 |
| **Exact Boundary Events** | 将像素中心恰好落在边界上的事件独立识别，并与区域内部状态共同参与标签判定。 |

通过上述机制，算法在扫描过程中综合处理层级状态、边界命中和候选区域优先级，生成最终像素标签。实现见 [`src/dualtopofill/`](./src/dualtopofill/)。

## Hierarchical Topology and Label Semantics

输入由显式声明父子关系的多边形环组成，标签语义遵循以下规则：

- **PAINT**：为区域写入非零 `class_id`。
- **HOLE**：将区域标记为背景，标签值为 `0`。
- **层级优先级**：更深层的环优先；同一深度下 `HOLE` 优先于 `PAINT`；仍相同时由较小的环 ID 决定。

因此，孔洞内部可以通过更深层的 `PAINT` 环重新形成有效类别区域。输入几何需满足项目定义的有效性与父子拓扑约束；不符合契约的几何会被验证器拒绝，而不会被静默修复。

栅格采用像素中心判定，输出类型为 `uint32_t`，背景值为 `0`。公共数据结构与接口见 [`polygon_fill_types.h`](./include/polygon_fill_types.h) 和 [`dualtopofill.h`](./include/dualtopofill.h)。

## Build and Test

**环境要求：** 64 位 C17 编译器、CMake 3.20+、Ninja。

在项目根目录构建并运行原生测试：

~~~bash
cmake -S . -B build -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DDUALTOPOFILL_BUILD_COMPARISON=ON

cmake --build build
ctest --test-dir build --output-on-failure
~~~

CMake 会构建 `dualtopofill` 与 `sequential_polygon_fill` 静态库；启用 `DUALTOPOFILL_BUILD_COMPARISON` 后同时构建原生回归测试。

## Benchmark

项目提供多层次的正确性与性能评测：

| Benchmark | 评测内容 |
|---|---|
| **TRSB Synthetic** | 冻结合成拓扑与多边形案例，用于正确性、复杂度和可扩展性分析；共 20,516 个案例。 |
| **PolyTopoBench** | 基于真实建筑、道路及植被标注数据的矢量栅格化评测。 |
| **TIGER** | 基于行政区划及多层级地理边界数据的栅格化评测。 |

统一评测入口为 [`run.py`](./run.py)。PolyTopoBench 与 TIGER 的原始数据需按各自适配说明在本地准备：[PolyTopoBench](./real_data/README.md) · [TIGER](./real_data/TIGER_README.md)。合成基准说明见 [TRSB](./datasets/synthetic/README.md)。

性能结论应结合具体数据、编译器、硬件和评测配置解读；本项目不将单一环境下的测量结果表述为跨平台通用结论。

## License

本项目采用 [MIT License](./LICENSE)。

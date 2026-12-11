<div align="center">
<h1>DualTopoFill</h1>
<p><strong>Dual-Perturbation XOR Scanline Rasterization for Priority-Resolved Hierarchical Polygon Labeling</strong></p>
<p>论文配套代码与实验结果</p>
<p><a href="./README_EN.md">English</a> · <a href="./LICENSE">MIT License</a></p>
<p>
<img src="https://img.shields.io/badge/Language-C17-00599C?style=flat-square" alt="C17">
<img src="https://img.shields.io/badge/Content-Paper%20%26%20Code-5267A8?style=flat-square" alt="Paper and Code">
<img src="https://img.shields.io/badge/Preprint-arXiv%20preparation-B7791F?style=flat-square" alt="arXiv preparation">
<img src="https://img.shields.io/badge/License-MIT-2F855A?style=flat-square" alt="MIT License">
</p>
</div>

---

## 论文与研究问题

本仓库对应论文 **“DualTopoFill: Dual-Perturbation XOR Scanline Rasterization for Priority-Resolved Hierarchical Polygon Labeling”**，研究具有显式父子关系的嵌套简单多边形环集合，如何在像素中心处进行确定性的标签栅格化。

每个多边形环具有父节点、`PAINT` 或 `HOLE` 操作以及类别标签。对于像素中心 $p$，算法从所有覆盖该点的闭区域候选中，按照以下优先级选出唯一胜者：

$$
\pi_i=(d_i,h_i,-\text{id}_i),\qquad
h_i=
\begin{cases}
1,&\text{HOLE},\\
0,&\text{PAINT}.
\end{cases}
$$

优先级按字典序取最大值：**层级更深者优先；同一深度下 HOLE 优先于 PAINT；仍相同时，用户 ID 较小者优先。**

`HOLE` 是参与优先级竞争的零标签候选，并非对父区域执行不可逆的几何减法。因此，更深层的 `PAINT` 子区域可以在孔洞内部重新产生有效标签。

## 核心创新

### 1. 双扰动闭区域分解

对像素中心 $p=(X,Y)$，定义两组各向异性的符号扰动：

$$
p^\sigma_\varepsilon=
(X+\varepsilon,\;Y+\sigma\varepsilon^2),
\qquad \sigma\in\{+1,-1\},\quad \varepsilon>0.
$$

其中 $\varepsilon$ 是数学上的正无穷小，算法实现不会实际计算该数值，也不会构造浮点偏移点。

论文证明，闭区域候选集合可以分解为：

$$
\boxed{C(p)=I^+(p)\cup I^-(p)\cup E(p)}
$$

- $I^+(p)$、$I^-(p)$：两组扰动点对应的严格内部候选集合。
- $E(p)$：像素中心落在非水平边或多边形顶点上的特殊候选集合。

两组扰动从相反侧覆盖水平边的相对内部；非水平边命中和顶点命中则由特殊候选集合补足。该分解完整恢复闭区域语义，而不是依赖单次扰动近似边界。

### 2. 父链差分 XOR 编码

在经过验证的多边形包含森林中，任一扰动点的严格内部候选集合要么为空，要么构成一条完整的祖先链。

为每个节点定义内部编码，并将父子关系表示为 XOR 差分：

$$
u_i=i+1,\qquad u_\bot=0,
$$

$$
\delta_i=u_i\oplus u_{\text{parent}(i)}.
$$

沿祖先链累积 $\delta_i$ 时，中间节点编码成对抵消，最终只留下最深层节点的编码：

$$
\bigoplus_{j=0}^{k}\delta_{i_j}=u_{i_k}.
$$

因此，扫描状态无需显式保存完整候选集合，即可恢复当前扰动方向下最深层的有效多边形。该性质依赖输入验证所保证的包含森林与兄弟区域内部互斥条件，并不适用于任意候选集合。

### 3. 全局双状态扫描线

算法在一次全局扫描中维护两组 XOR 状态，以及独立的边界候选通道：

- **`PLUS`**：更新正扰动方向的 XOR 状态。
- **`MINUS`**：更新负扰动方向的 XOR 状态。
- **`POINT`**：收集非水平边命中和顶点命中的特殊候选。

同一列的全部事件先聚合，再解码 XOR 状态，最后与 `POINT` 候选一起按层级、操作和用户 ID 优先级确定像素标签。论文给出了闭区域候选分解、祖先链 XOR 抵消以及抽象扫描算法的正确性证明。

### 4. 精确数值谓词与 C17 实现

实现层面采用以下机制：

- 将 binary64 坐标解释为其位模式所表示的精确二进制有理数（dyadic values），用于精确几何谓词。
- 使用固定容量的 72-limb（2304-bit）整数表示。
- 通过带误差界的浮点过滤器和受保护的快速路径减少精确计算开销。
- 对交点列计算使用经过约束验证的整数网格特化与浮点快速路径。

论文分析了抽象扫描算法与 C17 实现之间的对应关系；该结论依赖论文明确列出的几何输入、浮点运算、工作区、对象生命周期及别名约束。

## 实验结果

论文比较 DualTopoFill（DTF）与当前顺序覆盖基线 SequentialPolygonFill（SPF）的**已验证扫描接口**。每个案例进行 30 组配对测量，先计算每个案例的 30 次测量中位数，再计算案例级加速比 $s_i=T_{S,i}/T_{D,i}$，最后对案例级加速比取几何平均数。

### 各数据集总体性能

<p align="center"><img src="./assets/tables/performance-zh.svg" width="760" alt="各数据集总体性能"></p>

<details>
<summary>展开文本表格（可复制数据）</summary>

<table align="center" width="92%" border="1" frame="hsides" rules="rows">
<thead><tr><th scope="col" align="left">数据集（计时案例数）</th><th scope="col" align="right">SPF 中位时间<br>（ms）</th><th scope="col" align="right">DTF 中位时间<br>（ms）</th><th scope="col" align="right">几何平均加速比</th></tr></thead>
<tbody>
<tr><td align="left">PolyTopoBench<br><sub>n = 4,616</sub></td><td align="right">0.089875</td><td align="right">0.040775</td><td align="right"><strong>1.609×</strong></td></tr>
<tr><td align="left">Synthetic TRSB S01–S05<br><sub>n = 516</sub></td><td align="right">0.125675</td><td align="right">0.017600</td><td align="right"><strong>7.203×</strong></td></tr>
<tr><td align="left">TIGER<br><sub>n = 928</sub></td><td align="right">2.093775</td><td align="right">1.602550</td><td align="right"><strong>1.391×</strong></td></tr>
</tbody>
</table>

</details>

<p align="center"><sub>扫描时间为各案例 30 次测量中位数的跨案例中位数；加速比为逐案例计算后再取几何平均。两者统计口径不同。加速比大于 1 表示 DTF 更快。</sub></p>

### 案例胜负统计

<p align="center"><img src="./assets/tables/wins-zh.svg" width="760" alt="案例胜负统计"></p>

<details>
<summary>展开文本表格（可复制数据）</summary>

<table align="center" width="78%" border="1" frame="hsides" rules="rows">
<thead><tr><th scope="col" align="left">数据集</th><th scope="col" align="right">SPF 胜出</th><th scope="col" align="right">平局</th><th scope="col" align="right">DTF 胜出</th></tr></thead>
<tbody>
<tr><td align="left">PolyTopoBench</td><td align="right">926</td><td align="right">2</td><td align="right">3,688</td></tr>
<tr><td align="left">Synthetic TRSB S01–S05</td><td align="right">2</td><td align="right">2</td><td align="right">512</td></tr>
<tr><td align="left">TIGER</td><td align="right">4</td><td align="right">0</td><td align="right">924</td></tr>
</tbody>
</table>

</details>

### 分组加速比

**PolyTopoBench 子组**

<p align="center"><img src="./assets/tables/poly-subgroups-zh.svg" width="760" alt="PolyTopoBench 子组"></p>

<details>
<summary>展开文本表格（可复制数据）</summary>

<table align="center" width="76%" border="1" frame="hsides" rules="rows">
<thead><tr><th scope="col" align="left">PolyTopoBench 子组</th><th scope="col" align="right">几何平均加速比</th></tr></thead>
<tbody>
<tr><td align="left">Deventer road</td><td align="right"><strong>2.195×</strong></td></tr>
<tr><td align="left">Deventer unvegetated</td><td align="right"><strong>1.865×</strong></td></tr>
<tr><td align="left">Deventer vegetation</td><td align="right"><strong>3.150×</strong></td></tr>
<tr><td align="left">Inria building</td><td align="right"><strong>1.410×</strong></td></tr>
<tr><td align="left">空案例子集</td><td align="right"><strong>0.640×</strong></td></tr>
<tr><td align="left">非空案例子集</td><td align="right"><strong>1.874×</strong></td></tr>
</tbody>
</table>

</details>

**Synthetic TRSB 子组**

<p align="center"><img src="./assets/tables/synthetic-subgroups-zh.svg" width="760" alt="Synthetic TRSB 子组"></p>

<details>
<summary>展开文本表格（可复制数据）</summary>

<table align="center" width="78%" border="1" frame="hsides" rules="rows">
<thead><tr><th scope="col" align="left">Synthetic 子组</th><th scope="col" align="right">案例数</th><th scope="col" align="right">几何平均加速比</th></tr></thead>
<tbody>
<tr><td align="left">S01</td><td align="right">60</td><td align="right"><strong>9.858×</strong></td></tr>
<tr><td align="left">S02</td><td align="right">144</td><td align="right"><strong>14.421×</strong></td></tr>
<tr><td align="left">S03</td><td align="right">96</td><td align="right"><strong>5.589×</strong></td></tr>
<tr><td align="left">S04</td><td align="right">120</td><td align="right"><strong>3.242×</strong></td></tr>
<tr><td align="left">S05</td><td align="right">96</td><td align="right"><strong>7.304×</strong></td></tr>
</tbody>
</table>

</details>

**TIGER 图层与栅格分辨率**

<p align="center"><img src="./assets/tables/tiger-resolution-zh.svg" width="760" alt="TIGER 图层与栅格分辨率"></p>

<details>
<summary>展开文本表格（可复制数据）</summary>

<table align="center" width="90%" border="1" frame="hsides" rules="rows">
<thead><tr><th scope="col" align="left">TIGER 图层</th><th scope="col" align="right">512</th><th scope="col" align="right">1,024</th><th scope="col" align="right">2,048</th><th scope="col" align="right">4,096</th></tr></thead>
<tbody>
<tr><td align="left">bg</td><td align="right">1.527×</td><td align="right">1.449×</td><td align="right">1.274×</td><td align="right">1.339×</td></tr>
<tr><td align="left">block</td><td align="right">1.573×</td><td align="right">1.469×</td><td align="right">1.339×</td><td align="right">1.290×</td></tr>
<tr><td align="left">county</td><td align="right">1.601×</td><td align="right">1.452×</td><td align="right">1.172×</td><td align="right">1.307×</td></tr>
<tr><td align="left">tract</td><td align="right">1.516×</td><td align="right">1.442×</td><td align="right">1.255×</td><td align="right">1.334×</td></tr>
</tbody>
</table>

</details>

<p align="center"><sub>每个 TIGER 单元格包含 58 个县级案例；数值为案例级几何平均扫描加速比。PolyTopoBench 任务组与空/非空案例分层是交叉视图，不应视为互斥分区。</sub></p>

### 案例 Bootstrap 区间

每组案例进行 10,000 次有放回重采样，重新计算案例级加速比的几何平均数：

<p align="center"><img src="./assets/tables/bootstrap-zh.svg" width="760" alt="案例 Bootstrap 区间"></p>

<details>
<summary>展开文本表格（可复制数据）</summary>

<table align="center" width="84%" border="1" frame="hsides" rules="rows">
<thead><tr><th scope="col" align="left">数据范围</th><th scope="col" align="right">案例数</th><th scope="col" align="right">95% 百分位区间</th></tr></thead>
<tbody>
<tr><td align="left">PolyTopoBench（全部）</td><td align="right">4,616</td><td align="right"><strong>[1.584, 1.634]</strong></td></tr>
<tr><td align="left">PolyTopoBench（空案例）</td><td align="right">657</td><td align="right"><strong>[0.635, 0.645]</strong></td></tr>
<tr><td align="left">PolyTopoBench（非空案例）</td><td align="right">3,959</td><td align="right"><strong>[1.852, 1.898]</strong></td></tr>
<tr><td align="left">Synthetic S01–S05</td><td align="right">516</td><td align="right"><strong>[6.612, 7.856]</strong></td></tr>
<tr><td align="left">TIGER</td><td align="right">928</td><td align="right"><strong>[1.381, 1.401]</strong></td></tr>
</tbody>
</table>

</details>

**输入分布会影响性能。** PolyTopoBench 的空案例子集加速比为 0.640×，DTF 在该子集上慢于 SPF；非空案例子集为 1.874×。因此，整体 1.609× 不代表 DTF 对所有输入都更快。

### 逻辑像素写入量

<p align="center"><img src="./assets/tables/logical-writes-zh.svg" width="760" alt="逻辑像素写入量"></p>

<details>
<summary>展开文本表格（可复制数据）</summary>

<table align="center" width="92%" border="1" frame="hsides" rules="rows">
<thead><tr><th scope="col" align="left">数据集</th><th scope="col" align="right">SPF 写入次数</th><th scope="col" align="right">DTF 写入次数</th><th scope="col" align="right">减少比例</th></tr></thead>
<tbody>
<tr><td align="left">PolyTopoBench</td><td align="right">1,466,679,800</td><td align="right">1,210,056,704</td><td align="right"><strong>17.50%</strong></td></tr>
<tr><td align="left">Synthetic S01–S05</td><td align="right">2,276,889,248</td><td align="right">122,029,952</td><td align="right"><strong>94.64%</strong></td></tr>
<tr><td align="left">TIGER</td><td align="right">4,367,180,059</td><td align="right">3,288,156,160</td><td align="right"><strong>24.71%</strong></td></tr>
</tbody>
</table>

</details>

<p align="center"><sub>“写入量”指逻辑像素写入次数，不代表 CPU store 指令数、缓存流量、内存总线事务或实测内存带宽下降。计数来自独立计数构建，并非 30 次计时运行中的硬件计数器。</sub></p>

### 扫描工作区

**中位工作区**

<p align="center"><img src="./assets/tables/workspace-median-zh.svg" width="760" alt="扫描工作区中位数"></p>

<details>
<summary>展开文本表格（可复制数据）</summary>

<table align="center" width="82%" border="1" frame="hsides" rules="rows">
<thead><tr><th scope="col" align="left">数据集</th><th scope="col" align="right">SPF 中位工作区（B）</th><th scope="col" align="right">DTF 中位工作区（B）</th></tr></thead>
<tbody>
<tr><td align="left">PolyTopoBench</td><td align="right">16,820</td><td align="right">16,428</td></tr>
<tr><td align="left">Synthetic S01–S05</td><td align="right">70,752</td><td align="right">89,184</td></tr>
<tr><td align="left">TIGER</td><td align="right">6,070,428</td><td align="right">7,957,644</td></tr>
</tbody>
</table>

</details>

**最大工作区**

<p align="center"><img src="./assets/tables/workspace-maximum-zh.svg" width="760" alt="扫描工作区最大值"></p>

<details>
<summary>展开文本表格（可复制数据）</summary>

<table align="center" width="82%" border="1" frame="hsides" rules="rows">
<thead><tr><th scope="col" align="left">数据集</th><th scope="col" align="right">SPF 最大工作区（B）</th><th scope="col" align="right">DTF 最大工作区（B）</th></tr></thead>
<tbody>
<tr><td align="left">PolyTopoBench</td><td align="right">117,288</td><td align="right">149,560</td></tr>
<tr><td align="left">Synthetic S01–S05</td><td align="right">2,261,000</td><td align="right">2,850,824</td></tr>
<tr><td align="left">TIGER</td><td align="right">294,670,072</td><td align="right">384,135,824</td></tr>
</tbody>
</table>

</details>

<p align="center"><sub>工作区不包含输入几何和输出栅格，也不等同于进程 RSS。DTF 的最大工作区在三个数据集上均高于 SPF；中位工作区在 Synthetic 和 TIGER 上也更高。</sub></p>

## 实验设置与结论边界

- **环境：** Windows 11 x64、MSVC 19.52.37029（Toolset 14.52.37025）、C17 Release、Ninja；20 个逻辑 CPU，单 worker。
- **计时范围：** 测量 `dtf_rasterize_validated` 与 `spf_rasterize_validated`。几何验证、工作区查询与分配、输入读取与转换、哈希及独立参考栅格化均不在计时区间内。因此结果是扫描阶段耗时，不是端到端 API 或应用加速比。
- **数据范围：** 共计 6,060 个计时案例。Synthetic 完整冻结套件包含 20,516 个候选案例，但性能测试仅覆盖 S01–S05 的 516 个已接受案例；S06 仅用于正确性和计数证据，不计入性能结果。
- **基线与归因：** 对比的是当前完整 DTF 和 SPF 实现，没有评测增强版 SPF+，也没有进行 DTF 组件消融。因此不能把测得的加速单独归因于 XOR 编码、缓存、行重放、排序或某一项内存写入优化。
- **外部有效性：** 性能数据来自单台 Windows/MSVC 环境。案例 Bootstrap 区间反映已测案例集合的重采样变化，不代表跨机器、跨运行批次或独立输入总体的置信区间。

## 代码与复现入口

本仓库提供论文对应的 C17 实现及评测入口：

- [DualTopoFill 扫描实现](./src/dualtopofill/)
- [精确几何谓词与几何验证](./src/common/)
- [SequentialPolygonFill 对照实现](./src/sequential_polygon_fill/)
- [公共 C 接口](./include/)
- [评测入口](./run.py) · [评测配置说明](./config/README.md)
- [Synthetic TRSB 数据集说明](./datasets/synthetic/README.md)
- [PolyTopoBench 数据准备](./real_data/README.md) · [TIGER 数据准备](./real_data/TIGER_README.md)

构建并运行原生测试：

```bash
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DDUALTOPOFILL_BUILD_COMPARISON=ON
cmake --build build
ctest --test-dir build --output-on-failure
```

Synthetic TRSB 的冻结案例与参考结果包含在仓库中。PolyTopoBench 验证标注以及 TIGER 原始/准备后数据需按相应数据说明单独获取和准备。

## 论文状态

论文已完成，正在准备首次 arXiv 提交。公开预印本尚未发布，因此暂时没有 arXiv 编号和正式引用信息。待 arXiv 版本公开后，将在此补充论文链接、编号及 BibTeX 引用。

## 许可证

本仓库代码采用 [MIT License](./LICENSE)。

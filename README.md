<div align="center">

# DualTopoFill

**Dual-Perturbation XOR Scanline Rasterization for Priority-Resolved Hierarchical Polygon Labeling**

基于双扰动与父链异或差分的层级多边形优先级栅格化算法研究项目

[算法原理](#算法原理) · [输入与栅格契约](#输入模型与栅格语义) · [快速开始](#快速开始) · [C API](#c-api-快速示例) · [评测与复现](#评测与复现)

</div>

---

## 项目简介

DualTopoFill 是一个面向**层级多边形类别栅格化**的 ISO C17 研究与工程实现。输入为显式声明父子关系的多边形环森林，输出为 `uint32_t` 像素标签图。

项目包含两种可对照的栅格化算法：

| 算法 | 核心方法 | 项目定位 |
|---|---|---|
| [SequentialPolygonFill](./src/sequential_polygon_fill/) | 按多边形优先级逐环扫描，后写入的标签覆盖先前结果 | 顺序填充基线 |
| [DualTopoFill](./src/dualtopofill/) | 双符号扰动、父链 XOR 差分、精确边界事件与全局扫描 | 研究算法 |

两种实现共享同一套几何验证逻辑、输入模型和像素标签契约。项目同时提供：

- **C17 静态库**：CMake 目标 `dualtopofill` 与 `sequential_polygon_fill`。
- **可复用验证上下文**：同一多边形集合可以验证一次，再分别交给两种算法栅格化。
- **原生回归测试**：公共头文件隔离、链接检查、工作区与验证上下文测试。
- **统一评测入口**：正确性、核心扫描性能、真实数据应用和诊断模式。
- **可审计实验材料**：输入与构建哈希、逐案例结果、拒绝原因、计数和运行清单。

本仓库关注算法契约、可复现实现和测量方法；不预设跨硬件通用的性能结论。性能结果应以指定机器、编译器和数据配置生成的实验报告为准。

## 算法原理

### 1. 层级拓扑与标签优先级

每个多边形环包含唯一 ID、父环 ID、操作类型和类别标签。父子关系由输入显式给出，不根据环面积、方向或扫描结果猜测。

对像素中心 \((x+0.5,\ y+0.5)\)，按闭区域覆盖关系确定候选环。发生多个候选环竞争时，优先级依次为：

1. **层级更深的环优先**；
2. **同一深度下，HOLE 优先于 PAINT**；
3. **前两项相同时，环 ID 较小者优先**。

PAINT 输出其非零 `class_id`；HOLE 输出背景标签 `0`。因此，位于孔洞内部的更深层 PAINT 岛可以重新写入类别标签。

### 2. 双算法对照

| 维度 | SequentialPolygonFill | DualTopoFill |
|---|---|---|
| 扫描组织 | 按环顺序处理 | 对整个环集合进行全局扫描 |
| 覆盖解析 | 按优先级逐步覆盖已有标签 | 在扫描事件处解析层级状态与候选标签 |
| 拓扑信息 | 使用共享验证得到的父子关系 | 使用父链 XOR 差分更新扫描状态 |
| 边界处理 | 由公共扫描几何谓词处理 | 额外处理双扰动状态与精确边界事件 |
| 写入方式 | 顺序填充与覆盖 | 合并连续同标签区间后写入 span |

### 3. DualTopoFill 扫描流程

DualTopoFill 在扫描过程中维护两套符号扰动状态。边事件使用父链异或差分更新状态；像素中心恰好落在边界上的情况通过独立的精确边界事件处理。事件按列分组，在标签发生变化时提交连续像素区间。

~~~mermaid
flowchart TD
    A["显式父子关系的多边形环森林"] --> B["共享几何与拓扑验证"]
    B --> C["扫描边与边界事件准备"]
    C --> D["双符号扰动状态"]
    D --> E["父链 XOR 差分更新"]
    E --> F["按列归并事件"]
    F --> G["层级优先级与边界标签解析"]
    G --> H["合并连续同标签区间"]
    H --> I["uint32_t 标签栅格"]
~~~

算法实现位于 [src/dualtopofill/](./src/dualtopofill/)，共享几何谓词、验证和写入契约位于 [src/common/](./src/common/)。公共 API 保证成功时每个逻辑像素恰好写入一次；当 `stride_pixels > width` 时，行尾 padding 保持不变。

## 输入模型与栅格语义

公共数据结构定义在 [polygon_fill_types.h](./include/polygon_fill_types.h)，DualTopoFill API 定义在 [dualtopofill.h](./include/dualtopofill.h)。

### 多边形环

| 字段 | 含义 |
|---|---|
| `id` | 唯一且有效的多边形 ID |
| `parent_id` | 直接父环 ID；根环使用 `DTF_NO_PARENT` |
| `operation` | `PAINT` 或 `HOLE` |
| `class_id` | PAINT 的非零类别标签；HOLE 输出背景值 0 |
| `points` | 由 `double x, y` 组成的顶点数组 |
| `point_count` | 顶点数，至少为 3 |

### 几何与拓扑准入

输入在栅格化前必须满足项目的几何验证契约，主要包括：

- 坐标为有限数，且位于图像坐标范围内；图像宽高为正，最大不超过 \(2^{52}\)。
- 环至少包含 3 个顶点，面积非零，不允许连续重复顶点或自交。
- 环采用**隐式闭合**：最后一个顶点自动连接第一个顶点，输入数组不要重复追加首点。
- 多边形 ID 唯一；父 ID 必须存在且父链不能形成环。
- 根环必须为 PAINT，父子操作必须交替；HOLE 必须严格位于其直接父环内部。
- 未声明的嵌套关系和不符合契约的内部重叠会被拒绝，不会自动修复或静默推断拓扑。

验证失败时可通过 `dtf_error` 获取错误码、多边形 ID、关联 ID 和顶点索引。完整错误码见 [polygon_fill_types.h](./include/polygon_fill_types.h)。

### 栅格输出

- 数据类型：`uint32_t`。
- 背景标签：固定为 `0`（v0.1）。
- `stride_pixels`：必须大于或等于图像宽度。
- 像素判定位置：像素中心。
- 输出失败保证：公共栅格化 API 在失败时保持输出缓冲区不变。
- 成功写入：每个逻辑像素写入一次；行尾 padding 不被改写。

## 快速开始

### 环境要求

| 组件 | 要求 |
|---|---|
| C 编译器 | 64 位 ISO C17 工具链 |
| CMake | 3.20 或更新版本 |
| 构建工具 | Ninja |
| 测试工具 | CTest |
| Python | 3.11 或更新版本，用于统一评测入口 |

评测支持的编译器配置包括 `msvc`、`clang_cl`、`clang` 和 `gcc`。示例配置默认选择 MSVC x64 Release；使用其他编译器时，请在命令行指定对应 profile，并确保该工具链可被发现。

### 1. 构建静态库

在项目根目录执行：

~~~bash
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build
~~~

构建后提供两个静态库目标：

- `dualtopofill`
- `sequential_polygon_fill`

公共头文件位于 `include/`。应用通过 CMake 链接对应目标即可使用。

### 2. 构建并运行原生回归测试

~~~cmd
cmake -S . -B build-test -G Ninja ^
  -DCMAKE_BUILD_TYPE=Release ^
  -DDUALTOPOFILL_BUILD_COMPARISON=ON
cmake --build build-test
ctest --test-dir build-test --output-on-failure
~~~

上面的续行符 `^` 适用于 Windows CMD。PowerShell 或 Bash 可将命令写成单行，或将 `^` 替换为对应 shell 的续行符。

该选项会构建公共 API smoke tests、验证上下文测试和原生评测宿主。统一评测的 `--build-only` 也会执行 Release 构建、CTest 和原生接口回归。

### 3. 配置 Python 评测环境

将示例配置复制为本机配置：

~~~powershell
Copy-Item config/benchmark.example.toml config/benchmark.local.toml
~~~

或：

~~~bash
cp config/benchmark.example.toml config/benchmark.local.toml
~~~

编辑 `config/benchmark.local.toml` 中的数据根目录和 TIGER prepared 目录。该文件已加入 `.gitignore`，不会被提交。

~~~bash
python --version
python run.py --check-env --compiler msvc
python run.py --build-only --compiler msvc
~~~

若使用其他编译器，将 `msvc` 替换为 `clang_cl`、`clang` 或 `gcc`。TIGER 评测还需要安装额外的 Python 地理空间依赖：

~~~bash
python -m pip install -r requirements.txt
~~~

## C API 快速示例

以下示例展示一次性验证并栅格化。调用者负责提供像素缓冲区和工作区；核心库不替调用者分配或释放这些内存。

~~~c
#include "dualtopofill.h"

#include <stdio.h>
#include <stdlib.h>

enum { WIDTH = 64, HEIGHT = 64 };

int main(void)
{
    const dtf_point points[] = {
        {8.0, 8.0},
        {56.0, 8.0},
        {56.0, 56.0},
        {8.0, 56.0}
    };

    const dtf_polygon polygons[] = {
        {
            1u,
            DTF_NO_PARENT,
            DTF_OPERATION_PAINT,
            7u,
            points,
            sizeof(points) / sizeof(points[0])
        }
    };

    uint32_t pixels[WIDTH * HEIGHT] = {0};
    dtf_raster raster = {pixels, WIDTH, HEIGHT, WIDTH, 0};

    size_t workspace_bytes = 0;
    size_t workspace_alignment = 0;
    dtf_error error = {0};

    dtf_status status = dtf_workspace_size(
        1, 4, HEIGHT, &workspace_bytes, &workspace_alignment);

    if (status != DTF_STATUS_OK) {
        fprintf(stderr, "workspace query failed: %d\n", (int)status);
        return 1;
    }

    /* malloc 提供满足本 API 自然对齐要求的存储。 */
    void *workspace = malloc(workspace_bytes);
    if (workspace == NULL) {
        fprintf(stderr, "workspace allocation failed\n");
        return 1;
    }

    status = dtf_rasterize(
        polygons, 1, &raster, workspace, workspace_bytes, &error);

    free(workspace);

    if (status != DTF_STATUS_OK) {
        fprintf(stderr, "rasterization failed: status=%d, error=%d, polygon=%u\n",
                (int)status, (int)error.code, (unsigned)error.polygon_id);
        return 1;
    }

    printf("center pixel label: %u\n", (unsigned)pixels[32 * WIDTH + 32]);
    return 0;
}
~~~

### 共享验证上下文

当同一输入需要交给两种算法时，建议使用共享验证 API，避免重复执行几何验证：

1. 使用 `pf_validation_workspace_size` 查询验证工作区。
2. 调用 `pf_validate_geometry` 创建只读的 `pf_validated_geometry` 上下文。
3. 分别调用 `spf_scan_workspace_size` 和 `dtf_scan_workspace_size` 查询扫描工作区。
4. 调用 `spf_rasterize_validated` 与 `dtf_rasterize_validated`。

相关声明见 [geometry_validation.h](./include/geometry_validation.h) 和 [sequential_polygon_fill_api.h](./include/sequential_polygon_fill_api.h)。工作区大小和对齐要求应在运行时通过 API 查询，不要硬编码为固定 ABI 常量。

## 评测与复现

统一入口为 [run.py](./run.py)，配置说明见 [config/README.md](./config/README.md)，完整默认参数见 [benchmark.example.toml](./config/benchmark.example.toml)。

### 评测模式

| 模式 | 用途 | 主要行为 |
|---|---|---|
| `correctness` | 正确性验证 | 输入准入、双算法逐字节栅格对照、公共 API 回归和参考哈希检查 |
| `performance` | 核心扫描性能 | 每个案例共享验证一次，配对测量两个已验证栅格化入口 |
| `application` | 真实数据应用 | 分阶段记录 PolyTopoBench / TIGER 应用处理时间 |
| `diagnostic` | 复杂度与实现诊断 | 保留包含验证的公共调用计时，并提供插桩与解析规模用例 |

### 常用命令

**运行合成数据正确性检查：**

~~~bash
python run.py --mode correctness --datasets synthetic
~~~

**运行小规模性能烟测：**

~~~bash
python run.py --mode performance --datasets synthetic \
  --case-limit 8 --repeats 1 --warmup 0
~~~

**运行 PolyTopoBench：**

~~~bash
python run.py --mode correctness --datasets polytopobench
python run.py --mode performance --datasets polytopobench --case-limit 8 --repeats 1 --warmup 0
~~~

**运行 TIGER 指定县与分辨率：**

~~~bash
python run.py --mode correctness --datasets tiger --tiger-county 06003
python run.py --mode application --datasets tiger \
  --tiger-county 06003 --tiger-resolutions 64 128 --application-repeats 1
~~~

**运行解析复杂度诊断：**

~~~bash
python run.py --mode diagnostic --complexity-sizes 32 128
~~~

**评测自定义 JSONL / JSONL.GZ 输入：**

~~~bash
python run.py --mode correctness --data path/to/cases.jsonl.gz
~~~

**根据已有原始证据重新生成报告：**

~~~bash
python run.py --regenerate-report results/evaluation_<UTC时间戳>
~~~

更多参数包括 `--config`、`--compiler`、`--datasets`、`--case-limit`、`--polytopobench-task`、`--tiger-county`、`--tiger-resolutions`、`--repeats`、`--warmup`、`--workers` 和 `--results-root`。查看完整参数：

~~~bash
python run.py --help
~~~

### 计时口径

性能模式测量的是已验证公共栅格化函数：

- SequentialPolygonFill：`spf_rasterize_validated`
- DualTopoFill：`dtf_rasterize_validated`

每个案例只执行一次共享几何验证。验证、工作区查询与分配、输入转换、哈希和独立参考计算均位于核心扫描计时区间之外。默认每案例配对测量 30 次；PolyTopoBench 和 TIGER 默认预热 2 次，Synthetic TRSB 默认预热 3 次。可通过命令行或 TOML 配置覆盖。

逐案例加速比由两种算法的扫描中位数计算；汇总提供几何平均数、中位数和胜平负。诊断模式中的 `public_call_ns` 则对应包含几何验证的完整公共调用，不能与核心扫描计时混为一谈。

### 数据集

| 数据集 | 内容 | 默认规模 / 说明 |
|---|---|---|
| [TRSB Synthetic](./datasets/synthetic/README.md) | 冻结合成多边形与拓扑案例 | 20,516 个案例；S01–S05 共 516 个性能案例，S06 共 20,000 个可靠性正确性案例 |
| [PolyTopoBench Adapter](./real_data/README.md) | INRIA Building、Deventer Road、Vegetation、Unvegetated 四个 validation 任务 | 共 4,796 个图像案例；需要在配置中指定本地数据目录 |
| [TIGER Adapter](./real_data/TIGER_README.md) | County、Tract、Block Group、Block 与 Composite | 每县、每图层、每分辨率构成完整案例；需要准备好的 GeoPackage 和身份索引 |

TRSB 数据及冻结哈希清单已随仓库提供。PolyTopoBench 和 TIGER 原始数据不随仓库分发，需要按各自适配说明准备，并在本机配置中填写路径。TIGER 在示例配置中默认关闭；启用前请完成数据准备并填写 `prepared_dir`。

### 结果目录

每次评测会新建独立的 `results/evaluation_<UTC时间戳>/`，不会覆盖之前的实验。主要产物包括：

~~~text
results/evaluation_<UTC时间戳>/
├── report.md
├── comparison.csv
├── audit/
│   ├── manifest.json
│   ├── rejected.csv
│   ├── execution.log
│   └── scan_counters.csv
├── sequential_polygon_fill/
├── dualtopofill/
└── application/                 # application 模式生成
~~~

- `report.md`：理论复杂度、核心算法性能、应用阶段评价和验证范围。
- `comparison.csv`：按案例、任务、数据集及输入类别汇总的结果。
- `audit/manifest.json`：运行配置、环境、编译器、输入与构建证据哈希。
- `audit/rejected.csv`：被拒绝案例及失败原因。
- 算法目录：逐案例原始测量、工作区查询和输入 / 栅格哈希。
- `application/`：真实数据应用模式的阶段原值和汇总。

报告再生成会先校验原始证据的 SHA-256，再在新的时间戳目录写出报告。性能数据应与同一份 manifest 中记录的编译器、构建参数、硬件和输入哈希一起解读。

## 项目结构

~~~text
DualTopoFill/
├── include/                         # 对外 C API 与公共数据结构
├── src/
│   ├── common/                      # 几何谓词、拓扑验证、栅格写入契约
│   ├── dualtopofill/                # DualTopoFill 实现
│   └── sequential_polygon_fill/     # 顺序填充基线
├── compare/                         # 原生评测宿主、回归测试与独立参考
├── datasets/
│   └── synthetic/                   # TRSB 冻结合成基准
├── real_data/
│   ├── adapters/                    # PolyTopoBench / TIGER 适配器
│   └── tests/                       # 真实数据适配与评测测试
├── config/                          # 统一评测配置
├── tools/                           # 构建、评测、报告与归档工具
├── run.py                            # 统一评测入口
├── CMakeLists.txt
├── requirements.txt                  # TIGER 评测的 Python 依赖
└── LICENSE
~~~

## 研究资料归档

Windows 环境可使用 [pack_project.bat](./tools/pack_project.bat) 生成优化研究资料包。脚本会核验最近一次通过的完整性能评测，并将当前源码、研究资料、冻结 TRSB 输入和对应评测证据归档到 `temp/`。

~~~cmd
tools\pack_project.bat --no-pause
~~~

已有归档可通过 PowerShell 脚本校验：

~~~powershell
powershell.exe -NoProfile -File tools/pack_project.ps1 -VerifyArchive "temp\DualTopoFill_Optimization_<UTC时间戳>.zip"
~~~

## 版本与许可

- 当前 CMake 项目版本：`0.1.0`
- 语言标准：ISO C17
- 许可协议：[MIT License](./LICENSE)


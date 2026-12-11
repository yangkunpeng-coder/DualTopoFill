# DualTopoFill

DualTopoFill 是一个 ISO C17 多边形类别栅格化研究项目。输入是带类别和父子关系的多边形环，输出是像素类别图。

## 算法简介

| 算法 | 栅格化方法 |
|---|---|
| [SequentialPolygonFill](src/sequential_polygon_fill/) | 顺序填充基线。按覆盖优先级逐环扫描，后写入的像素标签覆盖先前标签。 |
| [DualTopoFill](src/dualtopofill/) | 使用双符号扰动、父链异或差分和精确边界事件，在全局扫描中为每个逻辑像素写入一次。 |

两种算法共享几何验证和拓扑契约。输入是显式声明父 ID 的简单环森林，根为 PAINT，HOLE 必须严格位于直接父环内。以像素中心判定闭区域覆盖，标签按更深层、同深度 HOLE 优先、较小环 ID 的顺序确定。HOLE 与背景标签为 0。

C 调用者可以链接 CMake 静态目标 `dualtopofill`，通过[公共头文件](include/dualtopofill.h)查询工作空间、验证几何并生成栅格。算法原理和证明见[研究文档索引](doc/README.md)。

同一个多边形集合需要交给两种算法时，可以用 `pf_validate_geometry` 创建只读上下文，再调用各自的已验证栅格化入口。CMake 调用者可链接 `sequential_polygon_fill` 和 `dualtopofill`。[共享验证 API 与调用示例](doc/Geometry_Validation_API.md)

## 环境配置

评测需要 64 位 Python 3.11+、CMake 3.20+、Ninja、CTest 和 C17 编译器。默认使用 MSVC x64 Release。本机示例使用 Conda `common_env`、Visual Studio 2026 和 Windows SDK。评测会通过 Visual Studio Developer Command Prompt 初始化 x64 工具链。TIGER 还需要 `numpy`、`pyogrio`、`pyproj` 和 `shapely`。

```cmd
conda activate common_env
python -m pip install -r requirements.txt
python run.py --check-env --compiler msvc
python run.py --build-only --compiler msvc
python -m unittest discover -s real_data/tests -v
```

MSVC 默认构建到 `build/cl`。`--build-only` 运行 CTest、公共接口回归和独立精确数值用例。评测优先读取 `config/benchmark.local.toml`，没有本地文件时读取 `config/benchmark.example.toml`。修改配置中的数据根目录和 TIGER 已准备目录后即可运行。路径及工具链配置见[配置说明](config/README.md)。

| 数据集 | 默认范围 |
|---|---|
| [PolyTopoBench](real_data/README.md) | 四个独立 validation 任务，共 4,796 个案例。 |
| [TIGER](real_data/TIGER_README.md) | 每县、每图层、每配置分辨率一个完整案例。每县每分辨率另做 Composite 正确性检查，应用层记录其处理时间。 |
| [TRSB 合成基准](datasets/synthetic/README.md) | 20,516 个案例做正确性检查，其中 S01–S05 的 516 个案例进入性能计时。 |

## run.py 使用

```cmd
python run.py --help
python run.py --mode correctness --datasets polytopobench tiger synthetic
python run.py --mode performance --datasets synthetic --case-limit 8 --repeats 1 --warmup 0
python run.py --mode application --datasets polytopobench tiger --application-repeats 1
python run.py --mode diagnostic --complexity-sizes 32 128
python run.py --mode correctness --data "path\to\cases.jsonl.gz"
python run.py --regenerate-report "results\evaluation_<UTC时间戳>"
```

- `correctness` 执行共享准入、双算法逐字节对照、完整公共 API 回归和参考哈希检查。
- `performance` 调用一次 `pf_validate_geometry`，复用同一上下文配对测量 `spf_rasterize_validated` 和 `dtf_rasterize_validated`。`--repeats N` 默认 30 次。真实数据默认预热 2 次，Synthetic TRSB 默认 3 次。`--warmup N` 可覆盖全部数据集，`--synthetic-warmup N` 可单独覆盖合成数据。默认单工作进程，配对顺序由种子和案例 ID 确定。
- `application` 独立测量 PolyTopoBench 和 TIGER 的应用阶段。`--application-repeats N` 默认 1 次。TIGER 从 prepared GeoPackage 与已审计的身份索引开始，报告四层处理与 Composite。
- `diagnostic` 保留包含验证的旧公共调用计时 `public_call_ns` 和独立插桩结果。`--complexity-sizes 32 128` 运行有独立解析解的嵌套环用例。
- `--config`、`--datasets` 和 `--compiler` 选择配置、数据集和编译器。烟测可用 `--case-limit` 限制各 PolyTopoBench 任务及 Synthetic 的案例数，用 `--polytopobench-task`、`--tiger-county`、`--tiger-resolutions` 选择真实数据范围。
- `--data` 接受 JSONL 或 JSONL.GZ，结果使用合成数据的 CSV 槽位，审计中标识自定义输入。具有本地旧冻结文件时，可用 `--legacy-synthetic` 或 `--quick` 重跑对应的历史案例范围。

## 结果与复验

每次运行创建 `results/evaluation_<UTC时间戳>/`。`report.md` 分别给出理论复杂度、算法性能和真实应用评价。两个算法目录保存逐案例的原始测量、工作区查询、输入哈希及栅格哈希。`comparison.csv` 汇总每案例、任务、数据集和空/非空输入的统计，`audit/` 保存配置、拒绝原因、插桩计数和日志。端到端模式额外生成 `application/` 的阶段原值和汇总。

核心区间覆盖公共已验证接口内的扫描准备、边和事件处理、状态更新及完整稠密栅格写入。几何验证、内存分配、参考检查与哈希位于区间之外。逐案例加速比基于配对扫描中位数，主汇总采用几何平均数和中位数。工作空间分列独立扫描区、共享验证保留区和完整公共调用空间。理论依据和应用归属规则见 [三层评测规范 v3.0](doc/DualTopoFill_实验设计与评价体系_v3.0.md)。

`--regenerate-report` 核对原始证据的 SHA-256，在新的时间戳目录重建报告。历史 schema 1 继续按原来的完整公共调用口径生成。`--results-root` 指定输出根目录。[结果字段与统计口径](doc/Evaluation_Results.md)

## 优化研究资料包

在 Windows 双击 `tools\pack_project.bat`。脚本核验最近一次通过的完整性能评测，在项目的 `temp/` 下生成 `DualTopoFill_Optimization_<UTC时间戳>.zip`。归档包含当前源码、研究文档、冻结 TRSB 输入、该轮逐案例结果及可采集的诊断资料。`research_audit/` 记录硬件、实际编译参数、Git 状态、文件哈希和材料缺项。

脚本保留逐案例测量原字节，对归档内机器相关路径做脱敏处理。可在终端加 `--no-pause` 执行，也可单独重新校验已有 ZIP。

```cmd
tools\pack_project.bat --no-pause
powershell.exe -NoProfile -File tools\pack_project.ps1 -VerifyArchive "temp\DualTopoFill_Optimization_<UTC时间戳>.zip"
```

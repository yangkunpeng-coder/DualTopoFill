# 统一评测配置

将 [benchmark.example.toml](benchmark.example.toml) 复制为 `benchmark.local.toml`，填入本机路径。可以通过 `python run.py --config <配置文件>` 使用其他配置。配置中的相对路径基于仓库根目录，正式选择由命令行同名选项覆盖。

| 配置项 | 用途 |
|---|---|
| `paths.build`、`paths.results` | 构建和结果根目录。MSVC 使用构建根目录下的 `cl`。 |
| `build.performance_profiles` | 所选模式使用的编译器列表，默认 `["msvc"]`。 |
| `build.vs_roots` | 可选的 Visual Studio 搜索路径。也可通过 vswhere 或现有 Developer Command Prompt 找到安装。 |
| `toolchains.<profile>` | 是否可选、编译器显式路径、搜索提示、可选的版本要求。 |
| `benchmark.mode` | `correctness` 验证、`performance` 核心扫描、`application` 真实应用、`diagnostic` 完整 API 诊断。 |
| `benchmark.repeats`、`warmup`、`synthetic_warmup` | 核心扫描每案例 30 次配对测量，真实数据默认每算法预热 2 次，Synthetic TRSB 默认 3 次。 |
| `benchmark.workers`、`order_seed` | 工作进程默认 1 个，种子控制可复现的配对顺序。 |
| `benchmark.reference_samples`、`reference_work_limit` | 每任务独立参考抽样上限及单案例工作量预算。 |
| `application.repeats` | 每个真实任务或县域分辨率的端到端重复次数，默认 1。 |
| `datasets.synthetic.root` | 冻结 TRSB 清单及六个子集的位置。 |
| `datasets.polytopobench.root`、`tasks` | 源数据根目录及正式 validation 任务列表。根目录需含 `tasks.json` 与四项验证标注。 |
| `datasets.tiger.root`、`prepared_dir`、`files` | 原始 ZIP 与通过准备和审计的目录。准备目录包含 GeoPackage、身份映射、数据清单及 SHA-256 清单。 |
| `datasets.tiger.resolutions`、`padding`、`target_crs` | 栅格最长边、边缘留白和准备数据的源 CRS。 |
| `datasets.tiger.independent`、`composite` | 启用算法层的独立图层计时与 Composite。组成 Composite 的图层参加正确性检查。应用层始终分别记录各图层，并按配置记录 Composite。 |

数据集的 `enabled` 控制默认选择。`--datasets` 显式选择范围，应用模式接受真实数据。工具链支持 `msvc`、`clang_cl`、`clang` 和 `gcc`，默认 MSVC x64 Release 与 Ninja。评测记录实际驱动、构建参数、版本及库的 SHA-256。指定编译器路径无法使用时该工具链失败。

新示例使用配置 schema 2。原有 schema 1 的本地文件继续读取，保留 `benchmark.warmup` 作为真实数据预热值。缺少 `synthetic_warmup` 时使用 3，缺少 `application.repeats` 时使用 1。命令行 `--warmup N` 覆盖所有数据集，随后可用 `--synthetic-warmup N` 单独指定 Synthetic。`--application-repeats` 只控制真实应用重复。

```cmd
python run.py --check-env --compiler msvc
python run.py --mode performance --config config/benchmark.local.toml --datasets synthetic --case-limit 8 --repeats 1 --warmup 0
python run.py --mode application --datasets tiger --tiger-county 06003 --tiger-resolutions 64 128 --application-repeats 1
```

命令、输入 SHA-256、有效配置、构建和验证状态都随结果写入 `audit/manifest.json`。[统一入口和结果格式](../README.md)

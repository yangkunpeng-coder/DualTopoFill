# TRSB v1.0 — Topological Rasterization Synthetic Benchmark

该合成基准比较 SequentialPolygonFill 与 DualTopoFill。冻结输入为六类 `cases.jsonl.gz` 与对应的 `expected.jsonl.gz`。`manifest.json` 记录文件 SHA-256、案例总量及构造族。

| 子集 | 案例数 | 主要论文用途 |
|---|---:|---|
| S01_complexity | 60 | 严格复杂度分离；单行、宽二维、倾斜二维、双分支 |
| S02_coverage | 144 | 重复覆盖消除、固定主要规模的覆盖重数控制 |
| S03_topology | 96 | 深度、一般包含森林及混合结构 |
| S04_scalability | 120 | P、V、N 规模变化 |
| S05_computational | 96 | 活动边、事件分布、扫描连贯性与局限 |
| S06_reliability | 20,000 | 分类、拓扑、闭边界、精度、拒绝非法输入 |
| 总计 | 20,516 | 516个性能案例；16,000个合法及4,000个非法辅助案例 |

## 执行

在 `common_env` 中从项目根目录运行。

```cmd
python run.py --mode correctness --datasets synthetic
python run.py --mode performance --datasets synthetic --repeats 1 --warmup 0
```

评测核对所有数据和独立参考的 SHA-256。S01–S05 另核对冻结的像素写入计数。S06 用于正确性检查。结果写入新的 `results/evaluation_<UTC时间戳>/`，历史结果可直接保留。

再生：`python tools/synthetic_generate.py --legacy datasets/synthetic --out datasets/synthetic_reproduced`（输出目录必须空或不存在）。旧 D3 已经内嵌于新数据，不需保留旧数据目录。跨 Python/zlib 版本可能影响 gzip 二进制字节；应比较解压后的规范化记录及数学预期。正式测试仍使用本次冻结的 SHA-256 文件。

统一评测的计时边界和结果说明见[项目 README](../../README.md)。

# TIGER v0.2.4

评测以只读方式打开已准备的 `TIGER.gpkg`、源 ZIP、身份映射及审计清单。每个县、图层、分辨率对应一个完整案例。默认图层顺序为 County、Tract、Block Group、Block，四层使用同一县域画布。

```cmd
python run.py --mode correctness --datasets tiger
python run.py --mode performance --datasets tiger --repeats 1 --warmup 0
python run.py --mode application --datasets tiger --tiger-county 06003 --tiger-resolutions 64 128 --application-repeats 1
python run.py --mode diagnostic --datasets tiger --tiger-county 06003 --tiger-resolutions 512
```

在 `config/benchmark.local.toml` 填写 `datasets.tiger.root` 和 `prepared_dir`。适配器保持源 CRS，并精确核验二进制平移和缩放。GeoPackage、源文件和相关清单的 SHA-256 以及身份映射、CRS、要素和案例规模随本轮记录。坐标规则和完整环树转换依据见[TIGER Adapter](../doc/TIGER_Topology_Adapter.md)。

每个完整图层共享验证一次，SequentialPolygonFill 和 DualTopoFill 复用上下文。涉及精确孔洞分区的图层还与源环树的闭像素中心参考栅格比较。几何拒绝、源身份、错误位置及相关部件和环写入 `audit/rejected.csv`。Composite 以较深层的非零类别覆盖较浅层，另用独立的逆序归属检查核验结果。Composite 的结果哈希保存在审计清单。

应用模式从 prepared GeoPackage 读取与已审计的身份索引开始。汇总按县域和分辨率分别记录四层与 Composite。源 ZIP 校验、身份索引准备和发布预检单独记录，最终输出为内存栅格。[应用计时与阶段归属](../doc/DualTopoFill_实验设计与评价体系_v3.0.md)

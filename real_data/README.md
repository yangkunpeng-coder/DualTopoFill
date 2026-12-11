# DualTopoFill — PolyTopoBench Adapter

版本：0.1.0  
适配目标：PolyTopoBench v1.0 的四个 validation COCO JSON 文件  
Adapter 依赖 Python 标准库。统一评测使用项目的 Release 构建产物。

正式评测由项目统一入口执行。

## 1. 接入范围

默认接入四个独立任务：

| 任务 | 图像数 | Annotation 数 | 源数据文件 |
|---|---:|---:|---|
| `inria/building` | 3,500 | 55,128 | `inria/building/val.json` |
| `deventer/road` | 432 | 918 | `deventer/road/val.json` |
| `deventer/vegetation` | 432 | 4,906 | `deventer/vegetation/val.json` |
| `deventer/unvegetated` | 432 | 3,300 | `deventer/unvegetated/val.json` |

Adapter 不下载、不修改、不覆盖原始数据。默认只读取 validation split。

## 2. 已核实的原始 schema

PolyTopoBench v1.0 的标注文件采用 COCO 风格 JSON：

- 顶层包含 `images`、`annotations`、`categories`。
- 每个 annotation 对应一个 polygon instance。
- `segmentation` 是 ring 列表。
- `segmentation[0]` 是 exterior ring。
- `segmentation[1:]` 是该 annotation 的 interior rings（holes）。
- 每个 ring 是 `[x1,y1,x2,y2,...]` 的扁平数组。
- 坐标是 512×512 patch 内的像素坐标，左上角为原点，X 向右、Y 向下。
- 每个 ring 通过重复首点闭合。
- `images[]` 中包含 `id`、`file_name`、`width`、`height`。

实际审计发现四个任务的所有图像尺寸均为 512×512，所有观测 ring 均采用重复首点闭合。`tasks.json` 中四份 val annotation SHA-256 与本地文件均匹配。

**图像文件说明：** 当前下载目录只有标注 JSON、README、LICENSE 和 tasks.json，没有对应 `images/val` 图像目录。当前算法只栅格化矢量几何，宽高可从 COCO JSON 读取，因此不阻止几何实验；若后续需要影像底图叠加、目视质量评估或图像条件分析，再单独下载影像文件。

## 3. 转换规则

每个源图像生成一个独立 DualTopoFill case。没有 annotation 的图像也保留为空 `polygons: []` 的 case。

### Exterior

- 分配 case 内唯一的正整数 `id`。
- `parent_id = null`。
- `operation = "PAINT"`。
- 单任务的 `class_id` 使用源 COCO `category_id`（当前为 100）。

### Interior ring

- 每个 hole ring 单独映射为一个 polygon。
- `operation = "HOLE"`。
- `parent_id` 指向所属 annotation 的 exterior polygon ID。
- `class_id = null`，对应当前 ABI 中的背景值 0。

### 坐标与 ring 闭合

- 坐标采用恒等转换，不缩放、不平移、不裁剪。
- 如果 ring 最后一个坐标点与第一个坐标点完全相同，只移除最后一个重复闭合点；DualTopoFill 会隐式连接最后一点和第一点。
- 只移除一个闭合点；不删除其他重复点、不修复自交、不做 buffer、simplify、clip 或 union。
- 原始 ring 的闭合情况记录在每个输出 polygon 的 `source_ring_closed_in_coco` 字段中。

### 父子拓扑

- 原始 COCO 明确给出的 hole → exterior 关系会映射为 `HOLE` 子节点。
- 不根据面积、环方向或未经核实的包含关系静默推断独立 annotation 的父子关系。
- 独立 annotation 之间若出现未声明嵌套、内部交叠或非法接触，由当前 C 验证器拒绝并记录原因。
- 该策略可能拒绝部分可以通过更复杂拓扑解释的数据；本版本不擅自改变数学契约。

## 4. 输出标准模型

输出为 JSONL.GZ，每行一个 case。字段与 `run.py --data` 当前读取的标准输入兼容：

```json
{
  "case_id": "polytopobench:deventer/road:val:image-000001",
  "image_width": 512,
  "image_height": 512,
  "polygons": [
    {
      "id": 1,
      "parent_id": null,
      "operation": "PAINT",
      "class_id": 100,
      "points": [[10.0, 10.0], [30.0, 10.0], [30.0, 30.0]]
    },
    {
      "id": 2,
      "parent_id": 1,
      "operation": "HOLE",
      "class_id": null,
      "points": [[15.0, 15.0], [20.0, 15.0], [20.0, 20.0]]
    }
  ]
}
```

实际输出还包含 `source_dataset`、`source_task`、`source_image_id`、`source_annotation_ids`、ring 索引和原始闭合标记等 provenance 字段。现有算法入口忽略这些额外字段。

## 5. 统一评测

在配置的 `datasets.polytopobench.root` 填入源目录，运行以下命令。

```cmd
python -m unittest discover -s real_data/tests -v
python run.py --mode correctness --datasets polytopobench
python run.py --mode performance --datasets polytopobench --repeats 1 --warmup 0
python run.py --mode application --datasets polytopobench --application-repeats 1
```

评测核对 registry SHA-256、图像数量和 Deventer 三项任务的图像 ID、文件名与尺寸对齐。共享验证通过后，SequentialPolygonFill 和 DualTopoFill 复用验证上下文。核心模式保存已验证扫描的配对计时，应用模式从原始 validation JSON 读取开始分阶段计时。接受保存栅格哈希，拒绝保留原因和位置。独立精确参考按任务抽样。[结果字段与统计口径](../doc/Evaluation_Results.md)

适配器命令 `python -m real_data.cli audit`、`convert` 和 `validate` 适用于单独核对源 schema、导出 JSONL.GZ 和检查输入契约，对应选项见各命令 `--help`。

## 6. Deventer 多类别联合实验

审计确认 Road、Vegetation、Unvegetated 三份数据的 432 个 `image_id` 完全一致，且对应 `file_name` 和图像宽高一致。

可生成联合候选输入：

```powershell
python -m real_data.cli convert --root "E:\dataset\PolyTopoBench" --out "results\real_data\joint_candidates" --task deventer/joint
```

当前联合类别映射是**探索性临时映射**：

- Road = 1
- Vegetation = 2
- Unvegetated = 3

它不是 PolyTopoBench 官方的联合任务定义，也未被冻结为论文协议。联合数据必须先经过当前数学契约验证；不得按类别优先级覆盖重叠区域，也不得静默修复。

## 7. 历史第一轮验证结果（移除 PCF 前）

本次使用上传的项目版本、当前会话中提供的四份原始 val JSON，在 Linux x86-64 / GCC 14.2.0 环境执行：

| 任务 | 案例数 | 接受 | 拒绝 | 接受率 |
|---|---:|---:|---:|---:|
| INRIA Building | 3,500 | 3,433 | 67 | 98.09% |
| Deventer Road | 432 | 397 | 35 | 91.90% |
| Deventer Vegetation | 432 | 404 | 28 | 93.52% |
| Deventer Unvegetated | 432 | 382 | 50 | 88.43% |
| **四任务合计** | **4,796** | **4,616** | **180** | **96.25%** |

PCF 与 DTF 验证器在 4,796 个案例上没有状态分歧。项目现有 `run.py --check-only --data` 对四个任务合并后的 4,796 个案例完成 SPF / PCF / DTF 交叉检查：4,616 个接受、180 个拒绝，交叉检查 PASS。

拒绝案例首个错误原因（每个案例只记录验证器首先报告的一项）：

| 任务 | 首要拒绝原因 |
|---|---|
| INRIA Building | 67 UNDECLARED_NESTING |
| Deventer Road | 17 SELF_INTERSECTION；14 CHILD_NOT_STRICTLY_CONTAINED；2 UNDECLARED_NESTING；2 INTERIOR_OVERLAP |
| Deventer Vegetation | 17 SELF_INTERSECTION；5 CHILD_NOT_STRICTLY_CONTAINED；3 INTERIOR_OVERLAP；2 UNDECLARED_NESTING；1 ZERO_AREA |
| Deventer Unvegetated | 28 CHILD_NOT_STRICTLY_CONTAINED；20 SELF_INTERSECTION；2 INTERIOR_OVERLAP |

注意：这些是**案例级拒绝原因**，不是源数据中每个 polygon 的全部错误计数。官方 `tasks.json` 的 `invalid_geometries` 统计口径与当前 DualTopoFill 案例级契约验证不同，不应直接对等。

### Deventer 联合任务探索性结果

| 指标 | 结果 |
|---|---:|
| 图像案例 | 432 |
| 合并 annotation | 9,124 |
| 接受案例 | 214 |
| 拒绝案例 | 218 |
| 接受率 | 49.54% |

联合拒绝首要原因：161 UNDECLARED_NESTING、46 SELF_INTERSECTION、8 CHILD_NOT_STRICTLY_CONTAINED、3 INTERIOR_OVERLAP。联合数据目前只适合探索性研究，不建议作为主实验。

### 验证边界

- 5 个独立参考抽样案例（四个独立任务 + 一个 Deventer 联合任务）通过 DTF 与项目现有独立精确参考栅格器比对。
- 四个独立任务共 4,796 个案例的三算法交叉检查通过。
- 尚未对全部 4,616 个接受案例执行全量独立参考掩码比对。
- 尚未运行真实数据性能基准；本报告没有性能结论。
- 本次开发验证环境是 Linux GCC 14.2.0；Windows 用户仍应在本地重新运行验证。

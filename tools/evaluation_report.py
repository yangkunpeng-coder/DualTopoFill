"""Schema 2 results. Reports are derived only from evidence written by the runner."""

from collections import Counter, defaultdict
import csv
from itertools import groupby, zip_longest
import json
import math
from pathlib import Path
import re
import shutil
import statistics

from tools import evaluation_report_v1 as legacy
from tools.evaluation_application import APPLICATION_FIELDS
from tools.evaluation_application_report import application_summary, application_table
from tools.evaluation_inputs import DATASETS
from tools.evaluation_native import ALGORITHMS, SCAN_COUNTERS
from tools.evaluation_report_v1 import create_output, outward, read_rows, stats, timestamp, write_manifest
from tools.toolchain_discovery import sha

SCHEMA = 2
BASELINE, DUAL = ALGORITHMS
SIZES = ('polygon_count', 'vertex_count', 'width', 'height', 'pixel_count')
WORKSPACES = ('scan_workspace_bytes', 'scan_workspace_alignment', 'validation_retained_bytes',
              'validation_workspace_bytes', 'public_workspace_bytes')
IDENTITY = (*SIZES, 'verification', 'input_sha256', 'raster_sha256')
RAW_FIELDS = ('algorithm', 'compiler', 'task', 'case_id', *SIZES, 'iteration', 'pair_order',
              'raster_ns', 'raster_ticks', 'clock_frequency_hz', 'public_call_ns', *WORKSPACES,
              'correctness', 'verification', 'input_sha256', 'raster_sha256')
COUNT_FIELDS = ('dataset', 'compiler', 'algorithm', 'task', 'case_id',
                'input_sha256', 'raster_sha256', *SCAN_COUNTERS)
SPACE_STATS = ('mean', 'median', 'maximum')
SPACE_FIELDS = (*(f'{name}_{key}' for name in ALGORITHMS for key in ('scan_workspace', 'public_workspace')),
                'validation_retained', 'validation_workspace')
COMPARISON_FIELDS = ('dataset', 'compiler', 'scope', 'task', 'case_id', 'input_stratum', 'correctness',
                     'accepted_cases', 'rejected_cases', 'failed_cases', 'timed_cases', 'paired_iterations',
                     'speedup_cases', 'unresolved_speedup_cases', 'speedup_geomean', 'speedup_median',
                     f'{BASELINE}_wins', 'ties', f'{BASELINE}_losses', *SIZES,
                     *(f'{name}_raster_{stat}_ns' for name in ALGORITHMS for stat in legacy.TIME_FIELDS),
                     *(f'{name}_median_within_case_sample_standard_deviation_ns' for name in ALGORITHMS),
                     *(f'{space}_{stat}_bytes' for space in SPACE_FIELDS for stat in SPACE_STATS),
                     'peak_scan_workspace_overhead_ratio', 'counted_cases',
                     *(f'{name}_logical_pixel_writes' for name in ALGORITHMS))
HASH_CHECK = re.compile('[a-f0-9]{64}')


class Journal(legacy.Journal):
    def __init__(self, output, stack, application=False):
        super().__init__(output, stack, RAW_FIELDS)
        self.counters = self.writer(stack, output / 'audit/scan_counters.csv', COUNT_FIELDS)
        self.application = None
        if application:
            (output / 'application').mkdir()
            self.application = self.writer(stack, output / 'application/samples.csv', APPLICATION_FIELDS)

    def result(self, dataset, compiler, result):
        for row in result.get('counts', []):
            self.counters[1].writerow(dict(row, dataset=dataset, compiler=compiler))
        if self.application:
            for row in result.get('application', []):
                self.application[1].writerow(dict(row, dataset=dataset, compiler=compiler))
        super().result(dataset, compiler, result)

    def flush(self):
        super().flush()
        self.counters[0].flush()
        if self.application:
            self.application[0].flush()


def key_for(row):
    return tuple(row[k] for k in ('compiler', 'task', 'case_id'))


def paired_rows(output, dataset):
    streams = (read_rows(output / name / f'{dataset}.csv') for name in ALGORITHMS)
    for a, b in zip_longest(*streams):
        if a is None or b is None or key_for(a) != key_for(b) or a['iteration'] != b['iteration']:
            raise ValueError(f'Unpaired raw scan rows for {dataset}')
        if (any(a[field] != b[field] for field in IDENTITY)
                or any(row['algorithm'] != name or row['correctness'] != 'PASS'
                       for row, name in zip((a, b), ALGORITHMS))):
            raise ValueError(f'Paired scan identity differs for {dataset}/{key_for(a)}')
        yield a, b


def case_summaries(output, manifest):
    protocol = manifest['protocol']
    counts = {}
    counters_path = output / 'audit/scan_counters.csv'
    for row in read_rows(counters_path):
        key = (row['dataset'], *key_for(row), row['algorithm'])
        if key in counts or row['algorithm'] not in ALGORITHMS or any(int(row[k]) < 0 for k in SCAN_COUNTERS):
            raise ValueError(f'Invalid scan counter row for {key}')
        counts[key] = row

    for dataset in DATASETS:
        seen = set()
        for key, measurements in groupby(paired_rows(output, dataset), lambda rows: key_for(rows[0])):
            if key in seen:
                raise ValueError(f'Duplicate Case {dataset}/{key}')
            seen.add(key)
            yield ((dataset, *key), scan_case(dataset, key, list(measurements), protocol, counts, manifest))
    if counts:
        raise ValueError('Scan counters without matching scan results')


def scan_case(dataset, key, pairs, protocol, counts, manifest):
    first = pairs[0][0]
    if not all(HASH_CHECK.fullmatch(first[field]) for field in ('input_sha256', 'raster_sha256')):
        raise ValueError(f'Invalid Case hash for {key}')
    dimensions = {name: int(first[name]) for name in SIZES}
    if (any(v < 0 for v in dimensions.values()) or dimensions['pixel_count'] <= 0
            or dimensions['pixel_count'] != dimensions['width'] * dimensions['height']):
        raise ValueError(f'Invalid dimensions for {key}')
    timed = bool(first['iteration'])
    if (timed and protocol['mode'] != 'performance') or len(pairs) != (protocol['repeats'] if timed else 1):
        raise ValueError(f'Unexpected measurement count for {key}')
    workspaces, counter_values = {}, {}
    for ix, name in enumerate(ALGORITHMS):
        row = pairs[0][ix]
        if protocol['mode'] != 'application':
            sizes = {field: int(row[field]) for field in WORKSPACES}
            alignment = sizes['scan_workspace_alignment']
            if (any(value < 0 for value in sizes.values()) or not alignment or alignment & (alignment - 1)
                    or not 0 < sizes['validation_retained_bytes'] <= sizes['validation_workspace_bytes']
                    or sizes['public_workspace_bytes'] <= 0):
                raise ValueError(f'Invalid workspace sizes for {name}/{key}')
            workspaces[f'{name}_scan_workspace'] = sizes['scan_workspace_bytes']
            workspaces[f'{name}_public_workspace'] = sizes['public_workspace_bytes']
            for k in ('validation_retained', 'validation_workspace'):
                if k in workspaces and workspaces[k] != sizes[k + '_bytes']:
                    raise ValueError(f'Shared geometry size differs for {key}')
                workspaces[k] = sizes[k + '_bytes']
        counter = counts.pop((dataset, *key, name), None)
        if counter:
            if any(counter[field] != row[field] for field in ('input_sha256', 'raster_sha256')):
                raise ValueError(f'Scan counter hashes differ for {name}/{key}')
            counter_values[name] = int(counter['pixel_writes'])
            clear = int(counter['clear_writes'])
            pixels = dimensions['pixel_count']
            if ((name == BASELINE and (clear != pixels or counter_values[name] < pixels))
                    or (name == DUAL and (clear != 0 or counter_values[name] != pixels))):
                raise ValueError(f'Logical pixel writes differ from the scan invariant for {name}/{key}')
    if (timed or counter_values) and set(counter_values) != set(ALGORITHMS):
        raise ValueError(f'Missing paired scan counters for {key}')

    times = {name: [] for name in ALGORITHMS}
    for index, (a, b) in enumerate(pairs, 1):
        for row, original, name in zip((a, b), pairs[0], ALGORITHMS):
            if any(row[field] != original[field] for field in (*IDENTITY, *WORKSPACES)):
                raise ValueError(f'Case data or workspace changed across repeats for {key}')
            if row['public_call_ns']:
                if protocol['mode'] != 'diagnostic' or timed or int(row['public_call_ns']) < 0:
                    raise ValueError(f'Unexpected complete-call diagnostic for {key}')
            if not timed:
                if any(row[field] for field in ('pair_order', 'raster_ns', 'raster_ticks', 'clock_frequency_hz')):
                    raise ValueError(f'Unexpected scan timing for {key}')
                continue
            ticks, frequency, elapsed = int(row['raster_ticks']), int(row['clock_frequency_hz']), float(row['raster_ns'])
            expected_frequency = manifest['progress'][key[0]]['scan_clock_frequency_hz']
            if (int(a['iteration']) != index or {a['pair_order'], b['pair_order']} != {'1', '2'}
                    or ticks < 0 or frequency <= 0 or frequency != expected_frequency
                    or not math.isclose(elapsed, ticks * 1e9 / frequency, rel_tol=1e-12)):
                raise ValueError(f'Invalid native timed pair for {key}, iteration {index}')
            times[name].append(elapsed)
    medians = {name: statistics.median(values) for name, values in times.items()} if timed else {}
    ratio = medians[BASELINE] / medians[DUAL] if timed and all(medians.values()) else None
    return dict(dimensions=dimensions, workspaces=workspaces, times=times, medians=medians,
                ratio=ratio, writes=counter_values)


def aggregate(output, manifest):
    groups = defaultdict(list)
    rejections = defaultdict(Counter)
    for key, detail in case_summaries(output, manifest):
        dataset, profile, task, case_id = key
        stratum = 'nonempty' if detail['dimensions']['polygon_count'] else 'empty'
        for group in (('dataset', dataset, profile, '', '', ''),
                      ('task', dataset, profile, task, '', ''),
                      ('dataset_stratum', dataset, profile, '', '', stratum),
                      ('task_stratum', dataset, profile, task, '', stratum),
                      ('case', dataset, profile, task, case_id, stratum)):
            groups[group].append(detail)
    for row in read_rows(output / 'audit/rejected.csv'):
        scope = row['scope']
        if scope not in ('case', 'failure') or not row['compiler']:
            continue
        dataset, profile, task, case_id = (row[k] for k in ('dataset', 'compiler', 'task', 'case_id'))
        for group in (('dataset', dataset, profile, '', '', ''), ('task', dataset, profile, task, '', ''),
                      ('case', dataset, profile, task, case_id, '')):
            rejections[group][scope] += 1
    for profile, details in manifest.get('progress', {}).items():
        for dataset in details['datasets']:
            groups['dataset', dataset, profile, '', '', '']
    rendered = []
    with (output / 'comparison.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, COMPARISON_FIELDS)
        writer.writeheader()
        for group in sorted(groups.keys() | rejections.keys()):
            row = comparison_row(group, groups[group], rejections[group], manifest)
            writer.writerow(row)
            if row['scope'] != 'case':
                rendered.append(row)
    return rendered


def comparison_row(group, cases, rejects, manifest):
    scope, dataset, profile, task, case_id, stratum = group
    timed = [case for case in cases if case['medians']]
    counted = [case for case in cases if case['writes']]
    resolved = [case['ratio'] for case in timed if case['ratio'] is not None]
    dataset_status = manifest.get('progress', {}).get(profile, {}).get('datasets', {}).get(dataset, {}).get('status')
    correctness = ('FAILED' if rejects['failure'] or (scope == 'dataset' and dataset_status == 'FAILED')
                   else 'PASS' if cases or dataset_status == 'PASS' and scope == 'dataset' else 'REJECT')
    row = dict(dataset=dataset, compiler=profile, scope=scope, task=task, case_id=case_id, input_stratum=stratum,
               correctness=correctness,
               accepted_cases=len(cases), rejected_cases=rejects['case'], failed_cases=rejects['failure'],
               timed_cases=len(timed), paired_iterations=manifest['protocol']['repeats'] if timed else 0,
               counted_cases=len(counted), speedup_cases=len(resolved),
               unresolved_speedup_cases=len(timed) - len(resolved))
    if scope == 'case' and cases:
        row.update(cases[0]['dimensions'])
    if resolved:
        row.update(speedup_geomean=statistics.geometric_mean(resolved), speedup_median=statistics.median(resolved),
                   ties=resolved.count(1), **{f'{BASELINE}_wins': sum(value < 1 for value in resolved),
                                             f'{BASELINE}_losses': sum(value > 1 for value in resolved)})
    for name in ALGORITHMS:
        if counted:
            row[f'{name}_logical_pixel_writes'] = sum(case['writes'][name] for case in counted)
        if timed:
            values = timed[0]['times'][name] if scope == 'case' else [case['medians'][name] for case in timed]
            row.update({f'{name}_raster_{field}_ns': value for field, value in zip(legacy.TIME_FIELDS, stats(values))})
            variation = [stats(case['times'][name])[2] for case in timed]
            row[f'{name}_median_within_case_sample_standard_deviation_ns'] = statistics.median(variation)
    space_cases = timed or cases
    for field in SPACE_FIELDS:
        values = [case['workspaces'][field] for case in space_cases if field in case['workspaces']]
        if values:
            row.update({f'{field}_{stat}_bytes': fn(values) for stat, fn in
                        zip(SPACE_STATS, (statistics.mean, statistics.median, max))})
    baseline = row.get(f'{BASELINE}_scan_workspace_maximum_bytes')
    if baseline:
        row['peak_scan_workspace_overhead_ratio'] = row[f'{DUAL}_scan_workspace_maximum_bytes'] / baseline
    return row


def display(row, key, scale=1.0):
    return f'{row[key] / scale:.4g}' if row.get(key) is not None else '—'


def scan_tables(rows):
    result = [
        '| 范围 | 编译器 | 接受 | 拒绝 | 失败 | 计时 / 可算加速比 | SequentialPolygonFill 中位毫秒 | DualTopoFill 中位毫秒 | 几何平均 | 中位加速比 | SequentialPolygonFill 胜 / 平 / 负 |',
        '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for row in rows:
        if row['scope'] == 'task_stratum':
            continue
        label = row['dataset'] + (f' / {row["task"]}' if row['task'] else '')
        if row['input_stratum']:
            label += ' / ' + row['input_stratum']
        names = (f'{BASELINE}_wins', 'ties', f'{BASELINE}_losses')
        values = [label, row['compiler'], row['accepted_cases'], row['rejected_cases'], row['failed_cases'],
                  f'{row["timed_cases"]} / {row["speedup_cases"]}',
                  *(display(row, f'{name}_raster_median_ns', 1e6) for name in ALGORITHMS),
                  display(row, 'speedup_geomean'), display(row, 'speedup_median'),
                  ' / '.join(str(row.get(name, '—')) for name in names)]
        result.append('| ' + ' | '.join(map(str, values)) + ' |')
    space_rows = [row for row in rows if row['scope'] == 'dataset' and 'validation_retained_median_bytes' in row]
    if space_rows:
        result.extend(['', '| 数据集 | 编译器 | SequentialPolygonFill 扫描空间 | DualTopoFill 扫描空间 | 共享保留区 | SequentialPolygonFill 完整工作区 | DualTopoFill 完整工作区 | 独立插桩案例 |',
                       '|---|---|---:|---:|---:|---:|---:|---:|'])
        columns = (f'{BASELINE}_scan_workspace', f'{DUAL}_scan_workspace', 'validation_retained',
                   f'{BASELINE}_public_workspace', f'{DUAL}_public_workspace')
        for row in space_rows:
            cells = [' / '.join(display(row, f'{field}_{stat}_bytes') for stat in SPACE_STATS) for field in columns]
            result.append('| ' + ' | '.join(map(str, (row['dataset'], row['compiler'], *cells, row['counted_cases']))) + ' |')
        result.extend(['', '空间列依次为均值、中位数和最大值，单位为字节。计时范围有测量时采用计时案例，其他范围采用实际查询空间的正确性案例。'])
    return result


def render_report(output, manifest):
    rows = aggregate(output, manifest)
    application = application_summary(output, manifest)
    protocol = manifest['protocol']
    summary = [
        '# DualTopoFill 三层研究评测', '', f'执行状态 **{manifest["status"]}**，结果 schema {SCHEMA}，运行模式 {protocol["mode"]}。', '',
        '## A. Theoretical Complexity', '',
        '理论依据为《DualTopoFill 数学理论与算法证明 v1.2》。扫描从已合法的输入开始。P 为多边形数，V 为总顶点数，N = W × H 为输出像素数，F 是 SequentialPolygonFill 的填充区间像素访问和。', '',
        '- SequentialPolygonFill 的扫描时间保守上界为 O(P log(P+1) + V + N + R + A + Q_S + F + Σ K_{i,y} log(K_{i,y}+1))。'
        'R 是各环包围行数之和，A 是潜在活性边访问量，Q_S 是交点定位成本，K_{i,y} 是环 i 在行 y 的事件数。'
        '辅助空间为 O(P+V+H)。逻辑写入为 N + F，包含清底和每层区间写入。',
        '- DualTopoFill 的扫描时间候选上界为 O(P+V+N+A_exec+Q_D)，其严格结论仍待 A9/A10 复核。A_exec 是实际求解行中未过期活性边访问之和，Q_D 是实际精确交点定位和缓存有效期验证成本。'
        '源码布局给出辅助空间 O(P+V+1)，逻辑写入为 N。',
        '- TRSB、解析矩形族和独立计数构建提供工作量证据。案例的 P、V、W、H、N 与插桩计数可以按案例 ID 关联。', '',
        '## B. Algorithm-Level Performance', '',
        '原生时钟测量两种公共已验证栅格化函数从进入到返回的时间。共享几何验证、工作区查询与分配、输入转换、哈希和独立参考计算在该区间之外。诊断列 public_call_ns 对应包含验证的旧公共 API。', '',
        f'配置为每案例配对测量 {protocol["repeats"]} 次，随机种子 {protocol["order_seed"]}，'
        f'工作进程 {protocol["workers"]} 个。预热次数为 PolyTopoBench {protocol["warmup_by_dataset"]["polytopobench"]}，'
        f'TIGER {protocol["warmup_by_dataset"]["tiger"]}，Synthetic {protocol["warmup_by_dataset"]["synthetic"]}。', '',
        '逐案例以两个扫描中位数之商计算加速比。各范围汇总逐案例比值的几何平均数、中位数和胜平负。中位时间和时间分布在汇总行基于逐案例中位数。'
        '分辨率不足的零中位数仍保留原测量，其比值不参与胜平负或加速比汇总。', '',
        '扫描空间采用各公共已验证接口请求的可写字节数。共享保留空间包含只读上下文和父索引。计数 CSV 来自独立的计数构建。', '',
    ]
    if rows:
        summary.extend([*scan_tables(rows), ''])
    if not any(row['timed_cases'] for row in rows):
        summary.extend(['本轮没有核心扫描性能样本。', ''])
    if protocol['workers'] > 1:
        summary.extend(['本轮配置了并行工作进程，测量受 CPU 与内存带宽竞争影响。', ''])
    summary.extend(['## C. Application-Level Performance', '', *application_table(application, manifest), ''])
    for profile, progress in sorted(manifest.get('progress', {}).items()):
        composite = Counter(row['status'] for row in progress.get('composite', []))
        if composite:
            summary.extend([f'**TIGER Composite 正确性（{profile}）**　'
                            f'通过 {composite["PASS"]}，拒绝 {composite["REJECT"]}，失败 {composite["FAILED"]}。'
                            '逐县域分辨率栅格哈希保存在审计清单。', ''])
    summary.extend(['## 验证范围', '',
                    '- Synthetic TRSB 核对冻结状态与独立参考哈希。S06 只做正确性检查。',
                    '- PolyTopoBench 核对两个算法的栅格字节，并按任务抽取独立参考样本。',
                    '- TIGER 核对两个算法的栅格字节。精确孔洞分区与源环参考比较，Composite 与独立优先级合成比较。',
                    '- 准入拒绝和失败原因保存在审计清单与拒绝 CSV。', ''])
    if manifest.get('errors'):
        summary.extend(['## 执行异常', '', *[f'- {outward(error)}' for error in manifest['errors']], ''])
    (output / 'report.md').write_text('\n'.join(summary) + '\n', encoding='utf-8')


def evidence_files(manifest):
    return ('audit/rejected.csv', 'audit/execution.log', 'audit/scan_counters.csv',
            *(f'{name}/{dataset}.csv' for name in ALGORITHMS for dataset in DATASETS),
            *(['application/samples.csv'] if manifest['protocol']['mode'] == 'application' else []))


def artifact_hashes(output):
    hashes = legacy.artifact_hashes(output)
    for relative in ('audit/scan_counters.csv', 'application/samples.csv', 'application/comparison.csv'):
        if (output / relative).is_file():
            hashes[relative] = sha(output / relative)
    return hashes


def regenerate(source, destination_parent=None):
    source = Path(source).resolve()
    manifest = json.loads((source / 'audit/manifest.json').read_text(encoding='utf-8'))
    if manifest['schema_version'] == 1:
        return legacy.regenerate(source, destination_parent)
    if manifest['schema_version'] != SCHEMA or manifest['status'] == 'RUNNING':
        raise ValueError('Report regeneration requires a finished evaluation of a supported schema')
    raw_files = evidence_files(manifest)
    for relative in raw_files:
        if sha(source / relative) != manifest['artifacts_sha256'][relative]:
            raise ValueError(f'Raw evidence hash differs: {relative}')
    output = create_output(destination_parent or source.parent)
    for relative in raw_files:
        target = output / relative
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(source / relative, target)
    manifest['regenerated_from'] = dict(path=str(source), manifest_sha256=sha(source / 'audit/manifest.json'),
                                        utc=timestamp())
    render_report(output, manifest)
    manifest['artifacts_sha256'] = artifact_hashes(output)
    write_manifest(output, manifest)
    return output

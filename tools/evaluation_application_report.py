"""Validate application phase inventories and sum disjoint timings."""

from collections import defaultdict
import csv
import math
import re
import statistics

from real_data.adapters.tiger import LEVELS
from tools.evaluation_application import PHASES, SHARED
from tools.evaluation_native import ALGORITHMS
from tools.evaluation_report_v1 import read_rows, stats

OWNERS = (SHARED, *ALGORITHMS)
COMPONENTS = ('county_input', *LEVELS)
SHA256 = re.compile('[a-f0-9]{64}')
META = ('resolution', 'width', 'height', 'status', 'accepted_cases', 'rejected_cases',
        'input_sha256', 'raster_sha256')
TIME_FIELDS = ('mean', 'median', 'sample_standard_deviation', 'minimum', 'maximum')
FIELDS = ('dataset', 'compiler', 'scope', 'unit', 'component', 'resolution', 'status',
          'units', 'trials', 'accepted_cases', 'rejected_cases', 'speedup_geomean', 'speedup_median',
          *(f'{owner}_{phase.removesuffix("_ns")}_median_ns' for owner in OWNERS for phase in PHASES),
          *(f'{name}_total_{stat}_ns' for name in ALGORITHMS for stat in TIME_FIELDS))


def allowed_phases(component, owner):
    shared = owner == SHARED
    if component == 'task':
        return ('load_ns', 'adapter_ns', 'workspace_ns', 'validation_ns') if shared else ('workspace_ns', 'raster_ns')
    if component == 'county_input':
        return ('load_ns', 'mapping_ns') if shared else ()
    if component == 'Composite':
        return () if shared else ('composite_ns',)
    return ('adapter_ns', 'mapping_ns', 'workspace_ns', 'validation_ns') if shared else (
        'workspace_ns', 'raster_ns', 'output_ns')


def checked_parts(rows, expected, key, complete):
    if set(rows) != {(component, owner) for component in expected for owner in OWNERS}:
        if complete:
            raise ValueError(f'Incomplete application component inventory for {key}')
        return None
    parts = {}
    for component in expected:
        common = rows[component, SHARED]
        if (common['status'] not in ('PASS', 'REJECT') or not SHA256.fullmatch(common['input_sha256'])
                or (common['raster_sha256'] and not SHA256.fullmatch(common['raster_sha256']))):
            raise ValueError(f'Invalid application evidence for {key}/{component}')
        accepted, rejected = (int(common[k]) for k in ('accepted_cases', 'rejected_cases'))
        counts = accepted, rejected
        if (min(counts) < 0
                or (component == 'county_input' and (any(counts) or common['raster_sha256']))
                or (component != 'task' and component != 'county_input' and sum(counts) != 1)
                or (accepted > 0 and not common['raster_sha256'])):
            raise ValueError(f'Invalid application case counts for {key}/{component}')
        times = {}
        for owner in OWNERS:
            row = rows[component, owner]
            if any(row[field] != common[field] for field in META):
                raise ValueError(f'Application identities differ for {key}/{component}')
            times[owner] = {phase: int(row[phase]) for phase in PHASES if row[phase]}
            allowed = set(allowed_phases(component, owner))
            required = allowed
            if accepted == 0 and component == 'task' and owner != SHARED:
                required = set()
            if accepted == 0 and common['status'] == 'REJECT':
                required = set()
            if (any(value < 0 for value in times[owner].values())
                    or not required <= times[owner].keys() <= allowed):
                raise ValueError(f'Missing or invalid application phases for {key}/{component}/{owner}')
        parts[component] = dict(meta=tuple(common[k] for k in META), counts=counts,
                                status=common['status'], times=times)
    return parts


def combine(parts, catalog=None):
    """Sum each measured owner/stage exactly once. Inventory can omit Composite."""
    times = {owner: {} for owner in OWNERS}
    for part in parts:
        for owner in OWNERS:
            for phase, elapsed in part['times'][owner].items():
                times[owner][phase] = times[owner].get(phase, 0) + elapsed
    counted = catalog if catalog is not None else parts
    return dict(times=times, counts=tuple(map(sum, zip(*(part['counts'] for part in counted)))),
                status='PASS' if all(p['status'] == 'PASS' for p in parts) else 'REJECT')


def summarize(key, trials):
    dataset, compiler, scope, unit, component, resolution = key
    if any(trial['status'] != trials[0]['status'] or trial['counts'] != trials[0]['counts']
           for trial in trials):
        raise ValueError(f'Application status/inventory changed across repeats for {key}')
    row = dict(dataset=dataset, compiler=compiler, scope=scope, unit=unit, component=component,
               resolution=resolution, status=trials[0]['status'], units=1, trials=len(trials),
               accepted_cases=trials[0]['counts'][0], rejected_cases=trials[0]['counts'][1])
    for owner in OWNERS:
        for phase in PHASES:
            values = [trial['times'][owner][phase] for trial in trials if phase in trial['times'][owner]]
            if values:
                row[f'{owner}_{phase.removesuffix("_ns")}_median_ns'] = statistics.median(values)
    for name in ALGORITHMS:
        values = [sum(t['times'][SHARED].values()) + sum(t['times'][name].values()) for t in trials]
        row.update({f'{name}_total_{stat}_ns': value for stat, value in zip(TIME_FIELDS, stats(values))})
    baseline, dual = (row[f'{name}_total_median_ns'] for name in ALGORITHMS)
    if row['status'] == 'PASS' and baseline > 0 and dual > 0:
        row['speedup_geomean'] = row['speedup_median'] = baseline / dual
    return row


def resolution_summary(key, rows):
    compiler, scope, component, resolution = key
    row = dict(dataset='tiger', compiler=compiler, scope=scope, unit='', component=component,
               resolution=resolution, status='PASS' if all(r['status'] == 'PASS' for r in rows) else 'REJECT',
               units=len(rows), trials=sum(r['trials'] for r in rows),
               accepted_cases=sum(r['accepted_cases'] for r in rows), rejected_cases=sum(r['rejected_cases'] for r in rows))
    ratios = [r['speedup_median'] for r in rows if 'speedup_median' in r]
    if ratios:
        row.update(speedup_geomean=statistics.geometric_mean(ratios), speedup_median=statistics.median(ratios))
    for name in ALGORITHMS:
        values = [r[f'{name}_total_median_ns'] for r in rows]
        row.update({f'{name}_total_{stat}_ns': value for stat, value in zip(TIME_FIELDS, stats(values))})
    for owner in OWNERS:
        for phase in PHASES:
            field = f'{owner}_{phase.removesuffix("_ns")}_median_ns'
            values = [r[field] for r in rows if field in r]
            if values:
                row[field] = statistics.median(values)
    return row


def application_summary(output, manifest):
    if manifest['protocol']['mode'] != 'application':
        return []
    complete = manifest['status'] == 'PASS'
    repeats = manifest['protocol']['application_repeats']
    by_trial = defaultdict(dict)
    for row in read_rows(output / 'application/samples.csv'):
        key = row['dataset'], row['compiler'], row['unit'], int(row['iteration'])
        component = row['component'], row['owner']
        if (component in by_trial[key] or row['owner'] not in OWNERS or not 1 <= key[-1] <= repeats
                or row['dataset'] not in ('polytopobench', 'tiger')):
            raise ValueError(f'Invalid or duplicate application sample {key}/{component}')
        by_trial[key][component] = row
    grouped = defaultdict(list)
    identities = {}
    coverage = defaultdict(set)
    for (dataset, compiler, unit, iteration), rows in sorted(by_trial.items()):
        composite = dataset == 'tiger' and manifest['config']['effective']['datasets']['tiger']['composite']
        components = (*COMPONENTS, *(['Composite'] if composite else [])) if dataset == 'tiger' else ('task',)
        key = dataset, compiler, unit
        parts = checked_parts(rows, components, (*key, iteration), complete)
        if parts is None:
            continue
        resolution = rows[components[0], SHARED]['resolution']
        if ((dataset == 'tiger' and (not resolution or int(resolution) < 1))
                or any(r['resolution'] != resolution for r in rows.values())):
            raise ValueError(f'Inconsistent application resolution for {key}')
        coverage[key].add(iteration)
        metadata = [parts[name]['meta'] for name in components]
        if identities.setdefault(key, metadata) != metadata:
            raise ValueError(f'Application input/output changed across repeats for {key}')
        if dataset == 'polytopobench':
            grouped[(*key[:2], 'task', unit, 'task', '')].append(parts['task'])
        else:
            if complete and any(part['status'] != 'PASS' for part in parts.values()):
                raise ValueError(f'Unexpected TIGER application rejection for {key}')
            # Use the county input once, then all layers and the optional Composite.
            grouped[(*key[:2], 'unit', unit, 'all', resolution)].append(
                combine(list(parts.values()), [parts[level] for level in LEVELS]))
            for component in components:
                grouped[(*key[:2], 'component', unit, component, resolution)].append(parts[component])
    if complete:
        expected = set(range(1, repeats + 1))
        for profile, progress in manifest['progress'].items():
            for dataset in progress['datasets']:
                selected = [indices for (ds, compiler, _), indices in coverage.items()
                            if (dataset, profile) == (ds, compiler)]
                if len(selected) != manifest['datasets'][dataset]['planned_jobs'] or any(r != expected for r in selected):
                    raise ValueError(f'Application repeats or unit inventory incomplete for {profile}/{dataset}')
    rendered = [summarize(key, samples) for key, samples in sorted(grouped.items())]
    resolutions = defaultdict(list)
    for row in rendered:
        if row['dataset'] == 'tiger':
            key = (row['compiler'], row['scope'] + '_by_resolution', row['component'], row['resolution'])
            resolutions[key].append(row)
    rendered.extend(resolution_summary(key, rows) for key, rows in sorted(resolutions.items()))
    with (output / 'application/comparison.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, FIELDS)
        writer.writeheader()
        writer.writerows(rendered)
    return rendered


def application_table(rows, manifest):
    if manifest['protocol']['mode'] != 'application':
        return ['本轮没有端到端测量。用 application 模式生成独立的真实数据评测。']
    lines = [
        f'每个应用单元配置 {manifest["protocol"]["application_repeats"]} 次独立流程。公共阶段记录一次，分别计入每种算法的替代流程一次。'
        '每次总耗时为互斥阶段和。加速比为两种应用流程的中位数之商，按分辨率汇总各县域单元的比值。', '',
        'PolyTopoBench 从原始 validation 标注 JSON 开始。TIGER 从 prepared GPKG 县域查询和已审计的发布身份索引开始。'
        '源数据校验、索引准备、独立参考验证、散列与审计写盘位于测量范围之外，manifest 单独记录输入初审耗时。'
        '流程输出为内存中的完整栅格。PolyTopoBench 的恒等坐标转换由 Adapter 完成。', '',
        'TIGER 图层行列出县域数据载入后每图层的成本。全流程行计入一次文件读取与网格、四个图层及启用的 Composite。'
        '请求分辨率及实际宽高保存在原始阶段记录。', '',
        '表中耗时为毫秒。共享列依次为载入、转换、映射和验证。算法列依次为栅格化、合成及全流程。各阶段分别取中位数。', '',
        '| 应用任务 | 编译器 | 请求分辨率 | 单元 | 共享载入 / 转换 / 映射 / 验证 | SequentialPolygonFill 栅格 / 合成 / 总时间 | DualTopoFill 栅格 / 合成 / 总时间 | 中位加速比 |',
        '|---|---|---:|---:|---:|---:|---:|---:|',
    ]
    def interval(row, fields):
        return ' / '.join(f'{row[key] / 1e6:.4g}' if key in row else '—' for key in fields)

    for row in rows:
        if row['scope'] not in ('task', 'component_by_resolution', 'unit_by_resolution'):
            continue
        label = row['unit'] or ('图层 + Composite（若启用）' if row['component'] == 'all' else row['component'])
        common = interval(row, [f'{SHARED}_{stage}_median_ns' for stage in ('load', 'adapter', 'mapping', 'validation')])
        times = [interval(row, [f'{name}_{stage}_median_ns' for stage in ('raster', 'composite', 'total')])
                 for name in ALGORITHMS]
        ratio = f'{row["speedup_median"]:.4g}' if 'speedup_median' in row else '—'
        lines.append('| ' + ' | '.join(map(str, (label, row['compiler'], row['resolution'] or '—', row['units'],
                                                common, *times, ratio))) + ' |')
    lines.extend(['', 'application/comparison.csv 保存共享和各算法分阶段中位数及分布。application/samples.csv 保存逐次阶段原值。'])
    return lines

"""Write one standard result directory and derive all metrics from raw CSVs."""

from collections import Counter, defaultdict
from contextlib import ExitStack
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import statistics

from tools.evaluation_inputs import DATASETS
from tools.evaluation_native import ALGORITHMS
from tools.toolchain_discovery import sha

SCHEMA = 1
RAW_FIELDS = ('algorithm', 'compiler', 'task', 'case_id', 'iteration', 'pair_order', 'full_call_ns',
              'workspace_bytes', 'correctness', 'verification', 'input_sha256', 'raster_sha256')
REJECT_FIELDS = ('dataset', 'compiler', 'scope', 'task', 'case_id', 'reason', 'input_sha256', 'details')
TIME_FIELDS = ('mean', 'median', 'sample_standard_deviation', 'minimum', 'maximum')
COMPARISON_FIELDS = ('dataset', 'compiler', 'scope', 'task', 'case_id', 'correctness', 'accepted_cases',
                     'rejected_cases', 'failed_cases', 'timed_cases', 'paired_iterations',
                     *(f'{algorithm}_full_call_{stat}_ns' for algorithm in ALGORITHMS for stat in TIME_FIELDS),
                     'speedup', *(f'{algorithm}_peak_workspace_bytes' for algorithm in ALGORITHMS),
                     'workspace_overhead_ratio')
ALIASES = re.compile(r'(?<![\w])(?:SPF|DTF)(?![\w])|Sequential Polygon Fill')


def outward(value):
    return ALIASES.sub(lambda match: ALGORITHMS[1] if match[0] == 'DTF' else ALGORITHMS[0], str(value))


def timestamp():
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')


def create_output(parent):
    output = Path(parent).resolve() / f'evaluation_{timestamp()}'
    output.mkdir(parents=True)
    for folder in (*ALGORITHMS, 'audit'):
        (output / folder).mkdir()
    return output


def write_manifest(output, manifest):
    path = output / 'audit/manifest.json'
    temporary = path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + '\n',
                         encoding='utf-8')
    temporary.replace(path)


def read_rows(path):
    with path.open(encoding='utf-8', newline='') as stream:
        yield from csv.DictReader(stream)


class Journal:
    def __init__(self, output, stack: ExitStack, raw_fields=RAW_FIELDS):
        self.log_stream = stack.enter_context((output / 'audit/execution.log').open('x', encoding='utf-8'))
        self.raw = {(algorithm, dataset): self.writer(stack, output / algorithm / f'{dataset}.csv', raw_fields)
                    for algorithm in ALGORITHMS for dataset in DATASETS}
        self.rejects = self.writer(stack, output / 'audit/rejected.csv', REJECT_FIELDS)

    @staticmethod
    def writer(stack, path, fields):
        stream = stack.enter_context(path.open('x', encoding='utf-8', newline=''))
        writer = csv.DictWriter(stream, fields)
        writer.writeheader()
        return stream, writer

    def log(self, message, *, console=True):
        message = outward(message)
        self.log_stream.write(message + '\n')
        self.log_stream.flush()
        if console:
            print(message, flush=True)

    def result(self, dataset, compiler, result):
        for row in result['rows']:
            self.raw[row['algorithm'], dataset][1].writerow(dict(row, compiler=compiler))
        for row in result['rejected']:
            self.rejects[1].writerow(dict(row, dataset=dataset, compiler=compiler, details=outward(row['details'])))
        self.flush()

    def flush(self):
        for entry in (*self.raw.values(), self.rejects):
            entry[0].flush()


def stats(values):
    return (statistics.mean(values), statistics.median(values), statistics.stdev(values) if len(values) > 1 else 0,
            min(values), max(values))


def case_rows(output, manifest):
    cases = defaultdict(lambda: {algorithm: {} for algorithm in ALGORITHMS})
    for algorithm in ALGORITHMS:
        for dataset in DATASETS:
            for row in read_rows(output / algorithm / f'{dataset}.csv'):
                required_good = (row['algorithm'] == algorithm and row['correctness'] == 'PASS'
                                 and int(row['workspace_bytes']) > 0
                                 and all(re.fullmatch('[a-f0-9]{64}', row[key])
                                         for key in ('input_sha256', 'raster_sha256')))
                if not required_good:
                    raise ValueError(f'Invalid raw result row: {row}')
                key = dataset, row['compiler'], row['task'], row['case_id']
                iteration = int(row['iteration'] or 0)
                if iteration in cases[key][algorithm]:
                    raise ValueError(f'Duplicate raw measurement: {key}, {algorithm}, {iteration}')
                cases[key][algorithm][iteration] = row

    repeats = manifest['protocol']['repeats']
    for key, paired in cases.items():
        sequential, dual = (paired[algorithm] for algorithm in ALGORITHMS)
        indices = set(sequential)
        if indices != set(dual) or indices not in ({0}, set(range(1, repeats + 1))):
            raise ValueError(f'Incomplete raw measurement pairs: {key}')
        for name in ('input_sha256', 'raster_sha256', 'verification'):
            if len({row[name] for measurements in paired.values() for row in measurements.values()}) != 1:
                raise ValueError(f'Raw measurement identity or correctness differs: {key}')
        values = {}
        for algorithm, measurements in paired.items():
            workspaces = {int(row['workspace_bytes']) for row in measurements.values()}
            if len(workspaces) != 1:
                raise ValueError(f'Workspace query differs across repeats: {key}')
            values[algorithm] = ([int(measurements[i]['full_call_ns']) for i in sorted(indices) if i],
                                 workspaces.pop())
        for index in indices:
            if index:
                if ({sequential[index]['pair_order'], dual[index]['pair_order']} != {'1', '2'}
                        or any(values[name][0][index - 1] <= 0 for name in ALGORITHMS)):
                    raise ValueError(f'Invalid timed pair: {key}, {index}')
            elif any(row[field] for row in (sequential[index], dual[index])
                     for field in ('pair_order', 'full_call_ns')):
                raise ValueError(f'Unexpected timing for correctness-only case: {key}')
        yield key, values


def empty_group():
    return dict(accepted=0, rejected=0, failed=0, timed=0, elapsed={}, peak={})


def add_accepted(group, values):
    group['accepted'] += 1
    if values[ALGORITHMS[0]][0]:
        group['timed'] += 1
        for name, (times, workspace) in values.items():
            totals = group['elapsed'].setdefault(name, [0] * len(times))
            group['elapsed'][name] = [old + value for old, value in zip(totals, times, strict=True)]
            group['peak'][name] = max(workspace, group['peak'].get(name, 0))


def comparison_row(key, scope, group):
    dataset, compiler, task, case_id = key
    row = dict(dataset=dataset, compiler=compiler, scope=scope, task=task, case_id=case_id,
               correctness='FAILED' if group['failed'] else 'PASS',
               accepted_cases=group['accepted'], rejected_cases=group['rejected'], failed_cases=group['failed'],
               timed_cases=group['timed'], paired_iterations=0)
    if group['timed']:
        for algorithm in ALGORITHMS:
            times = group['elapsed'][algorithm]
            row['paired_iterations'] = len(times)
            for field, value in zip(TIME_FIELDS, stats(times), strict=True):
                row[f'{algorithm}_full_call_{field}_ns'] = round(value, 6)
            row[f'{algorithm}_peak_workspace_bytes'] = group['peak'][algorithm]
        baseline, dual = ALGORITHMS
        row['speedup'] = round(statistics.median(group['elapsed'][baseline])
                               / statistics.median(group['elapsed'][dual]), 9)
        row['workspace_overhead_ratio'] = round(group['peak'][dual] / group['peak'][baseline], 9)
    return row


def aggregate(output, manifest):
    datasets, tasks, cases = (defaultdict(empty_group) for _ in range(3))
    for key, values in case_rows(output, manifest):
        for group in (datasets[key[:2]], tasks[key[:3]], cases[key]):
            add_accepted(group, values)
    for row in read_rows(output / 'audit/rejected.csv'):
        if row['scope'] not in ('case', 'failure') or not row['compiler']:
            continue
        key = tuple(row[k] for k in ('dataset', 'compiler', 'task', 'case_id'))
        counter = 'rejected' if row['scope'] == 'case' else 'failed'
        for group in (datasets[key[:2]], tasks[key[:3]], cases[key]):
            group[counter] += 1
    data_rows = [comparison_row((*key, '', ''), 'dataset', group) for key, group in sorted(datasets.items())]
    task_rows = [comparison_row((*key, ''), 'task', group) for key, group in sorted(tasks.items())]
    with (output / 'comparison.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, COMPARISON_FIELDS)
        writer.writeheader()
        writer.writerows((*data_rows, *task_rows))
        writer.writerows(comparison_row(key, 'case', group) for key, group in sorted(cases.items()))
    return data_rows, task_rows


def render_report(output, manifest):
    data_rows, task_rows = aggregate(output, manifest)
    protocol = manifest['protocol']
    summary = [
        '# DualTopoFill 统一评测', '', f'执行状态 **{manifest["status"]}**', '',
        f'模式 {protocol["mode"]}，每案例配对重复 {protocol["repeats"]} 次，预热 {protocol["warmup"]} 次，'
        f'工作进程 {protocol["workers"]} 个。', '',
        '完整调用耗时从进入公共栅格化函数到返回栅格，包含接口检查、工作区布局、拓扑验证和扫描写入。'
        '工作区查询与分配、输入读取与转换、准入检查、预热、独立验证、哈希、Composite 合成和结果写入均在计时区间外。', '',
        '每轮合计同一范围内各案例的完整调用耗时，再对各轮合计计算均值、中位数、样本标准差、最小值和最大值。'
        '单次测量的样本标准差记为 0。加速比为 SequentialPolygonFill 除以 DualTopoFill 的中位完整调用耗时。'
        '峰值工作空间取计时案例中公共接口请求字节数的最大值，空间开销比为 DualTopoFill 峰值除以 '
        'SequentialPolygonFill 峰值。', '',
    ]
    if protocol['workers'] > 1:
        summary.extend(['工作进程并发执行。实际墙钟计时受并发负载、系统调度和内存带宽影响。', ''])
    header = [
        '| 范围 | 编译器 | 接受 | 拒绝 | 失败 | 计时案例 | SequentialPolygonFill 中位耗时（毫秒） | DualTopoFill 中位耗时（毫秒） | 加速比 | SequentialPolygonFill 峰值（字节） | DualTopoFill 峰值（字节） | 空间开销比 |',
        '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|',
    ]

    def cell_ms(row, algorithm):
        key = f'{algorithm}_full_call_median_ns'
        return f'{row[key] / 1e6:.3f}' if key in row else '—'

    sections = [('数据集', data_rows), ('PolyTopoBench 正式任务',
                                     [row for row in task_rows if row['dataset'] == 'polytopobench'])]
    for title, rows in sections:
        if not rows:
            continue
        summary.extend([f'## {title}', '', *header])
        for row in rows:
            values = [row['task'] or row['dataset'], row['compiler'], row['accepted_cases'], row['rejected_cases'],
                      row['failed_cases'], row['timed_cases'], *(cell_ms(row, name) for name in ALGORITHMS),
                      row.get('speedup', '—'), *(row.get(f'{name}_peak_workspace_bytes', '—') for name in ALGORITHMS),
                      row.get('workspace_overhead_ratio', '—')]
            summary.append('| ' + ' | '.join(map(str, values)) + ' |')
        summary.append('')
    for profile, progress in sorted(manifest.get('progress', {}).items()):
        composite = Counter(row['status'] for row in progress.get('composite', []))
        if composite:
            summary.extend([f'## Composite 正确性（{profile}）', '',
                            f'通过 {composite["PASS"]}，拒绝 {composite["REJECT"]}，失败 {composite["FAILED"]}。'
                            '逐案例栅格哈希保存在审计清单。', ''])
    summary.extend(['## 验证范围', '',
                    '- 冻结合成数据使用独立参考栅格哈希。S06 保留正确性检查。',
                    '- PolyTopoBench 使用两个算法交叉验证及受配置限制的独立参考抽样。',
                    '- TIGER 使用两个算法交叉验证。涉及精确孔洞分区的图层与源环参考结果比较。',
                    '- 诊断模式的分阶段数字保存在执行日志。', ''])
    if manifest.get('errors'):
        summary.extend(['## 执行异常', '', *[f'- {outward(error)}' for error in manifest['errors']], ''])
    summary.append('逐次测量、逐案例汇总和拒绝原因随本报告保存在同一评测目录。')
    (output / 'report.md').write_text('\n'.join(summary) + '\n', encoding='utf-8')


def artifact_hashes(output):
    paths = [output / 'report.md', output / 'comparison.csv', output / 'audit/rejected.csv',
             output / 'audit/execution.log']
    paths.extend(output / algorithm / f'{dataset}.csv' for algorithm in ALGORITHMS for dataset in DATASETS)
    return {path.relative_to(output).as_posix(): sha(path) for path in paths if path.is_file()}


def regenerate(source, destination_parent=None):
    source = Path(source).resolve()
    manifest = json.loads((source / 'audit/manifest.json').read_text(encoding='utf-8'))
    if manifest['schema_version'] != SCHEMA or manifest['status'] == 'RUNNING':
        raise ValueError('Report regeneration requires a finished evaluation with the current schema')
    raw_files = ['audit/rejected.csv', 'audit/execution.log']
    raw_files.extend(f'{algorithm}/{dataset}.csv' for algorithm in ALGORITHMS for dataset in DATASETS)
    for relative in raw_files:
        if sha(source / relative) != manifest['artifacts_sha256'][relative]:
            raise ValueError(f'Raw evidence hash differs: {relative}')
    output = create_output(destination_parent or source.parent)
    for relative in raw_files:
        shutil.copyfile(source / relative, output / relative)
    manifest['regenerated_from'] = {
        'path': str(source), 'manifest_sha256': sha(source / 'audit/manifest.json'), 'utc': timestamp()}
    render_report(output, manifest)
    manifest['artifacts_sha256'] = artifact_hashes(output)
    write_manifest(output, manifest)
    return output

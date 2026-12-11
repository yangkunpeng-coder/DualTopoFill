"""Unified SequentialPolygonFill and DualTopoFill evaluation."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import ExitStack, redirect_stdout
import importlib.metadata
import io
from itertools import islice
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import time
import traceback

from tools.config_loader import PROFILES, ROOT, load_config
from tools.evaluation_build import build_profile, build_tools, source_hashes
from real_data.adapters.polytopobench import TASKS
from real_data.adapters.tiger import LEVELS
from tools.evaluation_application import SHARED
from tools.evaluation_inputs import DATASETS, custom_cases, poly_inputs, synthetic_inputs, tiger_inputs
from tools.evaluation_jobs import evaluate_job, initialize, job_result
from tools.evaluation_native import ALGORITHMS, native_regression
from tools.evaluation_report import (SCHEMA, Journal, artifact_hashes, create_output, outward,
                                     regenerate, render_report, timestamp, write_manifest)
from tools.toolchain_discovery import discover, sha

MODES = ('correctness', 'performance', 'application', 'diagnostic')


def parse():
    parser = argparse.ArgumentParser(description=__doc__)
    local = ROOT / 'config/benchmark.local.toml'
    parser.add_argument('--config', type=Path, default=local if local.is_file() else ROOT / 'config/benchmark.example.toml')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--mode', choices=MODES)
    action.add_argument('--check-only', action='store_const', const='correctness', dest='mode')
    action.add_argument('--build-only', action='store_true')
    action.add_argument('--check-env', action='store_true')
    action.add_argument('--regenerate-report', type=Path, metavar='EVALUATION_DIRECTORY')
    parser.add_argument('--compiler', choices=PROFILES, action='append', help='compiler profile, repeatable')
    parser.add_argument('--datasets', choices=DATASETS, nargs='+', help='override enabled datasets')
    for flag in ('repeats', 'warmup', 'synthetic-warmup', 'application-repeats', 'workers', 'order-seed',
                 'reference-samples', 'reference-work-limit'):
        parser.add_argument('--' + flag, type=int)
    parser.add_argument('--case-limit', type=int, help='limit per selected PolyTopoBench task and for Synthetic')
    parser.add_argument('--polytopobench-task', action='append', choices=TASKS,
                        help='select a validation task, repeatable')
    parser.add_argument('--results-root', type=Path, help='parent for a new evaluation directory')
    data = parser.add_mutually_exclusive_group()
    data.add_argument('--data', type=Path, help='custom JSONL or JSONL.GZ, recorded in the synthetic CSVs')
    data.add_argument('--legacy-synthetic', action='store_const', const='legacy', dest='legacy')
    data.add_argument('--complexity-sizes', nargs='+', type=int,
                      help='analytic nested-ring families (diagnostic or performance mode)')
    data.add_argument('--quick', action='store_const', const='quick', dest='legacy',
                      help='legacy frozen fixed correctness cases and one stress case')
    parser.add_argument('--tiger-county', action='append', help='select a prepared county GEOID, repeatable')
    parser.add_argument('--tiger-resolutions', type=int, nargs='+')
    args = parser.parse_args()
    if (args.data or args.legacy or args.complexity_sizes) and (args.datasets or args.build_only or args.check_env):
        parser.error('Custom and legacy inputs select their own dataset')
    return parser, args


def configuration(parser, args):
    config = load_config(args.config)
    protocol = config['benchmark']
    for key in ('mode', 'repeats', 'warmup', 'synthetic_warmup', 'workers', 'order_seed',
                'reference_samples', 'reference_work_limit'):
        value = getattr(args, key)
        if value is not None:
            protocol[key] = value
    if args.legacy == 'quick' and args.repeats is None:
        protocol['repeats'] = 3
    if args.complexity_sizes:
        if (args.mode not in (None, 'diagnostic', 'performance')
                or len(set(args.complexity_sizes)) != len(args.complexity_sizes) or min(args.complexity_sizes) < 1):
            parser.error('Use unique positive complexity sizes with diagnostic or performance mode')
        protocol['mode'] = args.mode or 'diagnostic'
    if args.application_repeats is not None:
        config['application']['repeats'] = args.application_repeats
    if args.warmup is not None and args.synthetic_warmup is None:
        protocol['synthetic_warmup'] = args.warmup
    if (protocol['repeats'] < 1 or protocol['workers'] < 1
            or config['application']['repeats'] < 1
            or any(protocol[key] < 0 for key in ('warmup', 'synthetic_warmup', 'order_seed',
                                                 'reference_samples', 'reference_work_limit'))
            or (os.name == 'nt' and protocol['workers'] > 61)):
        parser.error('Use positive repeats/workers and non-negative warmup, seed, and reference limits')
    if args.case_limit is not None and (args.case_limit < 1 or args.legacy or args.complexity_sizes):
        parser.error('Use a positive case limit for current PolyTopoBench, Synthetic TRSB or custom inputs')
    selected = args.compiler or config['build']['performance_profiles']
    if len(selected) != len(set(selected)) or any(not config['toolchains'][name]['enabled'] for name in selected):
        parser.error('Use unique, enabled compiler profiles')
    config['build']['performance_profiles'] = selected
    for name, toolchain in config['toolchains'].items():
        toolchain['enabled'] = name in selected
    datasets = (['synthetic'] if args.data or args.legacy or args.complexity_sizes else args.datasets
                or [name for name, settings in config['datasets'].items() if settings['enabled']])
    if protocol['mode'] == 'application' and not (args.build_only or args.check_env):
        if 'synthetic' in datasets and (args.datasets or args.data or args.legacy):
            parser.error('Application mode requires real PolyTopoBench or TIGER inputs')
        datasets = [name for name in datasets if name != 'synthetic']
    if len(datasets) != len(set(datasets)) or not set(datasets) <= set(DATASETS):
        parser.error('Use unique, supported datasets')
    if not datasets and not (args.build_only or args.check_env):
        parser.error('Enable at least one dataset')
    for name, settings in config['datasets'].items():
        settings['enabled'] = name in datasets
    if args.polytopobench_task:
        config['datasets']['polytopobench']['tasks'] = args.polytopobench_task
    if args.tiger_resolutions:
        resolutions = args.tiger_resolutions
        padding = config['datasets']['tiger']['padding']
        if len(resolutions) != len(set(resolutions)) or any(not 2 * padding < r <= 2**20 for r in resolutions):
            parser.error('Use unique TIGER canvas sizes within the valid range')
        config['datasets']['tiger']['resolutions'] = resolutions
    return config, selected, datasets


def call_environment():
    versions = {}
    for package in ('numpy', 'pyogrio', 'pyproj', 'shapely', 'geopandas'):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            pass
    uname = platform.uname()
    return dict(os=dict(system=uname.system, version=uname.version, release=uname.release),
                processor=uname.processor, machine=uname.machine, logical_cpus=os.cpu_count(),
                python=sys.version, python_executable=sys.executable, pointer_bits=struct.calcsize('P') * 8,
                packages=versions, timer=vars(time.get_clock_info('perf_counter')))


def git(command):
    result = subprocess.run(['git', '--no-optional-locks', *command], cwd=ROOT, text=True, errors='replace',
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return result.stdout.strip() if result.returncode == 0 else None


def load_inputs(config, datasets, args, manifest, journal):
    jobs, paths = [], {}
    application = manifest['protocol']['mode'] == 'application'
    for dataset in datasets:
        options = config['datasets'][dataset]
        try:
            start = time.perf_counter_ns()
            if dataset == 'polytopobench':
                entries, info, files = poly_inputs(options, limit=args.case_limit, application=application)
            elif dataset == 'tiger':
                entries, info, files, rejections = tiger_inputs(options, args.tiger_county)
                journal.result(dataset, '', dict(rows=[], rejected=rejections))
            elif args.complexity_sizes:
                from compare.complexity import diagnostic_cases

                entries = [('synthetic', 'complexity', list(diagnostic_cases(args.complexity_sizes)))]
                info = dict(kind='analytic_complexity', sizes=args.complexity_sizes)
                files = {}
            elif args.data:
                path = args.data.resolve()
                files = {path: sha(path)}
                entries = [('synthetic', 'custom', [(case, None) for case in islice(custom_cases(path), args.case_limit)])]
                info = dict(kind='custom', path=str(path))
            else:
                entries, info, files = synthetic_inputs(options, args.legacy, args.case_limit)
            count = sum(len(LEVELS) if dataset == 'tiger' else cases[2] if application else len(cases)
                        for _, _, cases in entries)
            if application:
                info['input_audit_ns'] = time.perf_counter_ns() - start
            manifest['datasets'][dataset] = dict(info, source_files_sha256={str(p): h for p, h in files.items()},
                                                 expected_cases=count, planned_jobs=len(entries), status='AUDITED')
            paths.update(files)
            jobs.extend(entries)
            journal.log(f'{dataset} source audit PASS, {count} cases, {len(entries)} jobs')
        except Exception as error:
            manifest['datasets'][dataset] = {'status': 'FAILED'}
            manifest['errors'].append(outward(f'{dataset} source audit: {error}'))
            journal.log(traceback.format_exc(), console=False)
            journal.log(manifest['errors'][-1])
    jobs.sort(key=lambda job: 0 if job[0] == 'polytopobench' else 1 if job[0] == 'tiger' else 2)
    return jobs, paths


def completed_jobs(jobs, directory, compiler, protocol):
    initargs = (str(directory), compiler, protocol)
    if protocol['workers'] == 1:
        initialize(*initargs)
        for job in jobs:
            yield evaluate_job(job)
        return
    with ProcessPoolExecutor(max_workers=protocol['workers'], initializer=initialize, initargs=initargs) as pool:
        futures = {pool.submit(evaluate_job, job): job[:2] for job in jobs}
        for future in as_completed(futures):
            try:
                yield future.result()
            except Exception:
                dataset, group = futures[future]
                yield dict(job_result(dataset, group), failure=traceback.format_exc())


def verify_profiles(output, profiles):
    if len(profiles) < 2:
        return
    from tools.evaluation_report import read_rows

    decisions = defaultdict(dict)
    for dataset in DATASETS:
        for row in read_rows(output / ALGORITHMS[0] / f'{dataset}.csv'):
            key = dataset, row['case_id']
            decisions[key][row['compiler']] = ('ACCEPT', row['input_sha256'], row['raster_sha256'])
    for row in read_rows(output / 'audit/rejected.csv'):
        if row['scope'] == 'case':
            decisions[row['dataset'], row['case_id']][row['compiler']] = ('REJECT', row['input_sha256'], row['details'])
    for key, profile_rows in decisions.items():
        if set(profile_rows) != set(profiles) or len(set(profile_rows.values())) != 1:
            raise ValueError(f'Cross-compiler correctness differs for {key}: {profile_rows}')


def run_profile(output, profile, build, jobs, protocol, manifest, journal):
    progress = manifest['progress'][profile] = dict(datasets={}, composite=[])
    expected = Counter(dataset for dataset, _, _ in jobs)
    completed = 0
    for result in completed_jobs(jobs, build['directory'], build['compiler']['path'], protocol):
        dataset = result['dataset']
        report = progress['datasets'].setdefault(dataset, dict(jobs=0, cases=0, accepted=0, rejected=0,
                                                              timed_cases=0, reference_samples=0,
                                                              source_ring_references=0, failed_jobs=0,
                                                              application_trials=0))
        report['jobs'] += 1
        report['cases'] += result['case_count']
        accepted_rows = [row for row in result['rows'] if row['algorithm'] == ALGORITHMS[0]]
        report['accepted'] += len({row['case_id'] for row in accepted_rows})
        report['rejected'] += sum(row['scope'] == 'case' for row in result['rejected'])
        report['timed_cases'] += sum(row.get('iteration') == 1 for row in accepted_rows)
        report['reference_samples'] += result.get('reference_samples', 0)
        report['source_ring_references'] += sum(row['verification'] == 'source_ring_reference'
                                               and row.get('iteration') in (1, None) for row in accepted_rows)
        report['application_trials'] += sum(row['owner'] == SHARED and row['component'] in ('task', 'county_input')
                                             for row in result['application'])
        for row in result['rows']:
            frequency = row.get('clock_frequency_hz')
            if frequency:
                if progress.setdefault('scan_clock_frequency_hz', frequency) != frequency:
                    raise ValueError(f'{profile} native scan clock frequency changed')
        if result['composite']:
            progress['composite'].append(result['composite'])
        if result.get('failure'):
            report['failed_jobs'] += 1
            identifier = result.get('active_case') or result['group']
            message = outward(result['failure'].strip().splitlines()[-1])
            manifest['errors'].append(f'{profile}/{dataset}/{identifier} {message}')
            result['rejected'].append(dict(task=result['group'], case_id=identifier, scope='failure',
                                           reason='execution_failure', input_sha256='', details=message))
            journal.log(f'FAILED {profile}/{dataset}/{identifier} {message}')
            journal.log(result['failure'], console=False)
        journal.result(dataset, profile, result)
        completed += 1
        if (completed % 16 == 0 or report['jobs'] == expected[dataset] or result.get('failure')):
            journal.log(f'{profile} {dataset} {report["jobs"]}/{expected[dataset]} jobs, '
                        f'{report["cases"]} cases, {report["failed_jobs"]} failed jobs')
            write_manifest(output, manifest)
    progress['composite'].sort(key=lambda row: row['case_id'])
    for dataset, report in progress['datasets'].items():
        planned = manifest['datasets'][dataset]
        if report['cases'] != planned['expected_cases'] or report['cases'] != report['accepted'] + report['rejected']:
            manifest['errors'].append(f'{profile}/{dataset} incomplete case inventory: {report}')
        if dataset == 'tiger':
            if report['rejected'] or len(progress['composite']) != planned['composite_count']:
                manifest['errors'].append(f'{profile}/tiger incomplete layer or Composite acceptance')
            elif any(row['status'] != 'PASS' for row in progress['composite']):
                manifest['errors'].append(f'{profile}/tiger Composite correctness failed')
        if protocol['mode'] == 'performance':
            should_time = report['accepted']
            if dataset == 'tiger' and not manifest['config']['effective']['datasets']['tiger']['independent']:
                should_time = 0
            if dataset == 'synthetic':
                should_time = {'TRSB': planned.get('performance_cases', 0), 'frozen_legacy': 90,
                               'frozen_legacy_quick': 1}.get(planned['kind'], should_time)
            if report['timed_cases'] != should_time:
                manifest['errors'].append(f'{profile}/{dataset} expected {should_time} timed cases, got {report["timed_cases"]}')
        if protocol['mode'] == 'application':
            required = planned['planned_jobs'] * protocol['application_repeats']
            if report['application_trials'] != required:
                manifest['errors'].append(f'{profile}/{dataset} expected {required} complete application trials, '
                                          f'got {report["application_trials"]}')
        report['status'] = ('FAILED' if any(error.startswith(f'{profile}/{dataset}') for error in manifest['errors'])
                            else 'PASS')


def evaluate(args, config, profiles, datasets):
    output = create_output(args.results_root or config['paths']['results'])
    build_root = Path(config['paths']['build'])
    protocol = dict(config['benchmark'])
    protocol['warmup_by_dataset'] = dict(polytopobench=protocol['warmup'], tiger=protocol['warmup'],
                                         synthetic=protocol['synthetic_warmup'])
    protocol['warmup_source'] = {
        'polytopobench': '--warmup' if args.warmup is not None else 'benchmark.warmup',
        'tiger': '--warmup' if args.warmup is not None else 'benchmark.warmup',
        'synthetic': ('--synthetic-warmup' if args.synthetic_warmup is not None else '--warmup'
                      if args.warmup is not None else 'benchmark.synthetic_warmup (default 3 if omitted)')}
    protocol['application_repeats'] = config['application']['repeats']
    protocol['case_limit'] = args.case_limit
    if args.check_env or args.build_only:
        protocol['mode'] = 'check_env' if args.check_env else 'build_only'
    manifest = dict(schema_version=SCHEMA, status='RUNNING', started_utc=timestamp(), algorithms=ALGORITHMS,
                    protocol=protocol, environment=call_environment(), datasets={}, builds={}, progress={}, errors=[],
                    config=dict(path=str(args.config.resolve()), sha256=sha(args.config), effective=config),
                    command=[sys.executable, *sys.argv], source_sha256=source_hashes(),
                    git=dict(revision=git(['rev-parse', 'HEAD']), branch=git(['branch', '--show-current']),
                             worktree_status=git(['status', '--porcelain', '--untracked-files=normal'])),
                    timing=dict(
                        raster_ns=dict(clock='QueryPerformanceCounter' if os.name == 'nt' else 'CLOCK_MONOTONIC',
                                       api=dict(zip(ALGORITHMS, ('spf_rasterize_validated', 'dtf_rasterize_validated'))),
                                       boundary='Inside the native timing host, around one public validated raster call',
                                       preparation='Exactly one pf_validate_geometry per case; queries and allocations before timing',
                                       statistic='Per-case median ratio; unweighted geometric mean across positive resolved ratios',
                                       units='nanoseconds calculated from retained native ticks and clock frequency'),
                        public_call_ns=dict(clock='time.perf_counter_ns', mode='diagnostic',
                                            api=dict(zip(ALGORITHMS, ('spf_rasterize', 'dtf_rasterize'))),
                                            boundary='Legacy complete public call including geometry validation'),
                        application=dict(clock='time.perf_counter_ns', boundary='Sum of exclusive application phases',
                                         prepared_tiger='prepared GeoPackage and pre-audited release identity index',
                                         shared_cost='Recorded once and attributed once to each algorithm alternative',
                                         output='Dense in-memory outputs; file I/O for experiment evidence is excluded',
                                         independent_repeats=protocol['application_repeats']),
                        concurrent_jobs=protocol['workers'] > 1))
    with ExitStack() as stack:
        journal = Journal(output, stack, application=protocol['mode'] == 'application')
        journal.log(f'Output {output}')
        journal.log('RUN ' + subprocess.list2cmdline(manifest['command']), console=False)
        write_manifest(output, manifest)
        try:
            discovery, environments = discover(config)
            manifest['compiler_discovery'] = discovery
            jobs, paths = ([], {}) if args.check_env or args.build_only else load_inputs(
                config, datasets, args, manifest, journal)
            write_manifest(output, manifest)
            for profile in profiles:
                try:
                    compiler = discovery['profiles'][profile]
                    if compiler['status'] != 'FOUND':
                        raise RuntimeError(f'Compiler discovery status {compiler["status"]}')
                    env = environments[profile]
                    toolchain = build_tools(env, profile)
                    expected = config['toolchains'][profile]
                    actual = {key: compiler.get(key) for key in ('version', 'toolset', 'sdk')}
                    actual.update({name: toolchain[name]['version'] for name in ('cmake', 'ninja', 'ctest')})
                    for key, value in actual.items():
                        required = expected.get(f'expected_{key}')
                        if required and required not in (value or ''):
                            raise RuntimeError(f'{profile} {key} differs from configured version {required}: {value}')
                    if args.check_env:
                        manifest['builds'][profile] = dict(compiler=compiler, build_tools=toolchain, environment_check='PASS')
                        continue
                    directory = build_root / ('cl' if profile == 'msvc' else profile)
                    build = build_profile(profile, directory, compiler, env, toolchain, journal.log)
                    manifest['builds'][profile] = build
                    with ExitStack() as native_context:
                        if os.name == 'nt':
                            native_context.enter_context(os.add_dll_directory(str(Path(compiler['path']).parent)))
                        capture = native_context.enter_context(io.StringIO())
                        with redirect_stdout(capture):
                            native_regression(directory)
                        journal.log(capture.getvalue().rstrip(), console=False)
                    build['exact_and_public_api_regression'] = 'PASS'
                    journal.log(f'{profile} x64 Release build and native regressions PASS')
                    write_manifest(output, manifest)
                    if jobs:
                        run_profile(output, profile, build, jobs, protocol, manifest, journal)
                    if any(sha(directory / filename) != digest for filename, digest in build['binaries_sha256'].items()):
                        raise RuntimeError(f'{profile} binary changed during evaluation')
                except Exception as error:
                    manifest['errors'].append(outward(f'{profile} {type(error).__name__}: {error}'))
                    journal.log(traceback.format_exc(), console=False)
                    journal.log(manifest['errors'][-1])
            if source_hashes() != manifest['source_sha256'] or sha(args.config) != manifest['config']['sha256']:
                raise ValueError('Source or configuration changed during evaluation')
            for path, expected in paths.items():
                if sha(path) != expected:
                    raise ValueError(f'Input SHA-256 differs at completion: {path}')
            journal.flush()
            if not manifest['errors']:
                verify_profiles(output, profiles)
            for dataset in datasets if jobs else []:
                statuses = [p['datasets'].get(dataset, {}).get('status') for p in manifest['progress'].values()]
                if all(status == 'PASS' for status in statuses) and len(statuses) == len(profiles):
                    manifest['datasets'][dataset]['status'] = 'PASS'
                elif manifest['datasets'][dataset]['status'] == 'AUDITED':
                    manifest['datasets'][dataset]['status'] = 'FAILED'
        except (Exception, KeyboardInterrupt) as error:
            manifest['errors'].append(outward(f'{type(error).__name__}: {error}'))
            journal.log(traceback.format_exc(), console=False)
        performed = any(item['accepted'] or item['rejected'] for p in manifest['progress'].values()
                        for item in p['datasets'].values())
        manifest['status'] = ('PASS' if not manifest['errors'] else 'PARTIAL_FAILURE' if performed else 'FAILED')
        try:
            render_report(output, manifest)
        except Exception as error:
            manifest['status'] = 'FAILED'
            manifest['errors'].append(outward(f'Measurement/report validation: {error}'))
            journal.log(traceback.format_exc(), console=False)
        journal.log(f'{manifest["status"]} {output}')
    manifest['finished_utc'] = timestamp()
    manifest['artifacts_sha256'] = artifact_hashes(output)
    write_manifest(output, manifest)
    print(f'Report {output / "report.md"}', flush=True)
    return int(manifest['status'] != 'PASS')


def main():
    parser, args = parse()
    if args.regenerate_report:
        print(regenerate(args.regenerate_report, args.results_root), flush=True)
        return 0
    config, profiles, datasets = configuration(parser, args)
    return evaluate(args, config, profiles, datasets)

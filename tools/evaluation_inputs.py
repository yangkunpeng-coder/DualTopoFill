"""Audit source files and plan complete case jobs with the existing adapters."""

from collections import Counter
import hashlib
from itertools import islice
import json
from pathlib import Path
import sys

from real_data.adapters.polytopobench import ADAPTER_VERSION, TASKS, PolyTopoBenchAdapter
from real_data.adapters.tiger import LEVELS, TigerAdapter, read_csv
from tools.config_loader import ROOT
from tools.synthetic_benchmark import load_data
from tools.toolchain_discovery import sha

DATASETS = ('polytopobench', 'tiger', 'synthetic')
POLY_COUNTS = dict(zip(TASKS, (3500, 432, 432, 432)))


def json_digest(value):
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def custom_cases(path):
    """Read JSONL or JSONL.GZ with the shared polygon input schema."""
    import gzip

    opener = gzip.open if path.suffix == '.gz' else open
    seen = set()
    with opener(path, 'rt', encoding='utf-8') as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            case = json.loads(line)
            cid = case.setdefault('case_id', f'custom-{line_number}')
            if not isinstance(cid, str) or not cid or cid in seen:
                raise ValueError(f'Invalid/duplicate case_id at line {line_number}')
            seen.add(cid)
            for key in ('image_width', 'image_height'):
                if type(case[key]) is not int or not 0 < case[key] <= 2**52:
                    raise ValueError(f'Invalid {key} at line {line_number}')
            if case['image_width'] * case['image_height'] > (sys.maxsize - 8) // 4:
                raise ValueError('Raster allocation overflows host size')
            if not isinstance(case['polygons'], list):
                raise ValueError('polygons must be a list')
            for polygon in case['polygons']:
                if (not isinstance(polygon['points'], list) or
                        any(not isinstance(point, list) or len(point) != 2
                            or any(type(x) not in (int, float) for x in point)
                            for point in polygon['points'])):
                    raise ValueError('Each point must contain two numeric coordinates')
            yield case
    if not seen:
        raise ValueError('Empty custom dataset')


def batches(entries, size):
    stream = iter(entries)
    while batch := list(islice(stream, size)):
        yield batch


def poly_inputs(settings, *, limit=None, application=False):
    root = Path(settings['root'])
    tasks = settings.get('tasks', list(TASKS))
    if not tasks or len(set(tasks)) != len(tasks) or not set(tasks) <= set(TASKS):
        raise ValueError('Select unique PolyTopoBench validation tasks from the four official tasks')
    # Optional declared inventory is used by the integration fixture. The default is the frozen release.
    counts = settings.get('expected_cases', POLY_COUNTS)
    if set(counts) != set(TASKS) or any(type(n) is not int or n < 1 for n in counts.values()):
        raise ValueError('Invalid PolyTopoBench expected case counts')
    registry = root / 'tasks.json'
    files = {registry: sha(registry)}
    adapter = PolyTopoBenchAdapter(root)
    alignment = adapter.audit_deventer_alignment()
    if not alignment['all_image_ids_identical'] or not alignment['file_name_and_dimensions_match']:
        raise ValueError('Deventer source image identities, names or dimensions differ')
    audit = {}
    jobs = []
    # All three Deventer inputs are read when auditing alignment.
    for task in dict.fromkeys([*tasks, *TASKS[1:]]):
        detail = adapter.audit_task(task)
        if detail['registry_hash_match'] is not True or detail['image_count'] != counts[task]:
            raise ValueError(f'PolyTopoBench source SHA-256 or case count differs for {task}: {detail}')
        audit[task] = detail
        files[root / detail['annotation_file']] = detail['annotation_sha256']
        if task in tasks:
            planned = min(counts[task], limit) if limit is not None else counts[task]
            if application:
                entries = (root, limit, planned)
            else:
                entries = [(case, None) for case in islice(adapter.iter_task_cases(task), limit)]
                if len(entries) != planned:
                    raise ValueError(f'PolyTopoBench conversion completeness differs for {task}')
            jobs.append(('polytopobench', task, entries))
    return jobs, {'adapter_version': ADAPTER_VERSION, 'tasks': audit, 'deventer_alignment': alignment,
                  'frozen_release_inventory': counts == POLY_COUNTS, 'selected_tasks': list(tasks),
                  'case_limit_per_task': limit}, files


def synthetic_inputs(settings, legacy=None, limit=None):
    if legacy:
        from benchmark import data_cases

        root = ROOT / 'benchmark_data'
        manifest = root / 'manifest.json'
        reference = ROOT / 'compare/reference_all_expected.csv.gz'
        files = {p: sha(p) for p in (manifest, reference)}
        metadata = json.loads(manifest.read_text(encoding='utf-8'))
        files.update({root / row['path']: row['sha256'] for row in metadata['data_files']
                      if (root / row['path']).is_file()})
        entries = list(data_cases(root, 'full' if legacy == 'legacy' else 'fixed'))
        if legacy == 'quick':
            pressure = next(data_cases(root, 'stress'))
            entries.append(pressure)
        kind = 'frozen_legacy_quick' if legacy == 'quick' else 'frozen_legacy'
    else:
        root = Path(settings['root'])
        manifest = root / 'manifest.json'
        manifest_hash = sha(manifest)
        metadata, entries = load_data(root)
        files = {manifest: manifest_hash, **{root / name: digest for name, digest in metadata['files'].items()}}
        kind = 'TRSB'
    entries.sort(key=lambda item: item[0].get('suite') == 'S06')
    candidates = len(entries)
    if limit is not None:
        entries = entries[:limit]
    jobs = [('synthetic', kind, batch) for batch in batches(entries, 64)]
    return jobs, {'kind': kind, 'manifest_sha256': files[manifest],
                  'candidates': candidates, 'selected_cases': len(entries), 'case_limit': limit,
                  'dataset': metadata.get('name', kind),
                  'performance_cases': sum(case.get('suite') in ('S01', 'S02', 'S03', 'S04', 'S05')
                                           for case, _ in entries)}, files


def tiger_inputs(settings, counties=None):
    if not settings.get('prepared_dir'):
        raise ValueError('Configure datasets.tiger.prepared_dir with a checksummed prepared run')
    adapter = TigerAdapter(settings)
    counties = sorted(counties or adapter.by_county)
    if len(set(counties)) != len(counties) or not set(counties) <= adapter.by_county.keys():
        raise ValueError('TIGER county selection must contain unique prepared GEOIDs')
    if settings['target_crs'] != adapter.source_crs:
        raise ValueError('TIGER evaluation requires the prepared source CRS')
    files = {Path(settings['root']) / row['file']: row['sha256'].lower() for row in adapter.source}
    # The validated Adapter checks the data consumed here. Also retain the hashes of
    # the prepared release and its checksum manifest, including the class mapping inputs.
    files.update({adapter.directory / name: digest for name, digest in adapter.hashes.items()})
    checksums = adapter.directory / 'SHA256SUMS.txt'
    files[checksums] = sha(checksums)
    mapping = json_digest(adapter.class_mapping)
    source_rejects = [dict(case_id=f'{row["level"]}:{row["geoid"]}', task=row['level'],
                           scope='source_identity', reason=row['reject_reason'],
                           input_sha256=json_digest(row), details=json.dumps(row, sort_keys=True))
                      for row in read_csv(adapter.directory / 'identity_mapping.csv')
                      if row['dataset_status'] == 'REJECTED' and row['geoid'][:5] in counties]
    largest_first = sorted(counties, key=lambda county: -len(adapter.by_county[county]['block']))
    options = {key: settings[key] for key in ('padding', 'target_crs', 'independent', 'composite')}
    jobs = [('tiger', f'{county}/r{res}', (county, res, dict(adapter.by_county[county]), adapter.gpkg,
                                          adapter.source_crs, options))
            for county in largest_first for res in sorted(settings['resolutions'], reverse=True)]
    metadata = dict(adapter.audit(), prepared_dir=str(adapter.directory), case_count=len(jobs) * len(LEVELS),
                    composite_count=len(jobs) if settings['composite'] else 0, selected_counties=counties,
                    class_mapping_sha256=mapping, class_mapping_records=len(adapter.class_mapping),
                    selected_source_rejections=dict(Counter(row['reason'] for row in source_rejects)))
    return jobs, metadata, files, source_rejects

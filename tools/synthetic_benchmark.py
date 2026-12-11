"""Read and verify the frozen TRSB input and independent reference records."""

from collections import Counter
import gzip
from itertools import zip_longest
import json
from pathlib import Path

if __package__:
    from tools.synthetic_generate import COUNTS, NAMES, encoded, sha
else:
    from synthetic_generate import COUNTS, NAMES, encoded, sha

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'datasets/synthetic'


def load_data(data=DATA):
    manifest = json.loads((data / 'manifest.json').read_text(encoding='utf-8'))
    files = {f'{suite}_{NAMES[suite]}/{name}' for suite in COUNTS
             for name in ('cases.jsonl.gz', 'expected.jsonl.gz')}
    if manifest['version'] != '1.0' or manifest['counts'] != COUNTS or set(manifest['files']) != files:
        raise ValueError('TRSB version or manifest inventory differs')
    for name, expected in manifest['files'].items():
        if sha((data / name).read_bytes()) != expected:
            raise ValueError(f'TRSB file SHA-256 differs: {name}')
    geometries, ids, entries = set(), set(), []
    totals, accepted = Counter(), Counter()
    for suite in COUNTS:
        folder = data / f'{suite}_{NAMES[suite]}'
        with (gzip.open(folder / 'cases.jsonl.gz', 'rt', encoding='utf-8') as cases,
              gzip.open(folder / 'expected.jsonl.gz', 'rt', encoding='utf-8') as references):
            for case_line, reference_line in zip_longest(cases, references):
                if case_line is None or reference_line is None:
                    raise ValueError(f'TRSB case and reference lengths differ: {suite}')
                case, reference = json.loads(case_line), json.loads(reference_line)
                identifier = case['case_id']
                geometry = sha(encoded([case['image_width'], case['image_height'], case['polygons']]))
                if (case['suite'] != suite or reference['suite'] != suite or identifier in ids
                        or geometry in geometries or identifier != reference['case_id']
                        or sha(encoded(case)) != reference['input_sha256']
                        or case['expected_status'] != reference['expected_status']):
                    raise ValueError(f'TRSB frozen case identity differs: {identifier}')
                ids.add(identifier)
                geometries.add(geometry)
                totals[suite] += 1
                accepted[suite] += case['expected_status'] == 'accept'
                entries.append((case, reference))
    if totals != COUNTS or accepted != manifest['accepted'] or len(entries) != manifest['unique_records']:
        raise ValueError('TRSB manifest totals differ')
    return manifest, entries

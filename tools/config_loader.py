"""Configuration for the evaluation layer; never changes the algorithm API."""
from pathlib import Path
import os
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ('msvc', 'clang_cl', 'clang', 'gcc')
LEVELS = ('county', 'tract', 'bg', 'block')


def absolute(value):
    p = Path(os.path.expandvars(value)).expanduser()
    return (p if p.is_absolute() else ROOT / p).resolve()


def load_config(path):
    with Path(path).open('rb') as stream:
        c = tomllib.load(stream)
    if c.get('schema_version') not in (1, 2):
        raise ValueError('Unsupported config schema_version')
    for section in ('paths', 'build', 'toolchains', 'benchmark', 'datasets'):
        if not isinstance(c.get(section), dict):
            raise ValueError(f'Missing section: {section}')
    for name in ('build', 'results'):
        c['paths'][name] = str(absolute(c['paths'][name]))
    if c['build']['configuration'] != 'Release' or c['build']['generator'] != 'Ninja':
        raise ValueError('Evaluation requires Release/Ninja')
    selected = c['build']['performance_profiles']
    if (not isinstance(selected, list) or not selected or len(set(selected)) != len(selected)
            or not set(selected) <= set(PROFILES)):
        raise ValueError('Invalid performance_profiles')
    if set(c['toolchains']) != set(PROFILES):
        raise ValueError(f'Toolchain profiles must be {PROFILES}')
    for name, p in c['toolchains'].items():
        if type(p['enabled']) is not bool:
            raise ValueError(f'{name}: enabled must be boolean')
        if p.get('path'):
            p['path'] = str(absolute(p['path']))
        p['search_dirs'] = [str(absolute(x)) for x in p.get('search_dirs', [])]
        if name in selected and not p['enabled']:
            raise ValueError(f'Performance profile disabled: {name}')
    c['build']['vs_roots'] = [str(absolute(x)) for x in c['build'].get('vs_roots', [])]
    b = c['benchmark']
    b.setdefault('mode', 'performance')
    b.setdefault('workers', 1)
    b.setdefault('synthetic_warmup', 3)
    if b['mode'] not in ('correctness', 'performance', 'application', 'diagnostic'):
        raise ValueError('Invalid benchmark.mode')
    for name, minimum in [('repeats',1), ('warmup',0), ('order_seed',0), ('reference_samples',0),
                          ('reference_work_limit',0), ('workers',1), ('synthetic_warmup',0)]:
        if type(b[name]) is not int or b[name] < minimum:
            raise ValueError(f'Invalid benchmark.{name}')
    application = c.setdefault('application', {})
    if not isinstance(application, dict):
        raise ValueError('Invalid application section')
    application.setdefault('repeats', 1)
    if type(application['repeats']) is not int or application['repeats'] < 1:
        raise ValueError('Invalid application.repeats')
    for name in ('synthetic','polytopobench','tiger'):
        d = c['datasets'][name]
        if type(d['enabled']) is not bool:
            raise ValueError(f'{name}: enabled must be boolean')
        d['root'] = str(absolute(d['root']))
    t = c['datasets']['tiger']
    if t.get('prepared_dir'):
        t['prepared_dir'] = str(absolute(t['prepared_dir']))
    if t['enabled']:
        for key in ('independent', 'composite'):
            if type(t[key]) is not bool:
                raise ValueError(f'TIGER {key} must be boolean')
        if not (t['independent'] or t['composite']):
            raise ValueError('Enable at least one TIGER mode')
        if type(t['padding']) is not int or t['padding'] < 1:
            raise ValueError('TIGER padding must be a positive integer')
        rs = t['resolutions']
        if not rs or len(set(rs)) != len(rs) or any(type(x) is not int or x <= 2*t['padding'] or x > 2**20 for x in rs):
            raise ValueError('Invalid TIGER resolutions')
        if len(t['files']) != 4 or len(set(t['files'])) != 4 or any(Path(x).name != x for x in t['files']):
            raise ValueError('Specify four unique TIGER ZIP basenames')
    return c

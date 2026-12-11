"""Measured application phases and raw evidence for the real-data paths."""

from collections import defaultdict
import random
import time

from tools.evaluation_inputs import json_digest
from tools.evaluation_native import ALGORITHMS, Output, ScanCall, paired_order

SHARED = 'Shared'
PHASES = ('load_ns', 'adapter_ns', 'mapping_ns', 'validation_ns', 'workspace_ns',
          'raster_ns', 'composite_ns', 'output_ns')
APPLICATION_FIELDS = ('dataset', 'compiler', 'unit', 'iteration', 'component', 'owner',
                      'resolution', 'width', 'height', 'status', 'accepted_cases', 'rejected_cases',
                      'input_sha256', 'raster_sha256', *PHASES)
SHAREABLE = {'load_ns', 'adapter_ns', 'mapping_ns', 'validation_ns', 'workspace_ns'}


class Trial:
    """Record exclusive phases. A shared phase is recorded once for both pipelines."""

    def __init__(self, unit, iteration, order_seed, resolution=None):
        self.unit, self.iteration, self.resolution = unit, iteration, resolution
        self.order = random.Random(f'{order_seed}:application:{unit}:{iteration}')
        self.phases = defaultdict(dict)
        self.evidence = {}

    def measure(self, component, phase, function, *args, owner=SHARED, **kwargs):
        start = time.perf_counter_ns()
        try:
            return function(*args, **kwargs)
        finally:
            self.add(component, phase, time.perf_counter_ns() - start, owner)

    def add(self, component, phase, elapsed, owner=SHARED):
        if phase not in PHASES or elapsed < 0 or (owner == SHARED and phase not in SHAREABLE):
            raise ValueError(f'Invalid application phase {owner}/{phase}')
        phases = self.phases[component, owner]
        phases[phase] = phases.get(phase, 0) + elapsed

    def record(self, component, inputs, outputs, accepted, rejected, status='PASS', width=None, height=None):
        self.evidence[component] = dict(status=status, width=width, height=height,
            accepted_cases=accepted, rejected_cases=rejected,
            input_sha256=inputs if isinstance(inputs, str) else json_digest(inputs),
            raster_sha256=outputs if isinstance(outputs, str) else json_digest(outputs) if outputs is not None else '')

    def rows(self):
        for component, evidence in self.evidence.items():
            for owner in (SHARED, *ALGORITHMS):
                yield dict(unit=self.unit, iteration=self.iteration, component=component,
                           owner=owner, resolution=self.resolution, **evidence,
                           **self.phases.get((component, owner), {}))


def rasterize_case(native, case, trial, component, tiger):
    geometry, admission, workspace_ns, validation_ns = native.prepare(case, timed=True)
    trial.add(component, 'workspace_ns', workspace_ns)
    trial.add(component, 'validation_ns', validation_ns)
    outcomes = {name: admission for name in ALGORITHMS}
    if admission['status'] == 2:
        return outcomes, {}, '', {}, {}
    retained = geometry.memory_prefix()
    scans = {}
    for name in paired_order(trial.order):
        scan = trial.measure(component, 'workspace_ns', ScanCall, native.libraries[name], geometry, owner=name)
        trial.add(component, 'raster_ns', scan.run_application(), name)
        scans[name] = scan
    digest = native.verify_pair(scans)
    native.audit_scan(geometry, Output(geometry.width, geometry.height), case['case_id'], digest)
    if geometry.memory_prefix() != retained:
        raise AssertionError('Read-only validated geometry changed during application scanning')
    masks = {}
    if tiger:
        import numpy as np

        for name, scan in scans.items():
            masks[name] = trial.measure(component, 'output_ns', np.frombuffer, scan.output.raw(),
                                        dtype='<u4', owner=name)
    return outcomes, {name: [{}] for name in ALGORITHMS}, digest, masks, {}

"""Complete-case assessment jobs. Workers return evidence to one result writer."""

import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import traceback
from types import SimpleNamespace

from real_data.adapters.polytopobench import PolyTopoBenchAdapter
from real_data.adapters.tiger import LEVELS, TigerGeometryError, grid, layer_topology, project_layer_case
from tools.evaluation_application import Trial, rasterize_case
from tools.evaluation_inputs import json_digest
from tools.evaluation_native import ALGORITHMS, NativeEvaluation


def initialize(directory, compiler, settings):
    global native, protocol, dll_directory
    dll_directory = os.add_dll_directory(str(Path(compiler).parent)) if os.name == 'nt' else None
    native = NativeEvaluation(Path(directory))
    protocol = settings


def add_case(result, task, case, reference, timing, tiger=False, sample=False, trial=None, component=None):
    identifier = case['case_id']
    result['active_case'] = identifier
    case_hash = json_digest(case)
    if trial is None:
        settings = dict(protocol, warmup=protocol['warmup_by_dataset'][result['dataset']])
        outcomes, samples, digest, masks, counts = native.evaluate(case, settings, reference, timing, tiger)
    else:
        outcomes, samples, digest, masks, counts = rasterize_case(native, case, trial, component, tiger)
    result['case_count'] += 1
    if not digest:
        details = dict(outcomes)
        if tiger:
            from tools.tiger_admission import reject_rings

            details['source_rings'] = reject_rings(case, outcomes)
        if reference:
            details['expected_status'] = reference.get('expected_status', reference.get('status'))
        result['rejected'].append(dict(task=task, case_id=identifier, scope='case',
            reason='geometric_rejection', input_sha256=case_hash,
            details=json.dumps(details, ensure_ascii=False, sort_keys=True)))
        return {}, False

    kind = 'frozen_reference' if reference else 'cross_validation'
    independent = None
    if tiger and case['source_hole_partitions']:
        from tools.tiger_admission import source_raster_comparison

        check = source_raster_comparison(case, masks[ALGORITHMS[0]].reshape(
            case['image_height'], case['image_width']))
        if check['differing_pixels'] or check['source_sha256'] != digest:
            raise AssertionError(f'TIGER source-ring exact raster differs: {check}')
        kind, independent = 'source_ring_reference', digest
    elif sample:
        vertices = sum(len(p['points']) for p in case['polygons'])
        work = case['image_width'] * case['image_height'] * max(1, vertices)
        if work <= protocol['reference_work_limit']:
            from compare.reference_rasterizer import little_endian_bytes, rasterize

            independent = hashlib.sha256(little_endian_bytes(rasterize(case))).hexdigest()
            if independent != digest:
                raise AssertionError(f'Independent reference differs: {independent} vs {digest}')
            kind = 'independent_sample'
    width, height = case['image_width'], case['image_height']
    dimensions = dict(polygon_count=len(case['polygons']), vertex_count=sum(len(p['points']) for p in case['polygons']),
                      width=width, height=height, pixel_count=width * height)
    for name, measurements in samples.items():
        for measurement in measurements:
            result['rows'].append(dict(algorithm=name, task=task, case_id=identifier,
                **dimensions, **measurement, correctness='PASS', verification=kind,
                input_sha256=case_hash, raster_sha256=digest))
    for name, values in counts.items():
        result['counts'].append(dict(algorithm=name, task=task, case_id=identifier,
                                     input_sha256=case_hash, raster_sha256=digest, **values))
    return masks, independent is not None


def record_tiger_layer(trial, result, level, case_id, canvas):
    matches = [r for r in result['rows'] if r['case_id'] == case_id and r['algorithm'] == ALGORITHMS[0]]
    rejected = [r for r in result['rejected'] if r['case_id'] == case_id and r['scope'] == 'case']
    if len(matches) + len(rejected) != 1:
        raise AssertionError(f'Invalid application layer inventory for {case_id}')
    row = (matches or rejected)[0]
    trial.record(level, row['input_sha256'], row.get('raster_sha256'), len(matches), len(rejected),
                 status='PASS' if matches else 'REJECT', width=canvas['width'], height=canvas['height'])


def overlay(dst, src):
    import numpy as np

    np.copyto(dst, src, where=src != 0)


def county_canvas(geometries, county, resolution, padding):
    return grid(geometries[f'county:{county}'].bounds, resolution, padding)


def layer_features(rows, geometries):
    return [(row, geometries[row['spatial_node_id']]) for row in rows]


def tiger_group(result, args, trial=None):
    import numpy as np
    from shapely.errors import GEOSException
    from tools.check_tiger_topology import county_geometries

    county, resolution, levels, gpkg, crs, settings = args
    identifier = f'tiger:2026:{county}:r{resolution}'
    result['active_case'] = identifier
    adapter = SimpleNamespace(gpkg=gpkg, settings=settings, source_crs=crs, by_county={county: levels})
    if trial:
        geometries, rows = trial.measure('county_input', 'load_ns', county_geometries, adapter, county)
        canvas = trial.measure('county_input', 'mapping_ns', county_canvas, geometries, county, resolution,
                               settings['padding'])
    else:
        geometries, rows = county_geometries(adapter, county)
        canvas = county_canvas(geometries, county, resolution, settings['padding'])
    shape = canvas['width'] * canvas['height']
    outputs = {}
    if settings['composite']:
        for name in ALGORITHMS:
            outputs[name] = (trial.measure('Composite', 'composite_ns', np.zeros, shape, dtype='<u4', owner=name)
                             if trial else np.zeros(shape, dtype='<u4'))
    shallow_to_deep = []
    for level in LEVELS:
        cid = f'{identifier}:{level}'
        result['active_case'] = cid
        task = f'{level}/r{resolution}'
        features = (trial.measure(level, 'adapter_ns', layer_features, rows[level], geometries)
                    if trial else layer_features(rows[level], geometries))
        try:
            if trial:
                topology = trial.measure(level, 'adapter_ns', layer_topology, level, features)
                case = trial.measure(level, 'mapping_ns', project_layer_case, county, level, topology, canvas,
                                     resolution, settings['target_crs'])
            else:
                topology = layer_topology(level, features)
                case = project_layer_case(county, level, topology, canvas, resolution, settings['target_crs'])
        except (TigerGeometryError, GEOSException) as error:
            result['case_count'] += 1
            result['rejected'].append(dict(task=task, case_id=cid, scope='case', reason='adapter_rejection',
                input_sha256=json_digest([row for row, _ in features]),
                details=json.dumps(dict(message=str(error), source_features=len(features)))))
            if trial:
                record_tiger_layer(trial, result, level, cid, canvas)
            continue
        masks, _ = add_case(result, task, case, None,
                            protocol['mode'] == 'performance' and settings['independent'], tiger=True,
                            trial=trial, component=level)
        if trial:
            record_tiger_layer(trial, result, level, cid, canvas)
        if masks and outputs:
            for name, data in masks.items():
                if trial:
                    trial.measure('Composite', 'composite_ns', overlay, outputs[name], data, owner=name)
                else:
                    overlay(outputs[name], data)
            shallow_to_deep.append(masks[ALGORITHMS[0]])
        del case, masks
    if outputs:
        result['active_case'] = identifier
        if len(shallow_to_deep) != len(LEVELS):
            result['composite'] = dict(case_id=identifier, status='REJECT', raster_sha256=None)
            rejected = [r['case_id'] for r in result['rejected']]
            result['rejected'].append(dict(task=f'Composite/r{resolution}', case_id=identifier,
                scope='composite', reason='component_rejection', input_sha256='',
                details=json.dumps(dict(rejected_components=rejected))))
        else:
            hashes = {name: hashlib.sha256(data).hexdigest() for name, data in outputs.items()}
            independent = np.zeros(shape, dtype='<u4')
            for mask in reversed(shallow_to_deep):
                np.copyto(independent, mask, where=independent == 0)
            digest = hashlib.sha256(independent).hexdigest()
            if any(value != digest for value in hashes.values()):
                raise AssertionError(f'Composite independent ownership comparison failed: {hashes} vs {digest}')
            result['composite'] = dict(case_id=identifier, status='PASS', raster_sha256=digest,
                                      image_width=canvas['width'], image_height=canvas['height'])
    if trial:
        layer_inputs = [(level, trial.evidence[level]['input_sha256']) for level in LEVELS]
        layer_outputs = [(level, trial.evidence[level]['raster_sha256']) for level in LEVELS]
        trial.record('county_input', layer_inputs, None, 0, 0, width=canvas['width'], height=canvas['height'])
        if outputs:
            composite = result['composite']
            passed = composite['status'] == 'PASS'
            trial.record('Composite', layer_outputs, composite['raster_sha256'], int(passed), int(not passed),
                         status=composite['status'], width=canvas['width'], height=canvas['height'])


def job_result(dataset, group):
    return dict(dataset=dataset, group=group, rows=[], rejected=[], case_count=0,
                counts=[], application=[], composite=None, active_case=None)


def application_job(result, dataset, group, cases):
    for repeat in range(1, protocol['application_repeats'] + 1):
        current = result if repeat == 1 else job_result(dataset, group)
        trial = Trial(group, repeat, protocol['order_seed'], cases[1] if dataset == 'tiger' else None)
        try:
            if dataset == 'tiger':
                tiger_group(current, cases, trial)
            else:
                root, limit, expected = cases
                adapter = PolyTopoBenchAdapter(root)
                trial.measure('task', 'load_ns', adapter._object, group)
                converted = trial.measure('task', 'adapter_ns', list, islice(adapter.iter_task_cases(group), limit))
                if len(converted) != expected:
                    raise ValueError(f'PolyTopoBench application case inventory differs for {group}')
                sampled = 0
                for case in converted:
                    _, checked = add_case(current, group, case, None, False, trial=trial, component='task',
                                          sample=sampled < protocol['reference_samples'])
                    sampled += checked
                current['reference_samples'] = sampled
                rows = [r for r in current['rows'] if r['algorithm'] == ALGORITHMS[0]]
                trial.record('task', sorted((r['case_id'], r['input_sha256']) for r in (*rows, *current['rejected'])),
                             sorted((r['case_id'], r['raster_sha256']) for r in rows),
                             len(rows), len(current['rejected']))
        finally:
            if repeat != 1:
                result['active_case'] = current['active_case']
            result['application'].extend(trial.rows())


def evaluate_job(job):
    dataset, group, cases = job
    result = job_result(dataset, group)
    try:
        if protocol['mode'] == 'application':
            application_job(result, dataset, group, cases)
        elif dataset == 'tiger':
            tiger_group(result, cases)
        else:
            sampled = 0
            for case, reference in cases:
                task = case.get('source_task', case.get('suite', group))
                eligible = protocol['mode'] == 'performance' and task != 'S06'
                if group in ('frozen_legacy_quick', 'frozen_legacy'):
                    eligible = eligible and case['case_id'].startswith('D')
                _, checked = add_case(result, task, case, reference, eligible,
                                      sample=reference is None and sampled < protocol['reference_samples'])
                sampled += checked
            result['reference_samples'] = sampled
    except Exception:
        result['failure'] = traceback.format_exc()
    return result

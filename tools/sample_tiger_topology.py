"""Deterministic TIGER feature samples with full related ring trees."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import ExitStack
import gzip
import json
import os
from pathlib import Path
import random
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from check_tiger_topology import forest_roots, require, write_json
from tools.config_loader import load_config
from real_data.adapters.tiger import LEVELS, TigerAdapter, grid, layer_case, source_ring_case
from tools.evaluation_inputs import json_digest
from tools.evaluation_native import ALGORITHMS, NativeEvaluation
from tools.tiger_admission import reject_rings, source_raster_comparison


def geometry_measure(geometry):
    import shapely

    parts = [geometry] if geometry.geom_type == 'Polygon' else geometry.geoms
    xmin, ymin, xmax, ymax = geometry.bounds
    box = (xmax - xmin) * (ymax - ymin)
    return dict(parts=len(parts), holes=sum(len(part.interiors) for part in parts),
                coordinates=int(shapely.get_num_coordinates(geometry)), bounds=[xmin, ymin, xmax, ymax],
                area_degrees_squared=geometry.area, area_fraction_of_bounds=geometry.area / box if box else 0)


def choose_samples(adapter, seed, known_dir):
    import pyogrio

    rng = random.Random(seed)
    known_counties = {'06001', '06003', '06005'}
    eligible = {level: [row for row in adapter.class_mapping if row['level'] == level and
                        (level != 'block' or row['geoid'][:5] not in known_counties)] for level in LEVELS}
    samples = defaultdict(set)
    for level, rows in eligible.items():
        for row in rng.sample(rows, 120 if level == 'block' else 20):
            samples[level, row['geoid']].add('random_' + level)

    # Include every county and a fixed statewide draw in each other layer for
    # ranking rare geometry, independent of the extra random Block selection.
    candidates = [row for level, n in (('county', 58), ('tract', 500), ('bg', 1000), ('block', 5000))
                  for row in rng.sample(eligible[level], n)]
    node_ids = sorted({row['spatial_node_id'] for row in candidates})
    measures = {}
    for offset in range(0, len(node_ids), 900):
        values = ','.join("'" + node.replace("'", "''") + "'" for node in node_ids[offset:offset + 900])
        frame = pyogrio.read_dataframe(adapter.gpkg, layer='spatial_nodes', columns=['spatial_node_id'],
                                      where=f'spatial_node_id IN ({values})')
        measures.update((node, geometry_measure(geometry)) for node, geometry in zip(frame.spatial_node_id, frame.geometry))
    require(set(measures) == set(node_ids), 'Missing geometry in stratified sample pool')

    def rank(stratum, predicate, order, limit=12):
        scored = sorted((order(measure), row['level'], row['geoid']) for row in candidates
                        if predicate(measure := measures[row['spatial_node_id']]))
        for _, level, geoid in scored[:limit]:
            samples[level, geoid].add(stratum)

    rank('MultiPolygon', lambda m: m['parts'] > 1, lambda m: -m['parts'])
    rank('multiple_interior_rings', lambda m: m['holes'] > 1, lambda m: -m['holes'])
    rank('high_vertex_count', lambda m: True, lambda m: -m['coordinates'])
    rank('small_area', lambda m: m['area_degrees_squared'] > 0, lambda m: m['area_degrees_squared'])
    rank('small_area_fraction_of_bounds', lambda m: m['area_fraction_of_bounds'] > 0,
         lambda m: m['area_fraction_of_bounds'])

    from compare.reference_rasterizer import depths
    deepest = []
    for path in known_dir.glob('*_geometry_equivalence.json'):
        rings = json.loads(path.read_text(encoding='utf-8'))['ring_trees']
        priority = depths(rings)
        deepest.extend((priority[p['id']], p['source_geoid']) for p in rings if priority[p['id']] >= 2)
    selected = set()
    for _, geoid in sorted(deepest, key=lambda item: (-item[0], item[1])):
        if geoid not in selected:
            samples['block', geoid].add('deep_source_ring_tree')
            selected.add(geoid)
            if len(selected) == 12:
                break
    return samples, len(candidates)


def diagnostic_scope(case, geoids):
    """Close the sample over source ancestors, descendants and all feature parts."""
    source_polygons = source_ring_case(case)['polygons']
    roots = forest_roots(source_polygons)
    by_root, feature_roots = defaultdict(set), defaultdict(set)
    for p in source_polygons:
        root, geoid = roots[p['id']], p['source_geoid']
        by_root[root].add(geoid)
        feature_roots[geoid].add(root)
    all_geoids, all_roots = set(geoids), set()
    queue = list(geoids)
    while queue:
        geoid = queue.pop()
        for root in feature_roots[geoid] - all_roots:
            all_roots.add(root)
            queue.extend(by_root[root] - all_geoids)
            all_geoids.update(by_root[root])
    return dict(case, case_id=case['case_id'] + ':stratified', source_feature_count=len(all_geoids),
                source_geoids=sorted(all_geoids), polygons=[p for p in case['polygons'] if roots[p['id']] in all_roots],
                source_hole_partitions=[p for p in case['source_hole_partitions'] if roots[p['hole']['id']] in all_roots])


def sample_county(job):
    import hashlib
    import pyogrio

    county, rows, picked, gpkg, settings, build, output = job
    frame = pyogrio.read_dataframe(gpkg, layer='spatial_nodes', columns=['spatial_node_id'],
                                   where=f"root_spatial_node_id = 'county:{county}'")
    geometries = dict(zip(frame.spatial_node_id, frame.geometry))
    require(len(geometries) == len(frame) and set(geometries) == {
        row['spatial_node_id'] for layer in rows.values() for row in layer}, f'Unexpected sample geometry rows for {county}')
    g = grid(geometries['county:' + county].bounds, 512, settings['padding'])
    evidence = []
    compiler = next(line.split('=', 1)[1] for line in (build / 'CMakeCache.txt').read_text(
        encoding='utf-8').splitlines() if line.startswith('CMAKE_C_COMPILER:'))
    protocol = dict(mode='correctness', order_seed=0)
    with ExitStack() as stack:
        if os.name == 'nt':
            stack.enter_context(os.add_dll_directory(str(Path(compiler).parent)))
        native = NativeEvaluation(build)
        for level, sample_rows in sorted(picked.items()):
            features = [(row, geometries[row['spatial_node_id']]) for row in rows[level]]
            case = diagnostic_scope(layer_case(county, level, features, g, 512, settings['target_crs']), sample_rows)
            outcomes, _, digest, masks, _ = native.evaluate(case, protocol, None, timing=False, tiger=True)
            decision = dict(status='ACCEPT' if digest else 'REJECT', native=outcomes, raster_sha256=digest)
            if digest:
                check = source_raster_comparison(case, masks[ALGORITHMS[0]].reshape(
                    case['image_height'], case['image_width']))
                decision['source_raster'] = check
                if check['differing_pixels'] or check['source_sha256'] != digest:
                    decision['status'] = 'FAILED'
            else:
                decision['source_rings'] = reject_rings(case, outcomes)
            case_path = output / f'{county}_{level}_sample.jsonl.gz'
            with gzip.open(case_path, 'wt', encoding='utf-8', compresslevel=1) as file:
                json.dump(case, file, separators=(',', ':'), allow_nan=False)
                file.write('\n')
            source = {row['geoid']: geom for row, geom in features}
            from compare.reference_rasterizer import depths
            source_rings = source_ring_case(case)['polygons']
            priority = depths(source_rings)
            measurements = [dict(geoid=geoid, strata=sorted(strata),
                                 wkb_sha256=hashlib.sha256(source[geoid].wkb).hexdigest(),
                                 source_rings=[p['id'] for p in source_rings if p['source_geoid'] == geoid],
                                 maximum_source_ring_depth=max(priority[p['id']] for p in source_rings
                                                               if p['source_geoid'] == geoid),
                                 geometry=geometry_measure(source[geoid])) for geoid, strata in sorted(sample_rows.items())]
            result = dict(case_id=case['case_id'], county=county, layer=level, resolution=512,
                          source_features=case['source_feature_count'], rings=len(case['polygons']),
                          vertices=sum(len(p['points']) for p in case['polygons']),
                          partitions=len(case['source_hole_partitions']), case_sha256=json_digest(case),
                          **decision, samples=measurements, adapter_output=case_path.name,
                          verification_scope='Diagnostic ring-tree sample within the original shared county r512 grid')
            write_json(output / f'{county}_{level}_sample.json', result)
            evidence.append(result)
            print(f'{county}/{level}: {decision["status"]} {len(measurements)} selected features', flush=True)
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--known', type=Path, required=True)
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=1)
    parser.add_argument('--seed', type=int, default=20261205)
    args = parser.parse_args()
    settings = load_config(args.config)['datasets']['tiger']
    adapter = TigerAdapter(settings)
    args.output.mkdir(parents=True, exist_ok=False)
    samples, pool_size = choose_samples(adapter, args.seed, args.known)
    grouped = defaultdict(lambda: defaultdict(dict))
    for (level, geoid), strata in samples.items():
        grouped[geoid[:5]][level][geoid] = strata
    strata = Counter(stratum for labels in samples.values() for stratum in labels)
    write_json(args.output / 'sampling_plan.json', dict(seed=args.seed, pool_size=pool_size, strata=strata,
               rule='Unique random Block identities outside the three known counties. Geometry strata ranked in a '
                    'separate seeded statewide pool. Deep source rings sampled from complete known county forests.',
               selection=[dict(level=level, geoid=geoid, strata=sorted(labels))
                          for (level, geoid), labels in sorted(samples.items())]))
    jobs = [(county, adapter.by_county[county], grouped[county], adapter.gpkg, settings,
             args.build, args.output) for county in sorted(grouped, key=lambda c: -len(adapter.by_county[c]['block']))]
    results, failures = [], []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        pending = {pool.submit(sample_county, job): job[0] for job in jobs}
        for future in as_completed(pending):
            try:
                results.extend(future.result())
            except Exception as error:
                failures.append(dict(county=pending[future], reason=str(error)))
                print(failures[-1], flush=True)
    totals = Counter(row['status'] for row in results)
    failures_or_errors = bool(failures or totals['FAILED'])
    summary = dict(status='PARTIAL_FAILURE' if failures_or_errors else 'COMPLETE', scope_counts=totals,
                   checked_features=sum(len(row['samples']) for row in results), selected_features=len(samples),
                   reference_scopes=sum('source_raster' in row for row in results), failures=failures)
    write_json(args.output / 'status.json', summary)
    print(summary, flush=True)
    sys.exit(int(failures_or_errors))


if __name__ == '__main__':
    main()

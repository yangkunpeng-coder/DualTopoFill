"""Read-only TIGER topology evidence for a fresh workspace results directory."""

import argparse
from collections import Counter, defaultdict
import hashlib
import importlib.util
from itertools import zip_longest
import json
import os
from pathlib import Path
import platform
import sqlite3
import sys
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'compare')]

from tools.config_loader import load_config
from real_data.adapters.polytopobench import sha256_file
from real_data.adapters.tiger import (LEVELS, VERSION, TigerAdapter, grid, layer_case, read_csv,
                                      source_ring_case, verify_prepared)


def write_json(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write('\n')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_checksums(directory, log_archive=None):
    checksums = directory / 'SHA256SUMS.txt'
    rows = [{'path': str(checksums), 'sha256': sha256_file(checksums)}]
    seen = set()
    for line in checksums.read_text(encoding='utf-8-sig').splitlines():
        expected, separator, name = line.strip().lstrip('*').partition('  ')
        require(separator and Path(name).name == name and name not in seen,
                f'Invalid checksum line in {checksums}: {line}')
        seen.add(name)
        path = directory / name
        digest = sha256_file(path)
        entry = {'path': str(path), 'sha256': digest, 'bytes': path.stat().st_size}
        if digest != expected.lower():
            require(name == 'run.log' and log_archive is not None, f'Checksum mismatch: {path}')
            with ZipFile(log_archive) as archive:
                snapshot = archive.read(f'{directory.name}/run.log')
                require(archive.read(f'{directory.name}/SHA256SUMS.txt') == checksums.read_bytes()
                        and hashlib.sha256(snapshot).hexdigest() == expected.lower(),
                        'Archived B5.2 log or checksum list differs from the frozen hash')
            current = path.read_bytes()
            tail = current[len(snapshot):].decode('utf-8')
            require(current.startswith(snapshot) and len(tail.splitlines()) == 1
                    and 'Evidence ZIP created:' in tail, 'Live B5.2 log differs beyond the archive notice')
            entry.update(archived_sha256=expected.lower(), archive=str(log_archive), appended_notice=tail.strip())
            print(f'B5.2 archive log verified; live run.log has one appended archive notice', flush=True)
        rows.append(entry)
    if log_archive is not None:
        rows.append({'path': str(log_archive), 'sha256': sha256_file(log_archive), 'bytes': log_archive.stat().st_size})
    return rows


def audit(settings, output, b52_dir, b52_archive):
    import geopandas
    import numpy
    import pandas
    import pyogrio
    import pyproj
    import shapely

    prepared = Path(settings['prepared_dir'])
    manifest, _, source = verify_prepared(prepared, settings['root'], settings['files'])
    b52 = b52_dir or Path(manifest['b5_2_audit_dir'])
    inventory = check_checksums(prepared) + check_checksums(b52, b52_archive)
    gpkg = prepared / manifest['geopackage']['file']
    b52_input = {row['file']: row for row in read_csv(b52 / 'input_manifest.csv')}
    for row in source:
        name = row['file']
        path = Path(settings['root']) / name
        old = b52_input[name]
        require(path.stat().st_size == int(row['bytes']) == int(old['bytes'])
                and row['sha256'] == old['sha256'], f'B5.2 source metadata mismatch: {name}')
        vsi = '/vsizip/' + path.as_posix()
        raw = pyogrio.read_info(vsi, layer=old['layer'])
        require(raw['crs'] == old['crs'] == manifest['source_crs']
                and int(raw['features']) == int(old['feature_count_reported'])
                and old['id_field'] in raw['fields'], f'B5.2 raw layer mismatch: {name}')
        inventory.append({'path': str(path), 'sha256': row['sha256'], 'bytes': int(row['bytes']),
                          'layer': raw['layer_name'], 'features': int(raw['features']),
                          'crs': raw['crs'], 'fields': raw['fields'].tolist()})

    info = pyogrio.read_info(gpkg, layer='spatial_nodes')
    require(pyproj.CRS(info['crs']) == pyproj.CRS(manifest['geopackage']['crs'])
            == pyproj.CRS(settings['target_crs']), 'Prepared and configured CRS mismatch')
    levels = Counter()
    sizes = Counter()
    keys = set()
    members = Counter()
    canonical = {}
    for row in read_csv(prepared / 'canonical_spatial_nodes.csv'):
        node = row['spatial_node_id']
        require(node not in canonical, f'Duplicate spatial node: {node}')
        canonical[node] = (row['representative_level'], row['representative_geoid'],
                           row['parent_spatial_node_id'], row['root_spatial_node_id'],
                           int(row['hierarchy_depth']), int(row['member_count']))
    rejected = {(row['level'], row['geoid']): row for row in read_csv(prepared / 'rejected_features.csv')}
    for row, old in zip_longest(read_csv(prepared / 'identity_mapping.csv'),
                                read_csv(b52 / 'spatial_node_mapping.csv')):
        require(row is not None and old is not None and all(row[k] == v for k, v in old.items()),
                'B5.2 and prepared identity rows differ')
        level, geoid = row['level'], row['geoid']
        key = (level, geoid)
        require(key not in keys, f'Duplicate identity: {key}')
        keys.add(key)
        status = row['dataset_status']
        levels[level, status] += 1
        sizes[geoid[:5], level, status] += 1
        if status == 'ACCEPTED':
            node = row['spatial_node_id']
            rep_level, rep_geoid, _, root, depth, _ = canonical[node]
            require(root == 'county:' + geoid[:5]
                    and int(row['hierarchy_depth_after_equality_collapse']) == depth
                    and ((rep_level, rep_geoid) == key or row['merged_with_parent'] == 'true'),
                    f'Canonical identity mismatch: {key}')
            members[node] += 1
            if row['merged_with_parent'] == 'true':
                sizes[geoid[:5], level, 'EQUAL_ALIAS'] += 1
        else:
            require(status == 'REJECTED' and row['spatial_node_id'] not in canonical
                    and row['reject_reason'] and rejected.pop(key, None) == row,
                    f'Invalid upstream reject row: {key}')

    counts = manifest['counts']
    require(not rejected and len(keys) == counts['source_identity_records'] and len(canonical) == counts['canonical_spatial_nodes']
            and sum(members.values()) == counts['accepted_original_units']
            and sum(levels[level, 'REJECTED'] for level in LEVELS) == counts['rejected_original_units']
            and sum(n for (_, _, status), n in sizes.items() if status == 'EQUAL_ALIAS')
            == counts['equality_identity_records_accepted'], 'Identity inventory mismatch')
    seen_edges = set()
    for row in read_csv(prepared / 'forest_edges.csv'):
        child, parent = row['child_spatial_node_id'], row['parent_spatial_node_id']
        level, geoid, expected_parent, root, depth, _ = canonical[child]
        require(child not in seen_edges and parent == expected_parent and root == canonical[parent][3]
                and depth == canonical[parent][4] + 1 and row['child_level'] == level
                and row['child_geoid'] == geoid and int(row['child_depth']) == depth,
                f'Canonical forest edge mismatch: {child}')
        seen_edges.add(child)
    require(len(seen_edges) == counts['strict_containment_edges'], 'Forest edge count mismatch')
    with sqlite3.connect(gpkg.as_uri() + '?mode=ro&immutable=1', uri=True) as database:
        srs = database.execute('SELECT srs_id FROM gpkg_geometry_columns WHERE table_name = ?',
                               ('spatial_nodes',)).fetchone()[0]
        require(srs == 4269, f'Unexpected GPKG SRS: {srs}')
        stored = set()
        for node, level, geoid, parent, root, depth, member_count in database.execute(
                'SELECT spatial_node_id, representative_level, representative_geoid, '
                'parent_spatial_node_id, root_spatial_node_id, hierarchy_depth, member_count FROM spatial_nodes'):
            require(node not in stored and canonical[node] == (level, geoid, parent or '', root, depth, member_count)
                    and members[node] == member_count and (node in seen_edges) == bool(parent),
                    f'GPKG node differs from verified identity/forest tables: {node}')
            stored.add(node)
    require(len(stored) == len(canonical) == int(info['features']), 'GPKG spatial node inventory mismatch')
    representatives = Counter(node[0] for node in canonical.values())
    for layer in manifest['source_layers']:
        level = layer['level']
        require(representatives[level] == layer['canonical_geometries_written']
                and levels[level, 'ACCEPTED'] + levels[level, 'REJECTED'] == layer['expected_mapping_records'],
                f'Layer inventory mismatch: {level}')

    write_json(output / 'input_sha256.json', inventory)
    write_json(output / 'workspace_audit.json', dict(
        prepared_dir=str(prepared), b52_dir=str(b52), prepared_manifest=manifest,
        platform=platform.platform(), python=sys.version, executable=sys.executable, adapter=VERSION,
        dependencies={package.__name__: package.__version__ for package in
                      (geopandas, numpy, pandas, pyogrio, pyproj, shapely)}, geos=shapely.geos_version_string,
        gpkg_fields=info['fields'].tolist(), gdal_crs=info['crs'], gpkg_srs_id=srs,
        canonical_by_level=representatives,
        upstream_by_level={level: {status: levels[level, status] for status in ('ACCEPTED', 'REJECTED')}
                           for level in LEVELS},
        upstream_by_county=[dict(county=c, layer=l, status=s, count=n) for (c, l, s), n in sorted(sizes.items())],
    ))
    print(f'PASS input audit: {len(inventory)} SHA-256 entries, {len(stored)} nodes, {len(keys)} identities',
          flush=True)


def county_geometries(adapter, county):
    import pyogrio
    from pyproj import CRS

    rows = adapter.by_county[county]
    frame = pyogrio.read_dataframe(adapter.gpkg, layer='spatial_nodes', columns=['spatial_node_id'],
                                   where=f"root_spatial_node_id = 'county:{county}'")
    geometries = dict(zip(frame.spatial_node_id, frame.geometry))
    require(CRS(frame.crs) == CRS(adapter.source_crs) == CRS(adapter.settings['target_crs']),
            f'Unexpected CRS for {county}')
    require(len(geometries) == len(frame) and set(geometries) == {
        row['spatial_node_id'] for layer in rows.values() for row in layer}, f'Unexpected geometry rows for {county}')
    return geometries, rows


def ring_relations(case, features):
    """Audit source rings by part and index before any V9 normalization."""
    from shapely.geometry import Polygon
    from shapely.strtree import STRtree

    ids = {(p['source_geoid'], p['source_part'], p['source_ring']): p['id'] for p in case['polygons']}
    outer, holes = {}, {}
    for row, geometry in features:
        parts = [geometry] if geometry.geom_type == 'Polygon' else geometry.geoms
        for part_id, part in enumerate(parts):
            pid = ids[row['geoid'], part_id, 0]
            outer[pid] = Polygon(part.exterior)
            for ring_id, ring in enumerate(part.interiors, 1):
                hid = ids[row['geoid'], part_id, ring_id]
                holes[hid] = (pid, Polygon(ring))
    pids = list(outer)
    shells = list(outer.values())
    tree = STRtree(shells)
    matches, tangencies = [], []
    for hid, (pid, hole) in holes.items():
        contact = hole.boundary.intersection(outer[pid].boundary)
        equals = sorted(pids[int(i)] for i in tree.query(hole, predicate='covered_by')
                        if hole.equals(shells[int(i)]))
        if not contact.is_empty:
            tangencies.append(dict(hole_id=hid, exterior_id=pid, contact_type=contact.geom_type,
                                   contact_wkt=contact.wkt, matching_exteriors=equals))
        for other in equals:
            matches.append(dict(hole_id=hid, exterior_id=pid, matching_exterior_id=other,
                                contact_type=None if contact.is_empty else contact.geom_type))
    return matches, tangencies


def validator_rows(case, validators):
    from input_types import ERRORS, run_case

    result = {}
    for name, validator in validators.items():
        status, error = run_case(validator, case)
        result[name] = dict(status=status, error_code=error.code, error_name=ERRORS[error.code],
                            polygon_id=error.polygon_id, related_polygon_id=error.related_polygon_id,
                            point_index=error.point_index)
    return result


def reproduce(settings, output, build, baseline_adapter):
    import pyogrio

    from input_types import bind
    from real_data.cli import write_jsonl_gz
    from run import library_path
    from tiger_reference import reference_mask

    baseline = sys.modules['real_data.adapters.tiger']
    if baseline_adapter is not None:
        spec = importlib.util.spec_from_file_location('real_data.adapters._tiger_baseline', baseline_adapter)
        require(spec is not None and spec.loader is not None, 'Unable to load the saved TIGER adapter')
        baseline = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(baseline)
    require(baseline.VERSION == '0.2.2', 'Supply the saved v0.2.2 module with --baseline-adapter')
    adapter = baseline.TigerAdapter(settings)
    compiler = next(line.split('=', 1)[1] for line in (build / 'CMakeCache.txt').read_text(encoding='utf-8').splitlines()
                    if line.startswith('CMAKE_C_COMPILER:'))
    handle = os.add_dll_directory(str(Path(compiler).parent)) if os.name == 'nt' else None
    libraries = {name: library_path(build, library) for name, library in
                 [('SequentialPolygonFill', 'sequential_polygon_fill_bench'), ('DualTopoFill', 'dualtopofill_audit')]}
    validators = {name: bind(path) for name, path in libraries.items()}
    cases = ('06001', '06003', '06005')
    expected = {'06001': (14, {'060014287003004'}), '06003': (15, {'060030100001050', '060030100001053'}),
                '06005': (15, {'060050003011005', '060050003011006'})}
    raw_zip = next(Path(settings['root']) / row['file'] for row in adapter.source if 'tabblock' in row['file'])
    try:
        for county in cases:
            geometries, rows = county_geometries(adapter, county)
            features = [(row, geometries[row['spatial_node_id']]) for row in rows['block']]
            g = grid(geometries['county:' + county].bounds, 512, settings['padding'])
            case = baseline.layer_case(county, 'block', features, g, 512, adapter.source_crs)
            native = validator_rows(case, validators)
            print(f'{case["case_id"]}: {native}', flush=True)
            by_id = {p['id']: p for p in case['polygons']}
            matches, tangencies = ring_relations(case, features)
            raw = pyogrio.read_dataframe('/vsizip/' + raw_zip.as_posix(), columns=['GEOID20'],
                                         where=f"GEOID20 LIKE '{county}%'")
            raw_by_geoid = dict(zip(raw.GEOID20, raw.geometry))
            require(len(raw) == len(raw_by_geoid) and all(raw_by_geoid[row['geoid']].equals(geom)
                    for row, geom in features), f'Prepared Block geometry differs from raw feature in {county}')
            reference_parents = {m['matching_exterior_id']: m['hole_id'] for m in matches}
            require(len(reference_parents) == len(matches), f'Ambiguous exact relationships in {county}')
            extended = {**case, 'polygons': [dict(p, parent_id=reference_parents.get(p['id'], p['parent_id']))
                                             for p in case['polygons']]}
            baseline_mask = reference_mask(case)
            source_mask = reference_mask(extended)
            write_jsonl_gz(output / f'{county}_block_r512_baseline.jsonl.gz', [case])
            affected = expected[county][1]
            scoped = [p for p in case['polygons'] if p['source_geoid'] in affected]
            scoped_ids = {p['id'] for p in scoped}
            require(all(p['parent_id'] is None or p['parent_id'] in scoped_ids for p in scoped),
                    f'External parent in the minimal reproduction for {county}')
            isolated = dict(case, case_id=case['case_id'] + ':minimal', polygons=scoped)
            minimal_native = validator_rows(isolated, validators)
            write_json(output / f'{county}_block_r512.json', dict(
                case_id=case['case_id'], source_count=len(features), raw_count=len(raw), issues=native,
                minimal_case=isolated, minimal_issues=minimal_native,
                matched_holes=[dict(m, parent=by_id[m['exterior_id']], hole=by_id[m['hole_id']],
                                    child=by_id[m['matching_exterior_id']]) for m in matches],
                tangent_holes=[dict(t, parent=by_id[t['exterior_id']], hole=by_id[t['hole_id']]) for t in tangencies],
                exact_reference=dict(baseline_sha256=hashlib.sha256(baseline_mask.tobytes()).hexdigest(),
                                     source_tree_sha256=hashlib.sha256(source_mask.tobytes()).hexdigest(),
                                     differing_pixels=int((baseline_mask != source_mask).sum()),
                                     policy='Original rings; equal child PAINT logically nested under its HOLE. '
                                            'Independent closed pixel-center reference, even for invalid V9 input.'),
                validator_binaries_sha256={name: sha256_file(path) for name, path in libraries.items()},
            ))
            for label, decision in native.items():
                source_ids = {by_id[decision[field]]['source_geoid'] for field in ('polygon_id', 'related_polygon_id')
                              if decision[field] in by_id}
                require(decision['error_code'] == expected[county][0] and source_ids == affected
                        and minimal_native[label]['error_code'] == expected[county][0],
                        f'{label} historical error differs for {county}: {decision}/{source_ids}')
            print(f'{county}: {len(matches)} exact matches, {len(tangencies)} tangent holes; reproduction PASS', flush=True)
    finally:
        if handle:
            handle.close()


def forest_roots(polygons):
    by_id = {p['id']: p for p in polygons}
    roots = {}
    for pid in by_id:
        visiting = set()
        current = pid
        while current not in roots and by_id[current]['parent_id'] is not None:
            require(current not in visiting, f'Cycle in reconstructed source ring tree at {pid}')
            visiting.add(current)
            current = by_id[current]['parent_id']
        root = roots.get(current, current)
        roots[current] = root
        for node in visiting:
            roots[node] = root
    return roots


def known_relations(settings, output, baseline):
    from real_data.cli import open_jsonl
    from tools.tiger_admission import source_raster_comparison

    adapter = TigerAdapter(settings)
    all_matches, all_tangencies = [], []
    complex_matches = []
    for county in ('06001', '06003', '06005'):
        old = json.loads((baseline / f'{county}_block_r512.json').read_text(encoding='utf-8'))
        (_, original), = open_jsonl(baseline / f'{county}_block_r512_baseline.jsonl.gz')
        geometries, rows = county_geometries(adapter, county)
        features = [(row, geometries[row['spatial_node_id']]) for row in rows['block']]
        bounds = geometries['county:' + county].bounds
        case = layer_case(county, 'block', features, grid(bounds, 512, settings['padding']), 512, adapter.source_crs)
        source = source_ring_case(case)
        def inventory(polygons):
            return {p['id']: {key: value for key, value in p.items() if key != 'parent_id'} for p in polygons}

        require(case['source_geoids'] == original['source_geoids'] and
                inventory(source['polygons']) == inventory(original['polygons']),
                f'Lost or altered source ring or identity in {county}')
        roots = forest_roots(source['polygons'])
        normalized = {p['id']: p for p in case['polygons']}
        original_ids = {p['id']: p for p in source['polygons']}
        by_feature = defaultdict(list)
        by_root = defaultdict(list)
        for p in source['polygons']:
            by_feature[p['source_geoid']].append(p['id'])
            by_root[roots[p['id']]].append(p['id'])
        partitions = {t['hole']['id']: t for t in case['source_hole_partitions']}

        def evidence(hid):
            partition = partitions[hid]
            siblings = partition['paint_polygon_ids']
            require(all(normalized[pid]['parent_id'] == partition['hole']['parent_id']
                        and original_ids[pid]['parent_id'] == hid for pid in siblings),
                    f'Incorrect parenting in {county}/{hid}')
            relevant = [partition['hole'], *(original_ids[pid] for pid in siblings)]
            return dict(county=county, hole=partition['hole'],
                        paint=[normalized[pid] for pid in siblings],
                        entire_features={p['source_geoid']: by_feature[p['source_geoid']] for p in relevant},
                        complete_source_tree=by_root[roots[hid]],
                        exact_boundary_certificate=True)

        for record in old['matched_holes']:
            match = evidence(record['hole_id'])
            require([p['id'] for p in match['paint']] == [record['matching_exterior_id']],
                    f'Exact-match source relationship changed in {county}/{record["hole_id"]}')
            match['contact_type'] = record['contact_type']
            all_matches.append(match)
            child = record['child']
            if len(by_feature[child['source_geoid']]) > 1:
                complex_matches.append(dict(match, child_rings=[original_ids[pid] for pid in by_feature[child['source_geoid']]]))
        for record in old['tangent_holes']:
            all_tangencies.append(dict(evidence(record['hole_id']), contact_wkt=record['contact_wkt'],
                                       matching_single_ring=bool(record['matching_exteriors'])))
        comparison = source_raster_comparison(case)
        write_json(output / f'{county}_geometry_equivalence.json', dict(
            county=county, layer='block', resolution=512, crs=adapter.source_crs, tolerance=0,
            source_ring_count=len(source['polygons']), output_ring_count=len(normalized),
            identity_count=case['source_feature_count'], verified_against_baseline_sha256=sha256_file(
                baseline / f'{county}_block_r512_baseline.jsonl.gz'), reference=comparison,
            ring_trees=[{key: p[key] for key in ('id', 'parent_id', 'operation', 'class_id', 'source_geoid',
                                                 'source_part', 'source_ring')} for p in source['polygons']],
        ))
        require(comparison['differing_pixels'] == 0, f'Changed original ring tree raster for {county}: {comparison}')
        print(f'{county}: {len(original_ids)} source rings preserved, {len(partitions)} partitions, '
              f'{comparison["pixels"]} reference pixels equal', flush=True)
    require(len(all_matches) == 184 and len(all_tangencies) == 14, 'Unexpected known-relation inventory')
    write_json(output / 'exact_hole_child_matches.json', all_matches)
    write_json(output / 'tangent_holes.json', all_tangencies)
    write_json(output / 'complex_matched_features.json', complex_matches)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--b52-dir', type=Path)
    parser.add_argument('--b52-archive', type=Path, help='Frozen copy of the B5.2 progress log before its archive notice')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--reproduce-build', type=Path, help='Frozen SequentialPolygonFill and DualTopoFill build for reproducing historical errors')
    mode.add_argument('--baseline', type=Path, help='Audit all known matches and tangencies against a baseline reproduction')
    parser.add_argument('--baseline-adapter', type=Path, help='Saved v0.2.2 adapter source for historical reproduction')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    settings = load_config(args.config)['datasets']['tiger']
    if args.reproduce_build:
        reproduce(settings, args.output, args.reproduce_build, args.baseline_adapter)
    elif args.baseline:
        known_relations(settings, args.output, args.baseline)
    else:
        audit(settings, args.output, args.b52_dir, args.b52_archive)


if __name__ == '__main__':
    main()

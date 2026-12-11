"""TIGER/Line 2026 adapter for prepared TIGER input (read-only).

One county map, common grid for all four administrative layers. Each layer is
one ordinary V9 categorical case, containing all upstream accepted features in
that layer. Source interior rings can be represented by exact PAINT partitions.
Cross-level equal nodes retain their separate administrative identities.
No geometry repair, clipping, snapping, simplification or resampling.
"""
from collections import Counter, defaultdict
from pathlib import Path
import csv
import json
import math

from .base import DatasetAdapter
from .polytopobench import sha256_file

LEVELS = ('county', 'tract', 'bg', 'block')
VERSION = '0.2.4'


class TigerGeometryError(ValueError):
    pass


def read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        yield from csv.DictReader(f)


def verify_prepared(directory, source_root, files):
    directory = Path(directory)
    manifest = json.loads((directory/'performance_dataset_manifest.json').read_text(encoding='utf-8'))
    if not manifest['source_hashes_verified'] or not manifest['counts']['forest_valid']:
        raise ValueError('TIGER prepared manifest does not certify source hashes and forest structure')
    hashes = {}
    for line in (directory/'SHA256SUMS.txt').read_text(encoding='utf-8-sig').splitlines():
        digest, sep, name = line.strip().partition('  ')
        if not sep or Path(name).name != name or name in hashes:
            raise ValueError('Invalid TIGER prepared SHA256SUMS.txt entry')
        hashes[name] = digest.lower()
    gpkg = manifest['geopackage']['file']
    if Path(gpkg).name != gpkg or manifest['geopackage']['layer'] != 'spatial_nodes':
        raise ValueError('Unexpected TIGER prepared GPKG location/layer')
    required = ['performance_dataset_manifest.json','identity_mapping.csv','canonical_spatial_nodes.csv',
                'forest_edges.csv','source_manifest_verified.csv','forest_validation.json',gpkg]
    for name in required:
        if name not in hashes or sha256_file(directory/name) != hashes[name]:
            raise ValueError(f'TIGER prepared checksum mismatch/missing: {name}')
    if hashes[gpkg] != manifest['geopackage']['sha256']:
        raise ValueError('GPKG hash disagrees with TIGER prepared manifest')
    source = list(read_csv(directory/'source_manifest_verified.csv'))
    if len(source) != len(files) or {r['file'] for r in source} != set(files):
        raise ValueError('TIGER prepared source manifest does not match four configured inputs')
    for r in source:
        if str(r['matches_B5_2_audit']).lower() != 'true' or sha256_file(Path(source_root)/r['file']) != r['sha256'].lower():
            raise ValueError(f'TIGER source hash mismatch: {r["file"]}')
    return manifest, hashes, source


def grid(bounds, resolution, padding):
    xmin,ymin,xmax,ymax = map(float,bounds)
    dx,dy = xmax-xmin,ymax-ymin
    if not all(map(math.isfinite,(xmin,ymin,xmax,ymax,dx,dy))) or dx <= 0 or dy <= 0:
        raise TigerGeometryError('Degenerate county bounds')
    ideal = (resolution-2*padding)/max(dx,dy)
    if not math.isfinite(ideal) or ideal <= 0:
        raise ValueError('Unrepresentable TIGER scale')
    exponent = math.frexp(ideal)[1]-1
    scale = math.ldexp(1.,exponent)
    # Keep the original requested canvas, but use a dyadic geometry scale.
    # The occupied extent may be smaller; never claim equal pixel coverage.
    w = min(resolution,math.ceil(dx*ideal)+2*padding)
    h = min(resolution,math.ceil(dy*ideal)+2*padding)
    return {'width':w,'height':h,'bounds':[xmin,ymin,xmax,ymax],'scale':scale,'padding':padding,
            'scale_exponent':exponent,'ideal_scale':ideal,'mapped_extent':[dx*scale,dy*scale],
            'formula':'x=padding+ldexp(X-xmin,k); y=padding+ldexp(ymax-Y,k); exact operations checked'}


def exact_add(a,b):
    # Knuth TwoSum: the residual is the exact rounding error for finite
    # IEEE binary64 operands (round to nearest, gradual underflow).
    s=a+b
    v=s-a
    residual=(a-(s-v))+(b-v)
    if not math.isfinite(s) or residual != 0:
        raise ValueError('TIGER affine translation is not exactly representable; admission incomplete')
    return s


def exact_coordinate(a,b,exponent,padding):
    delta=exact_add(a,-b)
    scaled=math.ldexp(delta,exponent)
    if not math.isfinite(scaled) or math.ldexp(scaled,-exponent)!=delta:
        raise ValueError('TIGER dyadic scale is not exactly representable; admission incomplete')
    return exact_add(scaled,float(padding))


def covers_hole(hole, shells):
    """Certify that simple shell interiors partition a hole, in exact binary64 geometry.

    The oriented shell boundaries must sum to the oriented hole boundary.
    Integer line events cancel even when collinear edges are subdivided differently.
    """
    rings = [[(x.as_integer_ratio(), y.as_integer_ratio()) for x, y in polygon.exterior.coords]
             for polygon in (hole, *shells)]
    scale = max(denominator for ring in rings for point in ring for _, denominator in point)
    events = defaultdict(Counter)
    for index, ring in enumerate(rings):
        points = [(nx * (scale // dx), ny * (scale // dy)) for ((nx, dx), (ny, dy)) in ring]
        edges = list(zip(points, points[1:]))
        twice_area = sum(ax * by - ay * bx for (ax, ay), (bx, by) in edges)
        if twice_area == 0:
            return False
        orientation = 1 if twice_area > 0 else -1
        direction = -orientation if index == 0 else orientation
        for (ax, ay), (bx, by) in edges:
            dx, dy = bx - ax, by - ay
            divisor = math.gcd(dx, dy)
            if divisor == 0:
                return False
            step = 1 if dx > 0 or (dx == 0 and dy > 0) else -1
            ux, uy = step * (dx // divisor), step * (dy // divisor)
            line = events[ux, uy, ux * ay - uy * ax]
            line[ax if ux else ay] += direction
            line[bx if ux else by] -= direction
    return all(not any(line.values()) for line in events.values())


def layer_topology(level, features):
    """Build a ring forest in source coordinates with IDs stable across grids."""
    from shapely.geometry import Polygon
    from shapely.strtree import STRtree

    features = sorted(features, key=lambda feature: feature[0]['geoid'])
    polygons, holes, hole_ids, shells = [], [], [], {}

    def add(ring, op, parent, row, class_id, part, ring_index):
        coords = list(ring.coords)
        if len(coords) < 4 or coords[0] != coords[-1] or any(len(p) != 2 for p in coords):
            raise TigerGeometryError(f'Unsupported ring: {row["geoid"]}')
        if any(not math.isfinite(x) or not math.isfinite(y) for x, y in coords):
            raise TigerGeometryError(f'Nonfinite source coordinate: {row["geoid"]}')
        pid = len(polygons)+1
        polygons.append(dict(id=pid,parent_id=parent,operation=op,class_id=class_id if op=='PAINT' else None,
                             points=coords[:-1],source_geoid=row['geoid'],source_parent_geoid=row['parent_geoid'],
                             source_level=level,source_spatial_node_id=row['spatial_node_id'],source_part=part,source_ring=ring_index))
        return pid

    for row, geom in features:
        if geom is None or geom.is_empty or geom.geom_type not in ('Polygon','MultiPolygon'):
            raise TigerGeometryError(f'Unsupported geometry: {row["geoid"]}')
        parts = [geom] if geom.geom_type=='Polygon' else list(geom.geoms)
        for part, p in enumerate(parts):
            outer_id = add(p.exterior,'PAINT',None,row,row['class_id'],part,0)
            shells[outer_id] = Polygon(p.exterior)
            for j, ring in enumerate(p.interiors,1):
                hid = add(ring,'HOLE',outer_id,row,row['class_id'],part,j)
                holes.append(Polygon(ring));hole_ids.append(hid)
    partitions = {}
    if holes:
        tree = STRtree(holes)
        priorities = [(hole.area, hid) for hole, hid in zip(holes, hole_ids)]
        parents = {}
        shell_ids, shell_geometries = zip(*shells.items())
        for index, hole_index in zip(*tree.query(shell_geometries, predicate='covered_by')):
            pid = shell_ids[index]
            hid = hole_ids[hole_index]
            if polygons[hid - 1]['parent_id'] != pid and (
                    pid not in parents or priorities[hole_index] < priorities[parents[pid]]):
                parents[pid] = hole_index
        children = defaultdict(list)
        for pid, hole_index in parents.items():
            polygons[pid - 1]['parent_id'] = hole_ids[hole_index]
            children[hole_index].append(pid)
        for hole_index, pids in sorted(children.items()):
            hole = holes[hole_index]
            if not hole.is_valid or not covers_hole(hole, [shells[pid] for pid in pids]):
                continue
            hid = hole_ids[hole_index]
            source = polygons[hid - 1]
            partitions[hid] = {'hole': source, 'paint_polygon_ids': sorted(pids)}
            for pid in pids:
                polygons[pid - 1]['parent_id'] = source['parent_id']

    return dict(polygons=[p for p in polygons if p['id'] not in partitions],
                source_hole_partitions=list(partitions.values()), source_geoids=[r['geoid'] for r, _ in features])


def project_layer_case(county, level, topology, g, resolution, crs):
    x0, _, _, y1 = g['bounds']
    k, pad = g['scale_exponent'], g['padding']

    def mapped(polygon):
        points = [[exact_coordinate(x, x0, k, pad), exact_coordinate(y1, y, k, pad)] for x, y in polygon['points']]
        return dict(polygon, points=points)

    polygons = [mapped(p) for p in topology['polygons']]
    partitions = [dict(partition, hole=mapped(partition['hole'])) for partition in topology['source_hole_partitions']]
    geoids = topology['source_geoids']
    return dict(case_id=f'tiger:2026:{county}:r{resolution}:{level}',image_width=g['width'],image_height=g['height'],
                polygons=polygons,source_dataset='TIGER/Line',source_dataset_version='2026',source_task=level,
                source_county_geoid=county,source_resolution=resolution,source_feature_count=len(geoids),
                source_geoids=geoids,source_hole_partitions=partitions,
                grid=g,coordinate_reference=crs,source_adapter_version=VERSION,
                composite_id=f'tiger:2026:{county}:r{resolution}')


def layer_case(county, level, features, g, resolution, crs):
    return project_layer_case(county, level, layer_topology(level, features), g, resolution, crs)


def source_ring_case(case):
    """Reconstruct the source priority tree for independent raster checks."""
    partitions = case.get('source_hole_partitions', [])
    if not partitions:
        return case
    parents = {pid: part['hole']['id'] for part in partitions for pid in part['paint_polygon_ids']}
    polygons = [dict(p, parent_id=parents[p['id']]) if p['id'] in parents else p for p in case['polygons']]
    polygons.extend(part['hole'] for part in partitions)
    return dict(case, polygons=sorted(polygons, key=lambda p: p['id']))


class TigerAdapter(DatasetAdapter):
    name = 'tiger'
    def __init__(self, settings):
        self.settings = settings
        self.directory = Path(settings['prepared_dir'])
        self.manifest, self.hashes, self.source = verify_prepared(self.directory,settings['root'],settings['files'])
        self.gpkg = self.directory/self.manifest['geopackage']['file']
        self.by_county = defaultdict(lambda: defaultdict(list))
        self.rejected = Counter(); self.counts = Counter(); self.adapter_rejections = []
        self.class_mapping = []
        identities = list(read_csv(self.directory/'identity_mapping.csv'))
        if len(identities) != self.manifest['counts']['source_identity_records']:
            raise ValueError('TIGER prepared identity record count mismatch')
        if len({(r['level'],r['geoid']) for r in identities}) != len(identities):
            raise ValueError('Duplicate source identity')
        canonical = {r['spatial_node_id']:r for r in read_csv(self.directory/'canonical_spatial_nodes.csv')}
        if len(canonical) != self.manifest['counts']['canonical_spatial_nodes']:
            raise ValueError('Canonical node count mismatch')
        accepted = sorted((r for r in identities if r['dataset_status']=='ACCEPTED'),key=lambda r:(LEVELS.index(r['level']),r['geoid']))
        if len(accepted) != self.manifest['counts']['accepted_original_units'] or len(accepted) >= 2**32-1:
            raise ValueError('Accepted identity count mismatch/overflow')
        for i,row in enumerate(accepted,1):
            if not row['geoid'].isdigit() or len(row['geoid']) != dict(zip(LEVELS,(5,11,12,15)))[row['level']] or not row['geoid'].startswith('06'):
                raise ValueError('Invalid California GEOID')
            county = row['geoid'][:5]
            node = canonical[row['spatial_node_id']]
            if node['root_spatial_node_id'] != 'county:'+county:
                raise ValueError('Identity and canonical county mismatch')
            row['class_id'] = i
            self.by_county[county][row['level']].append(row)
            self.class_mapping.append({k:row[k] for k in ('class_id','level','geoid','parent_geoid','spatial_node_id')})
            self.counts[row['level']] += 1
        for row in identities:
            if row['dataset_status']=='REJECTED':
                self.rejected[row['reject_reason']] += 1
            elif row['dataset_status']!='ACCEPTED':
                raise ValueError('Unknown TIGER prepared identity status')
        if sum(self.rejected.values()) != self.manifest['counts']['rejected_original_units']:
            raise ValueError('Rejected identity count mismatch')
        import pyogrio
        info = pyogrio.read_info(self.gpkg,layer='spatial_nodes')
        if int(info['features']) != len(canonical) or info['crs'] != self.manifest['geopackage']['crs']:
            raise ValueError('TIGER prepared GPKG count or CRS mismatch')
        self.canonical = canonical
        self.source_crs = info['crs']

    def audit(self):
        return dict(adapter=self.name,adapter_version=VERSION,source_crs=self.source_crs,
                    target_crs=self.settings['target_crs'],source_files=self.source,prepared_hashes=self.hashes,
                    accepted_identities=dict(self.counts),rejected_identities=dict(self.rejected),
                    canonical_nodes=len(self.canonical),county_count=len(self.by_county),
                    resolutions=self.settings['resolutions'],coordinate_policy='exact dyadic affine mapping on source binary64 coordinates; shared county grid; no geometry repair')

    def iter_cases(self):
        import pyogrio
        from pyproj import CRS
        from shapely.errors import GEOSException
        self.adapter_rejections = []
        for county, levels in sorted(self.by_county.items()):
            gdf = pyogrio.read_dataframe(self.gpkg,layer='spatial_nodes',where=f"root_spatial_node_id = 'county:{county}'",
                                        columns=['spatial_node_id'])
            if CRS.from_user_input(gdf.crs) != CRS.from_user_input(self.settings['target_crs']):
                raise ValueError('TIGER requires the prepared source CRS')
            gm = dict(zip(gdf.spatial_node_id,gdf.geometry))
            expected = {r['spatial_node_id'] for rows in levels.values() for r in rows}
            if len(gm)!=len(gdf) or set(gm)!=expected or 'county:'+county not in gm:
                raise ValueError(f'Canonical geometry inventory mismatch for {county}')
            bounds = gm['county:'+county].bounds
            for res in self.settings['resolutions']:
                for level in LEVELS:
                    try:
                        print(f'TIGER convert {county} {level} r{res} features={len(levels[level])}',flush=True)
                        g = grid(bounds,res,self.settings['padding'])
                        yield layer_case(county,level,[(r,gm[r['spatial_node_id']]) for r in levels[level]],g,res,self.settings['target_crs'])
                    except (TigerGeometryError, GEOSException) as e:
                        self.adapter_rejections.append(dict(case_id=f'tiger:2026:{county}:r{res}:{level}',
                            composite_id=f'tiger:2026:{county}:r{res}',level=level,source_county_geoid=county,
                            resolution=res,source_feature_count=len(levels[level]),reason=str(e)))

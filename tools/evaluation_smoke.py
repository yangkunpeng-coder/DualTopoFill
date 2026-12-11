import argparse,json,csv,hashlib,pathlib,sys,os,subprocess
from contextlib import ExitStack
from unittest.mock import Mock
from shapely.geometry import box, Polygon, MultiPolygon
import geopandas as gpd
ROOT=pathlib.Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser(description='Generate a synthetic TIGER/COCO fixture and optionally test the unified evaluation.')
parser.add_argument('--out',type=pathlib.Path,required=True)
parser.add_argument('--performance-profile',choices=['msvc','clang_cl','clang','gcc'],default='msvc' if os.name=='nt' else 'gcc')
parser.add_argument('--run',action='store_true')
a=parser.parse_args();root=a.out.resolve();root.mkdir(parents=True,exist_ok=False)
raw=root/'raw';raw.mkdir(exist_ok=True)
prep=root/'prepared';prep.mkdir(exist_ok=True)
files=['tl_2026_us_county.zip','tl_2026_06_tract.zip','tl_2026_06_bg.zip','tl_2026_06_tabblock20.zip']
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def csvwrite(p,rows):
 with p.open('w',newline='',encoding='utf-8-sig') as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
for f in files:(raw/f).write_bytes(('fixture '+f).encode())
rows=[];nodes=[];geoms=[];edges=[]
def node(level,geoid,parent_level,parent_geoid,geom,sid=None,reject=False):
 sid=sid or f'{level}:{geoid}';parent_sid=f'{parent_level}:{parent_geoid}' if parent_geoid else ''
 row=dict(level=level,geoid=geoid,parent_level=parent_level,parent_geoid=parent_geoid,spatial_node_id=sid,dataset_status='REJECTED' if reject else 'ACCEPTED',reject_reason='not_covered' if reject else '',parent_spatial_node_id=parent_sid)
 rows.append(row)
 if not reject and sid==f'{level}:{geoid}':
  nodes.append(dict(spatial_node_id=sid,root_spatial_node_id='county:'+geoid[:5],representative_level=level,representative_geoid=geoid,parent_spatial_node_id=parent_sid))
  geoms.append(geom)
  if parent_sid:edges.append(dict(parent_spatial_node_id=parent_sid,child_spatial_node_id=sid))
node('county','06001','','',box(0,0,10,10));node('tract','06001000001','county','06001',box(0,0,5,10));node('tract','06001000002','county','06001',box(5,0,10,10));
node('bg','060010000011','tract','06001000001',None,sid='tract:06001000001');node('bg','060010000021','tract','06001000002',box(5,0,10,8));
node('block','060010000011001','bg','060010000011',box(0,0,3,3));node('block','060010000021001','bg','060010000021',box(5,0,8,4));node('block','060010000021002','bg','060010000021',None,reject=True)
# Second county: genuine holes, islands and a multipart feature.
node('county','06003','','',box(20,0,30,10));node('tract','06003000001','county','06003',Polygon(box(20,0,30,10).exterior.coords,[box(23,3,27,7).exterior.coords]));node('tract','06003000002','county','06003',box(24,4,26,6));node('bg','060030000011','tract','06003000001',MultiPolygon([box(20,0,22,2),box(28,8,30,10)]));node('bg','060030000021','tract','06003000002',None,sid='tract:06003000002');node('block','060030000011001','bg','060030000011',box(20,0,21,1));node('block','060030000021001','bg','060030000021',box(24,4,25,5))
csvwrite(prep/'identity_mapping.csv',rows);csvwrite(prep/'canonical_spatial_nodes.csv',nodes);csvwrite(prep/'forest_edges.csv',edges);csvwrite(prep/'source_manifest_verified.csv',[dict(file=f,sha256=sha(raw/f),matches_B5_2_audit=True) for f in files]);
gpkg=prep/'TIGER.gpkg';gpkg.unlink(missing_ok=True);gpd.GeoDataFrame(nodes,geometry=geoms,crs='EPSG:4269').to_file(gpkg,layer='spatial_nodes',driver='GPKG',engine='pyogrio')
(prep/'forest_validation.json').write_text(json.dumps({'forest_valid':True}));(prep/'performance_dataset_manifest.json').write_text(json.dumps(dict(source_hashes_verified=True,counts=dict(forest_valid=True,canonical_spatial_nodes=len(nodes),source_identity_records=len(rows),accepted_original_units=len(rows)-1,rejected_original_units=1),geopackage=dict(file=gpkg.name,layer='spatial_nodes',crs='EPSG:4269',sha256=sha(gpkg)))))
(prep/'SHA256SUMS.txt').write_text('\n'.join(sha(p)+'  '+p.name for p in prep.iterdir() if p.name!='SHA256SUMS.txt')+'\n')
poly=root/'poly'
tasks=['inria/building','deventer/road','deventer/vegetation','deventer/unvegetated']
registry={}
for task in tasks:
 path=poly/task;path.mkdir(parents=True,exist_ok=True)
 # aligned but disjoint categories, one invalid self-intersection, one empty
 off={'inria/building':0,'deventer/road':0,'deventer/vegetation':3,'deventer/unvegetated':6}[task]
 obj={'images':[dict(id=i,file_name=f'{i}.png',width=12,height=12) for i in [1,2,3]],'categories':[dict(id=1,name=task)],'annotations':[dict(id=1,image_id=1,category_id=1,segmentation=[[off,0,off+2,0,off+2,2,off,2,off,0]]),dict(id=2,image_id=2,category_id=1,segmentation=[[off,0,off+2,2,off,2,off+2,0,off,0]])]}
 annotation=path/'val.json'
 annotation.write_text(json.dumps(obj),encoding='utf-8')
 registry[task]={'splits':{'val':{'annotations_sha256':sha(annotation)}}}
(poly/'tasks.json').write_text(json.dumps(dict(tasks=registry)),encoding='utf-8')
s=(ROOT/'config/benchmark.example.toml').read_text(encoding='utf-8');s=s.replace('build = "build"',f'build = "{(root/"build").as_posix()}"').replace('results = "results"',f'results = "{(root/"results").as_posix()}"').replace('performance_profiles = ["msvc"]',f'performance_profiles = ["{a.performance_profile}"]')
s=s.replace('repeats = 30','repeats = 2').replace('reference_samples = 5','reference_samples = 2').replace('[datasets.synthetic]\nenabled = true','[datasets.synthetic]\nenabled = false').replace('E:/dataset/PolyTopoBench',poly.as_posix()).replace('enabled = false  # Enable after filling an explicit completed TIGER prepared directory.','enabled = true').replace('root = "E:/dataset"',f'root = "{raw.as_posix()}"').replace('prepared_dir = ""',f'prepared_dir = "{prep.as_posix()}"').replace('resolutions = [512, 1024, 2048, 4096]','resolutions = [16,32]')
s=s.replace('[datasets.tiger]', '[datasets.polytopobench.expected_cases]\n' +
            ''.join(f'"{task}" = 3\n' for task in tasks) + '\n[datasets.tiger]')
(root/'config.toml').write_text(s,encoding='utf-8')
print('Fixture:',len(rows),len(nodes),root)


def verify_shared_timed_calls(build):
    sys.path.insert(0, str(ROOT))
    from compare.complexity import diagnostic_cases
    from tools.evaluation_native import ALGORITHMS, NativeEvaluation

    with ExitStack() as stack:
        if os.name == 'nt':
            stack.enter_context(os.add_dll_directory(str(pathlib.Path(build['compiler']['path']).parent)))
        native = NativeEvaluation(pathlib.Path(build['directory']))
        native.validate = Mock(wraps=native.validate)
        for library in native.libraries.values():
            library.timed_scan = Mock(wraps=library.timed_scan)
            library.scan = Mock(wraps=library.scan)
            library.rasterize = Mock(side_effect=AssertionError('Legacy raster API entered in performance mode'))
        case, reference = next(diagnostic_cases([12]))
        settings = dict(mode='performance', warmup=2, repeats=2, order_seed=42)
        _, records, digest, _, counts = native.evaluate(case, settings, reference, timing=True)
        assert native.validate.call_count == 1 and digest == reference['mask_sha256']
        contexts, workspaces = set(), set()
        for name in ALGORITHMS:
            library = native.libraries[name]
            assert library.timed_scan.call_count == library.scan.call_count == 2
            assert [r['iteration'] for r in records[name]] == [1, 2]
            assert not library.rasterize.called
            for call in library.timed_scan.call_args_list + library.scan.call_args_list:
                contexts.add(call.args[0].value)
                workspaces.add(call.args[2])
            assert counts[name]['pixel_writes'] == reference[
                'spf_pixel_writes' if name == ALGORITHMS[0] else 'dtf_pixel_writes']
        assert len(contexts) == 1 and len(workspaces) == 2
    print('Native timed calls: PASS (one context, two independent workspaces, two measured pairs)', flush=True)


if a.run:
 entry=[sys.executable,str(ROOT/'run.py')]
 for mode in ('correctness','diagnostic','performance','application'):
  subprocess.run([*entry,'--config',str(root/'config.toml'),'--mode',mode,
                  '--workers','2','--warmup','0','--application-repeats','2'],cwd=ROOT,check=True)
  output=max((root/'results').glob('evaluation_*'))
  manifest=json.loads((output/'audit/manifest.json').read_text(encoding='utf-8'))
  assert manifest['schema_version']==2 and manifest['status']=='PASS' and manifest['protocol']['mode']==mode
  profile=manifest['progress'][a.performance_profile]
  assert profile['datasets']['polytopobench']['accepted']==8
  assert profile['datasets']['polytopobench']['rejected']==4
  assert profile['datasets']['tiger']['accepted']==16
  assert len(profile['composite'])==4 and all(x['status']=='PASS' for x in profile['composite'])
  assert profile['datasets']['tiger']['timed_cases']==(16 if mode=='performance' else 0)
  names=('SequentialPolygonFill','DualTopoFill')
  expected={'report.md','comparison.csv','audit/manifest.json','audit/rejected.csv','audit/execution.log',
            'audit/scan_counters.csv'}
  if mode=='application':
   expected.update(('application/samples.csv','application/comparison.csv'))
  expected.update(f'{name}/{dataset}.csv' for name in names for dataset in ('synthetic','polytopobench','tiger'))
  assert {path.relative_to(output).as_posix() for path in output.rglob('*') if path.is_file()}==expected
  for name in names:
   with (output/name/'tiger.csv').open(encoding='utf-8',newline='') as f:
    raw=list(csv.DictReader(f))
   assert len(raw)==(32 if mode=='performance' else 16)
   assert all(bool(row['raster_ns'])==(mode=='performance') and row['algorithm']==name for row in raw)
   assert all(bool(row['public_call_ns'])==(mode=='diagnostic') for row in raw)
  if mode=='performance':
   verify_shared_timed_calls(manifest['builds'][a.performance_profile])
  if mode=='application':
   with (output/'application/samples.csv').open(encoding='utf-8',newline='') as f:
    samples=list(csv.DictReader(f))
   assert all(r['dataset'] in ('polytopobench','tiger') for r in samples)
   assert len([r for r in samples if r['component']=='county_input' and r['load_ns']])==8
   assert len([r for r in samples if r['component']=='Composite' and r['composite_ns']])==16
   assert profile['datasets']['polytopobench']['application_trials']==8
   assert profile['datasets']['tiger']['application_trials']==8
 subprocess.run([*entry,'--regenerate-report',str(output)],cwd=ROOT,check=True)
 regenerated=max((root/'results').glob('evaluation_*'))
 assert regenerated!=output
 for name in ('report.md','comparison.csv','application/comparison.csv'):
  assert sha(regenerated/name)==sha(output/name)
 print('Evaluation fixture: PASS (4 modes, paired scans, application phases, and report regeneration)',flush=True)

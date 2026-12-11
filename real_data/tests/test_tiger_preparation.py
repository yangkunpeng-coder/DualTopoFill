import csv
import json
import tempfile
import unittest
from pathlib import Path

from tools.prepare_tiger import migrate, FILES, sha256_file
from real_data.adapters.tiger import verify_prepared


class TigerPreparationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root/'old'
        self.source.mkdir()
        self.raw = self.root/'raw'
        self.raw.mkdir()
        self.dest = self.root/'TIGER_prepared'/'run_fixture'
        self.gpkg = 'DTF_B5_3_performance_dataset.gpkg'
        # Bytes-only fixture exercises naming and checksum logic, not geometry.
        (self.source/self.gpkg).write_bytes(b'fixture geometry bytes')
        for filename in ('identity_mapping.csv','canonical_spatial_nodes.csv','forest_edges.csv','forest_validation.json','B5_3_report.md','run.log'):
            (self.source/filename).write_text('fixture '+filename, encoding='utf-8')
        with (self.source/'source_manifest_verified.csv').open('w',newline='',encoding='utf-8') as f:
            w=csv.DictWriter(f,fieldnames=['file','sha256','matches_B5_2_audit']);w.writeheader()
            for name in FILES.values():
                (self.raw/name).write_bytes(name.encode())
                w.writerow(dict(file=name,sha256=sha256_file(self.raw/name),matches_B5_2_audit=True))
        (self.source/'performance_dataset_manifest.json').write_text(json.dumps(dict(source_hashes_verified=True,counts=dict(forest_valid=True),geopackage=dict(file=self.gpkg,layer='spatial_nodes',sha256=sha256_file(self.source/self.gpkg)))),encoding='utf-8')
        (self.source/'SHA256SUMS.txt').write_text(''.join(f'{sha256_file(p)}  {p.name}\n' for p in sorted(self.source.iterdir())),encoding='utf-8')

    def test_copy_and_reuse(self):
        before={p.name:sha256_file(p) for p in self.source.iterdir()}
        migrate(self.source,self.dest,self.raw)
        m,h,_=verify_prepared(self.dest,self.raw,list(FILES.values()))
        self.assertEqual(m['dataset_name'],'TIGER')
        self.assertEqual(h['TIGER.gpkg'],before[self.gpkg])
        self.assertEqual(m['naming_migration']['source_manifest_sha256'],before['performance_dataset_manifest.json'])
        self.assertEqual(before,{p.name:sha256_file(p) for p in self.source.iterdir()})
        self.assertFalse((self.dest/self.gpkg).exists())
        self.assertTrue((self.dest/'TIGER_preparation_report.md').is_file())
        migrate(self.source,self.dest,self.raw)

    def test_tampered_history_rejected(self):
        (self.source/'run.log').write_text('tampered')
        with self.assertRaises(ValueError):migrate(self.source,self.dest,self.raw)
        self.assertFalse(self.dest.exists())

    def test_tampered_target_rejected(self):
        migrate(self.source,self.dest,self.raw)
        (self.dest/'TIGER.gpkg').write_bytes(b'tampered')
        with self.assertRaises(ValueError):migrate(self.source,self.dest,self.raw)

    def test_no_overwrite_or_nested_destination(self):
        self.dest.mkdir(parents=True)
        sentinel=self.dest/'sentinel';sentinel.write_text('keep')
        with self.assertRaises(FileNotFoundError):migrate(self.source,self.dest,self.raw)
        self.assertEqual(sentinel.read_text(),'keep')
        with self.assertRaises(ValueError):migrate(self.source,self.source/'nested',self.raw)

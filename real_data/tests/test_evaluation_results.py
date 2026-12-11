import csv
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.evaluation_native import ALGORITHMS, measure
from tools.evaluation_native import SCAN_COUNTERS
from tools.evaluation_report import (Journal, aggregate, artifact_hashes, create_output, regenerate,
                                     read_rows, render_report, write_manifest)
from tools import evaluation_report_v1 as legacy


class EvaluationResultsTests(unittest.TestCase):
    def test_clock_brackets_one_native_call(self):
        events = []

        def clock():
            events.append('clock')
            return 100 if len(events) == 1 else 150

        def call(*args):
            events.append(args)
            return 0

        with patch('tools.evaluation_native.time.perf_counter_ns', side_effect=clock):
            self.assertEqual(measure(call, (1, 2)), (0, 50))
        self.assertEqual(events, ['clock', (1, 2), 'clock'])

    def journal_fixture(self, directory, omit_pair=False):
        output = create_output(directory)
        rows = [
            dict(algorithm=algorithm, task='fixture', case_id='fixture-1', iteration=index,
                 pair_order=position, full_call_ns=time, workspace_bytes=workspace, correctness='PASS',
                 verification='cross_validation', input_sha256='1' * 64, raster_sha256='2' * 64)
            for algorithm, workspace, times, position in zip(ALGORITHMS, (24, 36), ((10, 14), (4, 8)), (1, 2))
            for index, time in enumerate(times, 1)
            if not (omit_pair and index == 2 and position == 2)
        ]
        with ExitStack() as stack:
            legacy.Journal(output, stack).result('synthetic', 'msvc', dict(rows=rows, rejected=[]))
        return output, dict(schema_version=1, status='PASS',
                            protocol=dict(mode='performance', repeats=2, warmup=0, workers=1))

    def test_incomplete_pair_fails_aggregation(self):
        with tempfile.TemporaryDirectory() as directory:
            output, manifest = self.journal_fixture(directory, omit_pair=True)
            with self.assertRaisesRegex(ValueError, 'Incomplete raw measurement pairs'):
                legacy.aggregate(output, manifest)

    def test_report_rebuild_and_raw_tamper_detection(self):
        with tempfile.TemporaryDirectory() as directory:
            output, manifest = self.journal_fixture(directory)
            legacy.render_report(output, manifest)
            manifest['artifacts_sha256'] = legacy.artifact_hashes(output)
            write_manifest(output, manifest)
            with (output / 'comparison.csv').open(encoding='utf-8', newline='') as stream:
                result = next(csv.DictReader(stream))
            self.assertEqual(float(result['speedup']), 2.0)
            self.assertEqual(float(result['workspace_overhead_ratio']), 1.5)
            self.assertEqual(float(result['SequentialPolygonFill_full_call_mean_ns']), 12.0)
            self.assertAlmostEqual(float(result['DualTopoFill_full_call_sample_standard_deviation_ns']),
                                   2.828427, places=6)
            regenerated = regenerate(output)
            self.assertNotEqual(output, regenerated)
            self.assertEqual((output / 'report.md').read_bytes(), (regenerated / 'report.md').read_bytes())
            self.assertEqual((output / 'comparison.csv').read_bytes(),
                             (regenerated / 'comparison.csv').read_bytes())
            raw = Path(directory) / output.name / ALGORITHMS[0] / 'synthetic.csv'
            with raw.open('a', encoding='utf-8') as stream:
                stream.write('\n')
            with self.assertRaisesRegex(ValueError, 'Raw evidence hash differs'):
                regenerate(output)

    def scan_fixture(self, directory, omit_pair=False):
        output = create_output(directory)
        rows, counts = [], []
        hashes = dict(input_sha256='a' * 64, raster_sha256='b' * 64)
        for index, (baseline, dual) in enumerate(((20, 5), (100, 200), (10, 10), (0, 9))):
            case = f'case-{index}'
            dimensions = dict(polygon_count=0 if not index else 1, vertex_count=4 if index else 0,
                              width=4, height=5, pixel_count=20)
            for pos, name in enumerate(ALGORITHMS, 1):
                t = baseline if pos == 1 else dual
                for repeat, ticks in enumerate((t, t), 1):
                    if omit_pair and index == 3 and pos == 2 and repeat == 2:
                        continue
                    rows.append(dict(algorithm=name, task='fixture', case_id=case, **dimensions,
                                     iteration=repeat, pair_order=pos, raster_ns=ticks, raster_ticks=ticks,
                                     clock_frequency_hz=1000000000, scan_workspace_bytes=pos * 16,
                                     scan_workspace_alignment=8, validation_retained_bytes=64,
                                     validation_workspace_bytes=128, public_workspace_bytes=256,
                                     correctness='PASS', verification='cross_validation', **hashes))
                values = dict.fromkeys(SCAN_COUNTERS, 0)
                values.update(pixel_writes=30 if pos == 1 else 20, clear_writes=20 if pos == 1 else 0)
                counts.append(dict(algorithm=name, task='fixture', case_id=case, **hashes, **values))
        with ExitStack() as stack:
            Journal(output, stack).result('synthetic', 'msvc', dict(rows=rows, counts=counts, rejected=[]))
        return output, dict(schema_version=2, status='PASS', errors=[], protocol=dict(mode='performance',
            repeats=2, warmup_by_dataset=dict.fromkeys(('polytopobench', 'tiger', 'synthetic'), 0),
            order_seed=42, workers=1), progress=dict(msvc=dict(scan_clock_frequency_hz=1000000000,
            datasets=dict(synthetic=dict(status='PASS')))))

    def test_scan_statistics_are_per_case(self):
        with tempfile.TemporaryDirectory() as directory:
            output, manifest = self.scan_fixture(directory)
            rows = aggregate(output, manifest)
            dataset = next(row for row in rows if row['scope'] == 'dataset')
            self.assertAlmostEqual(dataset['speedup_geomean'], 2 ** (1 / 3))
            self.assertEqual(dataset['speedup_median'], 1)
            self.assertEqual([dataset[key] for key in ('SequentialPolygonFill_wins', 'ties', 'SequentialPolygonFill_losses')],
                             [1, 1, 1])
            self.assertEqual(dataset['timed_cases'], 4)
            self.assertEqual(dataset['unresolved_speedup_cases'], 1)
            self.assertEqual(dataset['validation_retained_mean_bytes'], 64)
            self.assertEqual(dataset['DualTopoFill_scan_workspace_maximum_bytes'], 32)
            self.assertEqual(dataset['SequentialPolygonFill_logical_pixel_writes'], 120)
            self.assertEqual(sorted(row['input_stratum'] for row in rows if row['scope'] == 'task_stratum'),
                             ['empty', 'nonempty'])

    def test_scan_incomplete_pair_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            output, manifest = self.scan_fixture(directory, omit_pair=True)
            with self.assertRaisesRegex(ValueError, 'Unpaired raw scan rows'):
                aggregate(output, manifest)

    def test_schema_two_regeneration_preserves_scan_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            output, manifest = self.scan_fixture(directory)
            render_report(output, manifest)
            manifest['artifacts_sha256'] = artifact_hashes(output)
            write_manifest(output, manifest)
            regenerated = regenerate(output)
            regenerated_manifest = json.loads((regenerated / 'audit/manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(regenerated_manifest['artifacts_sha256'], manifest['artifacts_sha256'])
            rows = list(read_rows(regenerated / 'comparison.csv'))
            self.assertIn('SequentialPolygonFill_raster_median_ns', rows[0])
            self.assertNotIn('SequentialPolygonFill_full_call_median_ns', rows[0])

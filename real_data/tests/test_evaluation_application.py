from contextlib import ExitStack
import tempfile
import unittest
from unittest.mock import patch

from real_data.adapters.tiger import LEVELS
from tools.evaluation_application import Trial
from tools.evaluation_application_report import application_summary
from tools.evaluation_native import ALGORITHMS
from tools.evaluation_report import Journal, create_output


class ApplicationResultsTests(unittest.TestCase):
    def test_phase_clock_brackets_operation(self):
        trial = Trial('test', 1, 2)
        with patch('tools.evaluation_application.time.perf_counter_ns', side_effect=[12, 69]):
            self.assertEqual(trial.measure('task', 'load_ns', int, '42'), 42)
        trial.record('task', 'a' * 64, 'b' * 64, 1, 0)
        self.assertEqual(list(trial.rows())[0]['load_ns'], 57)

    def tiger_fixture(self, directory, omit_phase=False):
        output = create_output(directory)
        rows = []
        for repeat in (1, 2):
            trial = Trial('06003/r32', repeat, 42, 32)
            trial.record('county_input', 'a' * 64, None, 0, 0, width=32, height=16)
            trial.add('county_input', 'load_ns', 1000)
            trial.add('county_input', 'mapping_ns', 100)
            for level in LEVELS:
                trial.record(level, 'a' * 64, 'b' * 64, 1, 0, width=32, height=16)
                for phase, ns in (('adapter_ns', 50), ('mapping_ns', 60),
                                  ('validation_ns', 400), ('workspace_ns', 40)):
                    trial.add(level, phase, ns)
                for algorithm, duration in zip(ALGORITHMS, (10, 5)):
                    trial.add(level, 'workspace_ns', 50, algorithm)
                    trial.add(level, 'raster_ns', duration, algorithm)
                    if not (omit_phase and level == 'block' and algorithm == ALGORITHMS[1]):
                        trial.add(level, 'output_ns', 30, algorithm)
            trial.record('Composite', 'b' * 64, 'c' * 64, 1, 0, width=32, height=16)
            for name in ALGORITHMS:
                trial.add('Composite', 'composite_ns', 700, name)
            rows.extend(trial.rows())
        with ExitStack() as stack:
            Journal(output, stack, application=True).result('tiger', 'msvc',
                dict(application=rows, rows=[], rejected=[]))
        manifest = dict(status='PASS', protocol=dict(mode='application', application_repeats=2),
                        progress=dict(msvc=dict(datasets=dict(tiger={}))),
                        datasets=dict(tiger=dict(planned_jobs=1)),
                        config=dict(effective=dict(datasets=dict(tiger=dict(composite=True)))))
        return output, manifest

    def test_tiger_totals_charge_common_input_and_composite_once(self):
        with tempfile.TemporaryDirectory() as directory:
            output, manifest = self.tiger_fixture(directory)
            rows = application_summary(output, manifest)
            trial = next(row for row in rows if row['scope'] == 'unit')
            self.assertEqual(trial['Shared_load_median_ns'], 1000)
            self.assertEqual(trial['Shared_validation_median_ns'], 1600)
            baseline = 1000 + 100 + 4 * (50 + 60 + 400 + 40 + 50 + 10 + 30) + 700
            dual = baseline - 4 * (10 - 5)
            self.assertEqual(trial['SequentialPolygonFill_total_median_ns'], baseline)
            self.assertEqual(trial['DualTopoFill_total_median_ns'], dual)
            self.assertEqual(trial['speedup_median'], baseline / dual)
            self.assertEqual(trial['accepted_cases'], 4)

    def test_tiger_missing_application_phase_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            output, manifest = self.tiger_fixture(directory, omit_phase=True)
            with self.assertRaisesRegex(ValueError, 'Missing or invalid application phases'):
                application_summary(output, manifest)

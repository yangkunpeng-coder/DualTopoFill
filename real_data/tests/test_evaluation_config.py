import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.config_loader import load_config, ROOT
from tools.evaluation import configuration, parse
from tools.toolchain_discovery import discover


class EvaluationConfigTests(unittest.TestCase):
    def make_config(self, folder, replace=None):
        source=(ROOT/'config/benchmark.example.toml').read_text(encoding='utf-8')
        if replace:
            source=source.replace(*replace)
        p=Path(folder)/'config.toml';p.write_text(source,encoding='utf-8');return p

    def test_relative_paths_use_project_root(self):
        with tempfile.TemporaryDirectory() as d:
            c=load_config(self.make_config(d))
            self.assertEqual(Path(c['paths']['build']),ROOT/'build')
            self.assertEqual(Path(c['datasets']['synthetic']['root']),ROOT/'datasets/synthetic')

    def test_invalid_repeats(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):load_config(self.make_config(d,('repeats = 30','repeats = 0')))

    def test_new_and_legacy_config_warmups(self):
        with tempfile.TemporaryDirectory() as d:
            c = load_config(self.make_config(d, ('synthetic_warmup = 3', '')))
            self.assertEqual(c['benchmark']['warmup'], 2)
            self.assertEqual(c['benchmark']['synthetic_warmup'], 3)
            self.assertEqual(c['application']['repeats'], 1)

    def test_cli_global_warmup_and_independent_application_repeats(self):
        with patch('sys.argv', ['run.py', '--config', str(ROOT / 'config/benchmark.example.toml'),
                               '--mode', 'application', '--application-repeats', '2', '--warmup', '0']):
            parser, args = parse()
            config, _, datasets = configuration(parser, args)
        self.assertEqual(datasets, ['polytopobench'])
        self.assertEqual(config['benchmark']['synthetic_warmup'], 0)
        self.assertEqual(config['benchmark']['repeats'], 30)
        self.assertEqual(config['application']['repeats'], 2)

    def test_invalid_performance_profile(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):load_config(self.make_config(d,('performance_profiles = ["msvc"]','performance_profiles = ["bogus"]')))

    def test_manual_missing_path_does_not_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            c=load_config(self.make_config(d))
            for name,settings in c['toolchains'].items():settings['enabled']=name=='gcc'
            c['toolchains']['gcc']['path']=str(Path(d)/'no_such_compiler')
            with patch('tools.toolchain_discovery.vs_instances',return_value=[]):
                report,envs=discover(c)
            self.assertEqual(report['profiles']['gcc']['status'],'INVALID_MANUAL')
            self.assertNotIn('gcc',envs)

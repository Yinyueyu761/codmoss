"""Build the API graphs with test doubles; never start ComfyUI or run inference."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault('CODMOSS_COMFYUI_ROOT', str(ROOT / 'not-a-real-install'))
sys.path.insert(0, str(ROOT / 'skill-v2'))
# The bridge entry point treats '--help' as a request to render the help card.
with patch.object(sys, 'argv', [str(ROOT / 'skill-v2/moss.py'), 'status']):
    import moss


class Workflows(unittest.TestCase):
    def test_ui_json_is_editor_format(self):
        folder = ROOT / 'workflows/comfyui'
        self.assertEqual(len(list(folder.glob('*.json'))), 4)
        for path in folder.glob('*.json'):
            with self.subTest(path=path.name):
                data = json.loads(path.read_text(encoding='utf-8-sig'))
                self.assertIsInstance(data['nodes'], list)
                self.assertTrue(data['links'])

    def test_graph_modes_and_isolation(self):
        templates = {p: p.read_bytes() for p in (ROOT / 'workflows').glob('*api.json')}
        for steps, ref, pose, kind in [(8, False, False, 'text8'), (8, True, False, 'snapref'),
                                       (8, True, True, 'pose'), (28, True, False, 'snapref28'),
                                       (28, True, True, 'pose28')]:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir=ROOT) as tmp:
                job = Path(tmp)
                args = argparse.Namespace(steps=steps, pose='pose.png' if pose else None,
                                          ref=['person.png'] if ref else [], prompt='Test only',
                                          width=768, height=768, seed=123)
                with patch.object(moss, 'prepare'), patch.object(moss, 'guard'), patch.object(moss, 'say'), \
                     patch.object(moss, 'posepath', return_value=job / 'pose.png'), \
                     patch.object(moss.subprocess, 'run') as depth, \
                     patch.object(moss.b, 'upload', return_value='uploaded.png'), \
                     patch.object(moss.b, 'request', return_value={}) as api, patch.object(moss.b, 'validate'):
                    depth.return_value.returncode = 0
                    workflow, out, mode, seed = moss.graph(args, job, None)
                self.assertEqual((mode, seed), (kind, 123))
                api.assert_called_once_with('GET', '/object_info', timeout=60)
                self.assertEqual(depth.call_count, int(pose))
                sampler = workflow['8' if ref else '19']['inputs']
                self.assertEqual(sampler['steps'], steps)
                self.assertEqual(sampler['cfg'], 1 if steps == 8 else 4)
                self.assertEqual(sampler['seed'], 123)
                self.assertEqual(workflow['10' if ref else '23']['inputs']['filename_prefix'].split('/')[-1], kind)
                if steps == 28:
                    self.assertNotIn('61', workflow)
                    self.assertEqual(workflow['7']['inputs']['model'], ['11', 0])
                if pose:
                    self.assertEqual(workflow['83']['inputs']['end_percent'], 0.50)
                    self.assertEqual(workflow['11']['inputs']['model'], ['82', 0])
                    self.assertEqual(workflow['82']['inputs']['model'], ['61' if steps == 8 else '1', 0])
                else:
                    self.assertNotIn('82', workflow)
                    self.assertFalse(any(n['class_type'] == 'MOSSImageControl' for n in workflow.values()))
        self.assertEqual(templates, {p: p.read_bytes() for p in templates})

    def test_launch_targets_only_isolated_runtime(self):
        args = moss.b.launch_command()
        flags = dict(zip(args[4:], args[5:]))
        self.assertEqual((flags['--listen'], flags['--port']), ('127.0.0.1', '8189'))
        for flag in ('--base-directory', '--input-directory', '--output-directory', '--temp-directory', '--user-directory'):
            self.assertTrue(Path(flags[flag]).is_relative_to(ROOT / 'runtime'))
        self.assertIn('--disable-all-custom-nodes', args)
        self.assertEqual(flags['--whitelist-custom-nodes'], 'ComfyUI-SnapRef-Moss')


if __name__ == '__main__':
    unittest.main(verbosity=2)

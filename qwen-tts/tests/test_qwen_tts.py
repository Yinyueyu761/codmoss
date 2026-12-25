"""No inference, no media downloads, no generated audio artifacts."""
import tempfile
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import run_qwen_tts as cli


class PlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        cls.addClassCleanup(fixture.cleanup)
        cls.install = Path(fixture.name)
        patcher = patch.object(cli, 'INSTALL', cls.install)
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        for mode, (_, name, expected) in cli.KINDS.items():
            model = cls.install / 'models' / name
            (model / 'speech_tokenizer').mkdir(parents=True, exist_ok=True)
            cli.write_json(model / 'config.json', {'tts_model_type': expected,
                           'tts_model_size': '1b7' if mode == 'design' else '0b6',
                           'talker_config': {'spk_id': {'vivian': 0}, 'codec_language_id': {'chinese': 1}}})
            for name in ('model.safetensors', 'speech_tokenizer/model.safetensors',
                         'speech_tokenizer/config.json', 'vocab.json', 'merges.txt'):
                (model / name).write_bytes(b'fixture, not model weights')
        (cls.install / 'voices').mkdir()
        (cls.install / 'voices' / 'fixture.pt').touch()
        cls.info = cli.metadata()

    def plan(self, **req):
        return cli.plan(req, self.info)

    def test_exact_text_and_separate_instructions(self):
        text = ' 第一段。\r\n末句！ '
        p = self.plan(mode='design', text=text, voice_description='低沉', segments=[
            {'text': ' 第一段。\r\n', 'tone': '沉稳', 'pause_after_ms': 260},
            {'text': '末句！ ', 'pace': '稍慢', 'emphasis': '最后一句加重'},
        ])
        self.assertEqual(''.join(x['args']['text'] for x in p['segments']), text)
        self.assertEqual(p['segments'][0]['pause_after_ms'], 260)
        self.assertIn('重音：最后一句加重', p['segments'][1]['args']['instruct'])
        self.assertNotIn('重音', p['segments'][0]['args']['instruct'])

    def test_changed_text_rejected(self):
        for changed in ['甲。乙！', '甲。\n乙！ ', '甲。\n乙!']:
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, '不完全一致'):
                self.plan(mode='design', text='甲。\n乙！', voice_description='沉稳', segments=[{'text': changed}])

    def test_preview_not_silent_rewrite(self):
        with self.assertRaisesRegex(ValueError, '需要原文'):
            self.plan(mode='design', voice_description='清晰')
        p = self.plan(mode='design', voice_description='低沉', preview=True)
        self.assertEqual(p['segments'][0]['args']['text'], cli.PREVIEW)
        with self.assertRaisesRegex(ValueError, '未提供正文'):
            self.plan(mode='design', voice_description='低沉', preview=True, text='我的原文')

    def test_preset_does_not_send_performance(self):
        p = self.plan(mode='preset', speaker='Vivian', text='原文。', performance_request='稍慢',
                      segments=[{'text': '原文。', 'tone': '沉稳', 'pause_after_ms': 120}])
        self.assertEqual(p['segments'][0]['args'], {'text': '原文。', 'language': 'auto', 'speaker': 'vivian'})
        self.assertTrue(p['unsupported'])

    def test_clone_validation_and_modes(self):
        url = 'https://example.com/voice.wav'
        with self.assertRaisesRegex(ValueError, '纯语音链接'):
            self.plan(mode='clone', reference_audio=url)
        with patch.object(cli, 'fetch_reference', side_effect=AssertionError('dry run downloaded a link')):
            p = self.plan(mode='clone', reference_audio=url, reference_is_spoken_audio=True)
            q = self.plan(mode='clone', reference_audio=url, reference_is_spoken_audio=True,
                          reference_transcript='旧内容', text='新内容')
        self.assertTrue(p['x_vector_only_mode'])
        self.assertEqual(p['segments'], [])
        self.assertFalse(q['x_vector_only_mode'])
        self.assertEqual(q['reference_transcript'], '旧内容')
        self.assertEqual(q['segments'][0]['args'], {'text': '新内容', 'language': 'auto'})

    def test_clone_say_uses_existing_explicit_voice_without_deserializing(self):
        voice = next((cli.INSTALL / 'voices').glob('*.pt'))
        p = self.plan(mode='clone-say', voice=voice.stem, text='台词。')
        self.assertEqual(Path(p['voice']), voice.resolve())
        self.assertNotIn('instruct', p['segments'][0]['args'])

    def test_mode_conflicts_and_pause_guard(self):
        for req in [dict(mode='preset', speaker='vivian', voice_description='不传', text='字'),
                    dict(mode='design', voice_description='沉稳', text='字', segments=[{'text':'字','pause_after_ms':-1}]),
                    dict(mode='design', voice_description='沉稳', text='字', segments=[{'text':'字','pause_after_ms':True}])]:
            with self.subTest(req=req), self.assertRaises(ValueError):
                self.plan(**req)

    def test_sdk_dispatch_exact_kwargs_without_audio(self):
        m = Mock()
        base = {'text': '保持我。', 'language': 'auto'}
        style = dict(base, instruct='风格')
        preset = dict(base, speaker='vivian')
        item = object()
        cli.generate(m, 'design', style)
        cli.generate(m, 'preset', preset)
        cli.generate(m, 'clone-say', base, item)
        m.generate_voice_design.assert_called_once_with(**style)
        m.generate_custom_voice.assert_called_once_with(**preset)
        m.generate_voice_clone.assert_called_once_with(**base, voice_clone_prompt=item)

    def test_url_refuses_non_public_ip_without_connecting(self):
        addr = [(2, 1, 6, '', ('127.0.0.1', 443))]
        with patch.object(cli.socket, 'getaddrinfo', return_value=addr), patch.object(cli.http.client, 'HTTPSConnection') as conn:
            with self.assertRaisesRegex(ValueError, '公开语音'):
                cli.fetch_reference('https://example.com/voice.wav', Path('unused'))
            conn.assert_not_called()


if __name__ == '__main__':
    run = unittest.main(verbosity=2, exit=False)
    if 'torch' in sys.modules or 'qwen_tts' in sys.modules:
        raise RuntimeError('Unexpected model import in tests')
    sys.exit(not run.result.wasSuccessful())

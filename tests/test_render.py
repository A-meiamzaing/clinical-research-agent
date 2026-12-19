"""渲染回退只模拟程序返回，不启动Word或LibreOffice。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch
import subprocess

from agent.visualization.render import _export_pdf


class RenderTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'source.docx'
        self.source.write_bytes(b'SYNTHETIC')
        self.pdf = self.root / 'document.pdf'

    def test_word_success_is_bounded(self):
        def word(*args, **kwargs):
            self.assertEqual(kwargs['timeout'], 120)
            self.pdf.write_bytes(b'SYNTHETIC PDF')
            return SimpleNamespace(returncode=0)
        with patch('agent.visualization.render.subprocess.run', side_effect=word), patch('agent.visualization.render.shutil.which') as which:
            self.assertEqual(_export_pdf(self.source, self.pdf), 'Word')
            which.assert_not_called()

    def test_word_timeout_falls_back_to_installed_libreoffice(self):
        def run(command, **kwargs):
            if command[0] == 'powershell.exe':
                raise subprocess.TimeoutExpired(command, kwargs['timeout'])
            self.assertIn('--headless', command)
            folder = Path(command[command.index('--outdir') + 1])
            (folder / 'source.pdf').write_bytes(b'SYNTHETIC fallback PDF')
            return SimpleNamespace(returncode=0)
        with patch('agent.visualization.render.subprocess.run', side_effect=run), patch('agent.visualization.render.shutil.which', return_value='SYNTHETIC-soffice'):
            self.assertEqual(_export_pdf(self.source, self.pdf), 'LibreOffice')
            self.assertEqual(self.pdf.read_bytes(), b'SYNTHETIC fallback PDF')

    def test_success_exit_without_output_is_not_render_success(self):
        with patch('agent.visualization.render.subprocess.run', return_value=SimpleNamespace(returncode=0)), \
             patch('agent.visualization.render.shutil.which', return_value='SYNTHETIC-soffice'):
            with self.assertRaisesRegex(RuntimeError, '视觉检查未完成'):
                _export_pdf(self.source, self.pdf)
            self.assertFalse(self.pdf.exists())


if __name__ == '__main__':
    main()

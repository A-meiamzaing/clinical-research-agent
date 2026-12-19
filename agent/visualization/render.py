"""内部视觉检查：Word 隐藏实例导出 PDF，Python 渲染各页。"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def _export_pdf(source: Path, pdf: Path, timeout=120):
    """导出到本次独立临时目录，不把旧PDF当作新渲染。"""
    env = os.environ.copy()
    env.update(UKB_DOCX_IN=str(source.resolve()), UKB_PDF_OUT=str(pdf.resolve()))
    command = r"""
$ErrorActionPreference = 'Stop'
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
$word.AutomationSecurity = 3
$doc = $null
try {
  $doc = $word.Documents.Open($env:UKB_DOCX_IN, $false, $true)
  $doc.ExportAsFixedFormat($env:UKB_PDF_OUT, 17)
} finally {
  if ($null -ne $doc) { $doc.Close(0) }
  $word.Quit()
}
"""
    failures = []
    try:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                                env=env, capture_output=True, check=False, timeout=timeout)
        if result.returncode == 0 and pdf.is_file():
            return 'Word'
        failures.append('Word导出失败')
    except (OSError, subprocess.TimeoutExpired):
        failures.append('Word不可用或导出超时')
    # 仅使用本机已有程序，不联网安装，不结束用户打开的Word进程。
    soffice = shutil.which('soffice') or next((str(p) for p in (
        Path('C:/Program Files/LibreOffice/program/soffice.exe'),
        Path('C:/Program Files (x86)/LibreOffice/program/soffice.exe')) if p.is_file()), None)
    if not soffice:
        raise RuntimeError('；'.join(failures) + '；本机无LibreOffice备选，视觉检查未完成。')
    fallback = pdf.parent / 'libreoffice'
    fallback.mkdir()
    profile = (fallback / 'profile').resolve().as_uri()
    try:
        result = subprocess.run([soffice, '-env:UserInstallation=' + profile, '--headless',
            '--convert-to', 'pdf', '--outdir', str(fallback), str(source.resolve())],
            capture_output=True, check=False, timeout=timeout)
        produced = fallback / (source.stem + '.pdf')
        if result.returncode == 0 and produced.is_file():
            shutil.copyfile(produced, pdf)
            return 'LibreOffice'
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise RuntimeError('；'.join(failures) + '；LibreOffice导出也未完成，视觉检查未完成。')


def render_docx(source: Path, output_dir: Path) -> dict:
    import pypdfium2 as pdfium
    source, output_dir = Path(source), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    pdf = output_dir / "document.pdf"
    with tempfile.TemporaryDirectory(prefix='render-', dir=output_dir) as current:
        generated = Path(current) / 'document.pdf'
        backend = _export_pdf(source, generated)
        # 先确认是可读PDF，失败不会覆盖此前的有效预览。
        with pdfium.PdfDocument(str(generated)) as document:
            if len(document) == 0:
                raise RuntimeError('导出PDF无页面，视觉检查未完成。')
        shutil.copyfile(generated, pdf)
    images = []
    with pdfium.PdfDocument(str(pdf)) as document:
        for i, page in enumerate(document):
            image = page.render(scale=1.5).to_pil()
            destination = output_dir / f"page-{i + 1:02d}.png"
            image.save(destination)
            images.append(str(destination))
    from agent.delivery.pdf_preflight import scan_pdf
    preflight_path=output_dir/'preflight.json'
    preflight=scan_pdf(pdf,preflight_path)
    return dict(source=str(source), pdf=str(pdf), pages=len(images), page_images=images,
                preflight=preflight,preflight_path=str(preflight_path),
                renderer=backend, visual_review_completed=False,
                status="已渲染，仍需逐页视觉确认")

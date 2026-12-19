import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tests.test_lite import control
from agent.core import lite
from agent.delivery import publication


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.p=self.root/'project';(self.p/'交付').mkdir(parents=True)
        (self.p/'交付/manuscript.docx').write_bytes(b'SYNTHETIC_ONLY')
        (self.p/'代码').mkdir();(self.p/'代码/analysis.R').write_text('print(1)\n',encoding='utf-8')
        lite.write(self.root/'配置/项目配置.json',dict(public_output_root=str(self.root/'成果')))

    def publish(self):
        with patch.object(control,'ROOT',self.root),patch.object(control,'project_root',return_value=self.p), \
             patch.object(control,'validate_delivery',return_value=dict(files=['manuscript.docx'])) as validate:
            result=control.package_delivery('UKB999');validate.assert_called_once()
        return result

    def test_package_validates_and_registers_actual_bytes(self):
        result=self.publish()
        self.assertTrue(result['registered'])
        self.assertEqual(publication.verify(self.root,'UKB999',result['package'])['status'],'REGISTERED_DELIVERY')
        records=list((self.p/'内部运行/稿件版本').glob('release_*.json'))
        self.assertEqual(len(records),1)
        self.assertIn('代码/analysis.R',lite.read(records[0])['files'])

    def test_validation_failure_publishes_nothing(self):
        with patch.object(control,'ROOT',self.root),patch.object(control,'validate_delivery',side_effect=ValueError('missing figures')):
            with self.assertRaises(ValueError):control.package_delivery('UKB999')
        self.assertFalse((self.root/'成果').exists())

    def test_manual_copy_is_not_registered(self):
        path=self.root/'成果/优质选题/manual.zip';path.parent.mkdir(parents=True);path.write_bytes(b'manual')
        with self.assertRaisesRegex(ValueError,'未经过统一'):publication.verify(self.root,'UKB999',path)

    def test_post_publication_mutation_rejected(self):
        result=self.publish();Path(result['package']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'版本改变'):publication.verify(self.root,'UKB999',result['package'])

    def test_revised_delivery_does_not_replace_old_package(self):
        from agent.delivery import revisions
        first=self.publish();before=lite.sha(first['package'])
        revisions.start(self.p,'v2','Synthetic edit')
        (self.p/'交付/manuscript.docx').write_bytes(b'SYNTHETIC_v2')
        second=self.publish()
        self.assertNotEqual(first['package'],second['package'])
        self.assertEqual(before,lite.sha(first['package']))
        publication.verify(self.root,'UKB999',first['package'])
        publication.verify(self.root,'UKB999',second['package'])


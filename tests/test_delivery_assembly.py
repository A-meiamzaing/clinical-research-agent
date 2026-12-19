import copy
import tempfile
import unittest
from pathlib import Path
from docx import Document
from PIL import Image
from agent.core import lite
from agent.delivery import delivery_assembly as da


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.p=Path(self.tmp.name)
        lite.write(self.p/'方案/研究简表.json',dict(assembly_policy_version=1))
        (self.p/'结果').mkdir();(self.p/'交付').mkdir()
        self.csv=self.p/'结果/facts.csv'
        self.csv.write_text('id,late,early\ntime,81.5,18.5\n',encoding='utf-8')
        source=dict(path='结果/facts.csv',sha256=lite.sha(self.csv),location='time/late',selector={'id':'time'})
        lite.write(self.p/da.FACTS,dict(version=1,facts={'late':dict(source=source,column='late',format='.1f',
            meaning='Exposure estimate later than blood',unit='percent',population='synthetic',model='timing summary',reference='all',time_window='baseline')}))
        self.image=self.p/'结果/figure.png';Image.new('RGB',(20,20),'red').save(self.image)
        Document().save(self.p/'方案/版式参考.docx')
        self.manifest=dict(version=1,documents={})
        for name in da.DOCS:
            doc=Document();doc.add_paragraph('Synthetic '+name)
            spec=dict(scope='full',scope_reason='Synthetic explicit scope',reference='方案/版式参考.docx',
                figures=[],tables=[],sections=[],references=dict(heading='',ids=[],citation_ids=[],citation_occurrences=0),
                external_components=[],required_fact_ids=[],fact_bindings=[])
            if name in {'manuscript.docx','中文稿.docx'}:
                doc.add_paragraph('After blood: 81.5%')
                doc.add_picture(str(self.image));doc.add_paragraph('图 1. 合成' if name=='中文稿.docx' else 'Figure 1. Synthetic')
                spec['figures']=[dict(id='1',caption=doc.paragraphs[-1].text,source='结果/figure.png',sha256=lite.sha(self.image))]
                spec['required_fact_ids']=['late']
                spec['fact_bindings']=[dict(fact_id='late',template='After blood: {{late}}%',occurrences=1)]
            doc.save(self.p/'交付'/name);self.manifest['documents'][name]=spec
        self.save()

    def save(self): lite.write(self.p/da.MANIFEST,self.manifest)

    def edit(self,name,fn):
        path=self.p/'交付'/name;doc=Document(path);fn(doc);doc.save(path)

    def test_actual_embedded_images_and_fact_context_pass(self):
        self.assertEqual(da.check(self.p)['status'],'ASSEMBLY_CHECKED')

    def test_chinese_image_loss_is_failure(self):
        def remove(doc):
            for p in doc.paragraphs:
                if p._p.findall('.//'+da.W+'drawing'):p._p.getparent().remove(p._p)
        self.edit('中文稿.docx',remove)
        with self.assertRaisesRegex(ValueError,'数量'):da.check(self.p)

    def test_same_count_wrong_image_is_failure(self):
        other=self.p/'结果/other.png';Image.new('RGB',(20,20),'blue').save(other)
        def replace(doc):
            for p in doc.paragraphs:
                if p._p.findall('.//'+da.W+'drawing'):
                    p.clear();p.add_run().add_picture(str(other))
        self.edit('中文稿.docx',replace)
        with self.assertRaisesRegex(ValueError,'身份'):da.check(self.p)

    def test_both_language_dangling_references_fail(self):
        for label in ('图 3所示','Figure 3 shows'):
            self.edit('cover_letter.docx',lambda d:d.add_paragraph(label))
            with self.assertRaisesRegex(ValueError,'不存在'):da.check(self.p)
            self.edit('cover_letter.docx',lambda d:d._element.body.remove(d.paragraphs[-1]._p))

    def test_reversed_percentage_in_correct_context_fails(self):
        self.edit('中文稿.docx',lambda d:setattr(d.paragraphs[1],'text','After blood: 18.5%'))
        with self.assertRaisesRegex(ValueError,'语义位置'):da.check(self.p)

    def test_stale_source_hash_is_not_automatically_rebound(self):
        self.csv.write_text('id,late,early\ntime,80.0,20.0\n',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'版本改变'):da.check(self.p)

    def test_missing_required_fact_binding_fails(self):
        self.manifest['documents']['中文稿.docx']['fact_bindings']=[];self.save()
        with self.assertRaisesRegex(ValueError,'关键事实'):da.check(self.p)

    def test_reference_loss_and_citation_loss_detected(self):
        spec=self.manifest['documents']['manuscript.docx']
        spec['references']=dict(heading='References',ids=[1],citation_ids=[1],citation_occurrences=1);self.save()
        with self.assertRaisesRegex(ValueError,'参考文献节'):da.check(self.p)
        self.edit('manuscript.docx',lambda d:(d.add_paragraph('References'),d.add_paragraph('1. Synthetic reference')))
        with self.assertRaisesRegex(ValueError,'文内引用'):da.check(self.p)
        self.edit('manuscript.docx',lambda d:d.paragraphs[0].add_run(' [1]'))
        da.check(self.p)

    def test_approved_body_translation_can_point_to_english_figure(self):
        spec=self.manifest['documents']['中文稿.docx'];spec.update(scope='body_translation',figures=[],
            external_components=[dict(kind='figure',id='1',document='manuscript.docx')]);self.save()
        def remove(doc):
            for p in list(doc.paragraphs):
                if p._p.findall('.//'+da.W+'drawing'):doc._element.body.remove(p._p)
        self.edit('中文稿.docx',remove)
        da.check(self.p)
        spec['external_components'][0]['id']='9';self.save()
        with self.assertRaisesRegex(ValueError,'外部构件不存在'):da.check(self.p)

    def test_missing_declaration_detected(self):
        self.manifest['documents']['manuscript.docx']['sections']=['Declarations'];self.save()
        with self.assertRaisesRegex(ValueError,'缺声明'):da.check(self.p)

    def test_unknown_build_block_is_not_treated_as_body(self):
        with self.assertRaisesRegex(ValueError,'未知构建块'):
            da.build(self.p,'中文稿.docx',[dict(type='FIG',text='ignored')])
        self.assertFalse((self.p/'交付/candidate_中文稿.docx').exists())

    def test_shared_builder_injects_and_validates_before_replacing_documents(self):
        blocks={name:[dict(type='paragraph',text='Synthetic '+name)] for name in da.DOCS}
        for name in ('manuscript.docx','中文稿.docx'):
            blocks[name]+=[dict(type='paragraph',text='After blood: {{late}}%'),dict(type='figure',source='结果/figure.png',
                caption=self.manifest['documents'][name]['figures'][0]['caption'])]
        lite.write(self.p/'blocks.json',blocks)
        self.assertEqual(da.build_all(self.p,self.p/'blocks.json')['status'],'ASSEMBLY_CHECKED')
        self.assertFalse(list((self.p/'交付').glob('candidate_*')))

    def test_failed_candidate_build_preserves_existing_documents(self):
        before=(self.p/'交付/中文稿.docx').read_bytes()
        blocks={name:[dict(type='paragraph',text='Missing figures')] for name in da.DOCS}
        lite.write(self.p/'blocks.json',blocks)
        with self.assertRaises(ValueError):da.build_all(self.p,self.p/'blocks.json')
        self.assertEqual((self.p/'交付/中文稿.docx').read_bytes(),before)

    def test_undefined_placeholder_is_error(self):
        with self.assertRaisesRegex(ValueError,'未定义'):da.inject('{{wrong}}',{'late':'81.5'})

    def test_changed_manifest_invalidates_delivery_inputs(self):
        before=da.check(self.p)['sources']
        self.manifest['documents']['中文稿.docx']['scope_reason']='Updated explicitly';self.save()
        self.assertNotEqual(before[da.MANIFEST],da.check(self.p)['sources'][da.MANIFEST])

    def test_zero_figure_contract_cannot_erase_existing_evidence_layout(self):
        lite.write(self.p/'方案/证据布局.json',dict(displays=[dict(kind='figure',placement='main',output='结果/figure.png')]))
        self.manifest['documents']['manuscript.docx']['figures']=[];self.save()
        with self.assertRaisesRegex(ValueError,'遗漏已规划图片'):da.check(self.p)

    def test_old_project_is_not_migrated(self):
        lite.write(self.p/'方案/研究简表.json',{})
        self.assertEqual(da.check(self.p)['status'],'LEGACY_ASSEMBLY_POLICY')

    def test_reports_multiple_independent_violations_once(self):
        self.manifest['documents']['manuscript.docx']['sections']=['Missing A','Missing B']
        self.manifest['documents']['中文稿.docx']['sections']=['Missing C'];self.save()
        with self.assertRaises(da.AssemblyError) as caught:da.check(self.p)
        issues=caught.exception.issues
        self.assertEqual(sum('缺声明' in i['message'] for i in issues),3)
        self.assertEqual(caught.exception.report['status'],'ASSEMBLY_INVALID')
        self.assertEqual(da.check(self.p,raise_errors=False)['issues'],issues)

    def test_bad_docx_does_not_hide_other_document_errors(self):
        (self.p/'交付/manuscript.docx').write_bytes(b'broken zip')
        self.manifest['documents']['中文稿.docx']['sections']=['Missing'];self.save()
        result=da.check(self.p,raise_errors=False)
        self.assertTrue(any(i['document']=='manuscript.docx' for i in result['issues']))
        self.assertTrue(any(i['document']=='中文稿.docx' and '缺声明' in i['message'] for i in result['issues']))

    def test_subset_does_not_claim_full_delivery(self):
        result=da.check(self.p,documents=['manuscript.docx'])
        self.assertEqual(result['status'],'ASSEMBLY_SUBSET_CHECKED')
        self.assertFalse(result['complete_delivery_check'])

    def test_subset_external_reference_checks_actual_target(self):
        spec=self.manifest['documents']['cover_letter.docx']
        spec['external_components']=[dict(kind='figure',id='1',document='manuscript.docx')];self.save()
        self.edit('manuscript.docx',lambda d:setattr(d.paragraphs[-1],'text','Lost caption'))
        with self.assertRaisesRegex(da.AssemblyError,'外部构件不存在'):da.check(self.p,documents=['cover_letter.docx'])

    def test_preflight_reports_document_and_block_for_all_unknown_blocks(self):
        blocks={name:[dict(type='paragraph',text='Synthetic')] for name in da.DOCS}
        blocks['cover_letter.docx']=[dict(type='UNKNOWN')]
        blocks['supplementary_material.docx']=[dict(type='BAD')]
        lite.write(self.p/'blocks.json',blocks)
        before=(self.p/'交付/manuscript.docx').read_bytes()
        with self.assertRaises(da.AssemblyError) as caught:da.build_all(self.p,self.p/'blocks.json')
        self.assertTrue(any(i['document']=='cover_letter.docx' and i['block']==1 for i in caught.exception.issues))
        self.assertTrue(any(i['document']=='supplementary_material.docx' and i['block']==1 for i in caught.exception.issues))
        self.assertEqual((self.p/'交付/manuscript.docx').read_bytes(),before)

    def test_deterministic_build_bytes_and_content_change_detection(self):
        blocks=[dict(type='paragraph',text='Stable letter')]
        a=Path(da.build(self.p,'cover_letter.docx',blocks));first=lite.sha(a)
        a.replace(self.p/'交付/cover_letter.docx')
        b=Path(da.build(self.p,'cover_letter.docx',blocks));self.assertEqual(first,lite.sha(b))
        b.replace(self.p/'交付/cover_letter.docx')
        c=Path(da.build(self.p,'cover_letter.docx',[dict(type='paragraph',text='Changed letter')]))
        self.assertNotEqual(first,lite.sha(c))

    def test_numeric_audit_does_not_accept_same_bare_value_as_fact(self):
        spec=self.manifest['documents']['manuscript.docx']
        blocks=[dict(kind='paragraph',text='Unrelated measure: 81.5',images=[]),dict(kind='paragraph',text='P=0.00000; HR 1.2 (1.1–1.3)',images=[])]
        audit=da.numeric_audit(blocks,spec,{'late':'81.5'})
        self.assertEqual(audit['numbers'][0]['status'],'UNBOUND_REQUIRES_CONTEXT_REVIEW')
        self.assertEqual({i['code'] for i in audit['issues']},{'ZERO_P','MISSING_CI_LABEL'})

    def test_same_value_elsewhere_in_bound_paragraph_is_not_auto_accepted(self):
        blocks=[dict(kind='paragraph',text='After blood: 81.5%; unrelated value 81.5%',images=[])]
        audit=da.numeric_audit(blocks,self.manifest['documents']['manuscript.docx'],{'late':'81.5'})
        self.assertEqual([n['status'] for n in audit['numbers']],['IN_CONTEXT_BOUND_FACT','UNBOUND_REQUIRES_CONTEXT_REVIEW'])

    def test_footer_numbers_are_audited_without_affecting_components(self):
        self.edit('cover_letter.docx',lambda d:setattr(d.sections[0].footer.paragraphs[0],'text','Page 12'))
        result=da.check(self.p)
        values=result['numeric_audit']['cover_letter.docx']['numbers']
        self.assertTrue(any(n['value']=='12' and 'footer' in n['location'] for n in values))

    def test_adjacent_table_cells_do_not_merge_numeric_tokens(self):
        path=self.p/'table.docx';d=Document();t=d.add_table(rows=1,cols=3)
        for cell,text in zip(t.rows[0].cells,['Patients','81.5','18.5']):cell.text=text
        d.save(path)
        audit=da.numeric_audit(da.inspect_docx(path),{}, {})
        self.assertEqual([n['value'] for n in audit['numbers']],['81.5','18.5'])

    def test_independent_fact_failures_are_collected_together(self):
        value=lite.read(self.p/da.FACTS)
        value['facts']['late']['column']='missing_a'
        value['facts']['other']=copy.deepcopy(value['facts']['late']);value['facts']['other']['column']='missing_b'
        lite.write(self.p/da.FACTS,value)
        result=da.check(self.p,raise_errors=False)
        self.assertEqual(sum('事实列不存在' in i['message'] for i in result['issues']),2)

    def test_subset_build_all_packet_promotes_only_selected_doc(self):
        before=(self.p/'交付/中文稿.docx').read_bytes()
        lite.write(self.p/'blocks.json',{'cover_letter.docx':[dict(type='paragraph',text='New letter')]})
        result=da.build_all(self.p,self.p/'blocks.json',documents=['cover_letter.docx'])
        self.assertEqual(result['status'],'ASSEMBLY_SUBSET_CHECKED')
        self.assertEqual((self.p/'交付/中文稿.docx').read_bytes(),before)

    def test_delivery_validation_checks_assembly_before_expensive_review(self):
        from unittest.mock import patch
        self.edit('中文稿.docx',lambda d:setattr(d.paragraphs[1],'text','After blood: 18.5%'))
        with patch('agent.core.lite.writing_manifest') as review:
            with self.assertRaises(ValueError):lite.validate_delivery(self.p,self.p)
            review.assert_not_called()


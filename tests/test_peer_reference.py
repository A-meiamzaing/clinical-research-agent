"""合成同行全文与检索回执，不联网、不读取科研数据。"""
from pathlib import Path
import copy
import hashlib
import json
import tempfile
import unittest

from agent.literature import peer_reference as peer


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def make_peer_project(project):
    project = Path(project)
    brief = project / '方案/研究简表.json'
    value = json.loads(brief.read_text(encoding='utf-8-sig')) if brief.is_file() else {}
    dump(brief, {**value, 'research_quality_version': 1})
    original = project / '文献/synthetic_fulltext.md'
    original.parent.mkdir(parents=True, exist_ok=True)
    original.write_text('SYNTHETIC TEST PAPER ONLY.\n'
        'Methods compare the primary estimate with a targeted confounding analysis.\n'
        'Results show an uncertain association rather than a definitive mechanism.\n'
        'The main figure presents the estimate and its confidence interval.\n', encoding='utf-8')
    receipt = project / '文献/synthetic_search.json'
    dump(receipt, dict(query='SYNTHETIC opposing evidence query', source_url='https://example.org/synthetic-search',
                      retrieved_at='2020-01-01T00:00:00+00:00', results=[]))
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    card = {k: 'Synthetic explicitly grounded comparison ' + k for k in peer.CARD_FIELDS}
    card.update(id='peer_card', paper_id='paper_1', roles=['scientific', 'method', 'writing'], scope='full_text',
                transfer_action='adapt', anchors=[dict(id='methods', location='Methods paragraph 1',
                    excerpt='Methods compare the primary estimate with a targeted confounding analysis.')])
    value = dict(version=1, contribution_position='Synthetic precision and setting contribution',
        papers=[dict(id='paper_1', title='Synthetic paper, not a real publication', doi='10.1234/SYNTHETIC',
            source=dict(path='文献/synthetic_fulltext.md', sha256=sha(original), reading_level='full_text',
                        legal_basis='Locally authored synthetic test fixture', url='https://example.org/synthetic'))],
        cards=[card], contrast_search=dict(status='not_found', paper_ids=[],
            interpretation='No opposing result in this synthetic bounded fixture',
            scope_note='Synthetic bounded search, no claim of exhaustive literature coverage',
            receipt=dict(path='文献/synthetic_search.json', sha256=sha(receipt))))
    dump(project / peer.SOURCE, value)
    return value


class PeerReferenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name)
        self.value = make_peer_project(self.p)

    def save(self):
        dump(self.p / peer.SOURCE, self.value)

    def test_one_fulltext_can_cover_all_roles(self):
        result = peer.check(self.p)
        self.assertEqual(result['card_ids'], ['peer_card'])
        self.assertEqual(result['paper_ids'], ['paper_1'])
        self.assertEqual(len(result['sources']), 3)
        self.assertFalse(result['scientific_acceptance'])

    def test_history_not_backfilled(self):
        dump(self.p / '方案/研究简表.json', {})
        (self.p / peer.SOURCE).unlink()
        self.assertEqual(peer.check(self.p)['status'], 'LEGACY_POLICY')

    def test_boolean_policy_not_version(self):
        dump(self.p / '方案/研究简表.json', {'research_quality_version': True})
        with self.assertRaisesRegex(ValueError, '须为0或1'):
            peer.check(self.p)

    def test_missing_file_and_mutated_fulltext_fail(self):
        (self.p / '文献/synthetic_fulltext.md').write_text('changed', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '版本不一致'):
            peer.check(self.p)
        (self.p / '文献/synthetic_fulltext.md').unlink()
        with self.assertRaisesRegex(ValueError, '缺失'):
            peer.check(self.p)

    def test_abstract_cannot_masquerade_as_fulltext(self):
        self.value['papers'][0]['source']['reading_level'] = 'abstract'
        self.save()
        with self.assertRaisesRegex(ValueError, '不能冒充全文'):
            peer.check(self.p)
        self.value['cards'][0]['scope'] = 'limited'
        self.save()
        with self.assertRaisesRegex(ValueError, '摘要不能'):
            peer.check(self.p)

    def test_limited_abstract_allowed_but_not_role_coverage(self):
        other = copy.deepcopy(self.value['papers'][0])
        other.update(id='abstract', doi='10.1234/ABSTRACT')
        other['source']['reading_level'] = 'abstract'
        self.value['papers'].append(other)
        card = copy.deepcopy(self.value['cards'][0])
        card.update(id='limited', paper_id='abstract', scope='limited', roles=['scientific'])
        self.value['cards'].append(card)
        self.save()
        self.assertIn('limited', peer.check(self.p)['card_ids'])
        self.value['cards'] = [card]
        self.save()
        with self.assertRaisesRegex(ValueError, '均须有全文'):
            peer.check(self.p)

    def test_excerpt_must_exist_at_bound_page(self):
        self.value['cards'][0]['anchors'][0]['excerpt'] = 'This invented inference is absent from the actual paper.'
        self.save()
        with self.assertRaisesRegex(ValueError, '未在绑定原文'):
            peer.check(self.p)
        self.value['cards'][0]['anchors'][0]['page'] = 2
        self.save()
        with self.assertRaisesRegex(ValueError, '页码越界'):
            peer.check(self.p)

    def test_no_empty_comparison_or_unknown_transfer(self):
        self.value['cards'][0]['data_applicability'] = ''
        self.save()
        with self.assertRaisesRegex(ValueError, '适用性'):
            peer.check(self.p)
        self.value['cards'][0]['data_applicability'] = 'Synthetic applicability'
        self.value['cards'][0]['transfer_action'] = 'copy'
        self.save()
        with self.assertRaisesRegex(ValueError, '明确采用'):
            peer.check(self.p)

    def test_search_claim_needs_fingerprinted_receipt(self):
        self.value['contrast_search'].pop('receipt')
        self.save()
        with self.assertRaisesRegex(ValueError, '来源凭据'):
            peer.check(self.p)

    def test_found_opposing_paper_must_be_in_receipt(self):
        self.value['contrast_search'].update(status='found', paper_ids=['paper_1'])
        self.save()
        with self.assertRaisesRegex(ValueError, '出现在检索凭据'):
            peer.check(self.p)
        receipt = self.p / '文献/synthetic_search.json'
        value = peer.read(receipt)
        value['results'] = [{'paper_id': 'paper_1'}]
        dump(receipt, value)
        self.value['contrast_search']['receipt']['sha256'] = hashlib.sha256(receipt.read_bytes()).hexdigest()
        self.save()
        self.assertEqual(peer.check(self.p)['status'], 'PEERS_BOUND')

    def test_source_escape_and_duplicate_ids_fail(self):
        self.value['papers'][0]['source']['path'] = '文献/../../outside.txt'
        self.save()
        with self.assertRaises(ValueError):
            peer.check(self.p)
        self.value = make_peer_project(self.p)
        self.value['cards'].append(copy.deepcopy(self.value['cards'][0]))
        self.save()
        with self.assertRaisesRegex(ValueError, 'ID缺失或重复'):
            peer.check(self.p)

    def test_missing_identity_or_legal_source_fails(self):
        self.value['papers'][0].pop('doi')
        self.save()
        with self.assertRaisesRegex(ValueError, 'DOI或PMID'):
            peer.check(self.p)
        self.value['papers'][0]['pmid'] = '12345'
        self.value['papers'][0]['source']['legal_basis'] = ''
        self.save()
        with self.assertRaisesRegex(ValueError, '合法来源'):
            peer.check(self.p)

    def test_duplicate_publication_cannot_masquerade_as_more_peers(self):
        other = copy.deepcopy(self.value['papers'][0])
        other['id'] = 'alias'
        self.value['papers'].append(other)
        self.save()
        with self.assertRaisesRegex(ValueError, '不能伪装成多篇'):
            peer.check(self.p)

    def test_actual_pdf_text_and_page_counterexample(self):
        from reportlab.pdfgen.canvas import Canvas
        path = self.p / '文献/synthetic_fulltext.pdf'
        document = Canvas(str(path))
        document.drawString(60, 700, 'SYNTHETIC PDF FIRST PAGE. No observed study results.')
        document.showPage()
        document.drawString(60, 700, 'Methods compare the primary estimate with a targeted confounding analysis.')
        document.showPage()
        document.save()
        source = self.value['papers'][0]['source']
        source.update(path='文献/synthetic_fulltext.pdf', sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        anchor = self.value['cards'][0]['anchors'][0]
        anchor.update(page=2, location='PDF page 2')
        self.save()
        self.assertEqual(peer.check(self.p)['status'], 'PEERS_BOUND')
        anchor['page'] = 1
        self.save()
        with self.assertRaisesRegex(ValueError, '未在绑定原文'):
            peer.check(self.p)
        anchor['page'] = 3
        self.save()
        with self.assertRaisesRegex(ValueError, '页码越界'):
            peer.check(self.p)


if __name__ == '__main__':
    unittest.main()

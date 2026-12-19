"""同行全文对照的来源与结构核验；不自动判定创新或论文等级。"""
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import re

SOURCE = '方案/同行对照.json'
ROLES = {'scientific', 'method', 'writing'}
CARD_FIELDS = ('main_question', 'contribution', 'bias_threats', 'analysis_rationale',
               'display_tasks', 'abstract_strategy', 'discussion_strategy', 'similarities',
               'differences', 'transfer_reason', 'data_applicability')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def enabled(project):
    value = read(Path(project) / '方案/研究简表.json').get('research_quality_version', 0)
    if type(value) is not int or value not in (0, 1):
        raise ValueError('research_quality_version须为0或1。')
    return value == 1


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and not re.search(
        r'待填写|待补充|\bTBD\b|\[INSERT', value, re.I)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _local(project, relative):
    if (not _text(relative) or Path(relative).is_absolute() or
            '..' in Path(relative).parts or not relative.startswith('文献/')):
        raise ValueError('同行来源须为项目文献目录内的明确相对路径。')
    path = (project / relative).resolve()
    if not path.is_relative_to(project / '文献') or not path.is_file():
        raise ValueError('同行来源缺失或越界：' + relative)
    return path


def _source(project, source, hashes):
    if not isinstance(source, dict):
        raise ValueError('缺少同行来源凭据。')
    path = _local(project, source.get('path'))
    actual = _sha(path)
    if source.get('sha256') != actual:
        raise ValueError('同行来源版本不一致：' + source['path'])
    hashes[source['path']] = actual
    return path


def _normalize(text):
    return ' '.join(text.split()).casefold()


def _pages(path):
    if path.suffix.lower() in {'.txt', '.md'}:
        return [path.read_text(encoding='utf-8-sig')]
    if path.suffix.lower() == '.pdf':
        from pypdf import PdfReader
        with path.open('rb') as stream:
            document = PdfReader(stream)
            if document.is_encrypted:
                raise ValueError('同行PDF加密，不能声称已核全文。')
            return [page.extract_text() or '' for page in document.pages]
    raise ValueError('同行原文只接受UTF-8 TXT/MD或可提取文字的PDF。')


def _anchors(card, pages):
    anchors = card.get('anchors')
    if not isinstance(anchors, list) or not anchors:
        raise ValueError('同行卡片须有可定位原文锚点。')
    ids = set()
    for anchor in anchors:
        if not isinstance(anchor, dict) or any(not _text(anchor.get(k)) for k in ('id', 'location', 'excerpt')):
            raise ValueError('原文锚点须明确id、location和excerpt。')
        if anchor['id'] in ids or len(_normalize(anchor['excerpt'])) < 20:
            raise ValueError('原文锚点重复或摘录过短。')
        ids.add(anchor['id'])
        page = anchor.get('page', 1)
        if type(page) is not int or not 1 <= page <= len(pages):
            raise ValueError('同行锚点页码越界。')
        if _normalize(anchor['excerpt']) not in _normalize(pages[page - 1]):
            raise ValueError('同行摘录未在绑定原文位置找到。')


def _contrast(project, value, papers, hashes):
    search = value.get('contrast_search', {})
    if not isinstance(search, dict) or search.get('status') not in {'found', 'not_found'}:
        raise ValueError('须明确不支持/冲突证据的检索情况。')
    if not _text(search.get('interpretation')) or not _text(search.get('scope_note')):
        raise ValueError('冲突证据须说明解释及有限检索范围。')
    path = _source(project, search.get('receipt'), hashes)
    if path.suffix.lower() != '.json':
        raise ValueError('冲突检索须绑定实际检索凭据JSON。')
    receipt = read(path)
    if (not _text(receipt.get('query')) or not isinstance(receipt.get('results'), list)
            or not isinstance(receipt.get('source_url'), str)
            or not re.match(r'^https?://\S+$', receipt['source_url'])):
        raise ValueError('检索凭据须含query、source_url及results列表。')
    try:
        stamp = datetime.fromisoformat(receipt.get('retrieved_at', '').replace('Z', '+00:00'))
    except (TypeError, ValueError):
        raise ValueError('检索凭据缺有效读取时间。') from None
    if stamp.tzinfo is None or stamp > datetime.now(timezone.utc):
        raise ValueError('检索凭据须含已发生的带时区时间。')
    selected = search.get('paper_ids')
    if (not isinstance(selected, list) or len(selected) != len(set(selected))
            or not set(selected).issubset(papers)):
        raise ValueError('冲突证据引用未知或重复论文。')
    if search['status'] == 'found':
        found = {x.get('paper_id') for x in receipt['results'] if isinstance(x, dict)}
        if not selected or not set(selected).issubset(found):
            raise ValueError('已找到的冲突论文须出现在检索凭据中。')
    elif selected:
        raise ValueError('not_found不能同时宣称已找到冲突论文。')


def check(project):
    project = Path(project).resolve()
    if not enabled(project):
        return dict(status='LEGACY_POLICY', sources={}, card_ids=[], paper_ids=[], scientific_acceptance=False)
    path = project / SOURCE
    if not path.is_file() or not path.resolve().is_relative_to(project):
        raise ValueError('缺少同行对照文件。')
    value = read(path)
    if value.get('version') != 1 or not _text(value.get('contribution_position')):
        raise ValueError('同行对照须version=1及当前贡献定位。')
    hashes = {SOURCE: _sha(path)}
    papers, texts, identities = {}, {}, set()
    if not isinstance(value.get('papers'), list) or not value['papers']:
        raise ValueError('同行对照缺少论文。')
    for paper in value['papers']:
        if not isinstance(paper, dict) or any(not _text(paper.get(k)) for k in ('id', 'title')):
            raise ValueError('论文须明确id和title。')
        if paper['id'] in papers:
            raise ValueError('论文ID重复。')
        doi, pmid = paper.get('doi', ''), paper.get('pmid', '')
        valid_doi = isinstance(doi, str) and re.fullmatch(r'10\.\d{4,9}/\S+', doi)
        valid_pmid = isinstance(pmid, str) and re.fullmatch(r'[1-9][0-9]*', pmid)
        if (not (valid_doi or valid_pmid) or doi and not valid_doi or pmid and not valid_pmid):
            raise ValueError('同行论文须明确有效格式的DOI或PMID。')
        keys = {('doi', doi.casefold())} if doi else set()
        if pmid:
            keys.add(('pmid', pmid))
        if identities.intersection(keys):
            raise ValueError('同一DOI或PMID不能伪装成多篇同行论文。')
        identities.update(keys)
        source = paper.get('source')
        original = _source(project, source, hashes)
        if (source.get('reading_level') not in {'full_text', 'abstract'} or not _text(source.get('legal_basis'))
                or not isinstance(source.get('url'), str) or not re.match(r'^https?://\S+$', source['url'])):
            raise ValueError('须记录读取层级、合法来源说明和URL。')
        papers[paper['id']], texts[paper['id']] = paper, _pages(original)
    cards, covered = [], set()
    if not isinstance(value.get('cards'), list) or not value['cards']:
        raise ValueError('缺少同行对照卡片。')
    for card in value['cards']:
        if not isinstance(card, dict) or not _text(card.get('id')) or card['id'] in cards:
            raise ValueError('同行卡片ID缺失或重复。')
        paper = papers.get(card.get('paper_id'))
        roles = card.get('roles')
        if (paper is None or not isinstance(roles, list) or not roles or
                len(roles) != len(set(roles)) or not set(roles).issubset(ROLES)):
            raise ValueError('同行卡片引用论文或用途无效。')
        full = paper['source']['reading_level'] == 'full_text'
        if card.get('scope') != ('full_text' if full else 'limited'):
            raise ValueError('摘要只能标limited，不能冒充全文卡片。')
        if not full and roles != ['scientific']:
            raise ValueError('摘要不能用于核对方法细节或模仿全文写法。')
        fields = CARD_FIELDS if full else ('main_question', 'contribution', 'similarities',
                                           'differences', 'transfer_reason', 'data_applicability')
        if any(not _text(card.get(k)) for k in fields):
            raise ValueError('同行卡片缺少对照与适用性说明。')
        if card.get('transfer_action') not in {'adopt', 'adapt', 'decline'}:
            raise ValueError('须明确采用、调整或不采用。')
        _anchors(card, texts[paper['id']])
        if full:
            covered.update(roles)
        cards.append(card['id'])
    if covered != ROLES:
        raise ValueError('科学、方法与表达参照均须有全文依据，可由同一论文承担。')
    _contrast(project, value, papers, hashes)
    return dict(status='PEERS_BOUND', sources=hashes, card_ids=cards, paper_ids=list(papers),
                contribution_position=value['contribution_position'], scientific_acceptance=False,
                semantic_review_required=True)

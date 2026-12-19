"""只承认统一package生成且内容版本仍匹配的发布记录。"""
from pathlib import Path
from zipfile import ZipFile
import hashlib
from agent.core.lite import read,sha


def verify(root,project_id,package):
    root=Path(root).resolve();package=Path(package).resolve()
    config=read(root/'配置/项目配置.json')
    public=Path(config.get('public_output_root',root/'成果')).resolve()
    if not package.is_relative_to(public/'优质选题') or not package.is_file():
        raise ValueError('包不在成果目录或不存在。')
    records=root/'状态/交付发布记录'
    matches=[]
    for path in records.glob('*.json'):
        value=read(path)
        if value.get('project_id')==project_id and Path(value.get('package','')).resolve()==package:
            matches.append(value)
    if len(matches)!=1:
        raise ValueError('未经过统一发布登记，临时复制不算已验收交付。')
    value=matches[0]
    if value.get('validated') is not True or value.get('package_sha256')!=sha(package):
        raise ValueError('发布包版本改变或未验收。')
    with ZipFile(package) as archive:
        expected={project_id+'/'+n for n in value['files']}
        if set(archive.namelist())!=expected or len(archive.namelist())!=len(expected):
            raise ValueError('包内文件清单不符。')
        for name,fingerprint in value['files'].items():
            if hashlib.sha256(archive.read(project_id+'/'+name)).hexdigest()!=fingerprint:
                raise ValueError('包内文件版本不符。')
    return dict(status='REGISTERED_DELIVERY',package=str(package),models_run=False)

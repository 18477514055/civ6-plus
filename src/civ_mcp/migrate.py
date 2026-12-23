"""Opt-in, additive import from a stopped 1.x launcher's data directory."""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path


def migrate(source, destination, confirm=False):
    src = Path(source).expanduser().resolve(strict=True)
    dst = Path(destination).expanduser().resolve()
    if not src.is_dir() or src == dst or dst in src.parents or src in dst.parents:
        raise ValueError('应分别选择旧版 data 目录和独立的新数据目录')
    files = [src/'last_config.json', src/'plus/observations.sqlite3']
    files.extend(sorted((src/'presets').glob('p_*.json')))
    files.extend(sorted((src/'backups').glob('*.bak')))
    report = {'preview':not confirm, 'destination':str(dst), 'items':[]}
    for path in files:
        if not path.is_file():
            continue
        rel = path.relative_to(src)
        target = dst/rel
        if path.resolve()!=path or target.resolve()!=target:
            raise ValueError('拒绝符号链接或重定向路径：'+str(rel))
        if path.suffix=='.bak':
            match = re.fullmatch(r'(?:AppOptions\.txt|FrontEnd\.xml|AIStartup\.lua)\.([0-9a-f]{64})\.bak',path.name)
            if not match or hashlib.sha256(path.read_bytes()).hexdigest()!=match[1]:
                raise ValueError('备份名称或校验值异常：'+str(rel))
        if path.suffix=='.json':
            if not isinstance(json.loads(path.read_text(encoding='utf-8-sig')),dict):
                raise ValueError('预设格式异常：'+str(rel))
        if target.exists():
            result = 'skipped_existing'
        elif confirm:
            target.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.TemporaryDirectory(dir=target.parent) as temp:
                stage = Path(temp)/target.name
                if path.suffix=='.sqlite3':
                    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db, closing(sqlite3.connect(stage)) as copy:
                        db.backup(copy)
                        if copy.execute('PRAGMA quick_check').fetchone()!=('ok',):
                            raise ValueError('观察数据库损坏')
                else:
                    stage.write_bytes(path.read_bytes())
                # Publish atomically, never replace a concurrent file.
                os.link(stage,target)
            result = 'imported'
        else:
            result = 'would_import'
        report['items'].append({'path':rel.as_posix(),'result':result})
    return report

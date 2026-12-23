"""Pinned public ONNX data. Only `civ6-plus models download` contacts the hub."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys
import tempfile

MODELS = {
    'embedding': ('Xenova/bge-m3', '4de13258303883538bd53b696b452bf8099f0858', {
        'onnx/model_int8.onnx': (568456694, 'a206e10e995aa2a833924bcd725ba5dd6c3425cd34bac3cf2b5677cd2a1c51d6'),
        'tokenizer.json': (17082821, '6710678b12670bc442b99edc952c4d996ae309a7020c1fa0096dd245c2faf790')}),
    'rerank': ('onnx-community/bge-reranker-v2-m3-ONNX', '6f5ff65298512715a1e669753bc754d2bc8f367b', {
        'onnx/model_int8.onnx': (570727094, '912fc1215c2dbff6499700534bd8d31253af01573861abbfc43afd1fab6cce5d'),
        'tokenizer.json': (17082900, '8bf8afbfd11306bd872018c53bfdf2e160a56f8edbcf49933324404791c148d3')})}


def folder():
    return Path(os.getenv('CIV6PLUS_MODEL_DIR') or Path(sys.prefix)/'share'/'civ6-plus'/'models').resolve()


def path(kind, name):
    return folder()/kind/MODELS[kind][1]/Path(name).name


def valid(kind, name, full=True):
    p = path(kind,name)
    size, sha = MODELS[kind][2][name]
    if not p.is_file() or p.stat().st_size!=size:
        return False
    if not full:
        return True
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()==sha


def fetch(kind, name):
    import httpx
    if valid(kind,name):return
    repo, revision, files = MODELS[kind]
    size, sha = files[name]
    dest=path(kind,name)
    dest.parent.mkdir(parents=True,exist_ok=True)
    last='unavailable'
    for ref in [revision,'main']:
        url=f'https://huggingface.co/{repo}/resolve/{ref}/{name}?download=true'
        try:
            with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                part=Path(tmp)/'part'
                digest=hashlib.sha256()
                with httpx.stream('GET',url,follow_redirects=True,timeout=90) as r, part.open('wb') as f:
                    if r.status_code!=200:
                        last=f'HTTP {r.status_code}';continue
                    for chunk in r.iter_bytes(1024*512):
                        if f.tell()+len(chunk)>size:raise ValueError('unexpected file size')
                        f.write(chunk);digest.update(chunk)
                if part.stat().st_size!=size or digest.hexdigest()!=sha:
                    last=f'invalid file ({part.stat().st_size} bytes)';continue
                os.replace(part,dest)
                return
        except httpx.HTTPError as e:
            last=type(e).__name__
    raise RuntimeError(f'{kind} {name}: {last}')


def download():
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks=[pool.submit(fetch,k,n) for k,(_,_,files) in MODELS.items() for n in files]
        for task in tasks:task.result()
    return {'downloaded_and_verified':True, 'directory':str(folder())}

"""Batched cloud indexing, with a device-local vector cache and no query store."""
from contextlib import closing
import math
import os
from pathlib import Path
import sqlite3
import struct
import threading
import time

from ..extensions import get_registry
from ..preferences import config_path, settings
from . import retrieval as r

_LOCK=threading.Lock()
_BASE='https://api.siliconflow.cn/v1'


def _credentials():
    # No raw credentials in argv, diagnostics, settings, cache keys or subprocesses.
    cfg = settings()
    for provider in get_registry().credential_providers:
        try:
            got = provider(cfg)
        except Exception:
            got = None
        if isinstance(got, dict) and got.get('key'):
            return (got.get('base') or _BASE, got['key'],
                    got.get('embed_model') or r.DEFAULT_EMBED_MODEL,
                    got.get('rerank_model') or r.DEFAULT_RERANK_MODEL,
                    got.get('source') or 'extension')
    base=r._normalize_base_url(os.getenv(r.ENV_BASE_URL,''))
    key=os.getenv(r.ENV_API_KEY,'').strip()
    embed,rank=r._embedding_model(),r._rerank_model()
    if base and key and embed and rank:return base,key,embed,rank,'environment'
    return None


def _dbpath():return config_path().with_name('cloud-vectors.sqlite3')


def _texts(cards,base,model):
    docs=[r._compose_remote_doc(c) for c in cards]
    return docs,[r._cache_key(base,model,x) for x in docs]


def _read(db,keys):
    found={}
    for i in range(0,len(keys),350):
        chunk=keys[i:i+350]
        sql='SELECT id,vec FROM vectors WHERE id IN ('+','.join('?'*len(chunk))+')'
        for key,data in db.execute(sql,chunk):
            if not isinstance(data,bytes) or len(data)%4 or not 4<=len(data)<=4*r.MAX_EMBED_DIMENSIONS:continue
            vec=struct.unpack('<%df'%(len(data)//4),data)
            if all(map(math.isfinite,vec)) and any(vec):found[key]=vec
    return found


def status(cards):
    # Offline modes never contact the configured provider during diagnostics.
    cfg = settings()
    if cfg.get('search') != 'cloud':
        for provider in get_registry().credential_providers:
            try:
                probe = provider({**cfg, '_offline_probe': True})
            except Exception:
                probe = None
            if isinstance(probe, dict) and probe.get('offline_skip'):
                return dict(configured=None, ready=False, indexed=None, source=probe.get('source', 'extension (not checked)'))
    creds=_credentials()
    if not creds:return {'configured':False,'indexed':0,'ready':False}
    base,_,model,rank,src=creds
    count=0
    if _dbpath().is_file():
        try:
            with closing(sqlite3.connect(_dbpath().resolve().as_uri()+'?mode=ro',uri=True)) as db:
                count=len(_read(db,_texts(cards,base,model)[1]))
        except sqlite3.Error:pass
    return dict(configured=True,embedding=model,reranker=rank,indexed=count,ready=count==len(cards)>0,
                source=src)


def _vectors(client,creds,cards,deadline):
    base,key,model,rank=creds[:4]
    docs,keys=_texts(cards,base,model)
    path=_dbpath();path.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(path,timeout=5)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS vectors(id TEXT PRIMARY KEY,vec BLOB NOT NULL)')
        found=_read(db,keys)
        missing={k:d for k,d in zip(keys,docs) if k not in found}
        rows=list(missing.items())
        for start in range(0,len(rows),r.EMBED_BATCH_SIZE):
            batch=rows[start:start+r.EMBED_BATCH_SIZE]
            vectors=r._request_embeddings(client,r._endpoint(base,'embeddings'),key,model,[d for _,d in batch],deadline)
            packed=[]
            for (k,_),v in zip(batch,vectors,strict=True):
                if base==_BASE and model==r.DEFAULT_EMBED_MODEL and len(v)!=1024:raise ValueError('Unexpected embedding dimension')
                buf=struct.pack('<%df'%len(v),*v)
                packed.append((k,buf));found[k]=struct.unpack('<%df'%len(v),buf)
            with db:db.executemany('INSERT OR REPLACE INTO vectors VALUES (?,?)',packed)
    return docs,[found[k] for k in keys],len(missing)


def build(cards):
    creds=_credentials()
    if not creds:raise ValueError('Cloud credentials unavailable')
    with _LOCK,r._new_client(r._timeout_for(20)) as client:
        _,vecs,count=_vectors(client,creds,cards,time.monotonic()+600)
    return dict(indexed=len(vecs),computed=count,dimensions=len(vecs[0]))


def search(cards,query,limit):
    creds=_credentials()
    if not creds:raise ValueError('Cloud credentials unavailable')
    base,key,model,rank=creds[:4]
    start=time.monotonic(); deadline=start+r.REMOTE_BUDGET_SECONDS
    with _LOCK,r._new_client(r._timeout_for(20)) as client:
        docs,vecs,computed=_vectors(client,creds,cards,deadline)
        v=r._request_embeddings(client,r._endpoint(base,'embeddings'),key,model,[query],deadline)[0]
        if any(len(x)!=len(v) for x in vecs):raise ValueError('Incompatible dimensions')
        dense=[r._cosine(x,v) for x in vecs]
        sparse=r._local_scores([r._card_terms(c) for c in cards],query)
        order=lambda values:sorted(range(len(cards)),key=lambda i:-values[i])
        a=order(dense);b=order(sparse);fusion=[0.]*len(cards)
        for ranked,values in [(a,dense),(b,sparse)]:
            for j,i in enumerate(ranked):
                if values[i]>0:fusion[i]+=1/(20+j)
        pool=list(dict.fromkeys(a[:5]+[i for i in b[:5] if sparse[i]>0]+order(fusion)))[:max(20,limit*4)]
        scored=r._request_rerank(client,r._endpoint(base,'rerank'),key,rank,query,[docs[i] for i in pool],deadline)
        if len(scored)!=len(pool):raise ValueError('Incomplete reranking')
    ordered=r._apply_rerank(scored,pool)
    return dict(mode='hybrid',backend='cloud',models={'embedding':model,'rerank':rank},
                dimensions=len(v),vector_candidates=len(cards),computed= computed,reranked=len(pool),
                elapsed_ms=round((time.monotonic()-start)*1000),warnings=[],
                results=[dict(cards[i],score=round(score,6),dense_score=round(dense[i],6),
                              lexical_score=round(sparse[i],6),dense_rank=a.index(i)+1) for i,score in ordered[:limit]])

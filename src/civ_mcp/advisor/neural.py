"""CPU-only BGE-M3 dense retrieval + query/document cross encoder. No network."""
from __future__ import annotations

from contextlib import closing
from functools import lru_cache
import hashlib
import importlib.util
import os
import sqlite3
import sys
import threading
import time

from . import retrieval as lex, weights

_LOCK=threading.RLock()
_SESSIONS={}
_STDIO_RUNTIME_OK=None
_IDLE=None
_FORMAT='cls-normalized-v1/' + weights.MODELS['embedding'][1]
_NAMES={'embedding':'BAAI/bge-m3','rerank':'BAAI/bge-reranker-v2-m3'}


def _index():return weights.folder()/'vectors.sqlite3'


def _ready():
    return all(importlib.util.find_spec(k) is not None for k in ('numpy','tokenizers','onnxruntime')) and all(
        weights.valid(k,n,False) for k,(_,_,files) in weights.MODELS.items() for n in files)


def prepare_stdio():
    """Import optional native extensions before Windows opens its blocking stdin reader.

    No network, model sessions, tokenizers or weights are opened here. A failed
    import disables this backend for this process, not the MCP service.
    """
    global _STDIO_RUNTIME_OK
    if sys.platform!='win32':return
    _STDIO_RUNTIME_OK=False
    try:
        if os.environ.get('CIV6PLUS_NEURAL','auto').lower() in ('off','false','0') or not _ready():return
        import numpy, tokenizers, onnxruntime  # noqa: F401
        _STDIO_RUNTIME_OK=True
    except Exception:
        return


def document(card):
    fields=[card['title'], ' '.join(x for x in card['signals'] if not x.startswith(('CIVILIZATION_','LEADER_'))),
            card['advice'],card['stop'],card.get('rules','')]
    return '。'.join(fields)[:1200]


def _key(card):return hashlib.sha256((_FORMAT+'\n'+document(card)).encode()).hexdigest()


def _read(db,cards):
    keys=[_key(c) for c in cards]
    rows={}
    for start in range(0,len(keys),400):
        batch=keys[start:start+400]
        sql='SELECT id, vec FROM embeddings WHERE id IN ('+','.join('?'*len(batch))+')'
        rows.update((key,v) for key,v in db.execute(sql,batch) if isinstance(v,bytes) and len(v)==4096)
    return rows


def _readonly():return sqlite3.connect(_index().as_uri()+'?mode=ro',uri=True,timeout=1)


def status(cards):
    count=0
    enabled=os.environ.get('CIV6PLUS_NEURAL','auto').lower() not in ('off','false','0')
    available=enabled and _STDIO_RUNTIME_OK is not False and _ready()
    if available and _index().is_file():
        try:
            with closing(_readonly()) as db:count=len(_read(db,cards))
        except sqlite3.Error:pass
    return dict(models=_NAMES, runtime='onnx-int8-cpu',available=available,indexed=count,
                ready=available and count==len(cards)>0,dimensions=1024,query_logging=False)


def _release():
    with _LOCK:
        if threading.current_thread() is _IDLE:_SESSIONS.clear()


def _idle():
    global _IDLE
    if _IDLE:_IDLE.cancel()
    _IDLE=threading.Timer(90,_release);_IDLE.daemon=True;_IDLE.start()


def _session(kind):
    import onnxruntime as ort
    from tokenizers import Tokenizer
    key=(kind,weights.folder())
    if key not in _SESSIONS:
        if not all(weights.valid(kind,n) for n in weights.MODELS[kind][2]):raise ValueError('Model integrity check failed')
        opt=ort.SessionOptions(); opt.intra_op_num_threads=min(4,os.cpu_count() or 2);opt.inter_op_num_threads=1
        opt.enable_cpu_mem_arena=False;opt.graph_optimization_level=ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
        opt.add_session_config_entry('session.disable_prepacking','1')
        opt.add_session_config_entry('session.intra_op.allow_spinning','0')
        model=ort.InferenceSession(str(weights.path(kind,'onnx/model_int8.onnx')),opt,providers=['CPUExecutionProvider'])
        tok=Tokenizer.from_file(str(weights.path(kind,'tokenizer.json')))
        tok.enable_truncation(max_length=256 if kind=='embedding' else 320)
        tok.enable_padding(pad_id=tok.token_to_id('<pad>'),pad_token='<pad>')
        _SESSIONS[key]=(model,tok)
    return _SESSIONS[key]


def _predict(kind,inputs):
    import numpy as np
    model,tok=_session(kind)
    batch=tok.encode_batch(inputs)
    feed={'input_ids':np.asarray([b.ids for b in batch],dtype=np.int64),
          'attention_mask':np.asarray([b.attention_mask for b in batch],dtype=np.int64)}
    y=model.run(None,feed)[0]
    if not np.isfinite(y).all() or len(y)!=len(batch):raise ValueError('Invalid model output')
    if kind=='rerank':return y.reshape(len(batch))
    cls=y[:,0,:]
    norm=np.linalg.norm(cls,axis=1,keepdims=True)
    if cls.shape[1]!=1024 or (norm<1e-8).any():raise ValueError('Invalid embedding')
    return (cls/norm).astype('<f4')


def build(cards):
    if not _ready():raise ValueError('Install [neural] and run civ6-plus models download first')
    start=time.perf_counter()
    with _LOCK, closing(sqlite3.connect(_index(),timeout=5)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS embeddings(id TEXT PRIMARY KEY, vec BLOB NOT NULL)')
        have=_read(db,cards)
        todo=sorted([c for c in cards if _key(c) not in have],key=lambda c:len(document(c)))
        try:
            for i in range(0,len(todo),4):
                items=todo[i:i+4]
                vectors=_predict('embedding',[document(c) for c in items])
                with db:db.executemany('INSERT OR REPLACE INTO embeddings VALUES (?,?)',
                                       [(_key(c),v.tobytes()) for c,v in zip(items,vectors,strict=True)])
            current=len(_read(db,cards))
        finally:_SESSIONS.clear()
    return dict(indexed=current,computed=len(todo),seconds=round(time.perf_counter()-start,2))


@lru_cache(maxsize=8192)
def _terms(identifier,title,topic,signals,advice,stop):
    return lex._card_terms(dict(id=identifier,title=title,topic=topic,signals=signals,advice=advice,stop=stop))


def search(cards, query, limit):
    import numpy as np
    start=time.perf_counter()
    with _LOCK:
        try:
            with closing(_readonly()) as db:rows=_read(db,cards)
            matrix=np.stack([np.frombuffer(rows[_key(c)],dtype='<f4') for c in cards])
            if not np.isfinite(matrix).all() or np.max(np.abs(np.linalg.norm(matrix,axis=1)-1))>.001:
                raise ValueError('Index invalid')
            dense=matrix@_predict('embedding',[query])[0]
            tokens=[_terms(c['id'],c['title'],c['topic'],tuple(c['signals']),c['advice'],c['stop']) for c in cards]
            sparse=lex._local_scores(tokens,query)
            ranking=lambda scores:sorted(range(len(cards)),key=lambda i:-float(scores[i]))
            semantic=ranking(dense);keywords=ranking(sparse)
            size=min(len(cards),max(16,limit*4) if len(cards)>1000 else max(12,limit*3))
            fusion=[0.0]*len(cards)
            for order,values in [(semantic,dense),(keywords,sparse)]:
                for rank,i in enumerate(order):
                    if values[i]>0:fusion[i]+=1/(18+rank)
            pool=list(dict.fromkeys(semantic[:3]+[i for i in keywords[:3] if sparse[i]>0]+ranking(fusion)))[:size]
            logits=[]
            for j in range(0,len(pool),4):
                items=[(query,document(cards[i])) for i in pool[j:j+4]]
                logits.extend(float(x) for x in _predict('rerank',items))
            scores={i:1/(1+np.exp(-max(-45,min(45,v)))) for i,v in zip(pool,logits,strict=True)}
            final=sorted(pool,key=lambda i:(-scores[i],-fusion[i]))[:limit]
            return {'mode':'hybrid','backend':'local-onnx','models':_NAMES,'reranked':len(pool),
                    'vector_candidates':len(cards),'dimensions':matrix.shape[1],
                    'results':[dict(cards[i],score=round(float(scores[i]),6),dense_score=round(float(dense[i]),6),
                                    lexical_score=round(sparse[i],6),dense_rank=semantic.index(i)+1) for i in final],
                    'elapsed_ms':round((time.perf_counter()-start)*1000),'warnings':[]}
        finally:_idle()

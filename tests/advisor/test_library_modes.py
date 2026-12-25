from collections import Counter
import asyncio
import json
from pathlib import Path
import pytest
from civ_mcp import preferences as prefs
from civ_mcp.advisor import library as lib,service,cloud,neural,profiles


@pytest.fixture(autouse=True)
def isolated(monkeypatch,tmp_path):
    monkeypatch.setenv('CIV6PLUS_SETTINGS',str(tmp_path/'settings.json'))
    monkeypatch.setenv('CIV6PLUS_MODEL_DIR',str(tmp_path/'model'))


def search(q,**kw):return service.dispatch('advisor_search',dict(query=q,**kw),None)


def test_integrity():
    from civ_mcp.server import mcp
    available={t.name for t in asyncio.run(mcp.list_tools())} | set(service._LEGACY_DISPATCH)
    assert len(lib.SOURCES)>=1500 and len(lib.LIBRARY)==len(lib.LOOKUP)>=3500
    for field in ['title','advice']:
        assert not [k for k,n in Counter(c[field] for c in lib.LIBRARY).items() if n>1]
    for c in lib.LIBRARY:
        assert set(c['tools'])<=available,c['id']
        if 'pack' in c:assert c['sources'] and c['rules'] and c['stop']
    for file in Path(lib.__file__).with_name('guides').glob('*.json'):
        data=json.loads(file.read_text(encoding='utf8'))
        assert set(data['sources'])=={ref for c in data['cards'] for ref in c['refs']}
    assert len(profiles._PROFILES)==75
    for c,l in profiles._PROFILES:
        row=service.dispatch('advisor_profile',dict(civilization=c,leader=l),None)
        assert row['guides'] and row['matched']


def test_exact_and_modes(monkeypatch):
    prefs.configure(search='cloud')
    monkeypatch.delenv(cloud.r.ENV_API_KEY,raising=False)
    monkeypatch.delenv(cloud.r.ENV_BASE_URL,raising=False)
    assert service.status()['cloud']['configured'] is False
    def denied(*a):raise AssertionError('network or credentials touched')
    monkeypatch.setattr(cloud,'_credentials',denied)
    assert search('war-siege-tower-old')['mode']=='exact'
    assert search('攻城塔',mode='keyword')['backend']=='keyword'
    assert search('攻城塔',mode='local')['backend']=='keyword'
    prefs.configure(search='local')
    args=[]
    def test_cloud(cards,q,limit):
        args.append({c['id'] for c in cards});raise RuntimeError('private marker')
    monkeypatch.setattr(cloud,'search',test_cloud)
    r=search('攻城塔',mode='cloud');assert 'private marker' not in str(r) and r['warnings']
    assert 'war-siege-tower-old' not in args[-1] and 'war-siege-tower-gs' in args[-1]
    search('攻城塔',mode='cloud',ruleset='all');assert 'war-siege-tower-old' in args[-1]
    search('秦始皇',leader='LEADER_QIN_ALT',mode='cloud')
    assert 'la-china-qin-unifier-barbarian-conversion' in args[-1]
    assert all('LEADER_QIN_ALT' in lib.LOOKUP[cid]['signals'] for cid in args[-1])


def test_incremental_cloud_and_no_query_cache(monkeypatch):
    prefs.configure(search='cloud')
    monkeypatch.setattr(cloud,'_credentials',lambda:('https://example.org','test-only','emb','rank'))
    batches=[]
    def embed(client,url,key,model,inputs,deadline):
        batches.append(len(inputs));return [(1.,2.,3.) for x in inputs]
    monkeypatch.setattr(cloud.r,'_request_embeddings',embed)
    monkeypatch.setattr(cloud.r,'_request_rerank',lambda *a:[(i,1/(1+i)) for i in range(len(a[5]))])
    sample=lib.LIBRARY[:42]
    assert cloud.build(sample)['computed']==42 and max(batches)<=32
    assert cloud.build(sample)['computed']==0
    assert cloud.build([dict(sample[0],title='changed')])['computed']==1
    r=cloud.search(sample,'volatile-query',3)
    assert r['computed']==0 and r['reranked']==20 and len(r['results'])==3
    raw=cloud._dbpath().read_bytes()
    assert b'volatile-query' not in raw and b'test-only' not in raw


def test_stdio_native_failure_disables_only_local(monkeypatch):
    monkeypatch.setattr(neural.sys,'platform','win32')
    monkeypatch.setattr(neural,'_STDIO_RUNTIME_OK',None)
    monkeypatch.setattr(neural,'_ready',lambda:False)
    neural.prepare_stdio()
    assert neural._STDIO_RUNTIME_OK is False
    monkeypatch.setattr(neural,'_ready',lambda:True)
    assert not neural.status(lib.LIBRARY)['available']
    assert search('工业区',mode='keyword')['backend']=='keyword'


def test_large_library_scale_and_tiering():
    assert cloud.r.MAX_CARDS >= len(lib.LIBRARY) >= 3500
    assert lib.STATS['tier_counts']['strategy'] >= 2000
    assert lib.STATS['tier_counts']['reference'] >= 1000
    # Broad query stays led by strategy tier
    broad = search('siege', mode='keyword', limit=5)
    assert broad['results'][0]['id'] == 'military-siege'
    # Exact encyclopedia query hits the reference tech card
    tech = search('Siege Tactics 尤里卡', mode='keyword', limit=5)
    assert any('Siege Tactics' in c['title'] for c in tech['results'][:3])
    # Updated GS air base capacity card reflects GS=4
    air = search('war-air-bases-capacity')
    assert air['mode'] == 'exact' and '4' in air['results'][0]['title']

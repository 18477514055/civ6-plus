import asyncio
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from civ_mcp import server, preferences as prefs, perspective as access
from civ_mcp.plus import civ6_mcp as plus, plus_observe


@pytest.fixture(autouse=True)
def isolated(monkeypatch,tmp_path):
    monkeypatch.setenv('CIV6PLUS_SETTINGS',str(tmp_path/'settings.json'))
    monkeypatch.setattr(plus.API,'data',tmp_path)


def call(name,**args):return asyncio.run(server.mcp.call_tool(name,args))


@pytest.mark.parametrize('name,args',[
    ('get_turn_brief',{'run':'GC_ANY'}),('get_map_view',{'run_id':'abc'}),
    ('get_omniscient_map',{}),('civ6_start_game',{'force':True}),('civ6_start_game',{'lab':True}),
    ('run_lua',{'code':'print(1)'}),('lab_prepare',{}),('resume_test_run',{}),
    ('civ6_log_tail',{}),('get_active_mods',{}),('get_civilization_performance',{}),
    ('get_grand_campaign_state',{}),('plan_unlocks',{}),('unit_action',{'action':'move;print(1)'}),
    ('set_research',{'tech_or_civic':'TECH_"'}),('ai_play_mode',{'perspective':'omniscient'})])
def test_refuses_before_game(monkeypatch,name,args):
    forbidden=Mock(side_effect=AssertionError('must not inspect the game'))
    monkeypatch.setattr(plus.API,'session',forbidden)
    monkeypatch.setattr(plus,'handle',forbidden)
    assert call(name,**args).isError
    forbidden.assert_not_called()


def test_fail_closed_and_refresh(monkeypatch):
    prefs.config_path().write_text('{',encoding='utf8')
    assert prefs.settings()['perspective']=='player'
    prefs.configure(perspective='omniscient',search='keyword')
    assert json.loads(call('ai_play_mode').content[0].text)['perspective']=='omniscient'
    assert prefs.player()
    s=dict(phase='PLAYER_TURN',hotseat=False,human=True,multiplayer=False)
    for missing in s:
        assert not access.single({k:v for k,v in s.items() if k!=missing})
    monkeypatch.setattr(plus.API,'session',lambda:dict(s,multiplayer=True))
    assert call('run_lua',code='print(1)').isError
    assert call('get_omniscient_map').isError
    prefs.configure(perspective='player')
    assert call('get_omniscient_map').isError
    assert prefs.settings()['search']=='keyword'


def test_no_seed_or_core_readback(monkeypatch):
    monkeypatch.setattr(plus.API,'session',lambda:{'boot':'ok','mapSeed':42,'gameSeed':43,'minorCount':9})
    assert json.loads(call('get_session_state').content[0].text)=={'boot':'ok'}
    assert access.public({'nested':[{'GameCore_Tuner':42,'InGame':1}]})=={'nested':[{'InGame':1}]}
    states=[]
    def probe(api,s,code,state):
        states.append(state);return dict(index=1,x=1,y=2,visibility='visible')
    monkeypatch.setattr(plus_observe,'_probe',probe)
    plus_observe._tile(plus.API,{},1,2)
    assert states==['InGame']


def test_player_standings(monkeypatch):
    from civ_mcp.advisor import strategy
    monkeypatch.setattr(strategy,'observe',lambda api:dict(game={'mapSeed':77},turn=17,known={'4':{'score':80}},foreign_cities=['secret']))
    result=call('get_victory_progress')
    assert json.loads(result.structuredContent['result'])['known']['4']=={'score':80}
    assert 'secret' not in result.content[0].text and 'mapSeed' not in result.content[0].text


def test_diary_uses_only_own_player_rows(monkeypatch,tmp_path):
    path=tmp_path/'test.jsonl'
    monkeypatch.setattr(server,'_diary_path',lambda *a:path)
    ov=NS(player_id=0,turn=42,num_cities=3,total_population=10,score=60,science_yield=10,
          culture_yield=9,gold=4,gold_per_turn=2,faith=1,diplomatic_favor=0,era_name='Ancient',era_score=5)
    gs=NS(get_game_identity=AsyncMock(return_value=('CIV',123)),get_game_overview=AsyncMock(return_value=ov),
          get_diary_snapshot=AsyncMock(side_effect=AssertionError('global read')), _pending_end_turn=False,_diary_written_turn=None)
    emitted=AsyncMock();logger=Mock(session_id='test');logger._emitter.emit=emitted
    app=NS(game=gs,logger=logger,spatial=Mock(),watchdog=Mock(),camera=Mock(),map_capture=Mock())
    ctx=NS(request_context=NS(lifespan_context=app))
    monkeypatch.setattr(server,'_logged',AsyncMock(return_value='Turn 42 -> 43'))
    monkeypatch.setattr(server.heartbeat,'write',Mock())
    asyncio.run(server._turn_tool(ctx,gs,'my-note','ok','ok','ok','ok',42,False,False))
    row=emitted.await_args.args[1]
    assert row['ai_perspective']=='player' and row['pid']==0
    gs.get_diary_snapshot.assert_not_awaited();app.map_capture.capture.assert_not_called()
    bad=dict(row,reflections={'tactical':'secret'})
    path.write_text('\n'.join(json.dumps(x) for x in [row,dict(bad,turn=43),dict(bad,pid=4),dict(bad,ai_perspective=None)]))
    result=asyncio.run(server.get_diary(ctx))
    assert 'my-note' in result and 'secret' not in result

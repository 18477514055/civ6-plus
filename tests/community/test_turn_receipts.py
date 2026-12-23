"""Regressions from T14, T41, T51, T59, T62 and T81. Entirely offline."""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from civ_mcp import end_turn as et, lua, server
from civ_mcp.game_state import GameState


@pytest.fixture
def gs(monkeypatch):
    monkeypatch.setattr(asyncio, 'sleep', AsyncMock())
    monkeypatch.setattr(server.heartbeat, 'write', Mock())
    monkeypatch.setattr(et, '_check_victory_proximity', AsyncMock(return_value=[]))
    monkeypatch.setattr(et, '_check_empire_warnings', AsyncMock(return_value=([],None)))
    g=GameState(NS(execute_read=AsyncMock(return_value=['61']),execute_write=AsyncMock(return_value=['NONE'])))
    g.get_game_overview=AsyncMock(return_value=NS(player_id=0,turn=61))
    g.check_game_over=AsyncMock(return_value=None)
    g.get_game_identity=AsyncMock(return_value=(None,None))
    g.get_diplomacy_sessions=AsyncMock(return_value=[])
    g.get_pending_deals=AsyncMock(return_value=[])
    g.get_world_congress=AsyncMock(return_value=NS(is_in_session=False,turns_until_next=0,resolutions=['old']))
    g._take_snapshot=AsyncMock(return_value=None)
    return g


def orders(gs):
    return sum('ACTION_ENDTURN' in call.args[0] for call in gs.conn.execute_write.await_args_list)


def ctx(gs):
    app=NS(game=gs,logger=NS(session_id='offline',_turn=61,log_tool_call=AsyncMock(),set_turn=Mock()),
           camera=Mock(),spatial=NS(record=AsyncMock(),set_turn=Mock()),watchdog=Mock())
    return NS(request_context=NS(lifespan_context=app))


def test_late_receipt(gs):
    c=ctx(gs)
    assert 'PENDING' in asyncio.run(server.end_turn(c,'a','b','c','d','e',expected_turn=61))
    assert 'PENDING' in asyncio.run(server.end_turn(c,poll_only=True))
    assert 'PENDING' in asyncio.run(server.end_turn(c,resume=True,expected_turn=61))
    gs.conn.execute_read.return_value=['63']
    result=asyncio.run(server.end_turn(c,poll_only=True))
    assert result.startswith('Turn 61 -> 63') and 'RESOLVED_PREVIOUS' in result
    assert 'NO_PENDING' in asyncio.run(server.end_turn(c,poll_only=True))
    assert gs.get_game_overview.await_count==1 and orders(gs)==1
    assert not gs._pending_end_turn


def test_stale_congress_and_changed_turn(gs,monkeypatch):
    assert 'NOT_SENT' in asyncio.run(gs.end_turn(expected_turn=60))
    gs.get_world_congress.return_value.is_in_session=True
    assert 'queue_wc_votes' in asyncio.run(gs.end_turn(expected_turn=61))
    gs.get_world_congress.return_value.is_in_session=False
    monkeypatch.setattr(et,'_get_turn_number',AsyncMock(side_effect=[61,62]))
    assert 'NOT_SENT' in asyncio.run(gs.end_turn()) and orders(gs)==0


def test_blocker_without_advance(gs):
    gs.conn.execute_write.side_effect=lambda code: ['ACTIVE|61','READY_UNIT|7','POPUP|NaturalWonderPopup'] if code==et.PAUSE_PROBE else ['NONE']
    result=asyncio.run(gs.end_turn())
    assert 'READY_UNIT|7' in result and 'NaturalWonderPopup' in result
    assert 'PENDING' in asyncio.run(gs.end_turn(expected_turn=61,resume=True))
    gs.conn.execute_write.side_effect=lambda code: ['ACTIVE|61','RESUMABLE|61'] if code==et.PAUSE_PROBE else ['NONE']
    assert 'RESUME_REQUIRED' in asyncio.run(gs.end_turn(poll_only=True))
    assert 'RESUME_REQUIRED' in asyncio.run(gs.end_turn(expected_turn=62,resume=True))
    assert orders(gs)==1
    assert 'PENDING' in asyncio.run(gs.end_turn(expected_turn=61,resume=True))
    assert orders(gs)==2


def test_cancelled_dispatch(gs):
    async def go():
        sent=asyncio.Event()
        async def write(code):
            if 'ACTION_ENDTURN' in code:
                sent.set()
                await asyncio.Event().wait()
            return ['NONE']
        gs.conn.execute_write.side_effect=write
        task=asyncio.create_task(gs.end_turn())
        await asyncio.wait_for(sent.wait(),1)
        assert 'IN_FLIGHT' in await gs.end_turn()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        assert 'PENDING' in await gs.end_turn()
        assert orders(gs)==1
    asyncio.run(go())


def test_pending_diplomacy_trade_and_congress(gs):
    gs._pending_end_turn=True;gs._pending_end_turn_from=61
    gs.get_diplomacy_sessions.return_value=[True];gs.get_pending_deals.return_value=[True]
    gs.get_world_congress.return_value.is_in_session=True
    result=asyncio.run(gs.end_turn(poll_only=True))
    assert all(s in result for s in ('get_pending_diplomacy','get_pending_trades','get_world_congress')) and orders(gs)==0


def test_report_timeout_does_not_erase_advancement(gs,monkeypatch):
    monkeypatch.setattr(et,'_get_turn_number',AsyncMock(side_effect=[61,61,62]))
    monkeypatch.setattr(et,'_turn_report',AsyncMock(side_effect=asyncio.TimeoutError))
    result=asyncio.run(gs.end_turn(expected_turn=61))
    assert result.startswith('Turn 61 -> 62') and 'Report incomplete' in result
    assert not gs._pending_end_turn and orders(gs)==1


def test_readiness_never_skips_march(gs):
    gs.conn.execute_write.side_effect=lambda code: ['READY_UNIT|42'] if code==et.PAUSE_PROBE else ['BLOCKING|ENDTURN_BLOCKING_UNITS|march']
    assert 'READY_UNIT 42' in asyncio.run(gs.end_turn(expected_turn=61))
    assert orders(gs)==0
    assert all('FinishMoves' not in c.args[0] for c in gs.conn.execute_read.await_args_list+gs.conn.execute_write.await_args_list)


def test_gamecore_fallback_is_exported_and_used():
    conn=NS(execute_write=AsyncMock(side_effect=ConnectionError('UI unavailable')),
            execute_read=AsyncMock(return_value=['GAME_OVER|VICTORY|ROME|VICTORY_CONQUEST|alive|Leader|0']))
    result=asyncio.run(GameState(conn).check_game_over())
    assert result.victory_type=='VICTORY_CONQUEST' and not result.is_defeat
    conn.execute_read.assert_awaited_once_with(lua.build_gameover_check_gamecore())


def test_wc_receipt_survives_mcp_narration():
    receipt='WC_VOTER|SUBMITTED|turn=59|cost=36|projectedFavorAfter=21'
    conn=NS(execute_write=AsyncMock(return_value=[receipt,'WC_STATUS|false|0|21|2|0,6,18']))
    status=asyncio.run(GameState(conn).get_world_congress())
    report=et.nr.narrate_world_congress(status)
    assert receipt in report and 'Wait for IN SESSION' in report and '3=18' not in report


def test_catchup_ballot_resume_is_an_outstanding_turn(gs):
    receipt='WC_VOTER|SUBMITTED|turn=61|cost=0|resume=ACTION_ENDTURN_REQUESTED'
    gs.conn.execute_write.return_value=[receipt, 'OK:WC_VOTER_SUBMITTED']
    votes=[dict(hash=1111382584,option=1,target='LOC_DISTRICT_CAMPUS_NAME',votes=1)]
    assert receipt in asyncio.run(gs.queue_wc_votes(votes))
    assert gs._pending_end_turn_from==61
    gs.conn.execute_write.reset_mock();gs.conn.execute_write.return_value=['NONE']
    gs.conn.execute_read.return_value=['62']
    assert 'RESOLVED_PREVIOUS' in asyncio.run(gs.end_turn(expected_turn=62))
    assert orders(gs)==0


def test_guard_and_engine_victory(gs):
    runtime=pytest.importorskip('lupa.lua53').LuaRuntime()
    runtime.execute('''
        outs={}; print=function(s) table.insert(outs,s) end
        Game={GetCurrentGameTurn=function()return 61 end,GetWinningTeam=function()return 0,2 end,GetLocalPlayer=function()return 0 end}
        GameInfo={Victories=function() local called=false; return function() if not called then called=true;return {Index=2,VictoryType='VICTORY_CONQUEST'} end end end}
        Players={[0]={IsMajor=function()return true end,IsAlive=function()return true end,GetTeam=function()return 0 end,IsHuman=function()return true end,IsTurnActive=function()return true end}}
        PlayerConfigurations={[0]={GetCivilizationShortDescription=function()return 'test' end,GetLeaderName=function()return 'test' end}}
        Locale={Lookup=function(v)return v end}
        ContextPtr={LookUpControl=function()return nil end}
        n=0;UI={CanEndTurn=function()return true end, RequestAction=function()n=n+1 end};ActionTypes={ACTION_ENDTURN=1}
    ''')
    runtime.execute(lua.build_end_turn(62));assert runtime.globals().n==0
    runtime.execute(lua.build_end_turn(61));assert runtime.globals().n==1
    for code in (lua.build_gameover_check(),lua.build_gameover_check_gamecore()):
        runtime.execute('outs={}');runtime.execute(code)
        result=lua.parse_gameover_response(list(runtime.globals().outs.values()))
        assert not result.is_defeat and result.victory_type=='VICTORY_CONQUEST'


@pytest.mark.parametrize('probe,expected', [
    ('return nil', 1), ('return {IsHidden=function()return true end}', 1),
    ('return {IsHidden=function()return false end}', 0),
    ('return {IsHidden=function()return nil end}', 0), ('error("unavailable")', 0),
])
def test_corporation_lock_guard_is_atomic(gs, probe, expected):
    runtime = pytest.importorskip('lupa.lua53').LuaRuntime()
    runtime.execute('''
        Game={GetCurrentGameTurn=function()return 61 end,GetLocalPlayer=function()return 0 end}
        Players={[0]={IsHuman=function()return true end,IsTurnActive=function()return true end}}
        n=0;UI={CanEndTurn=function()return true end,RequestAction=function()n=n+1 end}
        ActionTypes={ACTION_ENDTURN=1}
        ContextPtr={LookUpControl=function(_,path)
            assert(path=='/InGame/CreateCorporationPopup')
    ''' + probe + ' end}')
    lines = []
    runtime.globals().print = lines.append
    runtime.execute(lua.build_end_turn(61))
    assert lines.pop() == '---END---'
    assert runtime.globals().n == expected
    if expected:
        assert lines == ['OK:TURN_ENDED']
    else:
        assert len(lines) == 1 and lines[0].startswith('NOT_SENT|CreateCorporationPopup')
        gs.conn.execute_write.side_effect = lambda code: lines if 'ACTION_ENDTURN' in code else ['NONE']
        assert 'NOT_SENT|CreateCorporationPopup' in asyncio.run(gs.end_turn(expected_turn=61))
        assert not gs._pending_end_turn and gs._pending_end_turn_from is None
        assert 'NO_PENDING' in asyncio.run(gs.end_turn(poll_only=True))


def test_ai_turn_corporation_lock_reports_popup_without_replay(gs):
    runtime = pytest.importorskip('lupa.lua53').LuaRuntime()
    runtime.execute('''
        Game={GetCurrentGameTurn=function()return 61 end,GetLocalPlayer=function()return 0 end}
        Players={[0]={IsHuman=function()return true end,IsTurnActive=function()return false end}}
        NotificationManager={GetList=function()return {} end}
        ContextPtr={LookUpControl=function(_,path)
            if path=='/InGame/CreateCorporationPopup' then return {IsHidden=function()return false end} end
        end}
    ''')
    lines = []
    runtime.globals().print = lines.append
    runtime.execute(et.PAUSE_PROBE)
    assert lines == ['POPUP|CreateCorporationPopup', 'NONE', '---END---']
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 61
    gs.conn.execute_write.return_value = lines[:-1]
    result = asyncio.run(gs.end_turn(expected_turn=61, poll_only=True))
    assert 'PENDING T61' in result and 'POPUP|CreateCorporationPopup' in result
    assert not gs._pending_blocked and orders(gs) == 0


@pytest.mark.parametrize('name,method,check',[('TECH_STIRRUPS','set_research','CanResearch'),('CIVIC_FEUDALISM','set_civic','CanProgress')])
def test_no_forced_research(gs,name,method,check):
    gs.conn.execute_write.return_value=['OK:RESEARCHING' if method=='set_research' else 'OK:PROGRESSING']
    assert 'UNCONFIRMED' in asyncio.run(getattr(gs,method)(name))
    code=gs.conn.execute_write.await_args.args[0]
    assert code.index(check)<code.index('UI.RequestPlayerOperation') and 'Dismiss(' not in code
    assert gs.conn.execute_read.await_count==1

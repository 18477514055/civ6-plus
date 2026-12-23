"""M02–M05: isolated Lua states and scripted receipts, never a game connection."""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import pytest

from civ_mcp import end_turn as et, game_lifecycle as lifecycle, lua
from civ_mcp.game_state import GameState
from civ_mcp.plus import civ6_mcp as launcher


BOOT = 'a' * 24
OTHER = 'b' * 24


@pytest.fixture
def vm():
    runtime = pytest.importorskip('lupa.lua53').LuaRuntime()
    runtime.globals().boot = BOOT
    return runtime


def run_lua(vm, code):
    lines = []
    vm.globals().print = lines.append
    vm.execute(code)
    assert lines.pop() == '---END---'
    return lines


@pytest.mark.parametrize('case,expected', [
    ('', 'closed'), ("hidden=true", 'hidden'), ("names[1]=' '", 'name_required'),
    ("names[2]='A'", 'ambiguous_corporation'), ("names[2]=''", 'name_required'),
    ("names[2]='B'", 'ambiguous_corporation'), ("names[2]='B'; resName='OWN'", 'ambiguous_corporation'),
    ("resName='FIRST'", 'closed'),
    ("resName='OTHER'", 'unverified_resource'), ("foreign=true", 'unverified'),
])
def test_corporation_identity(vm, case, expected):
    vm.execute('''
        hidden=false; closed=0; names={'A'}
        ContextPtr={GetID=function() return 'CreateCorporationPopup' end,IsHidden=function() return hidden end}
        GameConfiguration={IsAnyMultiplayer=function() return false end,IsHotseat=function() return false end}
        Game={GetLocalPlayer=function() return 0 end,GetEconomicManager=function()
             return {GetCorporationName=function(_,me,id) return names[id] end} end}
        Players={[0]={IsHuman=function()return true end,GetCities=function()
            return {Members=function()return ipairs(#names==2 and {1,2} or {1}) end} end}}
        Map={GetCityPlots=function()return {GetPurchasedPlots=function(_,city)return {city} end} end,
             GetPlotByIndex=function(idx) return {GetOwner=function()return foreign and 1 or 0 end,
                 GetImprovementType=function()return 56 end,GetResourceType=function()return idx end} end}
        GameInfo={Improvements={[56]={ImprovementType='IMPROVEMENT_CORPORATION'}},
                  Resources={FIRST={Index=1},OWN={Index=2},OTHER={Index=3}}}
        function Close() closed=closed+1; hidden=true end
    ''' + case)
    assert run_lua(vm, lifecycle._CORP_CLOSE) == ['CORP_POPUP|' + expected]
    if expected == 'closed':
        assert run_lua(vm, lifecycle._CORP_CLOSE) == ['CORP_POPUP|hidden']
    assert vm.globals().closed == int(expected == 'closed')


def test_ambiguous_popup_does_not_fall_back_to_general_dismiss():
    conn = NS(lua_states={5: 'CreateCorporationPopup', 6: 'CreateCorporationPopup', 7: 'WonderBuiltPopup'},
              execute_write=AsyncMock(side_effect=[[], ['CORP_VISIBLE', 'EXCL_VISIBLE']]),
              execute_in_state_once=AsyncMock(), execute_in_state=AsyncMock())
    assert 'ambiguous' in asyncio.run(lifecycle.dismiss_popup(conn))
    conn.execute_in_state_once.assert_not_called()
    conn.execute_in_state.assert_not_called()


def test_two_visible_exclusive_popups_leave_both_and_camera_alone(vm):
    vm.execute('''
        ContextPtr={LookUpControl=function(_,path)
            if path=='/InGame/CreateCorporationPopup' or path=='/InGame/NaturalWonderPopup' then
                return {IsHidden=function()return false end}
            end
        end}
    ''')
    conn = NS(lua_states={5: 'CreateCorporationPopup', 7: 'NaturalWonderPopup'},
              execute_write=AsyncMock(side_effect=lambda code: run_lua(vm, code)),
              execute_in_state_once=AsyncMock(), execute_in_state=AsyncMock())
    assert 'multiple overlays' in asyncio.run(lifecycle.dismiss_popup(conn))
    conn.execute_in_state_once.assert_not_called()
    conn.execute_in_state.assert_not_called()


@pytest.fixture
def turn(vm, monkeypatch):
    monkeypatch.setattr(asyncio, 'sleep', AsyncMock())
    monkeypatch.setattr(et, '_turn_report', AsyncMock(return_value='Turn 57 -> 58'))
    vm.execute('''
        t=57; active=true; mode=1; sent=0; canEnd=true
        Game={GetCurrentGameTurn=function()return t end,GetLocalPlayer=function()return 0 end}
        GameConfiguration={GetValue=function(k) assert(k=='CIV6_PLUS_BOOT');return boot end}
        Players={[0]={IsHuman=function()return true end, IsTurnActive=function()return active end,
            GetUnits=function()return {Members=function()return ipairs({}) end} end}}
        NotificationManager={GetList=function()return {} end}
        ContextPtr={LookUpControl=function(_,path)
            if path==popup then return {IsHidden=function()return false end} end
        end}
        UI={CanEndTurn=function()return canEnd end, GetInterfaceMode=function()return mode end,
            RequestAction=function(a)assert(a==3);sent=sent+1 end}
        ActionTypes={ACTION_ENDTURN=3};InterfaceModeTypes={CINEMATIC=2}
    ''')
    s = NS(vm=vm, ui=vm.globals(), core=57, boot=BOOT, extra=[], diplo=False, deal=False)

    def read(code):
        assert code == et._CORE_TURN
        return [f'STAMP|{s.core}|{s.boot}']

    def write(code):
        if code == et.PAUSE_PROBE:
            return run_lua(vm, code) + s.extra
        if code == et._UI_TURN or 'ACTION_ENDTURN' in code:
            return run_lua(vm, code)
        return ['NONE']

    gs = GameState(NS(execute_read=AsyncMock(side_effect=read), execute_write=AsyncMock(side_effect=write)))
    gs.check_game_over = AsyncMock(return_value=None)
    gs.get_diplomacy_sessions = AsyncMock(side_effect=lambda: [True] if s.diplo and s.ui.sent else [])
    gs.get_pending_deals = AsyncMock(side_effect=lambda: [True] if s.deal and s.ui.sent else [])
    gs.get_world_congress = AsyncMock(return_value=NS(is_in_session=False))
    gs._take_snapshot = AsyncMock(return_value=None)
    gs.dismiss_popup = AsyncMock(side_effect=AssertionError('must not dismiss UI'))
    s.gs = gs
    s.end = lambda **kw: asyncio.run(gs.end_turn(expected_turn=57, **kw))
    s.poll = lambda: s.end(poll_only=True)
    return s


@pytest.mark.parametrize('only', ['diplo', 'deal', 'camera', 'NaturalWonderPopup', 'DiplomacyActionView'])
def test_only_interruption_no_manufactured_ready_unit(turn, only):
    s = turn
    assert s.end().startswith('PENDING')
    assert s.end(resume=True).startswith('PENDING') and s.ui.sent == 1
    s.ui.active = False
    if only in ('diplo', 'deal'):
        setattr(s, only, True)
    elif only == 'camera':
        s.ui.mode = 2
    else:
        s.ui.popup = '/InGame/' + only
    assert s.poll().startswith('PENDING') and s.gs._pending_blocked
    s.diplo = s.deal = False
    s.ui.popup = None
    s.ui.mode = 1
    assert s.poll().startswith('PENDING')
    s.ui.active = True
    # The first attempt only reports readiness; no permission before that.
    assert s.end(resume=True).startswith('RESUME_REQUIRED') and s.ui.sent == 1
    assert s.poll().startswith('RESUME_REQUIRED') and s.ui.sent == 1
    assert s.end(resume=True).startswith('PENDING') and s.ui.sent == 2
    assert s.end(resume=True).startswith('PENDING') and s.ui.sent == 2
    assert s.ui.mode == 1
    s.gs.dismiss_popup.assert_not_awaited()


@pytest.mark.parametrize('item', ['READY_UNIT|42', 'BLOCKING|RESEARCH|select', 'POPUP|HeroesPopup',
                                   'UNKNOWN|camera', 'UNKNOWN|ready units'])
def test_real_or_unknown_blocker_revokes_permission(turn, item):
    s = turn
    s.diplo = True
    assert 'get_pending_diplomacy' in s.end()
    s.diplo = False
    assert s.poll().startswith('RESUME_REQUIRED')
    s.extra = [item]
    assert s.end(resume=True).startswith('PENDING')
    assert item in s.poll() and not s.gs._resume_allowed and s.ui.sent == 1


def test_core_advance_waits_for_ui_and_keeps_last_receipt(turn):
    s = turn
    s.end()
    s.core = 58
    lag = s.end(resume=True)
    assert 'OUTCOME_UNKNOWN' in lag and 'core=58, ui=57' in lag and BOOT in lag
    assert s.gs._pending_end_turn and s.ui.sent == 1
    s.ui.t = 58
    assert 'RESOLVED_PREVIOUS' in s.poll()
    final = s.poll()
    assert 'NO_PENDING' in final and 'Turn 57 -> 58' in final and 'core=58, ui=58' in final
    assert s.ui.sent == 1


def test_late_popup_during_resume_keeps_original_pending(turn):
    s = turn
    s.diplo = True
    s.end()
    s.diplo = False
    assert s.poll().startswith('RESUME_REQUIRED')

    async def snapshot():
        s.ui.popup = '/InGame/BoostUnlockedPopup'

    s.gs._take_snapshot = snapshot
    assert 'resume preflight changed' in s.end(resume=True)
    assert s.gs._pending_end_turn and s.gs._pending_boot == BOOT and s.ui.sent == 1


def test_resume_atomic_rejection_does_not_clear_original_request(turn):
    s = turn
    s.diplo = True
    s.end()
    s.diplo = False
    assert s.poll().startswith('RESUME_REQUIRED')
    write = s.gs.conn.execute_write.side_effect

    def switch(code):
        if 'ACTION_ENDTURN' in code:
            s.ui.mode = 2
        return write(code)

    s.gs.conn.execute_write.side_effect = switch
    assert 'NOT_SENT|cinematic' in s.end(resume=True)
    assert s.gs._pending_end_turn and s.ui.sent == 1 and not s.gs._resume_allowed


def test_unclassified_transport_loss_never_replays(turn):
    s = turn
    write = s.gs.conn.execute_write.side_effect

    def lose_reply(code):
        result = write(code)
        if 'ACTION_ENDTURN' in code:
            raise ConnectionError('lost reply')
        return result

    s.gs.conn.execute_write.side_effect = lose_reply
    with pytest.raises(ConnectionError):
        s.end()
    assert s.end().startswith('PENDING') and s.ui.sent == 1
    s.core = s.ui.t = 58
    assert 'RESOLVED_PREVIOUS' in s.poll() and s.ui.sent == 1


@pytest.mark.parametrize('which', ['ui', 'core', 'both', 'missing', 'unknown'])
def test_world_change_never_resumes_or_credits_another_world(turn, which):
    s = turn
    s.diplo = True
    s.end()
    s.diplo = False
    assert s.poll().startswith('RESUME_REQUIRED')
    if which in ('core', 'both'):
        s.boot = OTHER
    if which in ('ui', 'both'):
        s.ui.boot = OTHER
    if which == 'missing':
        s.ui.boot = None
    if which == 'unknown':
        s.boot = '?'
    assert 'OUTCOME_UNKNOWN' in s.end(resume=True)
    s.core = s.ui.t = 58
    assert 'OUTCOME_UNKNOWN' in s.poll() and s.gs._pending_end_turn and s.ui.sent == 1


def test_atomic_camera_and_boot_recheck(turn):
    s = turn
    code = lua.build_end_turn(57, expected_boot=BOOT)
    s.ui.boot = OTHER
    assert run_lua(s.vm, code)[0].startswith('NOT_SENT|WORLD_CHANGED')
    s.ui.boot = BOOT
    s.ui.mode = 2
    assert run_lua(s.vm, code)[0].startswith('NOT_SENT|cinematic')
    assert s.ui.sent == 0 and s.ui.mode == 2
    assert run_lua(s.vm, et._CORE_TURN) == ['STAMP|57|' + BOOT]


def test_catchup_vote_retains_its_world(turn):
    gs = turn.gs
    receipt = 'WC_VOTER|SUBMITTED|turn=57|cost=0|resume=ACTION_ENDTURN_REQUESTED|boot=' + BOOT
    gs.conn.execute_write = AsyncMock(return_value=[receipt, 'OK:WC_VOTER_SUBMITTED'])
    votes = [dict(hash=1111382584, option=1, target='LOC_DISTRICT_CAMPUS_NAME', votes=1)]
    asyncio.run(gs.queue_wc_votes(votes))
    assert gs._pending_end_turn_from == 57 and gs._pending_boot == BOOT and not gs._resume_allowed


@pytest.fixture
def frontend(vm):
    vm.globals().print = lambda _: None
    vm.execute('''
        hosted=0; closed=0; count=0
        function noop() end
        function event()
            local e={}
            e.Add=function(f)e.fn=f;count=count+1 end
            e.Remove=function(f)if e.fn==f then e.fn=nil;count=count-1 end end
            return e
        end
        Events={SystemUpdateUI=event(),FinishedGameplayContentConfigure=event(),LoadGameViewStateDone=event(),
                SetGameEntryMethod=noop,LoadScreenClose=function()closed=closed+1 end}
        ContextPtr={SetShutdown=function(_,f) shutdown=f end}
        DB={MakeHash=function(k)return k end}
        local values={}
        GameConfiguration=setmetatable({SetValue=function(k,v)values[k]=v end,GetValue=function(k)return values[k] end},
            {__index=function()return noop end})
        MapConfiguration=setmetatable({},{__index=function()return noop end})
        PlayerConfigurations=setmetatable({},{__index=function()return MapConfiguration end})
        LeaderRandomPoolTypes={};SlotStatus={};ServerType={SERVER_TYPE_NONE=1}
        Network={BroadcastGameConfig=noop,IsInSession=function()return false end,HostGame=function()hosted=hosted+1 end}
    ''')
    return vm


@pytest.mark.parametrize('event', ['normal', 'shutdown', 'changed', 'manual'])
def test_startup_hot_reload_single_host_and_callback(frontend, event):
    vm = frontend
    cfg = dict(launcher.resolve({}), boot=BOOT, autoStart=event != 'manual')
    script = launcher.render_lua(cfg)
    vm.execute(script)
    vm.execute('''
        tick=Events.SystemUpdateUI.fn; configure=Events.FinishedGameplayContentConfigure.fn
        loaded=Events.LoadGameViewStateDone.fn
        tick(); tick(); configure(nil); configure(true); configure({Success=true})
    ''')
    if event == 'shutdown':
        vm.execute('shutdown()')
    if event == 'changed':
        vm.globals().other = OTHER
        vm.execute("GameConfiguration.SetValue('CIV6_PLUS_BOOT', other)")
    vm.execute('loaded(); loaded(); tick(); configure(nil); assert(hosted==1 and count==0)')
    assert vm.globals().closed == int(event == 'normal')
    vm.execute("GameConfiguration.SetValue('CIV6_PLUS_BOOT',boot)")
    vm.execute(script)
    vm.execute('Events.SystemUpdateUI.fn(); assert(hosted==1 and count==0)')
    vm.execute(launcher.render_lua(dict(cfg, enabled=False)))
    assert vm.globals().count == 0


def test_seal_after_load_reports_only_launcher_nil(tmp_path):
    cfg = launcher.resolve({})
    marker = '[AIStartup] PLUS_BOOT=' + BOOT + '\n'
    log = tmp_path / 'Lua.log'
    log.write_text(marker + '[AIStartup] 已请求开局\n', encoding='utf8')
    (tmp_path / 'Modding.log').write_text('Finished Apply Settings')
    seal = Mock()
    api = NS(session=Mock(return_value=dict(boot=BOOT, turn=1, player=0, leader=cfg['players'][0]['leader'],
        phase='PLAYER_TURN', canAct=True, ruleset=cfg['game']['Ruleset'], gameSeed=1, mapSeed=2)))

    def load(_):
        seal.assert_not_called()
        with log.open('a', encoding='utf8') as out:
            out.write(marker + 'Runtime Error: C:/UI/AIStartup.lua:696: function expected instead of nil\n'
                      'Runtime Error: Tech.lua:99: unrelated nil\n'
                      '[AIStartup] FinishedGameplayContentConfigure success=true\nLoadGameViewStateDone')

    with patch.object(launcher.boot.time, 'sleep', side_effect=load):
        result = launcher.boot.wait(api, cfg, BOOT, False, 3, 0, tmp_path, seal)
    assert result['phase'] == 'READY' and result['host_requests'] == 1
    assert result['callback_errors'] == ['AIStartup.lua:696: function expected instead of nil']
    seal.assert_called_once()
    with log.open('a', encoding='utf8') as out:
        out.write('\n[AIStartup] PLUS_BOOT=' + OTHER + '\nLoadGameViewStateDone')
    assert launcher.boot.wait(api, cfg, BOOT, False, 3, 0, tmp_path, Mock())['phase'] == 'WRONG_WORLD'
    api.session.assert_called_once()


def test_seal_cannot_overwrite_a_different_boot(tmp_path, monkeypatch):
    path = tmp_path / 'AIStartup.lua'
    monkeypatch.setattr(launcher, 'FE_LUA', path)
    monkeypatch.setattr(launcher, 'PROJ', tmp_path)
    script = launcher.render_lua(dict(launcher.resolve({}), boot=OTHER)).encode('utf8')
    path.write_bytes(script)
    launcher.seal(expected_boot=BOOT)
    assert path.read_bytes() == script

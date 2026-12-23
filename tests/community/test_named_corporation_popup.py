"""No sockets: use Lua 5.3 and the resident dismiss_popup entry point."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from civ_mcp import game_lifecycle as lifecycle


@pytest.fixture
def fake(monkeypatch):
    from civ_mcp import game_launcher
    monkeypatch.setattr(game_launcher, 'dismiss_crash_dialogs', AsyncMock(return_value=[]))
    lua = pytest.importorskip('lupa.lua53').LuaRuntime()
    lua.execute('''
        hidden=false; named='维也纳白石商社'; calls=0; player=0; owner=0; active=false
        ctx='CreateCorporationPopup'; multiplayer=false; hotseat=false
        ContextPtr={GetID=function() return ctx end, IsHidden=function() return hidden end}
        GameConfiguration={IsAnyMultiplayer=function() return multiplayer end, IsHotseat=function() return hotseat end}
        Game={GetLocalPlayer=function() return player end, GetEconomicManager=function()
            return {GetCorporationName=function(_,id,key) assert(id==0 and key==17); return named end} end}
        Players={[0]={IsHuman=function() return true end, IsTurnActive=function() return active end,
            GetCities=function() return {Members=function() return ipairs({1}) end} end}}
        Map={GetCityPlots=function() return {GetPurchasedPlots=function() return {1111} end} end,
            GetPlotByIndex=function(idx) assert(idx==1111); return {GetOwner=function() return owner end,
            GetImprovementType=function() return 56 end, GetResourceType=function() return 17 end} end}
        GameInfo={Improvements={[56]={ImprovementType='IMPROVEMENT_CORPORATION'}}}
        function Close() calls=calls+1; hidden=true end
    ''')
    def execute(index, code):
        assert index == 125
        lines = []
        lua.globals().print = lines.append
        lua.execute(code)
        assert lines.pop() == '---END---'
        return lines
    conn = SimpleNamespace(lua_states={125: 'CreateCorporationPopup'},
                           execute_write=AsyncMock(side_effect=[[], ['CORP_VISIBLE']]),
                           execute_in_state_once=AsyncMock(side_effect=execute),
                           execute_in_state=AsyncMock(return_value=[]))
    return conn, lua


def test_named_close_on_ai_turn_is_local_and_single_shot(fake):
    conn, lua = fake
    assert asyncio.run(lifecycle.dismiss_popup(conn)) == 'Dismissed: CreateCorporationPopup'
    assert '/InGame/CreateCorporationPopup' in conn.execute_write.call_args.args[0]
    assert lua.globals().calls == 1 and lua.globals().hidden
    assert lua.globals().named == '维也纳白石商社'
    conn.execute_in_state_once.assert_awaited_once()
    conn.execute_in_state.assert_not_awaited()
    assert all(token not in lifecycle._CORP_CLOSE for token in ('OnConfirm', 'SetHide', 'RequestPlayerOperation', 'DequeuePopup'))


@pytest.mark.parametrize('setup', ["named=''", "named=' '", 'named=nil', 'owner=1', 'player=-1',
                                   'multiplayer=true', 'hotseat=true', 'hidden=true', "ctx='OtherPopup'",
                                   'Game.GetEconomicManager=nil', 'Close=nil',
                                   'Map.GetCityPlots=function() return nil end'])
def test_invalid_or_pending_decision_is_not_closed(fake, setup):
    conn, lua = fake
    lua.execute(setup)
    assert 'Dismissed:' not in asyncio.run(lifecycle.dismiss_popup(conn))
    assert lua.globals().calls == 0
    conn.execute_in_state.assert_not_awaited()


def test_no_generic_fallback_after_ambiguous_state_or_loss(fake):
    conn, _ = fake
    conn.lua_states[126] = 'CreateCorporationPopup'
    assert 'ambiguous' in asyncio.run(lifecycle.dismiss_popup(conn))
    conn.execute_in_state_once.assert_not_awaited()
    del conn.lua_states[126]
    conn.execute_write.side_effect = [[], ['CORP_VISIBLE', 'EXCL_VISIBLE']]
    conn.execute_in_state_once.side_effect = ConnectionError('OUTCOME_UNKNOWN')
    with pytest.raises(ConnectionError, match='OUTCOME_UNKNOWN'):
        asyncio.run(lifecycle.dismiss_popup(conn))
    conn.execute_in_state_once.assert_awaited_once()
    conn.execute_in_state.assert_not_awaited()


def test_ordinary_scan_never_drains_corporation_popup(fake):
    conn, _ = fake
    conn.execute_write.side_effect = [[], ['EXCL_VISIBLE'], []]
    conn.lua_states[77] = 'NaturalWonderPopup'
    asyncio.run(lifecycle.dismiss_popup(conn))
    conn.execute_in_state_once.assert_not_awaited()
    assert [c.args[0] for c in conn.execute_in_state.call_args_list] == [77]


def test_text_screen_detects_corporation_even_without_ui_probe(fake):
    from civ_mcp.plus import plus_screen

    _, lua = fake
    lua.execute('''
        function ContextPtr:LookUpControl(path)
            if path == '/InGame/CreateCorporationPopup' then return self end
        end
    ''')

    def probe(code, state):
        assert state == 'InGame'
        lines = []
        lua.globals().print = lines.append
        lua.execute(code)
        assert len(lines) == len(plus_screen.POPUP_CONTROLS) + 1
        return lines

    api = SimpleNamespace(session=lambda: {'phase': 'AI_TURN'}, get=lambda _: None, lua=probe)
    result = plus_screen.inspect_screen({}, api)
    assert result['open_popups'] == ['CreateCorporationPopup']
    assert result['read_only'] and not result['image_included']
    lua.execute('hidden=true')
    assert not plus_screen.inspect_screen({}, api)['open_popups']
    assert lua.globals().calls == 0

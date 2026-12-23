"""Use Expanded's real route handlers, with an in-memory Lua world instead of Tuner."""
from contextlib import asynccontextmanager
from pathlib import Path
import json
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
from civ_mcp.plus import civ6_mcp as plus
from civ_mcp.plus.plus_api import Resident,save_json
try:
    from lupa.lua53 import LuaRuntime
    from fastapi.testclient import TestClient
    from civ_mcp.web_api import create_app
except ImportError:
    LuaRuntime=None

BOOT='012345678901234567890123'
RUN='GC_PLUS_'+BOOT


class World:
    gamecore_index=12
    ingame_index=13
    lua_states={12:'GameCore_Tuner',13:'InGame'}
    def __init__(self):
        self.lua=LuaRuntime()
        self.lua.globals().run=RUN
        self.lua.globals().boot=BOOT
        self.lua.execute('''
        turn=71; balance=100; writes=0; hotseat=false; victory=-1
        Game={GetCurrentGameTurn=function()return turn end,GetWinningTeam=function()return victory end,
              GetLocalPlayer=function()return 0 end}
        local cfg={RULESET='RULESET_EXPANSION_2', GAME_SYNC_RANDOM_SEED=101}
        GameConfiguration={GetValue=function(k)
         if k=='GC_NATIVE_RUN' then return run elseif k=='CIV6_PLUS_BOOT' then return boot end
         return cfg[k] end, IsAnyMultiplayer=function()return false end,IsHotseat=function()return hotseat end}
        MapConfiguration={GetValue=function(k)return 654 end}
        PlayerConfigurations={[0]={GetLeaderTypeName=function()return 'LEADER_TRAJAN' end}}
        UI={CanEndTurn=function()return true end, IsInFrontEnd=function()return false end,
            RequestAction=function(a)assert(a==11);turn=turn+1 end}
        ActionTypes={ACTION_ENDTURN=11}
        local yes=function()return true end
        local p={IsTurnActive=yes,IsHuman=yes,IsAlive=yes,GetTeam=function()return 0 end,IsMajor=yes}
        Players={[0]=p};local empty={Members=function()return ipairs({}) end}
        function p:GetTreasury()return self end;function p:GetGoldBalance()return balance end
        function p:ChangeGoldBalance(n) balance=balance+n;writes=writes+1 end
        function p:GetUnits()return empty end;function p:GetCities()return empty end
        ''')

    @asynccontextmanager
    async def exclusive(self):yield
    async def ensure_connected(self):pass
    async def refresh_lua_states(self):pass
    async def execute_in_state_once(self,index,code,timeout):
        lines=[];self.lua.globals()['print']=lines.append
        self.lua.execute(code)
        assert lines.pop()=='---END---'
        return lines


@unittest.skipIf(LuaRuntime is None,'use Expanded venv + local Lua 5.3 fixture')
class Contract(unittest.TestCase):
    def setUp(self):
        self.world=World()
        root=tempfile.TemporaryDirectory();self.addCleanup(root.cleanup)
        api=Resident(root.name,lambda:True)
        client=TestClient(create_app(SimpleNamespace(conn=self.world)),client=('127.0.0.1',9321))
        self.addCleanup(client.close)
        def request(path,payload=None,timeout=25):
            response=client.get(path) if payload is None else client.post(path,json=payload)
            response.raise_for_status()
            return response.json()
        api.request=request
        ctx=patch.object(plus,'API',api);ctx.start();self.addCleanup(ctx.stop)
        self.api=api
        s=api.session(); self.assertEqual(s['phase'],'PLAYER_TURN',s)
        save_json(api.data/'runs'/(RUN+'.json'),s)

    def call(self,name,**args):
        r=plus.handle({'id':1,'method':'tools/call','params':{'name':name,'arguments':args}})['result']
        self.assertFalse(r['isError'],r)
        return json.loads(r['content'][0]['text'])

    def test_fogged_siege_no_city_lookup(self):
        self.world.lua.execute('''
        local plot={GetX=function()return 26 end, GetY=function()return 16 end}
        Map={GetGridSize=function()return 60,40 end,GetPlot=function()return plot end}
        PlayersVisibility={[0]={IsVisible=function()return false end,IsRevealed=function()return true end}}
        Cities={GetCityInPlot=function() writes=writes+1;error('unsafe city read') end}
        ''')
        result=self.call('get_siege_panel',x=26,y=16)
        self.assertEqual(result['status'],'revealed_fog')
        self.assertIsNone(result['city'])
        self.assertIsNone(result['attack_candidates'])
        self.assertEqual(self.world.lua.eval('writes'),0)

    def test_terminal_session(self):
        self.world.lua.execute('''
        Game.GetWinningTeam=function()return 0,2 end
        GameInfo={Victories=function() local done=false;return function()
          if not done then done=true;return {Index=2,VictoryType='VICTORY_CONQUEST'} end
        end end}
        ''')
        state=self.call('get_session_state')
        self.assertEqual([state[k] for k in ('phase','outcome','winningTeam','victoryIndex','victoryType')],
                         ['GAME_OVER','VICTORY',0,2,'VICTORY_CONQUEST'])

    def test_preflight_watch_apply_diff(self):
        before=self.call('watch_effect',scope='empire')['snapshot_id']
        plan=self.call('lab_prepare',run=RUN,steps=[dict(action='gold',amount=1000)])
        self.assertEqual(self.world.lua.eval('writes'),0)
        receipt=self.call('lab_apply',run=RUN,plan_id=plan['plan_id'],confirm=True)
        self.assertEqual(receipt['status'],'OBSERVED')
        self.assertEqual(self.world.lua.eval('writes'),1)
        changes=self.call('compare_state',before=before)
        self.assertEqual(changes['after']['state']['empire']['gold'],1100)
        self.assertFalse(changes['causality_verified'])
        self.assertEqual(self.call('resume_test_run',run=RUN,turn=71)['unresolved_plans'],[])

    def test_hotseat_guard(self):
        self.world.lua.execute('hotseat=true')
        with self.assertRaises(ValueError): self.api.require_lab(RUN)
        self.assertEqual(self.world.lua.eval('writes'),0)

    def test_lenses(self):
        self.world.lua.execute('''local p=Players[0];function p:GetStats()return self end
        function p:GetScienceVictoryPoints()return 33 end
        function p:GetScienceVictoryPointsPerTurn()return 4 end
        function p:GetScienceVictoryPointsTotalNeeded()return 50 end
        function p:GetUnits()return {Members=function()return ipairs({{GetID=function()return 999 end,
        GetMovesRemaining=function()return 1 end, GetX=function()return 1 end,GetY=function()return 3 end}})end}end
        GameInfo={UnitCommands=function()return function()end end,UnitOperations=function()return function()end end}
        ''')
        self.assertEqual(self.call('get_space_race_details')['data']['players']['0']['eta_if_unchanged'],5)
        self.assertIsNone(self.call('get_climate_state')['data']['TemperatureChange'])
        self.assertEqual(self.call('get_great_works')['data']['unknown_buildings'],0)
        self.assertFalse(self.call('get_legal_actions',unit_id=999)['data']['target_validated'])

    def test_turn_then_win(self):
        with patch('civ_mcp.plus.plus_lab.time.sleep'):
            out=self.call('lab_advance',run=RUN,turn=71,count=2,confirm=True)
        self.assertEqual(out['completed'],2)
        self.world.lua.execute('victory=0')
        self.assertEqual(self.call('get_session_state')['outcome'],'VICTORY')

    def test_world_swapped_after_preflight(self):
        self.api.require_lab(RUN)
        self.world.lua.execute('run="GC_DIFFERENT"')
        with self.assertRaises(Exception): self.api.lua('writes=writes+1',run=RUN)
        self.assertEqual(self.world.lua.eval('writes'),0)

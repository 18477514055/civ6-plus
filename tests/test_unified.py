"""Exercise actual SDK calls on an in-memory Civ game and on air-gapped stdio."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()


def test_unified_world(tmp_path, monkeypatch):
    from plus.test_play_bridge import BOOT, SCENE, World
    from plus.test_play_heritage import _HERITAGE_FIXTURE
    from civ_mcp.plus import civ6_mcp as plus
    from civ_mcp.web_api import create_app
    from civ_mcp.server import mcp
    from civ_mcp.lua.map import build_district_advisor_query, parse_district_advisor_response
    w=World()
    w.lua.execute(SCENE)
    w.lua.execute('oldGame,oldPlayers=Game,Players')
    w.lua.execute(_HERITAGE_FIXTURE)
    w.lua.execute('''
        Game,Players=oldGame,oldPlayers
        GameInfo.Units[1]={UnitType='UNIT_SETTLER'}
        for _,c in Players[0]:GetCities():Members() do
          function c:GetX()return 4 end; function c:GetY()return 5 end
          function c:GetPopulation()return 3 end; function c:CanProduce()return true end
        end
        PlayersVisibility={[0]={IsRevealed=function()return true end,IsVisible=function(self,x,y)return x<6 end}}
        MapLayers={ANY=1};Units={GetUnitsInPlotLayerID=function()return {} end}
        Cities={GetCityInPlot=function()end}; GameInfo.Districts.DISTRICT_HARBOR={Hash=23,Index=7}
        CityOperationResults={PLOTS=17};CityOperationTypes.PARAM_DISTRICT_TYPE=9
        CityManager.GetOperationTargets=function(c,op,params)assert(params[9]==23);return {[17]={1,1,2},[18]={3}}end
        local neg=function()return -1 end
        local plot={GetTerrainType=function()return 0 end,GetFeatureType=neg,IsWater=function()return true end,
          GetRouteType=neg,GetOwner=neg,GetImprovementType=neg,GetResourceType=neg,GetDistrictType=neg,
          IsRiver=function()return false end,GetX=function()return 4 end,GetY=function()return 5 end,
          GetIndex=function()return 1 end, GetAdjacencyYield=function(self,p,c,d,y)
            assert(p==0 and c==65537 and d==7);if y==2 then return 4 elseif y==0 then return 1 else return 0 end end}
        Map.GetPlotByIndex=function(i)assert(i~=3);if i==1 then return plot end;return {GetX=function()return 7 end,GetY=plot.GetY}end
        Map.GetPlot=function()return plot end;Map.GetGridSize=function()return 8,8 end
        Map.GetPlotDistance=function()return 1 end
        GameInfo.Yields={};for i,k in ipairs({'FOOD','PRODUCTION','GOLD','SCIENCE','CULTURE','FAITH'}) do GameInfo.Yields['YIELD_'..k]={Index=i-1} end
        GameInfo.Terrains={[0]={Name='Coast'}}
    ''')
    monkeypatch.setattr(plus.API,'running',lambda:True)
    monkeypatch.setattr(plus.API,'data',tmp_path)
    async def run():
        plus.API.bind(create_app(SimpleNamespace(conn=w)))
        async def call(tool,**kw):
            reply=await mcp.call_tool(tool,kw)
            assert not reply.isError, reply.content[0].text
            return json.loads(reply.content[0].text)
        try:
            assert (await call('get_session_state'))['boot']==BOOT
            assert (await call('advisor_profile'))['kit']['leader']['type']=='LEADER_CUSTOM_A'
            turn=await call('advisor_turn')
            assert turn['turn']==71 and turn['overview']['gold']==100 and not turn['profile']['matched']
            assert turn['review']['status']=='baseline_missing'
            assert (await call('get_turn_brief'))['persisted']
            assert turn['uniques']['unique_units'] and any(j['tool']=='advisor_expansion' for j in turn['agenda'])
            await call('advisor_plan',op='add',boot=BOOT,turn=71,task_id='check',title='核对占领忠诚',due=72)
            assert (await mcp.call_tool('advisor_plan',dict(op='add',boot='a'*24,turn=71))).isError
            assert (await mcp.call_tool('advisor_plan',dict(op='add',turn=71))).isError
            assert (await mcp.call_tool('advisor_plan',dict(op='add',boot=BOOT,turn=70))).isError
            r=await mcp.call_tool('get_map_view',{})
            assert not r.isError and r.content[1].data.startswith('iVBOR'),r.content[0].text[:300]
            lua=build_district_advisor_query(65537,'DISTRICT_HARBOR')
            lines=await w.execute_in_state_once(13,lua,10)
            places=parse_district_advisor_response(lines)
            assert len(places)==1 and places[0].adjacency=={'gold':4,'food':1}
            pre=await call('preview_play_action',boot=BOOT,turn=71,action='rename_city',params={'city_id':65537,'name':'西城'})
            assert w.lua.globals().writes==0
            sent=await call('execute_play_action',ticket=pre['ticket'],confirm=True)
            assert sent['after']['name']=='西城'
            assert (await call('get_play_receipt',ticket=pre['ticket']))==sent
            assert (await call('execute_play_action',ticket=pre['ticket'],confirm=True))['duplicate']
            w.lua.execute('turn=72;balance=84')
            turn=await call('advisor_turn',since=71)
            assert turn['review']['deltas']['gold']==-16
            assert turn['pending']['due_now']==1 and any(j['tool']=='advisor_plan' for j in turn['agenda'])
            assert w.lua.globals().writes==1
        finally:
            plus.API.unbind()
    asyncio.run(run())


# The installed-wheel path uses -I, a blank cwd, and no source injection.
GUARD = '''
import sys,os,runpy,socket
from pathlib import Path
def audit(event, args):
    if event in {'socket.connect','socket.bind','socket.getaddrinfo'}:
        # Windows asyncio constructs its own wakeup pipe with a private socketpair.
        frame=sys._getframe(1)
        if frame.f_code.co_filename==socket.__file__ and frame.f_code.co_name=='_fallback_socketpair' and args[1][0] in ('127.0.0.1','::1') and args[1][1] not in (4318,4319,8000):
            return
        Path('unexpected_network').write_text(event)
        raise RuntimeError('network forbidden')
sys.addaudithook(audit)
import asyncio
async def no_connection(*args,**kwargs):
    Path('unexpected_network').write_text('asyncio connection attempted')
    raise AssertionError('network forbidden')
asyncio.BaseEventLoop.create_connection=no_connection
asyncio.open_connection=no_connection
if sys.platform=='win32':
    import asyncio.windows_events
    asyncio.windows_events.IocpProactor.connect=no_connection
if len(sys.argv)>1:sys.path.insert(0,sys.argv.pop())
import civ_mcp
Path('loaded').write_text(str(civ_mcp.__file__),encoding='utf8')
# A blank game directory does not isolate tasklist/pgrep. Model an offline
# desktop in this disposable child; the socket and asyncio guards stay armed.
from civ_mcp import game_launcher
from civ_mcp.plus import civ6_mcp as launcher
game_launcher.is_game_running = lambda: False
launcher._game_pids = lambda: []
runpy.run_module('civ_mcp',run_name='__main__')
'''


async def probe(root, python, source=False):
    env={'CIV6PLUS_'+key:str(root/key) for key in ['HOME','ARCHIVE','LOCAL_DIR','USER_DIR','GAME_DIR','SETTINGS','MODEL_DIR']}
    env.update(CIV_MCP_WEB_PORT='not-a-port', CIV6PLUS_DASHBOARD='0', CIV6PLUS_ALLOW_AUTOBOOT='0',
               USERPROFILE=str(root), HOME=str(root), LOCALAPPDATA=str(root))
    source_args=[str(Path(__file__).resolve().parents[1]/'src')] if source else []
    params=StdioServerParameters(command=str(python),args=['-I','-B','-X','utf8','-c',GUARD,*source_args],env=env,cwd=str(root))
    async with stdio_client(params) as streams,ClientSession(*streams) as session:
        info=(await session.initialize()).serverInfo
        assert info.name=='civ6 plus' and info.version=='2.0.0'
        tools=(await session.list_tools()).tools
        names={t.name for t in tools}
        assert len(names)==len(tools)==170
        assert {'advisor_royal_society','advisor_great_person','advisor_production_switch',
                'advisor_field_review'} <= names
        from jsonschema import Draft202012Validator
        for item in tools:
            Draft202012Validator.check_schema(item.inputSchema)
        # Updated for Lab 2.0 (lab_scenario + extended lab_prepare + async civ6_start_game).
        legacy={t.name:t.inputSchema for t in tools if not t.name.startswith('advisor_') and t.name not in ('ai_play_mode','get_omniscient_map')}
        assert fingerprint(legacy)=='f706cd940de5de111051ecc52cb6a201ccd4c09ce7df77059587d68f7bd16197'
        async def call(name,**args):
            result=await session.call_tool(name,args)
            assert not result.isError,result.content[0].text
            return result.content[0].text
        assert 'in-process ASGI' in await call('civ6_status')
        assert json.loads(await call('ai_play_mode'))['perspective']=='player'
        for tool,args in [('get_omniscient_map',{}),('run_lua',{'code':'print(1)'}),('lab_catalog',{}),('lab_scenario',{'mode':'list'}),
                          ('get_map_view',{'perspective':'replay'}),('get_turn_brief',{'perspective':'developer'})]:
            refused=await session.call_tool(tool,args)
            assert refused.isError and 'PLAYER_VIEW' in refused.content[0].text
        assert 'No saves found' in await call('list_saves')
        assert len(json.loads(await call('civ6_preset',action='list'))['presets'])>=4
        assert json.loads(await call('start_standard_game'))['phase']=='PREVIEW'
        units=json.loads(await call('unit_order_catalog'))['actions']
        play=json.loads(await call('play_action_catalog'))['actions']
        assert len(units)==41 and len(play)==59
        assert fingerprint({k:[v['group'],v['params']] for k,v in play.items()})=='6fbe86554bcb9b5c8cd7310b6abb9172cabdf63c30516ee963db8f171d24a276'
        assert fingerprint(units)=='8788e8ddc13e8e21181d33ba6bdf4ef89e606a4271aadccae14f3ea09f2cdd68'
        status=json.loads(await call('advisor_status'))
        assert len(status['tools'])==17 and not status['embedding_configured'] and status['cards']>=527
        assert json.loads(await call('advisor_profile',leader='LEADER_TRAJAN'))['matched']
        assert json.loads(await call('advisor_search',query='攻城',semantic=True))['mode']=='local'
        assert json.loads(await call('advisor_search',query='mode-heroes'))['mode']=='exact'
        assert json.loads(await call('advisor_wonder',candidates=[dict(name='A',city='B',production_remaining=90,production_per_turn=6,prerequisites_met=True)]))['ok']
        assert json.loads(await call('advisor_religion',player={'can_found_religion':False},prophet={'our_points':0,'our_points_per_turn':0,'cost_points':60}))['ok']
        result=json.loads(await call('advisor_campaign',attacker={'units':[dict(name='Bow',power=20,can_capture=False,arrival_turn=0,city_damage_per_turn=14,wall_damage_per_turn=0)]},defender=dict(city_hp=189,walls_hp=0,garrison_power=25,city_regen_per_turn=20)))
        assert result['result']['recommendation']['choice']=='withdraw'
        assert (await session.call_tool('advisor_plan',{'op':'done'})).isError
        assert (await session.call_tool('advisor_search',{'query':'城','limit':999})).isError
    loaded=(root/'loaded').read_text(encoding='utf8')
    assert source or 'site-packages' in loaded,loaded
    assert not (root/'unexpected_network').exists()
    return tools


def test_stdio_source(tmp_path):
    from civ_mcp.server import mcp
    items=asyncio.run(probe(tmp_path,sys.executable,True))
    assert {i.name:i.inputSchema for i in items}=={t.name:t.inputSchema for t in asyncio.run(mcp.list_tools())}


def test_index_refers_to_the_listed_file(monkeypatch):
    from civ_mcp import game_lifecycle as games
    conn=SimpleNamespace(is_connected=False)
    entries=[]
    monkeypatch.setattr(games,'_save_entries',lambda:list(entries))
    loads=[]
    async def load(c,name):
        assert c is conn
        loads.append(name)
        return 'OK'
    monkeypatch.setattr(games,'load_game_save',load)
    async def run():
        assert 'No saves' in await games.list_saves(conn)
        entries.append((1,'A.Civ6Save'))
        assert '1. A' in await games.list_saves(conn)
        entries.insert(0,(2,'B.Civ6Save'))
        assert await games.load_save(conn,1)=='OK' and loads==['A']
        assert (await games.load_save(conn,1)).startswith('Error')
        await games.list_saves(conn)
        entries[0]=(3,'B.Civ6Save')
        assert (await games.load_save(conn,1)).startswith('Error') and loads==['A']
    asyncio.run(run())


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as d:
        tools=asyncio.run(probe(Path(d),Path(sys.argv[1]).resolve()))
        print('installed stdio OK:',len(tools),'tools; no network; source not on server path')

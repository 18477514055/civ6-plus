"""No desktop or live connection: exercise actual generated front end and InGame probe."""
import sys
from pathlib import Path
from unittest.mock import Mock
import threading
import pytest

from civ_mcp.plus import civ6_mcp as m, plus_api as api, plus_modes as modes

BOOT='a'*24


def test_preset():
    s=m.resolve({'leader':'LEADER_TRAJAN'},modes.PRESET)
    assert len(s['players'])==8 and sum(p['human'] for p in s['players'])==1
    assert s['game']['CityStateCount']==12 and s['game']['Realism']==4
    assert s['map']['MapSize']=='MAPSIZE_STANDARD' and s['game']['GameSpeeds']=='GAMESPEED_STANDARD'
    assert s['players'][0]['leader']=='LEADER_TRAJAN'
    assert m.resolve(None,modes.PRESET)['players'][0]['leader']=='RANDOM'
    assert m.resolve(s)==s and not any(k in m.resolve({})['game'] for k in modes.MODES)
    assert modes.PRESET in m.DISPATCH['civ6_preset']({'action':'list'})['presets']


@pytest.mark.parametrize('key',list(modes.MODES))
def test_bool_only(key):
    assert m.resolve({'game':{key:True}})['game'][key] is True
    with pytest.raises(ValueError):m.resolve({'game':{key:'true'}})
    with pytest.raises(ValueError):m.resolve({'game':{key:False}},modes.PRESET)


@pytest.mark.parametrize('patch',[{'game':{'Realism':1}},{'game':{'NoBarbarians':1}},
    {'game':{'Ruleset':'RULESET_STANDARD'}},{'game':{'CityStateCount':3}},
    {'map':{'MapSize':'MAPSIZE_LARGE'}},{'game':{'GameSpeeds':'GAMESPEED_QUICK'}},
    {'leader':'LEADER_X";bad()'},{'leader':'RANDOM','players':[{},{}]}])
def test_conflicts(patch):
    with pytest.raises(ValueError):m.resolve(patch,modes.PRESET)


def fake_game(drop=False):
    lua=pytest.importorskip('lupa.lua53').LuaRuntime()
    lines=[];lua.globals().print=lines.append;lua.globals().drop=drop
    lua.execute('''
    function noop()end
    Events={SystemUpdateUI={Add=function(f)tick=f end},FinishedGameplayContentConfigure={Add=noop},
            LoadGameViewStateDone={Add=noop},SetGameEntryMethod=noop}
    DB={MakeHash=function(x)return x end}
    local function config()
      local v={};return setmetatable({SetValue=function(k,x) if not (drop and k=='GAMEMODE_HEROES') then v[k]=x end end,
      GetValue=function(k)return v[k] end},{__index=function()return noop end})
    end
    GameConfiguration=config();MapConfiguration=config();PlayerConfigurations={}
    function GameConfiguration.GetGameSpeedType()return 1 end
    function GameConfiguration.SetParticipatingPlayerCount(n)count=n end
    function GameConfiguration.GetParticipatingPlayerCount()return count end
    for i=0,7 do local pc=config();PlayerConfigurations[i]=pc
      function pc:SetLeaderTypeName(l) self.l=l end;function pc:GetLeaderTypeName()return self.l end end
    LeaderRandomPoolTypes={};SlotStatus={};hosted=0
    Network={IsInSession=function()return false end,BroadcastGameConfig=noop,HostGame=function()hosted=hosted+1 end}
    ServerType={SERVER_TYPE_NONE=1};Game={GetLocalPlayer=function()return 0 end,GetCurrentGameTurn=function()return 1 end}
    Map={GetMapSize=function()return 2 end}; Players={[0]={IsHuman=function()return true end}}
    PlayerManager={GetWasEverAliveMajors=function()return {1,2,3,4,5,6,7,8} end,
                   GetAliveMinors=function()return {1,2,3,4,5,6,7,8,9,10,11,12} end}
    GameInfo={GameSpeeds={[1]={GameSpeedType='GAMESPEED_STANDARD'}},Maps={[2]={MapSizeType='MAPSIZE_STANDARD'}}}
    GameCapabilities={HasCapability=function(k)return true end}
    function GameConfiguration.IsHotseat()return false end;function GameConfiguration.IsAnyMultiplayer()return false end
    ''')
    cfg=m.resolve({'leader':'LEADER_TEST','gameSeed':44,'mapSeed':33},modes.PRESET)
    lua.execute(m.render_lua(dict(cfg,boot=BOOT)));lua.execute('tick();tick()')
    if drop:
        assert lua.globals().hosted==0 and any('mode readback mismatch' in l for l in lines)
        return
    assert lua.globals().hosted==1,lines
    assert lua.eval("#GameConfiguration.GetValue('GAMEMODES_ENABLED_NAMES')")==8
    lua.execute(api.UI)
    return cfg,dict(api.fields(lines),phase='PLAYER_TURN',canAct=True)


def test_end_to_end(tmp_path):
    fake_game(True)
    cfg,s=fake_game()
    assert m.boot.verify(s,cfg,BOOT,False)=={}
    for k in (*modes.MODES,'minorCount','majorCount','gameSpeed','mapSize','mapScript','cityStateCount','realism','leader'):
        changed=dict(s);changed[k]=False if k in modes.MODES else 'wrong'
        assert k in m.boot.verify(changed,cfg,BOOT,False)
    (tmp_path/'Lua.log').write_text('[AIStartup] PLUS_BOOT='+BOOT+'\n[AIStartup] 已请求开局\nLoadGameViewStateDone',encoding='utf8')
    mod=tmp_path/'Modding.log';mod.write_text('Finished Apply Settings')
    resident=Mock();resident.session.return_value=s
    def check():return m.boot.wait(resident,cfg,BOOT,False,3,0,tmp_path,Mock())
    assert check()['phase']=='MODE_UNVERIFIED'
    mod.write_text('Finished Apply Settings\n'+''.join(f'UpdateDatabase - Loading Data/{v[2]}\n' for v in modes.MODES.values()))
    assert check()['phase']=='READY'
    old=m.boot.log_baseline(mod)
    mod.write_bytes(old+b'\nFinished Apply Settings')
    assert m.boot.wait(resident,cfg,BOOT,False,3,0,tmp_path,Mock(),old)['phase']=='MODE_UNVERIFIED'
    assert 'minorCount' in m.boot.verify(dict(s,minorCount=None),cfg,BOOT,False)
    assert 'mapScript' in m.boot.verify(dict(s,mapScript=42),cfg,BOOT,False)
    for cap in modes.CAPABILITIES.values():
        assert cap in m.boot.verify(dict(s,**{cap:False}),cfg,BOOT,False)
    s.pop('CAPABILITY_HEROES');assert check()['phase']=='MODE_UNVERIFIED'


def test_same_boot_receipt_only(monkeypatch):
    _,s=fake_game();monkeypatch.setattr(m,'API',Mock(session=lambda:s))
    monkeypatch.setattr(m,'_starts',{'token':dict(phase='READY',session=dict(s,modeDatabaseLoads=dict.fromkeys(modes.MODES,True)))})
    assert len(m.enabled_modes({})['verified_live'])==8
    assert all(m.enabled_modes({})['modeDatabaseLoads'].values())
    s['boot']='b'*24;assert m.enabled_modes({})['modeDatabaseLoads'] is None


def test_single_start(monkeypatch):
    gate=threading.Event(); api=Mock(play_ready=True,levy_ready=True)
    monkeypatch.setattr(m,'API',api);monkeypatch.setattr(m,'_game_running',lambda:False)
    monkeypatch.setattr(m.plus_mode,'require_developer',lambda p:None);monkeypatch.setattr(modes,'preflight',lambda *a:None)
    called=Mock(side_effect=lambda *a,**kw: (gate.wait(2),{'phase':'READY'})[1]);monkeypatch.setattr(m,'start_game',called)
    assert m.standard_start({})['phase']=='PREVIEW';called.assert_not_called()
    result=m.standard_start({'confirm':True});ticket=result['ticket']
    try:
        assert result['phase']=='STARTING'
        with pytest.raises(ValueError):m.standard_start({'confirm':True})
        assert m.standard_start({'ticket':ticket})['phase']=='STARTING'
        assert m.handle({'id':1,'method':'tools/call','params':{'name':'civ6_seal'}})['result']['isError']
    finally:gate.set()
    assert m._start_lock.acquire(timeout=3);m._start_lock.release()
    assert m.standard_start({'ticket':ticket})['phase']=='READY'
    called.assert_called_once()

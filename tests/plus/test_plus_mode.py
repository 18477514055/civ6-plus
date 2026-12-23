import sys
from pathlib import Path
from unittest.mock import Mock, patch
import pytest

from civ_mcp.plus import civ6_mcp as m, plus_mode as mode

RAW=b'\xef\xbb\xbf[Debug]\r\n;EnableTuner 0\r\n  EnableTuner\t1 ; on\r\nEnableDebugMenu 1\r\n[Other]\nEnableTuner 1\n\xff'

@pytest.fixture
def config(tmp_path,monkeypatch):
    p=tmp_path/'AppOptions.txt'
    p.write_bytes(RAW)
    monkeypatch.setattr(m,'LOGS',tmp_path/'Logs')
    monkeypatch.setattr(m,'DATA',tmp_path/'data')
    monkeypatch.setattr(m,'_game_running',lambda:False)
    monkeypatch.setattr(m,'_startup_asleep',lambda:True)
    return p

def test_switch(config):
    call=m.DISPATCH['civ6_game_mode']
    assert call({})['mode']=='developer'
    assert call({'mode':'normal'})['preview'] and not m.DATA.exists()
    r=call(dict(mode='正常游戏模式',confirm=True))
    assert r['changed'] and Path(r['backup']).read_bytes()==RAW
    assert config.read_bytes()==RAW.replace(b'\t1',b'\t0').replace(b'Menu 1',b'Menu 0')
    assert not call(dict(mode='normal',confirm=True))['changed']
    with pytest.raises(ValueError,match='开发者'):m.start_game({})
    with pytest.raises(ValueError,match='开发者'):m.set_start({'enabled':True})
    assert call(dict(mode='developer',confirm=True))['changed'] and config.read_bytes()==RAW

@pytest.mark.parametrize('bad',[RAW+ b'\n[Debug]',RAW.replace(b'Menu 1',b'Menu 2'),RAW.replace(b'Menu 1',b'Menu 1\nEnableTuner 0'),b'[Debug]\nEnableTuner 1'])
def test_ambiguous(config,bad):
    config.write_bytes(bad)
    with pytest.raises(ValueError):m.game_mode(dict(mode='normal',confirm=True))
    assert config.read_bytes()==bad

def test_closed(config):
    for key,value in [('_game_running',True),('_startup_asleep',False)]:
        with patch.object(m,key,return_value=value),pytest.raises(ValueError):m.game_mode(dict(mode='normal',confirm=True))
    with patch.object(m,'_game_running',side_effect=[False,False,True]),pytest.raises(ValueError):m.game_mode(dict(mode='normal',confirm=True))
    with patch.object(mode.plus_boot,'backup',side_effect=IOError),pytest.raises(IOError):m.game_mode(dict(mode='normal',confirm=True))
    for args in [dict(mode='normal',confirm=1),dict(mode='normal',confirm=True,path='x')]:
        with pytest.raises(ValueError):m.game_mode(args)
    assert config.read_bytes()==RAW

def test_pids():
    with patch.object(m.subprocess,'run',return_value=Mock(stdout='"CivilizationVI.exe","8"\n"CivilizationVI_DX12.exe","9"\n"Other.exe","3"')):
        assert m._game_pids()==[8,9]

def test_pids_retries_transient_tasklist_error():
    err=m.subprocess.CalledProcessError(1,['tasklist','/FO','CSV','/NH'])
    ok=Mock(stdout='"CivilizationVI_DX12.exe","28296"\n"Other.exe","3"')
    with patch.object(m.subprocess,'run',side_effect=[err,ok]) as run_mock, patch('time.sleep'):
        assert m._game_pids()==[28296]
    assert run_mock.call_count==2
    with patch.object(m.subprocess,'run',side_effect=[err,err,err]), patch('time.sleep'):
        with pytest.raises(m.subprocess.CalledProcessError):
            m._game_pids()

def test_disk_failure_and_mixed(config):
    mixed=RAW.replace(b'Menu 1',b'Menu 0')
    config.write_bytes(mixed)
    assert m.game_mode({})['mode']=='mixed'
    with patch.object(mode.os,'replace',side_effect=PermissionError),pytest.raises(PermissionError):
        m.game_mode(dict(mode='normal',confirm=True))
    assert config.read_bytes()==mixed
    assert set(config.parent.iterdir())=={config,m.DATA}

def test_concurrent_change_not_overwritten(config):
    def change(*args):
        config.write_bytes(RAW+b'\nOther 8')
        return RAW
    with patch.object(mode.plus_boot,'backup',side_effect=change),pytest.raises(RuntimeError):
        m.game_mode(dict(mode='normal',confirm=True))
    assert config.read_bytes()==RAW+b'\nOther 8'

def test_seal_after_request(tmp_path):
    log=tmp_path/'Lua.log'; marker='[AIStartup] PLUS_BOOT=x\n'
    log.write_text(marker,encoding='utf8')
    seal=Mock()
    def tick(_):
        seal.assert_not_called()
        log.write_text(marker+'[AIStartup] 已请求开局\n'+marker+'LoadGameViewStateDone',encoding='utf8')
    (tmp_path/'Modding.log').write_text('Finished Apply Settings')
    cfg=m.resolve({})
    world=dict(run='0',boot='x',player=0,ruleset=cfg['game']['Ruleset'],turn=1,leader=cfg['players'][0]['leader'],
               gameSeed=1,mapSeed=2,phase='PLAYER_TURN',canAct=True)
    api=Mock();api.session.return_value=world
    with patch.object(m.boot.time,'sleep',side_effect=tick):
        assert m.boot.wait(api,cfg,'x',False,2,0,tmp_path,seal)['phase']=='READY'
    seal.assert_called_once()
    assert m.boot.verify(dict(world,run='GC_PLUS_x'),cfg,'x',False)
    log.write_text(marker+'[AIStartup] 已请求开局\n'*2,encoding='utf8')
    assert m.boot.wait(api,cfg,'x',False,2,0,tmp_path,Mock())['phase']=='REPEATED_BOOT'

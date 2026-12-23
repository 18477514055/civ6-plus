"""No live Tuner, desktop input or game files. Run from project or via discovery."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
from civ_mcp.plus import civ6_mcp as m, plus_api as a, plus_lab as lab, plus_mods as mods
try:
    from lupa.lua53 import LuaRuntime
except ImportError:
    LuaRuntime=None

TOKEN='a123456789abcdefabcdefab'
RUN='GC_PLUS_'+TOKEN
WORLD=dict(boot=TOKEN,run=RUN,leader='LEADER_TRAJAN',gameSeed=222,mapSeed=333,
           player=0,turn=71,phase='PLAYER_TURN',canAct=True,canEndTurn=True,human=True,
           hotseat=False,multiplayer=False,ruleset='RULESET_EXPANSION_2')


class Temp(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)
        self.api=a.Resident(self.root,lambda:True)
        self.world=WORLD.copy()
        self.api.session=lambda:self.world.copy()
        self.api.lua=Mock(return_value=['BEFORE|10','AFTER|20'])
        self.api.preflight=Mock()
        a.save_json(self.root/'runs'/(RUN+'.json'),WORLD)


class Boot(Temp):
    def setUp(self):
        super().setUp()
        p=self.root
        opts=dict(PROJ=p,DATA=p/'data',LAST_CFG=p/'data/last.json',FE_XML=p/'FrontEnd.xml',
                  FE_BAK=p/'bak',FE_LUA=p/'AIStartup.lua',FE_DIR=p,LOGS=p,EXE_DX12=p/'test.exe',
                  _game_running=lambda:False,API=self.api,MODS_DST=p/'mods',_options_path=lambda:p/'AppOptions.txt')
        ctx=patch.multiple(m,**opts);ctx.start();self.addCleanup(ctx.stop)
        m._options_path().write_bytes(b'[Debug]\nEnableTuner 1\nEnableDebugMenu 1\n')
        m.EXE_DX12.touch()
        self.original=b'\xef\xbb\xbf<Root>\r\n\t<LuaContext ID="MainMenu" />\r\n</Root>\r\n'
        m.FE_XML.write_bytes(self.original)
        m.install()

    def run_boot(self, text, mod='Finished Apply Settings', **kw):
        def launch(*args,**kwargs):
            (self.root/'Lua.log').write_text('[AIStartup] PLUS_BOOT='+TOKEN+'\n[AIStartup] '+text,encoding='utf8')
            (self.root/'Modding.log').write_text(mod,encoding='utf8')
        with patch.object(m.subprocess,'Popen',side_effect=launch),patch.object(m.secrets,'token_hex',return_value=TOKEN):
            result=m.start_game({'gameSeed':222,'mapSeed':333,**kw},timeout=2,lab=True)
        self.assertIn('enabled = false',m.FE_LUA.read_text(encoding='utf8'))
        self.assertEqual(m.FE_LUA.read_bytes(),(self.root/'UI/AIStartup.lua').read_bytes())
        return result['phase']

    def test_late_era(self):
        self.assertEqual(self.run_boot('已请求开局\nLoadScreen: OnLoadGameViewStateDone'),'READY')

    def test_seed_mismatch(self):
        self.world['mapSeed']=444
        self.assertEqual(self.run_boot('已请求开局\nLoadScreen: OnLoadGameViewStateDone'),'WRONG_WORLD')

    def test_rollback(self):
        self.assertEqual(self.run_boot('已请求开局','complete rollback to vanilla'),'DATABASE_ROLLBACK')

    def test_expired(self): self.assertEqual(self.run_boot('超出 120 秒时间窗，放弃本次自动开局'),'EXPIRED')
    def test_apply_failed(self): self.assertEqual(self.run_boot('!! apply 出错'),'CONFIG_FAILED')
    def test_dry(self): self.assertEqual(self.run_boot('只写参数，不调用 HostGame',dryRun=True),'DRY_RUN')

    def test_stale_or_requested(self):
        log=self.root/'Lua.log'
        for old,phase in [(True,'LOAD_TIMEOUT'),(False,'HOST_REQUESTED')]:
            log.write_text('[AIStartup] PLUS_BOOT='+('old' if old else TOKEN)+'\n[AIStartup] 已请求开局',encoding='utf8')
            with patch.object(m.time,'monotonic',side_effect=[0,0,2,3]):
                out=m.boot.wait(self.api,{},TOKEN,True,1,0,self.root,Mock()) if old else m.boot.wait(self.api,{'dryRun':False},TOKEN,True,1,0,self.root,Mock())
            self.assertEqual(out['phase'],phase)
            self.assertTrue(m.reply('civ6_start_game',out)['isError'])

    def test_crash_still_seals(self):
        with patch.object(m.subprocess,'Popen',side_effect=OSError),self.assertRaises(OSError): m.start_game({})
        self.assertIn(b'enabled = false',m.FE_LUA.read_bytes())

    def test_install_and_uninstall_bytes(self):
        m.uninstall(); self.assertEqual(m.FE_XML.read_bytes(),self.original)

    def test_no_overwrite_after_update(self):
        m.FE_XML.write_bytes(m.FE_XML.read_bytes()+b'\nnew')
        with self.assertRaises(ValueError):m.uninstall()
        self.assertTrue(m.FE_XML.read_bytes().endswith(b'new'))

    def test_last_and_named(self):
        m.set_start({'gameSeed':11,'mapSeed':99})
        self.assertEqual(m.resolve()['gameSeed'],11)
        self.assertIsNone(m.resolve({})['gameSeed'])
        m.DISPATCH['civ6_preset']({'action':'save','name':'基尔瓦'})
        self.assertEqual(m.resolve({'gameSeed':12},'基尔瓦')['mapSeed'],99)
        with self.assertRaises(ValueError): m.resolve({},'../outside')
        for cfg in [{'game':{'bad':1}},{'mapSeed':True},{'players':[{}]}, {'run':RUN}]:
            with self.assertRaises(ValueError): m.resolve(cfg)


class Safety(Temp):
    def plan(self):
        return lab.dispatch('lab_prepare',{'run':RUN,'steps':[{'action':'gold','amount':10}]},self.api)['plan_id']
    def apply(self,token):
        return lab.dispatch('lab_apply',dict(run=RUN,plan_id=token,confirm=True),self.api)

    def test_once(self):
        token=self.plan();self.api.lua.assert_not_called()
        self.assertEqual(self.apply(token)['status'],'OBSERVED')
        with self.assertRaises(ValueError): self.apply(token)
        self.assertEqual(self.api.lua.call_count,1)
        self.assertEqual(self.api.lua.call_args.kwargs,{'run':RUN})

    def test_failure_not_replayed(self):
        token=self.plan();self.api.lua.side_effect=TimeoutError()
        self.assertEqual(self.apply(token)['status'],'OUTCOME_UNKNOWN')
        with self.assertRaises(ValueError): self.apply(token)
        self.assertEqual(self.api.lua.call_count,1)

    def test_reject_wrong_world(self):
        token=self.plan()
        for k,bad in [('run',None),('boot','wrong'),('turn',72),('player',1),('leader','X'),('gameSeed',21),('hotseat',True),('multiplayer',None),('human',False)]:
            with patch.dict(self.world,{k:bad}),self.assertRaises(ValueError): self.apply(token)
        self.api.lua.assert_not_called()

    def test_stop_on_incomplete(self):
        record=lab.dispatch('lab_prepare',{'run':RUN,'steps':[{'action':'gold','amount':11}]*2},self.api)
        self.assertEqual(self.apply(record['plan_id'])['status'],'UNCONFIRMED'); self.assertEqual(self.api.lua.call_count,1)

    def test_reject_unknowns(self):
        for item in [dict(action='gold',amount=True),dict(action='gold',amount=-1),dict(action='heal',unit_id=1,player=2),dict(action='civic',key='CIVIC_";bad()'),dict(action='other')]:
            with self.assertRaises(ValueError):lab.validate(item)

    def test_block(self):
        self.world['canEndTurn']=False
        r=lab.dispatch('lab_advance',dict(run=RUN,turn=71,confirm=True,count=2),self.api)
        self.assertEqual(r['status'],'BLOCKED'); self.api.lua.assert_not_called()

    def test_bridge(self):
        api=a.Resident(self.root,lambda:False);api.request=Mock()
        self.assertEqual(api.session()['phase'],'OFFLINE');api.request.assert_not_called()
        api.request.return_value={'state':'InGame','read_only':True,'complete':True,'lua_ok':True,'replayed':False,'lines':['YES','[GC_HTTP] OK']}
        self.assertEqual(api.lua('print("YES")'),['YES'])
        with self.assertRaises(RuntimeError):api.lua('no()',run=RUN)
        self.assertFalse(api.request.call_args.args[1]['read_only'])

    def test_protocol(self):
        self.assertEqual(set(m.DISPATCH),{e['name'] for e in m.TOOLS})
        self.assertEqual(len(m.DISPATCH),len(m.TOOLS))
        self.assertTrue(m.handle({'id':1,'method':'tools/call','params':{'name':'lab_apply','arguments':{}}})['result']['isError'])
        self.assertEqual(m.reply('test',{'_png':b'ABC'})['content'][1]['data'],'QUJD')

    def test_dependencies(self):
        c=sqlite3.connect(':memory:'); self.addCleanup(c.close)
        c.executescript("create table Technologies(TechnologyType);create table TechnologyPrereqs(Technology,PrereqTech);insert into Technologies values ('TECH_A'),('TECH_B');insert into TechnologyPrereqs values ('TECH_B','TECH_A');")
        self.assertEqual([r['key'] for r in mods.unlocks(c,['TECH_B','TECH_A'])['batches'][0]],['TECH_A','TECH_B'])
        c.execute("insert into TechnologyPrereqs values ('TECH_A','TECH_B')")
        with self.assertRaises(ValueError): mods.unlocks(c,['TECH_B'])


@unittest.skipIf(LuaRuntime is None,'optional Lua 5.3 fixture')
class Lua(Temp):
    def test_all_compile(self):
        lua=LuaRuntime()
        for op in lab.OPS:
            step={k:1 for k in lab.params(op)};step['action']=op
            if op in lab.KEYS: step['key']=lab.KEYS[op]+'X'
            lua.compile(lab.script(step,71))
        lua.compile(a.CORE);lua.compile(a.UI)

    def test_simulated_lab(self):
        lua=LuaRuntime();lines=[];lua.globals()['print']=lines.append
        lua.execute('''Game={GetCurrentGameTurn=function()return 71 end,GetLocalPlayer=function()return 0 end}
        local p={IsHuman=function()return true end};Players={[0]=p};local v={balance=10}
        function p:GetTreasury() return v end;function v:GetGoldBalance() return self.balance end
        function v:ChangeGoldBalance(n) self.balance=self.balance+n end
        function p:GetTechs()return v end;function v:HasTech(r)return self[r]==20 end
        function v:GetResearchCost(r)return 20 end;function v:SetResearchProgress(r,n)self[r]=n end
        GameInfo={Technologies={TECH_X={Index=5}}}''')
        def execute(code,state,run):
            self.assertEqual(state,'GameCore_Tuner');self.assertEqual(run,RUN)
            lines.clear();lua.execute(code);return lines[:]
        self.api.lua=execute
        r=lab.dispatch('lab_prepare',{'run':RUN,'steps':[dict(action='gold',amount=500),dict(action='technology',key='TECH_X')]},self.api)
        res=lab.dispatch('lab_apply',dict(run=RUN,confirm=True,plan_id=r['plan_id']),self.api)
        self.assertEqual([x['after'] for x in res['results']],['510','true'])

    def test_boot_lua(self):
        lua=LuaRuntime(); log=[];lua.globals()['print']=log.append
        lua.execute('''function evt()return {Add=function(f) fn=f end}end
        Events={SystemUpdateUI=evt(),FinishedGameplayContentConfigure=evt(),LoadGameViewStateDone=evt(),
        LoadScreenClose=function() closed=true end};Events.SystemUpdateUI.Add=function(f)tick=f end
        Events.LoadGameViewStateDone.Add=function(f)close=f end
        local noop=function()end;local values={}
        GameConfiguration=setmetatable({SetValue=function(k,v)values[k]=v end,GetValue=function(k)return values[k]end}, {__index=function()return noop end})
        MapConfiguration=setmetatable({},{__index=function()return noop end});DB={MakeHash=function(x)return x end}
        PlayerConfigurations=setmetatable({},{__index=function()return MapConfiguration end})
        LeaderRandomPoolTypes={}; SlotStatus={}; Network={BroadcastGameConfig=noop,IsInSession=function()return false end}
        ''')
        lua.execute(m.render_lua(dict(m.resolve({}),boot=TOKEN,run=RUN,dryRun=True)))
        lua.execute('tick();close();assert(not closed)')
        self.assertTrue(any('只写参数' in line for line in log),log)
        self.assertEqual(lua.eval('GameConfiguration.GetValue("GC_NATIVE_RUN")'),RUN)

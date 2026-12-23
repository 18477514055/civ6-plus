import pytest
from lupa.lua53 import LuaRuntime
from civ_mcp.lua import tech, models as m
from civ_mcp.game_state import GameState

WORLD = '''
local function rows(r)
 return setmetatable({[0]=r},{__call=function() local done=false;return function()
    if not done then done=true;return r end end end})
end
GameInfo={Technologies=rows({Index=0,TechnologyType='TECH_FUTURE_TECH',Repeatable=1,Name='FT'}),
 Civics=rows({Index=0,CivicType='CIVIC_FUTURE_CIVIC',Repeatable=true,Name='FC',EraType='ERA_FUTURE'}),
 Eras=rows({Index=8, EraType='ERA_FUTURE'})}
for _,k in ipairs({'Boosts','TechnologyPrereqs','CivicPrereqs','Units','Buildings','Districts','Projects','Improvements','Resources'}) do GameInfo[k]=rows(nil) end
local function p()return 0 end
Game={GetLocalPlayer=p,GetEras=function()return {GetCurrentEra=p}end}
GameConfiguration={GetValue=function()return false end}
GameCapabilities={HasCapability=function()return hidden end}
Locale={Lookup=function(s)return s end}
sent=0;done=false;hidden=false;can=true;active=-1
local function owned()return done end
local function yes()return can end
local function current()return active end
local function reveal()return not hidden end
local function eta(_,i)assert(i==0);return 3 end
local g={GetResearchingTech=current, GetProgressingCivic=current, HasTech=owned,HasCivic=owned,
 CanResearch=yes,CanProgress=yes,GetTurnsToResearch=eta,GetTurnsToProgressCivic=eta,
 GetResearchCost=eta,GetCultureCost=eta,GetCulturalProgress=p,GetResearchProgress=p,
 IsTechRevealed=reveal,IsCivicRevealed=reveal,HasBoostBeenTriggered=function()return false end}
Players={[0]={GetCulture=function()return g end,GetTechs=function()return g end}}
PlayerOperations={PARAM_TECH_TYPE='t',PARAM_CIVIC_TYPE='c',RESEARCH='t',PROGRESS_CIVIC='c'}
UI={RequestPlayerOperation=function(id,op,param)assert(id==0 and param[op]==0);sent=sent+1;active=0 end}
'''

@pytest.mark.parametrize('fn,name',[(tech.build_set_research,'TECH_FUTURE_TECH'),(tech.build_set_civic,'CIVIC_FUTURE_CIVIC')])
def test_repeated_rounds_and_guards(fn,name):
    vm=LuaRuntime(); vm.execute(WORLD); output=[];vm.globals().print=output.append
    def run():
        output.clear();vm.execute(fn(name));return output[0]
    for i in (1,2,3):
        assert run().startswith('OK:')
        assert 'ALREADY_ACTIVE' in run() and vm.globals().sent==i
        vm.execute('active=-1;done=true')
    vm.execute('can=false');assert 'PREREQUISITES' in run()
    vm.execute('can=true;hidden=true');assert 'NOT_REVEALED' in run()
    vm.execute('hidden=false;GameInfo.Technologies[0].Repeatable=0;GameInfo.Civics[0].Repeatable=false')
    assert 'ALREADY_COMPLETED' in run() and vm.globals().sent==3

def test_legacy_chooser_in_future_era():
    vm=LuaRuntime();vm.execute(WORLD+'done=true;active=0');out=[];vm.globals().print=out.append
    vm.execute(tech.build_tech_civics_query())
    assert 'CURRENT|FT|3|FC|3' in out
    assert any(x.startswith('TECH|FT|') for x in out) and any(x.startswith('CIVIC|FC|') for x in out)

def test_deferred_evidence_not_kills_or_fake_completion():
    u=m.UnitInfo(99,1,'hero','UNIT_HERO',1,2,0,1,100,100)
    a=m.TurnSnapshot(197,{99:u},{2:m.CitySnapshot(2,'A',4,'BUILDING_SHIPYARD')},'X','Y')
    b=m.TurnSnapshot(198,{},{2:m.CitySnapshot(2,'A',4,'nothing')},'None','None')
    def report():return ' '.join(x.message for x in GameState._diff_snapshots(a,b))
    assert 'killed' not in report() and 'completion unconfirmed' in report()
    b.cities[2].buildings=frozenset({'SHIPYARD'})
    assert 'building newly present' in report()

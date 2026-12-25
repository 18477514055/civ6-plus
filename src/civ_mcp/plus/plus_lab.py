"""Explicit, single-dispatch fixtures. No Workshop dependency and no UI selection."""
import json
import re
import secrets
import time
from .plus_api import save_json, tool
from . import plus_lab_ext as ext

# Gameplay API references: Sparrow, Advanced Cheat Menu (Light) 1528155583,
# Cheat_Menu_Panel_Script.lua:49–112,141–210. All targets belong to local player.
# (setup, observation, command, max additive amount or 0)
OPS = {
    'gold': ('local v=p:GetTreasury()', 'v:GetGoldBalance()', 'v:ChangeGoldBalance(n)', 100000),
    'faith': ('local v=p:GetReligion()', 'v:GetFaithBalance()', 'v:ChangeFaithBalance(n)', 100000),
    'envoys': ('local v=p:GetInfluence()', 'v:GetTokensToGive()', 'v:ChangeTokensToGive(n)', 100),
    'titles': ('local v=p:GetGovernors()', 'v:GetGovernorPoints()', 'v:ChangeGovernorPoints(n)', 50),
    'era_score': ('local v=Game.GetEras()', 'v:GetPlayerCurrentScore(id)', 'v:ChangePlayerEraScore(id,n)', 500),
    'favor': ('local v=p:GetDiplomacy()', 'p:GetFavor()', 'v:ChangeFavor(n)', 10000),
    'resource': ('local v=p:GetResources(); local r=assert(GameInfo.Resources[key]).Index',
                 'v:GetResourceAmount(r)', 'v:ChangeResourceAmount(r,n)', 1000),
    'technology': ('local v=p:GetTechs();local r=assert(GameInfo.Technologies[key]).Index',
                   'v:HasTech(r)', 'v:SetResearchProgress(r,v:GetResearchCost(r))', 0),
    'civic': ('local v=p:GetCulture();local r=assert(GameInfo.Civics[key]).Index',
              'v:HasCivic(r)', 'v:SetCulturalProgress(r,v:GetCultureCost(r))', 0),
    'current_tech': ('local v=p:GetTechs();local r=v:GetResearchingTech();assert(r>=0)',
                     'v:HasTech(r)', 'v:SetResearchProgress(r,v:GetResearchCost(r))', 0),
    'current_civic': ('local v=p:GetCulture();local r=v:GetProgressingCivic();assert(r>=0)',
                      'v:HasCivic(r)', 'v:SetCulturalProgress(r,v:GetCultureCost(r))', 0),
    'population': ('', 'target:GetPopulation()', 'target:ChangePopulation(n)', 50),
    'loyalty': ('', 'target:GetCulturalIdentity():GetLoyalty()', 'target:ChangeLoyalty(100)', 0),
    'finish_production': ('local v=target:GetBuildQueue();assert(v:CurrentlyBuilding() and v:CurrentlyBuilding()~="","empty queue")',
                          'v:CurrentlyBuilding() or "EMPTY"', 'v:FinishProgress()', 0),
    'heal': ('', 'target:GetDamage()', 'target:SetDamage(0)', 0),
    'movement': ('', 'target:GetMovesRemaining()', 'UnitManager.ChangeMovesRemaining(target,n)', 30),
    'restore_moves': ('', 'target:GetMovesRemaining()', 'UnitManager.RestoreMovement(target);UnitManager.RestoreUnitAttacks(target)', 0),
    'experience': ('local v=target:GetExperience()', 'v:GetExperiencePoints()', 'v:ChangeExperience(n)', 500),
    'spawn': ('''local plot=assert(Map.GetPlot(x,y)); assert(plot:GetX()==x and plot:GetY()==y)
local unit=assert(GameInfo.Units[key]);assert(not unit.GreatPersonClassType and not unit.FoundReligion and (unit.ReligiousStrength or 0)==0)
local function number() local count=0;for _,u in p:GetUnits():Members() do if u:GetType()==unit.Index then count=count+1 end end;return count end''',
              'number()', 'local created=assert(UnitManager.InitUnitValidAdjacentHex(id,unit.Index,x,y,1)); print("SPAWN|"..created:GetID().."|"..created:GetX().."|"..created:GetY())', 0),
}
CITIES={'population','finish_production','loyalty'}
UNITS={'heal','movement','restore_moves','experience'}
KEYS={'technology':'TECH_', 'civic':'CIVIC_', 'resource':'RESOURCE_', 'spawn':'UNIT_'}
RUN={'type':'string','pattern':'^(current|0|[a-f0-9]{24}|GC_PLUS_[0-9a-f]{24})$'}
INT={'type':'integer','minimum':0,'maximum':2147483647}
ALL_OPS=list(OPS)+list(ext.EXT_SPECS)
STEP={'type':'object','additionalProperties':False,'required':['action'],'properties':{
    'action':{'type':'string','enum':ALL_OPS}, 'amount':{'type':'integer','minimum':-200,'maximum':1000000},
    'city_id':INT, 'unit_id':INT, 'player_id':{'type':'integer','minimum':0,'maximum':63},
    'key':{'type':'string'},'x':INT,'y':INT,'pillaged':{'type':'boolean'},
    'beliefs':{'type':'array','items':{'type':'string'},'maxItems':6}}}
TOOLS=[
    tool('lab_catalog','列出单人作弊/验收可用动作（50 种：整时代解锁、建城/区域/建筑/奇观、开全图、外交/宗教、敌我刷兵/伟人/英雄）、参数和上限；离线可查。'),
    tool('lab_prepare','只预览并生成一次性计划，不发放。1–60 步；支持任意本地单人局（run 可省略，自动绑定当前局）；使用本局完整城市/单位 ID。',
         {'run':RUN,'steps':{'type':'array','items':STEP,'minItems':1,'maxItems':60}},['steps']),
    tool('lab_apply','在同一本地单人局、同一回合执行已预览计划（须 confirm=true）；非事务，逐步回读，失败中止，绝不重发；并写 lab_used 审计留痕。',
         {'run':RUN,'plan_id':{'type':'string'},'confirm':{'type':'boolean'}},['plan_id','confirm']),
    tool('lab_receipt','查询本地计划、执行回执或未确认状态；不连接游戏。',{'plan_id':{'type':'string'}},['plan_id']),
    tool('lab_advance','测试快进：只推进已经可以自然结束的回合，最多 10 次，遇阻即停；不代选、不清窗。run 可省略。',
         {'run':RUN,'turn':INT,'count':{'type':'integer','minimum':1,'maximum':10},'confirm':{'type':'boolean'}},['turn','count','confirm']),
    tool('lab_scenario','单人局一键作弊场景套餐：mode=list 离线列出内置验收场景；mode=prepare 传 scenario 与可选 params（run 可省略）生成 lab_prepare 计划，再由 lab_apply(confirm=true) 执行。',
         {'mode':{'type':'string','enum':['list','prepare'],'default':'list'},
          'run':RUN,'scenario':{'type':'string','enum':list(ext.SCENARIOS)},
          'params':{'type':'object'}},[]),
    tool('resume_test_run','只读核验已打开的本地单人局，恢复回执与未决事项；不启动、不加载、不写入存档。run 可省略。',
         {'run':RUN,'turn':INT},[]),
]


def params(op):
    keys={'action'}
    if op in KEYS: keys.add('key')
    if op in CITIES: keys.add('city_id')
    if op in UNITS: keys.add('unit_id')
    if op=='spawn': keys.update(['x','y'])
    if OPS[op][3]: keys.add('amount')
    return keys


def validate(step):
    if not isinstance(step,dict):
        raise ValueError('未知测试步骤')
    op=step.get('action')
    if op in ext.EXT_SPECS:
        ext.validate_ext(step)
        return
    if op not in OPS:
        raise ValueError('未知测试步骤')
    if set(step)!=params(op):
        raise ValueError(op+' 需要且仅接受 '+str(sorted(params(op))))
    if op in KEYS and not re.fullmatch(KEYS[op]+'[A-Za-z0-9_]{1,100}',step['key']):
        raise ValueError('Type 格式错误')
    for k in set(step)-{'action','key'}:
        v=step[k]
        if type(v) is not int or not 0<=v<=2147483647 or (k=='amount' and not 1<=v<=OPS[op][3]):
            raise ValueError('数值越界 '+k)


def script(step, turn):
    validate(step)
    if type(turn) is not int or turn<0:
        raise ValueError('invalid turn')
    op=step['action']
    if op in ext.EXT_SPECS:
        return ext.build_ext_script(step, turn)
    setup,read,apply,limit=OPS[op]
    target=''
    if op in CITIES|UNITS:
        collection, ident=('Cities',step['city_id']) if op in CITIES else ('Units',step['unit_id'])
        target=f'''local target=nil
for _,obj in p:Get{collection}():Members() do if obj:GetID()=={ident} then target=obj; break end end
assert(target and target:GetOwner()==id,"target not owned / stale full ID")'''
    return f'''assert(Game.GetCurrentGameTurn()=={turn},"turn changed")
local id=Game.GetLocalPlayer();local p=assert(Players[id]);assert(id==0 and p:IsHuman())
local n,key,x,y={step.get('amount',0)},"{step.get('key','')}",{step.get('x',0)},{step.get('y',0)}
{target}
{setup}
local function observe() return {read} end
local old=observe();assert(old~=nil,"metric unavailable")
print("BEFORE|"..tostring(old))
if old~=true then {apply} end
print("AFTER|"..tostring(observe()))'''


def classify(step, lines):
    op=step['action']
    if op in ext.EXT_SPECS:
        return ext.classify_ext(step, lines)
    def value(tag):
        hits=[s[len(tag):] for s in lines if s.startswith(tag)]
        if len(hits)!=1 or hits[0]=='nil': raise ValueError('incomplete '+tag)
        return hits[0]
    before,after=value('BEFORE|'),value('AFTER|')
    if 'amount' in step:
        ok=abs(float(after)-float(before)-step['amount'])<0.001
    elif op=='spawn':
        ok=int(after)==int(before)+1 and bool(value('SPAWN|'))
    elif op=='heal': ok=float(after)==0
    elif op=='loyalty': ok=float(after)>=100
    elif op=='finish_production': ok=before!=after
    elif op=='restore_moves': ok=float(after)>float(before)
    else: ok=after=='true'
    result={'action':op,'before':before,'after':after,'status':'OBSERVED' if ok else 'UNCONFIRMED'}
    if before==after=='true': result['already_owned']=True
    if op=='spawn': result['unit_id_x_y']=value('SPAWN|')
    return result


def location(api,token):
    if not re.fullmatch('[0-9a-f]{24}',token): raise ValueError('invalid plan_id')
    return api.data/'plans'/(token+'.json')


def claim(path):
    # Cross-process exclusive intent: never dispatch twice even after response loss.
    with path.open('x',encoding='utf8') as f:
        f.write('DISPATCHED')


def _session_key(s):
    r = s.get('run')
    if isinstance(r, str) and r.startswith('GC_PLUS_'):
        return r
    return str(s.get('boot') or r or 'local')


def _lua_run(s):
    r = s.get('run')
    return r if isinstance(r, str) and r.startswith('GC_PLUS_') else ''


def advance(api, s, args):
    count=args['count']
    if args.get('confirm') is not True or type(count) is not int or not 1<=count<=10 or type(args['turn']) is not int or s['turn']!=args['turn']:
        raise ValueError('确认、起始回合或步数无效')
    key=_session_key(s); lrun=_lua_run(s); first=s['turn']
    folder=api.data/'turns'/key
    folder.mkdir(exist_ok=True,parents=True)
    for i in range(count):
        t=first+i
        if s.get('canEndTurn') is not True or s.get('turn')!=t:
            return {'status':'BLOCKED','completed':i,'session':s}
        path=folder/f'{t}.pending'
        claim(path)
        try:
            api.lua(f'''assert(Game.GetCurrentGameTurn()=={t} and UI.CanEndTurn() and Players[Game.GetLocalPlayer()]:IsTurnActive())
UI.RequestAction(ActionTypes.ACTION_ENDTURN)''',run=lrun or '0')
            deadline=time.monotonic()+40
            while time.monotonic()<deadline:
                time.sleep(1)
                s=api.session()
                if _session_key(s)!=key or s.get('phase')=='GAME_OVER': break
                if s.get('turn')==t+1 and s.get('phase')=='PLAYER_TURN':
                    s=api.require_lab(args.get('run'))
                    if s.get('turn')==t+1: path.rename(path.with_suffix('.ok'))
                    break
        except Exception as e:
            return {'status':'OUTCOME_UNKNOWN','completed':i,'error':str(e),'turn':t}
        if path.exists():
            return {'status':'GAME_OVER' if _session_key(s)==key and s.get('phase')=='GAME_OVER' else 'OUTCOME_UNKNOWN','completed':i,'session':s}
    return {'status':'ADVANCED','completed':count,'session':s}


def dispatch(name,args,api):
    if name=='lab_catalog':
        base_actions={k:{'required':sorted(params(k)), 'max_amount':v[3] or None,'key_prefix':KEYS.get(k)} for k,v in OPS.items()}
        ext_actions={k:{'required':sorted(v['required']), 'optional':sorted(v['optional']),
                        'amount_range':list(v['amount_range']) if 'amount_range' in v else None,
                        'key_pattern':v.get('key_re'), 'description':v['description']}
                     for k,v in ext.EXT_SPECS.items()}
        return {'actions':{**base_actions, **ext_actions}, 'scenarios':ext.SCENARIOS,
                'max_steps':60,
                'note':'适用于任意本地单人局（须 confirm=true）；非原子，失败不回滚，执行后会留 lab_used 审计记录。'}
    if name=='lab_scenario':
        mode=args.get('mode','list')
        if mode=='list':
            return {'scenarios':ext.SCENARIOS, 'note':'传入 mode="prepare", scenario, params（run 可省略）生成 lab_prepare 计划，再由 lab_apply(confirm=true) 执行。'}
        if 'scenario' not in args:
            raise ValueError('mode=prepare 需要 scenario')
        steps=ext.expand_scenario(args['scenario'], args.get('params'))
        prep_args={'steps':steps}
        if 'run' in args:
            prep_args['run']=args['run']
        plan=dispatch('lab_prepare', prep_args, api)
        return dict(plan, scenario=args['scenario'])
    if name=='lab_receipt':
        path=location(api,args['plan_id'])
        receipt=json.loads(path.read_text(encoding='utf8'))
        if receipt['status']=='PREVIEW' and path.with_suffix('.sent').exists(): receipt['status']='OUTCOME_UNKNOWN'
        return receipt
    s=api.require_lab(args.get('run'))
    skey=_session_key(s)
    lrun=_lua_run(s)
    if name=='resume_test_run':
        if args.get('turn',s['turn'])!=s['turn']: raise ValueError('回合不匹配')
        pending=[]
        for path in (api.data/'plans').glob('*.json'):
            r=dispatch('lab_receipt',{'plan_id':path.stem},api)
            if r.get('run')==skey and r['status'] not in ('OBSERVED','PREVIEW'): pending.append(path.stem)
        return {'session':s,'unresolved_plans':pending,'unresolved_turns':[p.stem for p in (api.data/'turns'/skey).glob('*.pending')]}
    if name=='lab_advance': return advance(api,s,args)
    if name=='lab_prepare':
        steps=args['steps']
        if not isinstance(steps,list) or not 1<=len(steps)<=60: raise ValueError('steps: 1–60')
        for step in steps: validate(step)
        token=secrets.token_hex(12)
        record={'plan_id':token,'status':'PREVIEW','steps':steps,'turn':s['turn'],'run':skey,'expires':int(time.time()+600),'results':[]}
        save_json(location(api,token),record)
        return record
    if name!='lab_apply' or args.get('confirm') is not True: raise ValueError('需显式 confirm=true')
    path=location(api,args['plan_id'])
    record=json.loads(path.read_text(encoding='utf8'))
    if record['status']!='PREVIEW' or record['expires']<time.time() or record['turn']!=s['turn'] or record['run']!=skey or record['plan_id']!=args['plan_id']:
        raise ValueError('计划已使用、过期或与当前对局不匹配')
    claim(path.with_suffix('.sent'))
    if hasattr(api, 'mark_lab_used'):
        api.mark_lab_used(s, f'lab_apply:{record["plan_id"]}({len(record["steps"])} steps)')
    for i,step in enumerate(record['steps']):
        record.update(status='OUTCOME_UNKNOWN',index=i,lab_used=True)
        save_json(path,record)
        try:
            if api.require_lab(args.get('run'))['turn']!=s['turn']: raise ValueError('回合已变化')
            lines=api.lua(script(step,s['turn']),'GameCore_Tuner',run=lrun or '0')
            r=classify(step,lines)
            record['results'].append(r)
            if r['status']!='OBSERVED':
                record['status']='UNCONFIRMED'
                break
        except Exception as exc:
            record['error']=str(exc)[:600]
            break
    else:
        record['status']='OBSERVED'
    save_json(path,record)
    return record

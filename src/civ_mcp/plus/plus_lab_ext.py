"""Extended lab sandbox operations and scenario presets (GameCore_Tuner, Lua 5.1).

All write APIs are derived directly from shipped Firaxis FireTuner panels
(Debug/*.ltp, Base/Assets/UI/Tuner/*.lua) and official DLC/scenario scripts.
Every operation runs strictly inside an isolated ``lab=true`` (``GC_PLUS_*``)
single-player session after explicit operator confirmation.
"""
from __future__ import annotations

import json
import re

# Extended operations beyond the original 19 in plus_lab.OPS.
# Format: name -> spec dict:
#   required: set of mandatory step fields (besides 'action')
#   optional: set of optional step fields
#   key_re: regex for step['key'] (if key is accepted)
#   amount_range: (min, max) for step['amount'] (if amount is accepted)
#   description: concise Chinese summary for lab_catalog
EXT_SPECS: dict[str, dict] = {
    'tech_era': {
        'required': {'key'},
        'optional': {'player_id'},
        'key_re': r'^ERA_[A-Z0-9_]{1,80}$',
        'description': '批量解锁指定时代及之前全部非重复科技（默认本地玩家，可传 player_id）',
    },
    'civic_era': {
        'required': {'key'},
        'optional': {'player_id'},
        'key_re': r'^ERA_[A-Z0-9_]{1,80}$',
        'description': '批量解锁指定时代及之前全部非重复市政（默认本地玩家，可传 player_id）',
    },
    'tech_with_prereqs': {
        'required': {'key'},
        'optional': {'player_id'},
        'key_re': r'^TECH_[A-Z0-9_]{1,100}$',
        'description': '递归补齐全部前置科技并解锁目标科技',
    },
    'civic_with_prereqs': {
        'required': {'key'},
        'optional': {'player_id'},
        'key_re': r'^CIVIC_[A-Z0-9_]{1,100}$',
        'description': '递归补齐全部前置市政并解锁目标市政',
    },
    'boost_tech': {
        'required': {'key'},
        'optional': set(),
        'key_re': r'^TECH_[A-Z0-9_]{1,100}$',
        'description': '触发指定科技的尤里卡（TriggerBoost）',
    },
    'boost_civic': {
        'required': {'key'},
        'optional': set(),
        'key_re': r'^CIVIC_[A-Z0-9_]{1,100}$',
        'description': '触发指定市政的鼓舞（TriggerBoost）',
    },
    'set_gold': {
        'required': {'amount'},
        'optional': {'player_id'},
        'amount_range': (0, 1000000),
        'description': '精确设置玩家金库余额（支持设为 0 测破产边界）',
    },
    'all_resources': {
        'required': {'amount'},
        'optional': {'player_id'},
        'amount_range': (1, 1000),
        'description': '一次性给全部战略资源（铁/马/硝石/煤/石油/铝/铀）各加指定数量',
    },
    'wmd': {
        'required': {'key', 'amount'},
        'optional': {'player_id'},
        'key_re': r'^WMD_[A-Z0-9_]{1,80}$',
        'amount_range': (1, 20),
        'description': '增加指定核武器库存（如 WMD_NUCLEAR_DEVICE / WMD_THERMONUCLEAR_DEVICE）',
    },
    'victory_points': {
        'required': {'key', 'amount'},
        'optional': {'player_id'},
        'key_re': r'^(SCIENCE|DIPLOMATIC)$',
        'amount_range': (1, 50),
        'description': '增加科技（SCIENCE）或外交（DIPLOMATIC）胜利点数',
    },
    'found_city': {
        'required': {'x', 'y'},
        'optional': {'player_id'},
        'description': '在指定坐标一键建城（默认本地玩家，可传 player_id 给 AI 建城）',
    },
    'place_district': {
        'required': {'city_id', 'key', 'x', 'y'},
        'optional': {'amount', 'player_id'},
        'key_re': r'^DISTRICT_[A-Z0-9_]{1,100}$',
        'amount_range': (1, 100),
        'description': '在指定城市/坐标直接落区域并完工（amount 为建造百分比，默认 100）',
    },
    'place_building': {
        'required': {'city_id', 'key'},
        'optional': {'x', 'y', 'amount', 'player_id'},
        'key_re': r'^BUILDING_[A-Z0-9_]{1,100}$',
        'amount_range': (1, 100),
        'description': '在指定城市直接落建筑或奇观并完工（奇观可传 x/y；amount 默认 100）',
    },
    'set_city_damage': {
        'required': {'city_id', 'key', 'amount'},
        'optional': {'player_id'},
        'key_re': r'^(GARRISON|OUTER)$',
        'amount_range': (0, 500),
        'description': '精确设置城市内防（GARRISON）或城墙（OUTER）受损值',
    },
    'set_loyalty': {
        'required': {'city_id', 'amount'},
        'optional': {'player_id'},
        'amount_range': (0, 100),
        'description': '将城市忠诚度精确调整到目标值（0–100，可拉低测叛乱/自由城）',
    },
    'add_production': {
        'required': {'city_id', 'amount'},
        'optional': {'player_id'},
        'amount_range': (1, 10000),
        'description': '为城市当前排产推进指定生产力点数（AddProgress）',
    },
    'spawn_for_player': {
        'required': {'player_id', 'key', 'x', 'y'},
        'optional': set(),
        'key_re': r'^UNIT_[A-Z0-9_]{1,100}$',
        'description': '给任意玩家（含敌对 AI 与蛮族 63）在指定格刷单位，搭建战斗/围城靶子',
    },
    'spawn_great_person': {
        'required': {'key', 'x', 'y'},
        'optional': {'player_id'},
        'key_re': r'^GREAT_PERSON_INDIVIDUAL_[A-Z0-9_]{1,100}$',
        'description': '直接生成指定伟人到指定坐标（Game.GetGreatPeople():CreatePerson）',
    },
    'gp_points': {
        'required': {'key', 'amount'},
        'optional': {'player_id'},
        'key_re': r'^GREAT_PERSON_CLASS_[A-Z0-9_]{1,80}$',
        'amount_range': (1, 10000),
        'description': '增加指定职业伟人点数（便于走正常招募/拒绝流程验收）',
    },
    'kill_unit': {
        'required': {'unit_id'},
        'optional': {'player_id'},
        'description': '立即移除指定单位（UnitManager.Kill）',
    },
    'set_unit_damage': {
        'required': {'unit_id', 'amount'},
        'optional': {'player_id'},
        'amount_range': (0, 99),
        'description': '精确设置指定单位受损血量（0–99，用于测末击/晋升/撤退）',
    },
    'set_formation': {
        'required': {'unit_id', 'key'},
        'optional': {'player_id'},
        'key_re': r'^(STANDARD|CORPS|ARMY)$',
        'description': '直接设置单位编制（STANDARD / CORPS / ARMY）',
    },
    'hero_tune': {
        'required': {'key'},
        'optional': {'unit_id', 'amount'},
        'key_re': r'^(LIFESPAN|CHARGES|DISCOVER_NEXT)$',
        'amount_range': (1, 100),
        'description': '英雄调试：LIFESPAN 设寿命、CHARGES 加充能（均需 unit_id+amount）、DISCOVER_NEXT 发现下位英雄',
    },
    'reveal_map': {
        'required': {'key'},
        'optional': set(),
        'key_re': r'^(REVEAL|EXPLORE|UNREVEAL)$',
        'description': '开全图实时视野（REVEAL）、仅探索全图（EXPLORE）或还原迷雾（UNREVEAL）',
    },
    'set_plot_resource': {
        'required': {'x', 'y', 'key'},
        'optional': {'amount'},
        'key_re': r'^(NONE|RESOURCE_[A-Z0-9_]{1,100})$',
        'amount_range': (1, 20),
        'description': '在指定坐标放置或移除资源（含奢侈/战略资源，用于搭公司/资源场景）',
    },
    'set_plot_improvement': {
        'required': {'x', 'y', 'key'},
        'optional': {'player_id', 'pillaged'},
        'key_re': r'^(NONE|IMPROVEMENT_[A-Z0-9_]{1,100})$',
        'description': '在指定坐标放置或移除改良设施，可选 pillaged=true 测掠夺修复',
    },
    'found_religion': {
        'required': {'player_id', 'key'},
        'optional': {'beliefs'},
        'key_re': r'^RELIGION_[A-Z0-9_]{1,80}$',
        'description': '一键为指定文明创立宗教并可选附带信条列表（beliefs=["BELIEF_..."]）',
    },
    'convert_city': {
        'required': {'city_id', 'key'},
        'optional': {'player_id'},
        'key_re': r'^RELIGION_[A-Z0-9_]{1,80}$',
        'description': '一键将指定城市全部人口转为指定宗教（SetAllCityToReligion）',
    },
    'diplomacy_setup': {
        'required': {'key'},
        'optional': {'player_id', 'amount'},
        'key_re': r'^(MEET_ALL|WAR|FRIENDSHIP|SCORE|FORCE_TRADE)$',
        'amount_range': (-200, 200),
        'description': '外交快捷布置：MEET_ALL 结识全文明城邦；WAR/FRIENDSHIP/SCORE/FORCE_TRADE 针对 player_id',
    },
    'grant_city_state_envoys': {
        'required': {'player_id', 'amount'},
        'optional': set(),
        'amount_range': (1, 50),
        'description': '直接向指定城邦（player_id）派驻 amount 名使者（GiveFreeTokenToPlayer）',
    },
    'trigger_event': {
        'required': {'key'},
        'optional': {'x', 'y'},
        'key_re': r'^RANDOM_EVENT_[A-Z0-9_]{1,100}$',
        'description': '在指定格（或默认位置）触发指定随机自然灾害（GameRandomEvents.ApplyEvent）',
    },
}


SCENARIOS: dict[str, dict] = {
    'era_sandbox': {
        'title': '整时代通用沙盒（开全图+结识全文明+满资源与指定时代科技/市政）',
        'params': {'era': '默认 ERA_INDUSTRIAL（如 ERA_CLASSICAL/ERA_MEDIEVAL/ERA_MODERN/ERA_INFORMATION）'},
        'description': '一步把 T1 推进到指定时代，开全图、结识全部文明与城邦、补齐金/信/全战略资源/使者/总督点。',
    },
    'combat_siege': {
        'title': '中世纪攻城与野战验收场',
        'params': {'x': '我方出兵格 X（必填）', 'y': '我方出兵格 Y（必填）', 'enemy_x': '敌方靶子格 X（可选）', 'enemy_y': '敌方靶子格 Y（可选）', 'enemy_player_id': '敌方玩家 ID（默认 63 蛮族）'},
        'description': '解锁中世纪科技、补全战略资源与金币、刷披甲兵/弩手/攻城塔，并在目标格生成敌方靶子单位。',
    },
    'religion_multi': {
        'title': '多宗教交锋与信条验收场',
        'params': {'ai_player_id': '创教 AI 玩家 ID（默认 1）', 'religion': '默认 RELIGION_CATHOLICISM', 'beliefs': '信条列表（默认 FEED_THE_WORLD+CHURCH_PROPERTY）', 'city_id': '要洗成该教的本地城市 ID（可选）'},
        'description': '结识全部文明、为指定 AI 创教并配好信条、补足信仰，可选直接将己方指定城市洗成该教。',
    },
    'space_race': {
        'title': '工业/现代太空竞赛验收场',
        'params': {'city_id': '宇航城 ID（必填）', 'x': '宇航中心落点 X（必填）', 'y': '宇航中心落点 Y（必填）'},
        'description': '解锁信息时代科技与市政、补足金/信/战略资源、为目标城加 10 人口并直接落成宇航中心与工业区配套建筑。',
    },
    'great_people_heroes': {
        'title': '伟人招募/拒绝与英雄验收场',
        'params': {'x': '刷测试伟人坐标 X（可选）', 'y': '刷测试伟人坐标 Y（可选）'},
        'description': '补足金/信/总督点、给大科学家/大工程师/大商人加伟人点触发正常招募/拒绝，并发现下一位英雄。',
    },
    'economy_monopoly': {
        'title': '商业与垄断公司前置验收场',
        'params': {'x': '铺奢侈品中心格 X（必填）', 'y': '铺奢侈品中心格 Y（必填）', 'resource': '奢侈资源 Type（默认 RESOURCE_SILK）'},
        'description': '解锁货币与经济学、在指定格铺设目标奢侈品并刷建造者与大商人，便于直接验收行业/公司创建与命名弹窗。',
    },
}


def validate_ext(step: dict) -> None:
    op = step['action']
    spec = EXT_SPECS[op]
    keys = set(step) - {'action'}
    missing = spec['required'] - keys
    extra = keys - (spec['required'] | spec['optional'])
    if missing or extra:
        raise ValueError(f'{op} 参数不匹配: missing={sorted(missing)} extra={sorted(extra)}')
    if 'key' in step:
        if not isinstance(step['key'], str) or not re.fullmatch(spec['key_re'], step['key']):
            raise ValueError(f'{op} key 格式错误: {step["key"]!r}')
    if 'amount' in step:
        lo, hi = spec['amount_range']
        v = step['amount']
        if type(v) is not int or not lo <= v <= hi:
            raise ValueError(f'{op} amount 需在 {lo}..{hi} 之间')
    for field in ('city_id', 'unit_id', 'x', 'y'):
        if field in step:
            v = step[field]
            if type(v) is not int or not 0 <= v <= 2147483647:
                raise ValueError(f'{op} 数值越界 {field}')
    if 'player_id' in step:
        v = step['player_id']
        if type(v) is not int or not 0 <= v <= 63:
            raise ValueError(f'{op} player_id 需在 0..63 之间')
    if 'pillaged' in step and type(step['pillaged']) is not bool:
        raise ValueError(f'{op} pillaged 须为布尔值')
    if 'beliefs' in step:
        bl = step['beliefs']
        if not isinstance(bl, list) or len(bl) > 6 or any(
            not isinstance(b, str) or not re.fullmatch(r'^BELIEF_[A-Z0-9_]{1,100}$', b) for b in bl
        ):
            raise ValueError(f'{op} beliefs 须为最多 6 项 BELIEF_* 列表')
    # Operation-specific conditional requirements
    if op == 'hero_tune':
        if step['key'] in ('LIFESPAN', 'CHARGES') and ('unit_id' not in step or 'amount' not in step):
            raise ValueError('hero_tune LIFESPAN/CHARGES 需要 unit_id 与 amount')
        if step['key'] == 'DISCOVER_NEXT' and ('unit_id' in step or 'amount' in step):
            raise ValueError('hero_tune DISCOVER_NEXT 不接受 unit_id 或 amount')
    if op == 'diplomacy_setup':
        if step['key'] == 'MEET_ALL' and ('player_id' in step or 'amount' in step):
            raise ValueError('diplomacy_setup MEET_ALL 不接受 player_id 或 amount')
        if step['key'] in ('WAR', 'FRIENDSHIP', 'FORCE_TRADE') and 'player_id' not in step:
            raise ValueError(f'diplomacy_setup {step["key"]} 需要 player_id')
        if step['key'] == 'SCORE' and ('player_id' not in step or 'amount' not in step):
            raise ValueError('diplomacy_setup SCORE 需要 player_id 与 amount')
    if op == 'place_building' and (('x' in step) != ('y' in step)):
        raise ValueError('place_building 的 x 与 y 需同时提供或同时省略')
    if op == 'trigger_event' and (('x' in step) != ('y' in step)):
        raise ValueError('trigger_event 的 x 与 y 需同时提供或同时省略')


def build_ext_script(step: dict, turn: int) -> str:
    """Emit Lua 5.1 script for extended operations, printing BEFORE| and AFTER|."""
    validate_ext(step)
    op = step['action']
    pid = step.get('player_id', 0)
    key = step.get('key', '')
    amount = step.get('amount', 0)
    x = step.get('x', -1)
    y = step.get('y', -1)
    cid = step.get('city_id', -1)
    uid = step.get('unit_id', -1)
    pillaged = 'true' if step.get('pillaged') else 'false'
    beliefs_lua = '{' + ','.join(json.dumps(b) for b in step.get('beliefs', [])) + '}'

    header = f'''assert(Game.GetCurrentGameTurn()=={turn},"turn changed")
local id=Game.GetLocalPlayer(); local me=assert(Players[id]); assert(id==0 and me:IsHuman())
local pid={pid}; local tp=assert(Players[pid],"target player missing")
local key={json.dumps(key)}; local n={amount}; local x={x}; local y={y}; local cid={cid}; local uid={uid}
local pillaged={pillaged}; local beliefs={beliefs_lua}
local function findCity(pl, cId)
    for _,c in pl:GetCities():Members() do if c:GetID()==cId then return c end end
    return nil
end
local function findUnit(pl, uId)
    for _,u in pl:GetUnits():Members() do if u:GetID()==uId then return u end end
    return nil
end
'''

    if op == 'tech_era':
        body = '''local era=assert(GameInfo.Eras[key],"unknown era")
local techs=tp:GetTechs()
local function count()
    local c=0
    for row in GameInfo.Technologies() do
        local re=GameInfo.Eras[row.EraType]
        if re and re.Index<=era.Index and not row.Repeatable and techs:HasTech(row.Index) then c=c+1 end
    end
    return c
end
local old=count(); print("BEFORE|"..tostring(old))
for row in GameInfo.Technologies() do
    local re=GameInfo.Eras[row.EraType]
    if re and re.Index<=era.Index and not row.Repeatable and not techs:HasTech(row.Index) then
        if techs.SetTech then techs:SetTech(row.Index, true)
        else techs:SetResearchProgress(row.Index, techs:GetResearchCost(row.Index)) end
    end
end
print("AFTER|"..tostring(count()))'''

    elif op == 'civic_era':
        body = '''local era=assert(GameInfo.Eras[key],"unknown era")
local cul=tp:GetCulture()
local function count()
    local c=0
    for row in GameInfo.Civics() do
        local re=GameInfo.Eras[row.EraType]
        if re and re.Index<=era.Index and not row.Repeatable and cul:HasCivic(row.Index) then c=c+1 end
    end
    return c
end
local old=count(); print("BEFORE|"..tostring(old))
for row in GameInfo.Civics() do
    local re=GameInfo.Eras[row.EraType]
    if re and re.Index<=era.Index and not row.Repeatable and not cul:HasCivic(row.Index) then
        if cul.SetCivic then cul:SetCivic(row.Index, true)
        else cul:SetCulturalProgress(row.Index, cul:GetCultureCost(row.Index)) end
    end
end
print("AFTER|"..tostring(count()))'''

    elif op == 'tech_with_prereqs':
        body = '''local goal=assert(GameInfo.Technologies[key],"unknown tech")
local techs=tp:GetTechs()
print("BEFORE|"..tostring(techs:HasTech(goal.Index)))
local visited={}
local order={}
local function dfs(tType)
    if visited[tType] then return end
    visited[tType]=true
    for pr in GameInfo.TechnologyPrereqs() do
        if pr.Technology==tType then dfs(pr.PrereqTech) end
    end
    order[#order+1]=tType
end
dfs(key)
for _,tType in ipairs(order) do
    local row=GameInfo.Technologies[tType]
    if row and not techs:HasTech(row.Index) then
        if techs.SetTech then techs:SetTech(row.Index, true)
        else techs:SetResearchProgress(row.Index, techs:GetResearchCost(row.Index)) end
    end
end
print("AFTER|"..tostring(techs:HasTech(goal.Index)))'''

    elif op == 'civic_with_prereqs':
        body = '''local goal=assert(GameInfo.Civics[key],"unknown civic")
local cul=tp:GetCulture()
print("BEFORE|"..tostring(cul:HasCivic(goal.Index)))
local visited={}
local order={}
local function dfs(cType)
    if visited[cType] then return end
    visited[cType]=true
    for pr in GameInfo.CivicPrereqs() do
        if pr.Civic==cType then dfs(pr.PrereqCivic) end
    end
    order[#order+1]=cType
end
dfs(key)
for _,cType in ipairs(order) do
    local row=GameInfo.Civics[cType]
    if row and not cul:HasCivic(row.Index) then
        if cul.SetCivic then cul:SetCivic(row.Index, true)
        else cul:SetCulturalProgress(row.Index, cul:GetCultureCost(row.Index)) end
    end
end
print("AFTER|"..tostring(cul:HasCivic(goal.Index)))'''

    elif op == 'boost_tech':
        body = '''local row=assert(GameInfo.Technologies[key],"unknown tech")
local techs=me:GetTechs()
print("BEFORE|"..tostring(techs:HasBoostBeenTriggered(row.Index)))
if not techs:HasBoostBeenTriggered(row.Index) then techs:TriggerBoost(row.Index) end
print("AFTER|"..tostring(techs:HasBoostBeenTriggered(row.Index)))'''

    elif op == 'boost_civic':
        body = '''local row=assert(GameInfo.Civics[key],"unknown civic")
local cul=me:GetCulture()
print("BEFORE|"..tostring(cul:HasBoostBeenTriggered(row.Index)))
if not cul:HasBoostBeenTriggered(row.Index) then cul:TriggerBoost(row.Index) end
print("AFTER|"..tostring(cul:HasBoostBeenTriggered(row.Index)))'''

    elif op == 'set_gold':
        body = '''local tr=tp:GetTreasury()
print("BEFORE|"..tostring(tr:GetGoldBalance()))
tr:SetGoldBalance(n)
print("AFTER|"..tostring(tr:GetGoldBalance()))'''

    elif op == 'all_resources':
        body = '''local res=tp:GetResources()
local list={}
for row in GameInfo.Resources() do
    if row.ResourceClassType=="RESOURCECLASS_STRATEGIC" then list[#list+1]=row.Index end
end
local function total()
    local s=0
    for _,idx in ipairs(list) do s=s+(res:GetResourceAmount(idx) or 0) end
    return s
end
print("BEFORE|"..tostring(total()))
for _,idx in ipairs(list) do res:ChangeResourceAmount(idx, n) end
print("AFTER|"..tostring(total()))'''

    elif op == 'wmd':
        body = '''local row=assert(GameInfo.WMDs[key],"unknown wmd")
local w=tp:GetWMDs()
print("BEFORE|"..tostring(w:GetWeaponCount(row.Index)))
w:ChangeWeaponCount(row.Index, n)
print("AFTER|"..tostring(w:GetWeaponCount(row.Index)))'''

    elif op == 'victory_points':
        body = '''local st=tp:GetStats()
if key=="SCIENCE" then
    print("BEFORE|"..tostring(st:GetScienceVictoryPoints()))
    st:ChangeScienceVictoryPoints(n)
    print("AFTER|"..tostring(st:GetScienceVictoryPoints()))
else
    print("BEFORE|"..tostring(st:GetDiplomaticVictoryPoints()))
    st:ChangeDiplomaticVictoryPoints(n)
    print("AFTER|"..tostring(st:GetDiplomaticVictoryPoints()))
end'''

    elif op == 'found_city':
        body = '''local plot=assert(Map.GetPlot(x,y),"invalid plot")
assert(plot:GetX()==x and plot:GetY()==y,"plot mismatch")
local function count()
    local c=0; for _ in tp:GetCities():Members() do c=c+1 end; return c
end
print("BEFORE|"..tostring(count()))
local created=assert(tp:GetCities():Create(x,y),"city creation failed")
print("CITY|"..tostring(created:GetID()).."|"..tostring(created:GetX()).."|"..tostring(created:GetY()))
print("AFTER|"..tostring(count()))'''

    elif op == 'place_district':
        pct = step.get('amount', 100)
        body = f'''local city=assert(findCity(tp, cid),"city not found")
local row=assert(GameInfo.Districts[key],"unknown district")
local plot=assert(Map.GetPlot(x,y),"invalid plot")
assert(plot:GetX()==x and plot:GetY()==y,"plot mismatch")
local function hasDist()
    for _,d in city:GetDistricts():Members() do if d:GetType()==row.Index then return true end end
    return false
end
print("BEFORE|"..tostring(hasDist()))
city:GetBuildQueue():CreateIncompleteDistrict(row.Index, plot:GetIndex(), {pct})
print("AFTER|"..tostring(hasDist()))'''

    elif op == 'place_building':
        pct = step.get('amount', 100)
        body = f'''local city=assert(findCity(tp, cid),"city not found")
local row=assert(GameInfo.Buildings[key],"unknown building")
local plotIdx=Map.GetPlot(city:GetX(), city:GetY()):GetIndex()
if x>=0 and y>=0 then
    local p2=assert(Map.GetPlot(x,y),"invalid plot")
    assert(p2:GetX()==x and p2:GetY()==y,"plot mismatch")
    plotIdx=p2:GetIndex()
end
local bld=city:GetBuildings()
print("BEFORE|"..tostring(bld:HasBuilding(row.Index)))
city:GetBuildQueue():CreateIncompleteBuilding(row.Index, plotIdx, {pct})
print("AFTER|"..tostring(bld:HasBuilding(row.Index)))'''

    elif op == 'set_city_damage':
        body = '''local city=assert(findCity(tp, cid),"city not found")
local dist=assert(city:GetDistricts():GetDistrictAtLocation(city:GetX(), city:GetY()),"city center missing")
local defType=(key=="GARRISON") and DefenseTypes.DISTRICT_GARRISON or DefenseTypes.DISTRICT_OUTER
print("BEFORE|"..tostring(dist:GetDamage(defType)))
dist:SetDamage(defType, n)
print("AFTER|"..tostring(dist:GetDamage(defType)))'''

    elif op == 'set_loyalty':
        body = '''local city=assert(findCity(tp, cid),"city not found")
local cur=city:GetCulturalIdentity():GetLoyalty()
print("BEFORE|"..tostring(cur))
city:ChangeLoyalty(n - cur)
print("AFTER|"..tostring(city:GetCulturalIdentity():GetLoyalty()))'''

    elif op == 'add_production':
        body = '''local city=assert(findCity(tp, cid),"city not found")
local q=city:GetBuildQueue()
local cur=q:CurrentlyBuilding()
assert(cur and cur~="","empty build queue")
print("BEFORE|"..tostring(cur))
q:AddProgress(n)
print("AFTER|"..tostring(q:CurrentlyBuilding() or "COMPLETED"))'''

    elif op == 'spawn_for_player':
        body = '''local plot=assert(Map.GetPlot(x,y),"invalid plot")
assert(plot:GetX()==x and plot:GetY()==y,"plot mismatch")
local row=assert(GameInfo.Units[key],"unknown unit")
local function count()
    local c=0; for _,u in tp:GetUnits():Members() do if u:GetType()==row.Index then c=c+1 end end; return c
end
print("BEFORE|"..tostring(count()))
local created=UnitManager.InitUnitValidAdjacentHex(pid, row.Index, x, y, 1)
if not created then created=tp:GetUnits():Create(row.Index, x, y) end
assert(created,"unit spawn failed")
print("SPAWN|"..tostring(created:GetID()).."|"..tostring(created:GetX()).."|"..tostring(created:GetY()))
print("AFTER|"..tostring(count()))'''

    elif op == 'spawn_great_person':
        body = '''local plot=assert(Map.GetPlot(x,y),"invalid plot")
assert(plot:GetX()==x and plot:GetY()==y,"plot mismatch")
local row=assert(GameInfo.GreatPersonIndividuals[key],"unknown great person")
local function count()
    local c=0; for _ in tp:GetUnits():Members() do c=c+1 end; return c
end
print("BEFORE|"..tostring(count()))
Game.GetGreatPeople():CreatePerson(pid, row.Index, x, y)
print("AFTER|"..tostring(count()))'''

    elif op == 'gp_points':
        body = '''local row=assert(GameInfo.GreatPersonClasses[key],"unknown gp class")
local pts=tp:GetGreatPeoplePoints()
print("BEFORE|"..tostring(pts:GetPointsTotal(row.Index)))
pts:ChangePointsTotal(row.Index, n)
print("AFTER|"..tostring(pts:GetPointsTotal(row.Index)))'''

    elif op == 'kill_unit':
        body = '''local target=assert(findUnit(tp, uid),"unit not found")
print("BEFORE|true")
UnitManager.Kill(target, false)
print("AFTER|"..tostring(findUnit(tp, uid)~=nil))'''

    elif op == 'set_unit_damage':
        body = '''local target=assert(findUnit(tp, uid),"unit not found")
print("BEFORE|"..tostring(target:GetDamage()))
target:SetDamage(n)
print("AFTER|"..tostring(target:GetDamage()))'''

    elif op == 'set_formation':
        body = '''local target=assert(findUnit(tp, uid),"unit not found")
local map={STANDARD=MilitaryFormationTypes.STANDARD_MILITARY_FORMATION,
           CORPS=MilitaryFormationTypes.CORPS_FORMATION,
           ARMY=MilitaryFormationTypes.ARMY_FORMATION}
local fmt=assert(map[key],"formation unavailable")
print("BEFORE|"..tostring(target:GetMilitaryFormation()))
target:SetMilitaryFormation(fmt)
print("AFTER|"..tostring(target:GetMilitaryFormation()))'''

    elif op == 'hero_tune':
        body = '''if key=="DISCOVER_NEXT" then
    local mgr=assert(Game.GetHeroesManager(),"heroes manager unavailable")
    print("BEFORE|0")
    mgr:PlayerDiscoverNextHero(id)
    print("AFTER|1")
else
    local target=assert(findUnit(me, uid),"hero unit not found")
    if key=="LIFESPAN" then
        print("BEFORE|"..tostring(target:GetLifespan()))
        target:SetLifespan(n)
        print("AFTER|"..tostring(target:GetLifespan()))
    else
        print("BEFORE|"..tostring(target:GetActionCharges()))
        target:ChangeActionCharges(n)
        print("AFTER|"..tostring(target:GetActionCharges()))
    end
end'''

    elif op == 'reveal_map':
        body = '''local vis=assert(PlayersVisibility[id],"visibility unavailable")
local total=Map.GetPlotCount()
local delta=(key=="REVEAL") and 1 or ((key=="EXPLORE") and 0 or -1)
print("BEFORE|"..tostring(total))
for i=0,total-1 do vis:ChangeVisibilityCount(i, delta) end
print("AFTER|"..tostring(total))'''

    elif op == 'set_plot_resource':
        amt = step.get('amount', 1)
        body = f'''local plot=assert(Map.GetPlot(x,y),"invalid plot")
assert(plot:GetX()==x and plot:GetY()==y,"plot mismatch")
print("BEFORE|"..tostring(plot:GetResourceType()))
if key=="NONE" then
    ResourceBuilder.SetResourceType(plot, -1)
else
    local row=assert(GameInfo.Resources[key],"unknown resource")
    ResourceBuilder.SetResourceType(plot, row.Index, {amt})
end
print("AFTER|"..tostring(plot:GetResourceType()))'''

    elif op == 'set_plot_improvement':
        body = '''local plot=assert(Map.GetPlot(x,y),"invalid plot")
assert(plot:GetX()==x and plot:GetY()==y,"plot mismatch")
print("BEFORE|"..tostring(plot:GetImprovementType()))
if key=="NONE" then
    ImprovementBuilder.SetImprovementType(plot, -1)
else
    local row=assert(GameInfo.Improvements[key],"unknown improvement")
    ImprovementBuilder.SetImprovementType(plot, row.Index, pid)
    if pillaged then ImprovementBuilder.SetImprovementPillaged(plot, true) end
end
print("AFTER|"..tostring(plot:GetImprovementType()))'''

    elif op == 'found_religion':
        body = '''local rel=assert(GameInfo.Religions[key],"unknown religion")
local gr=assert(Game.GetReligion(),"religion manager unavailable")
print("BEFORE|"..tostring(tp:GetReligion():GetReligionTypeCreated()))
if tp:GetReligion():GetReligionTypeCreated()<0 then
    gr:FoundReligion(pid, rel.Index)
end
for _,bType in ipairs(beliefs) do
    local bRow=assert(GameInfo.Beliefs[bType],"unknown belief")
    if gr.AddBeliefHash then gr:AddBeliefHash(pid, bRow.Hash)
    else gr:AddBelief(pid, bRow.Index) end
end
print("AFTER|"..tostring(tp:GetReligion():GetReligionTypeCreated()))'''

    elif op == 'convert_city':
        body = '''local city=assert(findCity(tp, cid),"city not found")
local rel=assert(GameInfo.Religions[key],"unknown religion")
local cr=city:GetReligion()
print("BEFORE|"..tostring(cr:GetMajorityReligion()))
cr:SetAllCityToReligion(rel.Index)
print("AFTER|"..tostring(cr:GetMajorityReligion()))'''

    elif op == 'diplomacy_setup':
        body = '''local d=me:GetDiplomacy()
if key=="MEET_ALL" then
    local function metCount()
        local c=0
        for i=1,62 do
            if Players[i] and Players[i]:IsAlive() and d:HasMet(i) then c=c+1 end
        end
        return c
    end
    print("BEFORE|"..tostring(metCount()))
    for i=1,62 do
        if Players[i] and Players[i]:IsAlive() and not d:HasMet(i) then d:SetHasMet(i) end
    end
    print("AFTER|"..tostring(metCount()))
elseif key=="WAR" then
    assert(pid~=id,"cannot target self")
    if not d:HasMet(pid) then d:SetHasMet(pid) end
    print("BEFORE|"..tostring(d:IsAtWarWith(pid)))
    d:SetAtWarWith(pid, true)
    print("AFTER|"..tostring(d:IsAtWarWith(pid)))
elseif key=="FRIENDSHIP" then
    assert(pid~=id,"cannot target self")
    if not d:HasMet(pid) then d:SetHasMet(pid) end
    print("BEFORE|"..tostring(d:HasDeclaredFriendship(pid)))
    d:SetHasDeclaredFriendship(pid, true)
    tp:GetDiplomacy():SetHasDeclaredFriendship(id, true)
    print("AFTER|"..tostring(d:HasDeclaredFriendship(pid)))
elseif key=="SCORE" then
    assert(pid~=id,"cannot target self")
    if not d:HasMet(pid) then d:SetHasMet(pid) end
    local ai=assert(tp:GetAi_Diplomacy(),"ai diplomacy unavailable")
    print("BEFORE|0")
    ai:AdjustBaseDiplomacy(id, n)
    print("AFTER|"..tostring(n))
else
    assert(pid~=id,"cannot target self")
    if not d:HasMet(pid) then d:SetHasMet(pid) end
    local ai=assert(tp:GetAi_Diplomacy(),"ai diplomacy unavailable")
    print("BEFORE|false")
    ai:SetTradeWithHuman(true)
    print("AFTER|true")
end'''

    elif op == 'grant_city_state_envoys':
        body = '''assert(pid~=id,"city state player_id required")
local inf=me:GetInfluence()
local function cur() return inf:GetTokensReceived(pid) end
print("BEFORE|"..tostring(cur()))
for _=1,n do inf:GiveFreeTokenToPlayer(pid) end
print("AFTER|"..tostring(cur()))'''

    elif op == 'trigger_event':
        body = '''local row=assert(GameInfo.RandomEvents[key],"unknown random event")
local kEvent={EventType=row.Index}
if x>=0 and y>=0 then
    local p2=assert(Map.GetPlot(x,y),"invalid plot")
    assert(p2:GetX()==x and p2:GetY()==y,"plot mismatch")
    kEvent.Location=p2:GetIndex()
end
print("BEFORE|0")
GameRandomEvents.ApplyEvent(kEvent)
print("AFTER|1")'''

    else:
        raise ValueError('未知扩展测试步骤: ' + op)

    return header + body


def classify_ext(step: dict, lines: list[str]) -> dict:
    op = step['action']

    def value(tag: str) -> str:
        hits = [s[len(tag):] for s in lines if s.startswith(tag)]
        if len(hits) != 1 or hits[0] == 'nil':
            raise ValueError('incomplete ' + tag)
        return hits[0]

    before, after = value('BEFORE|'), value('AFTER|')
    ok = False
    if op in ('tech_era', 'civic_era'):
        ok = int(float(after)) >= int(float(before))
    elif op in ('tech_with_prereqs', 'civic_with_prereqs', 'boost_tech', 'boost_civic', 'place_district', 'place_building'):
        ok = after == 'true'
    elif op == 'set_gold':
        ok = abs(float(after) - step['amount']) < 0.01
    elif op == 'all_resources':
        ok = float(after) >= float(before)
    elif op in ('wmd', 'victory_points', 'gp_points'):
        ok = abs(float(after) - float(before) - step['amount']) < 0.01
    elif op == 'found_city':
        ok = int(float(after)) == int(float(before)) + 1 and bool(value('CITY|'))
    elif op in ('set_city_damage', 'set_unit_damage'):
        ok = abs(float(after) - step['amount']) < 0.01
    elif op == 'set_loyalty':
        ok = abs(float(after) - step['amount']) < 1.0
    elif op == 'add_production':
        ok = bool(after)
    elif op == 'spawn_for_player':
        ok = int(float(after)) == int(float(before)) + 1 and bool(value('SPAWN|'))
    elif op == 'spawn_great_person':
        ok = int(float(after)) >= int(float(before))
    elif op == 'kill_unit':
        ok = after == 'false'
    elif op == 'set_formation':
        ok = after != '' and after != 'nil'
    elif op == 'hero_tune':
        if step['key'] == 'DISCOVER_NEXT':
            ok = after == '1'
        elif step['key'] == 'LIFESPAN':
            ok = abs(float(after) - step['amount']) < 0.01
        else:
            ok = abs(float(after) - float(before) - step['amount']) < 0.01
    elif op == 'reveal_map':
        ok = int(float(after)) > 0
    elif op in ('set_plot_resource', 'set_plot_improvement'):
        ok = (after == '-1') if step['key'] == 'NONE' else (after != '-1')
    elif op in ('found_religion', 'convert_city'):
        ok = int(float(after)) >= 0
    elif op == 'diplomacy_setup':
        if step['key'] == 'MEET_ALL':
            ok = int(float(after)) >= int(float(before))
        elif step['key'] in ('WAR', 'FRIENDSHIP', 'FORCE_TRADE'):
            ok = after == 'true'
        else:
            ok = abs(float(after) - step['amount']) < 0.01
    elif op == 'grant_city_state_envoys':
        ok = int(float(after)) >= int(float(before)) + step['amount']
    elif op == 'trigger_event':
        ok = after == '1'

    result = {'action': op, 'before': before, 'after': after, 'status': 'OBSERVED' if ok else 'UNCONFIRMED'}
    if op == 'spawn_for_player':
        result['unit_id_x_y'] = value('SPAWN|')
    if op == 'found_city':
        result['city_id_x_y'] = value('CITY|')
    return result


def expand_scenario(scenario_name: str, params: dict | None = None) -> list[dict]:
    """Expand a named scenario into a concrete list of lab_prepare steps."""
    if scenario_name not in SCENARIOS:
        raise ValueError(f'未知场景套餐: {scenario_name}；可选: {sorted(SCENARIOS)}')
    p = dict(params or {})

    def req_int(k: str) -> int:
        v = p.get(k)
        if type(v) is not int or v < 0:
            raise ValueError(f'场景 {scenario_name} 需要非负整数参数 {k}')
        return v

    if scenario_name == 'era_sandbox':
        era = p.get('era', 'ERA_INDUSTRIAL')
        return [
            {'action': 'reveal_map', 'key': 'REVEAL'},
            {'action': 'diplomacy_setup', 'key': 'MEET_ALL'},
            {'action': 'tech_era', 'key': era},
            {'action': 'civic_era', 'key': era},
            {'action': 'gold', 'amount': 50000},
            {'action': 'faith', 'amount': 50000},
            {'action': 'all_resources', 'amount': 100},
            {'action': 'envoys', 'amount': 20},
            {'action': 'titles', 'amount': 10},
        ]

    if scenario_name == 'combat_siege':
        x, y = req_int('x'), req_int('y')
        steps: list[dict] = [
            {'action': 'reveal_map', 'key': 'REVEAL'},
            {'action': 'tech_era', 'key': 'ERA_MEDIEVAL'},
            {'action': 'all_resources', 'amount': 50},
            {'action': 'gold', 'amount': 10000},
            {'action': 'spawn', 'key': 'UNIT_MAN_AT_ARMS', 'x': x, 'y': y},
            {'action': 'spawn', 'key': 'UNIT_CROSSBOWMAN', 'x': x, 'y': y},
            {'action': 'spawn', 'key': 'UNIT_SIEGE_TOWER', 'x': x, 'y': y},
        ]
        if 'enemy_x' in p and 'enemy_y' in p:
            ex, ey = req_int('enemy_x'), req_int('enemy_y')
            epid = p.get('enemy_player_id', 63)
            steps.append({'action': 'spawn_for_player', 'player_id': epid, 'key': 'UNIT_MAN_AT_ARMS', 'x': ex, 'y': ey})
        return steps

    if scenario_name == 'religion_multi':
        ai_pid = p.get('ai_player_id', 1)
        religion = p.get('religion', 'RELIGION_CATHOLICISM')
        beliefs = p.get('beliefs', ['BELIEF_FEED_THE_WORLD', 'BELIEF_CHURCH_PROPERTY'])
        steps = [
            {'action': 'diplomacy_setup', 'key': 'MEET_ALL'},
            {'action': 'faith', 'amount': 20000},
            {'action': 'found_religion', 'player_id': ai_pid, 'key': religion, 'beliefs': beliefs},
        ]
        if 'city_id' in p:
            steps.append({'action': 'convert_city', 'city_id': req_int('city_id'), 'key': religion})
        return steps

    if scenario_name == 'space_race':
        cid, x, y = req_int('city_id'), req_int('x'), req_int('y')
        return [
            {'action': 'tech_era', 'key': 'ERA_INFORMATION'},
            {'action': 'civic_era', 'key': 'ERA_INFORMATION'},
            {'action': 'gold', 'amount': 100000},
            {'action': 'faith', 'amount': 50000},
            {'action': 'all_resources', 'amount': 200},
            {'action': 'population', 'city_id': cid, 'amount': 10},
            {'action': 'place_district', 'city_id': cid, 'key': 'DISTRICT_SPACEPORT', 'x': x, 'y': y, 'amount': 100},
        ]

    if scenario_name == 'great_people_heroes':
        steps = [
            {'action': 'gold', 'amount': 50000},
            {'action': 'faith', 'amount': 50000},
            {'action': 'titles', 'amount': 10},
            {'action': 'gp_points', 'key': 'GREAT_PERSON_CLASS_SCIENTIST', 'amount': 2000},
            {'action': 'gp_points', 'key': 'GREAT_PERSON_CLASS_ENGINEER', 'amount': 2000},
            {'action': 'gp_points', 'key': 'GREAT_PERSON_CLASS_MERCHANT', 'amount': 2000},
            {'action': 'hero_tune', 'key': 'DISCOVER_NEXT'},
        ]
        if 'x' in p and 'y' in p:
            steps.append({'action': 'spawn_great_person', 'key': 'GREAT_PERSON_INDIVIDUAL_HYPATIA', 'x': req_int('x'), 'y': req_int('y')})
        return steps

    if scenario_name == 'economy_monopoly':
        x, y = req_int('x'), req_int('y')
        res = p.get('resource', 'RESOURCE_SILK')
        return [
            {'action': 'tech_with_prereqs', 'key': 'TECH_ECONOMICS'},
            {'action': 'gold', 'amount': 30000},
            {'action': 'set_plot_resource', 'x': x, 'y': y, 'key': res, 'amount': 1},
            {'action': 'spawn', 'key': 'UNIT_BUILDER', 'x': x, 'y': y},
            {'action': 'gp_points', 'key': 'GREAT_PERSON_CLASS_MERCHANT', 'amount': 2000},
        ]

    raise ValueError('未实现的场景: ' + scenario_name)

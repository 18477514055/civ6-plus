"""Player-only observations → explainable priorities, not win probabilities."""
from __future__ import annotations

import math
import re
from collections import Counter

from ..plus.plus_heritage import _heritage_query, _format_heritage
from ..plus.plus_observe import _BRIEF, _capture, _probe
from ..plus.plus_modes import CAPABILITIES
from .cards import CARDS_BY_ID

ROUTES = ('science','culture','domination','religion','diplomacy','score')
LABELS = dict(zip(ROUTES,('科技','文化','征服','宗教','外交','分数')))
MODES = {'GameMode_Heroes':'heroes','GameMode_Monopolies':'monopolies',
         'GameMode_SecretSocieties':'secret-societies','GameMode_BarbarianClans':'barbarian-clans',
         'GameMode_DramaticAges':'dramatic-ages','GameMode_Apocalypse':'apocalypse',
         'GameMode_TowerDefense':'zombies','GameMode_Tree_Randomizer':'tree-randomizer'}
MODE_CHECKS = {
    'heroes': ('HERO','get_heroes'), 'monopolies': ('INDUSTRY|CORPORATION|MONOPOL','get_monopolies_and_corporations'),
    'secret-societies': ('SECRET_SOCIETY','get_secret_societies'),
    'barbarian-clans': ('CLAN|BARBARIAN','get_barbarian_clans'),
    'apocalypse': ('DISASTER|STORM|FLOOD|VOLCAN','get_disaster_history'),
    'zombies': ('ZOMBIE','get_apocalypse_zombies_state'),
}

# Use game-reported values, including leader inheritance and DLC traits. No calls
# to developer snapshots, static-map dumps, hidden enemy cities, or order APIs.
_EXTRA=r'''
local function fact(name,fn) read('facts.'..name,fn) end
fact('era',function()return Game.GetEras():GetCurrentEra()end)
fact('era_min',function()return Game.GetEras():GetCurrentEraMinimumEndTurn()end)
fact('era_score',function()return Game.GetEras():GetPlayerCurrentScore(me)end)
fact('gold_threshold',function()return Game.GetEras():GetPlayerGoldenAgeThreshold(me)end)
fact('open_slots',function()return player:GetCulture():GetNumPolicySlotsOpen()end)
fact('titles',function()local g=player:GetGovernors();return g:GetGovernorPoints()-g:GetGovernorPointsSpent()end)
fact('route_cap',function()return player:GetTrade():GetOutgoingRouteCapacity()end)
fact('faith_rate',function()return player:GetReligion():GetFaithYield()end)
fact('religion',function()return player:GetReligion():GetReligionTypeCreated()end)
fact('majority',function()return player:GetReligion():GetReligionInMajorityOfCities()end)
fact('religion_slots',function()
  local manager=Game.GetReligion();local n=0
  for _,r in ipairs(manager:GetReligions()) do
    if GameInfo.Religions[r.Religion].Pantheon==false and manager:HasBeenFounded(r.Religion) then n=n+1 end
  end
  local sz=GameInfo.Maps[Map.GetMapSize()].MapSizeType
  for r in GameInfo.Map_GreatPersonClasses() do
    if r.MapSizeType==sz and r.GreatPersonClassType=='GREAT_PERSON_CLASS_PROPHET' then return r.MaxWorldInstances-n end
  end
end)
fact('no_prophet',function()
  for r in GameInfo.ExcludedGreatPersonClasses() do
    if r.GreatPersonClassType=='GREAT_PERSON_CLASS_PROPHET' and has_trait[r.TraitType] then return true end
  end
  return false
end)
fact('prophet_cost',function()
  for _,e in ipairs(Game.GetGreatPeople():GetTimeline()) do
    if e.Class==GameInfo.GreatPersonClasses.GREAT_PERSON_CLASS_PROPHET.Index and (not e.Claimant or e.Claimant<0) then return e.Cost end
  end
end)
fact('prophet_points',function()return player:GetGreatPeoplePoints():GetPointsTotal(GameInfo.GreatPersonClasses.GREAT_PERSON_CLASS_PROPHET.Index)end)
fact('prophet_rate',function()return player:GetGreatPeoplePoints():GetPointsPerTurn(GameInfo.GreatPersonClasses.GREAT_PERSON_CLASS_PROPHET.Index)end)
fact('military',function()return player:GetStats():GetMilitaryStrength()end)
fact('combat_units',function()
  local count=0
  for _,u in player:GetUnits():Members() do
    local d=GameInfo.Units[u:GetType()]
    if math.max(d.Combat or 0,d.RangedCombat or 0,d.Bombard or 0,d.RangeAir or 0)>0 then count=count+1 end
  end
  return count
end)
fact('tourism',function()return player:GetStats():GetTourism()end)
fact('culture_eta',function()return player:GetCulture():GetTurnsUntilVictory()end)
fact('flight_speed',function()return player:GetStats():GetScienceVictoryPointsPerTurn()end)
fact('royal_society',function()
  local index=GameInfo.Buildings.BUILDING_GOV_SCIENCE.Index
  for _,c in player:GetCities():Members() do
    if c:GetBuildings():HasBuilding(index) then return true end
  end
  return false
end)
fact('routes',function()
  local n=0;for _,c in player:GetCities():Members() do n=n+#c:GetTrade():GetOutgoingRoutes() end;return n
end)
fact('original_capitals',function()
  local n=0;for _,c in player:GetCities():Members() do
    if c:IsOriginalCapital() and c:GetOriginalOwner()~=me and Players[c:GetOriginalOwner()]:IsMajor() then n=n+1 end
  end;return n
end)
fact('game_speed_mult',function()
  local row=GameInfo.GameSpeeds[GameConfiguration.GetGameSpeedType()]
  return row and row.CostMultiplier or 100
end)
fact('idle_great_people',function()
  local list={}
  for _,u in player:GetUnits():Members() do
    local gp=safe(function()return u:GetGreatPerson()end)
    local d=GameInfo.Units[u:GetType()]
    if gp and d and d.UnitType~='UNIT_GREAT_PROPHET' and safe(function()return gp:IsGreatPerson()end)==true then
      local ch=safe(function()return gp:GetActionCharges()end) or safe(function()return u:GetActionCharges()end) or 0
      list[#list+1]=u:GetID()..':'..d.UnitType..'@'..u:GetX()..','..u:GetY()..'(c'..tostring(ch)..')'
    end
  end
  if #list>0 then return table.concat(list,', ') end
  return ''
end)
fact('promotable_units',function()
  local list={}
  local cmd=UnitCommandTypes and UnitCommandTypes.PROMOTE
  if cmd==nil then return '' end
  for _,u in player:GetUnits():Members() do
    if safe(function()return UnitManager.CanStartCommand(u,cmd,false,true)end)==true then
      list[#list+1]=tostring(u:GetID())
    end
  end
  if #list>0 then return table.concat(list,',') end
  return ''
end)
fact('heroes_low_life',function()
  local list={}
  if not UnitPropertyKeys or not UnitPropertyKeys.LifespanRemaining then return '' end
  for _,u in player:GetUnits():Members() do
    local d=GameInfo.Units[u:GetType()]
    if d and d.UnitType and string.find(d.UnitType,'UNIT_HERO_',1,true)==1 then
      local rem=safe(function()return u:GetProperty(UnitPropertyKeys.LifespanRemaining)end)
      if type(rem)=='number' and rem<=5 then
        list[#list+1]=u:GetID()..':'..d.UnitType..'('..tostring(rem)..'t)'
      end
    end
  end
  if #list>0 then return table.concat(list,', ') end
  return ''
end)
fact('idle_builders',function()
  local list={}
  for _,u in player:GetUnits():Members() do
    local d=GameInfo.Units[u:GetType()]
    if d and d.UnitType=='UNIT_BUILDER' then
      local mv=safe(function()return u:GetMovesRemaining()end) or 0
      local ch=safe(function()return u:GetBuildCharges()end) or 0
      local ready=safe(function()return u:IsReadyToMove()end)
      if mv>0 and ch>0 and ready==false then
        list[#list+1]=u:GetID()..'@'..u:GetX()..','..u:GetY()..'(c'..tostring(ch)..')'
      end
    end
  end
  if #list>0 then return table.concat(list,', ') end
  return ''
end)
for k,v in pairs({science='TECHNOLOGY',culture='CULTURE',domination='CONQUEST',religion='RELIGIOUS',diplomacy='DIPLOMATIC',score='SCORE'}) do
  read('enabled.'..k,function()return Game.IsVictoryEnabled(GameInfo.Victories['VICTORY_'..v].Index) end)
end
for i=0,62 do
  if i~=me and safe(function()return player:GetDiplomacy():HasMet(i)end)==true then
    local p=Players[i]
    if p and p:IsMajor() and p:IsAlive() then
      local k='known.'..i..'.'
      read(k..'war',function()return player:GetDiplomacy():IsAtWarWith(i)end)
      read(k..'relation',function()
        local st=p:GetDiplomaticAI():GetDiplomaticStateIndex(me)
        local row=st and GameInfo.DiplomaticStates[st]
        return row and row.StateType or nil
      end)
      read(k..'science',function()return p:GetTechs():GetScienceYield()end)
      read(k..'culture',function()return p:GetCulture():GetCultureYield()end)
      read(k..'military',function()return p:GetStats():GetMilitaryStrength()end)
      read(k..'speed',function()return p:GetStats():GetScienceVictoryPointsPerTurn()end)
      read(k..'score',function()return p:GetScore()end)
      read(k..'majority',function()return p:GetReligion():GetReligionInMajorityOfCities()end)
      read(k..'founded',function()return p:GetReligion():GetReligionTypeCreated()end)
    end
  end
end
local vis=safe(function()return PlayersVisibility[me]end)
for _,c in player:GetCities():Members() do
  local k='cities.'..c:GetID()..'.'
  put(k..'x',c:GetX());put(k..'y',c:GetY())
  read(k..'queue',function()return c:GetBuildQueue():GetSize()end)
  read(k..'majority',function()
    local id=c:GetReligion():GetMajorityReligion()
    if id<0 then return 'NONE' end
    local rel=GameInfo.Religions[id]
    if rel.Pantheon==true then return 'NONE' end
    if rel.Pantheon==false then return rel.ReligionType end
  end)
  local proj=safe(function()
    local q=c:GetBuildQueue()
    if q:GetSize()>0 then return GameInfo.Projects[q:GetCurrentProductionTypeHash()] end
  end)
  if proj and proj.ProjectType then
    put(k..'project',proj.ProjectType)
    read(k..'project_turns',function()return c:GetBuildQueue():GetTurnsLeft(proj.Hash)end)
  end
  read(k..'production',function()return c:GetYield(GameInfo.Yields.YIELD_PRODUCTION.Index)end)
  read(k..'pop',function()return c:GetPopulation()end)
  read(k..'housing',function()return c:GetGrowth():GetHousing()end)
  read(k..'walls',function()
    local cc=GameInfo.Districts['DISTRICT_CITY_CENTER']
    if not cc then return nil end
    for _,d in c:GetDistricts():Members() do
      if d:GetType()==cc.Index then return d:GetMaxDamage(DefenseTypes.DISTRICT_OUTER) or 0 end
    end
    return 0
  end)
  read(k..'power_ok',function()return c:GetPower():IsFullyPowered()end)
  read(k..'loyalty',function()return c:GetCulturalIdentity():GetLoyalty()end)
  read(k..'danger',function()
    if not vis or not vis.IsVisible or not vis.IsUnitVisible then return nil end
    local seen,threats,checked={},0,0
    for dx=-3,3 do for dy=-3,3 do
      local t=Map.GetPlot(c:GetX()+dx,c:GetY()+dy)
      if t and vis:IsVisible(t:GetX(),t:GetY()) and not seen[t:GetIndex()] and Map.GetPlotDistance(c:GetX(),c:GetY(),t:GetX(),t:GetY())<=3 then
        seen[t:GetIndex()]=true;checked=checked+1
        local units=Units.GetUnitsInPlotLayerID(t:GetX(),t:GetY(),MapLayers.ANY)
        if type(units)~='table' then return nil end
        for _,v in pairs(units) do
          if vis:IsUnitVisible(v) and not v:IsDelayedDeath() and v:GetOwner()~=me and (v:GetOwner()==63 or player:GetDiplomacy():IsAtWarWith(v:GetOwner())) then
            local info=GameInfo.Units[v:GetType()]
            if math.max(info.Combat or 0,info.RangedCombat or 0,info.Bombard or 0,info.RangeAir or 0)>0 then threats=threats+1 end
          end
        end
      end
    end end
    if checked>0 then return threats end
  end)
end
'''


def observe(api):
    def collect(s):
        # One read-only script keeps the snapshot coherent and bounds Tuner round trips.
        raw=_probe(api,s,_BRIEF+'\n'+_heritage_query()+'\n'+_EXTRA)
        raw['kit']=_format_heritage(raw,s['player'])
        raw.pop('heritage')
        raw['modes']={MODES[k]:s.get(cap) for k,cap in CAPABILITIES.items()}
        raw['major_count']=s.get('majorCount')
        return raw
    return _capture(api,collect)


def number(value):
    return type(value) in (int,float) and math.isfinite(value)


def ratio(actual,target):
    if number(actual) and number(target) and target>0 and actual>=0:
        return min(1.,actual/target)


def race(row,prior='auto'):
    """Decompose opportunity, track evidence, and never use a fake probability."""
    v=row.get('victory',{}); f=row['facts']; o=row['overview']; known=row.get('known',{})
    total=row.get('major_count'); turn=row['turn']; me=str(row['game']['player'])
    vp=v.get('players',{}); own=vp.get(me,{})
    score={k:[] for k in ROUTES}; excluded={}; threats=[]
    def credit(k,n,reason):score[k].append({'points':n,'reason':reason})
    for k in ROUTES:
        if row.get('enabled',{}).get(k) is False:excluded[k]='本局未启用'
    for i,k in enumerate(row['profile']['routes']):
        if k in score:credit(k,7 if i==0 else 4,'文明与领袖倾向，需结合本局')
    for k in ('science','culture','military','score'):
        ours=f.get(k) if k=='military' else o.get(k)
        others=[r[k] for r in known.values() if number(r.get(k))]
        if not others or not number(ours) or ours<=0:continue
        line='domination' if k=='military' else k
        if ours>=max(others):credit(line,12,f'{k} 在有读数的已遇对手中不落后')
        elif ours>=sum(others)/len(others):credit(line,6,f'{k} 不低于已遇对手均值')
    for pid,p in vp.items():
        if pid!=me and pid not in known:continue
        for k,key,goal in [('science','science',p.get('science_needed')),('diplomacy','diplomatic',v.get('diplomatic_needed'))]:
            fraction=ratio(p.get(key),goal)
            if fraction is None or not fraction or k in excluded:continue
            speed=f.get('flight_speed') if pid==me else known[pid].get('speed')
            eta=max(0,math.ceil((goal-p[key])/speed)) if k=='science' and number(speed) and speed>0 else None
            if pid==me:credit(k,round(fraction*50)+10,f'胜利进度 {p[key]}/{goal}')
            elif fraction>=.8 or (eta is not None and eta<=15):
                threats.append(dict(player=pid,route=k,progress=[p[key],goal],eta=eta))
    for pid,r in known.items():
        religion=r.get('founded')
        if number(religion) and religion>=0 and 'religion' not in excluded:
            converted=sum(other.get('majority')==religion for other in [f,*known.values()])
            if converted>=max(2,len(known)):
                threats.append(dict(player=pid,route='religion',majorities_seen=converted,scope='known_only'))
        eta=r.get('culture_eta')
        if number(eta) and 0<eta<=15 and 'culture' not in excluded:
            threats.append(dict(player=pid,route='culture',eta=eta))
    lost=[pid for pid,r in known.items() if r.get('owns_capital') is False]
    if len(lost)>=2 and 'domination' not in excluded:
        threats.append(dict(route='domination',lost_home_capitals=lost,holder_unknown=True))
    eta=f.get('culture_eta')
    if number(eta) and eta>0:credit('culture',max(12,65-min(eta,53)),f'引擎文化倒计时 {eta}')
    if (f.get('tourism') or 0)>0:credit('culture',6,'已产生旅游业绩')
    caps=f.get('original_capitals')
    if number(caps) and caps>0:credit('domination',10+round(50*caps/max(1,(total or caps+1)-1)),f'已持有 {caps} 座外国原始首都')
    faith=f.get('religion');founded=number(faith) and faith>=0
    units=Counter(u.get('type') for u in row.get('units',{}).values())
    if founded:
        converted=sum(r.get('majority')==faith for r in known.values())
        credit('religion',10+round(45*converted/max(1,(total or len(known)+1)-1)),f'已有宗教，已遇文明中 {converted} 个以其为主流')
    elif units['UNIT_GREAT_PROPHET']:credit('religion',12,'已拥有先知；先核查激活位置与名额')
    elif f.get('no_prophet') is True:
        excluded['religion']='特性禁止获得大预言家，保留信仰经济'
    else:
        from ..extensions import get_registry
        for hook in get_registry().strategy_race_hooks:
            hook(row, excluded)
    if 'religion' not in excluded and not founded and not units['UNIT_GREAT_PROPHET']:
        if number(faith) and (f.get('religion_slots') is not None and f['religion_slots']<=0):
            excluded['religion']='没有剩余创教名额'
        elif (f.get('prophet_rate') or 0)>0:credit('religion',4,'先知竞争中，尚未创教')
    cap=o.get('max_turns')
    if not number(cap) or cap<=0:excluded['score']='无已知回合上限'
    elif cap-turn>25:excluded['score']='离限时结算尚远，仅作保底'
    else:credit('score',20,'接近限时结算，核对全局分数')
    if prior in ROUTES and prior not in excluded:credit(prior,5,'保留原计划，避免小幅变动导致频繁转线')
    ranking=sorted([{'route':k,'label':LABELS[k],'weight':sum(i['points'] for i in reasons),
                     'evidence':reasons,'enabled':row.get('enabled',{}).get(k)}
                    for k,reasons in score.items() if k not in excluded and reasons],key=lambda x:-x['weight'])
    leaders=[r['route'] for r in ranking[:2]]
    flight = None
    travelled, goal, speed = own.get('science'), own.get('science_needed'), f.get('flight_speed')
    if ('science' not in excluded and all(number(n) for n in (travelled,goal,speed))
            and goal>0 and travelled>=0 and speed>=0 and (travelled>0 or speed>0)):
        left=max(0, goal-travelled)
        flight=dict(travelled=travelled, goal=goal, speed=speed, remaining=left,
                    eta=math.ceil(left/speed) if speed else (0 if left==0 else None),
                    basis='仅按已生效航速，不计在建站；达到目标仍须核实引擎结算。')
    return {'primary':leaders[0] if leaders else 'undecided','backup':leaders[1] if len(leaders)>1 else None,
            'ranking':ranking,'unavailable':excluded,'threats':threats,'flight':flight,
            'coverage':{'met_alive':len(known),'original_majors':total},
            'meaning':'权重为启发式机会排序，不是胜率。未遇对手未计；无证据不排名。总军力不代表前线优势。分数线按回合上限粗筛。'}


def recommend(row, prior='auto', tasks=None):
    from .profiles import profile
    if not row.get('overview') or type(row.get('turn')) is not int:raise ValueError('无法核实当前回合和国情')
    turn=row['turn'];o=row['overview'];f=row['facts'];kit=row['kit'];active=row.get('phase')=='PLAYER_TURN'
    row['profile']=profile(kit['civilization']['type'],kit['leader']['type'])
    routes=race(row,prior); focus=routes['primary']; jobs=[]; watch=[]
    if not active:
        return {'turn':turn,'boot':row['game'].get('boot'),'phase':row['phase'],'can_issue_orders':False,
                'stance':'终局，核验结算' if row['phase']=='GAME_OVER' else '等待玩家回合',
                'victory':routes,'agenda':[],'more':0,'next':'get_session_state'}
    def add(priority,card,why,do,tool,when=1,**params):
        jobs.append({'priority':priority,'reason':why,'next':do,'tool':tool,'params':params,
                     'review':turn+when,'card':card,'stop':CARDS_BY_ID[card]['stop']})
    blockers={b for b in [row.get('first_blocker'),*row.get('blocking',{}).values()] if b and b!='NONE'}
    units=row.get('units',{});cities=row.get('cities',{});mode=row.get('modes',{})
    wars=[i for i,r in row.get('known',{}).items() if r.get('war')]
    notices=' '.join(str(r.get('type') or '') for r in row.get('notifications',{}).values()).upper()
    if not row.get('blockers_available'):watch.append('阻塞项列表不可用，结束回合前另查待决事项')
    for slug,(pattern,tool) in MODE_CHECKS.items():
        if mode.get(slug) is True and re.search(pattern,notices):
            card=CARDS_BY_ID['mode-'+slug]
            add(84,card['id'],'本局模式与当前通知匹配：'+card['title'],card['advice'],tool,0)
    if 'CONGRESS' in notices or any('CONGRESS' in b for b in blockers):
        add(99,'diplomacy-world-congress','会议通知或阻塞','只在会中根据当前议案、目标和成本准备选票；查回执后再结束回合。','get_council_panel',0)
    if 'GREAT_PERSON' in notices:
        add(90,'economy-great-people','伟人通知','查资格、职业点放弃成本和赞助报价；比较激活期限及候选池等待。','get_great_people',0)
    if routes['flight']:
        flight=routes['flight']
        add(88,'victory-science',f"剩 {flight['remaining']} 光年，实际速度 {flight['speed']}，恒速余轮：{flight['eta'] if flight['eta'] is not None else '未知'}",
            '不计在建站；复核外交得分机会、铝和供电。一次性科技枯竭后比较供工、物流与商业。','get_space_race_details')
    if blockers:add(99,'opening-recon-and-threat-read',', '.join(sorted(blockers)),'核对待决项；先处理会阻塞操作的决策，不自动跳过。','get_pending_decisions',0)
    if routes['threats']:add(98,'victory-defense-against-leader',str(routes['threats']),'比较自己抵达胜利的时间，按威胁选择科研干扰、游客防守或议会反制。','get_victory_progress',0)
    if tasks:
        for task in tasks.get('tasks',[]):
            if task['status']=='open' and task['due']<=turn:
                add(94,'victory-path-review',task['task_id']+'：'+task['title'],'复核承诺，凭证据完成、延期或取消。','advisor_plan',0,op='list')
    if not cities and o.get('city_count')==0:
        add(97,'opening-recon-and-threat-read','尚未建立首都','先核对淡水与首圈粮锤；比较原地与移动损失。','get_movable_units',0,include_exhausted=True)
    pressure=any((c.get('danger') or 0)>0 for c in cities.values())
    army=f.get('military'); count=f.get('combat_units')
    superior=[pid for pid,p in row.get('known',{}).items() if number(p.get('military')) and number(army) and p['military']>1.5*army]
    undermanned=bool(cities and number(count) and count<len(cities))
    if not pressure and (undermanned or superior):
        why=[]
        if undermanned:why.append(f'{len(cities)} 城仅 {count} 支战斗单位')
        if superior:why.append(f'已遇对手 {superior} 总军力超过我方约 1.5 倍')
        add(85,'opening-early-defense','；'.join(why),'先核对邻接、关系和威胁方向。边城缺防且敌军到场更快时，优先升级、购买或训练守军，暂停远征和非关键奇观。','get_diplomacy')
    hostile_neighbors=[pid for pid,p in row.get('known',{}).items()
                       if not p.get('war') and p.get('relation') in ('DIPLO_STATE_UNFRIENDLY','DIPLO_STATE_DENOUNCED')]
    unwalled=[c.get('name') or str(cid) for cid,c in cities.items() if c.get('walls')==0]
    if hostile_neighbors and unwalled and not wars:
        add(84,'opening-early-defense',f'不友善/谴责邻国 {hostile_neighbors}，且无城墙城市：{", ".join(unwalled[:4])}',
            '和平窗口期提前给边城补城墙并预备机动远程，切勿等宣战才买墙救火；城心买兵前先清出城心单位防 STACKING_CONFLICT。','get_diplomacy',2)
    if wars:add(88,'military-war-and-peace',f'正在与 {wars} 交战','先比较前线与守城兵力、增援到达、净伤害和撤退条件，再选继续或议和。','get_diplomacy')
    if number(o.get('gold_per_turn')) and o['gold_per_turn']<0 and number(o.get('gold')):
        runway=math.ceil(max(o['gold'],0)/-o['gold_per_turn'])
        add(96 if runway<=3 else 74,'economy-gold-spend',f'按当前净收入，金库约 {runway} 回合耗尽','保留关键升级与守备费用；补商路，核对维护费与交易。','get_trade_routes')
    faith_bank=o.get('faith')
    if number(faith_bank) and faith_bank>=400 and (f.get('no_prophet') is True or (number(f.get('religion')) and f['religion']>=0)):
        add(76 if faith_bank>=800 else 64,'economy-faith-spending',f'信仰储备已达 {int(faith_bank)} 且无创教消耗',
            '及时转化为雄伟壮丽买移民/工人、召回英雄、赞助关键伟人、买宗教/结社建筑或老兵堂买兵，避免长期闲置。','get_great_people',3)
    low_heroes=f.get('heroes_low_life')
    if isinstance(low_heroes,str) and low_heroes.strip():
        add(92,'mode-heroes',f'英雄剩余寿命紧迫：{low_heroes}',
            '尽快用完剩余充能、安排常规守军交接前线防务，并评估是否预留信仰召回。','get_heroes',0)
    idle_gp=f.get('idle_great_people')
    if isinstance(idle_gp,str) and idle_gp.strip():
        add(87,'economy-great-people',f'场上存在未激活伟人：{idle_gp}',
            '核对每个伟人的激活地块前提（如大科需圣地/学院、大工需在建奇观或航天中心），先用 get_heroes 或 get_gp_advisor 查合法格，避免长期闲置。','get_heroes',1)
    promotable=f.get('promotable_units')
    if isinstance(promotable,str) and promotable.strip():
        add(85,'military-promotions-retreat',f'可立即晋升单位 ID：{promotable}',
            '逐个调用 get_unit_promotions 评估；注意 promote_unit 会立刻回血但清空当回合剩余移动力与攻击。','get_movable_units',0,include_exhausted=True)
    idle_builders=f.get('idle_builders')
    if isinstance(idle_builders,str) and idle_builders.strip():
        add(70,'cities-citizen-tiles',f'休眠/未行动建造者：{idle_builders}',
            '用 get_builder_tasks 安排改良高产出格、战略/奢侈资源或修复受损格，避免工人空转或裸露被蛮族俘获。','get_builder_tasks',2)
    if (f.get('open_slots') or 0)>0:add(91,'opening-policies','政策槽未满','补齐政策，比较下一轮实际生产、维护和相邻收益。','get_policies',0)
    if (f.get('titles') or 0)>0:
        ss=mode.get('secret-societies');add(66,'mode-secret-societies' if ss else 'cities-loyalty-occupation','有可用总督头衔','比较可加入结社和总督的实际边际收益；占领城市有危机时先处理忠诚。','get_secret_societies' if ss else 'get_governors',2)
    for k,c in cities.items():
        cid=int(k); name=c.get('name') or str(k); risk=c.get('danger')
        if risk is None:watch.append(f'{name} 周边敌情未知，不能当作安全')
        elif risk>0:add(100,'military-army-mix',f'{name} 三格内有 {risk} 支可见敌军','先查战线；保护远程和非战斗单位，比较购买、升级、征兵与现造到场速度。','advisor_front',0,x=c['x'],y=c['y'],radius=4)
        rate=c.get('loyalty_per_turn');loy=c.get('loyalty')
        if number(rate) and rate<0:
            eta=math.ceil(loy/-rate) if number(loy) else None
            add(97 if eta is None or eta<=5 else 79,'cities-loyalty-occupation',f'{name} 忠诚每回合 {rate}，按现速归零：{eta if eta is not None else "未知"}','核对总督、驻军、人口与时代压力；无稳定方案则暂缓深入。','inspect_city',city_id=cid)
        if c.get('queue')==0:
            add(89,'cities-production-queue',f'{name} 生产队列为空','结合胜利方向和当前威胁选择下一项。','advisor_city',0,city_id=cid,focus=focus if focus in ROUTES else 'auto')
        if f.get('royal_society') and c.get('project'):
            step='仅余一轮，除非能提前实际结算否则留工。' if c.get('project_turns')==1 else '核工人余次、到位、同城贡献资格；比较不献与献后最晚就绪点。'
            add(82,'cities-production-queue',f"{name} 皇家学会供工候选：{c['project']}",step,'inspect_city',0,city_id=cid)
        if c.get('power_ok') is False:add(80,'cities-power-repair',f'{name} 供电不足','核对受损建筑、燃料与发电覆盖。','get_city_recovery',city_id=cid)
        if number(c.get('food_surplus')) and c['food_surplus']<=0:
            add(83 if c['food_surplus']<0 else 63,'cities-citizen-tiles',f'{name} 净粮 {c["food_surplus"]}，住房 {c.get("housing")}','先看住房和市民分配，再决定切粮、国内商路或保留冲刺产能。','inspect_city',2,city_id=cid)
        elif number(c.get('housing')) and number(c.get('pop')) and (c['housing']-c['pop'])<=1 and (c.get('food_surplus') or 0)>0:
            add(68,'cities-growth-capacity',f'{name} 人口 {int(c["pop"])} 逼近住房 {c["housing"]}，正受减速惩罚',
                '优先补粮仓、水磨、农场/牧场、水渠或提升宜居度，解除 SLOW GROWTH 瓶颈。','inspect_city',3,city_id=cid)
    if any(o.get(k)=='NONE' for k in ('research','civic')):
        add(90,'mode-tree-randomizer' if mode.get('tree-randomizer') else 'opening-research-civics','科技或市政未选择','根据实际可选前置比较近期军事解锁、经济和区域需求。','get_research_choices',0)
    for uid,u in units.items():
        if u.get('type')=='UNIT_SETTLER':
            add(93,'expansion-site-choice','有开拓者待安置','比较候选点、护送与路径；有敌情先确保安全。','advisor_expansion',unit_id=int(uid))
        if u.get('type')=='UNIT_GREAT_PROPHET':add(92,'religion-found','已有先知','核对合法激活地块与剩余信条。','get_heroes',0)
        if number(u.get('hp')) and u['hp']<=35:
            add(86,'military-promotions-retreat',f'单位 {uid} 剩余 {u["hp"]} 生命','查看安全撤离、换位和治疗机会。','get_unit_reach',0,unit_id=int(uid))
    if number(f.get('route_cap')) and number(f.get('routes')) and f['route_cap']>f['routes']:
        add(72,'economy-trade-routes',f'商路 {f["routes"]}/{f["route_cap"]}','空闲商人先派遣，否则比较补商人与当前生产。','get_trade_routes',2)
    if number(f.get('era_score')) and number(f.get('gold_threshold')) and f['gold_threshold']>f['era_score'] and mode.get('dramatic-ages'):
        soon=number(f.get('era_min')) and f['era_min']-turn<=8
        add(95 if soon else 65,'mode-dramatic-ages',f'距黄金时代尚差 {f["gold_threshold"]-f["era_score"]} 分，最早结束回合 {f.get("era_min")}','只计可兑现的时代分，复核非首都忠诚风险。','get_dramatic_ages_status')
    if number(f.get('religion')) and f['religion']<0 and 'religion' not in routes['unavailable'] and number(f.get('prophet_cost')):
        eta=None
        if number(f.get('prophet_points')) and (f.get('prophet_rate') or 0)>0:eta=max(0,math.ceil((f['prophet_cost']-f['prophet_points'])/f['prophet_rate']))
        add(81 if focus=='religion' else 45,'religion-found',f'按当前点数到先知门槛：{eta if eta is not None else "未知"} 回合，未创教名额 {f.get("religion_slots")}','未创教名额不等于剩余先知；先核对领走情况和竞争者，再决定是否冲项目。','get_great_people',2)
    if cities and not undermanned and all(c.get('danger')==0 for c in cities.values()) and not wars and all(r.get('war') is False for r in row.get('known',{}).values()):
        add(71 if len(cities)<4 else 35,'expansion-vs-build','当前城市三格内未报告可见敌军，不等于外围安全','比较未占土地、到达时间和忠诚；无合适地块则转核心建设，不为扩张而宣战。','get_global_settle_advisor',4)
    if focus in ROUTES:
        card=CARDS_BY_ID['victory-'+('diplomatic' if focus=='diplomacy' else focus)]
        add(60,card['id'],f'当前倾向：{LABELS[focus]}',card['advice'],card['tools'][0],5)
    else:add(57,'victory-path-review','缺少能区分路线的证据','先探索、铺设基础设施，遇到对手后重新评估。','get_victory_progress',5)
    speed_mult=f.get('game_speed_mult')
    std_turn=turn*100.0/speed_mult if number(speed_mult) and speed_mult>0 else float(turn)
    city_cnt=o.get('city_count') if number(o.get('city_count')) else len(cities)
    sci_rate=o.get('science')
    if std_turn>=80 and city_cnt and city_cnt<4 and (f.get('original_capitals') or 0)==0:
        add(73,'victory-path-review',f'按标准速折算约 T{int(std_turn)} 仅 {int(city_cnt)} 城，扩张节奏偏慢',
            '补开拓者或择机夺城，避免中后期产能与区域位全面落后。','get_global_settle_advisor',4)
    if std_turn>=120 and number(sci_rate) and sci_rate<60 and focus in ('science','domination','undecided'):
        add(75,'victory-path-review',f'按标准速折算约 T{int(std_turn)} 科研仅 {sci_rate}/回合，主线节奏滞后',
            '收束非核心基建与无明确收益奇观，优先补齐核心学院/图书馆/大学与工业体系并登记阶段计划。','advisor_victory',4)
    follow_up={'economy-great-people':'advisor_great_person',
               'cities-production-queue':'advisor_city', 'victory-science':'advisor_research',
               'cities-power-repair':'advisor_builders', 'cities-citizen-tiles':'advisor_builders',
               'opening-policies':'advisor_policies', 'opening-research-civics':'advisor_research',
               'diplomacy-envoys':'advisor_diplomacy', 'military-war-and-peace':'advisor_front'}
    from ..extensions import get_registry
    for hook in get_registry().strategy_agenda_hooks:
        hook(row, jobs, follow_up)
    agenda=sorted(jobs,key=lambda j:-j['priority'])
    for job in agenda:
        if job['card'] in follow_up:
            job['after_read']=follow_up[job['card']]
            if job['card']=='cities-production-queue' and job['tool']=='inspect_city':
                job['after_read']='advisor_city'
    checks=[]
    for cadence,tools in [(5,['get_trade_routes','get_builder_tasks','get_great_people']),
                          (10,['get_policies','get_dedications','get_empire_resources','get_diplomacy']),
                          (20,['advisor_victory','get_culture_victory','get_space_race_details','get_religion_spread'])]:
        checks.append({'turn':turn+(-turn)%cadence,'every':cadence,'verify':tools})
    if pressure or undermanned or wars:
        stance='应急防御' if pressure else '复核战役' if wars else '补防与侦察'
    elif routes['threats']:stance='核查对手胜利时间与反制窗口'
    else:stance='发展与侦察'
    return {'turn':turn,'boot':row['game'].get('boot'),'phase':row['phase'],'can_issue_orders':active,
            'stance':stance,'reviews':checks,
            'civilization':kit['civilization'],'leader':kit['leader'],'profile':row['profile'],
            'uniques':{k:[x.get('type') for x in kit.get(k,[])] for k in ('unique_units','unique_districts','unique_buildings','unique_improvements')},
            'victory':routes,'facts':f,'overview':o,'modes':mode,'agenda':agenda[:16], 'more':max(0,len(agenda)-16),
            'pending':(tasks or {}).get('summary'),'watch':watch[:8],
            'checkpoints':{'now':['get_pending_decisions','get_movable_units'],'next_review':turn+min((j['review']-turn for j in agenda if j['review']>turn),default=3),
                           'event_triggers':['宣战或新敌情','重要单位解锁','奇观或先知被抢','时代转换','对手临近胜利']},
            'note':'仅读取玩家视角。优先级是检查顺序；不代选、不自动下令，所列候选仍须预览。'}

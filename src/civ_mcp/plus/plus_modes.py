"""Explicit game-mode mappings. Cache, settings and freshly loaded rules are different evidence."""
from contextlib import closing
import re
import sqlite3
import xml.etree.ElementTree as ET

PRESET = 'Standard-All'
GS = 'RULESET_EXPANSION_2'
XP = (GS,'RULESET_EXPANSION_1')
ALL = (*XP,'RULESET_STANDARD')
# ParameterId => ConfigurationId, DLC package, gameplay UpdateDatabase sentinel, rulesets, label
MODES = {
    'GameMode_Heroes': ('GAMEMODE_HEROES','Babylon','Babylon_Heroes_MODE.xml',ALL,'英雄与传奇'),
    'GameMode_Monopolies': ('GAMEMODE_MONOPOLIES','KublaiKhan_Vietnam','KublaiKhan_Vietnam_Monopolies_MODE.xml',ALL,'垄断与公司'),
    'GameMode_SecretSocieties': ('GAMEMODE_SECRETSOCIETIES','Ethiopia','Ethiopia_SecretSocieties_MODE.xml',XP,'秘密结社'),
    'GameMode_BarbarianClans': ('GAMEMODE_BARBARIAN_CLANS','BarbarianClansMode','BarbarianClansMode_GameplayData.xml',ALL,'蛮族氏族'),
    'GameMode_DramaticAges': ('GAMEMODE_DRAMATICAGES','Byzantium_Gaul','Byzantium_Gaul_DramaticAges_MODE.xml',XP,'戏剧性时代'),
    'GameMode_Apocalypse': ('GAMEMODE_APOCALYPSE','GranColombia_Maya','GranColombia_Maya_AI_MODE.xml',(GS,),'天启'),
    'GameMode_TowerDefense': ('GAMEMODE_TOWERDEFENSE','Portugal','Portugal_Improvements_MODE.xml',ALL,'僵尸防御'),
    'GameMode_Tree_Randomizer': ('GAMEMODE_TREE_RANDOMIZER','TreeRandomizer','TreeRandomizer_Technologies_MODE.xml',ALL,'随机科技与市政树'),
}


CAPABILITIES={k:('CAPABILITY_MEGADISASTERS' if k=='GameMode_Apocalypse' else
                 v[0].replace('GAMEMODE_','CAPABILITY_',1)) for k,v in MODES.items()}


def standard():
    return {'map':{'Map':'Continents.lua','MapSize':'MAPSIZE_STANDARD'},
            'game':{**dict.fromkeys(MODES,True),'Ruleset':GS,'GameSpeeds':'GAMESPEED_STANDARD',
                    'GameStartEra':'ERA_ANCIENT','CityStateCount':12,'NoBarbarians':0,
                    'NoDupeCivilizations':True,'NoDupeLeaders':True},
            'players':[{'leader':'RANDOM'} for _ in range(8)],'windowSeconds':240}


def extend(params):
    for k,(key,*_) in MODES.items():
        params[k]={'ConfigurationGroup':'Game','ConfigurationId':key,'Hash':0}
    params['Realism']={'ConfigurationGroup':'Game','ConfigurationId':'GAME_REALISM','Hash':0}


def validate(game):
    for k,(_,_,_,rules,label) in MODES.items():
        if k not in game: continue
        if type(game[k]) is not bool:
            raise ValueError(k+' 必须为布尔值')
        if game[k] and game['Ruleset'] not in rules:
            raise ValueError(label+' 不支持所选规则集')
    if game.get('GameMode_BarbarianClans') or game.get('GameMode_TowerDefense'):
        if game.get('NoBarbarians') not in (False,0):
            raise ValueError('氏族或僵尸模式不能禁用蛮族')
    if 'Realism' in game and (type(game['Realism']) is not int or not 0<=game['Realism']<=4):
        raise ValueError('Realism 须为整数 0–4')
    if game.get('GameMode_Apocalypse'):
        if game.get('Realism',4)!=4: raise ValueError('天启要求灾害强度 4')
        game['Realism']=4


def roster(db):
    with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as c:
        return [{'leader':l,'civilization':v} for l,v in c.execute(
            "SELECT DISTINCT LeaderType,CivilizationType FROM Players WHERE Domain='Players:Expansion2_Players' "
            "AND HumanPlayable=1 AND LeaderType GLOB 'LEADER_*' ORDER BY CivilizationType, LeaderType")]


def inventory(game,db):
    cached=set(); enabled={}; notes=[]
    try:
        with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as c:
            cached=set(c.execute("SELECT ParameterId,ConfigurationId FROM Parameters WHERE GroupId='GameModes'"))
    except sqlite3.Error as e: notes.append('配置缓存不可用: '+str(e))
    try:
        with closing(sqlite3.connect((db.parents[1]/'Mods.sqlite').resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as c:
            for guid,disabled in c.execute('SELECT lower(m.ModId), i.Disabled FROM Mods m JOIN ModGroupItems i USING(ModRowId) JOIN ModGroups g USING(ModGroupRowId) WHERE g.Selected=1'):
                enabled.setdefault(guid,set()).add(disabled)
    except sqlite3.Error as e: notes.append('启用组不可用: '+str(e))
    result={}
    for k,(key,folder,marker,_,label) in MODES.items():
        path=game/'DLC'/folder
        state={'label':label,'id':key,'cached':(k,key) in cached,'installed':False,'selected':None}
        try:
            info=ET.parse(path/(folder+'.modinfo'))
            guid=info.getroot().attrib['id'].lower()
            flags=enabled.get(guid)
            state['selected']=True if flags=={0} else False if flags=={1} else None
            config=ET.parse(path/'Data'/(folder+'_ConfigData.xml'))
            state['installed']=bool(config.find(f".//Parameters/Row[@ParameterId='{k}'][@ConfigurationId='{key}']") is not None
                and (path/'Data'/marker).is_file() and any(x.text==key for x in info.findall('.//ConfigurationValueMatches/ConfigurationId')))
        except (OSError,KeyError,ET.ParseError) as exc: state['error']=str(exc)
        result[k]=state
    return {'modes':result,'notes':notes,'evidence':'本机文件/选中组/上次配置缓存，非局内生效证明'}


def preflight(cfg,game,db):
    requested=[k for k in MODES if cfg['game'].get(k)]
    if not requested:return
    report=inventory(game,db)['modes']
    missing=[k for k in requested if not report[k]['installed'] or report[k]['selected'] is False]
    if missing:raise ValueError('模式组件缺失或已停用，不降级开局：'+','.join(missing))
    if cfg['game']['Ruleset']==GS:
        choices={row['leader']:row['civilization'] for row in roster(db)}
        selected=[p['leader'] for p in cfg['players'] if p['leader']!='RANDOM']
        unknown=set(selected)-choices.keys()
        if unknown: raise ValueError('当前 GS 配置缓存中无可选领袖：'+','.join(sorted(unknown))+'；请核对附加内容并刷新配置缓存')
        if cfg['game'].get('NoDupeCivilizations') and len({choices[l] for l in selected})!=len(selected):
            raise ValueError('所选领袖有重复文明')


def evidence(log):
    loaded={p.casefold() for p in re.findall(r'UpdateDatabase - Loading (?:[^\r\n]*[/\\])?([^/\\\r\n]+)',log,re.I)}
    return {k:marker.casefold() in loaded for k,(_,_,marker,_,_) in MODES.items()}


def mismatches(cfg,s):
    g=cfg['game']; expected={k:g[k] for k in MODES if k in g}
    if not expected:return {}
    expected.update(mapSize=cfg['map']['MapSize'],gameSpeed=g['GameSpeeds'],majorCount=len(cfg['players']),
                    cityStateCount=g.get('CityStateCount'),human=True,multiplayer=False,hotseat=False)
    if 'Realism' in g:expected['realism']=g['Realism']
    wrong={k:[v,s.get(k)] for k,v in expected.items() if v is not None and (type(s.get(k))!=type(v) or s[k]!=v)}
    if g.get('CityStateCount') is not None and (type(s.get('minorCount')) is not int or s['minorCount']!=g['CityStateCount']):
        wrong['minorCount']=[g['CityStateCount'],s.get('minorCount')]
    if not isinstance(s.get('mapScript'),str) or s['mapScript'].replace('\\','/').split('/')[-1].lower()!=cfg['map']['Map'].lower():
        wrong['mapScript']=[cfg['map']['Map'],s.get('mapScript')]
    for k,cap in CAPABILITIES.items():
        if g.get(k) and s.get(cap) is False:
            wrong[cap]=[True,False]
    return wrong


# Local settings and aggregate counts only. Never return unmet opponents' IDs/names.
PROBE = '''
field('mapSize',function() return GameInfo.Maps[Map.GetMapSize()].MapSizeType end)
field('mapScript',function() return MapConfiguration.GetValue('MAP_SCRIPT') end)
field('gameSpeed',function() return GameInfo.GameSpeeds[GameConfiguration.GetGameSpeedType()].GameSpeedType end)
field('majorCount',function() return #PlayerManager.GetWasEverAliveMajors() end)
field('minorCount',function() return #PlayerManager.GetAliveMinors() end)
field('cityStateCount',function() return GameConfiguration.GetValue('CITY_STATE_COUNT') end)
field('realism',function() return GameConfiguration.GetValue('GAME_REALISM') end)
local function modeFlag(id)
 local v=GameConfiguration.GetValue(id)
 if v==1 or v=='1' or v==true then return true end
 if v==0 or v=='0' or v==false then return false end
end
''' + ''.join(f"field('{k}',function() return modeFlag('{v[0]}') end)\n" for k,v in MODES.items())
PROBE += ''.join(f"field('{cap}',function() return GameCapabilities.HasCapability('{cap}') end)\n"
                 for cap in CAPABILITIES.values())

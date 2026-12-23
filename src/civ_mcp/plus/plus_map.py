"""Read-only Civ VI maps. Player, omniscient live and replay captures never share state."""
from __future__ import annotations

import io
import json
import math
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path


from civ_mcp.paths import ARCHIVE
BASE = ('terrain', 'borders', 'cities', 'roads', 'resources', 'features', 'coordinates')
LIVE = ('units', 'front', 'yields', 'religion', 'loyalty', 'trade', 'districts', 'improvements')
YIELDS = ('food', 'production', 'gold', 'science', 'culture', 'faith')
RUN_PATTERN = r'^[a-zA-Z0-9_-]{1,160}$'
XY = {'x': {'type': 'integer', 'minimum': 0}, 'y': {'type': 'integer', 'minimum': 0}}
TOOLS = [{
    'name': 'get_map_view',
    'description': ('只读六角地图 PNG。player 默认查询本地玩家实时视野，迷雾内不更新动态数据；'
                    'replay 仅供复盘，须显式指定历史 run_id 和 turn，离线全知，不还原玩家视野。'
                    '省略中心取全图；局部传 center_x/center_y 和可选 radius。'),
    'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': [], 'properties': {
        'perspective': {'type': 'string', 'enum': ['player', 'replay'], 'default': 'player'},
        'run_id': {'type': 'string', 'pattern': RUN_PATTERN,
                   'description': '仅复盘：mapstatic_ 与 .json 之间的完整文件名片段，不传路径。'},
        'turn': {'type': 'integer', 'minimum': 0, 'description': '仅复盘：必须为实际记录回合。'},
        'center_x': XY['x'], 'center_y': XY['y'],
        'radius': {'type': 'integer', 'minimum': 0, 'maximum': 64, 'default': 5,
                   'description': '局部六边形半径，不跨地图接缝。'},
        'layers': {'type': 'array', 'items': {'type': 'string', 'enum': list(BASE + LIVE)},
                   'uniqueItems': True, 'minItems': 1,
                   'description': '默认地形/边界/城市/道路/资源/地貌及实时单位；front 高亮可见敌军，trade 仅己方可见端点。'},
        'yield_type': {'type': 'string', 'enum': list(YIELDS), 'default': 'food'},
        'compare_yields': {'type': 'boolean', 'default': True,
                           'description': 'yields 图层附加 GameCore_Tuner 读数；以 InGame 为准。'},
        'include_tiles': {'type': 'boolean', 'description': '逐格明细，默认局部返回、全图不返回。'},
        'markers': {'type': 'array', 'maxItems': 32, 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['x', 'y'],
            'properties': {**XY, 'label': {'type': 'string', 'maxLength': 16}}}},
    }},
}]

# Registered separately by the unified server, never via the legacy map dispatcher.
OMNI_TOOL = {
    'name': 'get_omniscient_map',
    'description': ('仅全知模式、本地单人局：实时全知六角地图 PNG，含未探索地块、未遇文明城市、'
                    '隐形单位及未解锁资源。默认全图，传 center_x/center_y 可取局部；不是历史复盘。'),
    'inputSchema': deepcopy(TOOLS[0]['inputSchema']),
}
for _key in ('perspective', 'run_id', 'turn', 'compare_yields'):
    del OMNI_TOOL['inputSchema']['properties'][_key]
OMNI_TOOL['inputSchema']['properties']['layers']['description'] = (
    '默认地形/边界/城市/道路/资源/地貌及单位；front 高亮敌军，trade 连接图内各方商路端点。')


def _integer(value, name, maximum=2**31 - 1):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f'{name} must be an integer in 0..{maximum}')
    return value


def _options(args):
    if not isinstance(args, dict) or args.keys() - TOOLS[0]['inputSchema']['properties'].keys():
        raise ValueError('invalid get_map_view arguments')
    mode = args.get('perspective', 'player')
    if mode == 'replay':
        if not isinstance(args.get('run_id'), str) or not re.fullmatch(RUN_PATTERN, args['run_id']):
            raise ValueError('replay requires a complete run_id (not a path)')
        _integer(args.get('turn'), 'turn')
    elif mode != 'player' or 'run_id' in args or 'turn' in args:
        raise ValueError('only explicit replay accepts run_id and turn')
    center = None
    if 'center_x' in args or 'center_y' in args or 'radius' in args:
        center = (_integer(args.get('center_x'), 'center_x'), _integer(args.get('center_y'), 'center_y'),
                  _integer(args.get('radius', 5), 'radius', 64))
    for key in ('include_tiles', 'compare_yields'):
        if key in args and type(args[key]) is not bool:
            raise ValueError(f'{key} must be boolean')
    if args.get('yield_type', 'food') not in YIELDS:
        raise ValueError('invalid yield_type')
    layers = args.get('layers', list(BASE[:-1]) + (['units'] if mode == 'player' else []))
    if (not isinstance(layers, list) or not layers or any(s not in BASE + LIVE for s in layers)
            or len(set(layers)) != len(layers)):
        raise ValueError('invalid layers')
    markers = args.get('markers', [])
    if not isinstance(markers, list) or len(markers) > 32:
        raise ValueError('invalid markers')
    for m in markers:
        if not isinstance(m, dict) or m.keys() - {'x', 'y', 'label'}:
            raise ValueError('invalid marker')
        for key in XY:
            _integer(m.get(key), key)
        if not isinstance(m.get('label', ''), str) or not re.fullmatch(r'[^\x00-\x1f]{0,16}', m.get('label', '')):
            raise ValueError('invalid marker label')
    return mode, center, set(layers)


def _region(w, h, center):
    if not _integer(w, 'width', 512) or not _integer(h, 'height', 512) or w * h > 65536:
        raise ValueError('invalid map dimensions')
    if not center:
        return range(w * h)
    cx, cy, r = center
    if cx >= w or cy >= h:
        raise ValueError('center outside map')
    ids = []
    for y in range(max(0, cy-r), min(h, cy+r+1)):
        for x in range(max(0, cx-r), min(w, cx+r+1)):
            dq, dr = x - y//2 - (cx - cy//2), y - cy
            if max(abs(dq), abs(dr), abs(dq+dr)) <= r:
                ids.append(y*w+x)
    return ids


def _replay(run, turn, center):
    paths = [ARCHIVE / f'mapstatic_{run}.json', ARCHIVE / f'mapturns_{run}.jsonl']
    if any(p.resolve().parent != ARCHIVE.resolve() or not p.is_file() for p in paths):
        raise ValueError('missing mapstatic/mapturns pair for this run_id')
    with paths[0].open(encoding='utf-8-sig') as stream:
        static = json.load(stream)
    w, h = static['gridW'], static['gridH']
    region = _region(w, h, center)
    terrain, owners, roads = (static[key] for key in ('terrain', 'initialOwners', 'initialRoutes'))
    n = w*h
    if any(not isinstance(a, list) or len(a) != size or any(type(v) is not int for v in a)
           for a, size in ((terrain, 6*n), (owners, n), (roads, n))):
        raise ValueError('corrupt mapstatic arrays')
    start = current = _integer(static['initialTurn'], 'initialTurn')
    cities = static['initialCities']
    if turn < start:
        raise ValueError(f'turn predates snapshot T{start}')
    with paths[1].open(encoding='utf-8-sig') as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            t = _integer(row['turn'], 'delta turn')
            if t > turn:
                break
            if t < current or t > current + 1:
                raise ValueError(f'non-contiguous replay between T{current} and T{t}')
            current = t
            for key, data in (('owners', owners), ('roads', roads)):
                changes = row.get(key, [])
                if not isinstance(changes, list) or len(changes) % 2:
                    raise ValueError(f'bad {key} delta at T{t}')
                for i in range(0, len(changes), 2):
                    idx = _integer(changes[i], 'plot index', n-1)
                    if type(changes[i+1]) is not int:
                        raise ValueError('invalid delta value')
                    data[idx] = changes[i+1]
            cities = row.get('cities', cities)
    if current != turn:
        raise ValueError(f'no recorded T{turn}; last applied T{current}')
    tiles = {}
    for i in region:
        terr, feat, hills, river, coast, resource = terrain[i*6:i*6+6]
        tiles[i] = dict(x=i%w, y=i//w, visibility='omniscient', terrain=terr, feature=feat,
                        hills=bool(hills), river=bool(river), coastal=bool(coast), resource=resource,
                        owner=owners[i], road=roads[i])
    for c in cities:
        i = _integer(c['y'], 'city y', h-1)*w + _integer(c['x'], 'city x', w-1)
        if i in tiles:
            tiles[i]['city'] = {key: c[key] for key in ('pid', 'pop', 'name')}
    return tiles, dict(width=w, height=h, turn=turn, initial_turn=start, run_id=run,
                       perspective='replay', omniscient=True, source='mapstatic+mapturns',
                       players=static.get('players', []), warnings=[
                           '全知历史复盘；地形、地貌和资源固定于初始快照，未记录玩家视野、单位及产出。'])


# The player and omniscient probes share a wire format, not a visibility switch
# supplied by the caller. The player probe never fetches a fogged plot object.
_SCAN = r'''
local w,h=Map.GetGridSize()
local me=Game.GetLocalPlayer()
local function currentTurn()
    local ok,value=pcall(function() return Game.GetCurrentGameTurn() end)
    return ok and value or -1
end
local turn=currentTurn()
local player=Players[me]
if not player or me<0 then error('no local player') end
__GUARD__
local cx,cy,r=__CENTER__
local layers={__LAYERS__}
local function inside(x,y)
    if r<0 then return true end
    local q=x-math.floor(y/2)-cx+math.floor(cy/2)
    return math.max(math.abs(q),math.abs(y-cy),math.abs(q+y-cy))<=r
end
local function field(fn)
    local ok,v=pcall(fn)
    if not ok or v==nil then return '?' end
    return (tostring(v):gsub('[|;\r\n]','/'))
end
local records,count={},0
local function flush()
    if #records>0 then print('MV|'..table.concat(records,';')); records={} end
end
local function emit(...)
    local s=table.concat({...},'|')
    if #records>=6 then flush() end
    records[#records+1]=s
    count=count+1
end
local function yields(p)
    local a={}
    for j=0,5 do a[#a+1]=field(function() return p:GetYield(j) end) end
    return table.concat(a,',')
end
print('MH|'..turn..'|'..me..'|'..w..'|'..h)
__DETAILS__
__PLOTS__
if layers.trade then writeRoutes() end
flush()
print('MF|'..currentTurn()..'|'..Game.GetLocalPlayer()..'|'..count)
'''

_PLAYER_GUARD = r'''
local vis=PlayersVisibility[me]
if not vis then error('no local player visibility') end
'''

_PLAYER_PLOTS = r'''
for y=0,h-1 do
    for x=0,w-1 do
        if inside(x,y) and vis:IsRevealed(x,y)==true then
            local i=y*w+x
            if vis:IsVisible(x,y)==true then
                observe(i,Map.GetPlot(x,y),x,y)
            elseif not layers.core then
                emit('R',i)
            end
        end
    end
end
'''

_OMNI_GUARD = r'''
assert(GameConfiguration.GetValue('CIV6_PLUS_BOOT')=='__BOOT__' and me==__ME__
       and (turn==-1 or turn==__TURN__) and player:IsTurnActive()==__ACTIVE__
       and player:IsHuman()==true and GameConfiguration.IsAnyMultiplayer()==false
       and GameConfiguration.IsHotseat()==false, 'single-player map session changed')
'''

_OMNI_PLOTS = r'''
for y=0,h-1 do
    for x=0,w-1 do
        if inside(x,y) then observe(y*w+x,Map.GetPlot(x,y),x,y) end
    end
end
'''

_PLAYER_FILTERS = r'''
local known={[me]=true,[63]=true} -- Local player and barbarians.
local function knownOwner(pid)
    if pid<0 then return true end
    if known[pid]==nil then
        local ok,met=pcall(function() return player:GetDiplomacy():HasMet(pid) end)
        known[pid]=ok and met==true
    end
    return known[pid]
end
local function hiddenUnit(u) return vis:IsUnitVisible(u)~=true end
local function routeOrigin(c) return c:GetOwner()==me end
local function resource(p)
    local index=p:GetResourceType()
    if not index or index<0 then return '-' end
    local a=GameInfo.Resources[index]
    if not a or player:GetResources():IsResourceVisible(a.Hash)~=true then return '-' end
    if a.PrereqTech and player:GetTechs():HasTech(GameInfo.Technologies[a.PrereqTech].Index)~=true then return '-' end
    if a.PrereqCivic and player:GetCulture():HasCivic(GameInfo.Civics[a.PrereqCivic].Index)~=true then return '-' end
    return a.ResourceType
end
'''

_OMNI_FILTERS = r'''
local function knownOwner(pid) return true end
local function hiddenUnit(u) return false end
local function routeOrigin(c) return true end
local function resource(p)
    local index=p:GetResourceType()
    if not index or index<0 then return '-' end
    return GameInfo.Resources[index].ResourceType
end
'''

_DETAILS = r'''
local function unit(i,u)
    if hiddenUnit(u) or (u.IsDelayedDeath and u:IsDelayedDeath()) then return end
    local pid=u:GetOwner()
    if not knownOwner(pid) then return end
    local hostile=field(function()
        return pid==63 or (pid~=me and player:GetDiplomacy():IsAtWarWith(pid))
    end)
    local name=field(function()
        local index=u.GetUnitType and u:GetUnitType() or u:GetType()
        return GameInfo.Units[index].UnitType
    end)
    emit('U',i,pid,name,hostile)
end
local function units(i,x,y)
    if Units and Units.GetUnitsInPlotLayerID and MapLayers then
        local us=Units.GetUnitsInPlotLayerID(x,y,MapLayers.ANY)
        for _,u in pairs(us or {}) do unit(i,u) end
    else
        local us=Map.GetUnitsAt(x,y)
        if us then for u in us:Units() do unit(i,u) end end
    end
end
-- Join only cities already observed in this view. Never dereference a hidden
-- destination city to discover its coordinates, even for a local trade route.
local cityPlots,routes={},{}
local function trackRoutes(c,i)
    local pid=c:GetOwner()
    cityPlots[pid]=cityPlots[pid] or {}
    cityPlots[pid][c:GetID()]=i
    if routeOrigin(c) then
        for _,route in ipairs(c:GetTrade():GetOutgoingRoutes() or {}) do
            routes[#routes+1]={i,route.DestinationCityPlayer,route.DestinationCityID}
        end
    end
end
local function writeRoutes()
    for _,route in ipairs(routes) do
        local owner=cityPlots[route[2]]
        local dst=owner and owner[route[3]]
        if dst then emit('T',route[1],dst) end
    end
end
local function observe(i,p,x,y)
    local res=layers.resources and field(function() return resource(p) end) or '-'
    if res=='?' then res='-' end
    local owner=p:GetOwner()
    emit('V',i,p:GetTerrainType(),knownOwner(owner) and owner or '?',field(function() return p:GetRouteType() end),
         res,p:GetFeatureType(),p:GetDistrictType(),p:GetImprovementType(),p:IsRiver() and 1 or 0,
         layers.yields and yields(p) or '-')
    if (layers.units or layers.front) and not pcall(units,i,x,y) then
        emit('E',i,'units')
    end
    if layers.cities or layers.loyalty or layers.religion or layers.trade then
        local found,c=pcall(function() return Cities.GetCityInPlot(x,y) end)
        if not found then emit('E',i,'cities'); return end
        if c and knownOwner(c:GetOwner()) then
            emit('C',i,c:GetOwner(),c:GetPopulation(),field(function() return c:GetName() end),
                 layers.loyalty and field(function() return c:GetCulturalIdentity():GetLoyalty() end) or '?',
                 layers.religion and field(function() return c:GetReligion():GetMajorityReligion() end) or '?')
            if layers.trade and not pcall(trackRoutes,c,i) then emit('E',i,'trade') end
        end
    end
end
'''


def _query(center, layers, core=False, *, omni_session=None):
    flags = {'core'} if core else layers
    guard, plots, filters = _PLAYER_GUARD, _PLAYER_PLOTS, _PLAYER_FILTERS
    if omni_session is not None:
        guard = (_OMNI_GUARD.replace('__BOOT__', omni_session['boot'])
                 .replace('__ME__', str(omni_session['player']))
                 .replace('__TURN__', str(omni_session['turn']))
                 .replace('__ACTIVE__', 'true' if omni_session['phase'] == 'PLAYER_TURN' else 'false'))
        plots, filters = _OMNI_PLOTS, _OMNI_FILTERS
    details = "local function observe(i,p) emit('Y',i,yields(p)) end" if core else filters + _DETAILS
    return (_SCAN.replace('__CENTER__', ','.join(map(str, center or (0, 0, -1))))
            .replace('__LAYERS__', ','.join(key+'=true' for key in sorted(flags)))
            .replace('__GUARD__', guard).replace('__PLOTS__', plots)
            .replace('__DETAILS__', details))


def _capture(lines):
    headers, footers, records = [], [], []
    for line in lines:
        if line.startswith('MH|'):
            headers.append(tuple(map(int, line[3:].split('|'))))
        elif line.startswith('MF|'):
            footers.append(tuple(map(int, line[3:].split('|'))))
        elif line.startswith('MV|'):
            records.extend(s.split('|') for s in line[3:].split(';'))
    if len(headers) != 1 or len(footers) != 1 or len(headers[0]) != 4:
        raise ValueError('incomplete map capture')
    turn, pid, w, h = headers[0]
    if pid < 0 or footers[0] != (turn, pid, len(records)):
        raise ValueError('map capture changed turn/player or lost records')
    return headers[0], records


def _number(value):
    if value == '?':
        return None
    n = float(value)
    if not math.isfinite(n):
        raise ValueError('invalid numeric field')
    return int(n) if n.is_integer() else n


def _yields(value):
    parts = value.split(',')
    if len(parts) != len(YIELDS):
        raise ValueError('incomplete yields')
    return dict(zip(YIELDS, map(_number, parts)))


def _player(api, center, layers, compare):
    return _live(api, center, layers, compare, omni=False)


def _check_omni_session(session):
    if (not isinstance(session.get('boot'), str) or not re.fullmatch('[0-9a-f]{24}', session['boot'])
            or session.get('phase') not in ('PLAYER_TURN', 'AI_TURN')
            or type(session.get('turn')) is not int or session['turn'] < 0
            or type(session.get('player')) is not int or session['player'] < 0
            or session.get('human') is not True or session.get('multiplayer') is not False
            or session.get('hotseat') is not False):
        raise ValueError('全知地图仅支持可确认身份的本地单人实时对局')


def _live(api, center, layers, compare, *, omni):
    before = dict(api.session())
    if omni:
        _check_omni_session(before)
    if type(before.get('turn')) is not int or before.get('phase') not in ('PLAYER_TURN', 'AI_TURN'):
        raise ValueError('no live turn available')
    code = _query(center, layers, omni_session=before if omni else None)
    identity, records = _capture(api.lua(code, state='InGame'))
    turn, me, w, h = identity
    ui_turn_available=turn!=-1
    if not ui_turn_available:
        turn=before['turn']
        identity=(turn,me,w,h)
    if before['turn'] != turn or before.get('player', me) != me:
        raise ValueError('turn or player changed before capture')
    tiles = {i: dict(x=i%w, y=i//w, visibility='unknown') for i in _region(w, h, center)}
    observed = 'omniscient' if omni else 'visible'
    warnings, trade = [], []
    if not ui_turn_available:
        warnings.append('界面未提供回合，以采集前后两次会话核对为准。')
    for kind, idx, *fields in records:
        i = int(idx)
        if i not in tiles:
            raise ValueError('record outside map view')
        tile = tiles[i]
        if kind in ('R', 'V') and tile['visibility'] != 'unknown':
            raise ValueError('conflicting map visibility records')
        if kind == 'R':
            tile['visibility'] = 'revealed'
            if fields:  # Legacy captures included a terrain ID; no live probe reads it now.
                tile['terrain'] = int(fields[0])
        elif kind == 'V':
            terrain, owner, road, res, feature, district, improvement, river, values = fields
            tile.update(visibility=observed, terrain=int(terrain), road=_number(road),
                        feature=int(feature), district=int(district), improvement=int(improvement), river=river=='1')
            if owner != '?':
                tile['owner'] = int(owner)
            if res.startswith('RESOURCE_') and 'resources' in layers:
                tile['resource'] = res
            if 'yields' in layers:
                tile['yields'] = _yields(values)
        elif tile['visibility'] == observed:
            if kind == 'C' and layers & {'cities', 'trade', 'loyalty', 'religion'}:
                pid, pop, name, loyalty, religion = fields
                city = dict(pid=int(pid), pop=int(pop), name=name)
                for k, v in [('loyalty', loyalty), ('religion', religion)]:
                    if k in layers:
                        city[k] = _number(v)
                tile['city'] = city
            elif kind == 'U' and layers & {'units', 'front'}:
                hostile = {'true': True, 'false': False}.get(fields[2])
                tile.setdefault('units', []).append(dict(pid=int(fields[0]), type=fields[1], hostile=hostile))
            elif kind == 'T' and 'trade' in layers:
                trade.append((i, int(fields[0])))
            elif kind == 'E' and fields[0] in ('units', 'cities', 'trade'):
                note = f'{fields[0]} 图层部分数据不可读，未观测不表示不存在。'
                if note not in warnings:
                    warnings.append(note)
    if omni and any(t['visibility'] != observed for t in tiles.values()):
        raise ValueError('incomplete omniscient map capture')
    for i, j in trade:
        origin = tiles[i].get('city')
        if (origin and (omni or origin['pid'] == me) and j in tiles and tiles[j].get('city')
                and tiles[j]['visibility'] == observed):
            tiles[i].setdefault('trade_to', []).append([j%w, j//w])
    if not omni and 'yields' in layers and compare:
        try:
            other, rows = _capture(api.lua(_query(center, layers, core=True), state='GameCore_Tuner'))
        except Exception:
            warnings.append('GameCore_Tuner 读取不完整，仅使用 InGame。')
        else:
            if other != identity:
                raise ValueError('GameCore and InGame identity mismatch')
            for kind, idx, value in rows:
                tile = tiles.get(int(idx))
                if kind == 'Y' and tile and tile['visibility'] == 'visible':
                    tile['gamecore_yields'] = _yields(value)
    after = api.session()
    if omni:
        _check_omni_session(after)
    keys = ('phase', 'turn', 'leader', 'run', 'player', 'mapSeed', 'gameSeed', 'boot', 'ruleset')
    if any(before.get(k) != after.get(k) for k in keys):
        raise ValueError('session changed during capture; discarded')
    meta = dict(width=w, height=h, turn=turn, player_id=me, source='InGame',
                perspective='omniscient' if omni else 'player', omniscient=omni, warnings=warnings)
    if omni:
        meta.update(boot=before['boot'], phase=before['phase'])
    return tiles, meta


# Civ VI's standard terrain sequence (Terrains rowid - 1), not a resource ID table.
_PALETTE = ('#88af67', '#b9b471', '#e6be79', '#939d8e', '#deeaef', '#438fa6', '#265476')
_PLAYERS = ('#ffcf56', '#68cedd', '#ed7863', '#6e94ff', '#dca0e6', '#72df9f',
            '#ff9f48', '#d470ab', '#b3df51', '#6ee7f0', '#f6aba7', '#ededcc')
_INK = '#10202e'


def _color(pid):
    return _PLAYERS[pid % len(_PLAYERS)]


def _mix(a, b, weight):
    return tuple(round(int(a[i:i+2], 16)*(1-weight)+int(b[i:i+2], 16)*weight) for i in (1, 3, 5))


def _adjacent(x, y):
    # Sides starting at the top vertex, clockwise, odd rows offset to the right.
    right = x + (y & 1)
    return ((right, y+1), (x+1, y), (right, y-1), (right-1, y-1), (x-1, y), (right-1, y+1))


def _render(tiles, meta, layers, markers, yield_type, tactical=None):
    from PIL import Image, ImageDraw, ImageFont

    def font(size):
        for name in ('msyh.ttc', 'DejaVuSans.ttf', 'arial.ttf'):
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                pass
        return ImageFont.load_default()

    small, medium, title = font(12), font(15), font(20)
    points = {(t['x'], t['y']): t for t in tiles.values()}
    xx, yy = zip(*points)
    x0, y0, x1, y1 = min(xx), min(yy), max(xx), max(yy)
    nx, ny = x1-x0+1, y1-y0+1
    dx = min(104, 1980/(nx+.5), 1380/(ny*.866+.29))
    r = dx / math.sqrt(3)
    width = max(660, math.ceil(dx*(nx+.5))+74)
    height = max(265, math.ceil((ny*1.5+.5)*r)+153)
    img = Image.new('RGB', (width, height), _INK)
    draw = ImageDraw.Draw(img)
    margin = (width-dx*(nx+.5))/2
    top = (height-153-(ny*1.5+.5)*r)/2+79

    def pos(x, y):
        return margin+dx*(x-x0+.5+(y&1)*.5), top+r*(1+1.5*(y1-y))

    def text(x, y, value, face=small, color='white', anchor='mm'):
        draw.text((x, y), str(value), font=face, anchor=anchor, fill=color, stroke_width=1, stroke_fill=_INK)

    def dot(x, y, size, color):
        draw.ellipse((x-size, y-size, x+size, y+size), fill=color, outline=_INK)

    def hexagon(x, y):
        return [(round(x+r*math.sin(i*math.pi/3)), round(y-r*math.cos(i*math.pi/3))) for i in range(6)]

    if meta['omniscient']:
        mode = 'OMNISCIENT LIVE' if meta['perspective'] == 'omniscient' else 'OMNISCIENT REPLAY'
    else:
        mode = f"PLAYER {meta['player_id']}   /   LIVE"
    if tactical:
        mode=f"{tactical.get('unit_type') or 'UNIT'}   /   {tactical['moves']} MP"
    color = '#f2bd57' if meta['omniscient'] else '#79e2ce'
    text(22, 24, f"{mode}     T{meta['turn']}", title, color, 'lm')
    text(width-22, 24, f'X {x0} - {x1}     Y {y0} - {y1}    +Y UP', medium, '#becfdd', 'rm')
    draw.line((22, 47, width-22, 47), fill='#405567')
    for a, b, size, offset in [(x0, x1, dx, 0), (y0, y1, 1.5*r, 1)]:
        step = next(i for i in (1, 2, 5, 10, 20, 50) if i*size >= 29)
        for k in range(a, b+1):
            if k % step == 0:
                if offset:
                    text(margin-16, pos(x0, k)[1], k, color='#a3bccc')
                else:
                    text(pos(k, 0)[0], 62, k, color='#a3bccc')
    for (x, y), t in points.items():
        px, py = pos(x, y)
        kind = t.get('terrain', -1)
        base = _PALETTE[kind//3 if kind < 15 else kind-10] if 0 <= kind <= 16 else '#808890'
        if 'terrain' not in layers:
            base = '#617987'
        fill = base
        if t['visibility'] == 'unknown':
            fill = '#1c3040'
        elif t['visibility'] == 'revealed':
            fill = _mix(base, _INK, .60)
        elif 'yields' in layers:
            amount = t.get('yields', {}).get(yield_type)
            fill = '#4f6471' if amount is None else _mix('#344666', '#f1db65', min(max(amount/6, 0), 1))
        elif 'borders' in layers and t.get('owner', -1) >= 0:
            fill = _mix(base, _color(t['owner']), .62)
        draw.polygon(hexagon(px, py), fill=fill, outline='#273c4a')
        if 'terrain' in layers and 0 <= kind < 15 and kind%3 and dx >= 11:
            peak = .45*r if kind%3 == 2 else .2*r
            draw.line([(px-.44*r, py+.16*r), (px, py-peak), (px+.44*r, py+.16*r)], fill='#42514b', width=2)
        if 'features' in layers and t.get('feature', -1) >= 0:
            dot(px, py-r*.55, max(1, r*.10), '#c0ebd4')
        if 'features' in layers and t.get('river'):
            draw.line((px-.37*r, py+.48*r, px+.32*r, py+.48*r), fill='#65deff', width=2)
    for (x, y), t in points.items():
        px, py = pos(x, y)
        corners = hexagon(px, py)
        owner = t.get('owner', -1)
        for j, neighbor in enumerate(_adjacent(x, y)):
            other = points.get(neighbor, {})
            if 'borders' in layers and owner >= 0 and other.get('owner') != owner:
                edge = (corners[j], corners[(j+1)%6])
                draw.line(edge, fill=_INK, width=4)
                draw.line(edge, fill=_color(owner), width=2)
            if 'roads' in layers and t.get('road') is not None and t['road'] >= 0:
                if other.get('road') is not None and other['road'] >= 0 and j < 3:
                    draw.line(((px, py), pos(*neighbor)), fill='#764b32', width=3)
        if 'roads' in layers and t.get('road') is not None and t['road'] >= 0:
            dot(px, py, max(1, dx*.07), '#e0b486')
        if 'trade' in layers:
            for destination in t.get('trade_to', []):
                draw.line(((px, py), pos(*destination)), fill='#fbe482', width=3)
    if tactical:
        def coord(row):return row['x'],row['y']
        def shown(q):return points.get(q,{}).get('visibility')=='visible'
        for cell in tactical['reachable']:
            q=coord(cell)
            if not shown(q):continue
            x,y=pos(*q)
            inset=[(x+.87*(a-x),y+.87*(b-y)) for a,b in hexagon(x,y)]
            draw.line(inset+inset[:1],fill='#133747',width=5)
            draw.line(inset+inset[:1],fill='#63fbeb',width=3)
        for prev,step in zip(tactical['path'],tactical['path'][1:]):
            a,b=coord(prev),coord(step)
            if shown(a) and shown(b) and b in _adjacent(*a):
                segment=(pos(*a),pos(*b))
                draw.line(segment,fill=_INK,width=7)
                draw.line(segment,fill='#ffda64' if step['turn']<=1 else '#ebeff5',width=3)
        for cell,label,hue in [(tactical,'起','#89fff4'),(tactical.get('target'),'目标','#f3f6fe'),
                               (tactical.get('landing'),'落点','#ffda64')]:
            if not cell or not shown(coord(cell)):continue
            x,y=pos(*coord(cell));d=max(11,min(19,r*.35))
            dot(x,y,d,hue);dot(x,y,d-2,_INK);text(x,y,label,color=hue)
    labels = []
    for (x, y), t in points.items():
        px, py = pos(x, y)
        if 'resources' in layers and t.get('resource', -1) not in (-1, None):
            a, b, d = px-r*.44, py-r*.1, max(2, r*.17)
            draw.polygon([(a, b-d), (a+d, b), (a, b+d), (a-d, b)], fill='#ffe168', outline=_INK)
        if 'districts' in layers and t.get('district', -1) >= 0:
            draw.rectangle((px+.15*r, py-.4*r, px+.5*r, py-.05*r), fill='#cd9afc', outline=_INK)
        if 'improvements' in layers and t.get('improvement', -1) >= 0:
            draw.rectangle((px-.5*r, py+.19*r, px-.15*r, py+.44*r), fill='#ffeedd', outline=_INK)
        if 'coordinates' in layers and dx >= 54:
            text(px, py+r*.58, f'{x},{y}')
        c = t.get('city')
        if c and layers & {'cities', 'loyalty', 'religion', 'trade'}:
            d = min(11, max(4, dx*.28))
            dot(px, py, d+2, 'white')
            dot(px, py, d, _color(c['pid']))
            label = [f"P{c['pid']}", str(c['name']).removeprefix('LOC_CITY_NAME_')[:20]]
            if 'loyalty' in layers:
                label.append('L:'+str(c.get('loyalty') if c.get('loyalty') is not None else '?'))
            if 'religion' in layers:
                label.append('R:'+str(c.get('religion') if c.get('religion') is not None else '?'))
            labels.append((px, py-d-11, ' '.join(label), 'white'))
        if 'yields' in layers and dx >= 20 and t.get('yields'):
            value = t['yields'][yield_type]
            text(px, py, '?' if value is None else value)
        if layers & {'units', 'front'} and t.get('units'):
            u = t['units'][0]
            a, b, d = px+r*.36, py+r*.32, min(10, max(4, dx*.14))
            draw.polygon([(a, b-d), (a+d, b+d), (a-d, b+d)], fill=_color(u['pid']), outline=_INK)
            if 'front' in layers and any(unit['hostile'] for unit in t['units']):
                outline = hexagon(px, py)
                draw.line(outline+[outline[0]], fill='#ff445e', width=3)
    for m in markers:
        px, py = pos(m['x'], m['y'])
        d = min(20, max(9, dx*.40))
        draw.ellipse((px-d, py-d, px+d, py+d), outline='#fc556e', width=3)
        if m.get('label'):
            labels.append((px, py+d+9, m['label'], '#ff98a4'))
    occupied = []
    for x, y, label, hue in reversed(labels):
        half = min((width-12)/2, draw.textlength(label, font=small)/2+4)
        x = max(half+5, min(width-half-5, x))
        for delta in (0, 39, -18, 57):
            yy = y+delta
            if 56 < yy < height-57 and not any(abs(yy-b)<17 and abs(x-a)<half+c for a,b,c in occupied):
                draw.rounded_rectangle((x-half, yy-8, x+half, yy+8), radius=3, fill=_INK)
                text(x, yy-1, label, color=hue)
                occupied.append((x, yy, half))
                break
    for k, name in enumerate(('Grass', 'Plains', 'Desert', 'Tundra', 'Snow', 'Coast', 'Ocean')):
        a = 21+86*k
        draw.rectangle((a, height-44, a+11, height-33), fill=_PALETTE[k])
        text(a+16, height-39, name, color='#c7dbdf', anchor='lm')
    legend = 'City: ring   /   Resource: diamond'
    if layers & {'units', 'front'}:
        legend += '   /   Unit: triangle'
    if 'front' in layers:
        legend += '   /   Hostile: red'
    if 'yields' in layers:
        legend += f'   /   {yield_type.upper()}: navy 0 -> yellow 6+'
    if tactical:
        legend='青框：本回合可达    /    金线：本回合路径    /    白线：后续路径    /    落点为预计位置，非行动回执'
    text(21, height-16, legend, color='#a3bccc', anchor='lm')
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    meta['image_size'] = list(img.size)
    meta['grid'] = {'orientation': 'odd rows right; +Y up', 'x_range': [x0, x1], 'y_range': [y0, y1],
                    'origin_px': list(pos(x0, y0)), 'column_px': dx, 'row_px': -1.5*r}
    return buf.getvalue()


def dispatch(name, args, api):
    if name != 'get_map_view':
        raise ValueError('unknown map tool')
    mode, center, layers = _options(args)
    unavailable = []
    if mode == 'replay':
        tiles, result = _replay(args['run_id'], args['turn'], center)
        unavailable = sorted(layers.intersection(LIVE))
        layers.difference_update(LIVE)
    else:
        tiles, result = _player(api, center, layers, args.get('compare_yields', True))
    return _output(args, center, layers, tiles, result, unavailable)


def omniscient(args, api):
    from ..preferences import player
    if player():
        raise ValueError('玩家视角不可调用全知地图')
    if not isinstance(args, dict) or args.keys() - OMNI_TOOL['inputSchema']['properties'].keys():
        raise ValueError('invalid get_omniscient_map arguments')
    _, center, layers = _options(args)
    tiles, result = _live(api, center, layers, False, omni=True)
    return _output(args, center, layers, tiles, result, [])


def _output(args, center, layers, tiles, result, unavailable):
    markers = args.get('markers', [])
    if any(m['x'] >= result['width'] or m['y']*result['width']+m['x'] not in tiles for m in markers):
        raise ValueError('marker outside requested view')
    cities = []
    units = []
    trade = []
    differences = []
    for t in tiles.values():
        xy = {'x': t['x'], 'y': t['y']}
        if 'city' in t and layers & {'cities', 'trade', 'religion', 'loyalty'}:
            cities.append({**xy, **t['city'], 'owner': t.get('owner')})
        if layers & {'units', 'front'}:
            units.extend({**xy, **u} for u in t.get('units', []))
        if 'trade' in layers:
            trade.extend({**xy, 'to': dest} for dest in t.get('trade_to', []))
        if 'gamecore_yields' in t and t['gamecore_yields'] != t['yields']:
            differences.append({**xy, 'InGame': t['yields'], 'GameCore_Tuner': t['gamecore_yields']})
    result.update(ok=True, layers=sorted(layers), unavailable_layers=unavailable,
                  visibility=dict(Counter(t['visibility'] for t in tiles.values())), markers=markers)
    if layers & {'cities', 'trade', 'religion', 'loyalty'}:
        result['cities'] = cities
    if layers & {'units', 'front'}:
        result['units'] = units
    if 'trade' in layers:
        result['trade'] = trade
        result['warnings'].append('商路连接图内各方起终点，不表示实际路径。' if result['omniscient'] else
                                  '商路为己方起点与当前视野内终点连线，不表示实际路径。')
    if 'yields' in layers:
        result['yields'] = dict(primary='InGame', field=args.get('yield_type', 'food'),
                                compared=sum('gamecore_yields' in t for t in tiles.values()),
                                differences=differences[:50], difference_count=len(differences))
    if args.get('include_tiles', center is not None):
        result['tiles'] = list(tiles.values())
    result['_png'] = _render(tiles, result, layers, markers, args.get('yield_type', 'food'))
    return result

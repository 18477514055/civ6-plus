"""Typed in-process ASGI transport. Never contact an external dashboard."""
import asyncio
import httpx
import json
import re
import secrets
import threading
from pathlib import Path
from .plus_modes import PROBE


def save_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.' + secrets.token_hex(6) + '.tmp')
    try:
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def tool(name, description, props=None, required=()):
    return {'name': name, 'description': description, 'inputSchema': {
        'type': 'object', 'properties': props or {}, 'required': list(required), 'additionalProperties': False}}


CORE = '''
local id = Game.GetLocalPlayer()
local p = Players[id]
local function field(k,f)
 local ok,v=pcall(f)
 if ok and v~=nil then print('PLUS|'..k..'|'..tostring(v)) end
end
field('turn',function() return Game.GetCurrentGameTurn() end)
field('player',function() return id end)
field('team',function() return p:GetTeam() end)
field('alive',function() return p:IsAlive() end)
local haveWinner,winner,victoryIndex=pcall(Game.GetWinningTeam)
if haveWinner and type(winner)=='number' then
 field('winningTeam',function() return winner end)
 if winner>=0 and type(victoryIndex)=='number' and victoryIndex>=0 then
  field('victoryIndex',function() return victoryIndex end)
  field('victoryType',function()
   for v in GameInfo.Victories() do if v.Index==victoryIndex then return v.VictoryType end end
  end)
 end
end
field('leader',function() return PlayerConfigurations[id]:GetLeaderTypeName() end)
field('ruleset',function() return GameConfiguration.GetValue('RULESET') end)
field('run',function() return GameConfiguration.GetValue('GC_NATIVE_RUN') end)
field('boot',function() return GameConfiguration.GetValue('CIV6_PLUS_BOOT') end)
field('gameSeed',function() return GameConfiguration.GetValue('GAME_SYNC_RANDOM_SEED') end)
field('mapSeed',function() return MapConfiguration.GetValue('RANDOM_SEED') end)
'''
UI = CORE + PROBE + '''
field('active',function() return p:IsTurnActive() end)
field('human',function() return p:IsHuman() end)
field('canEndTurn',function() return UI.CanEndTurn() end)
field('multiplayer',function() return GameConfiguration.IsAnyMultiplayer() end)
field('hotseat',function() return GameConfiguration.IsHotseat() end)
field('inFrontEnd',function() return UI.IsInFrontEnd() end)
field('loading',function()
 local c=ContextPtr:LookUpControl('/InGame/LoadScreen')
 if c then return not c:IsHidden() end
end)
'''


def fields(lines):
    out = {}
    for line in lines:
        if line.startswith('PLUS|'):
            _, key, value = line.split('|', 2)
            if key in ('boot','run','leader','ruleset'):
                pass
            elif re.fullmatch(r'-?\d+', value):
                value = int(value)
            elif value in ('true', 'false'):
                value = value == 'true'
            out[key] = value
    return out


class Resident:
    @property
    def player_view(self):
        return False

    def __init__(self, data, running):
        self.data = Path(data)
        self.running = running
        self.loop = self.app = None
        self.closing = threading.Event()

    def bind(self, app):
        if self.app is not None:
            raise RuntimeError('A civ6 plus session already owns this process')
        self.loop = asyncio.get_running_loop()
        self.closing.clear()
        self.app = app

    def unbind(self):
        self.closing.set()
        self.app = self.loop = None

    async def _dispatch(self, app, path, payload):
        transport=httpx.ASGITransport(app=app,client=('127.0.0.1',0))
        async with httpx.AsyncClient(transport=transport,base_url='http://internal.invalid',trust_env=False) as client:
            r=await client.get(path) if payload is None else await client.post(path,json=payload)
        if len(r.content)>16*1024*1024:raise ValueError('Response too large')
        if r.status_code!=200:raise RuntimeError(f'Expanded {r.status_code}: {r.text[:320]}')
        return r.json()

    def request(self, path, payload=None, timeout=25):
        # A single dispatch, no proxy, redirects or automatic reposts.
        if not path.startswith('/api/'):
            raise ValueError('Invalid resident route')
        loop,app=self.loop,self.app
        if not app or not loop or not loop.is_running():
            raise RuntimeError('civ6 plus runtime not active')
        try:
            caller=asyncio.get_running_loop()
        except RuntimeError:
            caller=None
        if caller is loop:raise RuntimeError('Use a worker thread for synchronous Plus calls')
        future=asyncio.run_coroutine_threadsafe(self._dispatch(app,path,payload),loop)
        try:
            return future.result(timeout=timeout)
        except TimeoutError:
            future.cancel()
            raise TimeoutError('OUTCOME_UNKNOWN: internal route timed out; inspect receipt, never replay') from None

    def get(self, path):
        return self.request(path)

    def preflight(self):
        if self.app is None:raise RuntimeError('civ6 plus runtime not active')
        paths={getattr(r,'path','') for r in self.app.routes}
        if not {'/api/test/native-lua','/api/test/lua-states'} <= paths:
            raise RuntimeError('缺少内置游戏路由')
        self.levy_ready = '/api/plus/levy' in paths
        self.play_ready = '/api/plus/play' in paths
        return '/api/plus/unit-order' in paths

    def lua(self, code, state='InGame', *, run=None):
        if state not in ('GameCore_Tuner', 'InGame'):
            raise ValueError('Unknown state')
        r = self.request('/api/test/native-lua', {'code':code, 'state':state,
                         'read_only':run is None, 'expected_run':run or ''})
        if (r.get('complete') is not True or r.get('lua_ok') is not True or
                r.get('replayed') is not False or r.get('state') != state or
                r.get('read_only') is not (run is None) or (run and r.get('expected_run') != run)):
            raise RuntimeError('Lua receipt: '+str(r.get('lines', [])[-3:])[:420])
        return [s for s in r['lines'] if s != '[GC_HTTP] OK']

    def session(self):
        if not self.running():
            return {'phase':'OFFLINE', 'canAct':False, 'tunerConnected':False}
        s = {'phase':'UNAVAILABLE', 'canAct':False, 'tunerConnected':False}
        try:
            # native-lua refreshes state indices on the resident connection. A cached
            # menu state must not keep the launcher waiting after the world loads.
            core_error = None
            try:
                core = fields(self.lua(CORE, 'GameCore_Tuner'))
            except Exception as exc:
                core_error = str(exc)
                core = {}
            states = [v['name'] for v in self.get('/api/test/lua-states')['states']]
            s.update(tunerConnected=bool(states), gameCoreReady=states.count('GameCore_Tuner') == 1,
                     inGameReady=states.count('InGame') == 1, phase='LOADING')
            if not s['gameCoreReady']:
                if 'MainMenu' in states or 'FrontEnd' in states:
                    s['phase'] = 'MENU'
                return s
            if core_error:
                raise RuntimeError(core_error)
            s.update(core)
            if s.get('alive') is False or (s.get('winningTeam') is not None and s['winningTeam'] >= 0):
                s.update(phase='GAME_OVER', outcome='DEFEAT' if s.get('alive') is False else
                         ('UNKNOWN' if 'team' not in s else 'VICTORY' if s['team']==s['winningTeam'] else 'DEFEAT'))
                return s
            if not s['inGameReady'] or type(core.get('turn')) is not int:
                return s
            ui = fields(self.lua(UI))
            if any(core[k] != ui[k] for k in core.keys() & ui.keys()):
                return dict(s, phase='UNKNOWN', error='world changed between probes')
            s.update(ui)
            if s.get('loading') or s.get('inFrontEnd') or not s.get('leader') or s.get('player',-1)<0:
                return s
            if s.get('active') is True and s.get('human') is True:
                s.update(phase='PLAYER_TURN', canAct=True)
            elif s.get('active') is False:
                s['phase'] = 'AI_TURN'
            return s
        except Exception as exc:
            return dict(s, phase='UNAVAILABLE', canAct=False, error=str(exc)[:400])

    def require_lab(self, run=None):
        """Verify an active local single-player human turn (works for both lab and normal saves)."""
        s = self.session()
        if (s.get('phase') != 'PLAYER_TURN' or
                s.get('hotseat') is not False or s.get('multiplayer') is not False or
                s.get('human') is not True or type(s.get('turn')) is not int):
            raise ValueError('当前不是本地单人玩家回合')
        if run is not None and run != '':
            if not isinstance(run, str):
                raise ValueError('run 须为字符串')
            if re.fullmatch('GC_PLUS_[0-9a-f]{24}', run):
                if s.get('run') != run:
                    raise ValueError('当前不是指定的本地单人测试回合')
                path = self.data / 'runs' / f'{run}.json'
                if path.is_file():
                    receipt = json.loads(path.read_text(encoding='utf8'))
                    for k in ('boot', 'run', 'leader', 'gameSeed', 'mapSeed', 'ruleset', 'player'):
                        if s.get(k) is None or s[k] != receipt.get(k):
                            raise ValueError('测试局身份不符: ' + k)
            elif run not in (s.get('run'), s.get('boot'), '0', 'current'):
                raise ValueError('对局标识与当前单人局不符')
        return s

    def mark_lab_used(self, session_info, action_desc: str) -> None:
        """Record an audit trail when cheat/lab writes touch a single-player game."""
        try:
            key = str(session_info.get('boot') or session_info.get('run') or 'local')
            safe_key = re.sub(r'[^A-Za-z0-9_-]', '_', key)[:48]
            path = self.data / 'lab_audit' / f'{safe_key}.json'
            history = []
            if path.is_file():
                data = json.loads(path.read_text(encoding='utf8'))
                if isinstance(data, dict) and isinstance(data.get('events'), list):
                    history = data['events'][-99:]
            history.append({'turn': session_info.get('turn'), 'action': action_desc})
            save_json(path, {'boot': session_info.get('boot'), 'run': session_info.get('run'), 'lab_used': True, 'events': history})
        except Exception:
            pass

"""Configuration, deployment checks and start receipts for Civ6 MCP Plus."""
import copy
import hashlib
import json
import re
import time
from pathlib import Path
from . import plus_modes as modes
from .plus_api import save_json

BUILTINS = Path(__file__).with_name('presets')

NODE = '\t\t<LuaContext ID="AIStartup" FileName="UI/FrontEnd/AIStartup" Hidden="1" />'


def verify_xml(xml, bak):
    orig = bak.read_bytes().decode('utf-8-sig').splitlines()
    now = xml.read_bytes().decode('utf-8-sig').splitlines()
    if not orig or now.count(NODE)!=1 or [line for line in now if line!=NODE]!=orig:
        raise ValueError('启动注入与备份不匹配；请先核对安装状态和游戏版本')


def backup(path, data):
    old = path.read_bytes()
    dest = data/'backups'/(path.name+'.'+hashlib.sha256(old).hexdigest()+'.bak')
    dest.parent.mkdir(exist_ok=True, parents=True)
    if not dest.exists():
        dest.write_bytes(old)
    if dest.read_bytes()!=old:
        raise IOError('备份校验失败 '+str(dest))
    return old


def put(path, raw, data):
    old = backup(path,data) if path.exists() else None
    if raw==old:
        return
    try:
        path.write_bytes(raw)
        if path.read_bytes()!=raw:
            raise IOError('写入核验失败')
    except BaseException:
        if old is not None:
            path.write_bytes(old)
        else:
            path.unlink(missing_ok=True)
        raise


def named(data, name):
    if not isinstance(name,str) or not re.fullmatch(r'[\w-]{1,48}',name) or name.lower() in ('last','default',modes.PRESET.lower()):
        raise ValueError('预设名用 1–48 个中文、字母、数字、下划线或连字符，保留 last/default')
    return data/'presets'/('p_'+name+'.json')


def config(defaults, cfg, preset, data, last, manifest):
    if preset is None:
        preset = 'last' if cfg is None and last.exists() else 'default'
    obj = copy.deepcopy(defaults)
    sources=[]
    if preset==modes.PRESET:
        sources.append(modes.standard())
    elif preset!='default':
        src=last if preset=='last' else named(data,preset)
        if preset!='last' and not src.exists():
            from ..extensions import get_registry
            for d in [BUILTINS, *get_registry().preset_dirs]:
                cand = d / src.name
                if cand.exists():
                    src = cand
                    break
        sources.append(json.loads(src.read_text(encoding='utf-8-sig')))
    if cfg is not None:
        sources.append(cfg)
    for patch in sources:
        if not isinstance(patch,dict) or patch.keys()-defaults.keys()-{'leader'}:
            raise ValueError('不支持的配置字段，参考 civ6_options')
        for k,v in patch.items():
            if k=='leader':
                if 'players' in patch:raise ValueError('leader 与 players 不可同时覆盖')
                obj['players'][0]['leader']=v
            elif k in ('map','game'):
                if not isinstance(v,dict):
                    raise ValueError(k+' 须为对象')
                obj[k].update(v)
            else:
                obj[k]=copy.deepcopy(v)
    if any(type(obj[k]) is not bool for k in ('enabled','dryRun','autoStart')):
        raise ValueError('开关必须为布尔值')
    if type(obj['windowSeconds']) is not int or not 5<=obj['windowSeconds']<=900:
        raise ValueError('windowSeconds: 5–900')
    spec=json.loads(manifest.read_text(encoding='utf-8-sig'))
    modes.extend(spec['parameters'])
    modes.validate(obj['game'])
    for group in ('game','map'):
        for k,v in obj[group].items():
            p=spec['parameters'].get(k,{})
            if p.get('ConfigurationGroup')!=group.title() or p.get('Array') or type(v) not in (str,int,bool):
                raise ValueError('非法参数或不支持数组: '+k)
            if isinstance(v,str) and not re.fullmatch(r'[\w .-]{1,130}',v):
                raise ValueError('非法参数值: '+k)
        seed=obj[group].pop(group.title()+'RandomSeed',obj[group+'Seed'])
        if seed is not None and (type(seed) is not int or not -2**31<=seed<2**31):
            raise ValueError('种子必须是 32 位有符号整数')
        obj[group+'Seed']=seed
    size=next((row for row in spec['MapSizes'] if row['Domain']=='StandardMapSizes' and row['MapSizeType']==obj['map']['MapSize']),None)
    players=obj['players']
    if not size or not isinstance(players,list) or not size['MinPlayers']<=len(players)<=size['MaxPlayers']:
        raise ValueError('地图尺寸未知，或参与人数超出尺寸上限/下限')
    cs=obj['game'].get('CityStateCount',size['DefaultCityStates'])
    if type(cs) is not int or not size['MinCityStates']<=cs<=size['MaxCityStates']:
        raise ValueError('城邦数超出地图范围')
    for i,p in enumerate(players):
        if not isinstance(p,dict) or p.keys()-{'slot','leader','human','difficulty'}:
            raise ValueError('玩家字段无效')
        p.setdefault('slot',i); p.setdefault('human',i==0); p.setdefault('leader','RANDOM')
        if type(p['slot']) is not int or p['slot']!=i or p['human'] is not (i==0):
            raise ValueError('单人局：槽位从 0 连续排列，0 为唯一人类')
        if not isinstance(p['leader'],str) or not re.fullmatch(r'RANDOM|LEADER_[A-Za-z0-9_]+',p['leader']) or ('difficulty' in p and not re.fullmatch('DIFFICULTY_[A-Z_]+',p['difficulty'])):
            raise ValueError('领袖或难度 Type 非法')
    if preset==modes.PRESET and (len(players)!=8 or cs!=12 or obj['map']['MapSize']!='MAPSIZE_STANDARD'
            or obj['game']['GameSpeeds']!='GAMESPEED_STANDARD' or not all(obj['game'].get(k) for k in modes.MODES)):
        raise ValueError('Standard-All 固定标准尺寸/速度、8 文明、12 城邦、八模式；其他组合请使用自定义配置')
    return obj


def presets(args, resolve, data):
    action=args['action']
    if action=='list':
        from ..extensions import get_registry
        roots = (BUILTINS, data/'presets', *get_registry().preset_dirs)
        return {'presets':['default','last',modes.PRESET]+sorted({p.stem[2:] for root in roots if root.is_dir() for p in root.glob('p_*.json')})}
    name=args.get('name')
    if action=='show':
        return resolve(args.get('config'),name)
    if action!='save':
        raise ValueError('action: list/show/save')
    path=named(data,name)
    if (path.exists() or (BUILTINS/path.name).exists()) and args.get('overwrite') is not True:
        raise FileExistsError('已存在同名预设')
    obj=resolve(args.get('config'))
    save_json(path,obj)
    return {'preset':name,'config':obj}


def verify(s, cfg, stamp, lab):
    expected={'boot':stamp,'ruleset':cfg['game']['Ruleset'],'player':0}
    if lab:
        expected['run']='GC_PLUS_'+stamp
    leader=cfg['players'][0]['leader']
    if leader!='RANDOM':
        expected['leader']=leader
    for k in ('gameSeed','mapSeed'):
        if cfg[k] is not None:
            expected[k]=cfg[k]
    missing=[k for k in ('turn','leader','ruleset','gameSeed','mapSeed','boot','player') if s.get(k) is None]
    if missing:
        return '缺少: '+','.join(missing)
    if lab and (s.get('hotseat') is not False or s.get('multiplayer') is not False):
        return '无法确认独立单人模式'
    if not lab and s.get('run') not in (None, '', 0, '0'):
        return '普通局残留测试标识'
    wrong={k:[v,s.get(k)] for k,v in expected.items() if s.get(k)!=v}
    wrong.update(modes.mismatches(cfg,s))
    return wrong


def log_baseline(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b''


def wait(api, cfg, stamp, lab, timeout, started, logs, seal, previous_mod_log=None):
    until=time.monotonic()+timeout
    phase='LOAD_TIMEOUT'
    session={}
    marker='[AIStartup] PLUS_BOOT='+stamp
    requests=0
    callback_errors=[]

    def finish(phase, **fields):
        # seal() rewrites a watched file. Doing this on HostGame, before the
        # frontend has delivered its callbacks, can hot-unload their context.
        # start_game also seals in finally on exceptions and early aborts.
        if requests or phase == 'DRY_RUN':
            seal()
        return dict(phase=phase, boot=stamp, host_requests=requests,
                    callback_errors=callback_errors, **fields)

    def recent(name):
        p=logs/name
        if not p.exists() or p.stat().st_mtime < started-1:
            return ''
        raw=p.read_bytes()
        if name=='Modding.log' and previous_mod_log and raw.startswith(previous_mod_log):
            raw=raw[len(previous_mod_log):]
        return raw.decode('utf-8-sig',errors='replace')
    while time.monotonic()<until:
        if getattr(api,'closing',None) is not None and api.closing.is_set() is True:
            raise RuntimeError('服务关闭，停止等待；启动结果未知，重连后先核查当前局')
        text=recent('Lua.log')
        markers=list(re.finditer(r'\[AIStartup\] PLUS_BOOT=([^\s]+)', text))
        first=next((i for i,m in enumerate(markers) if m[0]==marker),None)
        if first is not None:
            if any(m[1]!=stamp for m in markers[first+1:]):
                return finish('WRONG_WORLD',detail='启动期间出现另一个 boot，未重发')
            segment=text[markers[first].end():]
            entries=[line for line in segment.splitlines() if '[AIStartup]' in line]
            callback_errors = re.findall(r'Runtime Error: [^\r\n]*?(AIStartup\.lua:\d+:[^\r\n]*)', segment)[-4:]
            requests=sum('已请求开局' in line for line in entries)
            dry=cfg['dryRun'] and any('只写参数，不调用 HostGame' in line for line in entries)
            if requests>1:
                return finish('REPEATED_BOOT')
            for message in entries:
                for key,reason in (('超出','EXPIRED'),('!!','CONFIG_FAILED'),('success=false','CONFIG_FAILED'),('已在会话','SESSION_EXISTS')):
                    if key in message:
                        if requests and reason=='SESSION_EXISTS':
                            continue  # same boot reloaded and refused to re-host
                        return finish(reason,detail=message)
            if dry:
                return finish('DRY_RUN',log=entries[-32:])
            if requests:
                phase='HOST_REQUESTED'
                mod=recent('Modding.log').lower()
                if 'rollback to vanilla' in mod:
                    return finish('DATABASE_ROLLBACK')
                if 'LoadGameViewStateDone' in segment and 'finished apply settings' in mod:
                    session=api.session()
                    if time.monotonic()>=until:
                        break
                    if session.get('phase')=='PLAYER_TURN' and session.get('canAct') is True:
                        mismatch=verify(session,cfg,stamp,lab)
                        if mismatch:
                            return finish('WRONG_WORLD',detail=mismatch,session=session)
                        enabled=[k for k in modes.MODES if cfg['game'].get(k)]
                        if enabled:
                            evidence=modes.evidence(mod)
                            missing=[k for k in enabled if not evidence[k]]
                            unknown=[k for k in enabled if session.get(modes.CAPABILITIES[k]) is not True]
                            if missing or unknown:
                                return finish('MODE_UNVERIFIED',missing_database_load=missing,
                                              unverified_capabilities=unknown,session=session)
                            session['modeDatabaseLoads']=evidence
                        if lab:
                            save_json(api.data/'runs'/(session['run']+'.json'),session)
                        return finish('READY',session=session,lab=lab)
            else:
                phase='CONFIG_TIMEOUT'
        time.sleep(min(1.5,max(0,until-time.monotonic())))
    return finish(phase,timeout=True,session=session,next='仅核对 get_session_state 与原 boot，勿重复开局')

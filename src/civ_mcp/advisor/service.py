"""Advisor endpoints. Never send player observations to a model or issue orders."""
from __future__ import annotations

from contextlib import closing
import json
import re
import sqlite3

from ..extensions import get_registry
from ..plus.plus_api import tool
from ..plus.plus_observe import _dump
from ..preferences import SEARCH, settings
from . import cloud, coach, daily, districts, neural, plans, retrieval, strategy, terrain
from .cards import TOPICS
from .library import LIBRARY, LOOKUP, STATS, related
from .profiles import profile, all_profiles

_ID = {'type': 'integer', 'minimum': 0, 'maximum': 2147483647}
_BOOT = {'type': 'string', 'pattern': '^[a-f0-9]{24}$'}
_PRIOR = {'prior': {'type': 'string', 'enum': ['auto', *strategy.ROUTES]}}


def _items(fields, limit, minimum=0):
    return {'type': 'array', 'maxItems': limit, 'minItems': minimum, 'uniqueItems': True,
            'items': {'type': 'object', 'properties': fields, 'required': list(fields),
                      'additionalProperties': False}}


_EXPANSION_TOOLS = [t for t in terrain.TOOLS if t['name'] == 'advisor_expansion']
_DELEGATE = {
    'advisor_expansion': terrain.dispatch,
    **{item['name']: coach.dispatch for item in coach.CONSOLIDATED_TOOLS},
    **{item['name']: daily.dispatch for item in daily.TOOLS},
}
TOOLS = [
    tool('advisor_status', '离线列出顾问、策略库及模型配置状态；不测试网络、不返回地址或凭据。'),
    tool('advisor_search', '攻略检索，返回来源与适用规则。省略 mode 使用 advisor_status 所列偏好。keyword=关键词，local=本机向量和重排，cloud=云端向量和重排（会发送查询和攻略文本，勿含隐私）。完整卡片 id 不联网。', {
        'query': {'type': 'string', 'minLength': 1, 'maxLength': 1000},
        'topic': {'type': 'string', 'enum': list(TOPICS)},
        'limit': {'type': 'integer', 'minimum': 1, 'maximum': 10}, 'semantic': {'type': 'boolean'},
        'mode':{'type':'string','enum':list(SEARCH)},'sources_only':{'type':'boolean'},
        'ruleset':{'type':'string','enum':['GS','all'],'default':'GS','description':'GS 排除仅原版/迭起兴衰适用的旧规则；all 用于跨版本对照。完整 ID 不受此过滤影响。'},
        'leader':{'type':'string','pattern':'^LEADER_[a-zA-Z0-9_]{1,128}$','description':'仅在该领袖的专属攻略中检索，使用 advisor_profile 的 Type。'}}, ['query']),
    tool('advisor_profile', '传文明和领袖 Type 离线查询差异打法；只给一个时匹配候选，留空则读本局传承。模组特性以本局为准。', {
        'civilization': {'type': 'string', 'pattern': '^CIVILIZATION_[a-zA-Z0-9_]{1,128}$'},
        'leader': {'type': 'string', 'pattern': '^LEADER_[a-zA-Z0-9_]{1,128}$'}}),
    tool('advisor_turn', '状态驱动总教练（合并原实地复核）：读取当前局势、7步回合最优执行顺序、优先事项、跨回合复查与到期计划，并自动联动 3,600+ 攻略库给出 1–2 条匹配要点。可选 review 参数做手填专项复核。严格零代操。', {**_PRIOR,'since':_ID,'review':{'type':'object'}}),
    tool('advisor_victory', '六条胜利方向比较、已遇对手威胁及不适用原因。权重不是胜率。', _PRIOR),
    tool('advisor_districts', '最多六个本地城市/区域请求，联合比较可见落点、占地和保留格。当前引擎收益与未来估算分列；detail=true 展开候选。', {
        'requests': _items({'city_id': _ID, 'district_type': {'type': 'string', 'pattern': '^DISTRICT_[a-zA-Z0-9_]{1,120}$'}}, 6, 1),
        'reserved': _items({'x': _ID, 'y': _ID}, 64), 'detail': {'type': 'boolean'}}, ['requests']),
    tool('advisor_plan', '本局本机战略任务。list/history 只读；变更需玩家回合、boot、turn、task_id。add 需 title、due（绝对回合）；done/defer/cancel 需 revision 和 evidence，defer 另需新 due。不下游戏命令。', {
        'boot': _BOOT, 'turn': _ID, 'op': {'type': 'string', 'enum': ['list','history','add','done','cancel','defer']},
        'task_id': {'type':'string','maxLength':96}, 'due': _ID, 'revision': _ID,
        **{k: {'type':'string','maxLength':n} for k,n in [('title',240),('condition',800),('evidence',1200)]}}),
    *_EXPANSION_TOOLS,
    *coach.CONSOLIDATED_TOOLS,
    *daily.TOOLS,
]


def all_tools():
    return [*TOOLS, *get_registry().advisor_tools]


def status():
    cfg=settings(); remote=cloud.status(LIBRARY); native=neural.status(LIBRARY)
    ready = remote['configured'] if cfg['search']=='cloud' else native['available'] if cfg['search']=='local' else False
    profs = all_profiles()
    reg = get_registry()
    return {'tools': [s['name'] for s in all_tools()], 'topics': list(TOPICS), 'cards': len(LIBRARY),**STATS,
            'profiles':len(profs), 'civilizations':len({item[0] for item in profs}),
            'default_search':cfg['search'],'search_modes':list(SEARCH),
            'cloud':remote,'local':native,'embedding_configured': ready,
            'rerank_configured':ready, 'network_tested': False,
            'extensions':reg.loaded,
            'automatic_orders': False, 'plan_scope': 'local / boot / turn'}


def _plan_dir(api):
    return api.data


def _plan(api, args):
    s = api.session()
    boot, turn = s.get('boot'), s.get('turn')
    if not re.fullmatch('[a-f0-9]{24}', str(boot)) or type(turn) is not int:
        raise ValueError('无法核实 Plus 对局标识和回合；不读写计划')
    if s.get('phase') not in {'PLAYER_TURN', 'AI_TURN', 'GAME_OVER'}:
        raise ValueError('当前阶段无法核实计划归属')
    if args.get('op', 'list') not in {'list','history'}:
        if not s.get('canAct') or s['phase'] != 'PLAYER_TURN' or not {'boot','turn'} <= args.keys():
            raise ValueError('变更计划必须在玩家回合提供 boot 和 turn')
    if args.get('boot', boot) != boot or args.get('turn', turn) != turn:
        raise ValueError('计划的对局或回合已改变，刷新后再决定')
    return plans.manage(_plan_dir(api), **{**args, 'boot':boot, 'turn':turn})


def _review(api, row, since):
    """Read only a user-visible baseline from this branch, without storing a new one."""
    path = api.data/'observations.sqlite3'
    if not re.fullmatch('[a-f0-9]{24}',str(row['game'].get('boot'))):
        return {'status':'not_bound'}
    if since is not None and since>=row['turn']:
        raise ValueError('since 应指定早于当前回合的玩家简报')
    missing={'status':'baseline_missing','next':'用 get_turn_brief 留下玩家视角基准，后续回合再比较。'}
    if not path.exists():return missing
    game=_dump([row['game'],'player'])
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
            db.execute('BEGIN')
            head=db.execute('SELECT branch,last_turn FROM heads WHERE game=?',(game,)).fetchone()
            if not head:return missing
            if head[1]>row['turn']:return {'status':'rewind','next':'用 get_turn_brief 建立读档分支基准。'}
            old=db.execute('SELECT data FROM turns WHERE game=? AND turn<? AND (? IS NULL OR turn=?) ORDER BY turn DESC LIMIT 1',
                           (f'{game}:{head[0]}',row['turn'],since,since)).fetchone()
        if not old:return missing
        baseline=json.loads(old[0])
        if baseline.get('game')!=row['game'] or baseline.get('perspective')!='player':return missing
        deltas={}
        for key in ('gold','gold_per_turn','science','culture','faith','population','city_count','unit_count','score'):
            a,b=baseline['overview'].get(key),row['overview'].get(key)
            if strategy.number(a) and strategy.number(b):deltas[key]=round(b-a,2)
        check=[]
        follow_up=[]
        if deltas.get('science',0)<0:
            follow_up.append({'card':'A06','verify':'get_policies','after_read':'advisor_policies',
                              'reason':'科研下降；刷新后对照同条商路、同类单位与槽位，先排除换宗主和时代，不自动重装。'})
        for key,city in row.get('cities',{}).items():
            previous=baseline.get('cities',{}).get(key,{})
            before,now=previous.get('production_hash'),city.get('production_hash')
            if strategy.number(before) and strategy.number(now) and before!=now:
                follow_up.append({'card':'A03','city_id':int(key),'verify':'inspect_city',
                                  'after_read':'advisor_city','before':before,'now':now,
                                  'reason':'队首变化，核对完工或暂存；不能据此推断丢锤。'})
            for field in ('food_surplus','loyalty_per_turn'):
                if all(strategy.number(s.get(field)) and s[field]<0 for s in (previous,city)):
                    check.append({'city_id':int(key),'metric':field,'before':previous[field], 'now':city[field],'verify':'inspect_city'})
        return {'status':'compared','baseline_turn':baseline['turn'],'deltas':deltas,'negative_at_both_samples':check,
                'follow_up':follow_up,
                'note':'仅比较两端读数，不能推断中间持续变化或因果。'}
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, AttributeError):
        return {'status':'unavailable'}


_LEGACY_DISPATCH = {
    'advisor_wonder': lambda n, a, api: coach.scenarios.dispatch(n, a, api),
    'advisor_campaign': lambda n, a, api: coach.scenarios.dispatch(n, a, api),
    'advisor_royal_society': lambda n, a, api: coach.fieldcraft.dispatch(n, a, api),
    'advisor_production_switch': lambda n, a, api: coach.fieldcraft.dispatch(n, a, api),
    'advisor_field_review': lambda n, a, api: coach.fieldcraft.dispatch(n, a, api),
}


def dispatch(name, args, api):
    ext_handlers = get_registry().advisor_dispatchers
    if name in ext_handlers:
        return ext_handlers[name](name, args, api)
    if name in _DELEGATE:
        return _DELEGATE[name](name, args, api)
    if name in _LEGACY_DISPATCH:
        return _LEGACY_DISPATCH[name](name, args, api)
    if name == 'advisor_status':
        return status()
    if name == 'advisor_search':
        cards = [c for c in LIBRARY if args.get('topic',c['topic'])==c['topic'] and (not args.get('sources_only') or c.get('sources'))]
        query = args['query'].strip()
        if not query:
            raise ValueError('query 不能为空')
        if 'leader' in args:cards=[c for c in cards if args['leader'] in c['signals']]
        if query in LOOKUP:
            return {'mode':'exact', 'results':[c for c in cards if c['id']==query], 'warnings':[]}
        if args.get('ruleset','GS')=='GS':
            cards=[c for c in cards if c.get('rules') not in ('Vanilla','RF','Vanilla/RF')]
        if 'semantic' in args and 'mode' in args:raise ValueError('mode 与兼容参数 semantic 不能同时传')
        selected=args.get('mode',settings()['search'])
        if 'semantic' in args:selected='cloud' if args['semantic'] else 'keyword'
        limit=args.get('limit',5)
        reason=None
        if cards and selected!='keyword':
            try:
                if selected=='local' and not neural.status(cards)['ready']:
                    raise ValueError('Local index unavailable')
                return (cloud if selected=='cloud' else neural).search(cards,query,limit)
            except Exception as exc:
                reason=f'{selected} 检索不可用（{type(exc).__name__}），已降级至关键词；未切换其他模型。'
        result=retrieval.search(cards,query,limit,False)
        if reason:result['warnings'].append(reason)
        return dict(result,backend='keyword',requested=selected,reranked=0)
    if name == 'advisor_plan':
        return _plan(api, args)
    if name == 'advisor_districts':
        result = districts.district_plan(api, args['requests'], args.get('reserved'))
        if not args.get('detail'):
            for req in result['requests']:
                candidates = req.get('candidates', [])
                req['more_candidates'] = max(0,len(candidates)-3)
                req['candidates'] = candidates[:3]
        return result
    if name == 'advisor_profile' and args:
        profs = all_profiles()
        choices = [(c,l) for c,l in profs if args.get('civilization',c)==c and args.get('leader',l)==l]
        if len(choices)==1:
            c,l = choices[0]
            return {'civilization':c, 'leader':l, **profile(c,l), 'guides':related({'leader':{'type':l},'civilization':{'type':c}})}
        return {**profile('',''), 'choices':[{'civilization':c,'leader':l} for c,l in choices]}
    if name not in {'advisor_profile','advisor_turn','advisor_victory'}:
        raise ValueError('未知顾问')
    if name == 'advisor_profile':
        from ..plus import plus_heritage
        kit = plus_heritage.dispatch('get_civ_heritage',{},api)
        return {'game': kit['game'], 'kit':kit, 'guides':related(kit), 'profile':profile(kit['civilization']['type'],kit['leader']['type'])}
    row = strategy.observe(api)
    boot = row['game'].get('boot')
    tasks = None
    if name == 'advisor_turn' and re.fullmatch('[a-f0-9]{24}', str(boot)):
        tasks = plans.manage(_plan_dir(api), boot, row['turn'])
    result = strategy.recommend(row, args.get('prior','auto'), tasks)
    if name == 'advisor_victory':
        return {k:result[k] for k in ('boot','turn','phase','victory')}
    if row['phase']=='PLAYER_TURN':
        result['review']=_review(api,row,args.get('since'))
        result['leader_guides']=related(row['kit'])
        for job in result['agenda']:
            base=LOOKUP[job['card']]
            job['guide_query']={'query':base['title'],'topic':base['topic'],'sources_only':True,'limit':3}
    result['plan_status'] = 'not_bound' if tasks is None else 'error' if tasks.get('ok') is False else 'available'
    return coach.enhance_turn_advice(result, args, api)

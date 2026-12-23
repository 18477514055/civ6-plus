"""Small public interface for server-validated, session-bound single-use orders."""
import re
from .plus_api import tool

ROUTE='/api/plus/play'
TICKET={'type':'string','pattern':'^[a-f0-9]{32}$'}
TOOLS=[
    tool('play_action_catalog','查询本地常驻版普通玩法指令和各自所需参数。可按 group 筛选。不连接游戏。',
         {'group':{'type':'string','enum':['heroes','actions','economies','decisions','council','ballot','common']}}),
    tool('preview_play_action','预览一个玩家操作。action 及 params 严格按 play_action_catalog，参数名必须齐全。无操作也要传空对象。返回票据和实际前态，不执行。',
         {'boot':{'type':'string','pattern':'^[a-f0-9]{24}$'},'turn':{'type':'integer','minimum':0},
          'action':{'type':'string'},'params':{'type':'object','additionalProperties':True}},['boot','turn','action','params']),
    tool('execute_play_action','仅按一次性预览票据，在同局同回合重新核验前态后执行；变化不表示因果，未确认勿重试。',
         {'ticket':TICKET,'confirm':{'type':'boolean'}},['ticket','confirm']),
    tool('get_play_receipt','查综合操作票据，不连接游戏也不重发。服务重启后失效。',{'ticket':TICKET},['ticket'])]


def dispatch(name,args,api):
    if name=='play_action_catalog':
        if args.keys()-{'group'}:raise ValueError('仅接受 group')
        r=api.request(ROUTE,{'mode':'catalog'})
        if 'group' in args:
            r['actions']={k:v for k,v in r['actions'].items() if v['group']==args['group']}
        return r
    if name=='preview_play_action':
        if set(args)!={'action','boot','turn','params'} or not isinstance(args['params'],dict) or set(args['params']) & {'boot','turn','action'}:
            raise ValueError('传 boot, turn, action, params 且不能覆盖身份字段')
        order={k:args[k] for k in ('boot','turn','action')}
        return api.request(ROUTE,{'mode':'preview','order':{**order,**args['params']}})
    ticket=args.get('ticket')
    if not isinstance(ticket,str) or not re.fullmatch('[a-f0-9]{32}',ticket):raise ValueError('无效票据')
    if name=='get_play_receipt' and set(args)=={'ticket'}:
        return api.request(ROUTE,{'mode':'receipt','ticket':ticket})
    if name!='execute_play_action' or set(args)!={'ticket','confirm'} or args['confirm'] is not True:
        raise ValueError('执行须显式 confirm=true')
    try:return api.request(ROUTE,{'mode':'execute','ticket':ticket,'confirm':True})
    except Exception as exc:
        return {'ticket':ticket,'ok':False,'status':'OUTCOME_UNKNOWN','detail':str(exc)[:300],'next':'先 get_play_receipt 回读，不重发'}

"""City-state military levy through Expanded's typed, ticket-guarded route.

No arbitrary Lua, no debug grants, no knowledge beyond the local player's view.
get_levy_options is read-only. levy_military only previews unless confirm=true;
the resident LevyOrders validates boot/turn/price/CanLevyMilitary/single-player
against the previewed ticket and sends at most one LEVY_MILITARY request.
"""
import re

from .plus_api import tool


ROUTE = '/api/plus/levy'
INT = {'type': 'integer', 'minimum': 0, 'maximum': 2147483647}
TICKET = {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}
BOOT = {'type': 'string', 'pattern': '^[0-9a-f]{24}$',
        'description': 'get_levy_options 返回的本局 boot（不是 lab run）'}
TOOLS = [
    tool('get_levy_options',
         '只读：列出当前本地玩家已遇城邦的征兵报价、期限（回合）、是否可征召、是否已有征召生效、'
         '是否在交战，以及玩家视野内可见的城邦军队（仅军事单位，不含平民/迷雾单位）。'
         '仅本地单人 Plus 局；返回 boot/turn 供 levy_military 使用。',
         {}),
    tool('levy_military',
         '向已遇城邦支付金币征召其军队。默认只预览：返回一次性 ticket、价格 cost、期限 turn_limit、'
         '金库 gold、可见城邦军队 visible_military 和己方 units，不下令。'
         '确认后有两种用法：(1) 带 boot/turn/city_state_id 且 confirm=true：先预览取得票据，'
         '再按票据校验 boot/turn/价格/可征召/本地单人后只发一次；'
         '(2) 带 ticket 且 confirm=true：执行此前预览过的同一张票据（重复调用只回执，不重发）。'
         '只传 ticket（不带 confirm=true）仅查询回执。结果未知/未确认时不要重发或另开新预览，'
         '先用 ticket 查回执并核对金库与单位。',
         {
             'boot': BOOT,
             'turn': INT,
             'city_state_id': {**INT, 'description': '城邦玩家 ID，取 get_levy_options 返回的 city_states[].city_state_id'},
             'confirm': {'type': 'boolean'},
             'ticket': TICKET,
         }),
]


def dispatch(name, args, api):
    schema = next((entry['inputSchema'] for entry in TOOLS if entry['name'] == name), None)
    if schema is None or not isinstance(args, dict) or not set(args) <= schema['properties'].keys():
        raise ValueError('未知工具或参数不符')
    for key, value in args.items():
        spec = schema['properties'][key]
        kind = spec['type']
        if kind == 'boolean':
            if type(value) is not bool:
                raise ValueError(key + ' 必须为布尔值')
        elif kind == 'integer':
            if type(value) is not int or not 0 <= value <= 2147483647:
                raise ValueError(key + ' 必须为非负整数')
        elif kind == 'string':
            pattern = spec.get('pattern', '[A-Za-z0-9_]{1,128}')
            if not isinstance(value, str) or not re.fullmatch(pattern, value):
                raise ValueError(key + ' 格式不符')
    if name == 'get_levy_options':
        if args:
            raise ValueError('get_levy_options 不接受参数')
        return api.request(ROUTE, {'mode': 'options'})
    if 'ticket' in args:
        if set(args) - {'ticket', 'confirm'}:
            raise ValueError('ticket 模式不能同时给 boot/turn/city_state_id')
        if args.get('confirm') is True:
            return commit(api, args['ticket'])
        return api.request(ROUTE, {'mode': 'receipt', 'ticket': args['ticket']})
    missing = {'boot', 'turn', 'city_state_id'} - args.keys()
    if missing:
        raise ValueError('缺少 ' + ', '.join(sorted(missing)) + '；或只传 ticket 查回执')
    order = {k: args[k] for k in ('boot', 'turn', 'city_state_id')}
    immediate = args.get('confirm', False)
    return preview(api, order, immediate)


def preview(api, order, immediate):
    try:
        result = api.request(ROUTE, {'mode': 'preview', 'order': order})
    except RuntimeError as exc:
        if 'Expanded 404:' in str(exc):
            raise RuntimeError('常驻端尚无征兵路由。请检查 civ6 plus 安装；未下令。') from exc
        raise
    if (immediate and isinstance(result, dict) and result.get('status') == 'PREVIEW'
            and result.get('ok') is True and result.get('order') == order):
        return commit(api, result['ticket'])
    return result


def commit(api, ticket):
    try:
        return api.request(ROUTE, {'mode': 'execute', 'ticket': ticket, 'confirm': True})
    except Exception as exc:  # noqa: BLE001 - any transport failure after the send is unknown
        return {'ok': False, 'status': 'OUTCOME_UNKNOWN', 'ticket': ticket, 'detail': str(exc)[:260],
                'next': '结果未知：不要重发或重新征召；先用 levy_military(ticket=该票据) 查回执，并核对金库与单位。'}

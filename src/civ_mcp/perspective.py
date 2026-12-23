"""Operator-selected AI information boundary, independent of AppOptions and lab grants."""
import json
import re

from .preferences import VIEW, VIEWS
from .plus.plus_api import tool

MODE_TOOL = tool('ai_play_mode', '只读查看 AI 视角；与游戏调试开关、测试局授权相互独立。仅本机操作者可用 CLI 切换。')
RESTRICTED = frozenset({
    'run_lua', 'resume_test_run', 'get_civilization_performance', 'get_omniscient_map',
    'civ6_log_tail', 'get_grand_campaign_state', 'get_active_mods', 'plan_unlocks',
})


def report():
    return dict(perspective=VIEW.get(), choices=list(VIEWS), operator_only=True,
                game_switch='civ6_game_mode', grants_lab_access=False,
                note='切换视角不改变游戏、存档或测试授权。全知实时地图限已核验的 Plus 单人局。')


def restricted(name, args):
    return (name in RESTRICTED or name.startswith('lab_') or
            name == 'civ6_start_game' and (args.get('lab') or args.get('force')) or
            name in {'get_map_view','get_turn_brief'} and (
                args.get('perspective','player')!='player' or 'run' in args or 'run_id' in args))


def single(s):
    return (s.get('multiplayer') is False and s.get('hotseat') is False and
            s.get('human') is True and s.get('phase') in ('PLAYER_TURN','AI_TURN'))


def safe_strings(args):
    # Legacy free-form arguments that reach Lua as type names are tokens, not code.
    for k, v in args.items():
        if not isinstance(v, str) or k in {'tactical','strategic','planning','tooling','hypothesis','votes'}:
            continue
        if k=='save_name':
            if not re.fullmatch(r'[\w .()\-\[\]]{1,240}', v) or '..' in v:return False
        elif k in ('assignments','offer_resources','request_resources'):
            if not re.fullmatch(r'[a-zA-Z0-9_ ,:=]*', v):return False
        elif not re.fullmatch(r'[a-zA-Z0-9_]*', v):return False
    return True


def public(value):
    # Identity keys remain internal to the same-world guard, never in results.
    if isinstance(value,dict):
        return {k:public(v) for k,v in value.items() if k not in {
            'gameSeed','mapSeed','minorCount','GAME_SYNC_RANDOM_SEED','RANDOM_SEED',
            'GameCore_Tuner','InGame_minus_GameCore','log','log_tail'}}
    if isinstance(value,list):return [public(v) for v in value]
    return value


def filter_result(name, result):
    for item in result.get('content',[]):
        if item.get('type')!='text':continue
        text=item['text']
        if name=='civ6_status':
            item['text']='\n'.join(line for line in text.splitlines() if not line.startswith('Tuner 状态'))
        elif text.lstrip().startswith(('{','[')):
            try:item['text']=json.dumps(public(json.loads(text)), ensure_ascii=False,allow_nan=False)
            except (ValueError,TypeError):raise ValueError('Invalid player result') from None
    return result


def standings(api):
    from .advisor import strategy
    row=strategy.observe(api)
    data={k:row.get(k) for k in ('turn','phase','overview','victory','known','enabled','facts')}
    data['scope']='player: self and met scoreboard only; missing fields unknown'
    return json.dumps(public(data), ensure_ascii=False,allow_nan=False)

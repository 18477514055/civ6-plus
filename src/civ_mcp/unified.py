"""One MCP registry. Plus uses the resident game's ASGI handlers in memory."""
from __future__ import annotations

import asyncio
from jsonschema import Draft202012Validator
from mcp import types
from mcp.server.fastmcp import FastMCP

from .plus import civ6_mcp as plus
from .plus import plus_autofill as autofill
from .plus import plus_snapshot as snapshot
from .advisor import service
from .version import VERSION
from . import perspective as access
from .plus import plus_map
from .preferences import VIEW, settings, player


class Civ6Plus(FastMCP):
    def __init__(self, *, lifespan):
        super().__init__(plus.SERVER, lifespan=lifespan, instructions=(
            'Single local Civilization VI session. Start with civ6_status and get_session_state. '
            'Use advisor_turn on player turns, advisor_search for rules, advisor_plan for commitments. '
            'Advisors do not play for you. Verify the current world and visible targets. '
            'Do not replay uncertain writes. Keep test grants separate from ordinary play.'
        ))
        self._mcp_server.version = VERSION
        self.extra = {}
        self.validators = {}
        self.exclusive = asyncio.Lock()
        self.register_specs(plus.TOOLS)
        self.register_specs(service.all_tools())
        self.register_specs([access.MODE_TOOL, plus_map.OMNI_TOOL])
        self.omni_tickets=set()

    def register_specs(self, specs):
        for spec in specs:
            item = types.Tool.model_validate(spec)
            if item.name in self.extra:
                raise RuntimeError(f'Duplicate MCP tool: {item.name}')
            self.extra[item.name] = item
            self.validators[item.name] = Draft202012Validator(item.inputSchema)

    async def list_tools(self):
        base = await super().list_tools()
        collision = {t.name for t in base} & self.extra.keys()
        if collision:
            raise RuntimeError(f'Conflicting MCP tools: {sorted(collision)}')
        return [*base, *self.extra.values()]

    @staticmethod
    def error(message):
        return types.CallToolResult(isError=True,content=[types.TextContent(type='text',text=message)])

    async def call_tool(self, name, arguments):
        args={} if arguments is None else arguments
        if not isinstance(args,dict):return self.error('Invalid arguments')
        token=VIEW.set(settings()['perspective'])
        try:
            if player():
                if access.restricted(name,args) or str(args.get('ticket','')) in self.omni_tickets:
                    return self.error('PLAYER_VIEW: 此入口不属于玩家视角。用 ai_play_mode 查看当前设置。')
                if name=='get_map_view':args={**args,'compare_yields':False}
                if name not in self.extra and not access.safe_strings(args):
                    return self.error('PLAYER_VIEW: invalid token or file name')
            elif name in {'run_lua','get_victory_progress','end_turn','get_diary','get_grand_campaign_state'}:
                if plus._start_lock.locked() or not access.single(await asyncio.to_thread(plus.API.session)):
                    return self.error('OMNISCIENT: 当前无法核验本地单人局。')
            return await self._dispatch(name,args)
        finally:
            VIEW.reset(token)

    async def _dispatch(self, name, arguments):
        # Preserve the community SDK's typed Context and structured output. Do not
        # run the synchronous launcher on the loop that owns the Tuner stream.
        snap_ctx = None
        adv_meta = None
        if isinstance(arguments, dict) and 'snapshot_id' in arguments and name not in autofill.ADVISOR_AUTOFILL_TOOLS:
            try:
                arguments, snap_ctx = await asyncio.to_thread(autofill.autofill_write, name, arguments, plus.API)
            except Exception as exc:
                return self.error(str(exc))
        if name not in self.extra:
            if plus._start_lock.locked():
                return self.error('STARTING: only poll the existing start_standard_game ticket.')
            if player() and name=='get_victory_progress':
                try:
                    text=await asyncio.to_thread(access.standings,plus.API)
                except Exception as exc:
                    return self.error('Player standings unavailable: '+type(exc).__name__)
                return types.CallToolResult(content=[types.TextContent(type='text',text=text)],structuredContent={'result':text})
            res = await super().call_tool(name,arguments)
            if snap_ctx and not getattr(res, 'isError', False):
                city_patch = None
                if name == 'set_city_production' and arguments.get('city_id') is not None:
                    city_patch = {'producing': arguments.get('item_name')}
                new_sid = snapshot.record_write_delta(
                    plus.API.data, snap_ctx['boot'], snap_ctx['turn'], name,
                    city_id=arguments.get('city_id'), city_patch=city_patch,
                )
                if new_sid and getattr(res, 'content', None):
                    first = res.content[0]
                    if getattr(first, 'type', None) == 'text' and isinstance(getattr(first, 'text', None), str):
                        first.text = f'{first.text}\n[snapshot_id={new_sid}]'
            return res
        if name in autofill.ADVISOR_AUTOFILL_TOOLS and (arguments.get('auto') or arguments.get('snapshot_id')):
            try:
                arguments, adv_meta = await asyncio.to_thread(autofill.autofill_advisor, name, arguments, plus.API)
            except Exception as exc:
                return self.error(str(exc))
            if adv_meta and adv_meta.get('missing_fields'):
                # If required inputs are still missing after auto-fill, fail fast with honest missing_fields report.
                validator = self.validators[name]
                err = next(validator.iter_errors(arguments), None)
                if err is not None:
                    return types.CallToolResult.model_validate(plus.reply(name, {
                        'ok': False, 'tool': name,
                        'error': {'code': 'MISSING_REQUIRED_FIELDS', 'message': f'自动读取未能补齐全部必填项: {err.json_path} ({err.validator})'},
                        **adv_meta,
                    }))
        validator=self.validators[name]
        err=next(validator.iter_errors(arguments),None)
        if err is not None:
            return self.error(f'Invalid {name} arguments at {err.json_path}: {err.validator}')
        if plus._start_lock.locked() and name not in {
            'start_standard_game','get_session_state','civ6_status','civ6_log_tail','play_action_catalog',
            'unit_order_catalog','advisor_search','advisor_status','civ6_options','ai_play_mode'} and not (
                name=='civ6_start_game' and 'ticket' in arguments):
            return self.error('STARTING: wait for the current launch ticket before issuing orders.')
        if name.startswith('advisor_') or name in {'ai_play_mode','get_omniscient_map'}:
            try:
                if name=='ai_play_mode':value=access.report()
                elif name=='get_omniscient_map':value=await asyncio.to_thread(plus_map.omniscient,arguments,plus.API)
                else:value=await asyncio.to_thread(service.dispatch,name,arguments,plus.API)
                if adv_meta and isinstance(value, dict):
                    value = {**value, **adv_meta}
                if player():value=access.public(value)
                return types.CallToolResult.model_validate(plus.reply(name,value))
            except Exception as exc:
                return self.error(str(exc) if isinstance(exc,ValueError) else f'{name}: {type(exc).__name__}')
        request={'id':1,'method':'tools/call','params':{'name':name,'arguments':arguments}}
        if (name.startswith('civ6_') and not (name=='civ6_start_game' and 'ticket' in arguments)) or name=='start_standard_game' or name in {'lab_apply','lab_advance'}:
            if self.exclusive.locked():
                return self.error('BUSY: previous management operation still in progress; do not replay.')
            async with self.exclusive:
                # Wait for the worker to finish if the MCP task is cancelled.
                work=asyncio.create_task(asyncio.to_thread(plus.handle,request))
                try:
                    result=await asyncio.shield(work)
                except asyncio.CancelledError:
                    await work
                    raise
        else:
            result=await asyncio.to_thread(plus.handle,request)
        data=result['result']
        if name in ('move_unit','execute_unit_order','execute_play_action'):
            data=autofill.enrich_write_result(name, arguments, data, plus.API, snap_ctx)
        if player():data=access.filter_result(name,data)
        elif not data.get('isError') and name in {'preview_play_action','preview_unit_order','manage_city_tile','move_great_work','move_unit','levy_military','start_standard_game'}:
            import json
            ticket=json.loads(data['content'][0]['text']).get('ticket')
            if ticket:self.omni_tickets.add(ticket)
        return types.CallToolResult.model_validate(data)

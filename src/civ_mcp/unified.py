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
from . import tool_groups
from .plus import plus_map


class Civ6Plus(FastMCP):
    def __init__(self, *, lifespan):
        super().__init__(plus.SERVER, lifespan=lifespan, instructions=(
            'Single local Civilization VI session. Start with civ6_status and get_session_state. '
            'Tools are grouped by prefix [玩家]/[顾问]/[全知]/[作弊] for host tool-gate control. '
            'Use advisor_turn for state-driven coaching; end_turn pushes event-driven advisor guidance. '
            'Advisors never issue orders. Do not replay uncertain writes.'
        ))
        self._mcp_server.version = VERSION
        self.extra = {}
        self.validators = {}
        self.exclusive = asyncio.Lock()
        self.register_specs(plus.TOOLS)
        self.register_specs(service.all_tools())
        self.register_specs([plus_map.OMNI_TOOL])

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
        tagged = []
        for item in [*base, *self.extra.values()]:
            desc = tool_groups.tag_description(item.name, item.description)
            if desc != item.description:
                item = item.model_copy(update={'description': desc})
            tagged.append(item)
        return tagged

    @staticmethod
    def error(message):
        return types.CallToolResult(isError=True,content=[types.TextContent(type='text',text=message)])

    async def call_tool(self, name, arguments):
        args={} if arguments is None else arguments
        if not isinstance(args,dict):return self.error('Invalid arguments')
        return await self._dispatch(name,args)

    async def _dispatch(self, name, arguments):
        # Preserve the community SDK's typed Context and structured output. Do not
        # run the synchronous launcher on the loop that owns the Tuner stream.
        snap_ctx = None
        adv_meta = None
        if isinstance(arguments, dict) and 'snapshot_id' in arguments and not name.startswith('advisor_'):
            try:
                arguments, snap_ctx = await asyncio.to_thread(autofill.autofill_write, name, arguments, plus.API)
            except Exception as exc:
                return self.error(str(exc))
        if name not in self.extra:
            if plus._start_lock.locked():
                return self.error('STARTING: only poll the existing start_standard_game ticket.')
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
        validator=self.validators[name]
        err=next(validator.iter_errors(arguments),None)
        if err is not None:
            return self.error(f'Invalid {name} arguments at {err.json_path}: {err.validator}')
        if plus._start_lock.locked() and name not in {
            'start_standard_game','get_session_state','civ6_status','civ6_log_tail','play_action_catalog',
            'unit_order_catalog','advisor_search','advisor_status','civ6_options'} and not (
                name=='civ6_start_game' and 'ticket' in arguments):
            return self.error('STARTING: wait for the current launch ticket before issuing orders.')
        if name.startswith('advisor_') or name == 'get_omniscient_map':
            try:
                if name=='get_omniscient_map':value=await asyncio.to_thread(plus_map.omniscient,arguments,plus.API)
                else:value=await asyncio.to_thread(service.dispatch,name,arguments,plus.API)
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
        return types.CallToolResult.model_validate(data)

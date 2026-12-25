"""No arguments: serve stdio. Diagnostics never start, attach or switch a game."""
import argparse
import asyncio
import json
import sys


async def inspect(command):
    from .server import mcp
    from .plus import civ6_mcp as module
    from .web_api import create_app
    from .version import VERSION
    from types import SimpleNamespace
    tools = await mcp.list_tools()
    report={'server':module.SERVER,'version':VERSION,'tool_count':len(tools)}
    if command=='list':
        report['tools']=[t.name for t in tools]
    else:
        # No GameConnection or externally bound socket, even if a live game exists.
        module.API.bind(create_app(SimpleNamespace(conn=None)))
        try:
            api=module.API
            catalog=await asyncio.to_thread(api.request,'/api/plus/play',{'mode':'catalog'})
            from .advisor.service import status
            from .plus.plus_units import SPECS
            report.update(advisor=status(), unit_orders=len(SPECS), community=len(tools)-len(mcp.extra), plus=len(module.TOOLS))
            report.update(transport='in-process',actions=len(catalog['actions']),
                          routes={'unit':api.preflight(),'levy':api.levy_ready,'play':api.play_ready},
                          game_directory=str(module.GAME),dx12=module.EXE_DX12.is_file(),
                          config_db=module.CFG_DB.is_file(),startup_asleep=module._startup_asleep(),
                          cache=str(api.data),archive=str(module.paths.ARCHIVE))
            if module.FE_XML.exists() and module.FE_BAK.exists():
                try:
                    module.boot.verify_xml(module.FE_XML,module.FE_BAK)
                    report['injection']='verified'
                except ValueError:
                    report['injection']='uninstalled' if module.FE_XML.read_bytes()==module.FE_BAK.read_bytes() else 'mismatch'
            else:
                report['injection']='not_verified'
            try:
                report['mode']=module.plus_mode.parse(module._options_path().read_bytes())[0]['mode']
            except (ValueError,OSError):
                report['mode']='unknown'
        finally:
            module.API.unbind()
    return report


def main():
    parser=argparse.ArgumentParser(prog='civ6-plus')
    parser.add_argument('command',choices=['serve','list','doctor','mode','migrate','models','settings'],default='serve',nargs='?')
    parser.add_argument('target',nargs='?',help='mode: status/normal/developer; migrate: old data directory')
    parser.add_argument('--confirm',action='store_true')
    parser.add_argument('--perspective',choices=['player','omniscient'])
    parser.add_argument('--search',choices=['keyword','local','cloud'])
    parser.add_argument('--extension',action='append',dest='extensions',default=None,help='添加本地扩展 .py 路径（可重复）')
    parser.add_argument('--clear-extensions',action='store_true',default=False)
    args=parser.parse_args()
    ext_update = [] if args.clear_extensions else args.extensions
    changes=dict(perspective=args.perspective,search=args.search,extensions=ext_update)
    if args.command=='settings':
        from .preferences import settings, configure
        if args.target:parser.error('Unexpected settings argument')
        print(json.dumps(configure(**changes) if args.confirm else settings()))
        return 0
    if any(v is not None for v in changes.values()):parser.error('Use settings --confirm')
    if args.command=='models':
        from .advisor import weights, neural, cloud
        from .advisor.library import LIBRARY
        if not args.confirm:parser.error('Specify models cloud, local or download with --confirm')
        try:
            if args.target=='download':data=weights.download()
            elif args.target in ('local','cloud'):data=(neural if args.target=='local' else cloud).build(LIBRARY)
            else:parser.error('Unknown models action')
        except Exception as exc:
            parser.error(f'models {args.target}: {type(exc).__name__}; check settings, connectivity and installed models')
        print(json.dumps(data));return 0
    if args.command not in {'mode','migrate'} and (args.target or args.confirm):
        parser.error('target and --confirm only apply to mode and migrate')
    if args.command=='serve':
        from .server import main as run
        run()
        return 0
    if args.command=='migrate':
        from .paths import HOME
        from .migrate import migrate
        if not args.target:
            parser.error('specify the old data directory')
        data=migrate(args.target,HOME/'data',args.confirm)
    elif args.command=='mode':
        from .plus.civ6_mcp import game_mode
        data=game_mode({'mode':args.target or 'status','confirm':args.confirm})
    else:
        data=asyncio.run(inspect(args.command))
    print(json.dumps(data,ensure_ascii=True,indent=2))
    return 0

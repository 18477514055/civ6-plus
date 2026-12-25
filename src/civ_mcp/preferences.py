"""Operator preferences are separate from the game's AppOptions and from labs."""
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sys

from .plus.plus_api import save_json

VIEWS=('player','omniscient')
SEARCH=('keyword','local','cloud')
VIEW=ContextVar('civ6plus_view',default='player')


def config_path():
    return Path(os.environ.get('CIV6PLUS_SETTINGS') or Path(sys.prefix)/'share'/'civ6-plus'/'settings.json')


def settings():
    try:
        value=json.loads(config_path().read_text(encoding='utf-8-sig'))
        if not isinstance(value,dict):value={}
    except (OSError,ValueError):value={}
    out={'perspective':value.get('perspective') if value.get('perspective') in VIEWS else 'player',
         'search':value.get('search') if value.get('search') in SEARCH else 'keyword'}
    if isinstance(value.get('extensions'), list):
        exts=[x for x in value['extensions'] if isinstance(x, str) and x.strip()]
        if exts:
            out['extensions']=exts
    # Preserve extension-defined scalar flags stored in settings.json without hardcoding them.
    for k, v in value.items():
        if k not in out and isinstance(k, str) and k not in ('perspective', 'search', 'extensions'):
            if isinstance(v, (bool, str, int, float)):
                out[k] = v
    return out


def configure(**updates):
    opts=settings()
    for key,val in updates.items():
        if val is None:continue
        if key=='perspective' and val in VIEWS or key=='search' and val in SEARCH:
            opts[key]=val
        elif key=='extensions' and isinstance(val, list) and all(isinstance(x, str) for x in val):
            if val:
                opts['extensions']=[x.strip() for x in val if x.strip()]
            else:
                opts.pop('extensions', None)
        else:raise ValueError('Unknown preference')
    save_json(config_path(),opts)
    return settings()


def player():return VIEW.get()=='player'

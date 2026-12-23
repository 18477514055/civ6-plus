"""Offline mode switching. Only change the two validated single-byte values."""
import hashlib
import os
import re
import tempfile
from pathlib import Path

from . import plus_boot

LABELS = {'normal': '正常游戏模式', 'developer': '开发者调试模式', 'mixed': '混合配置'}
KEYS = ('EnableTuner', 'EnableDebugMenu')


def parse(raw):
    offsets = {}
    pos = 3 if raw.startswith(b'\xef\xbb\xbf') else 0
    debug = seen = False
    for line in raw[pos:].splitlines(keepends=True):
        body = line.split(b';', 1)[0].rstrip()
        if body.lstrip().startswith(b'['):
            debug = body.strip().lower() == b'[debug]'
            if debug and seen:
                raise ValueError('重复的 [Debug] 配置段')
            seen |= debug
        elif debug:
            for key in KEYS:
                if re.match(rb'\s*'+key.encode()+rb'\b', body, re.I):
                    if key in offsets or not re.fullmatch(rb'[ \t]*'+key.encode()+rb'[ \t]+[01]', body):
                        raise ValueError('重复或非法的调试开关：'+key)
                    offsets[key] = pos + len(body) - 1
        pos += len(line)
    if len(offsets) != 2:
        raise ValueError('无法确定 [Debug] 两个开关，不改写配置')
    flags = {k: raw[i]-48 for k, i in offsets.items()}
    mode = ('normal', 'mixed', 'developer')[sum(flags.values())]
    return dict(mode=mode, label=LABELS[mode], **flags), offsets


def require_developer(path):
    if parse(path.read_bytes())[0]['mode'] != 'developer':
        raise ValueError('自动开局需要开发者调试模式。请退出游戏后显式调用 civ6_game_mode(mode="developer", confirm=true)')


def _replace(path, raw, check):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        if tmp.read_bytes() != raw:
            raise IOError('临时文件验证失败')
        check()
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def switch(path, data, running, asleep, mode='status', confirm=False):
    if type(confirm) is not bool or mode not in ('status','normal','developer','正常游戏模式','开发者调试模式'):
        raise ValueError('mode: status / normal / developer；confirm 须为布尔值')
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError('未找到可信的 AppOptions.txt；请核对用户目录')
    mode = {v:k for k,v in LABELS.items()}.get(mode,mode)
    old = path.read_bytes()
    state, offsets = parse(old)
    out = dict(state, running=running(), startupAsleep=asleep(), changed=False,
               note='仅显示磁盘配置，下次启动生效。调试局不保证获得或补发成就。')
    if mode == 'status':
        return out
    out.update(target=LABELS[mode], preview=not confirm, needsChange=state['mode']!=mode)
    def check():
        if running():
            raise ValueError('请完全退出文明六（含 DX11 / DX12）后再切换')
        if mode == 'normal' and not asleep():
            raise ValueError('自动开局未确认休眠，请先执行 civ6_seal 并检查启动模组')
        if path.is_symlink() or path.read_bytes()!=old:
            raise RuntimeError('配置已被其他程序修改，已中止')
    if not confirm:
        return out
    check()
    if not out['needsChange']:
        return out
    new = bytearray(old)
    for i in offsets.values():
        new[i] = 49 if mode=='developer' else 48
    if plus_boot.backup(path,data) != old:
        raise RuntimeError('配置在备份期间发生变化，已中止')
    bak = data/'backups'/(path.name+'.'+hashlib.sha256(old).hexdigest()+'.bak')
    _replace(path, new, check)
    try:
        actual = path.read_bytes()
        if actual != new or parse(actual)[0]['mode'] != mode:
            raise IOError('模式写入后未通过逐字节验证')
    except Exception as exc:
        if not running() and path.read_bytes()==new:
            _replace(path, old, lambda: None)
        raise RuntimeError('验证失败，请检查配置与备份：'+str(bak)) from exc
    out.update(parse(actual)[0], changed=True, needsChange=False, previous=state['label'], backup=str(bak))
    return out

"""Optional local extension hook system for civ6 plus.

Extensions are loaded ONLY when explicitly configured via ``settings.json``
(``"extensions": ["/path/to/ext.py", ...]``) or the ``CIV6PLUS_EXTENSIONS``
environment variable. When unconfigured (including clean open-source installs
and isolated test suites), the registry is empty and imposes zero side effects.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import importlib.util
import os
from pathlib import Path
from typing import Any, Callable


@dataclass
class ExtensionRegistry:
    loaded: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    credential_providers: list[Callable[[dict[str, Any]], dict[str, Any] | None]] = field(default_factory=list)
    advisor_tools: list[dict[str, Any]] = field(default_factory=list)
    advisor_dispatchers: dict[str, Callable[[str, dict[str, Any], Any], Any]] = field(default_factory=dict)
    extra_profiles: dict[tuple[str, str], tuple[tuple[str, ...], str, str, str]] = field(default_factory=dict)
    strategy_race_hooks: list[Callable[[dict[str, Any], dict[str, Any]], None]] = field(default_factory=list)
    strategy_agenda_hooks: list[Callable[[dict[str, Any], list[dict[str, Any]], dict[str, str]], None]] = field(default_factory=list)
    play_actions: dict[str, tuple[str, dict[str, Any], str]] = field(default_factory=dict)
    unit_action_lua_hooks: list[str] = field(default_factory=list)
    heritage_lua_hooks: list[str] = field(default_factory=list)
    heritage_format_hooks: list[Callable[[dict[str, Any], dict[str, Any]], None]] = field(default_factory=list)
    preset_dirs: list[Path] = field(default_factory=list)

    def add_advisor_tool(self, spec: dict[str, Any], handler: Callable[[str, dict[str, Any], Any], Any]) -> None:
        name = spec['name']
        if name not in self.advisor_dispatchers:
            self.advisor_tools.append(spec)
        self.advisor_dispatchers[name] = handler


_CACHE_KEY: tuple[str, ...] | None = None
_CACHE_REG: ExtensionRegistry | None = None


def _configured_paths() -> tuple[str, ...]:
    from .preferences import settings

    paths: list[str] = []
    cfg_exts = settings().get('extensions')
    if isinstance(cfg_exts, list):
        for item in cfg_exts:
            if isinstance(item, str) and item.strip():
                paths.append(item.strip())
    env_exts = os.environ.get('CIV6PLUS_EXTENSIONS', '')
    if env_exts.strip():
        for part in env_exts.split(os.pathsep):
            if part.strip():
                paths.append(part.strip())
    # Deduplicate while preserving order
    return tuple(dict.fromkeys(paths))


def get_registry() -> ExtensionRegistry:
    """Return the active extension registry, reloading if configured paths changed."""
    global _CACHE_KEY, _CACHE_REG
    key = _configured_paths()
    if _CACHE_REG is not None and _CACHE_KEY == key:
        return _CACHE_REG
    reg = ExtensionRegistry()
    for raw in key:
        path = Path(raw).expanduser()
        if path.is_dir():
            path = path / '__init__.py'
        if not path.is_file():
            reg.errors.append(f'Extension not found: {raw}')
            continue
        try:
            digest = hashlib.sha256(str(path.resolve()).encode('utf-8')).hexdigest()[:12]
            mod_name = f'civ_mcp_local_ext_{digest}'
            spec = importlib.util.spec_from_file_location(mod_name, str(path))
            if spec is None or spec.loader is None:
                reg.errors.append(f'Cannot load spec: {raw}')
                continue
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            fn = getattr(mod, 'register', None)
            if not callable(fn):
                reg.errors.append(f'Missing register(registry): {raw}')
                continue
            fn(reg)
            reg.loaded.append(str(path))
        except Exception as exc:
            reg.errors.append(f'{raw}: {type(exc).__name__}')
    _CACHE_KEY = key
    _CACHE_REG = reg
    return reg


def reset_cache() -> None:
    """Clear cached extensions (useful in tests)."""
    global _CACHE_KEY, _CACHE_REG
    _CACHE_KEY = None
    _CACHE_REG = None

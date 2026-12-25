"""Comprehensive tests for Phase 1–4: extensions, live snapshot & 3-turn columnar trail,
autofill, runtime persistence, refresh TTL, port-conflict diagnostics, and write readbacks.
"""
from __future__ import annotations

import asyncio
import json
import unicodedata
from unittest.mock import AsyncMock, Mock, patch

import pytest

from civ_mcp import connection, extensions, game_state, paths, runtime_state
from civ_mcp.advisor import profiles
from civ_mcp.plus import plus_autofill as autofill, plus_snapshot as snap


def _dw(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in ('F', 'W') else 1 for c in s)


def test_phase1_extension_hooks_isolated(tmp_path, monkeypatch):
    ext_file = tmp_path / 'sample_ext.py'
    preset_dir = tmp_path / 'presets'
    preset_dir.mkdir()
    (preset_dir / 'p_CustomTest.json').write_text('{"game":{}}', encoding='utf-8')
    ext_file.write_text(
        '''
from pathlib import Path
from civ_mcp.plus.plus_api import tool

def register(reg):
    reg.extra_profiles[('CIVILIZATION_DEMO', 'LEADER_DEMO')] = (('science',), 'o', 'p', 'n')
    reg.add_advisor_tool(tool('advisor_demo_ext', 'demo'), lambda n, a, api: {'ok': True, 'echo': a})
    reg.play_actions['demo_act'] = ('actions', {'x': 'int'}, 'put("ok", true)')
    reg.preset_dirs.append(Path(__file__).with_name('presets'))
''',
        encoding='utf-8',
    )
    monkeypatch.setenv('CIV6PLUS_EXTENSIONS', str(ext_file))
    extensions.reset_cache()
    try:
        reg = extensions.get_registry()
        assert len(reg.loaded) == 1 and not reg.errors
        assert profiles.profile('CIVILIZATION_DEMO', 'LEADER_DEMO')['matched'] is True
        assert 'advisor_demo_ext' in reg.advisor_dispatchers
        assert 'demo_act' in reg.play_actions
    finally:
        monkeypatch.delenv('CIV6PLUS_EXTENSIONS', raising=False)
        extensions.reset_cache()
        assert profiles.profile('CIVILIZATION_DEMO', 'LEADER_DEMO')['matched'] is False


def test_phase2_columnar_alignment_and_3turn_sliding_window_and_persistence(tmp_path):
    block = snap.render_columnar_block(
        [('gold', '金币'), ('faith', '信仰')],
        '三回合前',
        {'gold': '1000', 'faith': '2000'},
        [('事件A', {'gold': '1500'}), ('事件B', {'faith': '2500'})],
    )
    lines = block.splitlines()
    assert len(lines) == 3
    # Header keys appear ONLY on line 0, never repeated on event lines
    assert '金币：1000' in lines[0] and '信仰：2000' in lines[0]
    assert '金币' not in lines[1] and '信仰' not in lines[1]
    assert '金币' not in lines[2] and '信仰' not in lines[2]
    # Exact East-Asian display column alignment beneath value start
    gold_val_col = _dw(lines[0][:lines[0].index('1000')])
    faith_val_col = _dw(lines[0][:lines[0].index('2000')])
    assert _dw(lines[1][:lines[1].index('1500')]) == gold_val_col
    assert _dw(lines[2][:lines[2].index('2500')]) == faith_val_col

    # 3-turn sliding window + disk persistence across store reset
    boot = 'a' * 24
    snap._STORES.clear()

    def make_raw(turn, gold, ux):
        return {
            'game': {'boot': boot, 'player': 0},
            'turn': turn,
            'phase': 'PLAYER_TURN',
            'overview': {'gold': gold, 'gold_per_turn': 10, 'faith': 200, 'science': 20.0, 'culture': 10.0,
                         'population': 5, 'city_count': 1, 'research': 'TECH_MINING', 'civic': 'CIVIC_CODE_OF_LAWS'},
            'snap': {'research_turns': 3, 'civic_turns': 4, 'royal_society': False, 'religion_created': -1,
                     'faith_per_turn': 4, 'prophet_points': 10, 'prophet_rate': 2, 'prophet_cost': 60},
            'cities': {'65536': {'name': 'Vienna', 'x': 10, 'y': 10, 'pop': 5, 'housing': 8,
                                 'food_surplus': 2, 'production': 12, 'walls': 0, 'producing': 'UNIT_BUILDER', 'producing_turns': 4}},
            'units': {'131073': {'type': 'UNIT_WARRIOR', 'x': ux, 'y': 10, 'moves': 2, 'max_moves': 2,
                                 'hp': 100, 'attacks': 1, 'ready': True, 'queued': False}},
            'diplomacy': {},
            'pending': {'open_popups': ''},
        }

    sid1, _ = snap.record_snapshot(tmp_path, make_raw(17, 1000, 10), 'get_live_snapshot')
    sid2 = snap.record_write_delta(tmp_path, boot, 17, 'move_unit', unit_id=131073, unit_after={'x': 11, 'y': 10, 'moves': 0, 'ready': False})
    assert sid2 and sid2 != sid1
    snap.record_snapshot(tmp_path, make_raw(18, 1050, 11), 'end_turn')
    snap.record_snapshot(tmp_path, make_raw(19, 1100, 12), 'end_turn')
    sid_t20, store_t20 = snap.record_snapshot(tmp_path, make_raw(20, 1150, 13), 'end_turn')
    # Window must slide to T18..T20 (T17 folded into T18 baseline)
    assert store_t20['baseline']['turn'] == 18
    assert all(ev['turn'] >= 18 for ev in store_t20['events'])

    # Clear in-memory cache and recover snapshot_id from disk
    snap._STORES.clear()
    recovered = snap.lookup_snapshot(tmp_path, sid_t20, boot=boot)
    assert recovered['turn'] == 20 and recovered['units']['131073']['x'] == 13


def test_phase2_snapshot_lua_compiles_lua51():
    lua51 = pytest.importorskip('lupa.lua51').LuaRuntime()
    code = snap._SNAPSHOT_EXTRA.replace('__INCLUDE_THREATS__', 'true')
    lua51.compile(code)


def test_phase2_autofill_manual_priority_and_write_optimistic_lock(tmp_path):
    boot = 'b' * 24
    snap._STORES.clear()
    raw = {
        'game': {'boot': boot, 'player': 0},
        'turn': 25,
        'phase': 'PLAYER_TURN',
        'overview': {'gold': 500, 'faith': 300},
        'snap': {'faith_per_turn': 12, 'religion_created': -1, 'prophet_points': 40, 'prophet_rate': 4, 'prophet_cost': 60},
        'cities': {'65536': {'name': 'Vienna', 'x': 22, 'y': 27, 'production': 18, 'producing': 'BUILDING_HANGING_GARDENS', 'producing_turns': 5}},
        'units': {'131073': {'type': 'UNIT_WARRIOR', 'x': 20, 'y': 27, 'moves': 2, 'hp': 100, 'attacks': 1, 'ready': True}},
        'diplomacy': {},
        'pending': {},
    }
    sid, _ = snap.record_snapshot(tmp_path, raw, 'get_live_snapshot')
    api = Mock(data=tmp_path)

    # Manual faith_now=999 MUST override snapshot's 300 (Q13)
    filled, meta = autofill.autofill_advisor(
        'advisor_religion',
        {'snapshot_id': sid, 'player': {'faith_now': 999}},
        api,
    )
    assert filled['player']['faith_now'] == 999
    assert filled['player']['faith_per_turn'] == 12.0
    assert filled['prophet']['cost_points'] == 60.0
    assert meta['snapshot_id'] == sid

    # Write autofill injects frozen boot/turn/from_x/from_y
    w_args, ctx = autofill.autofill_write(
        'move_unit',
        {'snapshot_id': sid, 'unit_id': 131073, 'target_x': 21, 'target_y': 27, 'confirm': True},
        api,
    )
    assert w_args['boot'] == boot and w_args['turn'] == 25
    assert (w_args['from_x'], w_args['from_y']) == (20, 27)
    assert 'snapshot_id' not in w_args and ctx['snapshot_id'] == sid

    # Missing unit in snapshot must raise STALE_SNAPSHOT
    with pytest.raises(ValueError, match='STALE_SNAPSHOT'):
        autofill.autofill_write('move_unit', {'snapshot_id': sid, 'unit_id': 999999, 'target_x': 21, 'target_y': 27}, api)

    # enrich_write_result preserves full before/after AND adds lossless changes + chain snapshot_id
    payload = {
        'ok': True, 'status': 'ARRIVED',
        'order': {'boot': boot, 'turn': 25, 'unit_id': 131073, 'action': 'move'},
        'before': {'x': 20, 'y': 27, 'moves': 2, 'hp': 100},
        'after': {'x': 21, 'y': 27, 'moves': 0, 'hp': 100},
    }
    res = {'content': [{'type': 'text', 'text': json.dumps(payload)}], 'isError': False}
    enriched = autofill.enrich_write_result('move_unit', w_args, res, api, ctx)
    parsed = json.loads(enriched['content'][0]['text'])
    assert parsed['before']['hp'] == 100 and parsed['after']['hp'] == 100
    assert parsed['changes'] == {'moves': [2, 0], 'x': [20, 21]}
    assert parsed['snapshot_id'] != sid


def test_phase3_refresh_ttl_port_diag_and_runtime_persistence(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, 'HOME', tmp_path)
    runtime_state.save_pending_turn({'pending': True, 'turn_from': 42, 'blocked': False, 'boot': 'c' * 24})
    loaded = runtime_state.load_pending_turn()
    assert loaded and loaded['turn_from'] == 42 and loaded['boot'] == 'c' * 24
    runtime_state.save_pending_turn(None)
    assert runtime_state.load_pending_turn() is None

    runtime_state.save_receipt('unit_order', 't1', {'ok': True, 'status': 'ARRIVED'})
    assert runtime_state.load_receipt('unit_order', 't1') == {'ok': True, 'status': 'ARRIVED'}

    # refresh_lua_states TTL cache skips duplicate handshake within 2.5s
    conn = connection.GameConnection()
    conn._writer = Mock(is_closing=lambda: False)
    conn._reader = Mock()
    hs = AsyncMock(return_value=('Civ6', ['0', 'GameCore_Tuner', '1', 'InGame']))
    monkeypatch.setattr(connection.tuner_client, 'handshake', hs)
    asyncio.run(conn.refresh_lua_states(max_age=2.5))
    asyncio.run(conn.refresh_lua_states(max_age=2.5))
    assert hs.await_count == 1
    asyncio.run(conn.refresh_lua_states())
    assert hs.await_count == 2

    # Port conflict diagnostics parses external ESTABLISHED holder on 4318
    fake_netstat = Mock(stdout='  TCP    127.0.0.1:52444        127.0.0.1:4318         ESTABLISHED     99991\n')
    with patch.object(connection.sys, 'platform', 'win32'), patch.object(connection.subprocess, 'run', return_value=fake_netstat):
        msg = conn._diagnose_port_conflict()
        assert '99991' in msg and '4318' in msg


def test_phase4_community_write_readback_and_lua51(monkeypatch):
    lua51 = pytest.importorskip('lupa.lua51').LuaRuntime()
    monkeypatch.setattr(asyncio, 'sleep', AsyncMock())

    captured_verify = []
    conn = Mock()

    async def fake_write(code):
        if 'VERIFIED|' in code:
            lua51.compile(code)
            captured_verify.append(code)
            return ['VERIFIED|ok_test']
        return ['OK:DONE|ok']

    conn.execute_write = AsyncMock(side_effect=fake_write)
    gs = game_state.GameState(conn)

    r1 = asyncio.run(gs.purchase_tile(65536, 10, 12))
    assert '| verified=ok_test' in r1
    r2 = asyncio.run(gs.change_government('GOVERNMENT_CLASSICAL_REPUBLIC'))
    assert '| verified=ok_test' in r2
    r3 = asyncio.run(gs.choose_pantheon('BELIEF_FERTILITY_RITES'))
    assert '| verified=ok_test' in r3
    r4 = asyncio.run(gs.upgrade_unit(131073))
    assert '| verified=ok_test' in r4
    r5 = asyncio.run(gs.appoint_governor('GOVERNOR_THE_EDUCATOR'))
    assert '| verified=ok_test' in r5
    r6 = asyncio.run(gs.assign_governor('GOVERNOR_THE_EDUCATOR', 65536))
    assert '| verified=ok_test' in r6
    assert len(captured_verify) == 6

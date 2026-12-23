"""Offline tests: fake resident, synthetic local replay, no private archive."""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from civ_mcp.plus import luacheck_min, plus_map as maps


RUN_ID = 'test-empire-00'


def view(api=None, **args):
    return maps.dispatch('get_map_view', args, api)


def capture(rows, turn=5, pid=2):
    return [f'MH|{turn}|{pid}|4|1', 'MV|'+';'.join(rows), f'MF|{turn}|{pid}|{len(rows)}']


class Resident:
    def __init__(self):
        self.game = dict(phase='PLAYER_TURN', turn=5, run='one', player=2, leader='L', gameSeed=111, mapSeed=222)
        self.change = {}
        self.calls = []
        self.ui = capture([
            'R|1|3',
            'V|2|0|2|0|RESOURCE_WHEAT|3|0|-1|1|6,2,0,?,0,1',
            'C|2|2|4|LOC_CITY_NAME_A|98.5|4',
            'U|2|2|UNIT_SCOUT|false', 'T|2|1', 'T|2|3',
            'V|3|1|4|?|-|-1|-1|3|0|2,3,0,0,0,0',
            'C|3|4|3|LOC_CITY_NAME_B|?|?', 'U|3|4|UNIT_WARRIOR|true',
        ])
        self.core = capture(['Y|0|99,0,0,0,0,0', 'Y|1|55,0,0,0,0,0',
                             'Y|2|3,2,0,?,0,1', 'Y|3|2,3,0,0,0,0'])

    def session(self):
        return {**self.game, **(self.change if self.calls else {})}

    def lua(self, code, state='InGame'):
        self.calls.append((code, state))
        if state == 'InGame':
            return self.ui
        if state == 'GameCore_Tuner':
            return self.core
        raise AssertionError(state)


class PlayerView(unittest.TestCase):
    def test_authoritative_visibility_and_numeric_sources(self):
        api = Resident()
        m = view(api, layers=list(maps.BASE + maps.LIVE), include_tiles=True)
        self.assertEqual([s for _, s in api.calls], ['InGame', 'GameCore_Tuner'])
        self.assertEqual(m['visibility'], {'visible': 2, 'revealed': 1, 'unknown': 1})
        self.assertFalse(m['omniscient'])
        unknown, fog, visible, other = m['tiles']
        self.assertEqual(unknown, {'x': 0, 'y': 0, 'visibility': 'unknown'})
        self.assertEqual(fog, {'x': 1, 'y': 0, 'terrain': 3, 'visibility': 'revealed'})
        self.assertEqual(visible['yields']['food'], 6)
        self.assertEqual(visible['gamecore_yields']['food'], 3)
        self.assertIsNone(visible['yields']['science'])
        self.assertEqual(visible['yields']['culture'], 0)
        self.assertEqual(visible['resource'], 'RESOURCE_WHEAT')
        self.assertNotIn('resource', other)
        self.assertIsNone(other['road'])
        self.assertEqual(m['yields']['compared'], 2)
        self.assertEqual(m['yields']['difference_count'], 1)
        self.assertEqual(m['cities'][0]['loyalty'], 98.5)
        self.assertEqual(m['cities'][0]['religion'], 4)
        self.assertIsNone(m['cities'][1]['religion'])
        self.assertEqual(m['trade'], [{'x': 2, 'y': 0, 'to': [3, 0]}])
        self.assertEqual(m['units'][0]['type'], 'UNIT_SCOUT')
        self.assertFalse(m['units'][0]['hostile'])
        self.assertTrue(m['units'][1]['hostile'])
        with Image.open(io.BytesIO(m.pop('_png'))) as png:
            self.assertEqual(png.format, 'PNG')
            self.assertEqual(list(png.size), m['image_size'])
            png.verify()
        json.dumps(m, allow_nan=False)

    def test_unknown_and_fog_drop_auxiliary_records(self):
        api = Resident()
        api.ui = capture(['R|1|3', 'C|1|1|1|hidden|2|3', 'U|0|4|hidden', 'U|1|4|hidden'])
        m = view(api, include_tiles=True)
        self.assertFalse(m['cities'] or m['units'])
        self.assertNotIn('hidden', str(m['tiles']))
        self.assertEqual(len(api.calls), 1)

    def test_front_only_and_conflicting_observations(self):
        api = Resident()
        m = view(api, layers=['front'])
        self.assertEqual(m['units'][1]['type'], 'UNIT_WARRIOR')
        self.assertNotIn('cities', m)
        self.assertNotIn('tiles', m)
        api.ui = capture(['V|1|3|1|0|-|0|0|0|0|-', 'R|1|3'])
        with self.assertRaisesRegex(ValueError, 'conflicting'):
            view(api)

    def test_optional_unit_api_failure_retains_the_map(self):
        api = Resident()
        api.ui = capture(['V|1|3|1|0|-|0|0|0|0|-', 'E|1|units', 'E|1|cities'])
        m = view(api, include_tiles=True)
        self.assertEqual(m['tiles'][1]['terrain'], 3)
        self.assertFalse(m['units'])
        self.assertEqual(len(m['warnings']), 2)

    def test_unavailable_core_never_replaces_ingame(self):
        api = Resident()
        api.core = []
        m = view(api, layers=['yields'], include_tiles=True)
        self.assertEqual(m['tiles'][2]['yields']['food'], 6)
        self.assertEqual(m['yields']['compared'], 0)
        self.assertIn('GameCore_Tuner', m['warnings'][0])
        api = Resident()
        view(api, layers=['yields'], compare_yields=False)
        self.assertEqual(len(api.calls), 1)

    def test_turn_identity_and_capture_integrity(self):
        for field in ('turn', 'player', 'run', 'leader', 'gameSeed', 'mapSeed', 'boot', 'ruleset', 'phase'):
            with self.subTest(field=field):
                api = Resident()
                api.change[field] = 'changed'
                with self.assertRaisesRegex(ValueError, 'session changed'):
                    view(api)
        api = Resident()
        api.core = capture(['Y|2|3,0,0,0,0,0'], turn=6)
        with self.assertRaisesRegex(ValueError, 'identity'):
            view(api, layers=['yields'])
        api.ui[-1] = 'MF|5|2|1000'
        with self.assertRaisesRegex(ValueError, 'lost records'):
            view(api)
        api.game['phase'] = 'OFFLINE'
        api.calls.clear()
        with self.assertRaises(ValueError):
            view(api)
        self.assertFalse(api.calls)

    def test_probe_guards_and_syntax(self):
        api = Resident()
        view(api, layers=list(maps.BASE + maps.LIVE), markers=[{'x': 2, 'y': 0, 'label': 'A;print(1)'}])
        ui, core = [code for code, _ in api.calls]
        for code in (ui, core):
            self.assertLess(len(code), 65536)
            self.assertNotIn('---END---', code)
            self.assertNotIn('A;print(1)', code)
            self.assertIn('vis:IsRevealed(x,y)', code)
            self.assertIn('if vis:IsVisible(x,y)==true then', code)
            self.assertEqual(luacheck_min.check(Mock(read_text=Mock(return_value=code))), [])
        for guard in ('IsResourceVisible(a.Hash)', 'a.PrereqTech', 'a.PrereqCivic',
                      'HasTech(', 'HasCivic(', 'vis:IsUnitVisible(u)~=true', 'u.IsDelayedDeath and u:IsDelayedDeath()',
                      'u.GetUnitType and u:GetUnitType() or u:GetType()', 'not pcall(units,i,x,y)'):
            self.assertIn(guard, ui)
        self.assertNotIn('GetResourceType', core)

    def test_validate_before_lua_and_no_replay_fallback(self):
        for args in ({'perspective': 'omniscient'}, {'run_id': RUN_ID}, {'turn': 3},
                     {'perspective': 'replay', 'turn': 3, 'run_id': '../a'},
                     {'perspective': 'replay', 'run_id': RUN_ID}, {'center_x': 2}, {'radius': True},
                     {'center_x': '1);print(4)', 'center_y': 3}, {'layers': ['other']},
                     {'markers': [{'x': 1, 'y': False}]}, {'include_tiles': 1}, {'file': 'x'}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                view(**args)

    def test_hex_radius_and_edges(self):
        self.assertEqual(len(maps._region(20, 20, (10, 10, 3))), 37)
        for cy in (4, 5):
            region = set(maps._region(10, 10, (3, cy, 1)))
            self.assertEqual(region-{cy*10+3}, {y*10+x for x,y in maps._adjacent(3, cy)})
        self.assertEqual(maps._region(10, 10, (0, 0, 1)), [0, 1, 10])


class ReplayView(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        patcher = patch.object(maps, 'ARCHIVE', root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.static = root/'mapstatic_case.json'
        self.turns = root/'mapturns_case.jsonl'
        self.static.write_text(json.dumps(dict(gridW=2, gridH=1, initialTurn=2, initialCities=[],
                                              terrain=[3, -1, 0, 1, 1, 8, 0, 1, 0, 0, 0, -1],
                                              initialRoutes=[-1,-1], initialOwners=[1,-1])), encoding='utf8')
        self.delta = dict(turn=3, owners=[0,-1,1,0], roads=[1,0], cities=[dict(x=1,y=0,pid=0,pop=2,name='TEST')])
        self.turns.write_text(json.dumps(self.delta)+'\n{"turn":4,"cities":[]}', encoding='utf8')

    def replay(self, turn, **args):
        return view(perspective='replay', run_id='case', turn=turn, **args)

    def test_apply_pairs_snapshot_and_no_mutating_file(self):
        original = self.turns.read_bytes()
        t2 = self.replay(2, include_tiles=True)
        self.assertEqual(t2['tiles'][0]['resource'], 8)
        self.assertEqual(t2['tiles'][0]['owner'], 1)
        self.assertFalse(t2['cities'])
        t3 = self.replay(3, layers=['cities','units','yields'], center_x=1, center_y=0, radius=0)
        self.assertTrue(t3['omniscient'])
        self.assertEqual(t3['unavailable_layers'], ['units','yields'])
        self.assertNotIn('units', t3)
        self.assertEqual(t3['tiles'][0]['road'], 0)
        self.assertEqual(t3['cities'][0]['owner'], 0)
        t4 = self.replay(4, include_tiles=True)
        self.assertFalse(t4['cities'])
        self.assertEqual(t4['tiles'][0]['owner'], -1)
        self.assertEqual(t4['tiles'][1]['owner'], 0)
        self.assertEqual(self.turns.read_bytes(), original)

    def test_no_guess_for_absent_or_corrupt_history(self):
        for t in (1, 5):
            with self.assertRaises(ValueError):
                self.replay(t)
        for row in (dict(turn=4), dict(turn=3, owners=[-1,1]), dict(turn=3, roads=[0]),
                    dict(turn=3, owners=[2,0])):
            self.turns.write_text(json.dumps(row), encoding='utf8')
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.replay(4)


class HistoricalReplay(unittest.TestCase):
    def test_replay_turns_and_tiles(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        patcher = patch.object(maps, 'ARCHIVE', root)
        patcher.start()
        self.addCleanup(patcher.stop)
        n=74*46
        towns=[dict(x=i*4,y=5,pid=i%8,pop=2,name=f'TEST_{i}') for i in range(14)]
        owners=[-1]*n
        for c in towns:owners[74*c['y']+c['x']]=c['pid']
        first=dict(gridW=74,gridH=46,initialTurn=2,initialCities=towns,
                   terrain=[3,-1,0,0,0,-1]*n,initialOwners=owners,initialRoutes=[-1]*n)
        (root/f'mapstatic_{RUN_ID}.json').write_text(json.dumps(first),encoding='utf8')
        new_city=dict(x=52,y=31,pid=5,pop=1,name='TEST_NEW')
        index=31*74+52
        delta=dict(turn=3,cities=[*towns,new_city],roads=[index,0],
                   owners=[v for offset in (0,1,-1,74,-74,-73,75) for v in (index+offset,5)])
        (root/f'mapturns_{RUN_ID}.jsonl').write_text(json.dumps(delta)+'\n{"turn":4}',encoding='utf8')
        snapshots = []
        for t, count in [(2, 14), (3, 15), (4, 15)]:
            s = view(perspective='replay', run_id=RUN_ID, turn=t, include_tiles=True)
            self.assertEqual((s['width'], s['height']), (74, 46))
            self.assertEqual(len(s['cities']), count)
            self.assertTrue(all(c['owner'] == c['pid'] for c in s['cities']))
            self.assertEqual(len(s['tiles']), 3404)
            self.assertTrue(s['_png'].startswith(b'\x89PNG\r\n\x1a\n'))
            snapshots.append(s['tiles'])
        a, b, c = snapshots
        self.assertEqual(sum(x['owner'] != y['owner'] for x,y in zip(a,b)), 7)
        self.assertEqual(b, c)
        bu = b[31*74+52]
        self.assertEqual((bu['city']['name'],bu['owner'],bu['road']), ('TEST_NEW',5,0))


if __name__ == '__main__':
    unittest.main()

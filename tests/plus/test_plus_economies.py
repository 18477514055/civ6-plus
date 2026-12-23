"""Read-only checks for plus_economies: mocked resident API + optional lupa.lua53."""
import json
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
from civ_mcp.plus import plus_economies
from civ_mcp.plus.plus_economies import TOOLS, dispatch
from lupa.lua53 import LuaRuntime

GAME = dict(phase='PLAYER_TURN', player=0, turn=17, boot='ordinary-boot')
BASE = ['OBS|player|number|0', 'OBS|turn|number|17']
MC, CLANS, SOCIETIES = 'get_monopolies_and_corporations', 'get_barbarian_clans', 'get_secret_societies'


def _api(lines):
    api = Mock()
    api.session.return_value = GAME
    api.lua.return_value = BASE + lines
    return api


class Contract(unittest.TestCase):
    def test_schema_and_strict_inputs(self):
        self.assertEqual({t['name'] for t in TOOLS}, {MC, CLANS, SOCIETIES})
        names = {t['name'] for t in TOOLS}
        api = Mock()
        for name, args in [('get_heroes', {}), (MC, {'x': 1}), (CLANS, {'player': 0}), (SOCIETIES, [])]:
            self.assertIn(name, names | {'get_heroes'})
            with self.subTest(name=name), self.assertRaises(ValueError):
                dispatch(name, args, api)
        self.assertFalse(api.mock_calls)

    def test_no_write_or_guessing_calls_in_queries(self):
        for name, query in plus_economies._QUERIES.items():
            with self.subTest(name=name):
                self.assertNotRegex(query, r'\b(Request|Set|Change|Finish|Restore)[A-Z]')
                self.assertNotIn('vis:IsRevealed', query)
                self.assertNotIn('IsRevealed(', query)
        self.assertIn('vis:IsVisible(x, y) == true', plus_economies._QUERIES[CLANS])
        self.assertIn("HasMet(target) == true", plus_economies._QUERIES[CLANS])

    def test_capture_turn_and_player_drift(self):
        for lines in (['OBS|turn|number|18'], ['OBS|player|number|1']):
            api = _api(lines)
            api.lua.return_value = BASE + lines
            # BASE wins: craft explicit mismatching replacement
            api.lua.return_value = ['OBS|player|number|0', 'OBS|turn|number|18']
            with self.assertRaises(ValueError):
                dispatch(MC, {}, api)
        api = _api([])
        api.lua.return_value = ['OBS|player|number|1', 'OBS|turn|number|17']
        with self.assertRaises(ValueError):
            dispatch(CLANS, {}, api)

    def test_mock_ingame_read_and_empty_modes(self):
        for name, marker, key in [
            (MC, 'OBS|economic_manager_available|boolean|false', 'monopolies_and_corporations'),
            (CLANS, 'OBS|barbarian_manager_available|boolean|false', 'barbarian_clans'),
            (SOCIETIES, 'OBS|secret_societies_table_available|boolean|false', 'secret_societies'),
        ]:
            api = _api([marker])
            result = dispatch(name, {}, api)
            self.assertEqual(result['source'], 'InGame')
            self.assertEqual(result['turn'], 17)
            self.assertIn(key, result)
            self.assertIs(api.lua.call_args.kwargs.get('state'), 'InGame')
            json.dumps(result, allow_nan=False)
        self.assertFalse(dispatch(MC, {}, _api([ 'OBS|economic_manager_available|boolean|false' ]))[
            'monopolies_and_corporations']['economic_manager_available'])

    def test_shaping_from_obs_lines(self):
        lines = [
            'OBS|economic_manager_available|boolean|true',
            'OBS|map_resources_available|boolean|true',
            'OBS|mercantilism_unlocked|boolean|false',
            'OBS|industries.1.x|number|1', 'OBS|industries.1.y|number|1',
            'OBS|industries.1.owner|number|0', 'OBS|industries.1.own|boolean|true',
            'OBS|industries.1.improvement|string|IMPROVEMENT_INDUSTRY',
            'OBS|industries.1.resource_type|string|RESOURCE_SILK', 'OBS|industries.1.resource_index|number|5',
            'OBS|industries.1.pillaged|boolean|false', 'OBS|industry_count|number|1',
            'OBS|corporations.1.x|number|3', 'OBS|corporations.1.y|number|3',
            'OBS|corporations.1.owner|number|2', 'OBS|corporations.1.own|boolean|false',
            'OBS|corporations.1.improvement|string|IMPROVEMENT_CORPORATION',
            'OBS|corporations.1.resource_type|string|RESOURCE_SILK', 'OBS|corporations.1.resource_index|number|5',
            'OBS|corporations.1.pillaged|boolean|false', 'OBS|corporations.1.corporation_name|string|Civ2 Silk Co',
            'OBS|corporation_count|number|1',
            'OBS|products.1.city_id|number|11', 'OBS|products.1.building|string|BUILDING_STOCK_EXCHANGE',
            'OBS|products.1.slot|number|0', 'OBS|products.1.work_index|number|501',
            'OBS|products.1.work_type|string|GREATWORK_PRODUCT_TEA_1', 'OBS|products.1.name|string|LOC_TEA_1',
            'OBS|products.1.resource_type|string|RESOURCE_TEA', 'OBS|product_count|number|1',
            'OBS|luxuries.RESOURCE_SILK.index|number|5', 'OBS|luxuries.RESOURCE_SILK.name|string|LOC_SILK',
            'OBS|luxuries.RESOURCE_SILK.map_total|number|100',
            'OBS|luxuries.RESOURCE_SILK.owners.1.player|number|0',
            'OBS|luxuries.RESOURCE_SILK.owners.1.controlled|number|30',
            'OBS|luxuries.RESOURCE_SILK.owners.1.share|number|0.3',
            'OBS|luxuries.RESOURCE_SILK.owners.1.monopoly|boolean|true',
            'OBS|luxuries.RESOURCE_SILK.owners.2.player|number|2',
            'OBS|luxuries.RESOURCE_SILK.owners.2.controlled|number|25',
            'OBS|luxuries.RESOURCE_SILK.owners.2.share|number|0.25',
            'OBS|luxuries.RESOURCE_SILK.owners.2.monopoly|boolean|false',
            'OBS|luxury_count|number|1',
        ]
        data = dispatch(MC, {}, _api(lines))['monopolies_and_corporations']
        self.assertIs(data['mercantilism_unlocked'], False)
        self.assertEqual(data['industry_count'], 1)
        self.assertEqual(data['industries'][0]['resource_type'], 'RESOURCE_SILK')
        self.assertEqual(data['corporations'][0]['corporation_name'], 'Civ2 Silk Co')
        self.assertIs(data['corporations'][0]['own'], False)
        self.assertEqual(data['products'][0]['work_type'], 'GREATWORK_PRODUCT_TEA_1')
        self.assertEqual(data['products'][0]['resource_type'], 'RESOURCE_TEA')
        lux = data['luxuries'][0]
        self.assertEqual(lux['resource_type'], 'RESOURCE_SILK')
        self.assertEqual([(o['player'], o['controlled'], o['share'], o['monopoly']) for o in lux['owners']],
                         [(0, 30, None, None), (2, 25, None, None)])
        self.assertIsNone(lux['map_total'])
        self.assertNotIn('monopoly_player_known', json.dumps(data))


_FIXTURE = r'''
Locale = {Lookup = function(s) return s end}
-- Civ6 GameInfo iterators return ONE value per step (the row), not index,row.
function iter(rows)
  return setmetatable(rows, {__call = function(self)
    local i = 0
    return function()
      i = i + 1
      local r = self[i]
      if r ~= nil then return r end
    end
  end})
end
PlayerConfigurations = {
  [2] = {GetCivilizationShortDescription = function() return 'LOC_CIV_2' end,
         GetLeaderName = function() return 'LOC_LEADER_2' end},
  [9] = {GetCivilizationShortDescription = function() return 'LOC_CIV_9' end,
         GetLeaderName = function() return 'LOC_LEADER_9' end},
}

-- ---- resources / improvements / works ----
local SILK = {Index=5, ResourceType='RESOURCE_SILK', ResourceClassType='RESOURCECLASS_LUXURY', Name='LOC_RESOURCE_SILK_NAME'}
local TEA = {Index=6, ResourceType='RESOURCE_TEA', ResourceClassType='RESOURCECLASS_LUXURY', Name='LOC_RESOURCE_TEA_NAME'}
local IRON = {Index=7, ResourceType='RESOURCE_IRON', ResourceClassType='RESOURCECLASS_STRATEGIC', Name='LOC_RESOURCE_IRON_NAME'}
local resources = iter({SILK, TEA, IRON})
resources.RESOURCE_SILK, resources.RESOURCE_TEA, resources.RESOURCE_IRON = SILK, TEA, IRON
resources[5], resources[6], resources[7] = SILK, TEA, IRON

local IND = {ImprovementType='IMPROVEMENT_INDUSTRY', Hash=701, Index=71}
local CORP = {ImprovementType='IMPROVEMENT_CORPORATION', Hash=702, Index=72}
local CAMP = {ImprovementType='IMPROVEMENT_BARBARIAN_CAMP', Hash=703, Index=73}
local improvements = {[71]=IND, [72]=CORP, [73]=CAMP,
  IMPROVEMENT_INDUSTRY=IND, IMPROVEMENT_CORPORATION=CORP, IMPROVEMENT_BARBARIAN_CAMP=CAMP}
local improvementsMode = {[701]={Industry=true}, [702]={Corporation=true}}

local B_STOCK = {Index=51, BuildingType='BUILDING_STOCK_EXCHANGE'}
local B_MONUMENT = {Index=52, BuildingType='BUILDING_MONUMENT'}
local buildings = iter({B_STOCK, B_MONUMENT})

local GW1 = {GreatWorkType='GREATWORK_PRODUCT_TEA_1', GreatWorkObjectType='GREATWORKOBJECT_PRODUCT', Name='LOC_GREATWORK_PRODUCT_TEA_1_NAME'}
local GW2 = {GreatWorkType='GREATWORK_SCULPTURE_1', GreatWorkObjectType='GREATWORKOBJECT_SCULPTURE', Name='LOC_GREATWORK_SCULPTURE_1_NAME'}
local greatWorks = {GW_TEA_1=GW1, GW_SCULPT=GW2}
local gwImprovement = iter({{GreatWorkType='GREATWORK_PRODUCT_TEA_1', ResourceType='RESOURCE_TEA'},
                            {GreatWorkType='GREATWORK_SCULPTURE_1', ResourceType='RESOURCE_SILK'}})

-- ---- secret societies ----
local SOC1 = {Index=1, SecretSocietyType='SECRETSOCIETY_OWLS_OF_MINERVA', Name='LOC_SOC_OWLS_NAME', GovernorType='GOVERNOR_OWLS_OF_MINERVA'}
local SOC2 = {Index=2, SecretSocietyType='SECRETSOCIETY_HERMETIC_ORDER', Name='LOC_SOC_HERMETIC_NAME', GovernorType='GOVERNOR_HERMETIC_ORDER'}
local GOV1 = {Index=21, GovernorType='GOVERNOR_OWLS_OF_MINERVA', Hash=2101}
local GOV2 = {Index=22, GovernorType='GOVERNOR_HERMETIC_ORDER', Hash=2202}
local sets = iter({
  {GovernorType='GOVERNOR_OWLS_OF_MINERVA', GovernorPromotion='GOVERNOR_PROMOTION_OWLS_OF_MINERVA_1'},
  {GovernorType='GOVERNOR_OWLS_OF_MINERVA', GovernorPromotion='GOVERNOR_PROMOTION_OWLS_OF_MINERVA_2'},
  {GovernorType='GOVERNOR_OWLS_OF_MINERVA', GovernorPromotion='GOVERNOR_PROMOTION_OWLS_OF_MINERVA_3'},
  {GovernorType='GOVERNOR_HERMETIC_ORDER', GovernorPromotion='GOVERNOR_PROMOTION_HERMETIC_ORDER_1'},
})
local promotions = {
  GOVERNOR_PROMOTION_OWLS_OF_MINERVA_1={Name='LOC_P1_NAME', Hash=3101, BaseAbility=true},
  GOVERNOR_PROMOTION_OWLS_OF_MINERVA_2={Name='LOC_P2_NAME', Hash=3102},
  GOVERNOR_PROMOTION_OWLS_OF_MINERVA_3={Name='LOC_P3_NAME', Hash=3103},
  GOVERNOR_PROMOTION_HERMETIC_ORDER_1={Name='LOC_H1_NAME', Hash=3201, BaseAbility=true},
}
local owlsGov = {HasPromotion=function(self, h) return h == 3101 or h == 3102 end}
local governors = {
  GetSecretSociety=function(self) return 1 end,
  HasGovernor=function(self, h) return h == 2101 end,
  CanEverAppointGovernor=function(self, h) return h == 2101 end,
  CanPromoteGovernor=function(self, h) return h == 2101 end,
  GetGovernor=function(self, h) if h == 2101 then return owlsGov end return nil end,
  CanEarnPromotion=function(self, gh, ph) return gh == 2101 and ph == 3103 end,
}

GameInfo = {
  Resources=resources, Improvements=improvements, Improvements_MODE=improvementsMode,
  Buildings=buildings, Civics={CIVIC_MERCANTILISM={Index=9}},
  GreatWorkSlotTypes={[401]={GreatWorkSlotType='GREATWORKSLOT_PRODUCT'}},
  GreatWorks=greatWorks, GreatWorks_ImprovementType=gwImprovement,
  SecretSocieties=iter({SOC1, SOC2}), Governors=iter({GOV1, GOV2}),
  GovernorPromotionSets=sets, GovernorPromotions=promotions,
  BarbarianTribeNames={[3]={TribeNameType='TRIBE_NAME_3', TribeDisplayName='LOC_TRIBE_NAME_3'},
                       [4]={TribeNameType='TRIBE_NAME_4', TribeDisplayName='LOC_TRIBE_NAME_4'}},
  BarbarianTribes={[2]={TribeType='TRIBE_CLAN_MELEE_OPEN', Name='LOC_TRIBE_TYPE_2'}},
}

-- ---- map ----
local W, H = 10, 10
local plots = {}
local function mkplot(x, y, owner, imp, res)
  local p = {x=x, y=y, owner=owner, imp=imp, res=res}
  function p:GetX() return self.x end
  function p:GetY() return self.y end
  function p:GetIndex() return self.x + self.y * 10 end
  function p:GetOwner() return self.owner end
  function p:GetImprovementType() return self.imp end
  function p:GetResourceType() return self.res end
  function p:IsImprovementPillaged() return false end
  plots[p:GetIndex()] = p
  return p
end
for y = 0, H - 1 do for x = 0, W - 1 do mkplot(x, y, -1, -1, -1) end end
mkplot(1, 1, 0, 71, 5)   -- own industry on silk (purchased by city 11)
mkplot(3, 3, 2, 72, 5)   -- met civ2 corporation on silk, visible
mkplot(6, 6, 2, 72, 6)   -- met civ2 corporation on tea, fogged (not visible)
local purchased = {[11] = {11}}  -- index of (1,1)
Map = {
  GetGridSize=function() return W, H end,
  GetPlot=function(x, y) return plots[x + y * 10] end,
  GetPlotByIndex=function(i) return plots[i] end,
  GetCityPlots=function() return {GetPurchasedPlots=function(self, city) return purchased[city:GetID()] end} end,
}
local visible = {[2 + 2 * 10] = true, [3 + 3 * 10] = true}
PlayersVisibility = {[0] = {IsVisible=function(self, x, y) return visible[x + y * 10] == true end,
                             IsRevealed=function(self, x, y) return visible[x + y * 10] == true or x == 6 or x == 4 end}}

-- ---- barbarian clans (2,2) visible; (4,4) fogged ----
local clanAt = {[2 + 2 * 10] = 3, [4 + 4 * 10] = 4}
local barb = {
  GetTribeIndexAtLocation=function(self, x, y) return clanAt[x + y * 10] or -1 end,
  GetTribeNameType=function(self, t) return t end,
  GetTribeType=function(self, t) return 2 end,
  GetTribeConversionPoints=function(self, t) if t == 3 then return 30 else return 10 end end,
  GetTribeConversionPointsRequired=function(self, t) return 120 end,
  GetTribeConversionPercent=function(self, t) if t == 3 then return 25 else return 8 end end,
  GetTribeConversionDisabledHelp=function(self, t) return nil end,
  GetTribeBribeTurnsRemaining=function(self, t, pid) return 4 end,
  GetTribeInciteSourcePlayer=function(self, t) return -1 end,
  GetTribeInciteTargetPlayer=function(self, t) return -1 end,
  GetTribeInciteTargets=function(self, t, pid) if t == 3 then return {2, 9} else return {2} end end,
  GetTribeInciteCost=function(self, t, pid, target) return 100 + target end,
}

-- ---- economy manager ----
local mapres = {[5]=100, [6]=40, [7]=500}
local controlled = {[0]={[5]=30, [6]=10}, [2]={[5]=25}, [3]={[5]=50, [6]=30}}
local monopoly = {[5]=0, [6]=3}   -- TEA monopoly held by unmet player 3
local corpNames = {['0:5']='Silk Corp', ['2:5']='Foreign Silk Corp', ['2:6']='Foreign Tea Corp'}
local econ = {
  GetMapResources=function(self) return mapres end,
  GetNumControlledResources=function(self, pid, idx) local t = controlled[pid]; return t and t[idx] or 0 end,
  GetResourceMonopolyPlayer=function(self, idx) return monopoly[idx] or -1 end,
  GetCorporationName=function(self, pid, idx) return corpNames[tostring(pid) .. ':' .. tostring(idx)] end,
}

-- ---- local player ----
local stock = {
  HasBuilding=function(self, id) return id == 51 or id == 52 end,
  GetNumGreatWorkSlots=function(self, id) if id == 51 then return 3 end return nil end,
  GetGreatWorkInSlot=function(self, id, slot)
    if id == 51 then if slot == 0 then return 501 elseif slot == 1 then return 502 else return -1 end end
    return -1
  end,
  GetGreatWorkTypeFromIndex=function(self, work)
    if work == 501 then return 'GW_TEA_1' elseif work == 502 then return 'GW_SCULPT' end
    return nil
  end,
}
local city = {GetID=function() return 11 end, GetBuildings=function() return stock end}
local cities = {city}
local p0 = {
  IsAlive=function() return true end, IsMajor=function() return true end,
  GetCities=function() return {Members=function() return ipairs(cities) end,
                               GetCount=function() return #cities end} end,
  GetCulture=function() return {HasCivic=function(self, idx) return idx == 9 end} end,
  GetDiplomacy=function() return {HasMet=function(self, pid) return pid == 2 end} end,
  GetGovernors=function() return governors end,
}
Players = {
  [0]=p0,
  [2]={IsAlive=function() return true end, IsMajor=function() return true end},
  [3]={IsAlive=function() return true end, IsMajor=function() return true end},
  [9]={IsAlive=function() return true end, IsMajor=function() return true end},
  [5]={IsAlive=function() return true end, IsMajor=function() return false end},
}
Game = {GetLocalPlayer=function() return 0 end, GetCurrentGameTurn=function() return 17 end,
        GetBarbarianManager=function() return barb end, GetEconomicManager=function() return econ end}

PlayerOperations = {HIRE_CLAN='HIRE_CLAN', INCITE_CLAN='INCITE_CLAN', RANSOM_CLAN='RANSOM_CLAN',
  BRIBE_CLAN='BRIBE_CLAN', PARAM_PLOT_ONE='PARAM_PLOT_ONE'}
PlayerOperationResults = {ADDITIONAL_DESCRIPTION='desc', FAILURE_REASONS='fail'}
local allowed = {HIRE_CLAN=true, INCITE_CLAN=false, RANSOM_CLAN=false, BRIBE_CLAN=true}
UI = {CanStartPlayerOperation=function(pid, op, params, exclusion)
  if exclusion then return false, nil end
  return allowed[op] == true, {desc={'help ' .. tostring(op)}, fail={'fail ' .. tostring(op)}}
end}
'''


@unittest.skipIf(LuaRuntime is None, 'optional lupa.lua53 not installed')
class Dynamic(unittest.TestCase):
    def setUp(self):
        self.vm = LuaRuntime()
        self.vm.execute(_FIXTURE)
        self.api = Mock()
        self.api.session.return_value = GAME
        self.api.lua.side_effect = self.lua

    def lua(self, code, state):
        self.assertEqual(state, 'InGame')
        lines = []
        self.vm.globals().print = lines.append
        self.vm.execute(code)
        return lines

    def get(self, name):
        result = dispatch(name, {}, self.api)
        json.dumps(result, allow_nan=False)
        return result

    def test_monopoly_view(self):
        data = self.get(MC)['monopolies_and_corporations']
        self.assertTrue(data['economic_manager_available'])
        self.assertIs(data['mercantilism_unlocked'], True)
        # own industry (1,1) + visible foreign corporation (3,3); fogged (6,6) excluded
        self.assertEqual([(i['x'], i['y'], i['own'], i['resource_type']) for i in data['industries']],
                         [(1, 1, True, 'RESOURCE_SILK')])
        self.assertEqual([(c['x'], c['y'], c['owner'], c['resource_type'], c['corporation_name'])
                          for c in data['corporations']], [(3, 3, 2, 'RESOURCE_SILK', 'Foreign Silk Corp')])
        # product in city 11 Stock Exchange slot 0; sculpture and empty slot excluded
        self.assertEqual(len(data['products']), 1)
        p = data['products'][0]
        self.assertEqual((p['city_id'], p['building'], p['slot'], p['work_type'], p['resource_type']),
                         (11, 'BUILDING_STOCK_EXCHANGE', 0, 'GREATWORK_PRODUCT_TEA_1', 'RESOURCE_TEA'))
        lux = {x['resource_type']: x for x in data['luxuries']}
        self.assertEqual(set(lux), {'RESOURCE_SILK', 'RESOURCE_TEA'})  # strategic iron excluded
        silk = [(o['player'], o['controlled'], o['share'], o['monopoly']) for o in lux['RESOURCE_SILK']['owners']]
        self.assertEqual(silk, [(0, 30, 0.3, True), (2, 25, 0.25, False)])
        # TEA monopoly is held by unmet player 3: nobody is flagged, nothing leaks
        tea = [(o['player'], o['controlled'], o['share'], o['monopoly']) for o in lux['RESOURCE_TEA']['owners']]
        self.assertEqual(tea, [(0, 10, 0.25, False)])
        self.assertEqual(lux['RESOURCE_TEA']['map_total'], 40)
        self.assertNotIn('monopoly_player', json.dumps(data))

    def test_clan_view_visible_only_and_met_targets(self):
        data = self.get(CLANS)['barbarian_clans']
        self.assertTrue(data['barbarian_manager_available'])
        self.assertEqual(data['clan_count'], 1)
        self.assertEqual(data['gold'], None)  # no GetTreasury stub: unknown, not guessed
        clan = data['clans'][0]
        self.assertEqual((clan['x'], clan['y'], clan['tribe_index'], clan['visible']), (2, 2, 3, True))
        self.assertEqual((clan['name_type'], clan['tribe_type'], clan['display_name']),
                         ('TRIBE_NAME_3', 'TRIBE_CLAN_MELEE_OPEN', 'LOC_TRIBE_NAME_3'))
        self.assertEqual(clan['conversion'], {'points': 30, 'required': 120, 'percent': 25,
                                              'disabled_help': None})
        self.assertEqual(clan['bribe_turns_remaining'], 4)
        # target 9 exists in GetTribeInciteTargets but is not met -> hidden
        self.assertEqual([(t['player'], t['cost'], t['name'], t['met']) for t in clan['incite_targets']],
                         [(2, 102, 'LOC_CIV_2', True)])
        offers = clan['offers']
        self.assertEqual({k: v['can_start'] for k, v in offers.items()},
                         {'hire': True, 'incite': False, 'ransom': False, 'bribe': True})
        self.assertEqual(offers['hire']['help'], ['help HIRE_CLAN'])
        self.assertEqual(offers['hire']['failures'], ['fail HIRE_CLAN'])
        self.assertIs(clan['ransom_shown'], False)

    def test_secret_society_view(self):
        data = self.get(SOCIETIES)['secret_societies']
        self.assertTrue(data['secret_societies_table_available'])
        self.assertEqual(data['member_society_index'], 1)
        self.assertEqual(data['member_society'], 'SECRETSOCIETY_OWLS_OF_MINERVA')
        by_type = {s['society']: s for s in data['societies']}
        owls, hermetic = by_type['SECRETSOCIETY_OWLS_OF_MINERVA'], by_type['SECRETSOCIETY_HERMETIC_ORDER']
        self.assertEqual((owls['discovered'], owls['joined'], owls['has_governor'], owls['can_promote_governor']),
                         (True, True, True, True))
        self.assertEqual((owls['promotion_count'], owls['promotions_owned']), (3, 2))
        self.assertEqual([(p['promotion'], p['base_ability'], p['owned'], p['can_earn'])
                          for p in owls['promotions']],
                         [('GOVERNOR_PROMOTION_OWLS_OF_MINERVA_1', True, True, False),
                          ('GOVERNOR_PROMOTION_OWLS_OF_MINERVA_2', False, True, False),
                          ('GOVERNOR_PROMOTION_OWLS_OF_MINERVA_3', False, False, True)])
        self.assertEqual((hermetic['discovered'], hermetic['joined'], hermetic['has_governor']),
                         (False, False, False))
        # static promotion definitions are listed, but nothing is owned and nothing can be earned
        self.assertEqual([(p['promotion'], p['owned'], p['can_earn']) for p in hermetic['promotions']],
                         [('GOVERNOR_PROMOTION_HERMETIC_ORDER_1', None, False)])
        self.assertEqual(hermetic['promotions_owned'], 0)

    def test_modes_off_returns_false_not_guessed(self):
        self.vm.execute('Game.GetEconomicManager=function() return nil end; '
                        'Game.GetBarbarianManager=function() return nil end; '
                        'GameInfo.SecretSocieties=nil')
        mc = self.get(MC)['monopolies_and_corporations']
        self.assertIs(mc['economic_manager_available'], False)
        self.assertEqual(mc['luxuries'], [])
        clans = self.get(CLANS)['barbarian_clans']
        self.assertIs(clans['barbarian_manager_available'], False)
        self.assertEqual(clans['clans'], [])
        soc = self.get(SOCIETIES)['secret_societies']
        self.assertIs(soc['secret_societies_table_available'], False)
        self.assertEqual(soc['societies'], [])
        self.assertIsNone(soc['member_society'])


if __name__ == '__main__':
    unittest.main()

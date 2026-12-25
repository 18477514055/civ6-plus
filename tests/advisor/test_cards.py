"""Contract, coverage, and editorial tests for ``civ_mcp.advisor.cards``.

The test file is self-contained for an open-source checkout: the allowed tool
names are pinned here and cross-checked against the actual unified registry.
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from typing import Any

import pytest

from civ_mcp.advisor.cards import CARDS, CARDS_BY_ID, TOPICS


EXPECTED_TOPICS = frozenset(
    {
        "opening",
        "cities",
        "expansion",
        "districts",
        "wonders",
        "religion",
        "military",
        "diplomacy",
        "economy",
        "victory",
        "modes",
        "heritage",
    }
)

REQUIRED_KEYS = frozenset({"id", "title", "topic", "signals", "advice", "stop", "tools"})

ID_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
DIGIT_RE = re.compile(r"[0-9０-９]")
FIXED_TURN_RE = re.compile(r"第\s*[0-9０-９零一二两三四五六七八九十百千]+\s*(?:回合|轮)")
THRESHOLD_RE = re.compile(r"(?:至少|最多|不超过|不少于|达到|超过|低于|高于)\s*[0-9０-９零一两二三四五六七八九十百千]")

# Real tool names exposed by the two legacy MCP servers in this repository.
# Kept explicit so the library and its tests remain runnable without the
# private acceptance report being checked in.
COMMUNITY_TOOL_NAMES = """
appoint_governor
assign_governor
change_government
choose_dedication
choose_pantheon
city_action
dismiss_popup
end_turn
form_alliance
found_religion
get_builder_tasks
get_cities
get_city_production
get_city_states
get_dedications
get_diary
get_diplomacy
get_district_advisor
get_empire_resources
get_game_overview
get_global_settle_advisor
get_governors
get_gp_advisor
get_grand_campaign_state
get_great_people
get_map_area
get_notifications
get_pantheon_beliefs
get_pathing_estimate
get_pending_diplomacy
get_pending_trades
get_policies
get_purchasable_tiles
get_religion_beliefs
get_religion_spread
get_settle_advisor
get_spies
get_strategic_map
get_tech_civics
get_trade_destinations
get_trade_options
get_trade_routes
get_unit_promotions
get_units
get_victory_progress
get_wonder_advisor
get_world_congress
kill_game
launch_game
list_saves
load_game_save
load_save
load_save_from_menu
patronize_great_person
promote_governor
promote_unit
propose_peace
propose_trade
purchase_item
purchase_tile
queue_wc_votes
recruit_great_person
reject_great_person
respond_to_diplomacy
respond_to_trade
restart_and_load
run_lua
send_diplomatic_action
send_envoy
set_city_focus
set_city_production
set_policies
set_research
skip_remaining_units
spy_action
unit_action
upgrade_unit
""".split()

PLUS_TOOL_NAMES = """
capture_screen
civ6_game_mode
civ6_install
civ6_launch
civ6_log_tail
civ6_options
civ6_preset
civ6_seal
civ6_set_start
civ6_start_game
civ6_status
civ6_uninstall
compare_state
execute_play_action
execute_unit_order
get_active_mods
get_apocalypse_zombies_state
get_barbarian_clans
get_city_recovery
get_civ_heritage
get_civilization_performance
get_climate_state
get_council_panel
get_culture_victory
get_disaster_history
get_dramatic_ages_status
get_enabled_game_modes
get_great_works
get_hero_targets
get_heroes
get_legal_actions
get_levy_options
get_live_snapshot
get_map_view
get_mode_city_options
get_modifier_breakdown
get_monopolies_and_corporations
get_movable_units
get_pending_decisions
get_play_receipt
get_research_choices
get_secret_societies
get_session_state
get_siege_panel
get_space_race_details
get_theming_helper
get_tile_risk
get_turn_brief
get_unit_order_receipt
get_unit_reach
get_unit_special_actions
get_unit_targets
inspect_city
inspect_screen
inspect_standard_game
inspect_tile
lab_advance
lab_apply
lab_catalog
lab_prepare
lab_receipt
lab_scenario
levy_military
lookup_game_type
manage_city_tile
move_great_work
move_unit
plan_unlocks
play_action_catalog
preview_play_action
preview_unit_order
resume_test_run
start_standard_game
unit_order_catalog
watch_effect
""".split()

COMMUNITY_TOOLS = frozenset(COMMUNITY_TOOL_NAMES)
PLUS_TOOLS = frozenset(PLUS_TOOL_NAMES)
ALLOWED_TOOLS = COMMUNITY_TOOLS | PLUS_TOOLS

VICTORY_KEYWORDS = ("科技胜利", "文化胜利", "征服胜利", "宗教胜利", "外交胜利", "分数胜利")
MODE_KEYWORDS = ("英雄与传奇", "垄断与公司", "秘密结社", "蛮族氏族", "戏剧性时代", "天启", "僵尸防御", "随机科技")
HERITAGE_PEOPLES = ("中国", "阿兹特克", "罗马", "日本", "德国", "玛雅", "巴比伦", "韩国", "俄罗斯")
FORBIDDEN_TOKENS = (
    "C:\\",
    "D:\\",
    "/Users/",
    "Desktop",
    ".json",
    ".md",
    ".py",
    "TODO",
    "FIXME",
    "TBD",
    "XXX",
    "lorem",
    "占位",
    "待补",
)


def _field_text(card: dict[str, Any], field: str) -> str:
    value = card[field]
    if isinstance(value, list):
        return "\n".join(value)
    return value


def _card_text(card: dict[str, Any]) -> str:
    return "\n".join(_field_text(card, field) for field in ("title", "signals", "advice", "stop"))


def test_exports_and_minimum_library_size() -> None:
    assert isinstance(CARDS, list)
    assert len(CARDS) >= 40
    assert all(isinstance(card, dict) for card in CARDS)
    assert isinstance(CARDS_BY_ID, dict)
    assert len(CARDS_BY_ID) == len(CARDS)
    assert set(CARDS_BY_ID) == {card["id"] for card in CARDS}
    assert all(CARDS_BY_ID[card["id"]] is card for card in CARDS)


def test_topic_constant_covers_exactly_the_twelve_topics() -> None:
    assert len(TOPICS) == len(EXPECTED_TOPICS)
    assert set(TOPICS) == EXPECTED_TOPICS


def test_tool_allowlist_matches_registry() -> None:
    assert len(COMMUNITY_TOOLS) == len(COMMUNITY_TOOL_NAMES) == 77
    assert len(PLUS_TOOLS) == len(PLUS_TOOL_NAMES) == 75
    assert not (COMMUNITY_TOOLS & PLUS_TOOLS)
    assert all(re.fullmatch(r"[a-z][a-z0-9_]*", name) for name in ALLOWED_TOOLS)

    from civ_mcp.server import mcp
    names = [t.name for t in asyncio.run(mcp.list_tools())]
    assert len(names) == len(set(names))
    view_tools={'ai_play_mode','get_omniscient_map'}
    assert {n for n in names if not n.startswith('advisor_')} == ALLOWED_TOOLS | view_tools
    assert {n for n in mcp.extra if not n.startswith('advisor_')} == PLUS_TOOLS | view_tools


@pytest.mark.parametrize("card", CARDS, ids=[card["id"] for card in CARDS])
def test_card_contract_and_field_quality(card: dict[str, Any]) -> None:
    assert isinstance(card, dict)
    assert set(card) == REQUIRED_KEYS

    card_id = card["id"]
    assert isinstance(card_id, str)
    assert ID_RE.fullmatch(card_id), f"id is not a lowercase ASCII slug: {card_id!r}"
    assert len(card_id) <= 48

    title = card["title"]
    assert isinstance(title, str) and title == title.strip()
    assert 4 <= len(title) <= 40, f"{card_id} title length {len(title)}"
    assert CJK_RE.search(title), f"{card_id} title must be Chinese"

    topic = card["topic"]
    assert isinstance(topic, str) and topic in EXPECTED_TOPICS

    signals = card["signals"]
    assert isinstance(signals, list) and 1 <= len(signals) <= 5
    assert all(isinstance(signal, str) for signal in signals)
    assert all(signal == signal.strip() and 4 <= len(signal) <= 40 for signal in signals)
    assert len(set(signals)) == len(signals), f"{card_id} has duplicate signals"

    advice = card["advice"]
    assert isinstance(advice, str) and advice == advice.strip()
    assert len(advice) >= 60, f"{card_id} advice is too thin ({len(advice)} chars)"
    assert CJK_RE.search(advice)

    stop = card["stop"]
    assert isinstance(stop, str) and stop == stop.strip()
    assert len(stop) >= 15, f"{card_id} stop is too thin ({len(stop)} chars)"
    assert CJK_RE.search(stop)

    tools = card["tools"]
    assert isinstance(tools, list) and 1 <= len(tools) <= 8
    assert all(isinstance(tool, str) for tool in tools)
    assert len(set(tools)) == len(tools), f"{card_id} has duplicate tools"

    for field in ("title", "advice", "stop"):
        assert "\n" not in card[field] and "\r" not in card[field] and "\t" not in card[field]
    assert all("\n" not in signal and "\r" not in signal and "\t" not in signal for signal in signals)


def test_ids_are_unique_lowercase_ascii_slugs() -> None:
    ids = [card["id"] for card in CARDS]
    assert len(set(ids)) == len(ids)
    assert all(ID_RE.fullmatch(card_id) for card_id in ids)


def test_titles_and_advice_are_unique() -> None:
    titles = [card["title"] for card in CARDS]
    assert len(set(titles)) == len(titles), "duplicate card titles"
    advice = [card["advice"] for card in CARDS]
    assert len(set(advice)) == len(advice), "duplicate advice texts"
    stops = [card["stop"] for card in CARDS]
    assert len(set(stops)) == len(stops), "duplicate stop texts"


def test_every_topic_is_covered_with_multiple_cards() -> None:
    counts = Counter(card["topic"] for card in CARDS)
    assert set(counts) == EXPECTED_TOPICS
    for topic in sorted(EXPECTED_TOPICS):
        assert counts[topic] >= 3, f"topic {topic!r} has only {counts[topic]} card(s)"
    assert sum(counts.values()) == len(CARDS)


@pytest.mark.parametrize("card", CARDS, ids=[card["id"] for card in CARDS])
def test_tools_are_real_names_and_include_a_read_tool(card: dict[str, Any]) -> None:
    tools = card["tools"]
    for tool in tools:
        assert tool in ALLOWED_TOOLS, f"{card['id']} cites unknown tool {tool!r}"
        assert tool == tool.strip() and " " not in tool and not tool.startswith("mcp__")
    read_prefixes = ("get_", "inspect_", "list_", "preview_", "plan_", "play_action_catalog", "unit_order_catalog")
    assert any(tool.startswith(read_prefixes) for tool in tools), (
        f"{card['id']} lists no read-first tool; every card should be able to verify the state before acting"
    )


@pytest.mark.parametrize("card", CARDS, ids=[card["id"] for card in CARDS])
def test_card_text_contains_no_placeholders_private_paths_or_battle_reports(card: dict[str, Any]) -> None:
    text = _card_text(card)
    for token in FORBIDDEN_TOKENS:
        assert token not in text, f"{card['id']} must not contain {token!r}"
    assert "http://" not in text and "https://" not in text


@pytest.mark.parametrize("card", CARDS, ids=[card["id"] for card in CARDS])
def test_card_text_contains_no_hardcoded_digits_or_turn_timings(card: dict[str, Any]) -> None:
    text = _card_text(card)
    assert not DIGIT_RE.search(text), f"{card['id']} contains a hardcoded digit"
    assert not FIXED_TURN_RE.search(text), f"{card['id']} contains a hardcoded turn number"
    assert not THRESHOLD_RE.search(text), f"{card['id']} contains a hardcoded numeric threshold"
    assert "%" not in text and "％" not in text


def test_six_victory_types_each_have_a_dedicated_victory_card() -> None:
    victory_cards = [card for card in CARDS if card["topic"] == "victory"]
    assert len(victory_cards) >= 6
    for keyword in VICTORY_KEYWORDS:
        matches = [card["id"] for card in victory_cards if keyword in card["title"]]
        assert matches, f"no victory card titled for {keyword}"
    for card in victory_cards:
        assert "get_victory_progress" in card["tools"], f"{card['id']} should offer get_victory_progress"


def test_eight_official_modes_each_have_a_dedicated_mode_card() -> None:
    mode_cards = [card for card in CARDS if card["topic"] == "modes"]
    assert len(mode_cards) >= 8
    for keyword in MODE_KEYWORDS:
        matches = [card["id"] for card in mode_cards if keyword in card["title"]]
        assert len(matches) == 1, f"expected one mode card titled for {keyword}, got {matches}"
    assert any("get_enabled_game_modes" in card["tools"] for card in mode_cards)


def test_distinct_civilisation_differences_have_dedicated_heritage_cards() -> None:
    heritage_cards = [card for card in CARDS if card["topic"] == "heritage"]
    assert len(heritage_cards) >= 8
    for people in HERITAGE_PEOPLES:
        matches = [card["id"] for card in heritage_cards if card["title"].startswith(people + "：")]
        assert len(matches) == 1, f"expected one heritage card for {people}, got {matches}"
    for card in heritage_cards:
        assert "get_civ_heritage" in card["tools"], f"{card['id']} should read the live heritage panel first"

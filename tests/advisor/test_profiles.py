"""默认 GS 文明画像的契约、覆盖与文案测试。

花名册固定在测试内，不读取工程外文件；公开接口只依赖 profile。
"""

from __future__ import annotations

import re

import pytest

from civ_mcp.advisor.profiles import profile


ALLOWED_ROUTES = frozenset(
    {"science", "culture", "domination", "religion", "diplomacy", "score"}
)
RESULT_KEYS = ("matched", "routes", "opening", "pivot", "leader_note")
TEXT_FIELDS = ("opening", "pivot", "leader_note")

EXPECTED_ROSTER = {
    "CIVILIZATION_AMERICA": (
        "LEADER_ABRAHAM_LINCOLN",
        "LEADER_T_ROOSEVELT",
    ),
    "CIVILIZATION_ARABIA": ("LEADER_SALADIN", "LEADER_SALADIN_ALT"),
    "CIVILIZATION_AUSTRALIA": ("LEADER_JOHN_CURTIN",),
    "CIVILIZATION_AZTEC": ("LEADER_MONTEZUMA",),
    "CIVILIZATION_BABYLON_STK": ("LEADER_HAMMURABI",),
    "CIVILIZATION_BRAZIL": ("LEADER_PEDRO",),
    "CIVILIZATION_BYZANTIUM": ("LEADER_BASIL", "LEADER_THEODORA"),
    "CIVILIZATION_CANADA": ("LEADER_LAURIER",),
    "CIVILIZATION_CHINA": (
        "LEADER_KUBLAI_KHAN_CHINA",
        "LEADER_QIN",
        "LEADER_QIN_ALT",
        "LEADER_WU_ZETIAN",
        "LEADER_YONGLE",
    ),
    "CIVILIZATION_CREE": ("LEADER_POUNDMAKER",),
    "CIVILIZATION_EGYPT": (
        "LEADER_CLEOPATRA",
        "LEADER_CLEOPATRA_ALT",
        "LEADER_RAMSES",
    ),
    "CIVILIZATION_ENGLAND": (
        "LEADER_ELEANOR_ENGLAND",
        "LEADER_ELIZABETH",
        "LEADER_VICTORIA",
        "LEADER_VICTORIA_ALT",
    ),
    "CIVILIZATION_ETHIOPIA": ("LEADER_MENELIK",),
    "CIVILIZATION_FRANCE": (
        "LEADER_CATHERINE_DE_MEDICI",
        "LEADER_ELEANOR_FRANCE",
    ),
    "CIVILIZATION_GAUL": ("LEADER_AMBIORIX",),
    "CIVILIZATION_GEORGIA": ("LEADER_TAMAR",),
    "CIVILIZATION_GERMANY": ("LEADER_BARBAROSSA", "LEADER_LUDWIG"),
    "CIVILIZATION_GRAN_COLOMBIA": ("LEADER_SIMON_BOLIVAR",),
    "CIVILIZATION_GREECE": ("LEADER_GORGO", "LEADER_PERICLES"),
    "CIVILIZATION_HUNGARY": ("LEADER_MATTHIAS_CORVINUS",),
    "CIVILIZATION_INCA": ("LEADER_PACHACUTI",),
    "CIVILIZATION_INDIA": ("LEADER_CHANDRAGUPTA", "LEADER_GANDHI"),
    "CIVILIZATION_INDONESIA": ("LEADER_GITARJA",),
    "CIVILIZATION_JAPAN": ("LEADER_HOJO", "LEADER_TOKUGAWA"),
    "CIVILIZATION_KHMER": ("LEADER_JAYAVARMAN",),
    "CIVILIZATION_KONGO": ("LEADER_MVEMBA", "LEADER_NZINGA_MBANDE"),
    "CIVILIZATION_KOREA": ("LEADER_SEJONG", "LEADER_SEONDEOK"),
    "CIVILIZATION_MACEDON": ("LEADER_ALEXANDER",),
    "CIVILIZATION_MALI": ("LEADER_MANSA_MUSA", "LEADER_SUNDIATA_KEITA"),
    "CIVILIZATION_MAORI": ("LEADER_KUPE",),
    "CIVILIZATION_MAPUCHE": ("LEADER_LAUTARO",),
    "CIVILIZATION_MAYA": ("LEADER_LADY_SIX_SKY",),
    "CIVILIZATION_MONGOLIA": (
        "LEADER_GENGHIS_KHAN",
        "LEADER_KUBLAI_KHAN_MONGOLIA",
    ),
    "CIVILIZATION_NETHERLANDS": ("LEADER_WILHELMINA",),
    "CIVILIZATION_NORWAY": ("LEADER_HARALD_ALT", "LEADER_HARDRADA"),
    "CIVILIZATION_NUBIA": ("LEADER_AMANITORE",),
    "CIVILIZATION_OTTOMAN": ("LEADER_SULEIMAN", "LEADER_SULEIMAN_ALT"),
    "CIVILIZATION_PERSIA": ("LEADER_CYRUS", "LEADER_NADER_SHAH"),
    "CIVILIZATION_PHOENICIA": ("LEADER_DIDO",),
    "CIVILIZATION_POLAND": ("LEADER_JADWIGA",),
    "CIVILIZATION_PORTUGAL": ("LEADER_JOAO_III",),
    "CIVILIZATION_ROME": ("LEADER_JULIUS_CAESAR", "LEADER_TRAJAN"),
    "CIVILIZATION_RUSSIA": ("LEADER_PETER_GREAT",),
    "CIVILIZATION_SCOTLAND": ("LEADER_ROBERT_THE_BRUCE",),
    "CIVILIZATION_SCYTHIA": ("LEADER_TOMYRIS",),
    "CIVILIZATION_SPAIN": ("LEADER_PHILIP_II",),
    "CIVILIZATION_SUMERIA": ("LEADER_GILGAMESH",),
    "CIVILIZATION_SWEDEN": ("LEADER_KRISTINA",),
    "CIVILIZATION_VIETNAM": ("LEADER_LADY_TRIEU",),
    "CIVILIZATION_ZULU": ("LEADER_SHAKA",),
}

EXPECTED_PAIRS = [
    (civilization, leader)
    for civilization, leaders in EXPECTED_ROSTER.items()
    for leader in leaders
]

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
DIGIT_RE = re.compile(r"[0-9０-９]")
FIXED_TURN_RE = re.compile(
    r"第\s*[0-9０-９零一二两三四五六七八九十百千]+\s*(?:回合|轮)"
)
PRIVATE_PATH_RE = re.compile(
    r"[A-Za-z]:[\\/]|\\\\|(?:civ6-plus|src/|tests/|\.py\b|\.sql\b|\.lua\b)"
)


def _assert_shape(result: dict, *, matched: bool) -> None:
    assert tuple(result) == RESULT_KEYS
    assert result["matched"] is matched
    assert isinstance(result["routes"], list)
    assert all(isinstance(route, str) for route in result["routes"])
    assert len(set(result["routes"])) == len(result["routes"])
    for field in TEXT_FIELDS:
        text = result[field]
        assert isinstance(text, str)
        assert text and text == text.strip()


def test_default_gs_roster_is_fully_covered() -> None:
    assert len(EXPECTED_ROSTER) == 50
    assert len(EXPECTED_PAIRS) == 75
    assert len(set(EXPECTED_PAIRS)) == 75

    for civilization, leader in EXPECTED_PAIRS:
        result = profile(civilization, leader)
        _assert_shape(result, matched=True)
        routes = result["routes"]
        assert 1 <= len(routes) <= 2
        assert set(routes) <= ALLOWED_ROUTES


def test_same_civilization_leaders_have_distinct_advice() -> None:
    all_rows = {}
    for civilization, leader in EXPECTED_PAIRS:
        result = profile(civilization, leader)
        all_rows[(civilization, leader)] = result
        assert result["leader_note"]

    assert len({row["leader_note"] for row in all_rows.values()}) == 75
    assert len({row["opening"] for row in all_rows.values()}) == 75
    assert len({row["pivot"] for row in all_rows.values()}) == 75
    assert len(
        {tuple(row[field] for field in TEXT_FIELDS) for row in all_rows.values()}
    ) == 75

    for civilization, leaders in EXPECTED_ROSTER.items():
        if len(leaders) == 1:
            continue
        rows = [all_rows[(civilization, leader)] for leader in leaders]
        assert len({row["leader_note"] for row in rows}) == len(rows)
        assert len({tuple(row["routes"]) for row in rows}) > 1


def test_copy_is_chinese_numeric_free_and_has_no_private_paths() -> None:
    samples = [profile(civilization, leader) for civilization, leader in EXPECTED_PAIRS]
    samples.append(profile("CIVILIZATION_UNKNOWN", "LEADER_UNKNOWN"))
    for result in samples:
        for field in TEXT_FIELDS:
            text = result[field]
            assert CJK_RE.search(text), field
            assert not DIGIT_RE.search(text), (field, text)
            assert not FIXED_TURN_RE.search(text), (field, text)
            assert not PRIVATE_PATH_RE.search(text), (field, text)


@pytest.mark.parametrize(
    ("civilization", "leader"),
    [
        ("CIVILIZATION_ATLANTIS", "LEADER_UNKNOWN"),
        ("CIVILIZATION_AMERICA", "LEADER_UNKNOWN"),
        ("CIVILIZATION_UNKNOWN", "LEADER_ABRAHAM_LINCOLN"),
        ("CIVILIZATION_AMERICA", "LEADER_TRAJAN"),
        ("CIVILIZATION_CHINA", "LEADER_CLEOPATRA"),
        ("CIVILIZATION_ENGLAND", "LEADER_ELEANOR_FRANCE"),
        ("CIVILIZATION_AMERICA ", "LEADER_ABRAHAM_LINCOLN"),
        ("CIVILIZATION_AMERICA", "leader_abraham_lincoln"),
        ("CIVILIZATION_AMERICA", "林肯"),
        ("", ""),
        (None, None),
        ("CIVILIZATION_AMERICA", 1),
    ],
)
def test_unknown_and_mismatched_pairs_are_safe_generic(
    civilization: object, leader: object
) -> None:
    generic = profile("CIVILIZATION_ATLANTIS", "LEADER_NOBODY")
    result = profile(civilization, leader)  # type: ignore[arg-type]
    _assert_shape(result, matched=False)
    assert result == generic
    assert result["routes"] == []
    assert result is not generic


def test_valid_entries_and_fallbacks_return_fresh_objects() -> None:
    first = profile("CIVILIZATION_CHINA", "LEADER_YONGLE")
    second = profile("CIVILIZATION_CHINA", "LEADER_YONGLE")
    assert first == second
    assert first is not second
    assert first["routes"] is not second["routes"]

    first["routes"].append("culture")
    first["opening"] = "changed"
    assert first["routes"] == ["science", "score", "culture"]
    assert profile("CIVILIZATION_CHINA", "LEADER_YONGLE") == second

    generic = profile("CIVILIZATION_ATLANTIS", "LEADER_NOBODY")
    generic["routes"].append("science")
    assert profile("CIVILIZATION_ATLANTIS", "LEADER_NOBODY")["routes"] == []

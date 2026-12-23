"""局部战略计算器（civ6-plus advisor.scenarios）。

三个纯离线工具：``advisor_campaign`` / ``advisor_wonder`` / ``advisor_religion``。

设计契约
--------
* **纯 Python、无副作用**：不读取游戏、不联网、不写台账、不碰文件系统、不调用 api。
  ``dispatch(name, args, api)`` 保留 ``api`` 参数只为与 MCP 分派层对齐，永不使用它。
* **数字只来自调用者**：每个字段都要求调用者填入本局玩家可见的读数；缺失就是未知，
  绝不补默认值冒充已知；对手进度不知道就写不知道，绝不编造。
* **只做确定性算术**：回合数、伤害、损耗占比、剩余名额与回合差都是输入的四则运算与
  只做确定性算术与明示口径的分级，不做胜负预测、赔率或随机模拟。所有分级（损耗警戒线）都是明示口径的
  顾问经验阈值，不是游戏规则。
* **显式校验**：``TOOLS[*]["inputSchema"]`` 是 JSON Schema（object/array/string/
  integer/number/boolean/enum/minimum/maximum/exclusiveMinimum/minLength/maxLength/
  minItems/maxItems/required/additionalProperties），运行时由本模块同一套关键字校验；
  校验失败返回 ``{"ok": False, "error": {"code": "INVALID_ARGUMENTS", ...}}``。
* **中文交付**：返回值 ``summary`` 是可直接读的中文结论，``result`` 是结构化明细。

数据来源（说明用，不在本模块内调用）
------------------------------------
``get_units`` / ``get_movable_units`` / ``get_unit_targets`` / ``get_siege_panel`` /
``get_unit_reach`` / ``get_pathing_estimate`` / ``inspect_city`` / ``get_cities`` /
``get_city_production`` / ``get_wonder_advisor`` / ``get_tech_civics`` /
``get_empire_resources`` / ``get_levy_options`` / ``get_city_states`` /
``get_game_overview`` / ``get_diplomacy`` / ``get_policies`` /
``get_great_people`` / ``get_religion_beliefs`` / ``get_pantheon_beliefs`` /
``get_religion_spread`` / ``get_civ_heritage`` / ``get_dramatic_ages_status`` /
``get_victory_progress`` / ``recruit_great_person`` / ``patronize_great_person`` /
``found_religion`` / ``choose_pantheon`` 等已有 MCP 工具或游戏内面板。
"""

from __future__ import annotations

import math
from typing import Any, Callable

ADVISOR_VERSION = "1.0"

# 顾问经验常量（不是游戏规则；在输出中会连同口径一起说明）
_CAMPAIGN_HORIZON = 999
_DEFAULT_MAX_ATTRITION_PCT = 60.0
_MAX_CANDIDATES = 8
_MAX_UNITS = 40
_MAX_RIVALS = 12


# ══════════════════════════════════════════════════════════════════════════
# 通用格式化
# ══════════════════════════════════════════════════════════════════════════
def _round(x: float | int | None, nd: int = 2) -> int | float | None:
    """四舍五入到 nd 位；整数值返回 int，避免 JSON 里无意义的 .0。"""
    if x is None:
        return None
    v = round(float(x), nd)
    if abs(v) < 1e-12:
        v = 0.0
    if abs(v - round(v)) < 1e-9:
        return int(round(v))
    return v


def _fmt(x: float | int | None, nd: int = 2) -> str:
    """人类友好的数字文本；None 显示为“未知”，绝不把未知显示成 0。"""
    if x is None:
        return "未知"
    if isinstance(x, bool):
        return "是" if x else "否"
    v = round(float(x), nd)
    if abs(v) < 1e-12:
        v = 0.0
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.{nd}f}".rstrip("0").rstrip(".")


def _ceil_turn(x: float) -> int:
    """把“还需要多少回合”向上取整；0 或负数记为 0，并容忍浮点误差。"""
    if x <= 0:
        return 0
    return int(math.ceil(float(x) - 1e-9))


def _eff_turn(arrival_turn: float) -> int:
    """到达回合：向上取整；0 表示本回合即可输出，1 表示下一回合。"""
    return _ceil_turn(float(arrival_turn))


# ══════════════════════════════════════════════════════════════════════════
# 极简 JSON Schema 校验器（只实现本模块 inputSchema 用到的关键字）
# ══════════════════════════════════════════════════════════════════════════
def _type_ok(expected: str, value: Any) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        if isinstance(value, bool):
            return False
        if isinstance(value, int):
            return True
        return isinstance(value, float) and math.isfinite(value) and float(value).is_integer()
    if expected == "number":
        if isinstance(value, bool):
            return False
        return isinstance(value, (int, float)) and math.isfinite(float(value))
    return False


def _validate(schema: dict, value: Any, path: str, errors: list[dict]) -> None:
    def add(msg: str) -> None:
        errors.append({"path": path or "$", "message": msg})

    expected = schema.get("type")
    if expected is not None and not _type_ok(expected, value):
        add(f"类型应为 {expected}，实际为 {type(value).__name__}")
        return

    if "enum" in schema and value not in schema["enum"]:
        add("取值必须是以下之一：" + " / ".join(str(v) for v in schema["enum"]))
        return

    if expected == "object":
        props: dict = schema.get("properties", {})
        for req in schema.get("required", []):
            if req not in value:
                errors.append({"path": f"{path}.{req}" if path else req, "message": "缺少必填字段"})
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errors.append(
                        {
                            "path": f"{path}.{key}" if path else str(key),
                            "message": "未知字段（允许的字段：" + "、".join(props.keys()) + "）",
                        }
                    )
        for key, sub in value.items():
            if key in props:
                _validate(props[key], sub, f"{path}.{key}" if path else key, errors)
        return

    if expected == "array":
        if len(value) < schema.get("minItems", 0):
            add(f"至少需要 {schema['minItems']} 项，实际 {len(value)} 项")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            add(f"最多允许 {schema['maxItems']} 项，实际 {len(value)} 项")
        items = schema.get("items")
        if items is not None:
            for i, item in enumerate(value):
                _validate(items, item, f"{path}[{i}]", errors)
        return

    if expected == "string":
        if "minLength" in schema and len(value) < schema["minLength"]:
            add(f"字符串长度至少为 {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            add(f"字符串长度最多为 {schema['maxLength']}")
        return

    if expected in ("number", "integer"):
        f = float(value)
        if "minimum" in schema and f < schema["minimum"] - 1e-12:
            add(f"不能小于 {schema['minimum']}（实际 {_fmt(f)}）")
        if "maximum" in schema and f > schema["maximum"] + 1e-12:
            add(f"不能大于 {schema['maximum']}（实际 {_fmt(f)}）")
        if "exclusiveMinimum" in schema and f <= schema["exclusiveMinimum"]:
            add(f"必须大于 {schema['exclusiveMinimum']}（实际 {_fmt(f)}）")
        if "exclusiveMaximum" in schema and f >= schema["exclusiveMaximum"]:
            add(f"必须小于 {schema['exclusiveMaximum']}（实际 {_fmt(f)}）")
        return


# ══════════════════════════════════════════════════════════════════════════
# 一、局部战役顾问 advisor_campaign
# ══════════════════════════════════════════════════════════════════════════
def _unit_item_schema(role: str) -> dict:
    return {
        "type": "object",
        "description": f"{role}的一项可见读数；省略可选字段表示该项未知。",
        "additionalProperties": False,
        "required": ["name", "power", "arrival_turn", "wall_damage_per_turn", "city_damage_per_turn"],
        "properties": {
            "name": {
                "type": "string",
                "minLength": 1,
                "maxLength": 80,
                "description": f"{role}名称；同名单位请自行加编号区分。",
            },
            "power": {
                "type": "number",
                "minimum": 0,
                "description": f"{role}面板战斗力读数（来自 get_units）。",
            },
            "hp": {
                "type": "number",
                "minimum": 0,
                "maximum": 100,
                "description": f"{role}当前生命（0–100，100=满血；来自 get_units）。省略=未知；缺失时无法计算损耗占比。",
            },
            "arrival_turn": {
                "type": "number",
                "minimum": 0,
                "maximum": 999,
                "description": "从现在起还需几回合才能对目标输出：0=本回合即可攻击；1=下一回合；小数向上取整（来自 get_unit_reach / get_pathing_estimate 的移动力估算）。",
            },
            "can_capture": {"type":"boolean", "description":"该单位到场后能否以占城攻击进入目标格；弓手、攻城炮等单纯远程填 false。省略则占城能力未知。"},
            "wall_damage_per_turn": {
                "type": "number",
                "minimum": 0,
                "description": "对城墙的每回合伤害：取 get_unit_targets / get_siege_panel 或游戏内战斗预览的当前实际扣减；打不到城墙或无伤害填 0。",
            },
            "city_damage_per_turn": {
                "type": "number",
                "minimum": 0,
                "description": "对城市内血的每回合伤害：同一预览读数；城墙未破且该单位打不到内血时填 0；带攻城塔/攻城槌可同时伤墙与内血时两列都填。",
            },
        },
    }


CAMPAIGN_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["attacker", "defender"],
    "properties": {
        "strategy": {
            "type":"object", "additionalProperties":False,
            "description":"是否值得为此攻城的独立检查。只有已知的有利战略条件及战术读数同时成立，才考虑有限攻势。缺项不默认为有利。",
            "properties":{
                "objective":{"type":"string","maxLength":160,"minLength":1,"description":"可验证的目标，如阻断对手发射或夺取原始首都。"},
                "at_war":{"type":"boolean","description":"和目标当前是否交战。"},
                "diplomacy_allows":{"type":"boolean","description":"是否已查明条约、同盟、参战方与外交代价并能接受。"},
                "home_defended":{"type":"boolean","description":"抽调这些部队后本土能否守住。"},
                "supply_secure":{"type":"boolean","description":"增援、退路、战略资源和军费储备是否充足。"},
                "occupation_viable":{"type":"boolean","description":"是否能稳定忠诚或有适合目标的解放等战后安排。"},
                "beats_peaceful_alternative":{"type":"boolean","description":"同样时间和产能用于扩张、科研等时，战争是否更有利。"},
                "rival_eta":{"type":"integer","minimum":0,"description":"已知对手距胜利的回合数；不知道则省略。"},
            },
        },
        "current_turn": {
            "type": "integer",
            "minimum": 0,
            "description": "当前回合号（来自 get_game_overview / get_turn_brief）；只用于把相对回合换算成绝对回合标签，不参与计算。省略则全部用 T+n 相对表示。",
        },
        "attacker": {
            "type": "object",
            "description": "攻方：我方参战单位清单（来自 get_units / get_movable_units）。",
            "additionalProperties": False,
            "required": ["units"],
            "properties": {
                "label": {"type": "string", "minLength": 1, "maxLength": 60, "description": "攻方名称（可选，默认“我方”）。"},
                "units": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": _MAX_UNITS,
                    "description": "参战的我方单位清单（来自 get_units / get_movable_units）。每一项的数字都必须是本局玩家可见读数，不得填猜测值。",
                    "items": _unit_item_schema("我方单位"),
                },
            },
        },
        "defender": {
            "type": "object",
            "description": "守方：目标城市的攻防、恢复、忠诚与已知援军读数（来自 inspect_city / get_cities / get_siege_panel）。",
            "additionalProperties": False,
            "required": ["city_hp", "walls_hp", "garrison_power"],
            "properties": {
                "city_name": {"type": "string", "minLength": 1, "maxLength": 80, "description": "目标城市名（可选，来自 get_cities / inspect_city）。"},
                "city_hp": {"type": "number", "minimum": 0, "description": "城市内血当前值（来自 inspect_city / get_cities / get_siege_panel）。"},
                "city_max_hp": {"type": "number", "minimum": 0, "description": "城市内血上限（来自 inspect_city）；只用于限制恢复量。省略=未知，恢复不超过当前值。"},
                "walls_hp": {"type": "number", "minimum": 0, "description": "城墙当前生命（来自 inspect_city / get_siege_panel）；无城墙或已破墙填 0。"},
                "walls_max_hp": {"type": "number", "minimum": 0, "description": "城墙生命上限（可选，来自 inspect_city / get_siege_panel）；省略=未知。"},
                "garrison_power": {"type": "number", "minimum": 0, "description": "城内守军与城防的可见战力合计（来自 get_siege_panel / 可见敌方单位面板）；没有守军填 0；无法确认时不要用 0 冒充。"},
                "city_ranged_attack_per_turn": {"type": "number", "minimum": 0, "description": "守方城市/驻军每回合对我方攻城部队造成的反击伤害合计（来自 get_siege_panel 或战斗预览的可见估计）。省略=未知，无法计算损耗。"},
                "city_regen_per_turn": {"type": "number", "minimum": 0, "description": "城市生命每回合恢复量（前后两次 get_siege_panel 同城读数；区别是否已形成围城）。省略按 0 建模并标注偏乐观。"},
                "wall_regen_per_turn": {"type": "number", "minimum": 0, "description": "城墙每回合恢复量；省略=未知（按 0 计并标注）。"},
                "loyalty_now": {"type": "number", "minimum": 0, "maximum": 100, "description": "城市当前忠诚度（0–100，来自 get_cities / inspect_city）。"},
                "loyalty_change_per_turn": {"type": "number", "description": "当前可见的每回合忠诚变化（负数=下降；来自 get_cities 的忠诚提示 / get_dramatic_ages_status）。"},
                "reinforcements": {
                    "type": "array",
                    "maxItems": 20,
                    "description": "已知会来援的敌方部队（仅计入战力对照，不改变伤害时间表；来自可见单位 / 外交情报）。",
                    "items": {
                        "type": "object",
                        "description": "一支已知会来援的敌方部队（仅用于战力对照）。",
                        "additionalProperties": False,
                        "required": ["name", "power", "arrival_turn"],
                        "properties": {
                            "name": {"type": "string", "minLength": 1, "maxLength": 80, "description": "援军名称/来源。"},
                            "power": {"type": "number", "minimum": 0, "description": "该援军的可见战力读数。"},
                            "arrival_turn": {"type": "number", "minimum": 0, "maximum": 999, "description": "预计到达的相对回合（0=本回合，小数向上取整）。"},
                        },
                    },
                },
            },
        },
        "levy": {
            "type": "object",
            "additionalProperties": False,
            "required": ["available"],
            "description": "城邦征兵数据（来自 get_levy_options / get_city_states）。省略=不评估征兵。",
            "properties": {
                "available": {"type": "boolean", "description": "当前是否可征召该城邦军队（get_levy_options 的 can_levy / 实际结果）。"},
                "already_active": {"type": "boolean", "description": "该城邦征兵是否已在生效（get_levy_options 的 already_active）。默认 false。"},
                "at_war_with_city_state": {"type": "boolean", "description": "当前是否与该城邦交战（get_levy_options / get_diplomacy）；交战则不可征召。省略=未知。"},
                "expires_in_turns": {"type": "number", "minimum": 0, "maximum": 999, "description": "已生效时，征召剩余可用回合数（含当前回合；get_levy_options / 城邦面板）。"},
                "duration_turns": {"type": "number", "minimum": 0, "maximum": 999, "description": "尚未生效时，征召将持续多少回合（get_levy_options 的期限）。"},
                "cost_gold": {"type": "number", "minimum": 0, "description": "本次征召报价金币（get_levy_options，必须用当回合读数）。"},
                "gold_now": {"type": "number", "minimum": 0, "description": "我方当前金币（get_game_overview / 财政面板）。"},
                "units": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 30,
                    "description": "征召所得部队明细（来自 get_levy_options 的部队列表 + 面板读数）。",
                    "items": _unit_item_schema("征召单位"),
                },
            },
        },
        "constraints": {
            "type": "object",
            "description": "战役约束（可选）：破城期限与损耗警戒线；警戒线是顾问经验阈值，不是游戏规则。",
            "additionalProperties": False,
            "properties": {
                "deadline_turns": {"type": "number", "minimum": 0, "maximum": 999, "description": "希望在此相对回合数内破城（T+0 为当前回合）；超过即视为超限。省略=不设期限。"},
                "max_attrition_pct": {"type": "number", "minimum": 0, "maximum": 100, "description": "损耗警戒线：预计累计承伤占参战生命池的百分比上限。顾问经验阈值，非游戏规则；默认 60。"},
            },
        },
    },
}


def _semantic_campaign(args: dict) -> list[dict]:
    errs: list[dict] = []
    d = args["defender"]
    if "city_max_hp" in d and d["city_max_hp"] < d["city_hp"]:
        errs.append({"path": "defender.city_max_hp", "message": "city_max_hp 不能小于 city_hp（上限低于当前值）"})
    if "walls_max_hp" in d and d["walls_max_hp"] < d["walls_hp"]:
        errs.append({"path": "defender.walls_max_hp", "message": "walls_max_hp 不能小于 walls_hp（上限低于当前值）"})
    return errs


def _norm_units(raw_units: list[dict]) -> list[dict]:
    out = []
    for u in raw_units:
        out.append(
            {
                "name": u["name"],
                "power": float(u["power"]),
                "hp": None if "hp" not in u else float(u["hp"]),
                "arrival_turn": float(u["arrival_turn"]),
                "eff_turn": _eff_turn(u["arrival_turn"]),
                "can_capture": u.get("can_capture"),
                "wall": float(u["wall_damage_per_turn"]),
                "city": float(u["city_damage_per_turn"]),
            }
        )
    return out


def _simulate_campaign(units: list[dict], defender: dict) -> dict:
    """离散回合模拟（T+0 = 当前回合）。

    口径（全部在输出的 assumptions 里重复）：
    * 每回合：城墙>0 时扣 wall 伤害；城市生命每回合扣 city 伤害（两列独立）。
    * 城市生命 ≤ 0 的当回合即破城；否则回合末按 city_regen / wall_regen 恢复。
    * 恢复不超过上限；未提供上限时以初始值为上限。城墙归零后不再恢复。
    """
    city_hp0 = float(defender["city_hp"])
    walls_hp0 = float(defender["walls_hp"])
    city_regen = float(defender.get("city_regen_per_turn", 0.0) or 0.0)
    wall_regen = float(defender.get("wall_regen_per_turn", 0.0) or 0.0)
    city_cap = float(defender["city_max_hp"]) if "city_max_hp" in defender else max(city_hp0, 0.0)
    walls_cap = float(defender["walls_max_hp"]) if "walls_max_hp" in defender else max(walls_hp0, 0.0)

    city_hp = city_hp0
    walls_hp = walls_hp0
    capture_turn: int | None = None
    wall_break_turn: int | None = 0 if walls_hp0 <= 0 else None
    first_contact_turn: int | None = min((u["eff_turn"] for u in units), default=None)
    first_turn_state: dict | None = None

    if city_hp <= 0:
        capture_turn = 0
        first_turn_state = {"walls_hp": _round(walls_hp), "city_hp": _round(city_hp)}
    else:
        for t in range(0, _CAMPAIGN_HORIZON + 1):
            active = [u for u in units if u["eff_turn"] <= t]
            w = sum(u["wall"] for u in active)
            c = sum(u["city"] for u in active)
            if walls_hp > 0:
                walls_hp = max(0.0, walls_hp - w)
                if walls_hp <= 1e-9:
                    walls_hp = 0.0
                    if wall_break_turn is None:
                        wall_break_turn = t
                elif wall_regen > 0:
                    walls_hp = min(walls_cap, walls_hp + wall_regen)
            city_hp -= c
            if city_hp <= 1e-9:
                city_hp = 0.0
                capture_turn = t
                if t == 0:
                    first_turn_state = {"walls_hp": _round(walls_hp), "city_hp": _round(city_hp)}
                break
            if city_regen > 0:
                city_hp = min(city_cap, city_hp + city_regen)
            if t == 0:
                first_turn_state = {"walls_hp": _round(walls_hp), "city_hp": _round(city_hp)}

    wall_damage_at_breach = None
    if wall_break_turn is not None:
        wall_damage_at_breach = sum(u["wall"] for u in units if u["eff_turn"] <= wall_break_turn)
    elif capture_turn is not None:
        # 破城时城墙尚未归零：对墙伤害按破城当回合在场单位统计，并保留剩余城墙量
        wall_damage_at_breach = sum(u["wall"] for u in units if u["eff_turn"] <= capture_turn)
    city_damage_at_capture = None
    if capture_turn is not None:
        city_damage_at_capture = sum(u["city"] for u in units if u["eff_turn"] <= capture_turn)

    return {
        "capture_turn": capture_turn,
        "wall_break_turn": wall_break_turn,
        "walls_hp_at_capture": _round(walls_hp) if capture_turn is not None else None,
        "first_contact_turn": first_contact_turn,
        "first_turn_state": first_turn_state,
        "wall_damage_per_turn_at_breach": _round(wall_damage_at_breach),
        "wall_regen_per_turn": _round(wall_regen) if wall_regen > 0 else None,
        "wall_net_damage_per_turn_at_breach": _round(wall_damage_at_breach - wall_regen) if wall_damage_at_breach is not None else None,
        "city_damage_per_turn_at_capture": _round(city_damage_at_capture),
        "city_regen_per_turn": _round(city_regen) if city_regen > 0 else None,
        "net_city_damage_per_turn_at_capture": _round(city_damage_at_capture - city_regen) if city_damage_at_capture is not None else None,
    }


def _campaign_attrition(units: list[dict], sim: dict, defender: dict, threshold: float) -> dict:
    d = defender.get("city_ranged_attack_per_turn")
    base: dict[str, Any] = {
        "threshold_pct": _round(threshold),
        "per_turn_counter_damage": _round(float(d)) if d is not None else None,
        "exposed_turns": None,
        "damage_taken": None,
        "hp_pool": None,
        "pct": None,
    }
    if d is None:
        return {**base, "available": False, "level": "未知", "reason": "未提供守方每回合反击伤害 city_ranged_attack_per_turn"}
    ct = sim.get("capture_turn")
    if ct is None:
        return {**base, "available": False, "level": "未知", "reason": "按当前读数在模型上限内无法破城，未计算损耗"}
    participants = [u for u in units if u["eff_turn"] <= ct]
    missing = [u["name"] for u in participants if u["hp"] is None]
    if missing:
        return {**base, "available": False, "level": "未知", "reason": "参战单位缺少 hp：" + "、".join(missing)}
    pool = sum(u["hp"] for u in participants)
    if pool <= 0:
        return {**base, "available": False, "level": "未知", "reason": "参战单位生命池为 0", "hp_pool": 0}
    first = sim["first_contact_turn"]
    if first is None:
        return {**base, "available": False, "level": "未知", "reason": "没有在破城前可接敌的单位"}
    turns = ct - first + 1
    damage = float(d) * turns
    pct = damage / pool * 100.0
    if pct >= 100.0 - 1e-9:
        level = "将耗尽"
    elif pct > threshold + 1e-9:
        level = "超警戒线"
    else:
        level = "可控"
    return {
        **base,
        "available": True,
        "level": level,
        "reason": None,
        "exposed_turns": turns,
        "damage_taken": _round(damage),
        "hp_pool": _round(pool),
        "pct": _round(pct),
    }


def _campaign_plan_core(
    plan_id: str,
    name: str,
    roster: list[dict],
    defender: dict,
    threshold: float,
    *,
    uses_levy: bool = False,
    empty_reason: str | None = None,
) -> dict:
    """计算一个方案的核心指标；blockers / pending 之后由调用方补充并调用 _finalize_plan。"""
    plan: dict[str, Any] = {
        "id": plan_id,
        "name": name,
        "uses_levy": uses_levy,
        "unit_count": len(roster),
        "units": [{"name": u["name"], "effective_turn": u["eff_turn"], "arrival_turn": _round(u["arrival_turn"]), "power": _round(u["power"]), "hp": _round(u["hp"])} for u in roster],
        "blockers": [],
        "pending": [],
        "notes": [],
        "over_deadline": None,
    }
    if not roster:
        plan.update(
            {
                "first_contact_turn": None,
                "wall_break_turn": None,
                "walls_hp_at_capture": None,
                "capture_turn": None,
                "first_turn_state": None,
                "wall_damage_per_turn_at_breach": None,
                "wall_net_damage_per_turn_at_breach": None,
                "city_damage_per_turn_at_capture": None,
                "net_city_damage_per_turn_at_capture": None,
                "wall_regen_per_turn": None,
                "city_regen_per_turn": None,
                "attrition": {"available": False, "level": "未知", "pct": None, "reason": "没有可输出的单位", "threshold_pct": _round(threshold)},
                "status": "不可行",
            }
        )
        plan["blockers"].append(empty_reason or "没有可用的攻击单位")
        return plan

    sim = _simulate_campaign(roster, defender)
    attr = _campaign_attrition(roster, sim, defender, threshold)
    # 先把破城/破墙回合之外的模拟字段展开，再单独覆盖这两个可能为 None 的回合字段
    plan.update({k: v for k, v in sim.items() if k not in ("capture_turn", "wall_break_turn")})
    plan["capture_turn"] = sim["capture_turn"]
    plan["wall_break_turn"] = sim["wall_break_turn"]
    plan["attrition"] = attr
    finishers = [u for u in roster if u['can_capture'] is True and u['hp'] != 0]
    plan['finisher_eta'] = min((u['eff_turn'] for u in finishers),default=None)
    if sim['capture_turn'] is not None:
        if not finishers:
            if any(u['can_capture'] is None for u in roster):
                plan['pending'].append('缺少已确认的占城单位；核对 can_capture、攻击方式和进城路线')
            else:
                plan['blockers'].append('没有可占城单位；远程压低城血不等于占领')
        elif plan['finisher_eta'] > sim['capture_turn']:
            plan['pending'].append('预计内血耗尽时占城单位未到；需重估后续回血和援军')

    if sim["capture_turn"] is None:
        plan["blockers"].append(f"按当前每回合伤害与守方恢复量，在 {_CAMPAIGN_HORIZON} 回合模型上限内无法破城")
    if attr["level"] == "将耗尽":
        plan["blockers"].append(f"按线性口径预计承伤 {_fmt(attr['pct'])}%，达到/超过生命池 100%，计划不可持续")

    deadline = (defender.get("_deadline_turns"))  # 由调用方注入到副本；见 _run_campaign
    if deadline is not None and sim["capture_turn"] is not None:
        plan["over_deadline"] = sim["capture_turn"] > float(deadline) + 1e-9
    return plan


def _finalize_plan(plan: dict) -> dict:
    if plan["blockers"]:
        plan["status"] = "不可行"
    elif plan["pending"]:
        plan["status"] = "待核实"
    elif plan["over_deadline"]:
        plan["status"] = "超限"
    elif plan.get("attrition", {}).get("level") == "超警戒线":
        plan["status"] = "代价偏高"
    else:
        plan["status"] = "可行"
    return plan


def _campaign_power_timeline(main_units: list[dict], defender: dict, key_turns: list[int | None], current_turn: int | None) -> tuple[list[dict], list[dict]]:
    reinf = [
        {"name": r["name"], "power": float(r["power"]), "arrival_turn": float(r["arrival_turn"]), "eff_turn": _eff_turn(r["arrival_turn"])}
        for r in (defender.get("reinforcements") or [])
    ]
    turns: set[int] = {0}
    turns.update(u["eff_turn"] for u in main_units)
    turns.update(r["eff_turn"] for r in reinf)
    for t in key_turns:
        if t is not None:
            turns.add(int(t))
    timeline = []
    for t in sorted(turns):
        ap = sum(u["power"] for u in main_units if u["eff_turn"] <= t)
        dp = float(defender["garrison_power"]) + sum(r["power"] for r in reinf if r["eff_turn"] <= t)
        ratio = (ap / dp) if dp > 0 else None
        timeline.append(
            {
                "turn": t,
                "turn_abs": (current_turn + t) if current_turn is not None else None,
                "attacker_power": _round(ap),
                "defender_power": _round(dp),
                "ratio": _round(ratio, 2) if ratio is not None else None,
            }
        )
    return timeline, reinf


def _loyalty_assess(defender: dict) -> dict:
    now = defender.get("loyalty_now")
    rate = defender.get("loyalty_change_per_turn")
    if now is None and rate is None:
        return {"provided": False, "note": "未提供忠诚度数据（loyalty_now / loyalty_change_per_turn），未评估忠诚走向。"}
    if now is None or rate is None:
        return {"provided": True, "loyalty_now": now, "change_per_turn": rate, "turns_to_zero": None, "trend": "unknown", "text": "数据不全：需同时提供 loyalty_now 与 loyalty_change_per_turn 才能外推。"}
    now_f = float(now)
    rate_f = float(rate)
    out: dict[str, Any] = {"provided": True, "loyalty_now": _round(now_f), "change_per_turn": _round(rate_f), "turns_to_zero": None, "trend": "flat", "text": ""}
    if rate_f < 0:
        out["trend"] = "falling"
        out["turns_to_zero"] = _round(now_f / (-rate_f), 2)
        out["text"] = f"按当前每回合 {_fmt(rate_f)} 的线性外推，忠诚约 {_fmt(now_f / (-rate_f))} 回合后归零；城市可能先转为自由城市（不等于我方占领，只是施压参考）。变化率随时可能改变，必须复查。"
    elif rate_f > 0:
        out["trend"] = "rising"
        out["text"] = f"忠诚每回合 +{_fmt(rate_f)}（回升）：不会因忠诚归零而脱离守方，不构成助力。"
    else:
        out["text"] = "忠诚每回合变化为 0：维持现状。"
    return out


def _strategy_check(args, result):
    context=args.get('strategy',{})
    checks={'diplomacy_allows':'条约与参战风险','home_defended':'本土防御',
            'supply_secure':'补给、军费和撤退路线','occupation_viable':'战后安排与忠诚',
            'beats_peaceful_alternative':'相对和平建设的收益'}
    failed=[label for field,label in checks.items() if context.get(field) is False]
    missing=[label for field,label in checks.items() if field not in context]
    if not context.get('objective','').strip():missing.append('具体目标')
    if 'at_war' not in context:missing.append('当前战争状态')
    rec=result['recommendation']
    best=next((p for p in result['plans'] if p['id']==rec['choice']),None)
    if best is None:
        failed.append('缺少满足期限、伤亡和占城条件的战术方案')
    else:
        if best['attrition'].get('pct') is None:missing.append('损耗与反击')
        if 'city_regen_per_turn' not in args['defender']:missing.append('城市回补')
        if 'rival_eta' in context and best['capture_turn']>=context['rival_eta']:
            failed.append('赶不上对手胜利窗口或无时间余量')
    if failed:
        verdict='保留防线，比较撤军与议和' if context.get('at_war') else '暂不宣战，优先和平发展或补防'
    elif missing:
        verdict='先侦察和补证据，不把战术可行当作开战理由'
    else:
        verdict='可考虑继续有限攻势' if context['at_war'] else '可考虑有限战争，先核对宣战与首击时机'
    return {'verdict':verdict,'blocked_by':failed,'verify':missing,'objective':context.get('objective'),
            'next':['get_diplomacy','advisor_front','get_siege_panel','advisor_victory']}


def _run_campaign(args: dict) -> dict:
    attacker = args["attacker"]
    defender = dict(args["defender"])
    main_units = _norm_units(attacker["units"])
    label = attacker.get("label", "我方")
    city_name = defender.get("city_name", "目标城市")
    current_turn = args.get("current_turn")
    cons = args.get("constraints") or {}
    threshold = float(cons.get("max_attrition_pct", _DEFAULT_MAX_ATTRITION_PCT))
    deadline = cons.get("deadline_turns")
    defender_for_sim = dict(defender)
    defender_for_sim["_deadline_turns"] = deadline

    # ── 方案 1：立即攻城（仅 arrival_turn 已为 0 的单位）──────────────
    now_units = [u for u in main_units if u["eff_turn"] == 0]
    immediate = _finalize_plan(
        _campaign_plan_core(
            "immediate",
            "立即攻城（仅 arrival_turn=0 的在位部队）",
            now_units,
            defender_for_sim,
            threshold,
            empty_reason="当前没有 arrival_turn=0 的在位部队（可看“集结攻城”方案）",
        )
    )
    immediate["over_deadline"] = immediate["over_deadline"] if now_units else None

    # ── 方案 2：集结攻城（全部已列单位）──────────────────────────────
    assemble = _finalize_plan(
        _campaign_plan_core("assemble", "集结攻城（等待全部已列我方单位到位）", main_units, defender_for_sim, threshold)
    )

    # ── 方案 3：征兵后攻城（若提供 levy 且可征召）──────────────────────
    levy_args = args.get("levy")
    levy_info: dict[str, Any] = {"provided": levy_args is not None}
    levy_plan: dict | None = None
    if levy_args is None:
        levy_info.update({"verdict": "未提供征兵数据，未评估征兵方案。", "feasible": None})
    else:
        available = bool(levy_args["available"])
        already = bool(levy_args.get("already_active", False))
        at_war = levy_args.get("at_war_with_city_state")
        cost = levy_args.get("cost_gold")
        gold = levy_args.get("gold_now")
        levy_info.update(
            {
                "available": available,
                "already_active": already,
                "at_war_with_city_state": at_war,
                "cost_gold": _round(cost),
                "gold_now": _round(gold),
                "cost_now": None,
                "gold_after": None,
                "gold_ok": None,
                "duration_remaining_turns": None,
                "units_added": None,
                "adds_power": None,
                "adds_wall_damage_per_turn": None,
                "adds_city_damage_per_turn": None,
                "capture_turn_without_levy": assemble["capture_turn"],
                "capture_turn_with_levy": None,
                "turns_saved": None,
                "covers_capture": None,
                "turns_needed_including_current": None,
                "blockers": [],
                "pending": [],
                "verdict": "",
            }
        )
        if not available or at_war is True:
            reasons = []
            if not available:
                reasons.append("get_levy_options 标记当前不可征召（available=false）")
            if at_war is True:
                reasons.append("当前与该城邦交战（at_war_with_city_state=true），不能征召")
            levy_info["feasible"] = False
            levy_info["blockers"] = reasons
            levy_info["verdict"] = "不可征召：" + "；".join(reasons)
        else:
            levy_info["feasible"] = True
            levy_blockers: list[str] = []
            levy_pending: list[str] = []
            if already:
                levy_info["cost_now"] = 0
                levy_info["gold_after"] = _round(gold) if gold is not None else None
                levy_info["gold_ok"] = True
                if "expires_in_turns" in levy_args:
                    remaining = float(levy_args["expires_in_turns"])
                else:
                    remaining = None
                levy_info["cost_note"] = "征兵已生效：此前已付费用不再计入本次成本；用 expires_in_turns（剩余可用回合）判断还能不能覆盖破城。"
            else:
                levy_info["cost_now"] = _round(cost)
                if cost is not None and gold is not None:
                    ok = float(gold) + 1e-9 >= float(cost)
                    levy_info["gold_ok"] = ok
                    levy_info["gold_after"] = _round(float(gold) - float(cost))
                    if not ok:
                        levy_blockers.append(f"金币不足：本次征召报价 {_fmt(cost)} 金，现有 {_fmt(gold)} 金（差 {_fmt(float(cost) - float(gold))}）")
                else:
                    levy_pending.append("金币或征召报价未知（gold_now / cost_gold），无法确认是否负担得起")
                if "duration_turns" in levy_args:
                    remaining = float(levy_args["duration_turns"])
                else:
                    remaining = None
            levy_info["duration_remaining_turns"] = _round(remaining)

            levy_units: list[dict] | None = None
            if levy_args.get("units"):
                levy_units = _norm_units(levy_args["units"])
                levy_info["units_added"] = [u["name"] for u in levy_units]
                levy_info["adds_power"] = _round(sum(u["power"] for u in levy_units))
                levy_info["adds_wall_damage_per_turn"] = _round(sum(u["wall"] for u in levy_units))
                levy_info["adds_city_damage_per_turn"] = _round(sum(u["city"] for u in levy_units))
                levy_info["levy_unit_arrivals"] = {u["name"]: u["eff_turn"] for u in levy_units}

            if levy_units is None:
                levy_pending.append("未提供征召部队明细（levy.units），无法计算征召带来的战力/伤害与破城回合")
                lp = _campaign_plan_core("levy", "征兵后攻城（我方全部单位 + 城邦征召部队）", [], defender_for_sim, threshold, uses_levy=True)
                lp["blockers"] = []
                lp["pending"] = list(levy_pending)
                lp["attrition"] = {"available": False, "level": "未知", "pct": None, "reason": "缺少征召部队明细，无法模拟", "threshold_pct": _round(threshold)}
                lp["notes"].append("已标记可征召，但部队清单缺失：不编造征召部队数据。")
                levy_plan = _finalize_plan(lp)
            else:
                roster = main_units + levy_units
                lp = _campaign_plan_core("levy", "征兵后攻城（我方全部单位 + 城邦征召部队）", roster, defender_for_sim, threshold, uses_levy=True)
                lp["blockers"].extend(levy_blockers)
                lp["pending"].extend(levy_pending)
                lt = lp["capture_turn"]
                if lt is not None:
                    needed = lt + 1
                    levy_info["turns_needed_including_current"] = needed
                    if remaining is None:
                        levy_pending.append("征召可用回合数未知（未生效填 duration_turns；已生效填 expires_in_turns），无法确认能否覆盖破城")
                        lp["pending"].append("征召可用回合数未知，无法确认能否覆盖破城")
                    else:
                        covers = remaining + 1e-9 >= needed
                        levy_info["covers_capture"] = covers
                        if not covers:
                            msg = f"征召期限不足：剩余可用 {_fmt(remaining)} 回合（含当前回合）< 破城所需 {needed} 回合（T+{lt} 破城，含当前回合共 {needed} 回合）"
                            levy_blockers.append(msg)
                            lp["blockers"].append(msg)
                levy_plan = _finalize_plan(lp)
                levy_info["capture_turn_with_levy"] = lt
                if lt is not None and assemble["capture_turn"] is not None:
                    levy_info["turns_saved"] = assemble["capture_turn"] - lt
                # 同步 levy_plan 的待核实/阻碍回 info
            levy_info["blockers"] = list(lp["blockers"]) if levy_plan is not None else list(levy_blockers)
            levy_info["pending"] = list(lp["pending"]) if levy_plan is not None else list(levy_pending)
            if levy_plan is not None:
                # 只保留征召特有的说明，避免把“999 回合无法破城”等 plan 文案混为纯 levy 结论
                pass

            # 可读结论
            if levy_plan is not None and levy_plan["status"] == "可行":
                saved = levy_info.get("turns_saved")
                if saved is not None and saved > 0:
                    verdict = f"可征召且划算：比不征召早 {saved} 回合破城，"
                elif saved == 0:
                    verdict = "可征召，但按当前读数不会缩短破城回合（只是增加战力/备份，花金需权衡）："
                else:
                    verdict = "可征召（当前读数未显示比常备军方案更快）："
                verdict += f"征召后仍剩 {_fmt(levy_info['gold_after'])} 金，期限足够覆盖到破城"
                facts = []
                if levy_info.get("adds_power") is not None:
                    facts.append(f"新增战力 {_fmt(levy_info['adds_power'])}")
                    facts.append(f"对城伤害 +{_fmt(levy_info['adds_city_damage_per_turn'])}/回合")
                verdict += "（" + "，".join(facts) + "）。" if facts else "。"
                levy_info["verdict"] = verdict
            elif levy_plan is not None and levy_plan["status"] == "待核实":
                levy_info["verdict"] = "待核实：" + "；".join(levy_plan["pending"])
            elif levy_plan is not None and levy_plan["status"] == "超限":
                levy_info["verdict"] = f"可征召且能破城，但征兵方案预计 T+{levy_plan['capture_turn']} 破城，超过期限 T+{_fmt(deadline)} → 不满足期限。"
            elif levy_plan is not None and levy_plan["status"] == "代价偏高":
                levy_info["verdict"] = f"可征召且能破城，但预计损耗 {_fmt(levy_plan['attrition'].get('pct'))}% 超过警戒线 {_fmt(threshold)}%（代价偏高）→ 不建议仅因征兵而强攻。"
            elif levy_plan is not None:
                levy_info["verdict"] = "不满足：" + "；".join(levy_info["blockers"] or levy_plan["pending"])

    plans = [immediate, assemble] + ([levy_plan] if levy_plan is not None else [])

    # ── 战力时间线 ───────────────────────────────────────────────────
    key_turns: list[int | None] = [p["capture_turn"] for p in plans] + [p["wall_break_turn"] for p in plans]
    if deadline is not None and float(deadline).is_integer():
        key_turns.append(int(deadline))
    timeline, reinf = _campaign_power_timeline(main_units, defender, key_turns, current_turn)

    # ── 忠诚 ─────────────────────────────────────────────────────────
    loyalty = _loyalty_assess(defender)

    # ── 未知项汇总 ───────────────────────────────────────────────────
    unknowns: list[str] = []
    hp_missing = [u["name"] for u in main_units if u["hp"] is None]
    hp_pool = sum(u["hp"] for u in main_units if u["hp"] is not None) if not hp_missing else None
    if hp_missing:
        unknowns.append("部分我方单位未提供 hp（" + "、".join(hp_missing) + "）：参战生命池与损耗占比未知。")
    if defender.get("city_ranged_attack_per_turn") is None:
        unknowns.append("未提供守方每回合反击伤害（city_ranged_attack_per_turn）：损耗无法量化（实际可能更高）。")
    if defender.get("city_regen_per_turn") is None:
        unknowns.append("未提供城市每回合恢复量（city_regen_per_turn）：按 0 参与计算，结果偏乐观；若城市会回血，破城可能更晚甚至无法破城。")
    if "wall_regen_per_turn" not in defender and float(defender["walls_hp"]) > 0:
        unknowns.append("未提供城墙每回合恢复量（wall_regen_per_turn）：按 0 计算；若城墙会修复，破墙时间偏乐观。")
    if levy_args is None:
        unknowns.append("未提供征兵数据（levy）：未评估征兵方案（不代表城邦不能征召）。")
    if "reinforcements" not in defender:
        unknowns.append("未提供敌方援军信息（reinforcements）：战力对照只含当前驻军，若存在未知援军会偏乐观。")

    # ── 推荐 ─────────────────────────────────────────────────────────
    order = {p["id"]: i for i, p in enumerate(plans)}

    def _rank_key(p: dict) -> tuple:
        attr = p.get("attrition", {})
        pct = attr.get("pct")
        return (p["capture_turn"], pct if pct is not None else float("inf"), 1 if p["uses_levy"] else 0, order[p["id"]])

    feasible = [p for p in plans if p["status"] == "可行"]
    premium = [p for p in plans if p["status"] == "代价偏高"]
    pending_plans = [p for p in plans if p["status"] == "待核实"]
    overdue = [p for p in plans if p["status"] == "超限"]
    best_attack: dict | None = None

    if feasible:
        best_attack = min(feasible, key=_rank_key)
        rec = {"choice": best_attack["id"], "label": "推荐：" + best_attack["name"], "plan_id": best_attack["id"], "base": "feasible"}
    elif premium:
        best_attack = min(premium, key=_rank_key)
        rec = {"choice": "withdraw", "label": "不建议按原计划强攻（代价偏高）", "plan_id": None, "best_attack_plan": best_attack["id"], "best_attack_name": best_attack["name"], "base": "premium"}
    elif pending_plans:
        rec = {"choice": "withdraw", "label": "暂缓：先核实关键数据", "plan_id": None, "base": "pending"}
    elif overdue:
        best_attack = min(overdue, key=_rank_key)
        rec = {"choice": "withdraw", "label": "暂缓 / 退出：可破城方案超出期限", "plan_id": None, "best_attack_plan": best_attack["id"], "base": "overdue"}
    else:
        rec = {"choice": "withdraw", "label": "退出 / 暂缓：按当前读数没有可行强攻方案", "plan_id": None, "base": "none"}

    # 组装推荐理由
    if rec["base"] == "feasible":
        p = best_attack
        assert p is not None
        attr = p["attrition"]
        parts = [f"方案「{p['name']}」预计 T+{p['capture_turn']} 破城（T+0 为当前回合）"]
        if p["wall_break_turn"] is not None:
            parts.append("城墙初始已破" if p["wall_break_turn"] == 0 else f"城墙 T+{p['wall_break_turn']} 归零")
        elif p.get("walls_hp_at_capture") is not None:
            parts.append(f"破城时城墙尚未破（当时剩余约 {_fmt(p.get('walls_hp_at_capture'))}；对城伤害与对墙伤害按两列独立结算）")
        if deadline is not None:
            parts.append(f"在期限 T+{_fmt(deadline)} 内")
        if attr["available"]:
            parts.append(f"预计线性承伤 {_fmt(attr['pct'])}%（{attr['level']}，警戒线 {_fmt(threshold)}%）")
        else:
            parts.append(f"损耗未知（{attr['reason']}）")
        best_capture = p["capture_turn"]
        tl_at = next((row for row in timeline if row["turn"] == best_capture), None)
        if tl_at is not None:
            if tl_at["ratio"] is not None:
                parts.append(f"破城时我方常备在场战力 {_fmt(tl_at['attacker_power'])} 对守方 {_fmt(tl_at['defender_power'])}（{_fmt(tl_at['ratio'])} 倍）")
            else:
                parts.append(f"破城时我方常备在场战力 {_fmt(tl_at['attacker_power'])}，守方战力为 0")
        if p.get("uses_levy") and levy_info.get("adds_power") is not None:
            parts.append(f"另有征召战力 +{_fmt(levy_info.get('adds_power'))}（未计入上方常备战力，守方战力为输入值）")
        # 与次优的对比
        others = [q for q in feasible if q["id"] != p["id"]]
        if others:
            second = min(others, key=_rank_key)
            if second["capture_turn"] > p["capture_turn"]:
                parts.append(f"比「{second['name']}」早 {second['capture_turn'] - p['capture_turn']} 回合")
            elif second["capture_turn"] == p["capture_turn"]:
                parts.append(f"与「{second['name']}」破城回合相同，按更少依赖/更低损耗选定本方案")
        rec["reason"] = "；".join(parts) + "。"
    elif rec["base"] == "premium":
        p = best_attack
        assert p is not None
        attr = p["attrition"]
        rec["reason"] = (
            f"可破城的最快方案「{p['name']}」预计 T+{p['capture_turn']} 破城，但线性损耗 {_fmt(attr['pct'])}% 超过警戒线 {_fmt(threshold)}%"
            f"（生命池 {_fmt(attr['hp_pool'])}、预计承伤 {_fmt(attr['damage_taken'])}）。除非该城有不可替代的战略价值并能承受该损失，否则退出/等待援军或征兵后重算。"
        )
    elif rec["base"] == "pending":
        rec["reason"] = "；".join(f"「{p['name']}」待核实：" + "；".join(p["pending"]) for p in pending_plans) + "。在核实前不推荐开战。"
    elif rec["base"] == "overdue":
        p = best_attack
        assert p is not None
        rec["reason"] = f"最快的可破城方案「{p['name']}」预计 T+{p['capture_turn']} 破城，超过期限 T+{_fmt(deadline)}；若期限不可放宽，建议退出或改期重算。"
    else:
        blockers_text = []
        for p in plans:
            if p["blockers"]:
                blockers_text.append(f"「{p['name']}」：" + "；".join(p["blockers"]))
        rec["reason"] = ("；".join(blockers_text) if blockers_text else "没有能在约束内破城的方案") + "。按当前可见读数，强攻不成立，建议保留部队（或先补齐情报/援军再重算）。"

    withdraw_obj = {
        "id": "withdraw",
        "name": "退出 / 不攻城（保留现有部队）",
        "preserved_power": _round(sum(u["power"] for u in main_units)),
        "preserved_power_now": _round(sum(u["power"] for u in main_units if u["eff_turn"] == 0)),
        "preserved_hp_pool": _round(hp_pool) if hp_pool is not None else None,
        "note": "退出不是失败：保存现有战力、避免线性损耗，等待援军/征兵/外交窗口后再用新读数重算。",
    }

    # ── 退出触发条件 / 执行步骤 / 复查触发条件 ───────────────────────
    exit_triggers: list[str] = []
    if stats_capture_plan := (best_attack if best_attack is not None and best_attack["capture_turn"] is not None else None):
        bp = stats_capture_plan
        b_attr = bp["attrition"]
        if b_attr["available"]:
            exit_triggers.append(
                f"累计承伤达到参战生命池的 {_fmt(threshold)}%（生命池 {_fmt(b_attr['hp_pool'])}，约 {_fmt(b_attr['hp_pool'] * threshold / 100.0)} 点）或实测生命读数明显低于输入 → 停止强攻并重算；当前方案预计 {_fmt(b_attr['pct'])}%（{b_attr['level']}）。"
            )
        else:
            exit_triggers.append(f"损耗无法量化（{b_attr['reason']}）：每回合用 get_units 复查参战单位生命，出现明显减员或关键单位生命过半损失即视为触发出血线，停止强攻并重算。")
    if defender.get("city_regen_per_turn") is not None:
        c_all = sum(u["city"] for u in main_units)
        regen_val = float(defender["city_regen_per_turn"])
        net_all = c_all - regen_val
        if net_all <= 0:
            exit_triggers.append(f"按当前全部单位到位后的对城伤害 {_fmt(c_all)}/回合 ≤ 城市恢复 {_fmt(regen_val)}/回合（净 {_fmt(net_all)}/回合）→ 如不能当回合耗尽内血，则无法破城，退出强攻。")
        else:
            exit_triggers.append(f"若实测城市生命在回合末回升（当前口径：全部到位后对城伤害 {_fmt(c_all)} − 恢复 {_fmt(regen_val)} = 净 {_fmt(net_all)}/回合），或净伤害降到 ≤ 0 → 无法破城，退出强攻并重算。")
    else:
        exit_triggers.append("未提供城市恢复量：若实测某回合城市生命不降反升（或下降幅度明显小于输入的对城伤害）→ 立即把实测恢复量填入 city_regen_per_turn 重算；净对城伤害 ≤ 0 时退出强攻。")
    if reinf:
        first_r = min(reinf, key=lambda r: r["eff_turn"])
        def_at = next((row for row in timeline if row["turn"] == first_r["eff_turn"]), None)
        if def_at is not None:
            exit_triggers.append(
                f"敌方援军「{first_r['name']}」预计 T+{first_r['eff_turn']} 到达（战力 {_fmt(first_r['power'])}），届时守方战力约 {_fmt(def_at['defender_power'])}；若我方在场战力不再占优或反击伤害上升 → 暂停强攻并重算。"
            )
    else:
        exit_triggers.append("若侦察到敌方援军、新驻军或守方城防/反击增强 → 暂停强攻，按新读数重算。")
    if deadline is not None:
        exit_triggers.append(f"到 T+{_fmt(deadline)} 仍未破城 → 无论是否已破墙都退出（期限已到）；不要因为沉没成本继续追加。")
    else:
        exit_triggers.append("若战争目标窗口关闭（和谈在望、其他战线吃紧、城市价值下降）→ 先设定期限并用新期限重算，到期未破城即退出。")
    if levy_plan is not None:
        rem = levy_info.get("duration_remaining_turns")
        if rem is not None:
            exit_triggers.append(f"征召剩余可用 {_fmt(rem)} 回合：到期即失去征召部队；若到期前未破城，退出依赖征召的方案，回到常备军方案重算。")
        else:
            exit_triggers.append("征召可用回合数未知：到期即失去征召部队；到期前未破城就退出依赖征召的方案并重算。")
    else:
        exit_triggers.append("若考虑征兵：报价、期限或金库一变必须用当回合 get_levy_options 重算，不能沿用旧报价。")
    if loyalty.get("trend") == "falling":
        exit_triggers.append(f"若忠诚外推的归零回合（约 {_fmt(loyalty.get('turns_to_zero'))} 回合）早于强攻破城回合，或变化率转正 → 重估是否改为围而不攻（注意：忠诚归零可能转为自由城市，不等于我方占领）。")
    else:
        exit_triggers.append("若守方忠诚变化率转正或下降放缓 → 围城施压收益下降，重估是否仍值得强攻。")

    execution_steps = [
        "1) 用 get_units、get_unit_targets、get_siege_panel 核实单位、目标与城防。伤害和恢复须取战斗预览或连续观测变化，候选格不是伤害承诺；没有读数时按假设分情景重算。用 get_levy_options 与 get_game_overview 核查征兵、期限和金库。",
    ]
    if rec["choice"] == "levy":
        execution_steps.append(
            "2) 执行征兵前，用当回合 get_levy_options 复核报价与期限、金库和预备金。用 levy_military 预览，决定执行后仅确认一次，回读金库、征召期限和新增单位的剩余移动力。"
        )
        execution_steps.append("3) 集结与下令：用 get_unit_reach / get_pathing_estimate 核对各单位的到达回合（arrival_turn）；按方案把部队移到攻击位置，按 get_unit_targets 的合法目标执行攻击（unit_action attack 或游戏内操作）。先看城墙与内血每回合的实际变化是否与模拟一致。")
    elif rec["choice"] in ("immediate", "assemble"):
        execution_steps.append(f"2) 执行推荐方案「{best_attack['name'] if best_attack else rec['label']}」：用 get_unit_reach / get_pathing_estimate 复核到达回合；在位部队按 get_unit_targets 的合法目标执行攻击（unit_action attack 或游戏内操作），迟到单位按 arrival_turn 依次投入；若到时未到位，按新到达回合重算。")
        execution_steps.append("3) 逐回合核对：每次攻击/过回合后回读城市内血、城墙、我方单位生命与行动力；实际对墙/对城伤害、守方恢复或反击与输入不符时立即重算，不按旧表继续。")
    else:
        execution_steps.append("2) 不发起强攻：把受损/攻城单位撤到城市射程之外（用 get_unit_reach 查可达格与 get_unit_targets 查威胁范围），保留战力；已交战且不利时可用 propose_peace 等外交入口评估停战（具体以 get_diplomacy / get_pending_diplomacy 的可用项为准）。")
        execution_steps.append("3) 补齐关键未知（损耗、恢复、金币或期限）或等待援军/征兵条件成熟后，用新读数重新调用本工具；不要用估算值直接开战。")
    execution_steps.append("4) 若实际占领，先核对终局和城市去留。保留后读 inspect_city 的忠诚与变化率，比较驻军和 assign_governor 到任时间。")
    execution_steps.append("5) 任一“退出触发条件”成立即停止强攻并重算，不因沉没成本继续追加。")

    recheck_triggers = [
        "每回合开始及每次攻击/受到反击后：用 get_units / get_cities 或 inspect_city 回读参战单位生命、城市内血、城墙、驻军战力；任一与输入不同 → 重新调用本工具。",
        "敌方援军进入可见范围、守方新增驻军/城墙或城防、反击伤害变大 → 用 get_diplomacy / get_units / get_siege_panel 复核后重算。",
        "我方单位到达/阵亡/升级、行动力或战斗预览变化（对城墙或对城伤害改变）→ 重算。",
        "城邦征兵报价、期限、是否已生效或金库变化 → 用当回合 get_levy_options 重算。",
        "守方忠诚变化率改变符号、城市易主或和谈窗口出现 → 重估是否还值得强攻。",
    ]

    assumptions = [
        "capture_turn 仅指预计内血归零，不是占领回执；必须有可到场的 can_capture 单位，并在下令前确认攻击合法、末击后仍能存活。",
        "所有数字均为调用者提供的玩家可见读数；本工具不读取游戏、不联网、不写台账，也不验证输入真伪。",
        "离散回合：T+0 为当前回合；arrival_turn 向上取整（1.2 记 2）；到达当回合即可输出伤害。破城回合 = 首回合城市生命被扣到 ≤0 的 T+n（含 T+0 当回合）。",
        "对城墙伤害与对城市内血伤害按两列独立结算：城墙 >0 时每回合扣 wall 列；城市内血每回合扣 city 列。若某单位在城墙未破时打不到内血，请把它该阶段的 city_damage_per_turn 填 0（本工具不会替你判断兵种/攻城支援是否生效）。",
        "城市生命在回合末按 city_regen_per_turn 恢复（若该回合已破城则不再恢复），恢复不超过上限；未提供上限时以初始值为上限。城墙 >0 时同样按 wall_regen_per_turn 恢复，归零后不再恢复。",
        "损耗 = city_ranged_attack_per_turn × 交战回合数（从最早到位单位接敌到破城当回合，含两端），与参战单位生命池（hp 之和，0–100 刻度）比较；生命池只计入破城当回合前已到位（effective_turn ≤ capture_turn）的单位，破城后才到位的迟到单位不计入损耗分母（force.hp_pool_all_units 另列全部列出单位之和）。这是线性近似，未建模“单位阵亡后输出下降/守方集中火力/治疗晋升”，仅用于量级预警。",
        f"损耗分级为顾问经验阈值而非游戏规则：≤ 警戒线（默认 {_fmt(_DEFAULT_MAX_ATTRITION_PCT)}%，可用 constraints.max_attrition_pct 覆盖）为“可控”；超过为“超警戒线”（代价偏高）；≥100% 为“将耗尽”（不可持续）。",
        "敌方援军只计入战力时间线（garrison_power + 已到达援军战力），不改变伤害时间表；其对我方反击或对城防的影响需另行输入/重算。",
        "征兵方案使用我方全部已列单位 + 征召部队（征召部队按其 arrival_turn 到位）；覆盖判定：征召剩余可用回合数（含当前回合）≥ 破城所需回合数（capture_turn + 1）。已生效时不再计成本。",
        "“战力比值”为名义战力之和的比值，不是战斗结果预测；不预测胜负，也不做随机模拟。",
    ]

    data_sources = [
        {"fields": ["attacker.units[].power", "attacker.units[].hp", "attacker.units[].arrival_turn"], "tools": ["get_units", "get_movable_units", "get_unit_reach", "get_pathing_estimate"], "note": "我方单位读数；到达回合按移动力/路径估算，需在每回合变化后重取。"},
        {"fields": ["attacker.units[].wall_damage_per_turn", "attacker.units[].city_damage_per_turn", "defender.city_ranged_attack_per_turn"], "tools": ["get_unit_targets", "get_siege_panel", "游戏内战斗预览"], "note": "伤害与反击取当前回合实际预览；不同城防等级、兵种与攻城支援会改变读数。"},
        {"fields": ["defender.city_hp", "defender.city_max_hp", "defender.walls_hp", "defender.walls_max_hp", "defender.garrison_power"], "tools": ["inspect_city", "get_cities", "get_siege_panel"], "note": "城市攻防面板；驻军不可见时以 get_siege_panel 的可见项为准，不猜隐藏单位。"},
        {"fields": ["defender.city_regen_per_turn", "defender.loyalty_now", "defender.loyalty_change_per_turn"], "tools": ["inspect_city", "get_cities", "get_dramatic_ages_status"], "note": "恢复量以逐回合读数或面板为准；忠诚变化取当前提示。"},
        {"fields": ["levy.*"], "tools": ["get_levy_options", "get_city_states", "get_game_overview"], "note": "征兵报价/期限/是否已生效/部队清单；金库取 get_game_overview 或财政面板。报价与期限会随回合变化。"},
        {"fields": ["defender.reinforcements"], "tools": ["get_diplomacy", "get_units", "get_map_area", "get_strategic_map"], "note": "仅用玩家可见情报；没有数据就留空，不编造援军。"},
    ]

    result = {
        "city": city_name,
        "attacker_label": label,
        "current_turn": current_turn,
        "horizon_turns": _CAMPAIGN_HORIZON,
        "max_attrition_threshold_pct": _round(threshold),
        "deadline_turns": _round(deadline),
        "force": {
            "unit_count": len(main_units),
            "total_power": _round(sum(u["power"] for u in main_units)),
            "power_now": _round(sum(u["power"] for u in main_units if u["eff_turn"] == 0)),
            "last_arrival_turn": max(u["eff_turn"] for u in main_units),
            "hp_pool_all_units": _round(hp_pool) if hp_pool is not None else None,
            "hp_missing_units": hp_missing,
            "units": [
                {"name": u["name"], "power": _round(u["power"]), "hp": _round(u["hp"]), "arrival_turn": _round(u["arrival_turn"]), "effective_turn": u["eff_turn"], "wall_damage_per_turn": _round(u["wall"]), "city_damage_per_turn": _round(u["city"])}
                for u in main_units
            ],
            "enemy_reinforcements": [{"name": r["name"], "power": _round(r["power"]), "effective_turn": r["eff_turn"]} for r in reinf],
        },
        "defender": {
            "city_hp": _round(defender["city_hp"]),
            "city_max_hp": _round(defender.get("city_max_hp")),
            "walls_hp": _round(defender["walls_hp"]),
            "walls_max_hp": _round(defender.get("walls_max_hp")),
            "garrison_power": _round(defender["garrison_power"]),
            "city_ranged_attack_per_turn": _round(defender.get("city_ranged_attack_per_turn")),
            "city_regen_per_turn": _round(defender.get("city_regen_per_turn")),
            "wall_regen_per_turn": _round(defender.get("wall_regen_per_turn")),
        },
        "power_timeline": timeline,
        "plans": plans,
        "levy": levy_info,
        "loyalty": loyalty,
        "recommendation": rec,
        "withdraw": withdraw_obj,
        "exit_triggers": exit_triggers,
        "execution_steps": execution_steps,
        "recheck_triggers": recheck_triggers,
        "assumptions": assumptions,
        "unknowns": unknowns,
        "data_sources": data_sources,
    }
    result['strategic_check']=_strategy_check(args,result)
    summary = _campaign_summary(result)
    return {
        "ok": True,
        "tool": "advisor_campaign",
        "summary": summary,
        "result": result,
        "meta": {"version": ADVISOR_VERSION, "offline_calculator": True, "game_state_read": False, "api_used": False},
    }


def _campaign_summary(r: dict) -> str:
    cur = r["current_turn"]
    lines: list[str] = []
    lines.append(f"【局部战役顾问】{r['attacker_label']} → {r['city']}（" + (f"当前第 {cur} 回合，T+n = 第 {cur}+n 回合" if cur is not None else "T+n = 相对当前回合的回合偏移") + "）")
    lines.append("口径：全部数字来自调用者提供的可见读数，纯确定性算术；不读取游戏，不预测胜负。")
    lines.append('战略判断：'+r['strategic_check']['verdict']+'。以下战术比较不等于宣战建议。')
    lines.append("")
    lines.append("一、结论")
    rec = r["recommendation"]
    lines.append(f"- {rec['label']}。{rec['reason']}")
    if rec.get("base") == "premium" and rec.get("best_attack_plan"):
        lines.append(f"- 若城市价值足够、决定承受损耗：参考方案为「{rec.get('best_attack_name') or rec['best_attack_plan']}」，但必须先预设下面的退出条件。")
    lines.append("")
    lines.append("二、局部战力与到达")
    f = r["force"]
    lines.append(f"- 我方 {f['unit_count']} 支单位：总战力 {_fmt(f['total_power'])}；当前在位（arrival_turn=0）战力 {_fmt(f['power_now'])}；最后一路 T+{f['last_arrival_turn']} 到位。")
    if f["hp_pool_all_units"] is not None:
        lines.append(f"- 参战生命池（所有列出单位 hp 之和）：{_fmt(f['hp_pool_all_units'])}。")
    else:
        lines.append(f"- 参战生命池：未知（缺 hp：{'、'.join(f['hp_missing_units'])}）。")
    d = r["defender"]
    lines.append(f"- 守方初始：城市内血 {_fmt(d['city_hp'])}，城墙 {_fmt(d['walls_hp'])}，驻军/城防战力 {_fmt(d['garrison_power'])}；每回合反击 {('未知' if d['city_ranged_attack_per_turn'] is None else _fmt(d['city_ranged_attack_per_turn']))}，城市恢复 {('未知（按 0 计，偏乐观）' if d['city_regen_per_turn'] is None else _fmt(d['city_regen_per_turn']))}。")
    lines.append("- 战力时间线（名义战力之和，非胜负预测）：")
    for row in r["power_timeline"][:12]:
        abs_txt = f"（第 {row['turn_abs']} 回合）" if row["turn_abs"] is not None else ""
        if row["ratio"] is not None:
            cmp_txt = f"我方 {_fmt(row['attacker_power'])} vs 守方 {_fmt(row['defender_power'])}，比值 {_fmt(row['ratio'])}"
        else:
            cmp_txt = f"我方 {_fmt(row['attacker_power'])} vs 守方 0（不计算比值）"
        lines.append(f"  · T+{row['turn']}{abs_txt}：{cmp_txt}")
    if len(r["power_timeline"]) > 12:
        lines.append(f"  · ……其余 {len(r['power_timeline']) - 12} 个时点见结构化结果 power_timeline")
    lines.append("")
    lines.append("三、方案对照")
    for p in r["plans"]:
        head = f"- 「{p['name']}」 → {p['status']}"
        lines.append(head)
        if p.get("capture_turn") is not None:
            wb = p.get("wall_break_turn")
            if wb == 0:
                wb_txt = "城墙初始已破（T+0）"
                wall_label = "破城期间对墙伤害"
            elif wb is not None:
                wb_txt = f"城墙约 T+{wb} 归零"
                wall_label = "破墙时对墙伤害"
            else:
                wb_txt = f"破城时城墙尚未破（当时剩余约 {_fmt(p.get('walls_hp_at_capture'))}；对城伤害独立结算，破城不要求先破墙）"
                wall_label = "破城时对墙伤害（城墙尚未破）"
            lines.append(f"  · {wb_txt}；预计 T+{p['capture_turn']} 破城（T+0 当回合即可造成伤害）。")
            lines.append(
                f"  · {wall_label} {_fmt(p.get('wall_damage_per_turn_at_breach'))}/回合（净 {_fmt(p.get('wall_net_damage_per_turn_at_breach'))}，按城墙恢复 {_fmt(p.get('wall_regen_per_turn') or 0)} 计）；破城时对城伤害 {_fmt(p.get('city_damage_per_turn_at_capture'))}/回合（净 {_fmt(p.get('net_city_damage_per_turn_at_capture'))}，按城市恢复 {_fmt(p.get('city_regen_per_turn') or 0)} 计）。"
            )
        else:
            lines.append("  · 预计破城：无（按当前读数在模型上限内无法实现）。")
        attr = p.get("attrition", {})
        if attr.get("available"):
            lines.append(f"  · 线性损耗：{_fmt(attr['damage_taken'])} / 生命池 {_fmt(attr['hp_pool'])} = {_fmt(attr['pct'])}%（{attr['level']}，警戒线 {_fmt(attr['threshold_pct'])}%；{attr['exposed_turns']} 个交战回合 × 每回合 {_fmt(attr['per_turn_counter_damage'])}）。")
        else:
            lines.append(f"  · 线性损耗：未知（{attr.get('reason')}）。")
        for b in p.get("blockers", []):
            lines.append(f"  · 阻碍：{b}")
        for q in p.get("pending", []):
            lines.append(f"  · 待核实：{q}")
        for n in p.get("notes", []):
            lines.append(f"  · 注：{n}")
    lines.append("")
    lines.append("四、城邦征兵评估")
    lv = r["levy"]
    if not lv.get("provided"):
        lines.append("- 未提供征兵数据，未评估征兵方案。")
    else:
        lines.append(f"- {lv.get('verdict') or '见结构化结果 levy.'}")
        if lv.get("feasible"):
            cost_txt = "已生效，不再计成本" if lv.get("already_active") else f"报价 {_fmt(lv.get('cost_gold'))} 金"
            lines.append(f"  · {cost_txt}；金库 {_fmt(lv.get('gold_now'))} → 征兵后 {_fmt(lv.get('gold_after'))} 金（是否够付：{_fmt(lv.get('gold_ok'))}）。")
            if lv.get("units_added"):
                lines.append(f"  · 征召部队：{'、'.join(lv['units_added'])}；合计战力 +{_fmt(lv.get('adds_power'))}，对墙 +{_fmt(lv.get('adds_wall_damage_per_turn'))}/回合，对城 +{_fmt(lv.get('adds_city_damage_per_turn'))}/回合。")
            lines.append(
                f"  · 覆盖：征召剩余可用 {_fmt(lv.get('duration_remaining_turns'))} 回合（含当前回合），破城所需 {_fmt(lv.get('turns_needed_including_current'))} 回合 → 是否覆盖到破城：{_fmt(lv.get('covers_capture'))}；相比不征召的破城回合：不征召 {_fmt(lv.get('capture_turn_without_levy'))} → 征召后 {_fmt(lv.get('capture_turn_with_levy'))}（节省 {_fmt(lv.get('turns_saved'))} 回合）。"
            )
            for b in lv.get("blockers", []):
                lines.append(f"  · 不满足：{b}")
            for q in lv.get("pending", []):
                lines.append(f"  · 待核实：{q}")
    lines.append("")
    lines.append("五、忠诚与守成")
    ly = r["loyalty"]
    lines.append(f"- {ly.get('text') or ly.get('note')}")
    lines.append("")
    lines.append("六、退出触发条件（任一成立即停止强攻、撤出射程并重算）")
    for t in r["exit_triggers"]:
        lines.append(f"- {t}")
    lines.append("")
    lines.append("七、执行步骤")
    for s in r["execution_steps"]:
        lines.append(s)
    lines.append("")
    lines.append("八、复查触发条件")
    for t in r["recheck_triggers"]:
        lines.append(f"- {t}")
    lines.append("")
    lines.append("九、关键假设")
    for a in r["assumptions"]:
        lines.append(f"- {a}")
    if r["unknowns"]:
        lines.append("未知与缺口（未编造）：")
        for u in r["unknowns"]:
            lines.append(f"- {u}")
    lines.append("")
    lines.append("十、数据来源（已有工具）")
    for src in r["data_sources"]:
        lines.append(f"- {'、'.join(src['fields'])} ← {' / '.join(src['tools'])}。{src['note']}")
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════════
# 二、奇观投资顾问 advisor_wonder
# ══════════════════════════════════════════════════════════════════════════
_WONDER_YIELD_TYPES = [
    "food",
    "production",
    "gold",
    "science",
    "culture",
    "faith",
    "tourism",
    "housing",
    "amenities",
    "diplomatic_favor",
    "great_person_points",
    "other",
]


def _wonder_candidate_schema() -> dict:
    return {
        "type": "object",
        "description": "一个奇观候选及其可见读数；未知的可选字段直接省略。",
        "additionalProperties": False,
        "required": ["name", "city", "production_remaining", "production_per_turn", "prerequisites_met"],
        "properties": {
            "name": {"type": "string", "minLength": 1, "maxLength": 80, "description": "奇观名称（如“基尔瓦基斯瓦尼”）。"},
            "city": {"type": "string", "minLength": 1, "maxLength": 80, "description": "计划建造它的城市名（来自 get_wonder_advisor / get_cities）。"},
            "production_remaining": {"type": "number", "minimum": 0, "description": "该城对该奇观的剩余生产力（锤）。来自 get_city_production / inspect_city / 游戏内生产面板的造价 − 已投入；0=本回合可完成。"},
            "production_per_turn": {"type": "number", "exclusiveMinimum": 0, "description": "该城当前每回合生产力（锤/回合，来自 inspect_city / get_cities 的产能读数）；必须 > 0。"},
            "production_per_turn_min": {"type": "number", "exclusiveMinimum": 0, "description": "可选：保守/最低每回合产能估计（≤ production_per_turn）。提供后用它算保守回合，并作为排序与竞速对照的基准回合。"},
            "prerequisites_met": {"type": "boolean", "description": "科技/市政/区域/资源/地形等硬性前置是否已全部满足（由调用者按可见面板核对）。false 时不得把该候选当作可开工。"},
            "missing_prerequisites": {"type": "array", "maxItems": 20, "items": {"type": "string", "minLength": 1, "maxLength": 120}, "description": "尚未满足的前置列表（prerequisites_met=false 时列明；true 时不要填）。"},
            "prerequisites_eta_turns": {"type": "number", "minimum": 0, "maximum": 999, "description": "仅当 prerequisites_met=false：预计需要多少回合补齐前置（科技/市政剩余回合等）。省略=未知，完成回合无法估算。"},
            "coverage": {
                "type": "object",
                "additionalProperties": False,
                "description": "该奇观效果在本局的覆盖范围（来自效果面板 + 本局实际城市数）。省略=覆盖收益未知。",
                "properties": {
                    "covered_cities": {"type": "integer", "minimum": 0, "maximum": 100000, "description": "受该奇观效果覆盖的本国城市数（来自 get_cities / 效果范围；0 表示覆盖不到任何城市）。"},
                    "effect_summary": {"type": "string", "minLength": 1, "maxLength": 240, "description": "效果一句话摘要（来自奇观面板/文明百科）。"},
                    "yield_type": {"type": "string", "enum": _WONDER_YIELD_TYPES, "description": "额外产出的类型（仅当能给出每回合额外产出时填）。"},
                    "extra_yield_per_turn": {"type": "number", "minimum": 0, "description": "该奇观为帝国带来的可见额外产出合计（每回合，按调用者口径）。省略=不量化覆盖收益。"},
                },
            },
            "alternatives": {
                "type": "array",
                "maxItems": 12,
                "description": "同一城市当前的备选生产项目（机会成本对照）。来自 get_city_production / get_purchasable_tiles 等可见列表。",
                "items": {
                    "type": "object",
                    "description": "一个备选生产项目（成本与可选收益）。",
                    "additionalProperties": False,
                    "required": ["name", "cost"],
                    "properties": {
                        "name": {"type": "string", "minLength": 1, "maxLength": 80, "description": "备选项目名称（单位/建筑/区域/项目）。"},
                        "cost": {"type": "number", "minimum": 0, "description": "该备选的生产力成本（锤，来自 get_city_production）。"},
                        "benefit": {"type": "string", "minLength": 1, "maxLength": 200, "description": "该备选的主要收益（一句话，可选）。"},
                    },
                },
            },
            "race": {
                "type": "object",
                "additionalProperties": False,
                "description": "竞速信息（仅填能确认的对手进度；无法确认就省略或不传 known_rivals —— 本工具会标为未知，绝不编造）。",
                "properties": {
                    "known_rivals": {
                        "type": "array",
                        "maxItems": 12,
                        "description": "已确认正在建造同一奇观的对手及其进度。",
                        "items": {
                            "type": "object",
                            "description": "一个已知对手的竞速读数（仅有依据时填写）。",
                            "additionalProperties": False,
                            "required": ["name"],
                            "properties": {
                                "name": {"type": "string", "minLength": 1, "maxLength": 80, "description": "对手文明名。"},
                                "production_remaining": {"type": "number", "minimum": 0, "description": "对手剩余生产力估计（锤）；只在有依据时填。"},
                                "production_per_turn": {"type": "number", "minimum": 0, "description": "对手每回合生产力估计（锤/回合）；只在有依据时填。"},
                                "turns_to_complete": {"type": "number", "minimum": 0, "description": "直接给出的对手预计完成回合数；优先于用 remaining/per_turn 估算。"},
                                "source": {"type": "string", "minLength": 1, "maxLength": 120, "description": "该对手情报的来源（如“截图/外交面板/无”），便于复查。"},
                            },
                        },
                    }
                },
            },
            "failure": {
                "type": "object",
                "additionalProperties": False,
                "description": "被对手抢先完成时的失败分支数据（来自本局规则/面板/经验；没有就省略，输出会标未知）。",
                "properties": {
                    "production_invested": {"type": "number", "minimum": 0, "description": "截至当前已投入该奇观的生产力（锤）。"},
                    "refund_on_loss": {"type": "number", "minimum": 0, "description": "若被抢，规则或实测可回收/折算的锤或金币量（只在确认时填）。"},
                    "fallback_project": {"type": "string", "minLength": 1, "maxLength": 120, "description": "被抢后立即转产的项目名称（来自 get_city_production）。"},
                },
            },
        },
    }


WONDER_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["candidates"],
    "properties": {
        "empire": {
            "type": "object",
            "description": "帝国级可选上下文（目前用于覆盖占比）。",
            "additionalProperties": False,
            "properties": {
                "city_count": {"type": "integer", "minimum": 1, "maximum": 10000, "description": "本国城市数（来自 get_cities）；用于计算覆盖占比 covered_cities / city_count。"},
            },
        },
        "constraints": {
            "type": "object",
            "description": "奇观投资约束（可选）：完工期限。",
            "additionalProperties": False,
            "properties": {
                "deadline_turns": {"type": "number", "minimum": 0, "maximum": 999, "description": "希望完工的相对回合上限（含 T+0 当回合，按预计完成回合比较）；超过视为超期。省略=不设期限。"},
            },
        },
        "candidates": {
            "type": "array",
            "minItems": 1,
            "maxItems": _MAX_CANDIDATES,
            "description": "候选奇观列表（1–8 个）。每个候选的全部数字都取自本局玩家可见读数；未知项省略其可选字段。",
            "items": _wonder_candidate_schema(),
        },
    },
}


def _semantic_wonder(args: dict) -> list[dict]:
    errs: list[dict] = []
    seen: set[str] = set()
    city_count = (args.get("empire") or {}).get("city_count")
    for i, c in enumerate(args["candidates"]):
        base = f"candidates[{i}]"
        if c["name"] in seen:
            errs.append({"path": f"{base}.name", "message": f"候选名称重复：{c['name']}（名称用于区分结果，请保证唯一）"})
        seen.add(c["name"])
        pmin = c.get("production_per_turn_min")
        if pmin is not None and float(pmin) > float(c["production_per_turn"]) + 1e-12:
            errs.append({"path": f"{base}.production_per_turn_min", "message": "保守下限不能大于 production_per_turn"})
        if c["prerequisites_met"] and c.get("missing_prerequisites"):
            errs.append({"path": f"{base}.missing_prerequisites", "message": "prerequisites_met=true 时不应再列出 missing_prerequisites（矛盾）"})
        cov = c.get("coverage")
        if cov is not None:
            covered = cov.get("covered_cities")
            if covered is not None and city_count is not None and covered > city_count:
                errs.append({"path": f"{base}.coverage.covered_cities", "message": f"覆盖城市数 {covered} 不能大于 empire.city_count={city_count}"})
    return errs


def _analyze_wonder(index: int, c: dict, city_count: int | None, deadline: float | None) -> dict:
    notes: list[str] = []
    remaining = float(c["production_remaining"])
    p = float(c["production_per_turn"])
    turns_exact = remaining / p
    turns_point = _ceil_turn(turns_exact)

    pmin = c.get("production_per_turn_min")
    if pmin is not None:
        cons_exact = remaining / float(pmin)
        turns_cons = _ceil_turn(cons_exact)
        basis = "conservative"
        basis_label = "保守估计（production_per_turn_min）"
        turns_basis = turns_cons
    else:
        cons_exact = None
        turns_cons = None
        basis = "point"
        basis_label = "点估计（production_per_turn）"
        turns_basis = turns_point

    # ── 前置 ─────────────────────────────────────────────────────────
    prereq = bool(c["prerequisites_met"])
    missing = list(c.get("missing_prerequisites") or [])
    eta = c.get("prerequisites_eta_turns")
    if prereq:
        start_ready = 0
        completion: int | None = turns_basis
        if eta is not None:
            notes.append("prerequisites_met=true：已满足前置，忽略 prerequisites_eta_turns。")
    else:
        if not missing:
            notes.append("前置未满足，但未列明缺失项（missing_prerequisites 为空）：请按可见面板补充。")
        if eta is not None:
            start_ready = _ceil_turn(float(eta))
            completion = start_ready + turns_basis
        else:
            start_ready = None
            completion = None
            notes.append("前置未满足且未给 prerequisites_eta_turns：预计完成回合未知。")
    if deadline is not None and completion is not None:
        within_deadline: bool | None = completion <= float(deadline) + 1e-9
    else:
        within_deadline = None

    # ── 覆盖 ─────────────────────────────────────────────────────────
    cov_raw = c.get("coverage")
    if cov_raw is None:
        coverage: dict[str, Any] = {
            "provided": False,
            "zero_coverage": False,
            "covered_cities": None,
            "share_pct": None,
            "effect_summary": None,
            "yield_type": None,
            "extra_yield_per_turn": None,
            "cumulative_extra_yield": None,
        }
    else:
        covered = cov_raw.get("covered_cities")
        share = round(covered / city_count * 100.0, 1) if (covered is not None and city_count) else None
        extra = cov_raw.get("extra_yield_per_turn")
        ytype = cov_raw.get("yield_type")
        cumulative = {"after_10_turns": _round(extra * 10), "after_20_turns": _round(extra * 20)} if extra is not None else None
        if extra is not None and ytype is None:
            notes.append("coverage 提供了 extra_yield_per_turn 但未指定 yield_type：只按数值展示。")
        if extra is None:
            notes.append("coverage 未提供 extra_yield_per_turn：覆盖收益未量化。")
        coverage = {
            "provided": True,
            "zero_coverage": bool(covered is not None and covered == 0),
            "covered_cities": covered,
            "share_pct": share,
            "effect_summary": cov_raw.get("effect_summary"),
            "yield_type": ytype,
            "extra_yield_per_turn": _round(extra),
            "cumulative_extra_yield": cumulative,
        }

    # ── 机会成本 ─────────────────────────────────────────────────────
    alts: list[dict] = []
    for a in c.get("alternatives") or []:
        cost = float(a["cost"])
        alt_turns = _ceil_turn(cost / p) if cost > 0 else 0
        if cost > 0:
            count = int(math.floor(remaining / cost + 1e-9))
            remainder = _round(remaining - count * cost)
        else:
            count = None
            remainder = _round(remaining)
        alts.append(
            {
                "name": a["name"],
                "cost": _round(cost),
                "benefit_summary": a.get("benefit"),
                "build_turns_if_built_alone": alt_turns,
                "affordable_count_with_remaining_production": count,
                "remainder_production": remainder,
            }
        )
    if alts:
        chunks = []
        for a in alts:
            base = f"「{a['name']}」成本 {_fmt(a['cost'])} 锤（单建 {a['build_turns_if_built_alone']} 回合）"
            if a["affordable_count_with_remaining_production"] is not None:
                base += f"；用本奇观剩余 {_fmt(remaining)} 锤可完成 {a['affordable_count_with_remaining_production']} 个，余 {_fmt(a['remainder_production'])} 锤"
            if a.get("benefit_summary"):
                base += f"；收益：{a['benefit_summary']}"
            chunks.append(base)
        opportunity_cost_summary = "；".join(chunks) + "。"
    else:
        opportunity_cost_summary = "未提供备选项目（alternatives），机会成本未知（请用 get_city_production 取该城可建项目与成本）。"

    # ── 竞速 ─────────────────────────────────────────────────────────
    rivals_raw = (c.get("race") or {}).get("known_rivals") or []
    rivals: list[dict] = []
    known: list[dict] = []
    unknown_names: list[str] = []
    for r in rivals_raw:
        t_raw = r.get("turns_to_complete")
        basis_txt: str
        if t_raw is not None:
            t_val: float | None = float(t_raw)
            basis_txt = "调用者提供的 turns_to_complete"
        else:
            rem = r.get("production_remaining")
            pp = r.get("production_per_turn")
            if rem is not None and float(rem) <= 0:
                t_val = 0.0
                basis_txt = "对手剩余生产力为 0"
            elif rem is not None and pp is not None and float(pp) > 0:
                t_val = float(_ceil_turn(float(rem) / float(pp)))
                basis_txt = "按对手 production_remaining / production_per_turn 估算"
            else:
                t_val = None
                basis_txt = "缺少 turns_to_complete，且 production_remaining / production_per_turn 不足以估算"
        item = {
            "name": r["name"],
            "turns": _round(t_val) if t_val is not None else None,
            "known": t_val is not None,
            "basis": basis_txt,
            "source": r.get("source"),
        }
        rivals.append(item)
        if t_val is not None:
            known.append(item)
        else:
            unknown_names.append(r["name"])

    if known:
        best_rival = min(known, key=lambda r: float(r["turns"]))
        rt = float(best_rival["turns"])
        our = float(turns_basis)
        if our < rt - 1e-9:
            race_status = "leading"
            margin: float | None = rt - our
        elif abs(our - rt) <= 1e-9:
            race_status = "tie"
            margin = 0.0
        else:
            race_status = "behind"
            margin = our - rt
    else:
        best_rival = None
        race_status = "unknown"
        margin = None

    if race_status == "leading":
        race_label = f"按已知读数领先 {_fmt(margin)} 回合"
        race_detail = f"我方按{basis_label}约 T+{turns_basis}；已知最快对手「{best_rival['name']}」约 T+{_fmt(best_rival['turns'])}。这仍不是保证：对手可能加速或存在未知对手。"
    elif race_status == "tie":
        race_label = "按已知读数同回合完成（先后手未知）"
        race_detail = f"我方约 T+{turns_basis}，已知对手「{best_rival['name']}」也约 T+{_fmt(best_rival['turns'])}：同回合结算的先后顺序未知，视为竞速不确定。"
    elif race_status == "behind":
        race_label = f"按已知读数落后 {_fmt(margin)} 回合"
        race_detail = f"我方按{basis_label}约 T+{turns_basis}，已知最快对手「{best_rival['name']}」约 T+{_fmt(best_rival['turns'])}（早 {_fmt(margin)} 回合）→ 被抢风险高；仍要按实际进度复查。"
    else:
        race_label = "对手进度未知（无法比较）"
        race_detail = "未提供任何可估算的对手完成回合数 → 不能判断领先或落后，不能假设稳拿，必须预设失败分支。"

    uncertainty: list[str] = ["只做回合数对照，不预测胜负，也不做随机模拟。"]
    if pmin is None:
        uncertainty.append("未提供 production_per_turn_min：我方回合数按单点产能估算，产能下降会直接推迟完成回合。")
    if race_status == "unknown":
        uncertainty.append("对手进度未知：任何未提供的对手都可能更快，不能把该候选当作稳拿。")
    if unknown_names:
        uncertainty.append("以下已列对手数据不全、无法估算回合：" + "、".join(unknown_names))
    if rivals_raw:
        uncertainty.append("对手可能切换生产、获得加速（砍伐/政策/伟人等）；已知回合数只是当前快照。")
    race = {
        "our_turns_point": turns_point,
        "our_turns_conservative": turns_cons,
        "our_turns_used": turns_basis,
        "our_turns_basis": basis_label,
        "known_rivals": rivals,
        "unknown_rival_names": unknown_names,
        "status": race_status,
        "status_label": race_label,
        "margin_turns": _round(margin) if margin is not None else None,
        "detail": race_detail,
        "uncertainty": uncertainty,
    }

    # ── 失败分支 ─────────────────────────────────────────────────────
    fail_raw = c.get("failure") or {}
    invested = fail_raw.get("production_invested")
    refund = fail_raw.get("refund_on_loss")
    fallback = fail_raw.get("fallback_project")
    if invested is not None and refund is not None:
        net_loss: float | None = max(0.0, float(invested) - float(refund))
    else:
        net_loss = None
    if not fail_raw:
        failure_plan = "未提供失败分支数据（failure）：被抢后的损失未知，也没有指定转产项目；竞速不确定时务必先补上。"
    elif net_loss is not None:
        failure_plan = f"若在完成前被抢：已投入 {_fmt(invested)} 锤，按可回收 {_fmt(refund)} 计，净值损失 {_fmt(net_loss)} 锤；立即停止追加产能并转产『{fallback or '（未指定，需先选好）'}』。"
    elif invested is not None:
        failure_plan = f"若被抢：已投入 {_fmt(invested)} 锤可能损失（可回收量未知，无法算净值）；立即停止追加产能并转产『{fallback or '（未指定，需先选好）'}』。"
    else:
        failure_plan = f"若被抢：已投入生产力未知 → 损失无法量化；立即停止追加并转产『{fallback or '（未指定，需先选好）'}』。"
    if fail_raw and not fallback:
        notes.append("failure 未指定 fallback_project：失败后转产什么还不知道。")
    failure = {
        "production_invested": _round(invested),
        "refund_on_loss": _round(refund),
        "net_loss": _round(net_loss),
        "fallback_project": fallback,
        "plan": failure_plan,
    }

    # ── 结论标记 ─────────────────────────────────────────────────────
    if not prereq:
        verdict = "前置未满足（暂不可开工）" + (f"，预计还需 {start_ready} 回合补齐" if start_ready is not None else "（补齐回合未知）")
    elif within_deadline is False:
        verdict = f"超期（预计 T+{completion} > 期限 T+{_fmt(deadline)}）"
    elif coverage["zero_coverage"]:
        verdict = "覆盖为 0 座城市：收益不落地"
    elif race_status == "behind":
        verdict = "竞速落后（按已知读数），谨慎"
    elif race_status == "tie":
        verdict = "同回合竞速，先后手未知"
    else:
        verdict = "可考虑"

    return {
        "index": index,
        "name": c["name"],
        "city": c["city"],
        "production_remaining": _round(remaining),
        "production_per_turn": _round(p),
        "production_per_turn_min": _round(pmin),
        "turns_point_exact": _round(turns_exact),
        "turns_point": turns_point,
        "turns_conservative": turns_cons,
        "turns_basis": turns_basis,
        "turns_basis_label": basis_label,
        "prerequisites_met": prereq,
        "missing_prerequisites": missing,
        "prerequisites_eta_turns": _round(eta),
        "start_ready_turn": start_ready,
        "completion_turn_estimate": completion,
        "within_deadline": within_deadline,
        "coverage": coverage,
        "alternatives": alts,
        "opportunity_cost_summary": opportunity_cost_summary,
        "race": race,
        "failure": failure,
        "verdict": verdict,
        "notes": notes,
    }


def _run_wonder(args: dict) -> dict:
    empire = args.get("empire") or {}
    city_count = empire.get("city_count")
    cons = args.get("constraints") or {}
    deadline = cons.get("deadline_turns")

    analyses = [_analyze_wonder(i, c, city_count, deadline) for i, c in enumerate(args["candidates"])]

    # 同城互斥
    by_city: dict[str, list[str]] = {}
    for a in analyses:
        by_city.setdefault(a["city"], []).append(a["name"])
    same_city_conflicts = [
        {"city": city, "candidates": names, "note": "同城候选共享该城生产队列，不能并行建造；排序只代表优先顺序，机会成本会叠加。"}
        for city, names in by_city.items()
        if len(names) > 1
    ]

    def _eligible(a: dict) -> bool:
        return bool(a["prerequisites_met"]) and a["within_deadline"] is not False and not a["coverage"]["zero_coverage"]

    eligible = [a for a in analyses if _eligible(a)]
    race_rank = {"leading": 0, "unknown": 1, "tie": 2, "behind": 3}

    def _key(a: dict) -> tuple:
        covered = a["coverage"].get("covered_cities")
        return (
            a["turns_basis"],
            race_rank.get(a["race"]["status"], 1),
            -(covered if covered is not None else -1),
            float(a["production_remaining"]),
            a["index"],
        )

    ranked = sorted(eligible, key=_key)
    order = [a["name"] for a in ranked]
    primary = ranked[0]["name"] if ranked else None

    if ranked:
        top = ranked[0]
        rs = top["race"]["status"]
        if rs == "behind":
            rec_label = f"相对优先：{top['name']}（但竞速按已知读数落后，须先落实失败转产）"
            rec_basis = "relative_with_race_risk"
        elif rs in ("unknown", "tie"):
            rec_label = f"相对优先：{top['name']}（竞速不确定，不得当作稳拿；须预设失败转产）"
            rec_basis = "relative_with_uncertainty"
        else:
            rec_label = f"优先候选：{top['name']}"
            rec_basis = "relative"
        parts = [
            f"「{top['name']}」（{top['city']}）剩余 {_fmt(top['production_remaining'])} 锤 ÷ 每回合 {_fmt(top['production_per_turn'])} 锤 → 约 {top['turns_basis']} 回合（{top['turns_basis_label']}）",
        ]
        if top["start_ready_turn"]:
            parts.append(f"还需 {top['start_ready_turn']} 回合补齐前置")
        cov = top["coverage"]
        if cov["provided"] and cov.get("covered_cities") is not None:
            parts.append("覆盖 " + str(cov["covered_cities"]) + " 城" + (f"（占 {_fmt(cov['share_pct'])}%）" if cov.get("share_pct") is not None else ""))
        parts.append(f"竞速：{top['race']['status_label']}")
        if len(ranked) > 1:
            parts.append("其后依次为：" + "、".join(f"{a['name']}（约 {a['turns_basis']} 回合）" for a in ranked[1:]))
        rec_reason = "；".join(parts) + "。"
        if rs in ("unknown", "tie", "behind"):
            rec_reason += " 排序只表示相对优先，不代表能抢到；失败分支必须先落实。"
    else:
        rec_label = "当前没有可按期开工的候选"
        rec_basis = "none"
        why = []
        for a in analyses:
            line = f"「{a['name']}」：{a['verdict']}"
            if not a["prerequisites_met"] and a["missing_prerequisites"]:
                line += "（缺：" + "、".join(a["missing_prerequisites"]) + "）"
            why.append(line)
        rec_reason = "；".join(why) + "。先补齐前置、解除超期或恢复覆盖价值（或放弃本轮奇观投入）；不要把不可行的候选当作计划。"

    recommendation = {
        "label": rec_label,
        "basis": rec_basis,
        "primary": primary,
        "ranked_names": order,
        "reason": rec_reason,
    }

    unknowns: list[str] = []
    for a in analyses:
        if not a["coverage"]["provided"]:
            unknowns.append(f"「{a['name']}」未提供覆盖数据（coverage）：覆盖收益未知。")
        if not a["race"]["known_rivals"]:
            unknowns.append(f"「{a['name']}」未提供任何可用的对手竞速数据：对手进度未知。")
        if a["prerequisites_eta_turns"] is None and not a["prerequisites_met"]:
            unknowns.append(f"「{a['name']}」前置未满足且未给补齐回合：完成回合未知。")
        if a["production_per_turn_min"] is None:
            unknowns.append(f"「{a['name']}」未提供 production_per_turn_min：只有点估计，没有保守回合。")
        if not a["failure"].get("fallback_project"):
            unknowns.append(f"「{a['name']}」未指定失败后的转产项目（fallback_project）。")

    execution_steps = [
        "1) 核对输入：get_city_production / inspect_city / get_cities 读该城对目标奇观的剩余生产力、每回合产能、当前生产队列与城市数；get_wonder_advisor 核对选址、置换成本与是否可建；get_tech_civics、get_empire_resources 核对科技/市政/资源/地形前置；get_victory_progress 对照覆盖收益服务的胜利路线。任一项与输入不符 → 用新读数重新调用本工具。",
        "2) 机会成本：用 get_city_production 取同城备选项目的成本与收益填入 alternatives；不要凭印象比较。同城多个候选不能并行，只排第一优先。",
        "3) 排产：用 set_city_production（或当前会话等价的奇观排产入口）把首选奇观排入该城生产队列；item_type / item_name 取 get_city_production 返回的原始标识，不猜枚举值。排产后回读队列与剩余回合。",
        "4) 失败分支：现在就确定被抢后的转产项目（用 get_city_production 选 fallback），收到奇观被抢/已建成通知即立即切换，不再追加产能。",
        "5) 竞速：只有 get_diplomacy 或可见情报能确认的对手进度才填入 race；确认不了就保持未知，本工具会把竞速标为未知并保留失败分支。每回合按复查触发条件重算。",
    ]
    recheck_triggers = [
        "每回合用 get_city_production / inspect_city 回读剩余锤与实际每回合产能；实际预计回合数 > 本次估算 → 立即重算。",
        "科技/市政/区域/资源/地形前置补齐或失去、城市被围/易主 → 重算。",
        "出现奇观已被他国建成/被抢提示 → 该候选立即作废并执行失败转产。",
        "对手进度更新，或解锁砍伐/政策/伟人等加速使竞速变化 → 重算竞速。",
        "期限、胜利路线或战略优先级变化 → 重算排序。",
    ]
    assumptions = [
        "所有数字均为调用者提供的玩家可见读数；本工具不读取游戏、不联网、不写台账，也不验证输入真伪。",
        "建造回合 = ceil(剩余生产力 ÷ 每回合生产力)；剩余生产力为 0 记 0 回合（本回合可完成）。不考虑溢出锤、产能波动、砍伐/政策/伟人加速；若提供 production_per_turn_min，则以其算保守回合并作为排序与竞速的基准回合。",
        "前置未满足时：有 prerequisites_eta_turns → 预计完成回合 = 补齐回合 + 建造回合；没有 → 完成回合未知，不参与可开工排序。",
        "竞速只按 known_rivals 的已知读数对照（优先 turns_to_complete，其次按 remaining ÷ per_turn 向上取整估算）；未提供的对手进度一律视为未知，不假设抢先、不做胜负预测。",
        "覆盖的累计额外产出（第 10/20 回合）仅作量级参照（每回合额外产出 × 回合数），不与锤直接同量纲，不是回本证明。",
        "机会成本只按剩余生产力 ÷ 备选成本计算可完成数量、余量与单建回合；不折现备选收益。同一城市的候选互斥，不能并行。",
        "失败净损失 = max(0, 已投入 − 可回收)，只在两者都提供时计算；否则标未知。",
        "“优先/相对优先”只表示相对排序（预计回合更快、竞速相对不差、覆盖不为 0），不是抢到的保证。",
    ]
    data_sources = [
        {"fields": ["candidates[].production_remaining", "candidates[].production_per_turn", "candidates[].city"], "tools": ["get_city_production", "inspect_city", "get_cities", "get_wonder_advisor"], "note": "剩余锤、每回合产能与所在城市；选址与置换成本用 get_wonder_advisor。"},
        {"fields": ["candidates[].prerequisites_met", "candidates[].missing_prerequisites", "candidates[].prerequisites_eta_turns"], "tools": ["get_tech_civics", "get_city_production", "get_wonder_advisor", "get_empire_resources"], "note": "科技/市政/资源/地形/区域前置；能否开工以 get_city_production 的可见列表为准。"},
        {"fields": ["candidates[].coverage"], "tools": ["get_cities", "inspect_city", "get_wonder_advisor", "get_victory_progress", "get_great_people"], "note": "覆盖城市数与效果收益；胜利路线相关收益用 get_victory_progress 对照。"},
        {"fields": ["candidates[].alternatives"], "tools": ["get_city_production"], "note": "同城可建备选项目与成本。"},
        {"fields": ["candidates[].race.known_rivals"], "tools": ["get_diplomacy", "可见情报/截图"], "note": "只填能确认的对手进度；工具拿不到就留空，本工具会输出“未知”，不编造。"},
        {"fields": ["candidates[].failure"], "tools": ["规则/面板/实测经验"], "note": "已投入、被抢后可回收量、转产备选；没有数据就省略。"},
    ]

    result = {
        "city_count": city_count,
        "deadline_turns": _round(deadline),
        "candidates": analyses,
        "same_city_conflicts": same_city_conflicts,
        "recommendation": recommendation,
        "execution_steps": execution_steps,
        "recheck_triggers": recheck_triggers,
        "assumptions": assumptions,
        "unknowns": unknowns,
        "data_sources": data_sources,
    }
    summary = _wonder_summary(result)
    return {
        "ok": True,
        "tool": "advisor_wonder",
        "summary": summary,
        "result": result,
        "meta": {"version": ADVISOR_VERSION, "offline_calculator": True, "game_state_read": False, "api_used": False},
    }


def _wonder_summary(r: dict) -> str:
    lines: list[str] = []
    scope = []
    if r.get("city_count") is not None:
        scope.append(f"帝国城市数 {r['city_count']}")
    scope.append("期限 T+" + _fmt(r["deadline_turns"]) if r.get("deadline_turns") is not None else "未设期限")
    lines.append(f"【奇观投资顾问】候选 {len(r['candidates'])} 个｜" + "｜".join(scope))
    lines.append("口径：全部数字来自调用者提供的可见读数，确定性算术；不读取游戏，不预测胜负。")
    lines.append("")
    lines.append("一、结论")
    rec = r["recommendation"]
    lines.append(f"- {rec['label']}")
    lines.append(f"- 理由：{rec['reason']}")
    if rec["ranked_names"]:
        lines.append("- 可开工候选排序：" + " → ".join(f"{i + 1}. {n}" for i, n in enumerate(rec["ranked_names"])))
    for c in r["same_city_conflicts"]:
        lines.append(f"- 同城互斥：{c['city']} 同时列出 {'、'.join(c['candidates'])} —— {c['note']}")
    lines.append("")
    lines.append("二、候选对照")
    for a in r["candidates"]:
        if a["turns_conservative"] is not None:
            t_txt = f"约 {a['turns_basis']} 回合（保守口径；点估计 {a['turns_point']} 回合，保守 {a['turns_conservative']} 回合）"
        else:
            t_txt = f"约 {a['turns_basis']} 回合（点估计；未提供保守下限）"
        if a["completion_turn_estimate"] is not None:
            t_txt += f"，预计 T+{a['completion_turn_estimate']} 完成"
        else:
            t_txt += "，完成回合未知"
        pre = "已满足" if a["prerequisites_met"] else ("未满足（缺：" + "、".join(a["missing_prerequisites"] or ["未列明"]) + "）")
        cov = a["coverage"]
        if not cov["provided"]:
            cov_txt = "未提供覆盖数据"
        else:
            cov_txt = (f"{cov['covered_cities']} 城" + (f"（{_fmt(cov['share_pct'])}%）" if cov.get("share_pct") is not None else "")) if cov.get("covered_cities") is not None else "覆盖城市数未知"
            if cov.get("extra_yield_per_turn") is not None:
                cov_txt += f"，额外 {_fmt(cov['extra_yield_per_turn'])}/回合" + (f"（{cov['yield_type']}）" if cov.get("yield_type") else "")
        lines.append(f"- 「{a['name']}」（{a['city']}）：剩余 {_fmt(a['production_remaining'])} 锤 ÷ {_fmt(a['production_per_turn'])} 锤/回合 → {t_txt}｜前置：{pre}｜覆盖：{cov_txt}｜竞速：{a['race']['status_label']}｜结论：{a['verdict']}")
    lines.append("")
    lines.append("三、逐个明细")
    for a in r["candidates"]:
        lines.append(f"▸ {a['name']}（{a['city']}）")
        lines.append(f"  · 建造回合：剩余 {_fmt(a['production_remaining'])} 锤；点估计 {_fmt(a['turns_point_exact'])} 回合 → 向上取整 {a['turns_point']} 回合" + (f"；保守估计 {_fmt(a['turns_conservative'])} 回合（下限 {_fmt(a['production_per_turn_min'])} 锤/回合）" if a["turns_conservative"] is not None else "；未提供保守下限") + (f"；补齐前置 {a['start_ready_turn']} 回合后开工" if a["start_ready_turn"] else "") + (f"；预计 T+{a['completion_turn_estimate']} 完成" if a["completion_turn_estimate"] is not None else "；完成回合未知") + "。")
        if a["prerequisites_met"]:
            lines.append("  · 前置：已满足。")
        else:
            lines.append(f"  · 前置：未满足；缺失：{'、'.join(a['missing_prerequisites']) if a['missing_prerequisites'] else '未列明（未知）'}；补齐预计：{(_fmt(a['prerequisites_eta_turns']) + ' 回合') if a['prerequisites_eta_turns'] is not None else '未知'}。")
        cov = a["coverage"]
        if cov["provided"]:
            s = "  · 覆盖："
            s += f"{cov['covered_cities']} 座城市" if cov.get("covered_cities") is not None else "覆盖城市数未知"
            if cov.get("share_pct") is not None:
                s += f"（占 {_fmt(cov['share_pct'])}%）"
            if cov.get("effect_summary"):
                s += f"；效果：{cov['effect_summary']}"
            if cov.get("extra_yield_per_turn") is not None:
                c = cov["cumulative_extra_yield"]
                s += f"；额外产出 {_fmt(cov['extra_yield_per_turn'])}/回合" + (f"（{cov['yield_type']}）" if cov.get("yield_type") else "")
                s += f" → 建成后第 10 回合累计约 {_fmt(c['after_10_turns'])}，第 20 回合约 {_fmt(c['after_20_turns'])}（量级参照，不与锤同量纲）"
            lines.append(s + "。")
        else:
            lines.append("  · 覆盖：未提供覆盖数据 → 覆盖收益未知。")
        lines.append(f"  · 机会成本：{a['opportunity_cost_summary']}")
        rc = a["race"]
        lines.append(f"  · 竞速：{rc['status_label']}。{rc['detail']}")
        for u in rc["uncertainty"]:
            lines.append(f"    - {u}")
        lines.append(f"  · 失败分支：{a['failure']['plan']}")
        for n in a["notes"]:
            lines.append(f"  · 注：{n}")
    lines.append("")
    lines.append("四、执行步骤")
    for s in r["execution_steps"]:
        lines.append(s)
    lines.append("")
    lines.append("五、复查触发条件")
    for t in r["recheck_triggers"]:
        lines.append(f"- {t}")
    lines.append("")
    lines.append("六、关键假设")
    for a in r["assumptions"]:
        lines.append(f"- {a}")
    if r["unknowns"]:
        lines.append("未知与缺口（未编造）：")
        for u in r["unknowns"]:
            lines.append(f"- {u}")
    lines.append("")
    lines.append("七、数据来源（已有工具）")
    for src in r["data_sources"]:
        lines.append(f"- {'、'.join(src['fields'])} ← {' / '.join(src['tools'])}。{src['note']}")
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════════
# 三、宗教路线顾问 advisor_religion
# ══════════════════════════════════════════════════════════════════════════
RELIGION_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["player", "prophet"],
    "properties": {
        "constraints": {
            "type": "object",
            "description": "宗教路线约束（可选）：招募先知的时间期限。",
            "additionalProperties": False,
            "properties": {
                "deadline_turns": {"type": "number", "minimum": 0, "maximum": 999, "description": "希望在此相对回合数内招募到先知（T+0 为当前回合）；最快路径超过即视为超期。省略=不设期限。"},
            },
        },
        "player": {
            "type": "object",
            "description": "玩家文明/领袖的宗教资格与信仰读数（来自 get_religion_beliefs / get_civ_heritage / get_pantheon_beliefs）。",
            "additionalProperties": False,
            "required": ["can_found_religion"],
            "properties": {
                "civ_name": {"type": "string", "minLength": 1, "maxLength": 60, "description": "文明/领袖名（可选，仅用于展示，如“罗马/图拉真”）。"},
                "can_found_religion": {
                    "type": "boolean",
                    "description": "按本局规则/文明特色，我方当前是否被允许创立宗教（来自 get_religion_beliefs 的创教资格 + get_civ_heritage 的特色限制；如特色禁止大预言家则填 false）。",
                },
                "already_founded": {"type": "boolean", "description": "我方是否已经创立过宗教（来自 get_religion_beliefs / get_religion_spread）。默认 false；true 时不再有创立新宗教的选项。"},
                "guaranteed_prophet": {"type": "boolean", "description": "按文明/领袖特色，是否保底获得最后一位大预言家（例如“最后一位先知”类能力；仅在核对 get_civ_heritage / 特色面板后填 true）。默认 false。"},
                "restriction_notes": {
                    "type": "array",
                    "maxItems": 10,
                    "items": {"type": "string", "minLength": 1, "maxLength": 160},
                    "description": "特色限制/保底备注（来自 get_civ_heritage、信条面板等，逐条抄录；本工具原样展示，不做语义解析）。",
                },
                "faith_now": {"type": "number", "minimum": 0, "description": "当前信仰存量（来自 get_pantheon_beliefs / get_religion_beliefs / get_game_overview）。"},
                "faith_per_turn": {"type": "number", "minimum": 0, "description": "每回合信仰产出（来自 get_game_overview / get_religion_beliefs）。"},
            },
        },
        "prophet": {
            "type": "object",
            "description": "大预言家点数进度、先知名额与对手竞争读数（来自 get_great_people / get_game_overview）。",
            "additionalProperties": False,
            "required": ["our_points", "our_points_per_turn", "cost_points"],
            "properties": {
                "our_points": {"type": "number", "minimum": 0, "description": "我方当前大预言家点数（来自 get_great_people）。"},
                "our_points_per_turn": {"type": "number", "minimum": 0, "description": "我方当前每回合大预言家点数产出（来自 get_great_people / get_game_overview；没有产出填 0）。"},
                "cost_points": {"type": "number", "minimum": 0, "description": "招募当前这位大预言家所需的总点数（来自 get_great_people 的招募成本）。"},
                "patronize_faith_cost": {"type": "number", "minimum": 0, "description": "用信仰直接赞助/招募先知的报价（来自 get_great_people 的赞助费用；没有或未知则省略）。"},
                "remaining_prophets": {"type": "integer", "minimum": 0, "maximum": 100, "description": "全图剩余可招募的大预言家数量（含当前这位；来自 get_great_people / 伟人面板）。0 表示名额已尽。"},
                "rivals": {
                    "type": "array",
                    "maxItems": _MAX_RIVALS,
                    "description": "其他竞争先知玩家的可见进度（来自 get_great_people 的竞争栏 / 伟人面板）；不知道就省略，绝不填猜测值。",
                    "items": {
                        "type": "object",
                        "description": "一个对手的可见大预言家进度（不知道的字段省略）。",
                        "additionalProperties": False,
                        "required": ["name"],
                        "properties": {
                            "name": {"type": "string", "minLength": 1, "maxLength": 80, "description": "对手名（文明/玩家名）。"},
                            "points": {"type": "number", "minimum": 0, "description": "对手当前大预言家点数（来自 get_great_people）；未知省略。"},
                            "points_per_turn": {"type": "number", "minimum": 0, "description": "对手每回合大预言家点数（来自 get_great_people / 可见产出）；未知省略。"},
                        },
                    },
                },
            },
        },
        "fallback": {
            "type": "object",
            "additionalProperties": False,
            "description": "退出创教后的信仰去向数据（来自 get_pantheon_beliefs / get_religion_beliefs / get_cities）。省略=未评估 fallback。",
            "properties": {
                "pantheon_founded": {"type": "boolean", "description": "我方是否已立万神殿（来自 get_pantheon_beliefs）。"},
                "pantheon_faith_cost": {"type": "number", "minimum": 0, "description": "若尚未立万神殿，立万神殿所需信仰（来自 get_pantheon_beliefs 的报价/面板；未知省略）。"},
                "missionary_faith_cost": {"type": "number", "minimum": 0, "description": "购买一名传教士（或使徒）所需信仰（来自 get_religion_beliefs / 城市购买面板；未知省略）。"},
                "spread_targets": {"type": "integer", "minimum": 0, "maximum": 10000, "description": "值得优先传播的我方/目标城市数（来自 get_religion_spread）。"},
            },
        },
    },
}


def _semantic_religion(args: dict) -> list[dict]:
    # 字段之间没有必须互斥的硬约束；限制类判断（能否创教、保底）都留给业务层输出解释。
    return []


def _run_religion(args: dict) -> dict:
    player = args["player"]
    pr = args["prophet"]
    fb = args.get("fallback") or {}
    cons = args.get("constraints") or {}
    deadline = cons.get("deadline_turns")

    civ_name = player.get("civ_name")
    can_found_flag = bool(player["can_found_religion"])
    already = bool(player.get("already_founded", False))
    guaranteed = bool(player.get("guaranteed_prophet", False))
    notes_in = list(player.get("restriction_notes") or [])
    effective_can_found = can_found_flag and not already

    faith_now = player.get("faith_now")
    faith_rate = player.get("faith_per_turn")
    faith_now_f = float(faith_now) if faith_now is not None else None
    faith_rate_f = float(faith_rate) if faith_rate is not None else None

    our = float(pr["our_points"])
    cost = float(pr["cost_points"])
    rate = float(pr["our_points_per_turn"])
    needed = max(0.0, cost - our)

    # ── 自然点数路径 ─────────────────────────────────────────────────
    if needed <= 1e-9:
        natural_turns: int | None = 0
        natural_reason: str | None = None
    elif rate > 0:
        natural_turns = _ceil_turn(needed / rate)
        natural_reason = None
    else:
        natural_turns = None
        natural_reason = "每回合点数产出为 0 且当前点数未达成本：自然积累永远无法招募"

    # ── 信仰赞助路径 ─────────────────────────────────────────────────
    pat = pr.get("patronize_faith_cost")
    pat_f = float(pat) if pat is not None else None
    faith_needed: float | None = None
    faith_turns: int | None = None
    faith_avail = False
    faith_reason: str | None = None
    if pat_f is None:
        faith_reason = "未提供 patronize_faith_cost（信仰赞助先知的报价）"
    elif faith_now_f is None:
        faith_reason = "未提供 faith_now（当前信仰存量）"
    else:
        faith_needed = max(0.0, pat_f - faith_now_f)
        if faith_needed <= 1e-9:
            faith_turns = 0
            faith_avail = True
        elif faith_rate_f is not None and faith_rate_f > 0:
            faith_turns = _ceil_turn(faith_needed / faith_rate_f)
            faith_avail = True
        elif faith_rate_f is None:
            faith_reason = "已给赞助报价，但未提供 faith_per_turn（每回合信仰）"
        else:
            faith_reason = "每回合信仰产出为 0，按当前读数攒不够赞助费"

    timed = [(t, k) for t, k in ((natural_turns, "natural"), (faith_turns, "patronize")) if t is not None]
    if timed:
        best_turns: int | None = min(t for t, _ in timed)
        best_paths = [k for t, k in timed if t == best_turns]
        best_path = "natural" if "natural" in best_paths else "patronize"
    else:
        best_turns = None
        best_paths = []
        best_path = None

    # ── 对手 ─────────────────────────────────────────────────────────
    rivals: list[dict] = []
    for r in pr.get("rivals") or []:
        pts = r.get("points")
        rrate = r.get("points_per_turn")
        item: dict[str, Any] = {
            "name": r["name"],
            "points": _round(pts),
            "points_per_turn": _round(rrate),
            "turns_to_recruit": None,
            "known": False,
            "reason": None,
        }
        if pts is None:
            item["reason"] = "未提供对手当前点数 points"
        else:
            need = max(0.0, cost - float(pts))
            if need <= 1e-9:
                item["turns_to_recruit"] = 0
                item["known"] = True
            elif rrate is not None and float(rrate) > 0:
                item["turns_to_recruit"] = _ceil_turn(need / float(rrate))
                item["known"] = True
            elif rrate is None:
                item["reason"] = "未提供对手每回合点数 points_per_turn"
            else:
                item["reason"] = "对手每回合点数为 0，按当前读数无法自然招募"
        rivals.append(item)

    R = pr.get("remaining_prophets")
    known_rivals = [r for r in rivals if r["known"]]
    unknown_rivals = [r["name"] for r in rivals if not r["known"]]
    ahead: list[dict] = []
    tied: list[dict] = []
    if best_turns is not None:
        ahead = [r for r in known_rivals if r["turns_to_recruit"] < best_turns]
        tied = [r for r in known_rivals if r["turns_to_recruit"] == best_turns]

    # ── 竞争判断 ─────────────────────────────────────────────────────
    if not effective_can_found:
        race_status = "blocked"
    elif R == 0:
        race_status = "no_prophets"
    elif guaranteed and R == 1:
        race_status = "guaranteed"
    elif best_turns is None:
        race_status = "no_path"
    elif R is not None and known_rivals:
        if len(ahead) >= R:
            race_status = "trailing"
        elif len(ahead) + len(tied) >= R:
            race_status = "critical"
        else:
            race_status = "leading"
    else:
        race_status = "unknown"

    def _rival_brief(r: dict) -> str:
        return f"{r['name']}（{r['turns_to_recruit']} 回合）"

    if race_status == "blocked":
        race_label = "不可创教（特色/规则限制）"
        if already and not can_found_flag:
            race_detail = "already_founded=true 且 can_found_religion=false：我方已创教/受规则限制，不能通过先知名额再创宗教。"
        elif already:
            race_detail = "already_founded=true：我方本局已创过宗教，不再有创立新宗教的选项。"
        else:
            race_detail = "can_found_religion=false：按当前文明/领袖特色或规则，我方不能创立宗教（例如特色禁止获得大预言家）。"
    elif race_status == "no_prophets":
        race_label = "名额已尽（剩余先知 0）"
        race_detail = "remaining_prophets=0：本局已无可招募的大预言家，任何点数/信仰投入都不能再创教。"
    elif race_status == "guaranteed":
        race_label = "特色保底（剩余先知 1，按特色归属我方）"
        race_detail = "guaranteed_prophet=true 且 remaining_prophets=1：按该特色，最后一位先知保底归我方 → 不需要用信仰或点数去抢；仍须用 get_great_people 复查是否已可招募/获得并激活。"
    elif race_status == "no_path":
        race_label = "无可行点数路径（自然与信仰赞助都不可行）"
        race_detail = "；".join(x for x in [natural_reason, faith_reason] if x) + "。"
    elif race_status == "trailing":
        race_label = f"落后：按已知读数名额会被先抢完（剩 {R} 位，{len(ahead)} 位对手更快）"
        race_detail = (
            f"我方最快需 {best_turns} 回合；按已知读数有 {len(ahead)} 位对手会在我们之前招募（"
            + "、".join(_rival_brief(r) for r in ahead)
            + f"），而剩余名额只有 {R} 位 → 名额会在我们之前被抢完；若这些读数准确，创教不可行，应退出创教竞赛。"
        )
    elif race_status == "critical":
        race_label = f"临界：同回合竞争者存在，先后手未知（剩 {R} 位）"
        race_detail = (
            f"我方最快 {best_turns} 回合；{len(ahead)} 位对手更快"
            + (f"（{'、'.join(_rival_brief(r) for r in ahead)}）" if ahead else "")
            + f"，另有 {len(tied)} 位同回合（{'、'.join(_rival_brief(r) for r in tied)}）；剩余名额 {R} 位 → 同回合结算先后未知，属临界。"
        )
    elif race_status == "leading":
        race_label = f"领先（按已知读数；剩 {R} 位，已知对手无人在我们之前，另有 {len(tied)} 位同回合）"
        race_detail = (
            f"我方最快 {best_turns} 回合；剩余名额 {R} 位；已知对手中比我们快的 {len(ahead)} 位、同回合的 {len(tied)} 位"
            + (f"（{'、'.join(_rival_brief(r) for r in tied)}）" if tied else "")
            + "；名额仍有余量。仍可能有未知对手或对手加速，不能当作保证。"
        )
    else:
        race_label = "竞争未知（不能判断领先或落后）"
        chunks = []
        if R is None:
            chunks.append("未提供剩余先知名额 remaining_prophets")
        if not known_rivals:
            chunks.append("没有可估算的对手回合数（rivals 为空或数据不全）")
        else:
            chunks.append(
                "按已知读数，我方最快 "
                + (f"{best_turns} 回合" if best_turns is not None else "未知（无可行路径）")
                + "；已知对手："
                + "、".join(
                    f"{r['name']} {r['turns_to_recruit']} 回合" if r["known"] else f"{r['name']} 未知（{r['reason']}）" for r in rivals
                )
            )
        race_detail = "；".join(chunks) + "。竞争未知，不能假设稳拿。"

    notes: list[str] = []
    if guaranteed and R is not None and R > 1:
        notes.append(f"已标记 guaranteed_prophet=true，但 remaining_prophets={R}（>1）：保底通常只在仅剩最后一位（R=1）时触发；当前仍要按常规竞争评估，不要把保底当成现在就能拿。")
    if guaranteed and R is None:
        notes.append("已标记 guaranteed_prophet=true，但未提供 remaining_prophets：无法确认是否已到保底触发点（通常仅剩 1 位时）。")

    # ── 特色与规则限制 ───────────────────────────────────────────────
    restriction_summary: list[str] = []
    if civ_name:
        restriction_summary.append(f"文明/领袖：{civ_name}")
    restriction_summary.append("可创教（输入）：" + ("是" if can_found_flag else "否"))
    restriction_summary.append("已创教（输入）：" + ("是" if already else "否"))
    restriction_summary.append("特色保底（输入）：" + ("是" if guaranteed else "否"))
    if not effective_can_found:
        restriction_summary.append("有效结论：当前不能创立宗教（受特色/规则限制或已创教）")
    for n in notes:
        restriction_summary.append(n)
    restrictions = {
        "civ_name": civ_name,
        "can_found_religion": can_found_flag,
        "already_founded": already,
        "guaranteed_prophet": guaranteed,
        "effective_can_found": effective_can_found,
        "notes": notes_in + notes,
        "summary": restriction_summary,
    }

    # ── Fallback 估算 ────────────────────────────────────────────────
    def _faith_eta(c: Any) -> int | None:
        if c is None or faith_now_f is None:
            return None
        need = max(0.0, float(c) - faith_now_f)
        if need <= 1e-9:
            return 0
        if faith_rate_f is not None and faith_rate_f > 0:
            return _ceil_turn(need / faith_rate_f)
        return None

    fallback_texts: list[str] = []
    pantheon_info: dict[str, Any] = {
        "founded": fb.get("pantheon_founded"),
        "faith_cost": _round(fb.get("pantheon_faith_cost")),
        "turns_to_afford": None,
    }
    missionary_info: dict[str, Any] = {"faith_cost": _round(fb.get("missionary_faith_cost")), "turns_to_afford": None}

    if not fb:
        fallback_texts.append("未提供 fallback 数据：退出创教后的信仰去向未评估（用 get_pantheon_beliefs / get_religion_beliefs 核对万神殿与传教花费）。")
    else:
        pf = fb.get("pantheon_founded")
        pcost = fb.get("pantheon_faith_cost")
        if pf is True:
            pantheon_info["turns_to_afford"] = 0
            fallback_texts.append("万神殿：已立，无需再为万神殿存信仰。")
        elif pcost is None:
            fallback_texts.append("万神殿：未提供花费（pantheon_faith_cost）或立教状态，无法估算；用 get_pantheon_beliefs 核对。")
        elif faith_now_f is None:
            fallback_texts.append(f"万神殿：需 {_fmt(pcost)} 信仰，但未提供 faith_now，无法估算还需几回合。")
        else:
            eta = _faith_eta(pcost)
            pantheon_info["turns_to_afford"] = eta
            state_txt = "尚未立（按输入）" if pf is False else "状态未知（输入未给 pantheon_founded）"
            if eta == 0:
                fallback_texts.append(f"万神殿：{state_txt}，需 {_fmt(pcost)} 信仰；现有 {_fmt(faith_now_f)} 已足够 → 满足条件时本回合即可立（用 get_pantheon_beliefs / choose_pantheon 执行）。")
            elif eta is not None:
                fallback_texts.append(
                    f"万神殿：{state_txt}，需 {_fmt(pcost)} 信仰；现有 {_fmt(faith_now_f)}、每回合 {_fmt(faith_rate_f)} → 约 {eta} 回合可立。"
                )
            else:
                fallback_texts.append(f"万神殿：{state_txt}，需 {_fmt(pcost)} 信仰，现有 {_fmt(faith_now_f)}，但每回合信仰产出不足/未知 → 无法估算回合。")

        mcost = fb.get("missionary_faith_cost")
        if mcost is not None:
            if faith_now_f is None:
                fallback_texts.append(f"传教士/使徒：单价 {_fmt(mcost)} 信仰，但未提供 faith_now，无法估算。")
            else:
                eta_m = _faith_eta(mcost)
                missionary_info["turns_to_afford"] = eta_m
                targets_txt = f"，可先服务 {fb.get('spread_targets')} 个目标城市" if fb.get("spread_targets") is not None else ""
                if eta_m == 0:
                    fallback_texts.append(f"传教士/使徒：单价 {_fmt(mcost)} 信仰；现有 {_fmt(faith_now_f)} 已足够，满足购买条件时本回合即可购买 1 个{targets_txt}。")
                elif eta_m is not None:
                    fallback_texts.append(f"传教士/使徒：单价 {_fmt(mcost)} 信仰；现有 {_fmt(faith_now_f)}、每回合 {_fmt(faith_rate_f)} → 约 {eta_m} 回合可购买 1 个{targets_txt}。")
                else:
                    fallback_texts.append(f"传教士/使徒：单价 {_fmt(mcost)} 信仰，现有 {_fmt(faith_now_f)}，但每回合信仰产出不足/未知 → 无法估算回合。")
        elif fb.get("spread_targets") is not None:
            fallback_texts.append(f"传播目标：已列 {fb.get('spread_targets')} 座优先城市（未提供传教士花费，未估算购买回合）。")
    fallback_info = {"provided": bool(fb), "pantheon": pantheon_info, "missionary": missionary_info, "texts": fallback_texts}

    # ── 路径对照 ─────────────────────────────────────────────────────
    def _path_viable(turns: int | None) -> bool:
        return turns is not None and effective_can_found and R != 0 and race_status not in ("trailing",)

    natural_viable = _path_viable(natural_turns)
    faith_viable = _path_viable(faith_turns)
    options = [
        {
            "id": "natural",
            "name": "自然累积大预言家点 → 招募先知 → 创教",
            "feasible": natural_viable,
            "eta_turns": natural_turns,
            "detail": (
                f"还差 {_fmt(needed)} 点，每回合 +{_fmt(rate)} → 约 {natural_turns} 回合。"
                if natural_turns is not None
                else f"不可行：{natural_reason}。"
            ),
        },
        {
            "id": "patronize",
            "name": "用信仰赞助/招募先知 → 创教",
            "feasible": faith_viable,
            "eta_turns": faith_turns,
            "detail": (
                f"赞助报价 {_fmt(pat_f)} 信仰，现有 {_fmt(faith_now_f)} → 还差 {_fmt(faith_needed)}，每回合 +{_fmt(faith_rate_f)} → 约 {faith_turns} 回合。"
                if faith_turns is not None
                else f"不可行/未知：{faith_reason}。"
            ),
        },
        {
            "id": "fallback_pantheon",
            "name": "退出创教竞赛 → 立万神殿 / 传播现有宗教",
            "feasible": True,
            "eta_turns": pantheon_info.get("turns_to_afford"),
            "detail": "把信仰与产能转向万神殿或传教。" + " ".join(fallback_texts),
        },
        {
            "id": "exit_religion",
            "name": "退出宗教投入 → 信仰改作他用 / 专注其他胜利路线",
            "feasible": True,
            "eta_turns": None,
            "detail": "不再为抢先知投入信仰或产能；信仰留给后续用途，战略重心转向当前胜利路线（用 get_victory_progress 核对）。",
        },
    ]

    # ── 推荐 ─────────────────────────────────────────────────────────
    stoploss: dict[str, Any] | None = None
    if race_status == "guaranteed":
        if natural_turns == 0 or faith_turns == 0:
            rec_choice = "natural" if natural_turns == 0 else "patronize"
            rec_label = "本回合即可招募先知（且享有特色保底）：立即执行招募，再选信条创教"
            rec_reason = ("我方点数已达招募成本" if natural_turns == 0 else "信仰已足够赞助") + "；剩余先知 1 位且特色保底归我方。先拿到手再谈创教信条。"
            rec_base = "guaranteed_ready"
        else:
            rec_choice = "guaranteed"
            rec_label = "按特色保底：最后一位先知归我方，保持点数/特色流程并复查；不要把信仰浪费在抢点上"
            rec_reason = race_detail + (f" 另：我方点数路径约 {natural_turns} 回合；" if natural_turns is not None else "")
            if deadline is not None and best_turns is not None and best_turns > float(deadline) + 1e-9:
                rec_reason += f" 注意：点数/赞助路径约需 {best_turns} 回合，超过期限 T+{_fmt(deadline)}；保底触发时点取决于其他文明招募速度（未知），不要把“已超期”当作稳拿。"
            rec_base = "guaranteed"
    elif not effective_can_found:
        rec_choice = "fallback"
        rec_label = "不能创教：退出创教路线，转向万神殿 / 传播现有宗教（或把信仰改作他用）"
        rec_reason = race_detail + " 继续为创教投入点数或信仰不会产生第二宗教。"
        rec_base = "blocked"
    elif R == 0:
        rec_choice = "fallback"
        rec_label = "先知名额已尽：退出创教竞赛，转向万神殿 / 传播现有宗教（或把信仰改作他用）"
        rec_reason = race_detail
        rec_base = "no_prophets"
    elif race_status == "trailing":
        rec_choice = "fallback"
        rec_label = "按已知读数会被抢完：建议退出创教竞赛，转向万神殿 / 传播（或先用新读数核实对手进度）"
        rec_reason = race_detail
        rec_base = "trailing"
    elif best_turns is None:
        rec_choice = "fallback"
        rec_label = "无可行的创教路径：退出创教竞赛，转向万神殿 / 传播现有宗教"
        rec_reason = race_detail
        rec_base = "no_path"
    elif deadline is not None and best_turns > float(deadline) + 1e-9:
        rec_choice = "fallback"
        rec_label = "最快路径也超出期限：退出创教竞赛，转向万神殿 / 传播现有宗教"
        rec_reason = f"最快路径需 {best_turns} 回合，超过期限 T+{_fmt(deadline)}（自然：{('约 ' + str(natural_turns) + ' 回合') if natural_turns is not None else '不可行'}；信仰赞助：{('约 ' + str(faith_turns) + ' 回合') if faith_turns is not None else '不可行/未知'}）。"
        rec_base = "overdue"
    elif best_turns == 0:
        rec_choice = "natural" if natural_turns == 0 else "patronize"
        rec_label = "本回合即可招募先知：立即执行招募，再选信条创教（先拿到手再谈后续）"
        rec_reason = (
            ("我方点数已达招募成本" if natural_turns == 0 else "信仰已足够赞助（patronize_faith_cost ≤ faith_now）")
            + "。招募后回读大预言家单位/剩余先知；若同回合也有对手可招募，先手在行动顺序，不要等下一回合。"
        )
        rec_base = "ready_now"
    else:
        path = best_path or "natural"
        path_name = "自然累积点数 → 招募" if path == "natural" else "信仰赞助招募"
        rec_choice = path
        stoploss_turn = min(best_turns, 3)
        if path == "natural":
            target_pts = min(cost, our + rate * stoploss_turn)
            stoploss = {"check_after_turns": stoploss_turn, "path": "natural", "target_points": _round(target_pts)}
            stoploss_txt = f"若 {stoploss_turn} 回合后我方点数仍未达到约 {_fmt(target_pts)}（按每回合 +{_fmt(rate)} 外推）"
        else:
            target_faith = min(pat_f or 0.0, (faith_now_f or 0.0) + (faith_rate_f or 0.0) * stoploss_turn)
            stoploss = {"check_after_turns": stoploss_turn, "path": "patronize", "target_faith": _round(target_faith)}
            stoploss_txt = f"若 {stoploss_turn} 回合后我方信仰仍未达到约 {_fmt(target_faith)}（按每回合 +{_fmt(faith_rate_f)} 外推）"
        if race_status == "leading":
            rec_label = f"推荐：按最快路径（{path_name}，约 {best_turns} 回合）推进；领先仅是按已知读数"
            rec_reason = race_detail + f" 止损复查：{stoploss_txt}，或任一对手进度超出预期 → 立即重算并准备退出。"
            rec_base = "leading"
        elif race_status == "critical":
            rec_label = f"临界可尝试：按最快路径（{path_name}，约 {best_turns} 回合），但必须设止损"
            rec_reason = race_detail + f" 止损复查：{stoploss_txt}，或对手先招募 → 立即退出创教、转万神殿/传播。"
            rec_base = "critical"
        else:
            rec_label = f"竞争未知：可尝试最快路径（{path_name}，约 {best_turns} 回合），但不得当作稳拿，必须设止损"
            rec_reason = race_detail + f" 止损复查：{stoploss_txt}，或任何对手先招募/剩余先知减少 → 立即退出创教、转万神殿/传播。"
            rec_base = "unknown"

    recommendation = {
        "choice": rec_choice,
        "label": rec_label,
        "reason": rec_reason,
        "basis": rec_base,
        "stoploss": stoploss,
    }

    # ── 退出触发条件 ─────────────────────────────────────────────────
    exit_triggers: list[str] = []
    if R is not None:
        exit_triggers.append(f"剩余可招募先知减少到 0（当前 {R} 位）→ 创教永久关闭，立即退出创教竞赛并转向万神殿 / 传播（用 get_great_people / get_religion_beliefs 复查）。")
    else:
        exit_triggers.append("若 get_great_people 显示剩余可招募先知为 0（名额被抢完）→ 创教永久关闭，立即退出创教竞赛并转向万神殿 / 传播。")
    if race_status in ("leading", "critical", "unknown") and stoploss is not None:
        if stoploss["path"] == "natural":
            exit_triggers.append(f"止损线（经验规则，非游戏规则）：{stoploss['check_after_turns']} 回合后点数未达约 {_fmt(stoploss['target_points'])}，或期间任一对手先招募/回合进度快于本次读数 → 视为竞速失败，退出创教，把信仰转向 fallback。")
        else:
            exit_triggers.append(f"止损线（经验规则，非游戏规则）：{stoploss['check_after_turns']} 回合后信仰未达约 {_fmt(stoploss['target_faith'])}，或期间任一对手先招募/回合进度快于本次读数 → 视为竞速失败，退出创教，把信仰转向 fallback。")
    elif race_status in ("leading", "critical", "unknown"):
        exit_triggers.append("任一对手先招募先知、或对手点数/每回合进度快于本次读数（使其回合数 < 我方）→ 立即重新调用本工具；若对手已抢走名额 → 退出创教。")
    if effective_can_found and R != 0 and race_status not in ("guaranteed",):
        exit_triggers.append("我方大预言家每回合点数被改配/下降（圣地被占、专家或政策变动等）→ 若新的预计回合数超过竞争线或止损点 → 停止继续投入，转 fallback。")
    if guaranteed:
        exit_triggers.append("特色保底成立时不要为抢点浪费信仰；若 remaining_prophets 仍 > 1 且对手抢速快，用 get_great_people 复查名额进度；只有 R 降到 1 才进入保底触发点。")
    exit_triggers.append("一旦我方已招募到先知或已创教成功 → 本场景结束，停止再为创教投入；转入创教/选信条/传播与防守（用 get_religion_beliefs / get_religion_spread 复查）。")
    exit_triggers.append("若可选的宗教类型/信条已被他国抢走，或期限已到仍未拿到先知 → 退出创教竞赛，执行 fallback 或把信仰改作他用。")

    # ── 执行步骤 / 复查触发条件 ───────────────────────────────────────
    execution_steps: list[str] = [
        "1) 核对输入：get_great_people 读大预言家的招募成本、我方当前点数与每回合产出、剩余可招募数量及对手竞争进度；get_religion_beliefs 核对是否可创教与可选宗教/信条；get_pantheon_beliefs 读信仰存量、每回合产出与万神殿状态；get_civ_heritage 核对特色限制/保底；get_game_overview 读信仰总量；get_cities / inspect_city 核对圣地与专家产出；get_victory_progress 看宗教胜利进度。任一项与输入不符 → 用新读数重新调用本工具。",
    ]
    if rec_choice in ("natural", "patronize", "guaranteed"):
        execution_steps.append(
            "2) 取得先知：若 our_points ≥ cost_points → 立即用 recruit_great_person（individual_id 取自 get_great_people；按当前会话可用的伟人入口）招募，不要把“本回合可拿”拖到下一回合；若走信仰赞助且 faith_now ≥ patronize_faith_cost → 用 patronize_great_person（individual_id 同上，yield_type 按报价选 YIELD_FAITH / YIELD_GOLD）立即招募。若尚未达线 → 按推荐路径积累并保护点数/信仰来源，期间不做无关的大额信仰支出。"
        )
        execution_steps.append(
            "3) 用先知创教：把先知单位移到圣地区域，按当前会话可用的单位操作激活（unit_action 的对应宗教激活操作或游戏内按钮）；随后用 found_religion 选择宗教类型、追随者信条与创立者信条（先用 get_religion_beliefs 确认可选列表）。完成后回读宗教状态与信条。"
        )
        execution_steps.append("4) 创教后：用 get_religion_spread 找传播目标，按需购买传教士/使徒并防守圣地；同时用 get_victory_progress 复查胜利路线。")
    else:
        execution_steps.append(
            "2) 退出创教投入：停止为抢先知而加派产能/信仰；若尚未立万神殿且信仰够，用 choose_pantheon（信念取自 get_pantheon_beliefs）立万神殿；若有已创宗教，用 get_religion_spread 找目标城市，购买传教士/使徒传播（信仰价格取自 get_religion_beliefs / 城市购买面板）。"
        )
        execution_steps.append("3) 重新配置：把原本准备投入创教的产能/信仰转向当前胜利路线（用 get_victory_progress 与政策面板核对），并把退出决定记入后续复查。")
    execution_steps.append("5) 任一“退出触发条件”成立 → 立即停止创教投入，执行 fallback（立万神殿 / 传播现有宗教）或把信仰改作他用，并用新读数重算。")

    recheck_triggers = [
        "每回合用 get_great_people 回读大预言家的当前成本、我方点数与每回合进度、剩余可招募数量、对手进度；任一变化 → 用新读数重新调用本工具。",
        "用 get_religion_beliefs / get_pantheon_beliefs 复核是否仍可创教、可选宗教与信条、信仰存量与每回合产出；信仰花费或信条变化 → 重算。",
        "用 get_civ_heritage 复核特色限制/保底（如禁止大预言家、最后一位先知等）；特色、模组或规则集变化 → 重算。",
        "出现新的对手加入先知竞争、对手完成招募或剩余先知减少 → 立即重算。",
        "我方圣地被攻占、专家改配、政策或城市产出变化导致每回合点数/信仰变化 → 重算。",
        "我方点数达成本回合可招募（our_points ≥ cost_points）或信仰足够赞助 → 先执行招募并回读，不要等下一回合。",
    ]

    assumptions = [
        "所有数字均为调用者提供的玩家可见读数；本工具不读取游戏、不联网、不写台账，也不验证输入真伪。",
        "自然招募回合 = ceil(max(0, cost_points − our_points) ÷ our_points_per_turn)；点数已达成本记 0 回合（本回合即可招募）；每回合产出为 0 且未达成本 → 永远无法自然招募。",
        "信仰赞助回合 = ceil(max(0, patronize_faith_cost − faith_now) ÷ faith_per_turn)；够付记 0 回合（本回合可赞助）；这是“攒够钱立即赞助”的外推，期间对手仍可能抢走先知。",
        "对手回合按同一 cost_points 估算：ceil(max(0, cost_points − rival.points) ÷ rival.points_per_turn)，前提是对手点数与每回合产出都已知；缺少任一数据即视为该对手未知，绝不编造。",
        "剩余先知名额比较：已知比我们更早招募的对手数 ≥ remaining_prophets → 落后（名额会被先抢完）；加上与我们同回合的对手数 ≥ remaining_prophets → 临界（同回合先后手未知）；否则领先。该比较只对“已知”对手成立，未知对手可能改变结论。",
        "guaranteed_prophet=true 仅在 remaining_prophets=1 时按“特色保底归属我方”处理（输入标记，具体效果以该特色规则为准）；R>1 时仍按常规竞争评估。",
        "止损/复查回合（min(最快回合, 3)）是顾问经验规则，不是游戏规则；可在输出中查看具体目标值并自行调整。",
        "不预测胜负，也不做随机模拟；“领先/落后/临界/未知”只是基于当前已知读数与名额的确定性对照。",
    ]

    data_sources = [
        {"fields": ["prophet.our_points", "prophet.our_points_per_turn", "prophet.cost_points", "prophet.patronize_faith_cost", "prophet.remaining_prophets"], "tools": ["get_great_people", "get_game_overview", "get_gp_advisor"], "note": "大预言家点数、每回合产出、招募成本、赞助报价与剩余数量；以当前回合 get_great_people 的玩家可见输出为准。"},
        {"fields": ["prophet.rivals[]"], "tools": ["get_great_people", "伟人面板/竞争栏"], "note": "对手点数与每回合进度；工具拿不到就留空，本工具会标为未知，不编造。"},
        {"fields": ["player.can_found_religion", "player.already_founded", "player.guaranteed_prophet", "player.restriction_notes"], "tools": ["get_religion_beliefs", "get_civ_heritage", "get_pantheon_beliefs"], "note": "创教资格、是否已创教、特色禁止/保底（如禁止大预言家、最后一位先知）。"},
        {"fields": ["player.faith_now", "player.faith_per_turn", "fallback.pantheon_faith_cost", "fallback.missionary_faith_cost"], "tools": ["get_pantheon_beliefs", "get_religion_beliefs", "get_game_overview", "get_cities"], "note": "信仰存量、每回合产出、万神殿与传教士/使徒的信仰花费。"},
        {"fields": ["fallback.spread_targets"], "tools": ["get_religion_spread", "get_victory_progress"], "note": "传播目标城市与宗教胜利进度。"},
    ]

    result = {
        "player": {
            "civ_name": civ_name,
            "can_found_religion": can_found_flag,
            "already_founded": already,
            "guaranteed_prophet": guaranteed,
            "restriction_notes": notes_in,
        },
        "deadline_turns": _round(deadline),
        "point_progress": {
            "our_points": _round(our),
            "cost_points": _round(cost),
            "points_needed": _round(needed),
            "our_points_per_turn": _round(rate),
            "natural_turns": natural_turns,
            "natural_reason": natural_reason,
            "patronize_faith_cost": _round(pat_f),
            "faith_now": _round(faith_now_f),
            "faith_per_turn": _round(faith_rate_f),
            "faith_needed": _round(faith_needed),
            "faith_turns": faith_turns,
            "faith_available": faith_avail,
            "faith_reason": faith_reason,
            "best_turns": best_turns,
            "best_path": best_path,
            "best_paths": best_paths,
        },
        "prophet_race": {
            "remaining_prophets": R,
            "our_turns_used": best_turns,
            "rivals": rivals,
            "known_rival_count": len(known_rivals),
            "unknown_rivals": unknown_rivals,
            "rivals_ahead": [r["name"] for r in ahead],
            "rivals_tied": [r["name"] for r in tied],
            "status": race_status,
            "status_label": race_label,
            "detail": race_detail,
        },
        "restrictions": restrictions,
        "fallback": fallback_info,
        "options": options,
        "recommendation": recommendation,
        "exit_triggers": exit_triggers,
        "execution_steps": execution_steps,
        "recheck_triggers": recheck_triggers,
        "assumptions": assumptions,
        "data_sources": data_sources,
    }
    summary = _religion_summary(result)
    return {
        "ok": True,
        "tool": "advisor_religion",
        "summary": summary,
        "result": result,
        "meta": {"version": ADVISOR_VERSION, "offline_calculator": True, "game_state_read": False, "api_used": False},
    }


def _religion_summary(r: dict) -> str:
    lines: list[str] = []
    player = r["player"]
    who = player.get("civ_name") or "未填文明名"
    lines.append(f"【宗教路线顾问】{who}｜可创教（输入）：{_fmt(player['can_found_religion'])}｜已创教：{_fmt(player['already_founded'])}｜特色保底：{_fmt(player['guaranteed_prophet'])}")
    lines.append("口径：全部数字来自调用者提供的可见读数，确定性算术；不读取游戏，不预测胜负。")
    lines.append("")
    lines.append("一、结论")
    rec = r["recommendation"]
    lines.append(f"- {rec['label']}")
    lines.append(f"- 理由：{rec['reason']}")
    lines.append("")
    lines.append("二、实际点数进度")
    pp = r["point_progress"]
    lines.append(f"- 大预言家点数：已有 {_fmt(pp['our_points'])} / 成本 {_fmt(pp['cost_points'])} → 还差 {_fmt(pp['points_needed'])}；每回合 +{_fmt(pp['our_points_per_turn'])} → " + (f"自然招募约 {pp['natural_turns']} 回合（T+{pp['natural_turns']}）。" if pp["natural_turns"] is not None else f"自然路径不可行（{pp['natural_reason']}）。"))
    if pp["patronize_faith_cost"] is not None:
        s = f"- 信仰赞助：报价 {_fmt(pp['patronize_faith_cost'])} 信仰；现有 {_fmt(pp['faith_now'])}，每回合 +{_fmt(pp['faith_per_turn'])}"
        if pp["faith_needed"] is not None:
            s += f" → 还差 {_fmt(pp['faith_needed'])} 信仰"
        if pp["faith_turns"] is not None:
            s += f" → 约 {pp['faith_turns']} 回合可赞助（T+{pp['faith_turns']}）。"
        else:
            s += f" → 无法估算回合（{pp['faith_reason']}）。"
        lines.append(s)
    else:
        lines.append(f"- 信仰赞助：未评估（{pp['faith_reason']}）。")
    if pp["best_turns"] is not None:
        lines.append(f"- 最快创教路径：{'自然累积' if pp['best_path'] == 'natural' else '信仰赞助'}，约 {pp['best_turns']} 回合（T+{pp['best_turns']}）。")
    else:
        lines.append("- 最快创教路径：无（自然与信仰赞助都不可行/未知）。")
    lines.append("")
    lines.append("三、剩余先知与对手竞争")
    race = r["prophet_race"]
    lines.append(f"- 剩余可招募先知（remaining_prophets）：{('未知' if race['remaining_prophets'] is None else str(race['remaining_prophets']) + ' 位')}。")
    if race["rivals"]:
        for rv in race["rivals"]:
            if rv["known"]:
                lines.append(f"  · 对手「{rv['name']}」：点数 {_fmt(rv['points'])}，每回合 +{_fmt(rv['points_per_turn'])} → 预计 {rv['turns_to_recruit']} 回合招募（按同一成本 {_fmt(pp['cost_points'])} 估算）。")
            else:
                lines.append(f"  · 对手「{rv['name']}」：未知（{rv['reason']}）——不参与竞争判断，也不假设其不存在。")
    else:
        lines.append("  · 未提供任何对手进度（rivals 为空）→ 对手竞争未知，不假设稳拿。")
    lines.append(f"- 竞争判断：{race['status_label']}")
    lines.append(f"  {race['detail']}")
    lines.append("")
    lines.append("四、特色与规则限制")
    for s in r["restrictions"]["summary"]:
        lines.append(f"- {s}")
    if r["restrictions"]["notes"]:
        lines.append("- 备注原文：" + "；".join(r["restrictions"]["notes"]))
    lines.append("")
    lines.append("五、退出后的信仰去向（fallback）")
    for t in r["fallback"]["texts"]:
        lines.append(f"- {t}")
    lines.append("")
    lines.append("六、路径对照")
    for o in r["options"]:
        lines.append(f"- [{('可行' if o['feasible'] else '不可行/暂不可行')}] {o['name']}" + (f"（约 {o['eta_turns']} 回合）" if o.get("eta_turns") is not None else "") + f"：{o['detail']}")
    lines.append("")
    lines.append("七、退出触发条件")
    for t in r["exit_triggers"]:
        lines.append(f"- {t}")
    lines.append("")
    lines.append("八、执行步骤")
    for s in r["execution_steps"]:
        lines.append(s)
    lines.append("")
    lines.append("九、复查触发条件")
    for t in r["recheck_triggers"]:
        lines.append(f"- {t}")
    lines.append("")
    lines.append("十、关键假设")
    for a in r["assumptions"]:
        lines.append(f"- {a}")
    lines.append("")
    lines.append("十一、数据来源（已有工具）")
    for src in r["data_sources"]:
        lines.append(f"- {'、'.join(src['fields'])} ← {' / '.join(src['tools'])}。{src['note']}")
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════════
# 四、MCP 导出：TOOLS + dispatch
# ══════════════════════════════════════════════════════════════════════════
CAMPAIGN_DESCRIPTION = (
    "局部战役顾问（纯离线算术）。strategy 比较有限战争与和平发展。必须确认可占城的末击单位并标记 can_capture；远程清空内血不等于占城。"
    "输入本局玩家可见的：我方参战单位（战力、生命、到达回合、对城墙/对城市每回合伤害预览）、守方城市（内血、城墙、驻军/城防战力、"
    "每回合反击与恢复、忠诚及每回合变化、已知援军）、城邦征兵数据（可否、是否已生效、报价、金库、期限、征召部队）。"
    "输出多方案对照：①立即攻城（仅 arrival_turn=0 的在位部队）②集结攻城（全部列出单位）③征兵后攻城（若给 levy）④退出/不攻城；"
    "并给出：局部战力时间线、对城墙/对城市净伤害、预计破墙与破城回合、线性损耗与警戒线、征兵性价比与到期覆盖、忠诚走向、"
    "推荐与退出触发条件、执行步骤、复查触发条件、关键假设、未知项、数据来源。"
    "恢复缺失时按零作乐观情景，损耗阈值默认 60%，具体假设见结果。不预测胜负。"
    "取数工具：get_units / get_movable_units、get_unit_targets、get_siege_panel、get_unit_reach / get_pathing_estimate、"
    "inspect_city / get_cities、get_dramatic_ages_status、get_levy_options / get_city_states、get_game_overview、get_diplomacy。"
)

WONDER_DESCRIPTION = (
    "奇观投资顾问（advisor_wonder；纯离线算术，不读取游戏、不联网、不写台账、api 参数保留不用）。"
    "输入 1–8 个奇观候选的玩家可见数字：所在城市、剩余生产力（锤）、每回合生产力（可选保守下限）、科技/市政/地形等前置是否满足及补齐预计、"
    "效果覆盖（覆盖城市数、效果摘要、可选每回合额外产出）、同城备选项目（机会成本）、已知对手竞速信息（可留空）、"
    "失败时的已投入/可回收与转产备选；可选帝国城市数与工期期限。"
    "输出每个候选的：建成回合（点估计/保守估计）、覆盖与累计收益、机会成本（同样生产力可改投什么）、竞速不确定性"
    "（领先/同回合/落后/未知，仅按已知读数做回合数对照，不预测胜负）、前置与超期判断、失败损失与失败分支；"
    "并给出排序推荐、同城互斥提示、执行步骤、复查触发条件、关键假设、未知项、数据来源。"
    "缺失数字不补默认、不编造对手进度。"
    "取数工具：get_wonder_advisor、get_city_production、inspect_city / get_cities、get_tech_civics、get_empire_resources、"
    "get_victory_progress、get_great_people、get_diplomacy。"
)

RELIGION_DESCRIPTION = (
    "宗教路线顾问（advisor_religion；纯离线算术，不读取游戏、不联网、不写台账、api 参数保留不用）。"
    "输入玩家可见数字：我方能否创教/是否已创教/特色保底与限制备注、信仰存量与每回合产出、大预言家当前点数/每回合点数/招募成本/"
    "剩余可招募数量/对手点数与每回合进度/信仰赞助报价、可选万神殿与传教花费、期限。"
    "输出：实际点数进度与自然积累回合、信仰赞助路径回合、每位已知对手的预计招募回合、剩余先知名额下的竞争判断"
    "（领先/临界/落后/保底/未知/不可行）、特色与规则限制、创教 vs 转向万神殿/传播/退出宗教投入的对照与推荐，"
    "以及退出触发条件、执行步骤、复查触发条件、关键假设、数据来源。"
    "缺失数据不补默认、不编造对手进度、不预测胜负。"
    "取数工具：get_great_people、get_religion_beliefs、get_pantheon_beliefs、get_civ_heritage、get_game_overview、"
    "get_cities / inspect_city、get_victory_progress、get_religion_spread、get_gp_advisor。"
)

TOOLS: list[dict] = [
    {"name": "advisor_campaign", "description": CAMPAIGN_DESCRIPTION, "inputSchema": CAMPAIGN_SCHEMA},
    {"name": "advisor_wonder", "description": WONDER_DESCRIPTION, "inputSchema": WONDER_SCHEMA},
    {"name": "advisor_religion", "description": RELIGION_DESCRIPTION, "inputSchema": RELIGION_SCHEMA},
]

_HANDLERS: dict[str, Callable[[dict], dict]] = {
    "advisor_campaign": _run_campaign,
    "advisor_wonder": _run_wonder,
    "advisor_religion": _run_religion,
}

_SEMANTIC: dict[str, Callable[[dict], list[dict]]] = {
    "advisor_campaign": _semantic_campaign,
    "advisor_wonder": _semantic_wonder,
    "advisor_religion": _semantic_religion,
}

_TOOL_BY_NAME: dict[str, dict] = {t["name"]: t for t in TOOLS}


def _error(tool: str | None, code: str, message: str, issues: list[dict] | None = None) -> dict:
    return {"ok": False, "tool": tool, "error": {"code": code, "message": message, "issues": list(issues or [])}}


def dispatch(name: str, args: dict, api: Any = None) -> dict:
    """MCP 分派入口。

    ``api`` 是保留参数：本模块的所有工具都是纯离线计算器，永远不会读取、探测或调用它。
    成功返回 ``{"ok": True, "tool": ..., "summary": <中文结论>, "result": <结构化明细>, "meta": ...}``；
    输入不合法返回 ``{"ok": False, "tool": ..., "error": {"code", "message", "issues"}}``，不抛异常。
    """
    if not isinstance(name, str) or name not in _HANDLERS:
        allowed = "、".join(_HANDLERS)
        return _error(name if isinstance(name, str) else None, "UNKNOWN_TOOL", f"未知工具：{name!r}；可用工具：{allowed}", [])

    schema = _TOOL_BY_NAME[name]["inputSchema"]
    issues: list[dict] = []
    if not isinstance(args, dict):
        issues.append({"path": "$", "message": f"args 必须是 JSON 对象（object），实际为 {type(args).__name__}"})
    else:
        _validate(schema, args, "", issues)
        if not issues:
            issues.extend(_SEMANTIC[name](args))
    if issues:
        head = "；".join(f"{it['path']}: {it['message']}" for it in issues[:6])
        more = f"；……共 {len(issues)} 项问题" if len(issues) > 6 else ""
        return _error(name, "INVALID_ARGUMENTS", f"输入参数校验失败：{head}{more}", issues)

    return _HANDLERS[name](args)

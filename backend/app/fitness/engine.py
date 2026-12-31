"""YAN FITNESS 计算引擎（纯函数，全部可单测）。

这里放"教练与营养师真正做判断"的部分：
* 基础代谢、总消耗、按目标调整热量；
* 蛋白质/碳水/脂肪配比（按体重与目标）；
* 训练日额外补充（按训练时长与强度）；
* 训练计划编排（按周频率、目标、器械条件挑选动作）；
* 重量递进建议（基于最近几次真实记录）；
* 每周复盘结论（训练完成率、热量缺口/盈余、体重变化趋势）。
所有输出都是中文，数字全部来自传入的真实数据，不做任何"演示数据"。
"""

from __future__ import annotations

from datetime import date, timedelta
from statistics import mean

GOAL_LABELS = {"lose_fat": "减脂", "maintain": "维持", "build_muscle": "增肌"}
ACTIVITY_FACTORS = {"sedentary": 1.25, "light": 1.375, "moderate": 1.55, "high": 1.725}
ACTIVITY_LABELS = {"sedentary": "久坐", "light": "轻度活动", "moderate": "中等活动", "high": "高强度活动"}
SEX_LABELS = {"male": "男", "female": "女", "other": "未填写"}


def bmr_mifflin(sex: str, weight_kg: float, height_cm: float, age: int) -> float:
    """Mifflin-St Jeor 公式；性别未填时取男女均值。"""
    base = 10 * weight_kg + 6.25 * height_cm - 5 * age
    if sex == "male":
        return base + 5
    if sex == "female":
        return base - 161
    return base - 78


def tdee(bmr: float, activity_level: str) -> float:
    return bmr * ACTIVITY_FACTORS.get(activity_level, 1.375)


def goal_calories(total: float, goal: str) -> float:
    if goal == "lose_fat":
        return total * 0.82  # 约 18% 缺口，避免极端节食
    if goal == "build_muscle":
        return total * 1.10
    return total


def macro_targets(kcal: float, weight_kg: float, goal: str) -> dict:
    """蛋白质按体重给（减脂 2.0g/kg 保肌，增肌 1.8g/kg，维持 1.6g/kg），脂肪 25% 热量，其余给碳水。"""
    protein_per_kg = {"lose_fat": 2.0, "build_muscle": 1.8, "maintain": 1.6}.get(goal, 1.6)
    protein_g = protein_per_kg * weight_kg
    fat_g = kcal * 0.25 / 9
    carbs_g = max((kcal - protein_g * 4 - fat_g * 9) / 4, 0)
    return {
        "kcal": round(kcal),
        "protein_g": round(protein_g),
        "fat_g": round(fat_g),
        "carbs_g": round(carbs_g),
    }


def training_day_bonus(duration_min: int, rpe: int, weight_kg: float) -> dict:
    """训练日加餐：按 6-10 MET 与时长估算额外消耗，只补一半（避免"练完就放开吃"）。"""
    met = 5.0 + max(min(rpe, 10) - 5, 0) * 0.8
    extra = met * 3.5 * weight_kg / 200 * duration_min
    return {
        "extra_kcal": round(extra * 0.5),
        "carbs_g": round(extra * 0.5 * 0.5 / 4),
        "protein_g": round(min(extra * 0.5 * 0.25 / 4, 30)),
    }


def daily_nutrition_target(
    *,
    sex: str,
    weight_kg: float,
    height_cm: float,
    age: int,
    activity_level: str,
    goal: str,
    training_minutes: int = 0,
    training_rpe: int = 7,
) -> dict:
    """训练 + 饮食联动的核心：同一份档案算出的基础目标，再叠加当天真实训练量。"""
    bmr = bmr_mifflin(sex, weight_kg, height_cm, age)
    total = tdee(bmr, activity_level)
    kcal = goal_calories(total, goal)
    base = macro_targets(kcal, weight_kg, goal)
    if training_minutes <= 0:
        return {
            **base,
            "basis": {
                "bmr": round(bmr),
                "tdee": round(total),
                "goal": goal,
                "activity_level": activity_level,
                "weight_kg": round(weight_kg, 1),
                "training_minutes": 0,
                "training_bonus_kcal": 0,
                "explain": f"基础代谢约 {round(bmr)} 千卡，日常总消耗约 {round(total)} 千卡，按{GOAL_LABELS.get(goal, '维持')}目标设定。",
            },
        }
    bonus = training_day_bonus(training_minutes, training_rpe, weight_kg)
    adjusted = macro_targets(kcal + bonus["extra_kcal"], weight_kg, goal)
    adjusted["protein_g"] += bonus["protein_g"]
    adjusted["carbs_g"] += bonus["carbs_g"]
    return {
        **adjusted,
        "basis": {
            "bmr": round(bmr),
            "tdee": round(total),
            "goal": goal,
            "activity_level": activity_level,
            "weight_kg": round(weight_kg, 1),
            "training_minutes": training_minutes,
            "training_bonus_kcal": bonus["extra_kcal"],
            "explain": (
                f"基础代谢约 {round(bmr)} 千卡，日常消耗约 {round(total)} 千卡；"
                f"今天训练 {training_minutes} 分钟，按一半补回约 {bonus['extra_kcal']} 千卡，"
                f"避免练完过度进食。"
            ),
        },
    }


# ---------- 训练计划编排 ----------

_SPLITS = {
    1: [("全身", ["腿臀", "胸", "背部", "核心"])],
    2: [("上肢", ["胸", "背部", "肩", "手臂"]), ("下肢核心", ["腿臀", "臀部", "核心"])],
    3: [
        ("推（胸肩三头）", ["胸", "肩", "手臂"]),
        ("拉（背二头）", ["背部", "手臂"]),
        ("腿与核心", ["腿臀", "臀部", "核心"]),
    ],
    4: [
        ("上肢推", ["胸", "肩", "手臂"]),
        ("下肢 A", ["腿臀", "臀部"]),
        ("上肢拉", ["背部", "手臂"]),
        ("下肢 B + 核心", ["腿臀", "核心"]),
    ],
    5: [
        ("胸", ["胸"]),
        ("背", ["背部"]),
        ("腿", ["腿臀", "臀部"]),
        ("肩臂", ["肩", "手臂"]),
        ("核心与心肺", ["核心", "心肺"]),
    ],
}


def build_plan(
    *,
    goal: str,
    days_per_week: int,
    equipment: list[str] | None,
    exercises: list[dict],
) -> dict:
    """按周频率与可用器械编排计划；没有匹配器械时退回自重动作。"""
    days = max(1, min(days_per_week, 6))
    template = _SPLITS.get(days, _SPLITS[3])
    allowed_equipment = set(equipment or [])
    out_days = []
    for index, (title, groups) in enumerate(template, start=1):
        picked: list[dict] = []
        for group in groups:
            candidates = [e for e in exercises if group in (e.get("muscle_group") or "")]
            if allowed_equipment:
                preferred = [e for e in candidates if e.get("equipment") in allowed_equipment or e.get("equipment") == "自重"]
                candidates = preferred or candidates
            candidates.sort(key=lambda e: (e.get("difficulty") or 1))
            for item in candidates[:2]:
                if len(picked) >= 6:
                    break
                if any(p["slug"] == item["slug"] for p in picked):
                    continue
                sets, reps = _volume_for(goal, item.get("difficulty") or 1)
                picked.append(
                    {
                        "slug": item["slug"],
                        "name": item["name"],
                        "sets": sets,
                        "reps": reps,
                        "muscle_group": item.get("muscle_group"),
                    }
                )
        if not picked:
            continue
        out_days.append({"day_index": index, "title": title, "focus": "、".join(groups), "exercises": picked})
    return {
        "name": f"{GOAL_LABELS.get(goal, '维持')}·每周 {len(out_days)} 天",
        "goal": goal,
        "days_per_week": len(out_days),
        "days": out_days,
    }


def _volume_for(goal: str, difficulty: int) -> tuple[int, str]:
    if goal == "build_muscle":
        return (4 if difficulty <= 2 else 3), "8-12"
    if goal == "lose_fat":
        return (3 if difficulty <= 2 else 3), "12-15"
    return 3, "10-12"


def progression_advice(history: list[dict]) -> dict:
    """最近同动作记录 → 中文递进建议（双递进：先加次数，次数到顶再加重量）。"""
    if not history:
        return {"action": "start", "message": "这是第一次记录这个动作，先用能标准完成 10 次的重量。"}
    latest = history[-1]
    weight = latest.get("weight_kg") or 0
    reps = latest.get("reps") or 0
    if reps >= 12:
        return {
            "action": "add_weight",
            "message": f"上次 {weight:g}kg×{reps} 次已达次数上限，这次尝试 {weight + 2.5:g}kg，次数回到 8-10 次。",
        }
    if reps >= 8:
        return {
            "action": "add_rep",
            "message": f"保持 {weight:g}kg，这次目标 {min(reps + 1, 12)} 次；连续两次到 12 次再加重量。",
        }
    return {
        "action": "hold",
        "message": f"上次 {weight:g}kg×{reps} 次偏少，这次同重量把动作做标准，先稳定到 8 次。",
    }


# ---------- 每周复盘 ----------


def weekly_review(
    *,
    week_start: date,
    sessions: list[dict],
    meals: list[dict],
    targets: list[dict],
    measurements: list[dict],
    goal: str,
) -> dict:
    trained = [s for s in sessions if s.get("status") != "skipped"]
    total_minutes = sum(s.get("duration_min") or 0 for s in trained)
    total_volume = 0.0
    for s in trained:
        for st in s.get("sets") or []:
            total_volume += float(st.get("weight_kg") or 0) * int(st.get("reps") or 0)

    days_logged = {m["eaten_on"] for m in meals}
    kcal_by_day: dict[str, float] = {}
    for m in meals:
        kcal_by_day[str(m["eaten_on"])] = kcal_by_day.get(str(m["eaten_on"]), 0) + float(m.get("kcal") or 0)
    target_by_day = {str(t["target_date"]): float(t.get("kcal") or 0) for t in targets}
    deviations = [
        kcal_by_day[d] - target_by_day[d]
        for d in kcal_by_day
        if d in target_by_day and target_by_day[d] > 0
    ]
    avg_deviation = round(mean(deviations)) if deviations else None

    weight_change = None
    weights = [float(m["weight_kg"]) for m in measurements if m.get("weight_kg") is not None]
    if len(weights) >= 2:
        weight_change = round(weights[-1] - weights[0], 1)

    advice: list[str] = []
    if len(trained) < 3 and goal != "maintain":
        advice.append("本周训练次数偏少，先保证每周 3 次，再谈强度。")
    if total_minutes >= 180 and goal == "lose_fat":
        advice.append("训练量已经够支撑减脂，重点看饮食是否稳定在目标附近。")
    if avg_deviation is not None:
        if goal == "lose_fat" and avg_deviation > 200:
            advice.append(f"本周平均每天超出目标约 {avg_deviation} 千卡，减脂会变慢，先把晚餐主食减一拳头。")
        elif goal == "build_muscle" and avg_deviation < -200:
            advice.append(f"本周平均每天低于目标约 {abs(avg_deviation)} 千卡，增肌需要吃够，建议加一份主食或蛋白。")
        elif abs(avg_deviation) <= 200:
            advice.append("本周热量控制与目标基本吻合，保持当前节奏即可。")
    if weight_change is not None:
        if goal == "lose_fat" and weight_change > 0.3:
            advice.append(f"体重上涨 {weight_change}kg，先检查是否记录漏了零食或饮料。")
        elif goal == "lose_fat" and weight_change < -1.2:
            advice.append(f"一周掉 {abs(weight_change)}kg 偏快，容易掉肌肉，把热量缺口收小一些。")
        elif goal == "build_muscle" and weight_change > 0.8:
            advice.append(f"一周涨 {weight_change}kg 偏快，脂肪比例可能上升，适当减少加餐。")
    if not advice:
        advice.append("数据还不够形成结论，继续记录训练和饮食，下周给更具体的调整。")

    return {
        "week_start": week_start.isoformat(),
        "week_end": (week_start + timedelta(days=6)).isoformat(),
        "training": {
            "sessions": len(trained),
            "minutes": total_minutes,
            "volume_kg": round(total_volume),
        },
        "nutrition": {
            "days_logged": len(days_logged),
            "avg_deviation_kcal": avg_deviation,
        },
        "body": {"weight_change_kg": weight_change},
        "advice": advice,
    }

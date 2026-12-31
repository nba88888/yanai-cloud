"""YAN FITNESS 视觉能力：食物图片识别（真实调用可配置的视觉模型）与姿态分析状态。

设计边界（很重要）：
* 默认不调用任何外部视觉服务；只有部署者自己配置了 `YANFITNESS_VISION_API_KEY` 才启用。
* 选用的是 OpenAI 兼容的免费档视觉模型（默认智谱 glm-4v-flash 免费额度），不内置付费密钥。
* 识别结果只作为"候选"返回，必须由用户确认份量后才写入饮食记录，绝不用来冒充已识别。
* 姿态识别目前没有端上模型，接口明确返回未实现，不做假演示。
"""

from __future__ import annotations

import base64
import json
import re

import httpx
from fastapi import HTTPException, status

from app.config import settings
from app.fitness.library import FOODS

_FOOD_BY_NAME = {f["name"]: f for f in FOODS}
_FOOD_ALIASES = {
    "米饭": "rice-cooked",
    "白米饭": "rice-cooked",
    "面条": "noodles-cooked",
    "鸡胸肉": "chicken-breast",
    "鸡胸": "chicken-breast",
    "鸡蛋": "egg",
    "全麦面包": "wholewheat-bread",
    "燕麦": "oats",
    "红薯": "sweet-potato",
    "土豆": "potato",
    "三文鱼": "salmon",
    "西兰花": "broccoli",
    "香蕉": "banana",
    "苹果": "apple",
    "牛奶": "milk-skim",
    "酸奶": "greek-yogurt",
    "豆腐": "tofu",
    "虾": "shrimp",
    "牛肉": "beef-lean",
    "猪里脊": "pork-tenderloin",
    "生菜": "lettuce",
    "番茄": "tomato",
    "黄瓜": "cucumber",
    "杏仁": "almond",
    "蛋白粉": "protein-powder",
}

MAX_IMAGE_BYTES = 8 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}


def vision_enabled() -> bool:
    return bool(settings.fitness_vision_api_key.strip())


def capabilities() -> dict:
    return {
        "ai_food_vision": {
            "available": vision_enabled(),
            "provider": settings.fitness_vision_model if vision_enabled() else None,
            "note": (
                "已配置视觉模型：拍照后由模型给出候选食物，你确认份量后才记账。"
                if vision_enabled()
                else "未配置视觉模型，AI 食物识别不可用；可以手动从内置食物库选择并按份量计算。"
            ),
        },
        "pose_analysis": {
            "available": False,
            "note": "姿态识别需要端上姿态模型（如 MediaPipe/Apple Vision），当前未接入，训练视频只用于回放自查。",
        },
        "apple_health": {
            "available": True,
            "mode": "export_file",
            "note": "支持导入 Apple 健康 App 导出的 export.zip / export.xml，只读取体重、体脂、步数、活动能量、运动时长。",
        },
    }


def _match_food(name: str) -> tuple[str | None, str | None]:
    """把模型返回的食物名映射到内置食物库；匹配不到就如实返回 None。"""
    clean = re.sub(r"[\s（）()·、，,。]+", "", name or "")
    if not clean:
        return None, None
    if clean in _FOOD_BY_NAME:
        food = _FOOD_BY_NAME[clean]
        return food["slug"], food["name"]
    if clean in _FOOD_ALIASES:
        slug = _FOOD_ALIASES[clean]
        return slug, _FOOD_BY_NAME[slug]["name"] if slug in _FOOD_BY_NAME else clean
    for alias, slug in _FOOD_ALIASES.items():
        if alias and alias in clean:
            return slug, _FOOD_BY_NAME.get(slug, {}).get("name", alias)
    return None, None


def parse_food_response(text: str) -> dict:
    """解析模型输出为候选条目。模型乱答（非 JSON / 缺字段）时明确报错，不编造。"""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw).strip()
    match = re.search(r"\{.*\}", raw, re.S)
    if not match:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "视觉模型没有返回可解析的结果，请重拍或改用手动记录。")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as exc:  # pragma: no cover - 防御性分支
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "视觉模型返回的不是合法 JSON。") from exc
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "视觉模型没有识别出任何食物，请换一张更清晰的照片。")
    candidates = []
    for item in items[:12]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        try:
            grams = float(item.get("grams") or 0)
        except (TypeError, ValueError):
            grams = 0
        slug, matched_name = _match_food(name)
        candidates.append(
            {
                "name": name,
                "matched_name": matched_name,
                "slug": slug,
                "grams": round(grams, 1) if grams > 0 else None,
                "confidence": item.get("confidence"),
                "in_library": slug is not None,
            }
        )
    if not candidates:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "视觉模型返回的条目缺少食物名称。")
    return {
        "items": candidates,
        "requires_confirmation": True,
        "note": "以下只是模型给出的候选，请确认食物与份量后再保存；不在食物库里的条目需要你手动选等价食物。",
    }


def request_chat(payload: dict) -> httpx.Response:
    """真实的 OpenAI 兼容调用入口；测试替换本函数即可，不需要 patch 全局 httpx。"""
    url = settings.fitness_vision_base_url.rstrip("/") + "/chat/completions"
    with httpx.Client(timeout=settings.fitness_vision_timeout_seconds) as client:
        return client.post(
            url, json=payload, headers={"Authorization": f"Bearer {settings.fitness_vision_api_key}"}
        )


def analyze_food_image(image_bytes: bytes, media_type: str) -> dict:
    if not image_bytes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "图片是空的，请重新拍照。")
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "图片超过 8MB，请压缩后再试。")
    if media_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "只支持 JPEG/PNG/WebP 图片。")
    if not vision_enabled():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "服务端未配置视觉模型，AI 食物识别不可用。请先在身体档案里手动选择食物并填写份量，"
            "或让部署者配置免费的视觉模型后再用拍照识别。",
        )

    prompt = (
        "你是营养估算助手。识别这张餐食照片里的主要食物，给出每种食物的中文名称和估计重量（克）。"
        "只输出 JSON，格式：{\"items\":[{\"name\":\"米饭\",\"grams\":150,\"confidence\":0.8}]}。"
        "看不清就不要猜，宁少不多。"
    )
    payload = {
        "model": settings.fitness_vision_model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{media_type};base64,{base64.b64encode(image_bytes).decode()}"},
                    },
                ],
            }
        ],
        "temperature": 0.1,
    }
    try:
        res = request_chat(payload)
    except httpx.HTTPError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "调用视觉模型失败（网络问题），请稍后再试或改用手动记录。") from exc
    if res.status_code in (401, 403):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "视觉模型鉴权失败，请检查配置的密钥。")
    if res.status_code == 429:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "视觉模型触发了限流，请稍后再试。")
    if res.status_code >= 400:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"视觉模型返回错误（HTTP {res.status_code}）。")
    try:
        body = res.json()
        text = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "视觉模型返回结构异常。") from exc
    return parse_food_response(text)


def pose_analysis() -> dict:
    raise HTTPException(
        status.HTTP_501_NOT_IMPLEMENTED,
        "训练视频的姿态识别与自动纠正尚未实现：需要端上姿态模型（MediaPipe/Apple Vision）与逐帧推理，"
        "当前版本只提供录像回放与动作要点自查，不做假识别。",
    )

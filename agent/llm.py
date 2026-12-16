"""Gemini calls with token/cost accounting."""
import json, requests
from config import GEMINI_KEY, GEMINI_MODEL, GEMINI_PRICE_IN, GEMINI_PRICE_OUT

USAGE = {"calls": 0, "in": 0, "out": 0}


def cost_usd():
    return USAGE["in"] / 1e6 * GEMINI_PRICE_IN + USAGE["out"] / 1e6 * GEMINI_PRICE_OUT


def ask_json(prompt, system=""):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    r = requests.post(url, params={"key": GEMINI_KEY}, json=body, timeout=180)
    r.raise_for_status()
    j = r.json()
    u = j.get("usageMetadata", {})
    USAGE["calls"] += 1
    USAGE["in"] += u.get("promptTokenCount", 0)
    USAGE["out"] += u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)
    text = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"] if not p.get("thought"))
    return json.loads(text)

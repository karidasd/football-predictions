import html
import math
import os
import requests
from datetime import datetime
from zoneinfo import ZoneInfo

API_BASE = "https://v3.football.api-sports.io"
ATHENS = ZoneInfo("Europe/Athens")
MAX_API_CALLS = 85
_api_calls = 0

def api_get(endpoint, params=None):
    global _api_calls
    if _api_calls >= MAX_API_CALLS:
        print(f"API safety limit reached ({MAX_API_CALLS}).")
        return []
    key = os.getenv("API_FOOTBALL_KEY")
    if not key:
        raise RuntimeError("Missing API_FOOTBALL_KEY GitHub Secret.")
    _api_calls += 1
    try:
        response = requests.get(
            f"{API_BASE}/{endpoint}",
            headers={"x-apisports-key": key},
            params=params or {},
            timeout=25,
        )
        if response.status_code == 204:
            return []
        response.raise_for_status()
        payload = response.json()
        if payload.get("errors"):
            print(f"API warning on {endpoint}: {payload['errors']}")
        return payload.get("response") or []
    except requests.RequestException as exc:
        print(f"API request failed ({endpoint}): {exc}")
        return []

def send_telegram(message):
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("Telegram Secrets missing; notification skipped.")
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        response = requests.post(
            url,
            json={"chat_id": chat_id, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=20,
        )
        response.raise_for_status()
        result = response.json()
        if not result.get("ok"):
            print(f"Telegram API error: {result}")
            return False
        return True
    except requests.RequestException as exc:
        print(f"Telegram send failed: {exc}")
        return False

def as_float(value):
    try:
        if value is None or value == "-":
            return None
        return float(str(value).replace("%", "").strip())
    except (TypeError, ValueError):
        return None

def probability(value):
    number = as_float(value)
    if number is None:
        return None
    return number / 100 if number > 1 else number

def poisson_over_15(home_expected, away_expected):
    home = as_float(home_expected)
    away = as_float(away_expected)
    if home is None or away is None or home < 0 or away < 0:
        return None
    lam = home + away
    return max(0.0, min(1.0, 1 - math.exp(-lam) * (1 + lam)))

def get_best_odds(odds_response, market):
    """Return the highest available decimal price for the requested pre-match market."""
    best = None
    for fixture_data in odds_response or []:
        for bookmaker in fixture_data.get("bookmakers", []):
            for bet in bookmaker.get("bets", []):
                name = (bet.get("name") or "").lower()
                if market == "over15":
                    if "goals over/under" not in name or "first half" in name or "second half" in name:
                        continue
                    for item in bet.get("values", []):
                        value = (item.get("value") or "").lower().replace(" ", "")
                        handicap = str(item.get("handicap") or "").replace(" ", "")
                        if value in ("over1.5", "over/1.5") or (value == "over" and handicap == "1.5"):
                            odd = as_float(item.get("odd"))
                            if odd and odd > 1:
                                candidate = {"odd": odd, "bookmaker": bookmaker.get("name", "Unknown")}
                                if best is None or odd > best["odd"]:
                                    best = candidate
                elif market == "double_chance":
                    if "double chance" not in name:
                        continue
                    for item in bet.get("values", []):
                        value = (item.get("value") or "").lower().replace(" ", "")
                        mapping = {
                            "home/draw": "1X", "draw/home": "1X", "1x": "1X",
                            "draw/away": "X2", "away/draw": "X2", "x2": "X2",
                            "home/away": "12", "away/home": "12", "12": "12",
                        }
                        selection = mapping.get(value)
                        odd = as_float(item.get("odd"))
                        if selection and odd and odd > 1:
                            candidate = {"selection": selection, "odd": odd, "bookmaker": bookmaker.get("name", "Unknown")}
                            if best is None or odd > best["odd"]:
                                best = candidate
    return best

def form_strength(prediction_data, side):
    """A small supporting signal from API-Football's recent form, not a standalone probability."""
    teams = prediction_data.get("teams") or {}
    team = teams.get(side) or {}
    last5 = team.get("last_5") or {}
    form = (last5.get("form") or "").upper()
    if not form:
        league = team.get("league") or {}
        form = (league.get("form") or "").upper()
    letters = [c for c in form if c in "WDL"]
    if not letters:
        return 0.5, "recent form unavailable"
    points = sum({"W": 1.0, "D": 0.5, "L": 0.0}[c] for c in letters) / len(letters)
    return points, f"recent form {''.join(letters[-5:])}"

def safe_text(value, default="n/a"):
    return html.escape(str(value if value not in (None, "") else default))

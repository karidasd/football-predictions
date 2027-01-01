import json
import os
import shutil
from datetime import datetime
from pathlib import Path

from bot_utils import ATHENS, api_get, as_float, form_strength, get_best_odds, poisson_over_15, probability, send_telegram

MIN_PROBABILITY = 0.62
MIN_ODDS = 1.15
MAX_ODDS = 2.50
MAX_FIXTURES_TO_ANALYZE = 30

def pct(value):
    return f"{value * 100:.1f}%" if value is not None else "n/a"

def candidate_score(prob, odd, form_signal):
    implied = 1 / odd
    edge = prob - implied
    # Probability is the main signal; recent form is a modest tie-breaker.
    confidence = 0.85 * prob + 0.15 * form_signal
    ranking = confidence + max(-0.10, min(0.10, edge)) * 0.35
    return confidence, edge, ranking

def make_candidates(fixture, pred_data, odds_data):
    predictions = pred_data.get("predictions") or {}
    goals = predictions.get("goals") or {}
    percent = predictions.get("percent") or {}
    home_p = probability(percent.get("home"))
    draw_p = probability(percent.get("draw"))
    away_p = probability(percent.get("away"))

    home_form, home_form_text = form_strength(pred_data, "home")
    away_form, away_form_text = form_strength(pred_data, "away")
    combined_form = (home_form + away_form) / 2
    home_name = fixture["teams"]["home"]["name"]
    away_name = fixture["teams"]["away"]["name"]
    fixture_id = fixture["fixture"]["id"]
    kickoff = fixture["fixture"]["date"]
    league = fixture["league"]["name"]
    candidates = []

    # Over 1.5 probability is calculated from API-Football's predicted team goals
    # using an independent Poisson approximation.
    over_probability = poisson_over_15(goals.get("home"), goals.get("away"))
    over_odds = get_best_odds(odds_data, "over15")
    if over_probability is not None and over_odds:
        confidence, edge, ranking = candidate_score(over_probability, over_odds["odd"], combined_form)
        if over_probability >= MIN_PROBABILITY and MIN_ODDS <= over_odds["odd"] <= MAX_ODDS:
            candidates.append({
                "fixture_id": fixture_id, "date": kickoff, "league": league,
                "home_team": home_name, "away_team": away_name,
                "market": "Over 1.5 Goals", "selection": "Over 1.5",
                "odd": over_odds["odd"], "bookmaker": over_odds["bookmaker"],
                "estimated_probability": round(over_probability, 4),
                "implied_probability": round(1 / over_odds["odd"], 4),
                "value_edge": round(edge, 4), "confidence_score": round(confidence, 4),
                "_ranking": ranking,
                "expected_goals": {"home": as_float(goals.get("home")), "away": as_float(goals.get("away"))},
                "form": {"home": home_form_text, "away": away_form_text},
                "advice": predictions.get("advice"),
                "status": "Pending"
            })

    # Evaluate each Double Chance selection from the API's 1X2 probabilities.
    dc_odds = get_best_odds(odds_data, "double_chance")
    if dc_odds and None not in (home_p, draw_p, away_p):
        dc_probabilities = {
            "1X": home_p + draw_p,
            "X2": draw_p + away_p,
            "12": home_p + away_p,
        }
        selection = dc_odds["selection"]
        dc_probability = min(1.0, dc_probabilities[selection])
        confidence, edge, ranking = candidate_score(dc_probability, dc_odds["odd"], combined_form)
        if dc_probability >= MIN_PROBABILITY and MIN_ODDS <= dc_odds["odd"] <= MAX_ODDS:
            candidates.append({
                "fixture_id": fixture_id, "date": kickoff, "league": league,
                "home_team": home_name, "away_team": away_name,
                "market": "Double Chance", "selection": selection,
                "odd": dc_odds["odd"], "bookmaker": dc_odds["bookmaker"],
                "estimated_probability": round(dc_probability, 4),
                "implied_probability": round(1 / dc_odds["odd"], 4),
                "value_edge": round(edge, 4), "confidence_score": round(confidence, 4),
                "_ranking": ranking,
                "probabilities_1x2": {"home": home_p, "draw": draw_p, "away": away_p},
                "form": {"home": home_form_text, "away": away_form_text},
                "advice": predictions.get("advice"),
                "status": "Pending"
            })
    return candidates

def format_message(date_str, picks):
    lines = [f"⚽ <b>FOOTBALL DAILY TIPS — {date_str}</b>",
             "<i>Top 10 επιλογές από Over 1.5 και Double Chance</i>", ""]
    total = 1.0
    for index, pick in enumerate(picks, 1):
        total *= pick["odd"]
        kickoff = datetime.fromisoformat(pick["date"].replace("Z", "+00:00")).astimezone(ATHENS).strftime("%H:%M")
        lines.extend([
            f"<b>{index}. {pick['home_team']} – {pick['away_team']}</b>",
            f"🏆 {pick['league']} | 🕒 {kickoff}",
            f"🎯 {pick['market']}: <b>{pick['selection']}</b> @ {pick['odd']:.2f}",
            f"📊 Εκτίμηση: {pick['estimated_probability'] * 100:.1f}% | Απόδοση από: {pick['bookmaker']}",
            f"📈 Edge έναντι implied probability: {pick['value_edge'] * 100:+.1f}%",
            f"🧠 Φόρμα: {pick['form']['home']} / {pick['form']['away']}",
            ""
        ])
    lines.extend([f"🔢 <b>Ενδεικτική συνολική απόδοση: {total:.2f}</b>",
                  "<i>Οι πιθανότητες είναι μοντελοποιημένες εκτιμήσεις, όχι εγγυήσεις. Η καλύτερη απόδοση αφορά μόνο τους bookmakers που επιστρέφει το API.</i>"])
    return "\n".join(lines)

def main():
    if not os.getenv("API_FOOTBALL_KEY"):
        raise RuntimeError("Missing API_FOOTBALL_KEY GitHub Secret.")
    now = datetime.now(ATHENS)
    date_str = now.strftime("%Y-%m-%d")
    fixtures = api_get("fixtures", {"date": date_str, "timezone": "Europe/Athens"})
    fixtures = [f for f in fixtures if (f.get("fixture", {}).get("status", {}).get("short") == "NS")]
    fixtures.sort(key=lambda f: f.get("fixture", {}).get("date", ""))
    fixtures = fixtures[:MAX_FIXTURES_TO_ANALYZE]

    all_candidates = []
    analyzed = 0
    for fixture in fixtures:
        if analyzed >= MAX_FIXTURES_TO_ANALYZE:
            break
        fixture_id = fixture.get("fixture", {}).get("id")
        if not fixture_id:
            continue
        pred = api_get("predictions", {"fixture": fixture_id})
        odds = api_get("odds", {"fixture": fixture_id})
        analyzed += 1
        if not pred or not odds:
            continue
        all_candidates.extend(make_candidates(fixture, pred[0], odds))

    # Keep one selection per match; choose its strongest market, then the best ten overall.
    best_per_fixture = {}
    for item in all_candidates:
        key = item["fixture_id"]
        if key not in best_per_fixture or item["_ranking"] > best_per_fixture[key]["_ranking"]:
            best_per_fixture[key] = item
    picks = sorted(best_per_fixture.values(), key=lambda x: x["_ranking"], reverse=True)[:10]
    for pick in picks:
        pick.pop("_ranking", None)

    data = {"date": date_str, "generated_at": now.isoformat(), "analysis_method": "API-Football prediction goals + Poisson Over 1.5 estimate; Double Chance from 1X2 probabilities; recent form as tie-breaker", "analyzed_fixtures": analyzed, "matches": picks}
    data_dir = Path(__file__).resolve().parent.parent / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    daily_file = data_dir / f"predictions_{date_str}.json"
    with daily_file.open("w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
    shutil.copyfile(daily_file, data_dir / "predictions_today.json")
    shutil.copyfile(daily_file, data_dir / "predictions.json")

    if picks:
        send_telegram(format_message(date_str, picks))
        print(f"Saved and sent {len(picks)} picks from {analyzed} analyzed fixtures.")
    else:
        send_telegram(f"⚽ <b>FOOTBALL DAILY TIPS — {date_str}</b>\nΔεν βρέθηκαν 10 επιλογές που να περνούν τα φίλτρα. Βρέθηκαν {len(picks)} κατάλληλες επιλογές από {analyzed} αναλυμένους αγώνες. Δεν συμπληρώνουμε τεχνητά τη δεκάδα.")
        print(f"No qualifying picks. Analyzed {analyzed} fixtures.")

if __name__ == "__main__":
    main()

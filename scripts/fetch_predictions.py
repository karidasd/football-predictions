import json
import os
import shutil
from datetime import datetime
from pathlib import Path

from bot_utils import (
    ATHENS, api_get, estimate_expected_goals, form_strength, get_best_odds,
    poisson_over_15, probability, safe_text, send_telegram,
)

MIN_PROBABILITY = 0.62
MIN_ODDS = 1.15
MAX_ODDS = 2.50
MAX_FIXTURES_TO_ANALYZE = 20


def candidate_score(prob, odd, form_signal):
    implied = 1 / odd
    edge = prob - implied
    confidence = 0.85 * prob + 0.15 * form_signal
    ranking = confidence + max(-0.10, min(0.10, edge)) * 0.35
    return confidence, edge, ranking


def make_candidates(fixture, pred_data, odds_data):
    predictions = pred_data.get("predictions") or {}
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

    # Use last-five goals scored/conceded averages. The API's goals.home/away
    # prediction fields are goal-line strings, not expected-goal means.
    expected = estimate_expected_goals(pred_data)
    over_odds = get_best_odds(odds_data, "over15")
    if expected and over_odds:
        over_probability = poisson_over_15(expected["home"], expected["away"])
        if over_probability is not None:
            confidence, edge, ranking = candidate_score(
                over_probability, over_odds["odd"], combined_form
            )
            if (over_probability >= MIN_PROBABILITY and
                    MIN_ODDS <= over_odds["odd"] <= MAX_ODDS):
                candidates.append({
                    "fixture_id": fixture_id, "date": kickoff, "league": league,
                    "home_team": home_name, "away_team": away_name,
                    "market": "Over 1.5 Goals", "selection": "Over 1.5",
                    "odd": over_odds["odd"], "bookmaker": over_odds["bookmaker"],
                    "estimated_probability": round(over_probability, 4),
                    "implied_probability": round(1 / over_odds["odd"], 4),
                    "value_edge": round(edge, 4), "confidence_score": round(confidence, 4),
                    "_ranking": ranking, "expected_goals": expected,
                    "form": {"home": home_form_text, "away": away_form_text},
                    "status": "Pending",
                    "probability_method": "Poisson estimate from API-Football last-five goals for/against averages",
                })

    # Score each of the three Double Chance selections independently.
    if None not in (home_p, draw_p, away_p):
        dc_probabilities = {
            "1X": home_p + draw_p,
            "X2": draw_p + away_p,
            "12": home_p + away_p,
        }
        dc_odds = get_best_odds(odds_data, "double_chance")
        for selection, odd_data in dc_odds.items():
            dc_probability = min(1.0, dc_probabilities[selection])
            confidence, edge, ranking = candidate_score(
                dc_probability, odd_data["odd"], combined_form
            )
            if (dc_probability >= MIN_PROBABILITY and
                    MIN_ODDS <= odd_data["odd"] <= MAX_ODDS):
                candidates.append({
                    "fixture_id": fixture_id, "date": kickoff, "league": league,
                    "home_team": home_name, "away_team": away_name,
                    "market": "Double Chance", "selection": selection,
                    "odd": odd_data["odd"], "bookmaker": odd_data["bookmaker"],
                    "estimated_probability": round(dc_probability, 4),
                    "implied_probability": round(1 / odd_data["odd"], 4),
                    "value_edge": round(edge, 4), "confidence_score": round(confidence, 4),
                    "_ranking": ranking,
                    "probabilities_1x2": {"home": home_p, "draw": draw_p, "away": away_p},
                    "form": {"home": home_form_text, "away": away_form_text},
                    "status": "Pending",
                    "probability_method": "API-Football 1X2 percentages summed for Double Chance",
                })
    return candidates


def format_message(date_str, picks):
    lines = [f"⚽ <b>FOOTBALL DAILY TIPS — {safe_text(date_str)}</b>",
             "<i>Top επιλογές από Over 1.5 και Double Chance</i>", ""]
    total = 1.0
    for index, pick in enumerate(picks, 1):
        total *= pick["odd"]
        kickoff = datetime.fromisoformat(
            pick["date"].replace("Z", "+00:00")
        ).astimezone(ATHENS).strftime("%H:%M")
        lines.extend([
            f"<b>{index}. {safe_text(pick['home_team'])} – {safe_text(pick['away_team'])}</b>",
            f"🏆 {safe_text(pick['league'])} | 🕒 {kickoff}",
            f"🎯 {safe_text(pick['market'])}: <b>{safe_text(pick['selection'])}</b> @ {pick['odd']:.2f}",
            f"📊 Εκτίμηση: {pick['estimated_probability'] * 100:.1f}% | Απόδοση: {safe_text(pick['bookmaker'])}",
            f"📈 Διαφορά από implied probability: {pick['value_edge'] * 100:+.1f}%",
            f"🧠 Φόρμα: {safe_text(pick['form']['home'])} / {safe_text(pick['form']['away'])}",
            "",
        ])
    lines.extend([
        f"🔢 <b>Συνολική απόδοση δεκάδας: {total:.2f}</b>",
        "<i>Οι πιθανότητες είναι εκτιμήσεις μοντέλου, όχι εγγυήσεις. Οι αποδόσεις αφορούν μόνο τους bookmakers που επιστρέφει το API και μπορεί να αλλάξουν.</i>",
    ])
    return "\n".join(lines)


def main():
    if not os.getenv("API_FOOTBALL_KEY"):
        raise RuntimeError("Missing API_FOOTBALL_KEY GitHub Secret.")
    now = datetime.now(ATHENS)
    date_str = now.strftime("%Y-%m-%d")
    fixtures = api_get("fixtures", {"date": date_str, "timezone": "Europe/Athens"})
    # API status can occasionally be stale. Require both NS status and a kickoff
    # strictly later than the current Athens time before considering a fixture.
    future_fixtures = []
    for fixture in fixtures:
        if fixture.get("fixture", {}).get("status", {}).get("short") != "NS":
            continue
        kickoff_text = fixture.get("fixture", {}).get("date")
        try:
            kickoff = datetime.fromisoformat(kickoff_text.replace("Z", "+00:00"))
            if kickoff.tzinfo is None:
                kickoff = kickoff.replace(tzinfo=ATHENS)
        except (TypeError, ValueError):
            continue
        if kickoff > now:
            future_fixtures.append(fixture)
    fixtures = future_fixtures
    fixtures.sort(key=lambda f: f.get("fixture", {}).get("date", ""))
    fixtures = fixtures[:MAX_FIXTURES_TO_ANALYZE]

    all_candidates = []
    analyzed = 0
    for fixture in fixtures:
        fixture_id = fixture.get("fixture", {}).get("id")
        if not fixture_id:
            continue
        pred = api_get("predictions", {"fixture": fixture_id})
        odds = api_get("odds", {"fixture": fixture_id})
        analyzed += 1
        if not pred or not odds:
            continue
        all_candidates.extend(make_candidates(fixture, pred[0], odds))

    # One selection per match; no forced quota between the two markets.
    best_per_fixture = {}
    for item in all_candidates:
        key = item["fixture_id"]
        if key not in best_per_fixture or item["_ranking"] > best_per_fixture[key]["_ranking"]:
            best_per_fixture[key] = item
    picks = sorted(best_per_fixture.values(), key=lambda x: x["_ranking"], reverse=True)[:10]
    for pick in picks:
        pick.pop("_ranking", None)

    data = {
        "date": date_str,
        "generated_at": now.isoformat(),
        "analysis_method": (
            "Over 1.5: Poisson estimate from API-Football last-five goals for/against; "
            "Double Chance: API-Football 1X2 percentages; recent form as a modest ranking signal"
        ),
        "analyzed_fixtures": analyzed,
        "matches": picks,
    }
    data_dir = Path(__file__).resolve().parent.parent / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    daily_file = data_dir / f"predictions_{date_str}.json"
    daily_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.copyfile(daily_file, data_dir / "predictions_today.json")
    shutil.copyfile(daily_file, data_dir / "predictions.json")

    # Dry-run mode is used for controlled live-data tests. It never contacts Telegram.
    if os.getenv("BOT_DRY_RUN", "").lower() in ("1", "true", "yes"):
        print("DRY RUN: Telegram sending is disabled.")
        print(f"Analyzed fixtures: {analyzed}")
        print(f"Qualifying picks: {len(picks)}")
        if picks:
            print(format_message(date_str, picks))
        else:
            print("No qualifying picks; no artificial selections were added.")
    elif picks:
        sent = send_telegram(format_message(date_str, picks))
        print(f"Saved {len(picks)} picks from {analyzed} analyzed fixtures. Telegram sent: {sent}")
    else:
        sent = send_telegram(
            f"⚽ <b>FOOTBALL DAILY TIPS — {safe_text(date_str)}</b>\n"
            f"Δεν βρέθηκαν κατάλληλες επιλογές από {analyzed} αναλυμένους αγώνες. "
            "Δεν συμπληρώνουμε τεχνητά τη δεκάδα."
        )
        print(f"No qualifying picks. Analyzed {analyzed} fixtures. Telegram sent: {sent}")


if __name__ == "__main__":
    main()

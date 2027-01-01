import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from bot_utils import ATHENS, api_get, send_telegram

FINISHED = {"FT", "AET", "PEN"}

def actual_result(home, away):
    return "1" if home > away else "2" if away > home else "X"

def evaluate(match, result):
    goals = result.get("goals") or {}
    score = result.get("score") or {}
    fulltime = score.get("fulltime") or {}
    home = fulltime.get("home")
    away = fulltime.get("away")
    if home is None or away is None:
        home, away = goals.get("home"), goals.get("away")
    if home is None or away is None:
        return match
    home, away = int(home), int(away)
    actual = actual_result(home, away)
    market = match.get("market")
    selection = match.get("selection")
    if market == "Over 1.5 Goals":
        correct = (home + away) >= 2
    elif market == "Double Chance":
        correct = actual in (selection or "")
    else:
        correct = False
    match.update({
        "status": "Finished", "home_goals": home, "away_goals": away,
        "actual_1x2": actual, "correct_pick": bool(correct),
        "graded_at": datetime.now(ATHENS).isoformat()
    })
    return match

def main():
    if not os.getenv("API_FOOTBALL_KEY"):
        raise RuntimeError("Missing API_FOOTBALL_KEY GitHub Secret.")
    data_dir = Path(__file__).resolve().parent.parent / "data"
    today = datetime.now(ATHENS).date()
    files = sorted(data_dir.glob("predictions_????-??-??.json"))
    newly_finished = []
    history_file = data_dir / "history.json"
    if history_file.exists():
        try:
            history = json.loads(history_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            history = {}
    else:
        history = {}
    history.setdefault("history_log", [])
    known = {item.get("fixture_id") for item in history["history_log"] if item.get("fixture_id") is not None and item.get("market")}

    # Revisit the last three days so late or postponed fixtures are not lost.
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        try:
            match_date = datetime.strptime(data.get("date", path.stem[-10:]), "%Y-%m-%d").date()
        except ValueError:
            continue
        if match_date < today - timedelta(days=3) or match_date > today:
            continue
        changed = False
        for match in data.get("matches", []):
            if match.get("status") != "Pending":
                continue
            if match.get("fixture_id") in {m.get("fixture_id") for m in newly_finished}:
                continue
            result_rows = api_get("fixtures", {"id": match["fixture_id"]})
            if not result_rows:
                continue
            fixture_result = result_rows[0]
            status = fixture_result.get("fixture", {}).get("status", {}).get("short")
            if status not in FINISHED:
                continue
            graded = evaluate(match, fixture_result)
            if graded.get("status") == "Finished":
                newly_finished.append(graded.copy())
                changed = True
                if graded.get("fixture_id") not in known:
                    history["history_log"].append(graded.copy())
                    known.add(graded.get("fixture_id"))
        if changed:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    history["history_log"] = history["history_log"][-500:]
    graded_items = [m for m in history["history_log"] if m.get("market") in ("Over 1.5 Goals", "Double Chance") and "correct_pick" in m]
    history["total_picks"] = len(graded_items)
    history["correct_picks"] = sum(1 for m in graded_items if m.get("correct_pick"))
    history["accuracy_percent"] = round(100 * history["correct_picks"] / history["total_picks"], 2) if history["total_picks"] else 0
    history["market_stats"] = {}
    for market in ("Over 1.5 Goals", "Double Chance"):
        items = [m for m in graded_items if m.get("market") == market]
        correct = sum(1 for m in items if m.get("correct_pick"))
        history["market_stats"][market] = {
            "total": len(items), "correct": correct,
            "accuracy_percent": round(100 * correct / len(items), 2) if items else 0
        }
    history_file.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")

    if newly_finished:
        wins = sum(1 for m in newly_finished if m.get("correct_pick"))
        lines = ["📊 <b>FOOTBALL RESULTS UPDATE</b>", f"Ολοκληρώθηκαν {len(newly_finished)} επιλογές — σωστές: {wins}, λανθασμένες: {len(newly_finished)-wins}", ""]
        for m in newly_finished:
            mark = "✅" if m.get("correct_pick") else "❌"
            lines.append(f"{mark} {m['home_team']} {m.get('home_goals')}-{m.get('away_goals')} {m['away_team']} | {m.get('market')} {m.get('selection')}")
        lines.extend(["", f"📈 Συνολική ιστορική επιτυχία: {history['accuracy_percent']:.1f}% ({history['correct_picks']}/{history['total_picks']})"])
        send_telegram("\n".join(lines))
    else:
        print("No newly finished recommendations to report.")

if __name__ == "__main__":
    main()

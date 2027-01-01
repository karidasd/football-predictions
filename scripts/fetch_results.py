import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from bot_utils import ATHENS, api_get, send_telegram

FINISHED = {"FT", "AET", "PEN"}


def actual_result(home, away):
    return "1" if home > away else "2" if away > home else "X"


def evaluate(match, result):
    score = result.get("score") or {}
    fulltime = score.get("fulltime") or {}
    home, away = fulltime.get("home"), fulltime.get("away")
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
        return match
    match.update({
        "status": "Finished",
        "home_goals": home,
        "away_goals": away,
        "actual_1x2": actual,
        "correct_pick": bool(correct),
        "graded_at": datetime.now(ATHENS).isoformat(),
    })
    return match


def history_key(item):
    return (
        str(item.get("fixture_id")),
        str(item.get("market") or item.get("prediction_1x2") or ""),
        str(item.get("selection") or item.get("short_tip") or ""),
    )


def main():
    if not os.getenv("API_FOOTBALL_KEY"):
        raise RuntimeError("Missing API_FOOTBALL_KEY GitHub Secret.")
    data_dir = Path(__file__).resolve().parent.parent / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.now(ATHENS).date()
    files = sorted(data_dir.glob("predictions_????-??-??.json"))
    newly_finished = []

    history_file = data_dir / "history.json"
    if history_file.exists():
        try:
            history = json.loads(history_file.read_text(encoding="utf-8"))
            if not isinstance(history, dict):
                history = {}
        except (json.JSONDecodeError, OSError):
            history = {}
    else:
        history = {}
    history.setdefault("history_log", [])
    if not isinstance(history["history_log"], list):
        history["history_log"] = []

    # Preserve all legacy records. Never truncate the historical log.
    known = {history_key(item) for item in history["history_log"] if isinstance(item, dict)}

    # Last three calendar days: allows late final scores/postponed fixtures to be revisited.
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        try:
            match_date = datetime.strptime(data.get("date", path.stem[-10:]), "%Y-%m-%d").date()
        except (TypeError, ValueError):
            continue
        if match_date < today - timedelta(days=3) or match_date > today:
            continue

        changed = False
        for match in data.get("matches", []):
            if match.get("status") != "Pending":
                continue
            fixture_id = match.get("fixture_id")
            if not fixture_id:
                continue
            # At most ten picks per date, so the three-day scan remains within the API budget.
            result_rows = api_get("fixtures", {"id": fixture_id})
            if not result_rows:
                continue
            fixture_result = result_rows[0]
            status = fixture_result.get("fixture", {}).get("status", {}).get("short")
            if status not in FINISHED:
                continue
            graded = evaluate(match, fixture_result)
            if graded.get("status") != "Finished":
                continue
            newly_finished.append(graded.copy())
            changed = True
            key = history_key(graded)
            if key not in known:
                history["history_log"].append(graded.copy())
                known.add(key)

        if changed:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    graded_items = [
        item for item in history["history_log"]
        if isinstance(item, dict) and item.get("market") in ("Over 1.5 Goals", "Double Chance")
        and "correct_pick" in item
    ]
    history["total_picks"] = len(graded_items)
    history["correct_picks"] = sum(1 for item in graded_items if item.get("correct_pick"))
    history["accuracy_percent"] = (
        round(100 * history["correct_picks"] / history["total_picks"], 2)
        if history["total_picks"] else 0
    )
    history["market_stats"] = {}
    for market in ("Over 1.5 Goals", "Double Chance"):
        items = [item for item in graded_items if item.get("market") == market]
        correct = sum(1 for item in items if item.get("correct_pick"))
        history["market_stats"][market] = {
            "total": len(items),
            "correct": correct,
            "accuracy_percent": round(100 * correct / len(items), 2) if items else 0,
        }
    history_file.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")

    if newly_finished:
        wins = sum(1 for item in newly_finished if item.get("correct_pick"))
        lines = [
            "📊 <b>FOOTBALL RESULTS UPDATE</b>",
            f"Ολοκληρώθηκαν {len(newly_finished)} επιλογές — σωστές: {wins}, "
            f"λανθασμένες: {len(newly_finished) - wins}",
            "",
        ]
        for item in newly_finished:
            mark = "✅" if item.get("correct_pick") else "❌"
            lines.append(
                f"{mark} {item['home_team']} {item.get('home_goals')}-"
                f"{item.get('away_goals')} {item['away_team']} | "
                f"{item.get('market')} {item.get('selection')}"
            )
        lines.extend([
            "",
            f"📈 Ιστορική επιτυχία νέων αγορών: "
            f"{history['accuracy_percent']:.1f}% "
            f"({history['correct_picks']}/{history['total_picks']})",
        ])
        send_telegram("\n".join(lines))
    else:
        print("No newly finished recommendations to report.")


if __name__ == "__main__":
    main()

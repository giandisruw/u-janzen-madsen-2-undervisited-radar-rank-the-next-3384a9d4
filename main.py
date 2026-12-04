#!/usr/bin/env python3
"""Undervisited Radar: rank the next Roblox breakout.

Reads a JSON snapshot of Roblox game records from stdin and prints a
ranked shortlist of game ids to stdout, one per line.

What counts as a breakout here is genuine, sustained momentum — not a
single viral day. A game only qualifies when it is still small
(total visits under 25,000) and its recent daily visits are rising
steadily. The score for each game combines:

  * Sustained growth: the recent 7-day average against the previous
    7-day average, plus the least-squares trend (slope) across the
    last 14 days. Steady, compounding growth scores high; flat or
    declining series score near zero or negative.
  * Trimmed recent average: the single largest day of the last 7 is
    dropped before averaging, so one big day cannot inflate the recent
    average even when it stays below the spike-penalty threshold.
  * Spike penalty: a series whose peak day is a large multiple of its
    median day is treated as a one-day spike, not momentum. Its growth
    score is scaled down in proportion to how much of its recent
    volume that single biggest day accounts for.
  * Consistency: the fraction of the last 7 days that sit at or above
    the previous 7-day average rewards games whose lift holds day
    after day instead of flashing once.
  * Quality signals: favorites per visit (players who bother to
    favourite are engaged) and average session length (longer sessions
    mean retention), both capped so a single extreme value cannot
    dominate.
  * Age: young games with rising visits rank higher; the age factor
    decays gently with days since release, so an old game needs a
    much stronger growth signal to outrank a fresh one.
  * Data sufficiency: a daily series shorter than a full week is
    weak momentum evidence, so the growth and consistency
    components are scaled by how much of a 7-day window the data
    actually covers. A game with a single day of visits cannot
    outrank steady growers on one good day plus good favorites.
  * Activity guard: a game with no recent traffic (or no daily data
    at all) has its whole score scaled down, so quiet games sink below
    genuinely rising ones and a week where nothing breaks out yields
    a short, conservative shortlist.

The final score is a weighted sum of the bounded components above.
Games scoring below 0.35 are dropped entirely, so a week where
nothing is genuinely rising yields an empty (or near-empty) list
instead of hype picks. Output is capped at the top 20 games, sorted
by score descending with ties broken by game id ascending, so
results are deterministic.

Input schema (stdin, a JSON object or array):
  Either a list of game records, or an object with a "games" list.
  Each record is an object with keys:
    "id" (str), "name" (str), "creator" (str),
    "total_visits" (number), "favorites" (number),
    "avg_session_length" (number, minutes or seconds),
    "days_since_release" (number),
    "daily_visits" (list of numbers, last 14 days, oldest first).

Output: one game id per line, highest ranked first. Malformed or
empty input produces no output and exit code 0. Stdlib only, no
network, no randomness.
"""

import json
import math
import sys

# Eligibility: only games still under 25k total visits can break out.
MAX_TOTAL_VISITS = 25000
# Never print more than the top 20.
MAX_SHORTLIST = 20
# Minimum score to appear at all. Pure flat/declining games score
# ~0.03-0.33 on the synthetic tests, while genuine sustained growers
# score ~0.55-1.1. The floor keeps a week where nothing breaks out
# from producing hype picks, while still admitting mild-but-real
# growers (a 1.3x recent-vs-older lift already scores ~0.39).
MIN_SCORE = 0.35

# Weights of the five score components (they sum to 1.0).
W_GROWTH = 0.45
W_CONSISTENCY = 0.20
W_FAVORITES = 0.15
W_SESSION = 0.10
W_AGE = 0.10


def _to_float(value, default=0.0):
    """Coerce a value to float, returning default for anything unusable."""
    try:
        if isinstance(value, bool):
            return default
        number = float(value)
        if math.isnan(number) or math.isinf(number):
            return default
        return number
    except (TypeError, ValueError):
        return default


def _least_squares_slope(series):
    """Least-squares slope of a daily-visits series (change per day)."""
    n = len(series)
    if n < 2:
        return 0.0
    mean_x = (n - 1) / 2.0
    mean_y = sum(series) / n
    numerator = sum(
        (x - mean_x) * (y - mean_y) for x, y in enumerate(series)
    )
    denominator = sum((x - mean_x) ** 2 for x in range(n))
    if denominator == 0:
        return 0.0
    return numerator / denominator


def _median(values):
    """Median of a list of numbers (0.0 when empty)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _trimmed_mean(values):
    """Mean of a window with its single largest day dropped.

    Only applied to a full 7-day window; shorter windows are too
    small to trim safely and keep their plain mean.
    """
    if len(values) >= 7:
        trimmed = sorted(values)[:-1]
        return sum(trimmed) / len(trimmed)
    if values:
        return sum(values) / len(values)
    return 0.0


def _clean_daily(raw):
    """Sanitise the daily-visits list: keep non-negative numbers only."""
    if not isinstance(raw, list):
        return []
    cleaned = []
    for value in raw:
        if isinstance(value, bool):
            continue
        if not isinstance(value, (int, float)):
            continue
        number = _to_float(value)
        if number >= 0:
            cleaned.append(number)
    # Only the last 14 days matter.
    return cleaned[-14:]


def _growth_component(daily):
    """Growth score from recent-vs-older averages plus regression slope.

    Returns (growth, recent_avg, older_avg).
    """
    if len(daily) >= 7:
        older = daily[:-7]
        recent = daily[-7:]
        older_avg = sum(older) / len(older) if older else 0.0
        recent_avg = _trimmed_mean(recent)
    elif daily:
        recent_avg = sum(daily) / len(daily)
        older_avg = recent_avg
    else:
        recent_avg = 0.0
        older_avg = 0.0

    if older_avg > 0:
        # Log-scaled so doubling scores ~0.69 and 10x scores ~2.3.
        growth = math.log(recent_avg / older_avg)
    elif recent_avg > 0:
        growth = math.log(2.0)  # Newly appearing visits: credit a doubling.
    else:
        growth = 0.0

    # Slope normalised by the series mean: relative daily growth rate.
    mean_daily = sum(daily) / len(daily) if daily else 0.0
    if mean_daily > 0 and len(daily) >= 3:
        growth += 0.5 * (_least_squares_slope(daily) / mean_daily)

    # Bound growth to [-1, 3] so extremes cannot dominate.
    growth = max(-1.0, min(3.0, growth))

    # Spike penalty: one huge day should not masquerade as momentum.
    if daily:
        peak = max(daily)
        median = _median(daily)
        if median > 0 and peak > 3.0 * median:
            total_daily = sum(daily)
            share = peak / total_daily if total_daily > 0 else 0.0
            # The more of the series the peak day owns, the harsher cut.
            spike_factor = max(0.25, 1.0 - share)
            growth *= spike_factor

    return growth, recent_avg, older_avg


def _consistency_component(daily, older_avg):
    """Share of the last 7 days at or above the older average."""
    if len(daily) >= 7 and older_avg > 0:
        recent = daily[-7:]
        return sum(1 for v in recent if v >= older_avg) / len(recent)
    if daily:
        return 1.0 if all(v > 0 for v in daily) else 0.0
    return 0.0


def score_game(game):
    """Return the momentum score for one eligible game record."""
    daily = _clean_daily(game.get("daily_visits"))

    total = _to_float(game.get("total_visits"))
    favorites = _to_float(game.get("favorites"))
    session = _to_float(game.get("avg_session_length"))
    age = _to_float(game.get("days_since_release"))

    growth, recent_avg, older_avg = _growth_component(daily)
    consistency = _consistency_component(daily, older_avg)

    # Data sufficiency: a series shorter than a full week is weak
    # momentum evidence. Scale the growth and consistency components
    # by how much of a 7-day window the data actually covers, so a
    # game with a single day of visits cannot outrank steady growers
    # on the strength of one good day plus good favorites. Full
    # 7-day (or longer) series are unaffected.
    if len(daily) < 7:
        data_factor = len(daily) / 7.0
        growth *= data_factor
        consistency *= data_factor

    # Favorites per visit (capped) and session length (capped).
    fav_rate = favorites / total if total > 0 else 0.0
    favorites_score = min(fav_rate / 0.05, 1.0)  # 5% favourite rate is excellent.
    session_score = min(session / 30.0, 1.0)  # 30+ min average session is excellent.

    # Age: young and rising ranks higher; old games decay gently.
    if age <= 0:
        age_score = 1.0
    else:
        age_score = 1.0 / (1.0 + age / 60.0)

    score = (
        W_GROWTH * growth
        + W_CONSISTENCY * consistency
        + W_FAVORITES * favorites_score
        + W_SESSION * session_score
        + W_AGE * age_score
    )

    # Activity guard: a game with no recent traffic (or no daily data
    # at all) cannot be a breakout candidate, however good its
    # favorites or session length look. Scale the whole score down so
    # quiet games sink below genuinely rising ones, and so a
    # "nothing breaks out" week produces a short, conservative
    # shortlist.
    if not daily:
        score *= 0.5
    elif recent_avg <= 0:
        score *= 0.25

    return score


def load_snapshot(raw):
    """Parse stdin text into a list of game records (or [] on failure)."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if isinstance(data, list):
        return [g for g in data if isinstance(g, dict)]
    if isinstance(data, dict):
        for key in ("games", "data", "records", "snapshot"):
            value = data.get(key)
            if isinstance(value, list):
                return [g for g in value if isinstance(g, dict)]
    return []


def main():
    raw = sys.stdin.read()
    games = load_snapshot(raw)

    ranked = []
    for game in games:
        game_id = game.get("id")
        if not isinstance(game_id, str) or not game_id:
            continue
        total = _to_float(game.get("total_visits"))
        if total >= MAX_TOTAL_VISITS:
            continue
        score = score_game(game)
        if score < MIN_SCORE:
            continue
        ranked.append((score, game_id))

    ranked.sort(key=lambda item: (-item[0], item[1]))
    for _, game_id in ranked[:MAX_SHORTLIST]:
        sys.stdout.write(game_id + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

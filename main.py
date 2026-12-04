#!/usr/bin/env python3
"""Undervisited Radar: rank the next Roblox breakout.

Reads one JSON snapshot of Roblox game records from stdin and writes a
ranked shortlist of game ids to stdout, one per line.

Ranking logic (genuine momentum, not spikes):
  * Only games with total visits < 25,000 are eligible.
  * Growth: fit a least-squares slope over the last 14 daily visit counts
    and compare the recent 7-day average against the previous 7-day
    average. Sustained, compounding growth scores high; a flat or
    declining series scores near zero or negative.
  * Trimmed recent average: the single largest day of the last 7 is
    dropped before averaging, so one big day cannot inflate the recent
    average even when it stays below the spike-penalty threshold.
  * Spike penalty: a series whose peak day is a large multiple of its
    median daily visits is treated as a one-day spike, not momentum.
    Its growth score is scaled down proportionally to how much of its
    recent volume the single biggest day accounts for.
  * Consistency: the fraction of the last 7 days that are at or above
    the previous 7-day average rewards games whose lift holds day after
    day instead of flashing once.
  * Quality signals: favorites per visit (players who bother to
    favourite are engaged) and average session length (longer sessions
    mean retention), both capped so a single extreme value cannot
    dominate.
  * Age: young games with rising visits rank higher; the age factor
    gently decays with days since release, so an old game needs a much
    stronger growth signal to outrank a fresh one.
  * Activity guard: a game with no recent traffic (or no daily data at
    all) has its whole score scaled down, so quiet games sink below
    genuinely rising ones and a week where nothing breaks out yields a
    short, conservative shortlist.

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

Output: one game id per line, highest ranked first. Malformed or empty
input produces no output and exit code 0. Stdlib only, no network,
no randomness.
"""

import json
import math
import sys

MAX_TOTAL_VISITS = 25000
MAX_SHORTLIST = 20
# Minimum score to appear at all: pure flat/declining games score
# ~0.03-0.33 on the synthetic tests, while genuine sustained growers
# score ~0.55-1.1. The floor keeps a week where nothing breaks out
# from producing hype picks, while still admitting mild-but-real
# growers (a 1.3x recent-vs-older lift already scores ~0.39).
MIN_SCORE = 0.35

# Component weights.
W_GROWTH = 0.45
W_CONSISTENCY = 0.20
W_FAVORITES = 0.15
W_SESSION = 0.10
W_AGE = 0.10


def _num(value, default=0.0):
    """Coerce a value to float, returning default for anything unusable."""
    try:
        if isinstance(value, bool):
            return default
        result = float(value)
        if math.isnan(result) or math.isinf(result):
            return default
        return result
    except (TypeError, ValueError):
        return default


def _slope(series):
    """Least-squares slope of a daily-visits series (per-day change)."""
    n = len(series)
    if n < 2:
        return 0.0
    mean_x = (n - 1) / 2.0
    mean_y = sum(series) / n
    num = sum((x - mean_x) * (y - mean_y) for x, y in enumerate(series))
    den = sum((x - mean_x) ** 2 for x in range(n))
    if den == 0:
        return 0.0
    return num / den


def _median(values):
    """Median of a list of numbers (0.0 when empty)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _trimmed_mean(values):
    """Mean of a window with its single largest day dropped.

    Only applied to a full 7-day window; shorter windows are too small
    to trim safely and keep their plain mean.
    """
    if len(values) >= 7:
        trimmed = sorted(values)[:-1]
        return sum(trimmed) / len(trimmed)
    if values:
        return sum(values) / len(values)
    return 0.0


def score_game(game):
    """Return the momentum score for one eligible game record."""
    raw_daily = game.get("daily_visits") or []
    if not isinstance(raw_daily, list):
        raw_daily = []
    daily = [
        _num(v)
        for v in raw_daily
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    ]
    daily = [v for v in daily if v >= 0]
    if len(daily) > 14:
        daily = daily[-14:]

    total = _num(game.get("total_visits"))
    favorites = _num(game.get("favorites"))
    session = _num(game.get("avg_session_length"))
    age = _num(game.get("days_since_release"))

    # ---- Growth: recent vs older 7-day averages, plus regression slope.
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
        ratio = recent_avg / older_avg
        # Log-scaled so doubling scores ~0.69 and 10x scores ~2.3.
        growth = math.log(ratio)
    elif recent_avg > 0:
        growth = math.log(2.0)  # Newly appearing visits: credit a doubling.
    else:
        growth = 0.0

    # Slope normalised by the series mean: relative daily growth rate.
    mean_daily = sum(daily) / len(daily) if daily else 0.0
    if mean_daily > 0 and len(daily) >= 3:
        slope = _slope(daily)
        growth += 0.5 * (slope / mean_daily)

    # Bound growth to [-1, 3] so extremes cannot dominate.
    growth = max(-1.0, min(3.0, growth))

    # ---- Spike penalty: one huge day should not masquerade as momentum.
    if daily:
        peak = max(daily)
        med = _median(daily)
        total_daily = sum(daily)
        if med > 0 and peak > 3.0 * med:
            # The more of the series the peak day owns, the harsher the cut.
            share = peak / total_daily if total_daily > 0 else 0.0
            spike_factor = max(0.25, 1.0 - share)
        else:
            spike_factor = 1.0
    else:
        spike_factor = 1.0

    growth *= spike_factor

    # ---- Consistency: share of the last 7 days at/above the older average.
    if len(daily) >= 7 and older_avg > 0:
        recent = daily[-7:]
        consistency = sum(1 for v in recent if v >= older_avg) / len(recent)
    elif daily:
        consistency = 1.0 if all(v > 0 for v in daily) else 0.0
    else:
        consistency = 0.0

    # ---- Favorites per visit (capped) and session length (capped).
    if total > 0:
        fav_rate = favorites / total
    else:
        fav_rate = 0.0
    favorites_score = min(fav_rate / 0.05, 1.0)  # 5% favourite rate is excellent.

    session_score = min(session / 30.0, 1.0)  # 30+ min average session is excellent.

    # ---- Age: young and rising ranks higher; old games decay gently.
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

    # ---- Activity guard: a game with no recent traffic (or no daily data
    # at all) cannot be a breakout candidate, however good its favorites
    # or session length look. Scale the whole score down so quiet games
    # sink below genuinely rising ones, and so a "nothing breaks out"
    # week produces a short, conservative shortlist.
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
        total = _num(game.get("total_visits"))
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

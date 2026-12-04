# Undervisited Radar: Rank the Next Roblox Breakout

[![Rank](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/giandisruw/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/rank.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![Reward](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/giandisruw/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/reward.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![Competition](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)

An offline program that ranks undervisited Roblox games by genuine momentum — built for the [Undervisited Radar: Rank the Next Roblox Breakout](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4) bounty on [make.fun](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4).

## How it works

**Input (JSON snapshot on stdin).** Either a list of game records, or an object with a `games` list. Each record:

```json
{
  "id": "game-123",
  "name": "Obby Adventure",
  "creator": "someone",
  "total_visits": 12000,
  "favorites": 400,
  "avg_session_length": 18,
  "days_since_release": 20,
  "daily_visits": [12, 15, 14, 18, 22, 25, 30, 38, 45, 52, 60, 71, 80, 95]
}
```

**Ranking logic, in plain words.** Only games with fewer than 25,000 total visits are eligible. Each eligible game is scored on:

- **Sustained growth** — the recent 7-day average of daily visits versus the previous 7 days, plus the trend (regression slope) across the last 14 days. Steady, compounding growth scores high.
- **Trimmed recent average** — the single largest day of the last 7 is dropped before averaging, so one big day cannot inflate the recent average even when it stays below the spike-penalty threshold.
- **Spike penalty** — if one day is a huge multiple of the game's median day, the growth score is scaled down: a single viral day is not momentum.
- **Consistency** — how many of the last 7 days sit at or above the older average. A lift that holds day after day beats a one-day flash.
- **Favorites per visit and session length** — engaged players (favourites, longer sessions) add points, but both are capped so no single extreme value dominates.
- **Age** — young games with rising visits rank higher; older games need a stronger growth signal to outrank fresh ones.
- **Data sufficiency** — a daily series shorter than a full week is weak momentum evidence, so the growth and consistency components are scaled by how much of a 7-day window the data covers. A game with a single day of visits cannot outrank steady growers on one good day plus good favorites.
- **Activity guard** — a game with no recent traffic has its score scaled down, so a quiet week produces a short, conservative shortlist instead of hype.

**Output.** One game id per line on stdout, best first, capped at the top 20. Ties break by game id, so the output is fully deterministic. No network, no randomness, Python 3 standard library only.

**How to run:**

```bash
cat snapshot.json | python3 main.py
```

Malformed or empty input produces no output and exits 0.

## Testing

Synthetic snapshots in `/tmp/radar-tests2/` (`quiet.json`, `viral.json`, `nothing.json`) were run through the fresh `main.py` twice each; all runs were byte-identical (deterministic).

- **Quiet week** (`quiet.json`, flat/declining visits, one game over 25k total visits): output was **empty** — no game cleared the 0.35 minimum score, and the over-25k game was correctly excluded. No hype picks in a quiet week.
- **Viral week** (`viral.json`, one sustained breakout + one single-day spike + one steady game, one game over 25k): output was `viral-sustained-a`, `viral-steady-c`, `viral-spike-b`. The spike game ranked **below** the sustained-growth game (3rd vs 1st), and the over-25k game was excluded.
- **Nothing breaks out** (`nothing.json`, all flat): output was **empty** — every game scored below the minimum, so no false breakout was claimed.
- **Malformed input** (empty stdin, invalid JSON, `[]`, `{"games": "nope"}`): exit code 0, no output, no error.

Component scores measured during testing: flat games scored 0.23–0.29, the declining game −0.33, the single-day spike 0.42, the steady grower 0.55, the genuine sustained breakout 0.97 — which is why the 0.35 minimum-score floor sits where it does. Data-sufficiency probe: a game with a single day of visits but maxed-out favorites/session/age scored 0.542 before the fix (above the steady grower) and 0.371 after it — now below both the steady grower (0.55) and the spike game (0.42).

## License

MIT — see [LICENSE](LICENSE).

---

Built for make.fun — referral code `0txwmf1m`.

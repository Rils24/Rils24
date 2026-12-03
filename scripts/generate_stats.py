"""Generate monochrome GitHub stats cards (stats, streak, contribution graph) as SVG.

Runs in GitHub Actions with GITHUB_TOKEN. Usage:
    python scripts/generate_stats.py <username> <display_name> <output_dir>
"""

import json
import math
import os
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html import escape

API = "https://api.github.com/graphql"

BG = "#0a0a0a"
BORDER = "#3a3a3a"
TEXT = "#e6e6e6"
MUTED = "#9a9a9a"
DIM = "#2a2a2a"
FONT = "'Segoe UI', Ubuntu, 'Helvetica Neue', Sans-Serif"


def gql(query, variables, token):
    req = urllib.request.Request(
        API,
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={"Authorization": f"bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        body = json.load(resp)
    if body.get("errors"):
        raise RuntimeError(body["errors"])
    return body["data"]


PROFILE_Q = """
query($login: String!) {
  user(login: $login) {
    createdAt
    followers { totalCount }
    pullRequests { totalCount }
    issues { totalCount }
    repositoriesContributedTo(first: 1, contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, REPOSITORY]) { totalCount }
    repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC) { nodes { stargazerCount } }
    contributionsCollection { totalPullRequestReviewContributions }
  }
}
"""

YEAR_Q = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      totalCommitContributions
      restrictedContributionsCount
      contributionCalendar { weeks { contributionDays { date contributionCount } } }
    }
  }
}
"""


def fetch(login, token):
    profile = gql(PROFILE_Q, {"login": login}, token)["user"]
    created = datetime.fromisoformat(profile["createdAt"].replace("Z", "+00:00"))
    now = datetime.now(timezone.utc)

    days = {}
    commits_this_year = 0
    for year in range(created.year, now.year + 1):
        start = max(created, datetime(year, 1, 1, tzinfo=timezone.utc))
        end = min(now, datetime(year, 12, 31, 23, 59, 59, tzinfo=timezone.utc))
        coll = gql(YEAR_Q, {"login": login, "from": start.isoformat(), "to": end.isoformat()}, token)[
            "user"
        ]["contributionsCollection"]
        if year == now.year:
            commits_this_year = coll["totalCommitContributions"] + coll["restrictedContributionsCount"]
        for week in coll["contributionCalendar"]["weeks"]:
            for d in week["contributionDays"]:
                day = date.fromisoformat(d["date"])
                if day <= now.date():
                    days[day] = d["contributionCount"]

    return {
        "stars": sum(r["stargazerCount"] for r in profile["repositories"]["nodes"]),
        "commits": commits_this_year,
        "prs": profile["pullRequests"]["totalCount"],
        "issues": profile["issues"]["totalCount"],
        "contributed": profile["repositoriesContributedTo"]["totalCount"],
        "followers": profile["followers"]["totalCount"],
        "reviews": profile["contributionsCollection"]["totalPullRequestReviewContributions"],
        "days": dict(sorted(days.items())),
        "year": now.year,
        "today": now.date(),
    }


# ---------- calculations ----------

def rank(s):
    """Same idea as github-readme-stats: weighted percentile -> letter grade."""
    exp_cdf = lambda x: 1 - 2 ** -x
    log_cdf = lambda x: x / (1 + x)
    parts = [
        (2, exp_cdf(s["commits"] / 250)),
        (3, exp_cdf(s["prs"] / 50)),
        (1, exp_cdf(s["issues"] / 25)),
        (1, exp_cdf(s["reviews"] / 2)),
        (4, log_cdf(s["stars"] / 50)),
        (1, log_cdf(s["followers"] / 10)),
    ]
    total_w = sum(w for w, _ in parts)
    percentile = (1 - sum(w * v for w, v in parts) / total_w) * 100
    for threshold, level in zip(
        [1, 12.5, 25, 37.5, 50, 62.5, 75, 87.5, 100],
        ["S", "A+", "A", "A-", "B+", "B", "B-", "C+", "C"],
    ):
        if percentile <= threshold:
            return level, percentile
    return "C", percentile


def streaks(days, today):
    dates = list(days)
    total = sum(days.values())
    first = dates[0] if dates else today

    longest, longest_range = 0, (today, today)
    run, run_start = 0, None
    for d in dates:
        if days[d] > 0:
            if run == 0:
                run_start = d
            run += 1
            if run > longest:
                longest, longest_range = run, (run_start, d)
        else:
            run = 0

    # current streak: today may still be empty without breaking the streak
    cur, cur_end, d = 0, None, today
    if days.get(d, 0) == 0:
        d -= timedelta(days=1)
    while days.get(d, 0) > 0:
        cur += 1
        cur_end = cur_end or d
        d -= timedelta(days=1)
    cur_range = (d + timedelta(days=1), cur_end) if cur else (today, today)

    return total, first, cur, cur_range, longest, longest_range


def fmt_date(d, with_year=True):
    return f"{d.strftime('%b')} {d.day}, {d.year}" if with_year else f"{d.strftime('%b')} {d.day}"


def fmt_range(r, today):
    a, b = r
    if a == b:
        return fmt_date(a, a.year != today.year)
    if a.year == b.year:
        # "Nov 23 - Nov 30, 2025", or "Dec 1 - Dec 3" for the current year
        return f"{fmt_date(a, False)} - {fmt_date(b, b.year != today.year)}"
    return f"{fmt_date(a)} - {fmt_date(b)}"


# ---------- SVG cards ----------

def card(width, height, body):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="{FONT}">'
        f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="6" '
        f'fill="{BG}" stroke="{BORDER}"/>{body}</svg>'
    )


ICONS = {
    # simple outline icons, 16x16 box
    "star": '<path d="M8 1.5l1.9 4 4.3.5-3.2 3 .9 4.3L8 11.1 4.1 13.3l.9-4.3-3.2-3 4.3-.5z" fill="none" stroke="{c}" stroke-width="1.3" stroke-linejoin="round"/>',
    "commit": '<circle cx="8" cy="8" r="3" fill="none" stroke="{c}" stroke-width="1.4"/><path d="M1 8h4M11 8h4" stroke="{c}" stroke-width="1.4"/>',
    "pr": '<circle cx="4" cy="3.5" r="2" fill="none" stroke="{c}" stroke-width="1.3"/><circle cx="4" cy="12.5" r="2" fill="none" stroke="{c}" stroke-width="1.3"/><circle cx="12" cy="12.5" r="2" fill="none" stroke="{c}" stroke-width="1.3"/><path d="M4 5.5v5M12 10.5V6a2 2 0 0 0-2-2H7.5" fill="none" stroke="{c}" stroke-width="1.3"/>',
    "issue": '<circle cx="8" cy="8" r="6.3" fill="none" stroke="{c}" stroke-width="1.3"/><circle cx="8" cy="8" r="1.4" fill="{c}"/>',
    "repo": '<path d="M3 2.5h8.5a1 1 0 0 1 1 1v10H4.5a1.5 1.5 0 0 1 0-3h8M3 2.5v9.5" fill="none" stroke="{c}" stroke-width="1.3" stroke-linejoin="round"/>',
}


def stats_svg(s, name):
    level, pct = rank(s)
    rows = [
        ("star", "Total Stars Earned:", s["stars"]),
        ("commit", f"Total Commits ({s['year']}):", s["commits"]),
        ("pr", "Total PRs:", s["prs"]),
        ("issue", "Total Issues:", s["issues"]),
        ("repo", "Contributed to (last year):", s["contributed"]),
    ]
    body = f'<text x="25" y="38" font-size="16" font-weight="600" fill="{TEXT}">{escape(name)}\'s GitHub Stats</text>'
    for i, (icon, label, value) in enumerate(rows):
        y = 72 + i * 25
        body += f'<g transform="translate(25,{y - 12})">{ICONS[icon].format(c=MUTED)}</g>'
        body += f'<text x="50" y="{y}" font-size="13" font-weight="600" fill="{TEXT}">{label}</text>'
        body += f'<text x="245" y="{y}" font-size="13" font-weight="700" fill="{TEXT}">{value:,}</text>'

    r = 40
    circ = 2 * math.pi * r
    progress = circ * (1 - (100 - pct) / 100)
    cx, cy = 360, 105
    body += (
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{DIM}" stroke-width="6"/>'
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{TEXT}" stroke-width="6" '
        f'stroke-linecap="round" stroke-dasharray="{circ:.2f}" stroke-dashoffset="{progress:.2f}" '
        f'transform="rotate(-90 {cx} {cy})">'
        f'<animate attributeName="stroke-dashoffset" from="{circ:.2f}" to="{progress:.2f}" dur="1.2s" fill="freeze"/></circle>'
        f'<text x="{cx}" y="{cy + 9}" text-anchor="middle" font-size="26" font-weight="800" fill="{TEXT}">{level}</text>'
    )
    return card(440, 200, body)


def streak_svg(s):
    total, first, cur, cur_range, longest, longest_range = streaks(s["days"], s["today"])
    today = s["today"]
    cols = [85, 230, 367]
    body = (
        f'<line x1="165" y1="40" x2="165" y2="160" stroke="{BORDER}"/>'
        f'<line x1="295" y1="40" x2="295" y2="160" stroke="{BORDER}"/>'
    )
    # total
    body += (
        f'<text x="{cols[0]}" y="98" text-anchor="middle" font-size="28" font-weight="700" fill="{TEXT}">{total:,}</text>'
        f'<text x="{cols[0]}" y="128" text-anchor="middle" font-size="14" fill="{TEXT}">Total Contributions</text>'
        f'<text x="{cols[0]}" y="152" text-anchor="middle" font-size="11" fill="{MUTED}">{fmt_date(first)} - Present</text>'
    )
    # current (ring + flame)
    cx = cols[1]
    body += (
        f'<circle cx="{cx}" cy="80" r="38" fill="none" stroke="{TEXT}" stroke-width="5"/>'
        f'<rect x="{cx - 13}" y="35" width="26" height="14" fill="{BG}"/>'
        f'<path d="M{cx} 30 c 6 7 9 11 9 16 a 9 9 0 0 1 -18 0 c 0 -4 2 -7 4 -9 c 0 3 1 5 3 6 c 0 -5 1 -9 2 -13 z" fill="{TEXT}"/>'
        f'<text x="{cx}" y="92" text-anchor="middle" font-size="30" font-weight="700" fill="{TEXT}">{cur}</text>'
        f'<text x="{cx}" y="140" text-anchor="middle" font-size="14" font-weight="700" fill="{TEXT}">Current Streak</text>'
        f'<text x="{cx}" y="162" text-anchor="middle" font-size="11" fill="{MUTED}">{fmt_range(cur_range, today) if cur else "No streak yet"}</text>'
    )
    # longest
    body += (
        f'<text x="{cols[2]}" y="98" text-anchor="middle" font-size="28" font-weight="700" fill="{TEXT}">{longest}</text>'
        f'<text x="{cols[2]}" y="128" text-anchor="middle" font-size="14" fill="{TEXT}">Longest Streak</text>'
        f'<text x="{cols[2]}" y="152" text-anchor="middle" font-size="11" fill="{MUTED}">{fmt_range(longest_range, today) if longest else "-"}</text>'
    )
    return card(440, 200, body)


def graph_svg(s, name, n_days=31):
    days = s["days"]
    today = s["today"]
    series = [(today - timedelta(days=n_days - 1 - i)) for i in range(n_days)]
    values = [days.get(d, 0) for d in series]

    W, H = 900, 320
    left, right, top, bottom = 60, 30, 60, 60
    pw, ph = W - left - right, H - top - bottom
    vmax = max(max(values), 4)
    step = max(1, math.ceil(vmax / 5))
    vmax = step * math.ceil(vmax / step)

    x = lambda i: left + pw * i / (n_days - 1)
    y = lambda v: top + ph * (1 - v / vmax)

    body = f'<text x="{W / 2}" y="34" text-anchor="middle" font-size="16" font-weight="600" fill="{TEXT}">{escape(name)}\'s Contribution Graph</text>'
    # grid + y labels
    for v in range(0, vmax + 1, step):
        body += f'<line x1="{left}" y1="{y(v):.1f}" x2="{W - right}" y2="{y(v):.1f}" stroke="{DIM}" stroke-dasharray="3 4"/>'
        body += f'<text x="{left - 10}" y="{y(v) + 4:.1f}" text-anchor="end" font-size="10" fill="{MUTED}">{v}</text>'
    # x labels
    for i, d in enumerate(series):
        body += f'<text x="{x(i):.1f}" y="{top + ph + 18}" text-anchor="middle" font-size="10" fill="{MUTED}">{d.day}</text>'
    # axes
    body += (
        f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + ph}" stroke="{MUTED}"/>'
        f'<line x1="{left}" y1="{top + ph}" x2="{W - right}" y2="{top + ph}" stroke="{MUTED}"/>'
        f'<text x="{W / 2}" y="{H - 14}" text-anchor="middle" font-size="12" font-weight="600" fill="{TEXT}">Days</text>'
        f'<text transform="translate(20 {top + ph / 2}) rotate(-90)" text-anchor="middle" font-size="12" font-weight="600" fill="{TEXT}">Contributions</text>'
    )
    # Images in a README cannot react to the mouse, so the "interaction" is an
    # entrance animation: the line and area are revealed left to right by a
    # growing clip, each point pops in as the reveal reaches it, values appear
    # above the points, and the peak and today keep pulsing.
    start, dur = 0.3, 2.4  # seconds
    at = lambda i: start + dur * i / (n_days - 1)

    total = sum(values)
    body += f'<text x="{W - right}" y="34" text-anchor="end" font-size="11" fill="{MUTED}">Last {n_days} days · {total:,} contributions</text>'

    pts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(values))
    area = f"{left},{top + ph} {pts} {W - right},{top + ph}"
    body += (
        '<style>'
        '.dot{opacity:0;transform-box:fill-box;transform-origin:center;animation:pop .45s cubic-bezier(.3,1.6,.5,1) forwards}'
        '.val{opacity:0;animation:rise .5s ease-out forwards}'
        '@keyframes pop{from{opacity:0;transform:scale(0)}to{opacity:1;transform:scale(1)}}'
        '@keyframes rise{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}'
        '</style>'
        f'<defs><linearGradient id="fade" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{TEXT}" stop-opacity="0.22"/><stop offset="1" stop-color="{TEXT}" stop-opacity="0"/>'
        f'</linearGradient>'
        f'<clipPath id="reveal"><rect x="{left - 5}" y="0" width="0" height="{H}">'
        f'<animate attributeName="width" from="0" to="{pw + 10}" begin="{start}s" dur="{dur}s" fill="freeze" calcMode="spline" keySplines=".4 0 .2 1" keyTimes="0;1"/>'
        f'</rect></clipPath></defs>'
        f'<g clip-path="url(#reveal)">'
        f'<polygon points="{area}" fill="url(#fade)"/>'
        f'<polyline points="{pts}" fill="none" stroke="{TEXT}" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>'
        f'</g>'
    )

    peak = max(range(n_days), key=lambda i: values[i])
    for i, v in enumerate(values):
        cx, cy = f"{x(i):.1f}", f"{y(v):.1f}"
        body += (
            f'<circle class="dot" style="animation-delay:{at(i):.2f}s" cx="{cx}" cy="{cy}" r="3.2" fill="{TEXT}">'
            f'<title>{fmt_date(series[i])}: {v} contributions</title></circle>'
        )
        # label only local peaks, so numbers never sit on top of a rising line
        is_peak = v >= (values[i - 1] if i > 0 else 0) and v >= (values[i + 1] if i < n_days - 1 else 0)
        if v > 0 and is_peak:
            body += (
                f'<text class="val" style="animation-delay:{at(i) + 0.15:.2f}s" x="{cx}" y="{y(v) - 10:.1f}" '
                f'text-anchor="middle" font-size="10" font-weight="600" fill="{TEXT}">{v}</text>'
            )

    # pulsing rings on the busiest day and on today
    end = start + dur + 0.3
    for i in sorted({peak, n_days - 1}):
        if values[i] == 0 and i == peak:
            continue
        body += (
            f'<circle cx="{x(i):.1f}" cy="{y(values[i]):.1f}" r="4" fill="none" stroke="{TEXT}" stroke-width="1.5" opacity="0">'
            f'<animate attributeName="r" values="4;13" dur="1.6s" begin="{end:.2f}s" repeatCount="indefinite"/>'
            f'<animate attributeName="opacity" values="0.9;0" dur="1.6s" begin="{end:.2f}s" repeatCount="indefinite"/>'
            f'</circle>'
        )
    return card(W, H, body)


def main():
    login, name, out = sys.argv[1], sys.argv[2], sys.argv[3]
    token = os.environ["GITHUB_TOKEN"]
    s = fetch(login, token)
    os.makedirs(out, exist_ok=True)
    for fname, svg in [
        ("stats.svg", stats_svg(s, name)),
        ("streak.svg", streak_svg(s)),
        ("graph.svg", graph_svg(s, name)),
    ]:
        with open(os.path.join(out, fname), "w", encoding="utf-8") as f:
            f.write(svg)
        print("wrote", fname)


if __name__ == "__main__":
    main()

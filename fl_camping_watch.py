#!/usr/bin/env python3
"""Read-only Florida State Parks availability checker."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from camply.containers import SearchWindow
from camply.search import SearchFloridaStateParks


ALLOWED_TYPES = {"rv or tent": 0, "tent only": 1}
RESERVATION_ROOT = "https://reserve.floridastateparks.org/Web/"


def as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def load_parks(path: Path) -> list[dict[str, Any]]:
    parks = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parks, list) or not parks:
        raise ValueError(f"Park config must be a non-empty JSON list: {path}")
    for park in parks:
        for required in ("rank", "name", "park_id"):
            if required not in park:
                raise ValueError(f"Park entry is missing {required!r}: {park}")
    return sorted(parks, key=lambda park: int(park["rank"]))


def search_sites(parks: list[dict[str, Any]], lookahead_days: int) -> list[Any]:
    start = datetime.now(ZoneInfo("America/New_York")).date()
    end = start + timedelta(days=lookahead_days)
    window = SearchWindow(
        start_date=datetime.combine(start, datetime.min.time()),
        end_date=datetime.combine(end, datetime.min.time()),
    )
    finder = SearchFloridaStateParks(
        search_window=window,
        recreation_area=[int(park["park_id"]) for park in parks],
        weekends_only=False,
        nights=2,
    )
    return finder.get_matching_campsites(log=False, verbose=False, continuous=False)


def two_night_windows(site: Any) -> list[tuple[date, date]]:
    """Expand an available date span into its valid two-night check-in windows."""
    start = as_date(site.booking_date)
    end = as_date(site.booking_end_date)
    if end <= start:
        return []

    windows: list[tuple[date, date]] = []
    check_in = start
    while check_in + timedelta(days=2) <= end:
        windows.append((check_in, check_in + timedelta(days=2)))
        check_in += timedelta(days=1)
    return windows


def find_group_matches(
    parks: list[dict[str, Any]], available_sites: list[Any]
) -> list[dict[str, Any]]:
    parks_by_id = {int(park["park_id"]): park for park in parks}
    grouped: dict[tuple[int, date, date], dict[str, dict[str, Any]]] = defaultdict(dict)

    for site in available_sites:
        park_id = int(site.recreation_area_id)
        park = parks_by_id.get(park_id)
        if park is None:
            continue

        campsite_type = " ".join(str(site.campsite_type or "").casefold().split())
        if campsite_type not in ALLOWED_TYPES:
            continue

        site_id = str(site.campsite_id)
        record = {
            "site_id": site_id,
            "site_name": str(site.campsite_site_name or site_id),
            "site_type": str(site.campsite_type),
            "facility": str(site.facility_name or "Campground"),
            "facility_id": str(site.facility_id),
            "booking_url": str(site.booking_url or RESERVATION_ROOT),
        }
        for check_in, check_out in two_night_windows(site):
            grouped[(park_id, check_in, check_out)].setdefault(site_id, record)

    matches: list[dict[str, Any]] = []
    for (park_id, check_in, check_out), site_map in grouped.items():
        ordered_sites = sorted(
            site_map.values(),
            key=lambda site: (
                ALLOWED_TYPES[" ".join(site["site_type"].casefold().split())],
                site["site_name"],
            ),
        )
        if len(ordered_sites) < 2:
            continue

        park = parks_by_id[park_id]
        selected = ordered_sites[:2]
        category_score = sum(
            ALLOWED_TYPES[" ".join(site["site_type"].casefold().split())]
            for site in selected
        )
        site_ids = sorted(site["site_id"] for site in ordered_sites)
        match_key = f"{park_id}|{check_in.isoformat()}|{check_out.isoformat()}|{'|'.join(site_ids)}"
        matches.append(
            {
                "key": match_key,
                "rank": int(park["rank"]),
                "park_id": park_id,
                "park_name": str(park["name"]),
                "check_in": check_in.isoformat(),
                "check_out": check_out.isoformat(),
                "site_count": len(ordered_sites),
                "category_score": category_score,
                "sites": ordered_sites,
            }
        )

    return sorted(
        matches,
        key=lambda match: (
            match["rank"],
            match["check_in"],
            match["category_score"],
        ),
    )


def render_report(parks: list[dict[str, Any]], matches: list[dict[str, Any]], days: int) -> str:
    checked = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Florida State Parks camping availability",
        "",
        f"Checked: {checked}",
        f"Search horizon: today through {days} days ahead; stay length: 2 nights.",
        "Requirement: at least 2 sites in the same park for the same dates.",
        "Site preference: RV or Tent first, Tent Only second.",
        "Park order follows the configured Miami proximity order; it is not drive-time routing.",
        "",
        "## Matches",
        "",
    ]
    if not matches:
        lines.append("No matching two-site, two-night windows were returned for the configured parks.")
    else:
        for match in matches:
            lines.append(
                f"### #{match['rank']} {match['park_name']} — {match['check_in']} to "
                f"{match['check_out']} ({match['site_count']} sites)"
            )
            lines.append("")
            lines.append(f"[Open park reservation page]({RESERVATION_ROOT}#!park/{match['park_id']})")
            for site in match["sites"]:
                lines.append(
                    f"- {site['site_type']}: {site['site_name']} ({site['facility']}) — "
                    f"[open facility grid]({site['booking_url']})"
                )
            lines.append("")

    lines.extend(["## Parks scanned", ""])
    lines.extend(f"- #{park['rank']} {park['name']}" for park in parks)
    lines.append("")
    return "\n".join(lines)


def load_state(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists() or not path.read_text(encoding="utf-8").strip():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("matches", {}) if isinstance(data, dict) else {}


def current_state(matches: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {match["key"]: match for match in matches}


def format_update(added: list[dict[str, Any]], removed: list[dict[str, Any]]) -> str:
    lines = ["Florida camping availability changed"]
    for match in added:
        sites = ", ".join(
            f"{site['site_type']} {site['site_name']}" for site in match["sites"][:2]
        )
        url = f"{RESERVATION_ROOT}#!park/{match['park_id']}"
        lines.append(
            f"NEW: #{match['rank']} {match['park_name']} — {match['check_in']} to "
            f"{match['check_out']}: {sites} (<{url}>)"
        )
    for match in removed:
        lines.append(
            f"CLOSED: #{match['rank']} {match['park_name']} — {match['check_in']} to "
            f"{match['check_out']} no longer appears in the scan."
        )

    message = "\n".join(lines)
    if len(message) > 1900:
        message = message[:1880] + "\n…more results in the workflow report."
    return message


def send_discord(webhook_url: str, message: str) -> None:
    host = urlparse(webhook_url).hostname
    if host not in {"discord.com", "discordapp.com"}:
        raise ValueError("DISCORD_WEBHOOK_URL must be a Discord webhook URL")

    request = Request(
        webhook_url,
        data=json.dumps({"content": message}).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "fl-camping-watch/0.1"},
        method="POST",
    )
    with urlopen(request, timeout=20) as response:
        if response.status not in (200, 204):
            raise RuntimeError(f"Discord webhook returned HTTP {response.status}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("parks.json"))
    parser.add_argument("--lookahead-days", type=int, default=60)
    parser.add_argument("--state-file", type=Path, default=Path(".watch-state.json"))
    parser.add_argument("--report-file", type=Path, default=Path("availability.md"))
    args = parser.parse_args()
    if args.lookahead_days < 2:
        parser.error("--lookahead-days must be at least 2")

    try:
        parks = load_parks(args.config)
        sites = search_sites(parks, args.lookahead_days)
        matches = find_group_matches(parks, sites)
        report = render_report(parks, matches, args.lookahead_days)
        args.report_file.parent.mkdir(parents=True, exist_ok=True)
        args.report_file.write_text(report, encoding="utf-8")
        print(report)

        previous = load_state(args.state_file)
        current = current_state(matches)
        added = [current[key] for key in sorted(current.keys() - previous.keys())]
        removed = [previous[key] for key in sorted(previous.keys() - current.keys())]
        webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()

        if added or removed:
            if webhook:
                send_discord(webhook, format_update(added, removed))
                print(f"Sent Discord update: {len(added)} new, {len(removed)} removed.")
            else:
                print("No Discord webhook configured; notification state was left unchanged.")
                return 0

        args.state_file.parent.mkdir(parents=True, exist_ok=True)
        args.state_file.write_text(
            json.dumps({"matches": current}, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return 0
    except Exception as exc:  # fail the scheduled run visibly if the source or parser breaks
        print(f"Availability check failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

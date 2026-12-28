# Florida camping availability watcher

A read-only checker for the Florida State Parks reservation grid. It looks for at least two distinct sites in one park that are open for the same two-night stay, preferring RV or Tent sites and then Tent Only sites. It does not reserve anything.

The ten parks in parks.json follow the Miami proximity order we have been checking. That order is based on the reservation site display and is not drive-time routing.

The checker uses Camply's Florida State Parks UseDirect adapter. Camply documents Florida State Parks as a supported provider at https://juftin.com/camply/reference/providers/ and its UseDirect search class at https://juftin.com/camply/reference/search/search_usedirect/. The adapter is community maintained; Florida does not publish this as a supported API contract.

## Run locally

Use Python 3.12 or newer. From this folder, install requirements.txt and run:

python fl_camping_watch.py --lookahead-days 60

The run writes availability.md and .watch-state.json. The report sorts by configured park rank, then date.

## GitHub Actions and Discord

The workflow runs every six hours and can also be started manually from the Actions tab. Add a repository Actions secret named DISCORD_WEBHOOK_URL to enable Discord updates. The watcher posts only when its matching sites or dates change. Without the secret it still produces a report, and it keeps notification state unchanged for a newly found change.

The workflow uploads availability.md as an artifact and stores alert state in GitHub Actions cache. Cache entries expire after inactivity, so after a long pause the first run can report current matches as new.

## Limits

- This first version uses the reservation site's displayed Miami proximity order, not driving time.
- Recheck the official grid before coordinating a trip because availability can change.
- The underlying UseDirect API is undocumented. A provider change will fail the run visibly.
- This project has not been live-run from GitHub yet.

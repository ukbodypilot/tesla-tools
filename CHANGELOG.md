# Changelog

All notable changes to tesla-tools. The version is the git tag.

## [Unreleased]

- **Sentry auto-off works any time at Home**, not just 21:00-06:00: one command per time the car
  parks there (a parking starts after the last reading that saw it driving, so it survives a
  restart). Seen on again during the same parking: one email, no second command. The hour setting
  is gone. With the switch off, still one email a day.
- **Battery shown as range** (Settings > Display > "Battery shown as", like the car's miles
  display). Range mode puts range first on the Dashboard, shows trips and charging sessions in
  miles/km, plots range instead of %, and the parked-drain chart and tiles show range lost
  (miles/km, per stretch and per day). Trip and charging % convert with the car's median range at
  100% (new `range_at_100` in /api/status). Default stays percent.
- **Sentry turned off automatically at Home at night** (Settings > Sentry at home, on by default).
  When a reading from 21:00 to 06:00 finds the car parked within 500 m of Home with Sentry on, the
  poller sends `set_sentry_mode` off: one command (~0.1¢), at most once a night, never waking the car,
  then reads again 90 s later to check. If it is on again later that night, it emails but sends no
  second command. Also an action `sentry_off` (POST /api/action). The first and only car command
  this app sends; works unsigned on a 2019 Model X (verified 2026-12-07: HTTP 200, Sentry on → off).
- **Email when Sentry is on at Home at night.** Once a night, from 21:00 (Settings > Alerts) until
  06:00, when a reading shows the car parked with Sentry on within 500 m of the place called Home
  (`home_place` in config.toml, from `places_db`). Uses the reading the poller already takes (a
  Sentry-on car is re-read every 20 min); never wakes or commands the car. Needs `places_db`.
- **Parked-drain chart shows % of a full battery lost over each stretch**, not a per-day rate:
  parked overnight from 10% to 5% shows 5%. A 14 h night that lost 4.9% used to show 8.5 (%/day).
  The per-day rate is still in each bar's tooltip and in the "typical loss" tiles.
- **Short drives are caught.** Measured over 12 days, only 11% of the miles driven were seen
  while driving; the rest were odometer jumps. Two rules caused it, both changed:
  - The car was only read after 30 minutes unbroken online, so most local drives were over
    before the first read. Now it's read once at the first check that sees it awake (never woken
    for it), then every 2 minutes if it's driving. If that read finds it parked, it's read again at
    the next two checks (5 and 10 minutes): a car often wakes as someone walks up and drives off
    a few minutes later.
  - A parked car with Sentry on stays awake, so it was re-read only every 3 hours and drives that
    started from it went unseen. Now re-read every 20 minutes when the last read showed Sentry on
    (Settings, "Parked with Sentry on"). Sentry keeps it awake regardless, so these reads never
    stop it sleeping. Sentry off: still 3 hours.
  - The awake/asleep check (free) runs every 5 minutes instead of 10, so a wake is noticed sooner.
  - Extra cost: about $0.75/month for the first-sight reads and their two follow-ups, up to ~$2/month for Sentry re-reads,
    still under the monthly cap.
- **Dashboard track:** a gap between readings far apart in time (a drive nobody saw) is drawn as a
  dashed straight line instead of a solid route.

## [1.2.0] -- 2026-12-03

- **Daily wake at a set time** (default 07:00, Settings) replaces "wake if no reading for 24 h",
  which drifted around the clock. Set before the usual departure it gives a clean overnight
  reading. One more read 40 minutes later if the car is still online, so a drive that starts before
  it has gone back to sleep is seen.
- **Parked-drain chart reworked.** It showed steps of 0 / 8 / 16 % a day because it took whole-percent
  battery over 3 h. Now: back-to-back readings are one stretch, measured from rated range, 8 h or
  longer, coloured by Sentry on / off / part of the time, with a typical figure for on and for off.
- **Unseen drives on the Trips page:** when the odometer moved between two readings and no drive
  was seen, it's listed with start and end place, miles and battery change, drawn as a dashed
  straight line. No route, times, speed or efficiency.
- **The awake/asleep check is free** (it doesn't appear on Tesla's usage page): no longer counted
  against the budget, carries on when the budget is used up, and now runs every 10 minutes. The car
  is still only read after 30 minutes unbroken online.
- **Fix: a drive could go unseen right after a stop.** A car read as parked with someone still in it
  (say, after a drop-off) wasn't read again for 3 hours, so a drive home in that time was missed and
  the car stayed shown at the old place. It's now read again every 30 minutes while it stays
  online, up to 3 times, then back to the 3 h schedule. A sleeping car is never woken for this.

## [1.1.0] -- 2026-12-03

- **Fix: an old reading showed "Unlocked" and "door open, window open" as if current.** A reading
  taken while someone was in the car (Tesla's `is_user_present`) says nothing about later, so once
  it's over 10 minutes old the lock lamp shows grey "Lock ? · in use HH:MM" and openings show grey
  with the time, not red. Model X: a front window that's "open" while its own door is open is the
  door dropping its window, not an open window. A car that went `offline` after its reading now
  counts as asleep, like `asleep` already did (doors/boot shut, Sentry/climate off). Red stays for
  unlocked with nobody in it.
- **Last reading panel** on the dashboard: what the car itself reported, field by field, nothing
  inferred: someone in the car, lock, each door and window, boot/frunk, gear, power, speed,
  climate, Sentry, with the time of the reading.
- **Fix: a false "parked and UNLOCKED" alert, and a red lock lamp, right after parking.** The read
  that sees Park can land before walk-away lock has locked the doors. An unlocked, empty, parked
  reading now gets a second read 3 minutes later (`UNLOCK_CONFIRM`), and only a car still unlocked
  then is alerted; a car that falls asleep first is left alone. Events log both outcomes.
- **Lamps say how old their reading is.** Past 10 minutes, the lock lamp shows the reading's time
  ("Unlocked 11:55") and its tooltip the full date: readings can be hours old by design.
- **Away-from-home link in alert emails** (`away_link_file`, `away_link_path`): the radio gateway's
  current short tunnel link to this page, read per email.
- **Clearer "remote access is off" page.** It explains that a tunnel link counts as outside even on
  home Wi-Fi, and where to set the password.

## [1.0.0] -- 2026-11-26

First tagged release.

- **A sleep-safe Tesla dashboard inside the free API credit.** Reads the car only while it is already
  awake, never keeps it awake, and wakes it at most once a day; a monthly budget guard stops all
  billed calls before the cap.
- **Charging and Supercharging history**, with savings against petrol.
- **Alerts & Service**: the car's alert history, service visits, software updates and nearby
  Superchargers, each fetched on its own slow interval with its own cost metric.
- **Wake & read works**: requests send a JSON Content-Type (Tesla answered 406 without it), the wake
  slot survives restarts, an asleep car shows Sentry off, and the button waits for the new reading.
- **Status lights**: Asleep has its own blue light; the plug light reads "Plugged".
- **The rig-panel house style** shared with radio-gateway, lan-inventory and Family Locator, and an
  optional Apps menu (`apps = [...]` in `config.toml`; empty = no menu).

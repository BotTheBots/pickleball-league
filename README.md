# Rally — Pickleball League Manager (Django)

Runs pickleball leagues and tournaments: rosters, fixed teams, automatic schedules across
shared courts, verified scores, standings and elimination brackets.

## Run it

```powershell
# First time only (after cloning):
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

# Every time:
.venv\Scripts\activate
python manage.py migrate
python manage.py seed_demo      # optional demo data: organizer demo / pickleball, player demo_player / pickleball
python manage.py runserver
```
Open http://127.0.0.1:8000. Tests: `python manage.py test`.

## Security

- **Debug pages are off by default**, so visitors never see code or settings. To get Django's detailed error pages while developing, run `$env:DJANGO_DEBUG = "1"` before `runserver`.
- **Secret key** comes from `DJANGO_SECRET_KEY`, or a random key generated once into `.secret_key` (git-ignored).
- **Who can see what:** organizer pages need a login *and* being the owner or a co-admin of that competition. League pages need a join code, a spectator code, or an organizer login. Spectators can't change anything.
- **Accounts:** player and organizer accounts are separate. Organizer pages need an organizer account; joining a league and My stats need a player account. A player account can pick one name per division; "Release name" unlinks it.
- **Brute-force limits:** 10 wrong logins or 15 wrong join codes per IP address in 15 minutes, then the site returns "Too many attempts". This also covers `/django-admin/`.
- **Browser protections:** a Content Security Policy that allows no inline JavaScript, clickjacking protection, nosniff, CSRF tokens on every form, and HttpOnly cookies.
- **Deploying:** see *Deploying to Render* below.

## How it's organized

| App | What it does |
|---|---|
| `leagues` | Competitions, levels × divisions, players, teams, join/spectator codes, QR codes, roster paste, court-split suggestion |
| `scheduling` | `engine.py`: round-robin + scramble matchups, availability, court packing; schedule, court board, preview |
| `scoring` | Score entry rules, opponent confirmation, disputes, standings |
| `tournaments` | Seeding from standings, brackets with byes, automatic advancement |

## Rules the app follows
- **Matches**: men's / women's / mixed round robin = best 2 of 3 games to 11. Scramble = one game to 11. Brackets: single game or best 2 of 3 (setting).
- **Teams** stay the same all season; opponents rotate weekly (circle method). **Scramble**: each night every player partners with every other player once; individual standings.
- **Season start**: players join while sign-ups are open; nothing is scheduled. "Close sign-ups & build" makes random teams and opens the schedule preview. Late joiners (after reopening) wait for the organizer to pair them. Organizers can swap two players between teams.
- **Timing**: each division has its own minutes per match (e.g. scramble 15, teams 30). One person in several divisions (same account or same typed name) is never booked for overlapping matches. Rebuilding the schedule only replaces weeks that haven't been played.
- **Courts**: each division has a court cap (a limit, not a reservation). The suggested split gives courts to the divisions with the most games per night. Divisions with more teams than courts play in waves, so everyone plays.
- **Scores**: admins/co-admins any time (final). If enabled, players on game day only; the other team must confirm or dispute.
- **Time zone**: each competition has one (default Central, which covers most of Texas). It decides when "game day" starts and ends.
- **Standings**: W/L = matches won/lost; Points = every point scored. Ranked by wins (then fewest losses), ties ordered by points scored. A "By points" view is also available.
- **Brackets**: top N seeds, best of 1 or best 2 of 3, byes for top seeds when N isn't a power of 2.
- **Leaving / removing**: a player who never played is taken off the roster; one who has played is kept as *withdrawn* (past results and stats stay, out of upcoming games). Team divisions then show "Needs a sub" until the organizer adds one. Deleting an organizer account never deletes a league: a co-admin takes over, otherwise it becomes read-only.
- **Players** sign up once (name, gender, email, username, password). Join code → log in or sign up → **Join**: they're added to the roster under their account name (or matched to a name the organizer already typed in). Organizers can still add players by hand. Logged-in players and organizers each land on their own simple home page. The same account is used in every league, so **My stats** shows career totals, progress charts, per-competition records and full match history.

## Deploying to Render

The repository includes everything Render needs:

| File | Purpose |
|---|---|
| `render.yaml` | Render Blueprint: one free web service, generates `DJANGO_SECRET_KEY`, turns on HTTPS settings |
| `build.sh` | Build step: install packages, `collectstatic`, `migrate` |
| `db.sqlite3` | The starting database (committed on purpose) |

Steps:
1. Push the repository to GitHub.
2. In the Render dashboard: **New → Blueprint**, connect the GitHub repo, and click **Apply**.
3. Render builds the site and gives you an address like `https://rally-pickleball.onrender.com`.
   That address is allowed automatically (`RENDER_EXTERNAL_HOSTNAME`).

**Important:** Render's disk is temporary. Every deploy or restart (the free plan also sleeps
after inactivity) starts again from the committed `db.sqlite3`, so changes made on the live
site are lost. To keep new data, make changes locally, commit `db.sqlite3` and push. For a
permanent live database, switch to Render PostgreSQL later.

The committed database contains accounts (emails and password hashes). Change the passwords of
the `demo` and `demo_player` accounts (or delete them) before sharing the live site, because their
password is published in this README.

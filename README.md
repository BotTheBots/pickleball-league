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
python manage.py seed_demo      # optional: demo league + tournament (login demo / pickleball)
python manage.py runserver
```
Open http://127.0.0.1:8000. Tests: `python manage.py test`.

## Security

- **Debug pages are off by default**, so visitors never see code or settings. To get Django's detailed error pages while developing, run `$env:DJANGO_DEBUG = "1"` before `runserver`.
- **Secret key** comes from `DJANGO_SECRET_KEY`, or a random key generated once into `.secret_key` (git-ignored).
- **Who can see what:** organizer pages need a login *and* being the owner or a co-admin of that competition. League pages need a join code, a spectator code, or an organizer login. Spectators can't change anything.
- **Player devices** hold a secret token. "Release name" invalidates it, which signs the old phone out. One name per device per division.
- **Brute-force limits:** 10 wrong logins or 15 wrong join codes per IP address in 15 minutes, then the site returns "Too many attempts". This also covers `/django-admin/`.
- **Browser protections:** a Content Security Policy that allows no inline JavaScript, clickjacking protection, nosniff, CSRF tokens on every form, and HttpOnly cookies.
- **Deploying:** set `DJANGO_ALLOWED_HOSTS=yourdomain.com` and `DJANGO_HTTPS=1` (forces HTTPS, secure cookies, HSTS), then run `python manage.py collectstatic` and `python manage.py check --deploy`.

## How it's organized

| App | What it does |
|---|---|
| `leagues` | Competitions, levels × divisions, players, teams, join/spectator codes, QR codes, roster paste, court-split suggestion |
| `scheduling` | `engine.py`: round-robin + scramble matchups, availability, court packing; schedule, court board, preview |
| `scoring` | Score entry rules, opponent confirmation, disputes, standings |
| `tournaments` | Seeding from standings, brackets with byes, automatic advancement |

## Rules the app follows
- **Game** = 4 rounds played to 11. **W/L** counts rounds; **points** = points scored (max 44 per game).
- **Teams** stay the same all season; opponents rotate weekly (circle method). **Scramble**: new partner every game, individual standings.
- **Courts**: each division has a court cap (a limit, not a reservation). Divisions with more teams play in waves, so everyone plays.
- **Scores**: admins/co-admins any time (final). If enabled, players on game day only; the other team must confirm or dispute.
- **Time zone**: each competition has one (default Central, which covers most of Texas). It decides when "game day" starts and ends.
- **Ranking**: wins → head-to-head → point difference → points (or sort by points).
- **Brackets**: top N seeds, best of 1 or best 2 of 3, byes for top seeds when N isn't a power of 2.
- **Players** have no accounts: join code → tap name → device remembered. Admins can release a name.

[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)

## Putting League

A weekly putting competition with Google sign-in, up to five sessions per player, and a Monday-to-Sunday leaderboard based on US Mountain Time (`America/Denver`), including daylight saving time. Each session records made putts for the weekly task (20 putts per session by default, configurable with `WEEKLY_TASK`), either by tracking makes and misses or by entering the made-putt total directly. Tracker-based sessions save the ordered make/miss sequence; manual entries save only the total. Signed-in players can use **My history** to review their weekly totals and individual sets, including the tracked sequence, five-putt segment totals, first-half/second-half trend, and longest make streak when available. Pre-existing scores have no sequence and appear as manual entries. The entry-mode choice is remembered in the current browser separately for each signed-in player. Players are ranked by total made putts so far; players tied on total share a place, and the next place reflects the number of players ahead. Completed session count is shown beside each total. A new ISO week starts a fresh board while previous weeks remain stored.

On the sign-in panel, players can select **Keep me logged in for 30 days**. This uses Flask-Login's signed, HttpOnly remember cookie; it does not store credentials in browser storage. Leaving it unchecked keeps the sign-in limited to the browser session.

Visitors who are not signed in see player names masked as a first initial followed by asterisks on the current and previous leaderboards, including the weekly draw winner. Signed-in users see full names.

### Run locally

1. Create and activate a Python virtual environment.
2. Install dependencies with `pip install -r requirements.txt`.
3. Create a Google OAuth 2.0 Web application client. Add `http://localhost:5000/auth/callback` and `http://localhost:5001/auth/callback` as authorized redirect URIs.
4. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and a private `SECRET_KEY` environment variable.
5. For local HTTP development, set `COOKIE_SECURE=false` in the environment (`$env:COOKIE_SECURE = 'false'` in PowerShell or `export COOKIE_SECURE=false` in Bash), then start the app with `python app.py` and visit `http://localhost:5000`. The default is `true`; keep it enabled for deployments served over HTTPS.

The SQLite database is created as `database.db` on first run. Back it up regularly, use HTTPS for public deployment, and consider an external database if usage or recovery requirements grow. Set `ADMIN_EMAIL` in the deployment environment to `aaron.j.lael@gmail.com` to grant that Google account access to `/admin` (this is the default). The admin page lets you create challenges, assign them to ISO weeks, review weekly score histories, mark weekly draw winners as paid, and permanently remove player accounts and their scores. New challenge, schedule, weekly-draw, draw-payout, and putt-sequence tables are created automatically; existing database tables are unchanged. Every draw, including existing historical draws, gets an unpaid payout record automatically. Marking a winner as paid records the UTC time and admin email for audit purposes.

When the first request arrives after a week ends, the app records one random winner from players who submitted all five rounds. The homepage keeps last week's top five and winner in a collapsed history panel; the winner's email is shown only in the admin draw history. This is request-triggered rather than a timed email notification, so the draw happens on the first app request after the Mountain Time week boundary.

### Social Preview

The public homepage includes Open Graph and Twitter Card metadata with a 1200 x 630 preview image. Its canonical page and image URLs use the active host and deployment path, including the `/puttingleague` mount. After deploying, share the homepage URL; if Facebook keeps showing an older preview, refresh its cached scrape with the Facebook Sharing Debugger.

### Daily Medication Tracker

The private medication tracker is a separate Flask app mounted at `/medication` on the existing PythonAnywhere host. It records a dose in mg, the selected morning/lunch/evening period, whether it was taken, and the server submission timestamp in UTC. An untaken dose is stored as `0 mg`. The daily page shows entries submitted on the current America/Denver calendar day; history groups all records into expandable Monday-to-Sunday weeks and displays timestamps in America/Denver.

The app can send one gentle email reminder when no entry exists for a dosing period by its Mountain Time threshold: breakfast/morning at 8:00 AM, lunch at 1:00 PM, and bedtime/evening at 8:00 PM. An explicitly logged “not taken” entry counts as an entry and suppresses that period's reminder. The scheduler records successful sends to prevent duplicates; if email delivery fails, the task exits with an error and can retry on its next run. Notifications go to Aaron's email by default and identify the period, not the medication or dose.

Email uses authenticated SMTP with STARTTLS. Add the sending mailbox and its provider-issued SMTP credentials to the private `.env`; do not use the Google OAuth client secret as an email password:

```ini
MEDICATION_REMINDER_EMAIL=aaron.j.lael@gmail.com
MEDICATION_SMTP_HOST=smtp.example.com
MEDICATION_SMTP_PORT=587
MEDICATION_SMTP_USERNAME=your-sending-mailbox
MEDICATION_SMTP_PASSWORD=your-provider-issued-smtp-password
MEDICATION_SMTP_FROM=your-sending-mailbox
```

The standalone scheduler is `send_medication_reminders.py`. For PythonAnywhere, add a recurring scheduled task to run it every 15 minutes (or the shortest interval your account supports):

```bash
/usr/bin/python3.10 /home/yourusername/puttingleague/send_medication_reminders.py
```

The script loads the project's `.env` itself and evaluates thresholds in `America/Denver`, so the schedule follows daylight saving time. A reminder may arrive up to one scheduler interval after its threshold. Run the same command locally to check it manually; delivery occurs only after a threshold when that day's matching period has no entry.

Access is allowlisted by Google email. Successful Google sign-ins remain active for 30 days using Flask-Login's signed remember cookie. `MEDICATION_ENTRY_EMAIL` identifies the one account allowed to save doses; `MEDICATION_HISTORY_EMAILS` is a comma-separated list allowed to view history and should include the entry account as well as read-only viewers. Add these values to the private Putting League environment file:

```ini
MEDICATION_ENTRY_EMAIL=beccasorgert@gmail.com
MEDICATION_HISTORY_EMAILS=beccasorgert@gmail.com,aaron.j.lael@gmail.com
MEDICATION_SECRET_KEY=<generate-a-private-random-secret>
```

Do not put medication data or credentials in source control. The app reuses `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` but has its own session cookie and isolated `medication.db` SQLite file. Generate a distinct `MEDICATION_SECRET_KEY` privately with `python -c "import secrets; print(secrets.token_hex(32))"`; the existing `SECRET_KEY` is used only as a fallback.

For local development, set `MEDICATION_ENTRY_EMAIL`, `MEDICATION_HISTORY_EMAILS`, and `MEDICATION_SECRET_KEY`, then run `flask --app medication_app run --port 5001`. Add `http://localhost:5001/auth/callback` as an authorized redirect URI. The tracker creates `medication.db` in the project directory on first run; back it up separately.

For PythonAnywhere, add `https://yourusername.pythonanywhere.com/medication/auth/callback` as an authorized Google redirect URI. The existing WSGI adapter mounts the app without moving or changing BCSS or Putting League. Add a `/medication/static/` static-file mapping to `/home/yourusername/puttingleague/static/`, alongside the existing mappings. Set `MEDICATION_ENTRY_EMAIL`, `MEDICATION_HISTORY_EMAILS`, and `MEDICATION_SECRET_KEY` in the private environment file loaded before importing `wsgi`. The data file is `/home/yourusername/puttingleague/medication.db`; back it up separately.

### Merge Into Existing BCSS on PythonAnywhere

Keep the deployed BCSS files in `/home/yourusername/mysite` as they are, including its lowercase `static/` and `templates/` directories. Put this repository beside it, for example in `/home/yourusername/puttingleague`. The existing PythonAnywhere web app and domain stay in use: BCSS remains at `/`, and Putting League is mounted at `/puttingleague`.

1. Back up the current BCSS WSGI file and code. In a Bash console, run `cd /home/yourusername` followed by `git clone <repository-url> puttingleague`. This checks out the Putting League repository into `/home/yourusername/puttingleague`; leave `mysite` and the separate BCSS repository untouched. Set `BCSS_HOME` to `/home/yourusername/mysite` so the adapter loads BCSS from its existing directory.
2. This web app uses Python 3.10 with no virtualenv. After pulling updates, install requirements into the same user environment with `cd /home/yourusername/puttingleague` followed by `python3.10 -m pip install --user -r requirements.txt`. These packages are shared with BCSS, so review package changes before upgrading anything already in use.
3. In the WSGI configuration file linked from the existing Web tab, keep BCSS's current `.env` and load it, then load Putting League's `.env` before importing either app. Generate `SECRET_KEY` privately with `python -c "import secrets; print(secrets.token_hex(32))"`; keep Putting League's `SECRET_KEY`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `ADMIN_EMAIL` in `/home/yourusername/puttingleague/.env`, which is ignored by Git. Adjust the paths in this adapter:

    ```python
    import os
    import sys
    from dotenv import load_dotenv

    bcss_home = '/home/yourusername/mysite'
    putting_league_home = '/home/yourusername/puttingleague'
    if putting_league_home not in sys.path:
        sys.path.insert(0, putting_league_home)

    load_dotenv(os.path.join(bcss_home, '.env'))
    load_dotenv(os.path.join(putting_league_home, '.env'))
    os.environ['BCSS_HOME'] = bcss_home

    from wsgi import application
    ```

    Keep BCSS's existing Basic Auth and MySQL values in its `.env`. The repository's `wsgi.py` requires `BCSS_HOME` and imports `flask_app.py` from that directory.
    Add the following settings to `/home/yourusername/puttingleague/.env`, using the MySQL host and username from PythonAnywhere/BCSS, and the full name of the new Putting League database. The password can be the same as BCSS's; the separate variable names prevent the app from selecting BCSS's database by mistake.

    ```ini
    PUTTING_LEAGUE_DB_HOST=your-mysql-host
    PUTTING_LEAGUE_DB_NAME=yourusername$puttingleague
    PUTTING_LEAGUE_DB_USER=your-mysql-user
    PUTTING_LEAGUE_DB_PASSWORD=your-mysql-password
    ```

    The app creates its tables in this database when it starts. Back up the SQLite `database.db`, then preview the migration from the project directory with `python3.10 migrate_sqlite_to_mysql.py`. If the counts are correct and the MySQL app tables are empty, pause score submissions and run `python3.10 migrate_sqlite_to_mysql.py --apply`. The script preserves IDs, copies in foreign-key order, and never modifies the SQLite source. It refuses to copy into non-empty MySQL app tables.
4. Leave the existing `/static/` mapping pointed at `/home/yourusername/mysite/static/`. Add `/puttingleague/static/` mapped at `/home/yourusername/puttingleague/static/` and `/medication/static/` mapped to the same project `static/` directory.
5. In Google Cloud Console, add `https://yourusername.pythonanywhere.com/puttingleague/auth/callback` and `https://yourusername.pythonanywhere.com/medication/auth/callback` as authorized redirect URIs. Keep BCSS's domain and other OAuth settings unchanged.
6. After checking the environment variables and WSGI paths, reload the existing web app. Confirm BCSS still opens at `/`, Putting League at `/puttingleague`, and Medication Tracker at `/medication`; check the PythonAnywhere error log if startup fails.

Putting League creates `database.db` inside `/home/yourusername/puttingleague`; back it up separately. BCSS continues using its existing MySQL database and scheduled-task setup.

## Acknowledgments

Thanks to [Real Python](https://github.com/realpython/flask-boilerplate) for the original Flask boilerplate this project started from.

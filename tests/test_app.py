import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app import create_app, current_week, oauth, week_key_for
from config import SQLALCHEMY_ENGINE_OPTIONS, database_uri_from_environment
from models import (
    Challenge,
    PuttSequence,
    User,
    WeeklyChallenge,
    WeeklyDraw,
    WeeklyDrawPayout,
    WeeklyEntry,
    db,
)


class DatabaseConfigurationTests(unittest.TestCase):
    def test_authentication_cookies_are_secure_by_default(self):
        from config import REMEMBER_COOKIE_SECURE, SESSION_COOKIE_SECURE

        self.assertTrue(SESSION_COOKIE_SECURE)
        self.assertTrue(REMEMBER_COOKIE_SECURE)

    def test_database_pool_checks_connections_before_use(self):
        self.assertTrue(SQLALCHEMY_ENGINE_OPTIONS['pool_pre_ping'])

    def test_defaults_to_sqlite_without_mysql_settings(self):
        with patch.dict(os.environ, {}, clear=True):
            database_uri = database_uri_from_environment()

        self.assertTrue(database_uri.startswith('sqlite:///'))

    def test_builds_mysql_url_without_corrupting_password(self):
        settings = {
            'PUTTING_LEAGUE_DB_HOST': 'mysql.example.test',
            'PUTTING_LEAGUE_DB_NAME': 'aaronlael$puttingleague',
            'PUTTING_LEAGUE_DB_USER': 'league-user',
            'PUTTING_LEAGUE_DB_PASSWORD': 'p@ss/word',
        }
        with patch.dict(os.environ, settings, clear=True):
            database_uri = database_uri_from_environment()

        self.assertEqual(database_uri.drivername, 'mysql+mysqlconnector')
        self.assertEqual(database_uri.host, 'mysql.example.test')
        self.assertEqual(database_uri.database, 'aaronlael$puttingleague')
        self.assertEqual(database_uri.password, 'p@ss/word')

    def test_rejects_partial_mysql_settings(self):
        with patch.dict(os.environ, {'PUTTING_LEAGUE_DB_HOST': 'mysql.example.test'}, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'PUTTING_LEAGUE_DB_NAME'):
                database_uri_from_environment()


class WeeklyLeagueTests(unittest.TestCase):
    def setUp(self):
        self.database_file = tempfile.NamedTemporaryFile(delete=False, suffix='.db')
        self.database_file.close()
        self.app = create_app({
            'TESTING': True,
            'WTF_CSRF_ENABLED': False,
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{self.database_file.name}',
            'SECRET_KEY': 'test-secret',
            'SESSION_COOKIE_SECURE': False,
            'REMEMBER_COOKIE_SECURE': False,
            'ADMIN_EMAIL': 'AARON.J.LAEL@GMAIL.COM',
        })
        self.client = self.app.test_client()
        with self.app.app_context():
            db.drop_all()
            db.create_all()
            self.alex = User(google_id='google-alex', email='alex@example.com', name='Alex')
            self.blair = User(google_id='google-blair', email='blair@example.com', name='Blair')
            self.admin_user = User(
                google_id='google-admin',
                email='aaron.j.lael@gmail.com',
                name='Aaron',
            )
            db.session.add_all([self.alex, self.blair, self.admin_user])
            db.session.commit()
            self.alex_id = self.alex.id
            self.blair_id = self.blair.id
            self.admin_id = self.admin_user.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()
        os.unlink(self.database_file.name)

    def sign_in(self, user_id):
        with self.client.session_transaction() as session:
            session['_user_id'] = str(user_id)
            session['_fresh'] = True

    def test_session_cap_and_highest_partial_total_ranks_first(self):
        self.sign_in(self.alex_id)
        for score in (4, 3, 5, 2, 4):
            response = self.client.post('/scores', data={'score': score}, follow_redirects=True)
            self.assertEqual(response.status_code, 200)
        response = self.client.post('/scores', data={'score': 1}, follow_redirects=True)
        self.assertIn(b'already submitted', response.data)

        self.sign_in(self.blair_id)
        for score in (20, 20):
            self.client.post('/scores', data={'score': score})
        page = self.client.get('/')
        blair_row = page.data.index(b'class="player-name">Blair')
        alex_row = page.data.index(b'class="player-name">Alex')
        self.assertLess(blair_row, alex_row)
        self.assertIn(b'2/5', page.data)
        self.assertIn(b'>40</strong>', page.data)

        for score in (0, 0, 0):
            self.client.post('/scores', data={'score': score})
        self.client.post('/logout')
        page = self.client.get('/')
        blair_row = page.data.index(b'class="player-name">B***')
        alex_row = page.data.index(b'class="player-name">A***')
        self.assertLess(blair_row, alex_row)
        self.assertIn(b'5/5', page.data)
        self.assertIn(b'>40</strong>', page.data)

    def test_session_made_putts_must_be_between_zero_and_twenty(self):
        self.sign_in(self.alex_id)
        for score in (-1, 21):
            response = self.client.post('/scores', data={'score': score}, follow_redirects=True)
            self.assertIn(b'number of made putts, from 0 to 20', response.data)
        response = self.client.post('/scores', data={'score': 0}, follow_redirects=True)
        self.assertIn(b'Session 1 of 5 saved.', response.data)

    def test_tracker_sequence_is_saved_and_player_history_shows_progress_and_streak(self):
        self.sign_in(self.alex_id)
        sequence = [True, False] * 5 + [True] * 6 + [False] * 4
        week_key, _ = current_week()
        with self.app.app_context():
            challenge = Challenge(
                title='Clockwork Circle',
                description='Make putts from three marked distances.',
            )
            db.session.add(challenge)
            db.session.flush()
            db.session.add(WeeklyChallenge(
                week_key=week_key,
                challenge_id=challenge.id,
            ))
            db.session.commit()

        response = self.client.post('/scores', data={
            'score': sum(sequence),
            'putt_sequence': json.dumps(sequence),
        }, follow_redirects=True)
        self.assertIn(b'Session 1 of 5 saved.', response.data)

        with self.app.app_context():
            saved = PuttSequence.query.one()
            self.assertEqual(saved.set_number, 1)
            self.assertEqual(json.loads(saved.results), sequence)

        response = self.client.get('/history')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'My history', response.data)
        self.assertIn(b'Improved: first 10 5/10, last 10 6/10', response.data)
        self.assertIn(b'Longest hot streak', response.data)
        self.assertIn(b'>6</strong>', response.data)
        self.assertIn('1–5:', response.data.decode())
        self.assertIn(b'Clockwork Circle', response.data)
        self.assertIn(b'<details class="player-week">', response.data)
        self.assertNotIn(b'<details class="player-week" open>', response.data)

    def test_manual_entries_show_totals_without_inventing_a_sequence(self):
        self.sign_in(self.alex_id)
        self.client.post('/scores', data={'score': 12})

        with self.app.app_context():
            self.assertEqual(PuttSequence.query.count(), 0)

        response = self.client.get('/history')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'12 / 20 made', response.data)
        self.assertIn(b'Manual entry', response.data)
        self.assertNotIn(b'Longest hot streak', response.data)

    def test_history_shows_ten_recent_weeks_then_loads_more_with_all_time_totals(self):
        with self.app.app_context():
            first_monday = datetime(2025, 1, 6).date()
            db.session.add_all(
                WeeklyEntry(
                    user_id=self.alex_id,
                    week_key=f'2025-W{week_number:02d}',
                    week_start=first_monday + timedelta(weeks=week_number - 1),
                    score_1=week_number,
                )
                for week_number in range(1, 13)
            )
            db.session.commit()

        self.sign_in(self.alex_id)
        response = self.client.get('/history')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Showing 10 of 12 weeks', response.data)
        self.assertIn(b'2025-W12', response.data)
        self.assertIn(b'2025-W03', response.data)
        self.assertNotIn(b'2025-W02', response.data)
        self.assertIn(b'>12</strong>', response.data)
        self.assertIn(b'>78</strong>', response.data)
        self.assertIn(b'href="/history?limit=20"', response.data)

        response = self.client.get('/history?limit=20')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Showing 12 of 12 weeks', response.data)
        self.assertIn(b'2025-W02', response.data)
        self.assertNotIn(b'More history', response.data)
        self.assertIn(b'>12</strong>', response.data)
        self.assertIn(b'>78</strong>', response.data)

    def test_history_requires_sign_in_and_only_shows_signed_in_players_data(self):
        self.assertEqual(self.client.get('/history').status_code, 302)
        key, start = current_week()
        with self.app.app_context():
            db.session.add(WeeklyEntry(
                user_id=self.blair_id,
                week_key=key,
                week_start=start,
                score_1=20,
            ))
            db.session.commit()

        self.sign_in(self.alex_id)
        response = self.client.get('/history?email=blair@example.com')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'Blair', response.data)
        self.assertNotIn(b'20 / 20 made', response.data)
        self.assertIn(b'alex@example.com', response.data)

    def test_tracker_sequence_must_match_score_and_have_twenty_boolean_results(self):
        self.sign_in(self.alex_id)
        invalid_sequences = [
            [True] * 11 + [False] * 9,
            [1] * 10 + [False] * 10,
            [True] * 10 + [False] * 9,
        ]
        for sequence in invalid_sequences:
            response = self.client.post('/scores', data={
                'score': 10,
                'putt_sequence': json.dumps(sequence),
            }, follow_redirects=True)
            self.assertIn(b'make/miss sequence must contain 20 results matching your score', response.data)
        with self.app.app_context():
            self.assertEqual(WeeklyEntry.query.count(), 0)
            self.assertEqual(PuttSequence.query.count(), 0)

    def test_week_key_is_iso_monday_based(self):
        key, start = current_week()
        self.assertEqual(start.weekday(), 0)
        self.assertEqual(key, f'{start.isocalendar().year}-W{start.isocalendar().week:02d}')

    def test_week_boundary_uses_mountain_time_with_daylight_saving(self):
        winter_before_midnight = datetime(2026, 1, 5, 6, 59, tzinfo=timezone.utc)
        winter_at_midnight = datetime(2026, 1, 5, 7, 0, tzinfo=timezone.utc)
        summer_before_midnight = datetime(2026, 7, 6, 5, 59, tzinfo=timezone.utc)
        summer_at_midnight = datetime(2026, 7, 6, 6, 0, tzinfo=timezone.utc)

        self.assertEqual(current_week(winter_before_midnight)[0], '2026-W01')
        self.assertEqual(current_week(winter_at_midnight)[0], '2026-W02')
        self.assertEqual(current_week(summer_before_midnight)[0], '2026-W27')
        self.assertEqual(current_week(summer_at_midnight)[0], '2026-W28')

    def test_score_submission_requires_sign_in(self):
        response = self.client.post('/scores', data={'score': 4})
        self.assertEqual(response.status_code, 302)
        self.assertIn('/?next=%2Fscores', response.headers['Location'])

    def test_homepage_explains_five_sets_of_twenty_putts(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Five sets of twenty putts, one hundred putts total', response.data)
        self.assertIn(b'PUTTS EACH', response.data)
        self.assertIn(b'TOTAL PUTTS', response.data)
        self.assertIn(b'Mountain Time', response.data)
        self.assertIn(b'aria-label="About frolf.us"', response.data)
        self.assertIn(b'free virtual putting league', response.data)
        self.assertIn(b'Salt Lake Valley', response.data)
        self.assertIn(b'five sets of 20 putts, or 100 reps total', response.data)
        self.assertIn(b'build a steady practice habit', response.data)

    def test_privacy_page_explains_data_cookies_and_tracking(self):
        response = self.client.get('/privacy')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Google account ID, email address, and profile name', response.data)
        self.assertIn(b'first initial followed by asterisks to visitors who are not signed in', response.data)
        self.assertIn(b'persistent sign-in cookie', response.data)
        self.assertIn(b'local storage', response.data)
        self.assertIn(b'does not use analytics or advertising tracking', response.data)
        self.assertIn(b'mailto:aaron.j.lael@gmail.com', response.data)
        self.assertIn(b'href="/privacy"', self.client.get('/').data)

    def test_homepage_declares_frolf_us_favicon(self):
        with self.client.get('/') as response:
            self.assertIn(
                b'rel="icon" type="image/svg+xml" href="/static/ico/frolf-us.svg"',
                response.data,
            )
        with self.client.get('/static/ico/frolf-us.svg') as icon_response:
            self.assertEqual(icon_response.status_code, 200)
            self.assertIn(b'<svg', icon_response.data)

    def test_homepage_has_social_preview_metadata_and_image(self):
        response = self.client.get('/', base_url='https://league.example.test')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'<meta property="og:type" content="website">', response.data)
        self.assertIn(b'<meta property="og:site_name" content="frolf.us">', response.data)
        self.assertIn(b'<meta property="og:title" content="Make Every Putt Count | frolf.us">', response.data)
        self.assertIn(b'<meta name="twitter:title" content="Make Every Putt Count | frolf.us">', response.data)
        self.assertIn(
            b'<meta property="og:description" content="A free weekly putting challenge for frolfers in the Salt Lake Valley.',
            response.data,
        )
        self.assertIn(b'<meta name="twitter:card" content="summary_large_image">', response.data)
        self.assertIn(
            b'<meta property="og:image" content="https://league.example.test/static/share-preview.png">',
            response.data,
        )

        with self.client.get('/static/share-preview.png') as image:
            self.assertEqual(image.status_code, 200)
            self.assertEqual(image.content_type, 'image/png')
            self.assertEqual(image.data[:8], b'\x89PNG\r\n\x1a\n')
            self.assertEqual(image.data[16:24], (1200).to_bytes(4, 'big') + (630).to_bytes(4, 'big'))

    def test_homepage_offers_thirty_day_remember_option(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'name="remember" value="1"', response.data)
        self.assertIn(b'Keep me logged in for 30 days', response.data)

    def test_google_callback_issues_persistent_cookie_when_requested(self):
        with self.client.session_transaction() as session:
            session['remember_login'] = True

        with self.app.app_context():
            google = oauth.google
        with patch.object(
            google,
            'authorize_access_token',
            return_value={'userinfo': {
                'sub': 'google-remembered',
                'email': 'remembered@example.com',
                'name': 'Remembered Player',
            }},
        ):
            response = self.client.get('/auth/callback')

        self.assertEqual(response.status_code, 302)
        remember_cookie = next(
            cookie for cookie in response.headers.getlist('Set-Cookie')
            if cookie.startswith('remember_token=')
        )
        self.assertIn('Expires=', remember_cookie)
        self.assertIn('HttpOnly', remember_cookie)
        self.assertEqual(self.app.config['REMEMBER_COOKIE_DURATION'], timedelta(days=30))

    def test_google_callback_does_not_issue_persistent_cookie_by_default(self):
        with self.app.app_context():
            google = oauth.google
        with patch.object(
            google,
            'authorize_access_token',
            return_value={'userinfo': {
                'sub': 'google-session-only',
                'email': 'session-only@example.com',
                'name': 'Session Only Player',
            }},
        ):
            response = self.client.get('/auth/callback')

        self.assertEqual(response.status_code, 302)
        self.assertFalse(any(
            cookie.startswith('remember_token=')
            for cookie in response.headers.getlist('Set-Cookie')
        ))

    def test_google_sign_in_preserves_remember_checkbox_selection(self):
        self.app.config.update(
            GOOGLE_CLIENT_ID='test-client',
            GOOGLE_CLIENT_SECRET='test-secret',
        )
        with self.app.app_context():
            google = oauth.google
        with patch.object(
            google,
            'authorize_redirect',
            return_value=self.app.response_class(status=302),
        ):
            response = self.client.get('/auth/google?remember=1')

        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertTrue(session['remember_login'])

        response = self.client.get('/auth/google')
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertFalse(session['remember_login'])

    def test_signed_in_player_can_choose_putt_tracker_or_manual_score_entry(self):
        self.sign_in(self.alex_id)
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'data-putt-tracker', response.data)
        self.assertIn(b'data-putt-result="make"', response.data)
        self.assertIn(b'data-putt-result="miss"', response.data)
        self.assertIn(b'name="putt_sequence"', response.data)
        self.assertIn(b'data-putt-undo', response.data)
        self.assertIn(b'class="score-input-row manual-score-entry"', response.data)
        self.assertIn(f'data-entry-user="{self.alex_id}"'.encode(), response.data)
        self.assertIn(b'data-entry-mode aria-pressed="false"', response.data)

        with self.client.get('/static/js/putt-tracker.js') as script_response:
            self.assertEqual(script_response.status_code, 200)
            self.assertIn(b'data-tracker-submit', script_response.data)
            self.assertIn(b'localStorage.getItem(preferenceKey)', script_response.data)
            self.assertIn(b'localStorage.setItem(preferenceKey', script_response.data)

    def test_active_leaderboard_renders_all_current_week_players(self):
        week_key, week_start = current_week()
        with self.app.app_context():
            users = [
                User(
                    google_id=f'google-player-{index}',
                    email=f'player-{index}@example.com',
                    name=f'Player {index}',
                )
                for index in range(8)
            ]
            db.session.add_all(users)
            db.session.flush()
            db.session.add_all([
                WeeklyEntry(
                    user_id=user.id,
                    week_key=week_key,
                    week_start=week_start,
                    score_1=index,
                )
                for index, user in enumerate(users, start=1)
            ])
            db.session.commit()

        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.count(b'class="standings-row'), 8)

    def test_signed_out_leaderboards_mask_names_and_signed_in_users_see_full_names(self):
        week_key, week_start = current_week()
        previous_week_start = week_start - timedelta(days=7)
        previous_week_key = week_key_for(previous_week_start)
        with self.app.app_context():
            db.session.add_all([
                WeeklyEntry(
                    user_id=self.alex_id,
                    week_key=week_key,
                    week_start=week_start,
                    score_1=15,
                ),
                WeeklyEntry(
                    user_id=self.alex_id,
                    week_key=previous_week_key,
                    week_start=previous_week_start,
                    score_1=18,
                ),
                WeeklyDraw(
                    week_key=previous_week_key,
                    winner_name='Alex',
                    winner_email='alex@example.com',
                    winner_total=90,
                    eligible_count=2,
                    drawn_at=datetime.now(timezone.utc),
                ),
            ])
            db.session.commit()

        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'A***', response.data)
        self.assertNotIn(b'Alex', response.data)

        self.sign_in(self.alex_id)
        response = self.client.get('/')
        self.assertIn(b'Alex', response.data)

    def test_signed_in_player_sees_rank_from_leaderboard_order(self):
        week_key, week_start = current_week()
        with self.app.app_context():
            db.session.add_all([
                WeeklyEntry(
                    user_id=self.alex_id,
                    week_key=week_key,
                    week_start=week_start,
                    score_1=15,
                ),
                WeeklyEntry(
                    user_id=self.blair_id,
                    week_key=week_key,
                    week_start=week_start,
                    score_1=18,
                ),
            ])
            db.session.commit()

        self.sign_in(self.alex_id)
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'YOUR RANK', response.data)
        self.assertIn(b'#2', response.data)
        self.assertIn(b'OF 2', response.data)

    def test_leaderboard_uses_competition_ranks_for_tied_totals(self):
        week_key, week_start = current_week()
        with self.app.app_context():
            db.session.add_all([
                WeeklyEntry(
                    user_id=self.alex_id,
                    week_key=week_key,
                    week_start=week_start,
                    score_1=18,
                ),
                WeeklyEntry(
                    user_id=self.blair_id,
                    week_key=week_key,
                    week_start=week_start,
                    score_1=18,
                ),
                WeeklyEntry(
                    user_id=self.admin_id,
                    week_key=week_key,
                    week_start=week_start,
                    score_1=12,
                ),
            ])
            db.session.commit()

        self.sign_in(self.alex_id)
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'<span class="rank-number">T1</span>', response.data)
        self.assertIn(b'<span class="rank-number">03</span>', response.data)
        self.assertIn(b'<strong>T1</strong>', response.data)

    def test_player_without_current_week_entry_sees_unranked_state(self):
        self.sign_in(self.alex_id)
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'YOUR RANK', response.data)
        self.assertIn(b'LOG A SET', response.data)

    def test_logged_out_visitor_sees_sign_in_rank_state(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'YOUR RANK', response.data)
        self.assertIn(b'SIGN IN', response.data)
        self.assertIn(b'<strong>--</strong>', response.data)

    def test_draw_winner_badge_appears_on_current_and_previous_standings(self):
        week_key, week_start = current_week()
        previous_week_start = week_start - timedelta(days=7)
        previous_week_key = week_key_for(previous_week_start)
        older_week_start = previous_week_start - timedelta(days=7)
        older_week_key = week_key_for(older_week_start)
        with self.app.app_context():
            db.session.add_all([
                WeeklyEntry(
                    user_id=self.alex_id,
                    week_key=week_key,
                    week_start=week_start,
                    score_1=16,
                ),
                WeeklyEntry(
                    user_id=self.alex_id,
                    week_key=previous_week_key,
                    week_start=previous_week_start,
                    score_1=18,
                ),
                WeeklyDraw(
                    week_key=previous_week_key,
                    winner_name='Alex',
                    winner_email='ALEX@example.com',
                    winner_total=90,
                    eligible_count=3,
                    drawn_at=datetime.now(timezone.utc),
                ),
                WeeklyDraw(
                    week_key=older_week_key,
                    winner_name='Alex',
                    winner_email='alex@example.com',
                    winner_total=95,
                    eligible_count=2,
                    drawn_at=datetime.now(timezone.utc),
                ),
            ])
            db.session.commit()

        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.count('👑 ×2'.encode()), 2)
        self.assertIn(b'Weekly random draw winner 2 times', response.data)

    def test_admin_page_is_restricted_to_allowlisted_email(self):
        self.sign_in(self.blair_id)
        self.assertEqual(self.client.get('/admin').status_code, 403)
        self.assertEqual(self.client.post('/admin', data={'action': 'add_challenge'}).status_code, 403)

        self.sign_in(self.admin_id)
        response = self.client.get('/admin')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Administration', response.data)

    def test_admin_can_mark_draw_winner_paid_idempotently(self):
        with self.app.app_context():
            draw = WeeklyDraw(
                week_key='2026-W01',
                winner_name='Alex',
                winner_email='alex@example.com',
                winner_total=80,
                eligible_count=2,
                drawn_at=datetime.now(timezone.utc),
            )
            db.session.add(draw)
            db.session.commit()
            draw_id = draw.id

        self.sign_in(self.admin_id)
        data = {'action': 'mark_draw_paid', 'draw_id': draw_id}
        response = self.client.post('/admin', data=data, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Alex is marked as paid.', response.data)
        self.assertIn(b'payout-paid">PAID', response.data)
        self.assertIn(b'by aaron.j.lael@gmail.com', response.data)
        self.assertNotIn(b'value="mark_draw_paid"', response.data)

        with self.app.app_context():
            payout = WeeklyDrawPayout.query.filter_by(draw_id=draw_id).one()
            paid_at = payout.paid_at
            self.assertEqual(payout.paid_by_email, 'aaron.j.lael@gmail.com')

        response = self.client.post('/admin', data=data, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'already marked as paid', response.data)
        with self.app.app_context():
            self.assertEqual(WeeklyDrawPayout.query.filter_by(draw_id=draw_id).count(), 1)
            self.assertEqual(
                WeeklyDrawPayout.query.filter_by(draw_id=draw_id).one().paid_at,
                paid_at,
            )

    def test_admin_backfills_existing_draws_as_unpaid(self):
        with self.app.app_context():
            db.session.add_all([
                WeeklyDraw(
                    week_key='2026-W01',
                    winner_name='Alex',
                    winner_email='alex@example.com',
                    winner_total=80,
                    eligible_count=2,
                    drawn_at=datetime.now(timezone.utc),
                ),
                WeeklyDraw(
                    week_key='2026-W02',
                    winner_name=None,
                    winner_email=None,
                    winner_total=None,
                    eligible_count=0,
                    drawn_at=datetime.now(timezone.utc),
                ),
            ])
            db.session.commit()

        self.sign_in(self.admin_id)
        response = self.client.get('/admin')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.count(b'payout-unpaid">UNPAID'), 1)
        self.assertIn(b'class="admin-action-button" type="submit">Mark paid', response.data)
        self.assertIn(b'value="mark_draw_paid"', response.data)
        self.assertIn(b'No eligible winner', response.data)

        with self.app.app_context():
            draws = WeeklyDraw.query.order_by(WeeklyDraw.week_key).all()
            payouts = WeeklyDrawPayout.query.order_by(WeeklyDrawPayout.draw_id).all()
            self.assertEqual(len(payouts), len(draws))
            self.assertEqual([payout.draw_id for payout in payouts], [draw.id for draw in draws])
            self.assertTrue(all(payout.paid_at is None for payout in payouts))
            self.assertTrue(all(payout.paid_by_email is None for payout in payouts))

        response = self.client.get('/admin')
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            self.assertEqual(WeeklyDrawPayout.query.count(), WeeklyDraw.query.count())

    def test_app_startup_creates_payout_table_and_backfills_existing_draws(self):
        database_file = tempfile.NamedTemporaryFile(delete=False, suffix='.db')
        database_file.close()
        config = {
            'TESTING': True,
            'WTF_CSRF_ENABLED': False,
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{database_file.name}',
            'SECRET_KEY': 'test-secret',
        }
        existing_app = None
        restarted_app = None
        try:
            existing_app = create_app(config)
            with existing_app.app_context():
                WeeklyDrawPayout.__table__.drop(db.engine)
                draw = WeeklyDraw(
                    week_key='2026-W01',
                    winner_name='Alex',
                    winner_email='alex@example.com',
                    winner_total=80,
                    eligible_count=2,
                    drawn_at=datetime.now(timezone.utc),
                )
                db.session.add(draw)
                db.session.commit()
                draw_id = draw.id
                db.session.remove()
                db.engine.dispose()

            restarted_app = create_app(config)
            with restarted_app.app_context():
                payout = WeeklyDrawPayout.query.filter_by(draw_id=draw_id).one()
                self.assertIsNone(payout.paid_at)
                self.assertIsNone(payout.paid_by_email)
                db.session.remove()
                db.engine.dispose()
        finally:
            for configured_app in (existing_app, restarted_app):
                if configured_app is not None:
                    with configured_app.app_context():
                        db.session.remove()
                        db.engine.dispose()
            os.unlink(database_file.name)

    def test_admin_cannot_mark_draw_without_winner_paid(self):
        with self.app.app_context():
            draw = WeeklyDraw(
                week_key='2026-W01',
                winner_name=None,
                winner_email=None,
                winner_total=None,
                eligible_count=0,
                drawn_at=datetime.now(timezone.utc),
            )
            db.session.add(draw)
            db.session.commit()
            draw_id = draw.id

        self.sign_in(self.admin_id)
        response = self.client.post('/admin', data={
            'action': 'mark_draw_paid',
            'draw_id': draw_id,
        }, follow_redirects=True)
        self.assertIn(b'There is no winner to mark as paid', response.data)
        with self.app.app_context():
            payout = WeeklyDrawPayout.query.filter_by(draw_id=draw_id).one()
            self.assertIsNone(payout.paid_at)
            self.assertIsNone(payout.paid_by_email)

    def test_only_admin_can_mark_draw_winner_paid(self):
        with self.app.app_context():
            draw = WeeklyDraw(
                week_key='2026-W01',
                winner_name='Alex',
                winner_email='alex@example.com',
                winner_total=80,
                eligible_count=2,
                drawn_at=datetime.now(timezone.utc),
            )
            db.session.add(draw)
            db.session.commit()
            draw_id = draw.id

        self.sign_in(self.blair_id)
        response = self.client.post('/admin', data={
            'action': 'mark_draw_paid',
            'draw_id': draw_id,
        })
        self.assertEqual(response.status_code, 403)
        with self.app.app_context():
            self.assertEqual(
                WeeklyDrawPayout.query.filter_by(draw_id=draw_id).count(),
                0,
            )

    def test_admin_player_history_shows_only_most_recent_week(self):
        current_key, current_start = current_week()
        previous_start = current_start - timedelta(days=7)
        previous_key = week_key_for(previous_start)
        with self.app.app_context():
            db.session.add_all([
                WeeklyEntry(
                    user_id=self.blair_id,
                    week_key=current_key,
                    week_start=current_start,
                    score_1=12,
                ),
                WeeklyEntry(
                    user_id=self.blair_id,
                    week_key=previous_key,
                    week_start=previous_start,
                    score_1=7,
                ),
            ])
            db.session.commit()

        self.sign_in(self.admin_id)
        response = self.client.get('/admin')
        self.assertEqual(response.status_code, 200)
        self.assertIn(f'<small>{current_key}: 12</small>'.encode(), response.data)
        self.assertNotIn(f'<small>{previous_key}: 7</small>'.encode(), response.data)

    def test_admin_can_add_challenge_and_assign_it_to_a_week(self):
        self.sign_in(self.admin_id)
        response = self.client.post('/admin', data={
            'action': 'add_challenge',
            'title': 'Clockwork Circle',
            'description': 'Make putts from three marked distances.',
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)

        with self.app.app_context():
            challenge = Challenge.query.filter_by(title='Clockwork Circle').one()
            challenge_id = challenge.id

        week_key, _ = current_week()
        response = self.client.post('/admin', data={
            'action': 'schedule_week',
            'week_key': week_key,
            'challenge_id': challenge_id,
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Clockwork Circle', self.client.get('/').data)
        self.assertIn(b'Make putts from three marked distances.', self.client.get('/').data)

        with self.app.app_context():
            assignment = WeeklyChallenge.query.filter_by(week_key=week_key).one()
            self.assertEqual(assignment.challenge.title, 'Clockwork Circle')

    def test_admin_can_delete_player_and_all_scores_but_not_self(self):
        with self.app.app_context():
            key, start = current_week()
            db.session.add(WeeklyEntry(
                user_id=self.blair_id,
                week_key=key,
                week_start=start,
                score_1=12,
                putt_sequences=[
                    PuttSequence(
                        set_number=1,
                        results=json.dumps([True] * 12 + [False] * 8),
                    ),
                ],
            ))
            db.session.commit()

        self.sign_in(self.admin_id)
        review_page = self.client.get('/admin')
        self.assertIn(b'12', review_page.data)
        self.assertIn(current_week()[0].encode(), review_page.data)
        response = self.client.post('/admin', data={
            'action': 'delete_user',
            'user_id': self.admin_id,
        }, follow_redirects=True)
        self.assertIn(b'cannot delete your own admin account', response.data)

        response = self.client.post('/admin', data={
            'action': 'delete_user',
            'user_id': self.blair_id,
        }, follow_redirects=True)
        self.assertIn(b'permanently deleted', response.data)
        with self.app.app_context():
            self.assertIsNone(db.session.get(User, self.blair_id))
            self.assertEqual(WeeklyEntry.query.filter_by(user_id=self.blair_id).count(), 0)
            self.assertEqual(PuttSequence.query.count(), 0)

    def test_previous_week_draw_is_once_only_and_only_full_rounds_are_eligible(self):
        _, this_monday = current_week()
        previous_monday = this_monday - timedelta(days=7)
        previous_key = week_key_for(previous_monday)
        with self.app.app_context():
            alex_entry = WeeklyEntry(
                user_id=self.alex_id,
                week_key=previous_key,
                week_start=previous_monday,
                score_1=15,
                score_2=16,
                score_3=17,
                score_4=18,
                score_5=19,
            )
            admin_entry = WeeklyEntry(
                user_id=self.admin_id,
                week_key=previous_key,
                week_start=previous_monday,
                score_1=10,
                score_2=10,
                score_3=10,
                score_4=10,
                score_5=10,
            )
            partial_entry = WeeklyEntry(
                user_id=self.blair_id,
                week_key=previous_key,
                week_start=previous_monday,
                score_1=20,
                score_2=20,
                score_3=20,
                score_4=20,
            )
            db.session.add_all([alex_entry, admin_entry, partial_entry])
            db.session.commit()

        def choose_alex(eligible_entries):
            self.assertEqual(
                {entry.user.email for entry in eligible_entries},
                {'alex@example.com', 'aaron.j.lael@gmail.com'},
            )
            return next(entry for entry in eligible_entries if entry.user_id == self.alex_id)

        with patch('app.secrets.choice', side_effect=choose_alex) as random_choice:
            public_page = self.client.get('/')
            self.assertEqual(public_page.status_code, 200)
            self.client.get('/')
            self.assertEqual(random_choice.call_count, 1)

        self.assertIn(b'LAST WEEK', public_page.data)
        self.assertIn(b'A***', public_page.data)
        self.assertNotIn(b'Alex', public_page.data)
        self.assertNotIn(b'alex@example.com', public_page.data)
        with self.app.app_context():
            draw = WeeklyDraw.query.filter_by(week_key=previous_key).one()
            self.assertEqual(draw.winner_name, 'Alex')
            self.assertEqual(draw.winner_email, 'alex@example.com')
            self.assertEqual(draw.winner_total, 85)
            self.assertEqual(draw.eligible_count, 2)
            payout = WeeklyDrawPayout.query.filter_by(draw_id=draw.id).one()
            self.assertIsNone(payout.paid_at)
            self.assertIsNone(payout.paid_by_email)

        self.sign_in(self.admin_id)
        admin_page = self.client.get('/admin')
        self.assertIn(b'alex@example.com', admin_page.data)

    def test_week_with_no_full_round_submissions_records_no_winner(self):
        _, this_monday = current_week()
        previous_monday = this_monday - timedelta(days=7)
        previous_key = week_key_for(previous_monday)
        with self.app.app_context():
            db.session.add(WeeklyEntry(
                user_id=self.blair_id,
                week_key=previous_key,
                week_start=previous_monday,
                score_1=20,
                score_2=20,
            ))
            db.session.commit()

        with patch('app.secrets.choice') as random_choice:
            response = self.client.get('/')
            random_choice.assert_not_called()
        self.assertIn(b'No eligible winner', response.data)
        with self.app.app_context():
            draw = WeeklyDraw.query.filter_by(week_key=previous_key).one()
            self.assertIsNone(draw.winner_name)
            self.assertEqual(draw.eligible_count, 0)
            payout = WeeklyDrawPayout.query.filter_by(draw_id=draw.id).one()
            self.assertIsNone(payout.paid_at)

    def test_empty_previous_week_still_gets_a_no_winner_record(self):
        _, this_monday = current_week()
        previous_key = week_key_for(this_monday - timedelta(days=7))

        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'No eligible winner', response.data)
        with self.app.app_context():
            draw = WeeklyDraw.query.filter_by(week_key=previous_key).one()
            self.assertIsNone(draw.winner_email)
            self.assertEqual(draw.eligible_count, 0)


if __name__ == '__main__':
    unittest.main()
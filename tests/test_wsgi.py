import unittest

from flask import Flask, session, url_for
from werkzeug.test import Client
from werkzeug.wrappers import Response

from app import app as putting_league_app
from medication_app import app as medication_app
from wsgi_adapter import create_application


class WSGIMountTests(unittest.TestCase):
    def setUp(self):
        self.bcss_app = Flask('bcss_test')
        self.bcss_app.config['SECRET_KEY'] = 'test-secret'

        @self.bcss_app.get('/')
        def bcss_home():
            session['visited'] = True
            return url_for('bcss_home')

        application = create_application(
            self.bcss_app,
            putting_league_app,
            medication_app,
        )
        self.client = Client(application, Response)

    def test_putting_league_is_served_at_domain_root(self):
        response = self.client.get('/', base_url='https://league.example.test')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Putting League', response.data)

    def test_bcss_is_mounted_at_bcss_prefix(self):
        response = self.client.get('/bcss/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_data(as_text=True), '/bcss/')
        self.assertTrue(any(
            'session=' in cookie and 'Path=/bcss' in cookie
            for cookie in response.headers.getlist('Set-Cookie')
        ))

    def test_putting_league_static_files_use_root_path(self):
        response = self.client.get('/static/css/league.css')
        try:
            self.assertEqual(response.status_code, 200)
            self.assertIn('text/css', response.content_type)
        finally:
            response.close()

    def test_bcss_session_cookie_is_scoped_to_prefix(self):
        self.assertEqual(self.bcss_app.config['SESSION_COOKIE_PATH'], '/bcss')

    def test_medication_tracker_static_files_use_subpath(self):
        response = self.client.get('/medication/static/medication.css')
        try:
            self.assertEqual(response.status_code, 200)
            self.assertIn('text/css', response.content_type)
        finally:
            response.close()

    def test_medication_tracker_session_cookie_is_scoped(self):
        self.assertEqual(
            medication_app.config['SESSION_COOKIE_NAME'],
            'medication_session',
        )
        self.assertEqual(medication_app.config['SESSION_COOKIE_PATH'], '/medication')
        self.assertTrue(medication_app.config['SESSION_COOKIE_SECURE'])
        self.assertEqual(medication_app.config['SESSION_COOKIE_SAMESITE'], 'Lax')

    def test_medication_google_callback_url_includes_mount_path(self):
        with medication_app.test_request_context(
            '/',
            base_url='https://league.example.test',
            environ_overrides={'SCRIPT_NAME': '/medication'},
        ):
            callback_url = url_for('google_callback', _external=True)

        self.assertEqual(
            callback_url,
            'https://league.example.test/medication/auth/callback',
        )

    def test_putting_league_google_callback_url_uses_root_path(self):
        with putting_league_app.test_request_context(
            '/',
            base_url='https://league.example.test',
        ):
            callback_url = url_for('google_callback', _external=True)

        self.assertEqual(
            callback_url,
            'https://league.example.test/auth/callback',
        )

    def test_homepage_social_preview_uses_root_absolute_urls(self):
        response = self.client.get(
            '/',
            base_url='https://league.example.test',
        )
        page = response.get_data(as_text=True)
        self.assertIn(
            '<meta property="og:url" content="https://league.example.test/">',
            page,
        )
        self.assertIn(
            '<meta property="og:image" content="https://league.example.test/static/share-preview.png">',
            page,
        )

        image = self.client.get('/static/share-preview.png')
        try:
            self.assertEqual(image.status_code, 200)
            self.assertEqual(image.content_type, 'image/png')
        finally:
            image.close()

    def test_putting_league_session_cookie_is_scoped_at_root(self):
        response = self.client.get('/', base_url='https://league.example.test')
        cookies = response.headers.getlist('Set-Cookie')

        self.assertTrue(any(
            'putting_league_session=' in cookie
            and 'Path=/' in cookie
            and 'Secure' in cookie
            and 'SameSite=Lax' in cookie
            for cookie in cookies
        ))
        self.assertEqual(
            putting_league_app.config['REMEMBER_COOKIE_NAME'],
            'putting_league_remember',
        )
        self.assertEqual(
            putting_league_app.config['REMEMBER_COOKIE_PATH'],
            '/',
        )
        self.assertTrue(putting_league_app.config['REMEMBER_COOKIE_SECURE'])
        self.assertEqual(putting_league_app.config['REMEMBER_COOKIE_SAMESITE'], 'Lax')


if __name__ == '__main__':
    unittest.main()

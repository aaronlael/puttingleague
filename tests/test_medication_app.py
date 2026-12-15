import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from unittest.mock import patch

from medication_app import (
    create_app,
    send_due_medication_reminders,
    send_reminder_email,
)
from medication_models import MedicationEntry, MedicationReminder, db


class MedicationTrackerTests(unittest.TestCase):
    def setUp(self):
        self.database_file = tempfile.NamedTemporaryFile(delete=False, suffix='.db')
        self.database_file.close()
        self.becca_email = 'beccasorgert@gmail.com'
        self.aaron_email = 'aaron.j.lael@gmail.com'
        self.app = create_app({
            'TESTING': True,
            'WTF_CSRF_ENABLED': False,
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{self.database_file.name}',
            'SECRET_KEY': 'test-medication-secret',
            'MEDICATION_ENTRY_EMAIL': self.becca_email,
            'MEDICATION_HISTORY_EMAILS': f'{self.becca_email},{self.aaron_email}',
        })
        self.client = self.app.test_client()
        with self.app.app_context():
            db.drop_all()
            db.create_all()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()
        os.unlink(self.database_file.name)

    def sign_in(self, email):
        with self.client.session_transaction() as session:
            session['_user_id'] = email
            session['_fresh'] = True

    def test_entry_account_can_save_taken_and_missed_doses(self):
        self.sign_in(self.becca_email)
        before = datetime.now(timezone.utc)
        response = self.client.post('/entries', data={
            'dosing_time': 'morning',
            'taken': 'yes',
            'dose_mg': '25.5',
        }, follow_redirects=True)
        after = datetime.now(timezone.utc)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Medication entry saved.', response.data)

        response = self.client.post('/entries', data={
            'dosing_time': 'evening',
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'0.000 mg', response.data)
        self.assertIn(b'Not taken', response.data)

        with self.app.app_context():
            entries = MedicationEntry.query.order_by(MedicationEntry.id).all()
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0].dose_mg, Decimal('25.500'))
            self.assertTrue(entries[0].taken)
            self.assertEqual(entries[0].dosing_time, 'morning')
            self.assertGreaterEqual(
                entries[0].submitted_at.replace(tzinfo=timezone.utc),
                before,
            )
            self.assertLessEqual(
                entries[0].submitted_at.replace(tzinfo=timezone.utc),
                after,
            )
            self.assertEqual(entries[1].dose_mg, Decimal('0.000'))
            self.assertFalse(entries[1].taken)

    def test_invalid_dose_and_dosing_period_are_not_saved(self):
        self.sign_in(self.becca_email)
        for data in (
            {'dosing_time': 'morning', 'taken': 'yes', 'dose_mg': '0'},
            {'dosing_time': 'lunch', 'taken': 'yes', 'dose_mg': '1.2345'},
            {'dosing_time': 'night', 'taken': 'yes', 'dose_mg': '10'},
        ):
            response = self.client.post('/entries', data=data, follow_redirects=True)
            self.assertEqual(response.status_code, 200)

        with self.app.app_context():
            self.assertEqual(MedicationEntry.query.count(), 0)

    def test_history_is_grouped_by_day_with_daily_totals(self):
        with self.app.app_context():
            now = datetime.now(timezone.utc)
            db.session.add_all([
                MedicationEntry(
                    dose_mg=Decimal('12.000'),
                    dosing_time='lunch',
                    taken=True,
                    submitted_at=now,
                ),
                MedicationEntry(
                    dose_mg=Decimal('0.000'),
                    dosing_time='evening',
                    taken=False,
                    submitted_at=now - timedelta(days=14),
                ),
                MedicationEntry(
                    dose_mg=Decimal('3.500'),
                    dosing_time='morning',
                    taken=True,
                    submitted_at=now,
                ),
            ])
            db.session.commit()

        for email in (self.becca_email, self.aaron_email):
            self.sign_in(email)
            response = self.client.get('/history')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data.count(b'<details class="day-accordion"'), 2)
            self.assertIn(b'12.000 mg', response.data)
            self.assertIn(b'Not taken', response.data)
            self.assertIn(b'2 of 3 times logged', response.data)
            self.assertIn(b'15.500 mg total', response.data)

    def test_duplicate_dosing_time_for_same_mountain_day_is_rejected(self):
        self.sign_in(self.becca_email)
        response = self.client.post('/entries', data={
            'dosing_time': 'morning',
            'taken': 'yes',
            'dose_mg': '10',
        })
        self.assertEqual(response.status_code, 302)

        response = self.client.post('/entries', data={
            'dosing_time': 'morning',
            'taken': 'yes',
            'dose_mg': '20',
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'An entry for morning has already been saved today.', response.data)

        with self.app.app_context():
            self.assertEqual(MedicationEntry.query.count(), 1)
            entry = MedicationEntry.query.one()
            self.assertEqual(entry.dose_mg, Decimal('10.000'))

    def test_entry_account_can_delete_entry_from_history(self):
        self.sign_in(self.becca_email)
        with self.app.app_context():
            entry = MedicationEntry(
                dose_mg=Decimal('10.000'),
                dosing_time='morning',
                taken=True,
                submitted_at=datetime.now(timezone.utc),
            )
            db.session.add(entry)
            db.session.commit()
            entry_id = entry.id

        response = self.client.post(
            f'/entries/{entry_id}/delete',
            data={'return_to': 'history'},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Medication entry deleted.', response.data)
        self.assertIn(b'No medication entries yet.', response.data)

        with self.app.app_context():
            self.assertIsNone(db.session.get(MedicationEntry, entry_id))

    def test_history_only_user_cannot_delete_entry(self):
        self.sign_in(self.aaron_email)
        with self.app.app_context():
            entry = MedicationEntry(
                dose_mg=Decimal('10.000'),
                dosing_time='morning',
                taken=True,
                submitted_at=datetime.now(timezone.utc),
            )
            db.session.add(entry)
            db.session.commit()
            entry_id = entry.id

        self.assertEqual(
            self.client.post(f'/entries/{entry_id}/delete').status_code,
            403,
        )
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(MedicationEntry, entry_id))

    def test_history_only_user_cannot_open_or_post_to_entry_page(self):
        self.sign_in(self.aaron_email)
        response = self.client.get('/')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'], '/history')
        self.assertEqual(self.client.post('/entries', data={
            'dosing_time': 'morning',
            'taken': 'yes',
            'dose_mg': '10',
        }).status_code, 403)

    def test_unlisted_account_cannot_access_tracker(self):
        self.sign_in('stranger@example.com')
        self.assertEqual(self.client.get('/history').status_code, 302)
        self.assertEqual(self.client.post('/entries', data={
            'dosing_time': 'morning',
            'taken': 'yes',
            'dose_mg': '10',
        }).status_code, 302)

    def test_google_sign_in_sets_30_day_remember_cookie(self):
        profile = {
            'sub': 'google-user-id',
            'email': self.becca_email,
            'email_verified': True,
            'name': 'Becca',
        }
        with patch(
            'medication_app.oauth.google.authorize_access_token',
            return_value={'userinfo': profile},
        ):
            response = self.client.get('/auth/callback')

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.app.config['REMEMBER_COOKIE_DURATION'],
            timedelta(days=30),
        )
        remember_cookie = next(
            cookie for cookie in response.headers.getlist('Set-Cookie')
            if cookie.startswith('remember_token=')
        )
        expires_value = remember_cookie.split('Expires=', 1)[1].split(';', 1)[0]
        expires_at = parsedate_to_datetime(expires_value)
        expected_expiry = datetime.now(timezone.utc) + timedelta(days=30)
        self.assertLess(
            abs((expires_at - expected_expiry).total_seconds()),
            60,
        )

    def test_reminders_wait_until_mountain_threshold_and_are_sent_once(self):
        before_threshold = datetime(2026, 12, 12, 14, 59, tzinfo=timezone.utc)
        threshold = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)
        with self.app.app_context():
            with patch('medication_app.send_reminder_email') as send_email:
                self.assertEqual(
                    send_due_medication_reminders(self.app, before_threshold),
                    [],
                )
                self.assertEqual(
                    send_due_medication_reminders(self.app, threshold),
                    ['morning'],
                )
                self.assertEqual(
                    send_due_medication_reminders(
                        self.app,
                        threshold + timedelta(minutes=15),
                    ),
                    [],
                )

            send_email.assert_called_once_with(self.app, 'morning')
            self.assertEqual(MedicationReminder.query.count(), 1)
            reminder = MedicationReminder.query.one()
            self.assertEqual(reminder.reminder_date.isoformat(), '2026-12-12')
            self.assertEqual(reminder.dosing_time, 'morning')

    def test_reminders_use_mountain_time_across_daylight_saving(self):
        cases = (
            datetime(2026, 1, 15, 15, 0, tzinfo=timezone.utc),
            datetime(2026, 7, 15, 14, 0, tzinfo=timezone.utc),
        )
        for threshold in cases:
            with self.subTest(threshold=threshold), self.app.app_context():
                with patch('medication_app.send_reminder_email') as send_email:
                    self.assertEqual(
                        send_due_medication_reminders(self.app, threshold),
                        ['morning'],
                    )
                send_email.assert_called_once_with(self.app, 'morning')
                db.session.query(MedicationReminder).delete()
                db.session.commit()

    def test_any_entry_in_period_suppresses_reminder_including_not_taken(self):
        with self.app.app_context():
            db.session.add(MedicationEntry(
                dose_mg=Decimal('0.000'),
                dosing_time='morning',
                taken=False,
                submitted_at=datetime(2026, 12, 12, 14, 30, tzinfo=timezone.utc),
            ))
            db.session.commit()

            with patch('medication_app.send_reminder_email') as send_email:
                self.assertEqual(
                    send_due_medication_reminders(
                        self.app,
                        datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc),
                    ),
                    [],
                )
            send_email.assert_not_called()
            self.assertEqual(MedicationReminder.query.count(), 0)

    def test_failed_email_is_not_marked_as_sent(self):
        with self.app.app_context():
            with patch(
                'medication_app.send_reminder_email',
                side_effect=OSError('SMTP unavailable'),
            ):
                with self.assertRaisesRegex(OSError, 'SMTP unavailable'):
                    send_due_medication_reminders(
                        self.app,
                        datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc),
                    )
            self.assertEqual(MedicationReminder.query.count(), 0)

    def test_reminder_email_uses_configured_recipient_and_starttls(self):
        self.app.config.update({
            'MEDICATION_REMINDER_EMAIL': self.aaron_email,
            'MEDICATION_SMTP_HOST': 'smtp.example.test',
            'MEDICATION_SMTP_PORT': '587',
            'MEDICATION_SMTP_USERNAME': 'sender@example.test',
            'MEDICATION_SMTP_PASSWORD': 'test-password',
            'MEDICATION_SMTP_FROM': 'sender@example.test',
        })
        with patch('medication_app.smtplib.SMTP') as smtp_factory:
            smtp = smtp_factory.return_value.__enter__.return_value
            send_reminder_email(self.app, 'morning')

        smtp_factory.assert_called_once_with(
            'smtp.example.test',
            587,
            timeout=30,
        )
        smtp.starttls.assert_called_once()
        smtp.login.assert_called_once_with('sender@example.test', 'test-password')
        message = smtp.send_message.call_args.args[0]
        self.assertEqual(message['To'], self.aaron_email)
        self.assertIn('breakfast', message['Subject'])
        self.assertIn('8:00 AM Mountain Time', message.get_content())
        self.assertNotIn('mg', message.get_content())


if __name__ == '__main__':
    unittest.main()

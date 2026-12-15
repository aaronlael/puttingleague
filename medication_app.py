from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email.message import EmailMessage
import os
import smtplib
import ssl
from zoneinfo import ZoneInfo

from authlib.integrations.flask_client import OAuth
from flask import Flask, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import (
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from flask_wtf import CSRFProtect

from medication_models import MedicationEntry, MedicationReminder, db

MOUNTAIN_TIME = ZoneInfo('America/Denver')
DOSING_TIMES = ('morning', 'lunch', 'evening')
REMINDER_THRESHOLDS = {
    'morning': time(8, 0),
    'lunch': time(13, 0),
    'evening': time(20, 0),
}
REMINDER_LABELS = {
    'morning': 'breakfast',
    'lunch': 'lunch',
    'evening': 'bedtime',
}
MAX_DOSE_MG = Decimal('999999999.999')

login_manager = LoginManager()
login_manager.login_view = 'login_page'
oauth = OAuth()


class MedicationUser(UserMixin):
    def __init__(self, email, name):
        self.id = email
        self.email = email
        self.name = name


def allowed_history_emails(app):
    emails = app.config.get('MEDICATION_HISTORY_EMAILS', '')
    return {
        email.strip().casefold()
        for email in emails.split(',')
        if email.strip()
    }


def can_view_history(user, app):
    return bool(
        user.is_authenticated
        and user.email.casefold() in allowed_history_emails(app)
    )


def can_enter_doses(user, app):
    entry_email = app.config.get('MEDICATION_ENTRY_EMAIL', '').strip().casefold()
    return bool(user.is_authenticated and entry_email and user.email.casefold() == entry_email)


@login_manager.user_loader
def load_user(email):
    normalized_email = (email or '').strip().casefold()
    if normalized_email not in allowed_history_emails(current_app):
        entry_email = current_app.config.get('MEDICATION_ENTRY_EMAIL', '').strip().casefold()
        if normalized_email != entry_email or not entry_email:
            return None
    return MedicationUser(normalized_email, normalized_email.split('@')[0])


def utc_timestamp(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def local_day(submitted_at):
    return utc_timestamp(submitted_at).astimezone(MOUNTAIN_TIME).date()


def local_day_bounds(local_date):
    day_start = datetime.combine(local_date, time.min, tzinfo=MOUNTAIN_TIME)
    next_day_start = datetime.combine(
        local_date + timedelta(days=1),
        time.min,
        tzinfo=MOUNTAIN_TIME,
    )
    return day_start.astimezone(timezone.utc), next_day_start.astimezone(timezone.utc)


def send_reminder_email(app, dosing_time):
    settings = {
        'MEDICATION_SMTP_HOST': app.config.get('MEDICATION_SMTP_HOST'),
        'MEDICATION_SMTP_USERNAME': app.config.get('MEDICATION_SMTP_USERNAME'),
        'MEDICATION_SMTP_PASSWORD': app.config.get('MEDICATION_SMTP_PASSWORD'),
        'MEDICATION_SMTP_FROM': app.config.get('MEDICATION_SMTP_FROM'),
        'MEDICATION_REMINDER_EMAIL': app.config.get('MEDICATION_REMINDER_EMAIL'),
    }
    missing_settings = [name for name, value in settings.items() if not value]
    if missing_settings:
        raise RuntimeError(
            'Missing medication reminder email settings: '
            + ', '.join(missing_settings)
        )

    try:
        smtp_port = int(app.config.get('MEDICATION_SMTP_PORT', 587))
    except (TypeError, ValueError) as error:
        raise RuntimeError('MEDICATION_SMTP_PORT must be a valid port number.') from error
    if not 1 <= smtp_port <= 65535:
        raise RuntimeError('MEDICATION_SMTP_PORT must be between 1 and 65535.')

    label = REMINDER_LABELS[dosing_time]
    threshold = REMINDER_THRESHOLDS[dosing_time].strftime('%I:%M %p').lstrip('0')
    message = EmailMessage()
    message['Subject'] = f'Medication tracker check-in: {label}'
    message['From'] = settings['MEDICATION_SMTP_FROM']
    message['To'] = settings['MEDICATION_REMINDER_EMAIL']
    message.set_content(
        f"There isn't a {label} medication entry logged for today as of "
        f"{threshold} Mountain Time. When convenient, please check in with "
        "Becca. Follow the prescriber's instructions for any missed dose."
    )

    with smtplib.SMTP(
        settings['MEDICATION_SMTP_HOST'],
        smtp_port,
        timeout=30,
    ) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context())
        smtp.ehlo()
        smtp.login(
            settings['MEDICATION_SMTP_USERNAME'],
            settings['MEDICATION_SMTP_PASSWORD'],
        )
        smtp.send_message(message)


def send_due_medication_reminders(app, now=None):
    now_utc = utc_timestamp(now or datetime.now(timezone.utc))
    local_now = now_utc.astimezone(MOUNTAIN_TIME)
    local_date = local_now.date()
    day_start = datetime.combine(local_date, time.min, tzinfo=MOUNTAIN_TIME)
    next_day_start = datetime.combine(
        local_date + timedelta(days=1),
        time.min,
        tzinfo=MOUNTAIN_TIME,
    )
    day_start_utc = day_start.astimezone(timezone.utc)
    next_day_start_utc = next_day_start.astimezone(timezone.utc)
    sent_reminders = []

    for dosing_time, threshold in REMINDER_THRESHOLDS.items():
        if local_now.timetz().replace(tzinfo=None) < threshold:
            continue
        already_sent = MedicationReminder.query.filter_by(
            reminder_date=local_date,
            dosing_time=dosing_time,
        ).first()
        if already_sent:
            continue

        entry_exists = MedicationEntry.query.filter(
            MedicationEntry.dosing_time == dosing_time,
            MedicationEntry.submitted_at >= day_start_utc,
            MedicationEntry.submitted_at < next_day_start_utc,
        ).first()
        if entry_exists:
            continue

        send_reminder_email(app, dosing_time)
        db.session.add(MedicationReminder(
            reminder_date=local_date,
            dosing_time=dosing_time,
            sent_at=now_utc,
        ))
        db.session.commit()
        sent_reminders.append(dosing_time)

    return sent_reminders


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get('MEDICATION_SECRET_KEY') or os.environ.get('SECRET_KEY'),
        REMEMBER_COOKIE_DURATION=timedelta(days=30),
        SQLALCHEMY_DATABASE_URI=os.environ.get(
            'MEDICATION_DATABASE_URI',
            'sqlite:///' + os.path.join(os.path.abspath(os.path.dirname(__file__)), 'medication.db'),
        ),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        GOOGLE_CLIENT_ID=os.environ.get('GOOGLE_CLIENT_ID'),
        GOOGLE_CLIENT_SECRET=os.environ.get('GOOGLE_CLIENT_SECRET'),
        MEDICATION_ENTRY_EMAIL=os.environ.get('MEDICATION_ENTRY_EMAIL', ''),
        MEDICATION_HISTORY_EMAILS=os.environ.get('MEDICATION_HISTORY_EMAILS', ''),
        MEDICATION_REMINDER_EMAIL=os.environ.get(
            'MEDICATION_REMINDER_EMAIL',
            'aaron.j.lael@gmail.com',
        ),
        MEDICATION_SMTP_HOST=os.environ.get('MEDICATION_SMTP_HOST'),
        MEDICATION_SMTP_PORT=os.environ.get('MEDICATION_SMTP_PORT', '587'),
        MEDICATION_SMTP_USERNAME=os.environ.get('MEDICATION_SMTP_USERNAME'),
        MEDICATION_SMTP_PASSWORD=os.environ.get('MEDICATION_SMTP_PASSWORD'),
        MEDICATION_SMTP_FROM=os.environ.get('MEDICATION_SMTP_FROM'),
    )
    if test_config:
        app.config.update(test_config)

    db.init_app(app)
    CSRFProtect(app)
    login_manager.init_app(app)
    oauth.init_app(app)
    oauth.register(
        name='google',
        client_id=app.config.get('GOOGLE_CLIENT_ID'),
        client_secret=app.config.get('GOOGLE_CLIENT_SECRET'),
        server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',
        client_kwargs={'scope': 'openid email profile'},
    )

    @app.template_filter('local_submission_time')
    def local_submission_time(value):
        return utc_timestamp(value).astimezone(MOUNTAIN_TIME).strftime(
            '%b %d, %Y %I:%M:%S %p %Z'
        )

    @app.template_filter('utc_iso')
    def utc_iso(value):
        return utc_timestamp(value).isoformat().replace('+00:00', 'Z')

    @app.context_processor
    def inject_access():
        return {
            'can_view_history': can_view_history(current_user, app),
            'can_enter_doses': can_enter_doses(current_user, app),
        }

    with app.app_context():
        db.create_all()

    @app.get('/login')
    def login_page():
        return render_template('medication/login.html')

    @app.get('/')
    @login_required
    def home():
        if not can_enter_doses(current_user, app):
            if can_view_history(current_user, app):
                return redirect(url_for('history'))
            abort(403)

        day_start, next_day_start = local_day_bounds(
            datetime.now(timezone.utc).astimezone(MOUNTAIN_TIME).date()
        )
        entries = MedicationEntry.query.filter(
            MedicationEntry.submitted_at >= day_start,
            MedicationEntry.submitted_at < next_day_start,
        ).order_by(MedicationEntry.submitted_at.desc()).all()
        return render_template(
            'medication/today.html',
            entries=entries,
            dosing_times=DOSING_TIMES,
        )

    @app.post('/entries')
    @login_required
    def submit_entry():
        if not can_enter_doses(current_user, app):
            abort(403)

        dosing_time = request.form.get('dosing_time', '')
        if dosing_time not in DOSING_TIMES:
            flash('Choose morning, lunch, or evening.')
            return redirect(url_for('home'))

        submitted_at = datetime.now(timezone.utc)
        day_start, next_day_start = local_day_bounds(
            submitted_at.astimezone(MOUNTAIN_TIME).date()
        )
        existing_entry = MedicationEntry.query.filter(
            MedicationEntry.dosing_time == dosing_time,
            MedicationEntry.submitted_at >= day_start,
            MedicationEntry.submitted_at < next_day_start,
        ).first()
        if existing_entry:
            flash(
                f'An entry for {dosing_time} has already been saved today.'
            )
            return redirect(url_for('home'))

        taken_value = request.form.get('taken')
        if taken_value not in (None, 'yes'):
            flash('The taken status is invalid. Please try again.')
            return redirect(url_for('home'))
        taken = taken_value == 'yes'

        if taken:
            try:
                dose_mg = Decimal(request.form.get('dose_mg', '').strip())
            except (InvalidOperation, AttributeError):
                flash('Enter the dose in mg.')
                return redirect(url_for('home'))
            if not dose_mg.is_finite() or dose_mg <= 0 or dose_mg > MAX_DOSE_MG:
                flash('A taken dose must be greater than 0 mg and no more than 999999999.999 mg.')
                return redirect(url_for('home'))
            try:
                has_supported_precision = (
                    dose_mg.quantize(Decimal('0.001')) == dose_mg
                )
            except InvalidOperation:
                has_supported_precision = False
            if not has_supported_precision:
                flash('A dose can have no more than three decimal places.')
                return redirect(url_for('home'))
        else:
            dose_mg = Decimal('0')

        db.session.add(MedicationEntry(
            dose_mg=dose_mg,
            dosing_time=dosing_time,
            taken=taken,
            submitted_at=submitted_at,
        ))
        db.session.commit()
        flash('Medication entry saved.')
        return redirect(url_for('home'))

    @app.post('/entries/<int:entry_id>/delete')
    @login_required
    def delete_entry(entry_id):
        if not can_enter_doses(current_user, app):
            abort(403)

        entry = db.session.get(MedicationEntry, entry_id)
        if entry is None:
            abort(404)

        db.session.delete(entry)
        db.session.commit()
        flash('Medication entry deleted.')
        destination = request.form.get('return_to')
        return redirect(url_for('history' if destination == 'history' else 'home'))

    @app.get('/history')
    @login_required
    def history():
        if not can_view_history(current_user, app):
            abort(403)

        entries = MedicationEntry.query.order_by(MedicationEntry.submitted_at.desc()).all()
        grouped = {}
        for entry in entries:
            day = local_day(entry.submitted_at)
            grouped.setdefault(day, []).append(entry)

        days = []
        for day in sorted(grouped, reverse=True):
            day_entries = grouped[day]
            days.append({
                'label': day.strftime('%A, %B %d, %Y'),
                'entries': day_entries,
                'logged_times': len({
                    entry.dosing_time for entry in day_entries
                }),
                'total_dose_mg': sum(
                    (entry.dose_mg for entry in day_entries),
                    Decimal('0'),
                ),
            })
        return render_template('medication/history.html', days=days)

    @app.get('/auth/google')
    def google_login():
        if not app.config.get('GOOGLE_CLIENT_ID') or not app.config.get('GOOGLE_CLIENT_SECRET'):
            abort(503, 'Google sign-in is not configured for the medication tracker.')
        redirect_uri = url_for('google_callback', _external=True)
        return oauth.google.authorize_redirect(redirect_uri)

    @app.get('/auth/callback')
    def google_callback():
        token = oauth.google.authorize_access_token()
        profile = token.get('userinfo') or oauth.google.parse_id_token(token)
        if (
            not profile
            or not profile.get('sub')
            or not profile.get('email')
            or profile.get('email_verified') is not True
        ):
            abort(400, 'Google did not provide a verified account profile.')

        email = profile['email'].strip().casefold()
        if email not in allowed_history_emails(app) and email != app.config.get(
            'MEDICATION_ENTRY_EMAIL', ''
        ).strip().casefold():
            abort(403)

        login_user(MedicationUser(
            email,
            profile.get('name') or email.split('@')[0],
        ), remember=True)
        return redirect(url_for('home'))

    @app.post('/logout')
    @login_required
    def logout():
        logout_user()
        return redirect(url_for('login_page'))

    return app


app = create_app()

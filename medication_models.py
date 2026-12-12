from sqlalchemy import CheckConstraint, UniqueConstraint
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


class MedicationEntry(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    dose_mg = db.Column(db.Numeric(12, 3), nullable=False)
    dosing_time = db.Column(db.String(10), nullable=False)
    taken = db.Column(db.Boolean, nullable=False)
    submitted_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)

    __table_args__ = (
        CheckConstraint(
            "dosing_time IN ('morning', 'lunch', 'evening')",
            name='valid_medication_dosing_time',
        ),
        CheckConstraint('dose_mg >= 0', name='nonnegative_medication_dose'),
    )


class MedicationReminder(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    reminder_date = db.Column(db.Date, nullable=False)
    dosing_time = db.Column(db.String(10), nullable=False)
    sent_at = db.Column(db.DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            'reminder_date',
            'dosing_time',
            name='one_medication_reminder_per_dose_per_day',
        ),
        CheckConstraint(
            "dosing_time IN ('morning', 'lunch', 'evening')",
            name='valid_medication_reminder_dosing_time',
        ),
    )

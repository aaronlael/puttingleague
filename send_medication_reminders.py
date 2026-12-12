import os

from dotenv import load_dotenv

project_directory = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(project_directory, '.env'))

from medication_app import app, send_due_medication_reminders


def main():
    with app.app_context():
        sent = send_due_medication_reminders(app)
    print(f'Sent {len(sent)} medication reminder(s).')


if __name__ == '__main__':
    main()

from werkzeug.middleware.dispatcher import DispatcherMiddleware


def create_application(bcss_app, putting_league_app, medication_app=None):
    putting_league_app.config['SESSION_COOKIE_NAME'] = 'putting_league_session'
    putting_league_app.config['SESSION_COOKIE_PATH'] = '/'
    putting_league_app.config['SESSION_COOKIE_SECURE'] = True
    putting_league_app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
    putting_league_app.config['REMEMBER_COOKIE_NAME'] = 'putting_league_remember'
    putting_league_app.config['REMEMBER_COOKIE_PATH'] = '/'
    putting_league_app.config['REMEMBER_COOKIE_SECURE'] = True
    putting_league_app.config['REMEMBER_COOKIE_SAMESITE'] = 'Lax'
    bcss_app.config['SESSION_COOKIE_PATH'] = '/bcss'
    mounted_apps = {'/bcss': bcss_app}
    if medication_app is not None:
        medication_app.config['SESSION_COOKIE_NAME'] = 'medication_session'
        medication_app.config['SESSION_COOKIE_PATH'] = '/medication'
        medication_app.config['SESSION_COOKIE_SECURE'] = True
        medication_app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
        medication_app.config['REMEMBER_COOKIE_NAME'] = 'medication_remember'
        medication_app.config['REMEMBER_COOKIE_PATH'] = '/medication'
        medication_app.config['REMEMBER_COOKIE_SECURE'] = True
        medication_app.config['REMEMBER_COOKIE_SAMESITE'] = 'Lax'
        mounted_apps['/medication'] = medication_app
    return DispatcherMiddleware(
        putting_league_app,
        mounted_apps,
    )

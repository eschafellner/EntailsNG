"""
Django settings for EntailsNG project.
"""

import os
import sys
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP
from dotenv import load_dotenv

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# .env aus BASE_DIR laden (falls vorhanden)
load_dotenv(BASE_DIR / '.env')


def env_bool(key, default=False):
    """Parst eine Boolean-Umgebungsvariable robust und sicher."""
    val = os.environ.get(key)
    if val is None:
        return default
    return str(val).strip().lower() in ('true', '1', 't', 'yes')


# -----------------------------------------------------------------------------
# Basis & Core-Sicherheit (Fail-Fast Validierung)
# -----------------------------------------------------------------------------
DEBUG = env_bool('DEBUG', default=False)
DEMO_MODE = env_bool('DEMO_MODE', default=False)

# Laufumgebung: ausdrücklich per DJANGO_ENV=test (z. B. andere Testrunner), sonst nur
# über das Unterkommando ("manage.py test"), nicht über beliebige weitere Argumente.
MANAGEMENT_COMMAND = sys.argv[1] if len(sys.argv) > 1 else ''
DJANGO_ENV = os.environ.get('DJANGO_ENV', '').strip().lower()
IS_TESTING = DJANGO_ENV == 'test' or (not DJANGO_ENV and MANAGEMENT_COMMAND == 'test')

SECRET_KEY = os.environ.get('SECRET_KEY')
if not SECRET_KEY:
    raise ImproperlyConfigured(
        "Umgebungsvariable SECRET_KEY ist zwingend erforderlich und darf nicht leer sein!"
    )

FIELD_ENCRYPTION_KEY = os.environ.get('FIELD_ENCRYPTION_KEY', '')
USER_BAN_HMAC_KEY = os.environ.get('USER_BAN_HMAC_KEY', '')
if not FIELD_ENCRYPTION_KEY and not DEBUG and not IS_TESTING:
    import warnings
    warnings.warn(
        "FIELD_ENCRYPTION_KEY ist nicht gesetzt. Gespeicherte SMTP-Passwörter "
        "werden mit dem SECRET_KEY verschlüsselt und sind nach dessen Änderung "
        "unlesbar.",
        RuntimeWarning,
    )

# Platzhalter aus .env.example sind öffentlich bekannt und dürfen im Betrieb nie verwendet werden
# (Security-Audit 2026-11, Härtung 24). Lokal mit DEBUG=True und in Tests nur eine Warnung.
PLACEHOLDER_PREFIXES = ('hier-ein', 'dein-')


def _insecure_secret_settings():
    problems = []
    for name, value in (('SECRET_KEY', SECRET_KEY), ('FIELD_ENCRYPTION_KEY', FIELD_ENCRYPTION_KEY),
                        ('USER_BAN_HMAC_KEY', USER_BAN_HMAC_KEY), ('DB_PASSWORD', os.environ.get('DB_PASSWORD', '')),
                        ('REDIS_URL', os.environ.get('REDIS_URL', '')), ('BACKUP_ENCRYPTION_KEY', os.environ.get('BACKUP_ENCRYPTION_KEY', ''))):
        text = (value or '').lower()
        # In REDIS_URL steckt der Platzhalter mitten in der URL, sonst am Anfang.
        if (any(prefix in text for prefix in PLACEHOLDER_PREFIXES) if name == 'REDIS_URL'
                else text.startswith(PLACEHOLDER_PREFIXES)):
            problems.append(f'{name} enthält noch den Platzhalter aus .env.example')
    if len(SECRET_KEY) < 32:
        problems.append('SECRET_KEY ist kürzer als 32 Zeichen')
    return problems


_SECRET_PROBLEMS = _insecure_secret_settings()
if _SECRET_PROBLEMS and not DEBUG and not IS_TESTING:
    raise ImproperlyConfigured(
        'Unsichere Konfiguration: ' + '; '.join(_SECRET_PROBLEMS)
        + '. Werte mit python3 -c "import secrets; print(secrets.token_urlsafe(50))" neu erzeugen.')
elif _SECRET_PROBLEMS and not IS_TESTING:
    import warnings
    warnings.warn('Unsichere Konfiguration (nur mit DEBUG=True geduldet): ' + '; '.join(_SECRET_PROBLEMS), RuntimeWarning)

ALLOWED_HOSTS_ENV = os.environ.get('ALLOWED_HOSTS')
if ALLOWED_HOSTS_ENV:
    ALLOWED_HOSTS = [h.strip() for h in ALLOWED_HOSTS_ENV.split(',') if h.strip()]
elif DEBUG:
    ALLOWED_HOSTS = ['*']
else:
    raise ImproperlyConfigured(
        "Umgebungsvariable ALLOWED_HOSTS muss im Produktionsbetrieb (DEBUG=False) zwingend konfiguriert sein!"
    )

CSRF_TRUSTED_ORIGINS_ENV = os.environ.get('CSRF_TRUSTED_ORIGINS')
if CSRF_TRUSTED_ORIGINS_ENV:
    CSRF_TRUSTED_ORIGINS = [o.strip() for o in CSRF_TRUSTED_ORIGINS_ENV.split(',') if o.strip()]
else:
    CSRF_TRUSTED_ORIGINS = []

TRUST_CLOUDFLARE = env_bool('TRUST_CLOUDFLARE', default=False)


# -----------------------------------------------------------------------------
# Application definition
# -----------------------------------------------------------------------------
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    # EntailsNG Apps:
    'users',
    'tinymce',
    'events',
    'configuration',
    'contact',
    'seating',
    'info',
    'knowledge',
    'news',
    'clans',
    'emails',
    'tournaments',
    'media_designer',
    'sponsors',
    'backups',
]

MIDDLEWARE = [
    'configuration.proxy.TrustedProxyHeadersMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.middleware.csp.ContentSecurityPolicyMiddleware',
    'backups.middleware.BackupMaintenanceMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'configuration.middleware.RequestCacheMiddleware',
    'configuration.middleware.DynamicDebugMiddleware',
]

# Content-Security-Policy (F-006): zunächst nur Report-Only, damit Verstöße (Inline-Skripte,
# externe Quellen) in der Browserkonsole sichtbar werden, ohne etwas zu blockieren. Seitenbezogene
# erzwungene Policies (Info-Einbettungen, Wissensbasis-Anhänge) bleiben unberührt.
CSP_REPORT_ONLY = env_bool('CSP_REPORT_ONLY', default=True)
SECURE_CSP_REPORT_ONLY = {
    'default-src': [CSP.SELF],
    'script-src': [CSP.SELF],
    'style-src': [CSP.SELF, CSP.UNSAFE_INLINE],
    'img-src': [CSP.SELF, 'data:', 'https:'],
    'font-src': [CSP.SELF],
    'connect-src': [CSP.SELF],
    'frame-src': ['https:'],
    'object-src': [CSP.NONE],
    'base-uri': [CSP.SELF],
    'form-action': [CSP.SELF],
} if CSP_REPORT_ONLY else {}

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'configuration.context_processors.feature_flags',
                'emails.context_processors.email_status',
                'django.contrib.messages.context_processors.messages',
            ],
            'builtins': [
                'configuration.templatetags.translations',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# -----------------------------------------------------------------------------
# PostgreSQL-Konfiguration (alle Umgebungen)
# -----------------------------------------------------------------------------
db_name = os.environ.get('DB_NAME')
db_user = os.environ.get('DB_USER')
db_password = os.environ.get('DB_PASSWORD')
db_host = os.environ.get('DB_HOST', 'db')
db_port = os.environ.get('DB_PORT', '5432')

if not DEBUG and not IS_TESTING:
    missing_db_vars = []
    if not db_name:
        missing_db_vars.append('DB_NAME')
    if not db_user:
        missing_db_vars.append('DB_USER')
    if not db_password:
        missing_db_vars.append('DB_PASSWORD')
    if missing_db_vars:
        raise ImproperlyConfigured(
            f"Folgende Datenbank-Umgebungsvariablen fehlen für den Produktionsbetrieb: {', '.join(missing_db_vars)}"
        )

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': db_name or 'entailsng_db',
        'USER': db_user or 'entailsng',
        'PASSWORD': db_password or '',
        'HOST': db_host,
        'PORT': db_port,
        'CONN_MAX_AGE': int(os.environ.get('DB_CONN_MAX_AGE', '600')),
        # Persistente Verbindungen nach DB-Neustart/Restore vor Wiederverwendung prüfen.
        'CONN_HEALTH_CHECKS': env_bool('DB_CONN_HEALTH_CHECKS', default=True),
    }
}


# -----------------------------------------------------------------------------
# Cache Configuration (Redis für Multi-Worker Konsistenz)
# -----------------------------------------------------------------------------
REDIS_URL = os.environ.get('REDIS_URL')
CLI_COMMANDS_FALLBACK = {'test', 'makemigrations', 'showmigrations', 'migrate', 'check', 'collectstatic', 'help', 'diffsettings'}
is_cli_fallback = IS_TESTING or MANAGEMENT_COMMAND in CLI_COMMANDS_FALLBACK

if REDIS_URL and not IS_TESTING:
    from config.redis_connection import FailFastConnection
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': REDIS_URL,
            # Ohne Limits wartet jeder Cachezugriff bei einem Redis-Ausfall unbegrenzt und
            # blockiert alle Webworker (Go-Live-Test 12/2026).
            'OPTIONS': {
                'connection_class': FailFastConnection,
                'socket_connect_timeout': 1,
                'socket_timeout': 1,
            },
        }
    }
else:
    if not DEBUG and not is_cli_fallback:
        raise ImproperlyConfigured(
            "Umgebungsvariable REDIS_URL ist für den Produktionsbetrieb (DEBUG=False) zwingend erforderlich (Multi-Worker Cache Konsistenz)!"
        )
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'entailsng-local-cache',
        }
    }


# -----------------------------------------------------------------------------
# Password validation
# -----------------------------------------------------------------------------
# Djangos Standardliste plus LanSuite-Altformat (docs/lansuite-import.md). Der erste Eintrag
# bestimmt neue Hashes; alle anderen werden beim nächsten erfolgreichen Login ersetzt.
PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.PBKDF2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher',
    'django.contrib.auth.hashers.Argon2PasswordHasher',
    'django.contrib.auth.hashers.BCryptSHA256PasswordHasher',
    'django.contrib.auth.hashers.ScryptPasswordHasher',
    'users.hashers.LanSuitePBKDF2SHA1PasswordHasher',
]

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# -----------------------------------------------------------------------------
# Internationalization & Timezone
# -----------------------------------------------------------------------------
LANGUAGE_CODE = 'de'
TIME_ZONE = 'Europe/Vienna'
USE_I18N = True
USE_TZ = True


# -----------------------------------------------------------------------------
# Static files & Media Uploads
# -----------------------------------------------------------------------------
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']

if not DEBUG and not IS_TESTING:
    _staticfiles_storage_backend = "whitenoise.storage.CompressedManifestStaticFilesStorage"
else:
    _staticfiles_storage_backend = "whitenoise.storage.CompressedStaticFilesStorage"

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": _staticfiles_storage_backend,
    },
}


MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
# Tests laden Uploads in ein temporäres Verzeichnis statt nach media/ bzw. private_media/.
TEST_RUNNER = 'config.testing.IsolatedMediaTestRunner'
PRIVATE_MEDIA_ROOT = Path(os.environ.get('PRIVATE_MEDIA_ROOT', BASE_DIR / 'private_media'))
SERVE_MEDIA = env_bool('SERVE_MEDIA', default=DEBUG)

# Private backup storage: deliberately separate from both media areas.
BACKUP_ROOT = Path(os.environ.get('BACKUP_ROOT', BASE_DIR / 'backups_data'))
BACKUP_ENCRYPTION_KEY = os.environ.get('BACKUP_ENCRYPTION_KEY', '')
BACKUP_PG_BIN_DIR = os.environ.get('BACKUP_PG_BIN_DIR', '')
BACKUP_MAX_UPLOAD_BYTES = int(os.environ.get('BACKUP_MAX_UPLOAD_BYTES', 1024 ** 3))

# Request-Bodies (Security-Audit 2026-11): Multipart-Uploads über REQUEST_BODY_MAX_BYTES lehnt
# Django ab, bevor es sie zwischenspeichert; nur der Backup-Upload aktiver Superuser darf bis
# BACKUP_MAX_UPLOAD_BYTES groß sein. Der Standard entspricht client_max_body_size 25M in nginx.
# Externe Bild-URLs in News-Artikeln (Tracking-Risiko, Security-Audit 2026-11); Standard: nur lokale Bilder.
NEWS_ALLOW_EXTERNAL_IMAGES = env_bool('NEWS_ALLOW_EXTERNAL_IMAGES', default=False)
REQUEST_BODY_MAX_BYTES = int(os.environ.get('REQUEST_BODY_MAX_BYTES', 25 * 1024 ** 2))

# Registrierungen je Client-IP und Zeitfenster (Security-Audit 2026-11, Fund 7). Bei Vor-Ort-
# Registrierung hinter einer gemeinsamen NAT-Adresse anheben; 0 schaltet das Limit ab.
REGISTRATION_RATE_LIMIT_PER_IP = int(os.environ.get('REGISTRATION_RATE_LIMIT_PER_IP', 5))
REGISTRATION_RATE_LIMIT_WINDOW_SECONDS = int(os.environ.get('REGISTRATION_RATE_LIMIT_WINDOW_SECONDS', 600))
if REGISTRATION_RATE_LIMIT_PER_IP < 0 or REGISTRATION_RATE_LIMIT_WINDOW_SECONDS < 1:
    raise ImproperlyConfigured(
        'REGISTRATION_RATE_LIMIT_PER_IP muss >= 0 und REGISTRATION_RATE_LIMIT_WINDOW_SECONDS >= 1 sein.')
# Fehlgeschlagene Logins je Client-IP im Zeitfenster; danach sind alle Logins dieser IP gesperrt,
# auch mit richtigem Passwort. 0 = kein Limit. Die Kontosperre nach 5 Fehlversuchen gilt immer.
LOGIN_RATE_LIMIT_PER_IP = int(os.environ.get('LOGIN_RATE_LIMIT_PER_IP', 25))
LOGIN_RATE_LIMIT_WINDOW_SECONDS = int(os.environ.get('LOGIN_RATE_LIMIT_WINDOW_SECONDS', 300))
if LOGIN_RATE_LIMIT_PER_IP < 0 or LOGIN_RATE_LIMIT_WINDOW_SECONDS < 1:
    raise ImproperlyConfigured(
        'LOGIN_RATE_LIMIT_PER_IP muss >= 0 und LOGIN_RATE_LIMIT_WINDOW_SECONDS >= 1 sein.')
# Bewusst gesetzt (= Django-Standard): Formularfelder ohne Dateien bis 2,5 MiB im Speicher,
# Dateien ab 2,5 MiB als temporäre Datei.
DATA_UPLOAD_MAX_MEMORY_SIZE = 2_621_440
FILE_UPLOAD_MAX_MEMORY_SIZE = 2_621_440
FILE_UPLOAD_HANDLERS = [
    'backups.upload_limits.RequestBodyLimitHandler',
    'django.core.files.uploadhandler.MemoryFileUploadHandler',
    'django.core.files.uploadhandler.TemporaryFileUploadHandler',
]
BACKUP_MAX_UNPACKED_BYTES = int(os.environ.get('BACKUP_MAX_UNPACKED_BYTES', 10 * 1024 ** 3))
BACKUP_MAX_FILES = int(os.environ.get('BACKUP_MAX_FILES', 50000))
BACKUP_MAX_MANIFEST_BYTES = 16 * 1024 ** 2
BACKUP_MIN_FREE_BYTES = int(os.environ.get('BACKUP_MIN_FREE_BYTES', 256 * 1024 ** 2))
BACKUP_KEEP_COUNT = max(1, int(os.environ.get('BACKUP_KEEP_COUNT', 7)))
BACKUP_DRAIN_TIMEOUT = int(os.environ.get('BACKUP_DRAIN_TIMEOUT', 60))
BACKUP_OPERATION_TIMEOUT = int(os.environ.get('BACKUP_OPERATION_TIMEOUT', 1800))

AUTH_USER_MODEL = 'users.User'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/login/'
LOGIN_URL = '/login/'

AUTHENTICATION_BACKENDS = [
    'users.auth_backends.EmailOrUsernameBackend',
]


# -----------------------------------------------------------------------------
# E-Mail Konfiguration (Standard SMTP)
# -----------------------------------------------------------------------------
EMAIL_BACKEND = os.environ.get('EMAIL_BACKEND', 'emails.backends.ConfiguredSMTPBackend')
EMAIL_HOST = os.environ.get('EMAIL_HOST', '')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_TLS = env_bool('EMAIL_USE_TLS', default=True)
EMAIL_USE_SSL = env_bool('EMAIL_USE_SSL', default=False)
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', '')
SERVER_EMAIL = os.environ.get('SERVER_EMAIL', DEFAULT_FROM_EMAIL)
EMAIL_TIMEOUT = int(os.environ.get('EMAIL_TIMEOUT', '10'))
EMAIL_ASYNC_QUEUE = env_bool('EMAIL_ASYNC_QUEUE', default=True)
# Zusätzlicher Versand-Thread im Webprozess nach dem Einreihen (nur ohne Mail-Worker sinnvoll)
EMAIL_INLINE_TRIGGER = env_bool('EMAIL_INLINE_TRIGGER', default=False)
EMAIL_QUEUE_LEASE_TIMEOUT_SECONDS = int(os.environ.get('EMAIL_QUEUE_LEASE_TIMEOUT_SECONDS', '300'))
# Gültigkeit von Passwort-Reset-Links in Sekunden (Django-Standard wären 3 Tage).
PASSWORD_RESET_TIMEOUT = int(os.environ.get('PASSWORD_RESET_TIMEOUT', '3600'))
# Aufbewahrungsfrist des System-Fehlerprotokolls (enthält IP-Adressen), gemessen am letzten Auftreten
SYSTEM_ERROR_LOG_RETENTION_DAYS = int(os.environ.get('SYSTEM_ERROR_LOG_RETENTION_DAYS', '30'))


# -----------------------------------------------------------------------------
# Reverse Proxy & HTTPS Security Header
# -----------------------------------------------------------------------------
BEHIND_PROXY = env_bool('BEHIND_PROXY', default=True)
if BEHIND_PROXY:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
else:
    SECURE_PROXY_SSL_HEADER = None

USE_X_FORWARDED_FOR = env_bool('USE_X_FORWARDED_FOR', default=BEHIND_PROXY)
# Proxy-Header (X-Forwarded-*, X-Real-IP, CF-Connecting-IP) gelten nur von diesen Netzen
# (Security-Audit 2026-11, Härtung 1/22). Standard: Loopback und private Netze, also der
# mitgelieferte nginx im Compose-Netz oder ein lokaler Proxy. Öffentliche Gegenstellen,
# die Gunicorn direkt erreichen, können Client-IP und HTTPS-Status nicht mehr vortäuschen.
TRUSTED_PROXY_NETWORKS = [n.strip() for n in os.environ.get(
    'TRUSTED_PROXY_NETWORKS', '127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7',
).split(',') if n.strip()]
try:
    import ipaddress as _ipaddress
    TRUSTED_PROXY_NETWORKS = [_ipaddress.ip_network(n, strict=False) for n in TRUSTED_PROXY_NETWORKS]
except ValueError as exc:
    raise ImproperlyConfigured(f'TRUSTED_PROXY_NETWORKS enthält einen ungültigen Eintrag: {exc}') from exc
NUM_PROXIES = int(os.environ.get('NUM_PROXIES', '1'))

if not DEBUG:
    SECURE_SSL_REDIRECT = env_bool('SECURE_SSL_REDIRECT', default=True)
    SECURE_REDIRECT_EXEMPT = [
        r'^api/health/',
    ]
    SESSION_COOKIE_SECURE = env_bool('SESSION_COOKIE_SECURE', default=True)
    CSRF_COOKIE_SECURE = env_bool('CSRF_COOKIE_SECURE', default=True)
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = 'DENY'

    # HSTS (HTTP Strict Transport Security)
    SECURE_HSTS_SECONDS = int(os.environ.get('SECURE_HSTS_SECONDS', '31536000'))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool('SECURE_HSTS_INCLUDE_SUBDOMAINS', default=True)
    SECURE_HSTS_PRELOAD = env_bool('SECURE_HSTS_PRELOAD', default=True)


# -----------------------------------------------------------------------------
# Standardisiertes stdout Logging (für Docker Compose Logs)
# -----------------------------------------------------------------------------
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '[{asctime}] {levelname} [{name}:{lineno}] {message}',
            'style': '{',
        },
        'simple': {
            'format': '{levelname} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'stream': sys.stdout,
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': os.environ.get('DJANGO_LOG_LEVEL', 'INFO'),
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': os.environ.get('DJANGO_LOG_LEVEL', 'INFO'),
            'propagate': False,
        },
        'django.request': {
            'handlers': ['console'],
            'level': 'ERROR',
            'propagate': False,
        },
    },
}



# Absolute links in background notifications (no HTTP request available).
PUBLIC_BASE_URL = os.environ.get('PUBLIC_BASE_URL', 'http://localhost:8000').rstrip('/')

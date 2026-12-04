import os
import secrets
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(
    os.getenv("RECOVERAI_DATA_DIR", BASE_DIR / "var" / os.getenv("RECOVERAI_GATEWAY", "sandbox"))
)
DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)


# A stable, private local key keeps local sessions valid across restarts.
def local_secret():
    path = DATA_DIR / "session.key"
    try:
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
            stream.write(secrets.token_urlsafe(50))
    except FileExistsError:
        pass
    return path.read_text().strip()


SECRET_KEY = os.getenv("DJANGO_SECRET_KEY") or local_secret()
DEBUG = False
ALLOWED_HOSTS = os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]").split(",")
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "recovery",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "cases.sqlite3",
        "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 15},
    }
}
USE_TZ = True
TIME_ZONE = "UTC"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "/static/"
STATIC_ROOT = DATA_DIR / "static"
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"
DATA_UPLOAD_MAX_MEMORY_SIZE = 65536
SESSION_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SAMESITE = "Strict"

AGENT_MODE = os.getenv("RECOVERAI_AGENT", "local")
GATEWAY_MODE = os.getenv("RECOVERAI_GATEWAY", "sandbox")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
INTAKE_TOKEN = os.getenv("RECOVERAI_INTAKE_TOKEN", "")
REVIEW_TOKEN = os.getenv("RECOVERAI_REVIEW_TOKEN", "")
PAYMENT_SECRET = os.getenv("RECOVERAI_PAYMENT_SECRET", "")
APPROVAL_SECRET = os.getenv("RECOVERAI_APPROVAL_SECRET", "")
GATEWAY_URL = os.getenv("RECOVERAI_GATEWAY_URL", "")
GATEWAY_TOKEN = os.getenv("RECOVERAI_GATEWAY_TOKEN", "")
if AGENT_MODE not in {"local", "gemini"} or GATEWAY_MODE not in {"sandbox", "relay"}:
    raise ImproperlyConfigured("Choose a supported agent and gateway mode.")
if AGENT_MODE == "gemini" and not GEMINI_API_KEY:
    raise ImproperlyConfigured("Gemini mode requires GEMINI_API_KEY.")
if GATEWAY_MODE == "relay" and not (
    GATEWAY_URL.startswith("https://") and GATEWAY_TOKEN and PAYMENT_SECRET
):
    raise ImproperlyConfigured(
        "Relay mode requires an HTTPS gateway URL, token, and payment webhook secret."
    )
credentials = [
    v for v in (INTAKE_TOKEN, REVIEW_TOKEN, PAYMENT_SECRET, APPROVAL_SECRET, GATEWAY_TOKEN) if v
]
if len(set(credentials)) != len(credentials) or any(len(v) < 32 for v in credentials):
    raise ImproperlyConfigured("Use independent integration secrets of at least 32 characters.")
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = os.getenv("RECOVERAI_HTTPS", "0") == "1"

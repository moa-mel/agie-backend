import os
from pathlib import Path
import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env")

SECRET_KEY=os.environ.get('SECRET_KEY','local-development-only')
DEBUG=True
ALLOWED_HOSTS=['localhost','127.0.0.1','backend']
ROOT_URLCONF='urls'

INSTALLED_APPS=[
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'rest_framework',
    'corsheaders',
    'ledger'
    ]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "corsheaders.middleware.CorsMiddleware"
]

CORS_ALLOWED_ORIGINS = [
        "http://localhost:3000", #local Frontend
        "http://localhost:8000", #local backend

    ] + [f"http://127.0.0.1:{port}" for port in range(5173, 5180)]

CSRF_TRUSTED_ORIGINS = [
    f"https://{host}"
    for host in ALLOWED_HOSTS
    if host not in ("localhost", "127.0.0.1")
]

DATABASES = {
    'default': dj_database_url.config(
        default=os.environ['DATABASE_URL'],
        conn_max_age=600
    )
}
DEFAULT_AUTO_FIELD='django.db.models.BigAutoField'
USE_TZ=True
REST_FRAMEWORK={'UNAUTHENTICATED_USER':None}


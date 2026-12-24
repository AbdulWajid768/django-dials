import os

SECRET_KEY = 'tests-not-secret'
DEBUG = True
USE_TZ = True
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django_dials',
    'tests.testapp',
]
MIDDLEWARE = [
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
]
ROOT_URLCONF = 'tests.urls'
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
# Optional real services. Host, port, user and password come from libpq's own PG* variables.
if os.environ.get('TEST_POSTGRES_DB'):
    DATABASES = {'default': {'ENGINE': 'django.db.backends.postgresql', 'NAME': os.environ['TEST_POSTGRES_DB']}}
if os.environ.get('TEST_REDIS_URL'):  # the tests flush this Redis database
    CACHES = {
        'default': {'BACKEND': 'django.core.cache.backends.redis.RedisCache', 'LOCATION': os.environ['TEST_REDIS_URL']}
    }
TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ]
        },
    }
]
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
DIALS_ENCRYPTION_KEYS = ['i6QVJfjD6iZ3Wq7WQ7v6Q5Hc0n5d1bqYb9JvV1J7r0Y=']
DIALS_LOCAL_CACHE_TTL = 0

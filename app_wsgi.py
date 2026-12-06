"""WSGI entry for cPanel "Setup Python App" hosting (Passenger), e.g. ahost.uz.

Set the app's startup file to app_wsgi.py (or keep passenger_wsgi.py, which
imports this). Render doesn't use this file; it runs gunicorn instead.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ieltssite.settings")

from django.core.wsgi import get_wsgi_application  # noqa: E402

_django_app = get_wsgi_application()


def application(environ, start_response):
    # Apache passes HTTPS as an environment flag, not the X-Forwarded-Proto
    # header that settings.py checks. Copy it over so Django knows the
    # visitor is on https and doesn't loop on the redirect.
    if "HTTP_X_FORWARDED_PROTO" not in environ:
        https = environ.get("HTTPS", "").lower() in ("on", "1") or environ.get("wsgi.url_scheme") == "https"
        environ["HTTP_X_FORWARDED_PROTO"] = "https" if https else "http"
    return _django_app(environ, start_response)

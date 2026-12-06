# cPanel may replace this file with its own loader; the real code is in app_wsgi.py.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from app_wsgi import application  # noqa: E402,F401

"""Authentication modelled on Sonarr/Radarr: Forms, Basic or External; required, or off for local addresses.

Plus an API key (X-Api-Key header or ?apikey=) and double-submit CSRF protection for the browser.
"""
import base64
import collections
import hashlib
import hmac
import ipaddress
import secrets
import time

from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import db, settings

SESSION_COOKIE = "dubbarr_session"
CSRF_COOKIE = "dubbarr_csrf"
SESSION_AGE = 30 * 86400

_failures = collections.defaultdict(collections.deque)


# ---------------------------------------------------------------- passwords

def hash_password(pw):
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()


def verify_password(pw, stored):
    try:
        _, salt_b64, dk_b64 = stored.split("$")
        salt, dk = base64.b64decode(salt_b64), base64.b64decode(dk_b64)
    except (ValueError, AttributeError):
        return False
    test = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return hmac.compare_digest(test, dk)


def has_user():
    return db.q1("SELECT 1 FROM users") is not None


def create_user(username, pw):
    db.x("DELETE FROM users")
    db.x("INSERT INTO users (username, pw_hash) VALUES (?, ?)", (username, hash_password(pw)))


def check_credentials(username, pw):
    u = db.q1("SELECT * FROM users WHERE username=?", (username,))
    if not u:
        hash_password(pw)  # same timing whether or not the user exists
        return False
    return verify_password(pw, u["pw_hash"])


# ---------------------------------------------------------------- rate limit

def rate_limited(ip):
    dq = _failures[ip]
    while dq and dq[0] < time.time() - 300:
        dq.popleft()
    return len(dq) >= 5


def record_failure(ip):
    _failures[ip].append(time.time())


# ---------------------------------------------------------------- sessions

def _serializer():
    return URLSafeTimedSerializer(settings.get("secret_key"), salt="dubbarr-session")


def make_session(username):
    return _serializer().dumps({"u": username})


def read_session(token):
    if not token:
        return None
    try:
        data = _serializer().loads(token, max_age=SESSION_AGE)
    except BadSignature:
        return None
    u = data.get("u")
    return u if u and db.q1("SELECT 1 FROM users WHERE username=?", (u,)) else None


# ---------------------------------------------------------------- request checks

def is_local(ip):
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private or a.is_loopback or a.is_link_local


def api_key_ok(request):
    key = request.headers.get("x-api-key") or request.query_params.get("apikey")
    return bool(key) and hmac.compare_digest(key, settings.get("api_key") or "")


def basic_user(request):
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("basic "):
        return None
    try:
        user, _, pw = base64.b64decode(h[6:]).decode().partition(":")
    except (ValueError, UnicodeDecodeError):
        return None
    ip = request.client.host if request.client else ""
    if rate_limited(ip):
        return None
    if check_credentials(user, pw):
        return user
    record_failure(ip)
    return None


def browser_user(request):
    """Who is this browser request from? Returns a name, '' for allowed-without-login, or None."""
    method = settings.get("auth_method")
    ip = request.client.host if request.client else ""
    if method == "external":
        return "external"
    if settings.get("auth_required") == "disabled_for_local" and is_local(ip):
        return "local"
    if method == "basic":
        return basic_user(request)
    return read_session(request.cookies.get(SESSION_COOKIE))


def csrf_ok(request, token_from_body=None):
    cookie = request.cookies.get(CSRF_COOKIE)
    sent = request.headers.get("x-csrf-token") or token_from_body
    return bool(cookie and sent) and hmac.compare_digest(cookie, sent)


def new_csrf():
    return secrets.token_urlsafe(32)

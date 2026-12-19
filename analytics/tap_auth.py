"""TapTap mainland H5 login. No user profiles, platform keys or tokens on disk."""
import hashlib
import hmac
import http.client
import json
import os
import secrets
import threading
import time
from urllib.parse import urlencode


class AuthError(Exception):
    def __init__(self, status, reason):
        self.status, self.reason = status, reason
        super().__init__(reason)


def gateway(path, params, *, post=False):
    # No redirects. Never include a URL, credential or upstream response in an error.
    conn = http.client.HTTPSConnection("cloud-miniapp.tapapis.cn", timeout=5)
    try:
        if post:
            conn.request("POST", path, json.dumps(params).encode(), {"Content-Type": "application/json"})
        else:
            conn.request("GET", path + "?" + urlencode(params))
        response = conn.getresponse()
        raw = response.read(16385)
        if response.status != 200 or len(raw) > 16384:
            raise AuthError(502, "tap_unavailable")
        result = json.loads(raw)
        if not isinstance(result, dict) or type(result.get("errcode")) is not int:
            raise AuthError(502, "tap_invalid_response")
        return result
    except (ValueError, OSError, http.client.HTTPException, RecursionError):
        raise AuthError(502, "tap_unavailable") from None
    finally:
        conn.close()


class TapAuth:
    TTL = 3600

    def __init__(self):
        self.appid = os.getenv("TAP_MINI_APP_ID", "").strip()
        self.secret = os.getenv("TAP_MINI_APP_SECRET", "").strip()
        self.origins = {x.strip() for x in os.getenv("TAP_H5_ORIGINS", "").split(",")
                        if x.strip().startswith("https://") and "*" not in x}
        self.lock = threading.Lock()
        self.token_lock = threading.Lock()
        self.access = ""
        self.refresh_at = 0
        self.sessions = {}
        self.capacity = threading.BoundedSemaphore(12)

    def _access_token(self, stale=None):
        with self.token_lock:
            if self.access and self.access != stale and self.refresh_at > time.monotonic():
                return self.access
            data = gateway("/auth/v1/stable-token", {
                "appid": self.appid, "secret": self.secret,
                "grant_type": "client_credential", "force_refresh": False
            }, post=True)
            token, ttl = data.get("access_token"), data.get("expires_in")
            if data["errcode"] or not isinstance(token, str) or not token or type(ttl) is not int or ttl <= 0:
                raise AuthError(502, "tap_token_failed")
            self.access = token
            self.refresh_at = time.monotonic() + max(0, min(ttl, 7200) - 300)
            return token

    def login(self, code):
        if not self.appid or not self.secret:
            raise AuthError(503, "tap_not_configured")
        if not isinstance(code, str) or not code.isascii() or not code.isprintable() or not 1 <= len(code.strip()) <= 1024:
            raise AuthError(400, "invalid_code")
        data = gateway("/auth/v1/jscode2session", {
            "appid": self.appid, "secret": self.secret, "js_code": code,
            "grant_type": "authorization_code"
        })
        if data["errcode"] in (1040029, 40029):
            raise AuthError(401, "invalid_code")
        openid, key = data.get("openid"), data.get("session_key")
        if data["errcode"] or not all(isinstance(v, str) and v for v in (openid, key)):
            raise AuthError(502, "tap_exchange_failed")
        # The client needs a stable local save slot, never the raw OpenID.
        slot = hashlib.sha256(("qiuzhao/save/v1:" + self.appid + ":" + openid).encode()).hexdigest()
        token = secrets.token_urlsafe(32)
        with self.lock:
            now = time.monotonic()
            self.sessions = {t: s for t, s in self.sessions.items()
                             if s[0] > now and s[1] != openid}
            if len(self.sessions) >= 10000:
                raise AuthError(503, "busy")
            self.sessions[token] = (now + self.TTL, openid, key)
        return {"token": token, "slot": slot, "expiresIn": self.TTL}

    def check(self, token):
        with self.lock:
            session = self.sessions.get(token)
            if not session or session[0] <= time.monotonic():
                self.sessions.pop(token, None)
                raise AuthError(401, "login_required")
        _, openid, key = session
        # GET checksession has an empty request body.
        signature = hmac.new(key.encode(), b"", hashlib.sha256).hexdigest()
        access = self._access_token()
        for attempt in range(2):
            data = gateway("/auth/v1/checksession", {
                "openid": openid, "access_token": access,
                "signature": signature, "sig_method": "hmac_sha256"
            })
            if data["errcode"] != 1040001 or attempt:
                break
            access = self._access_token(stale=access)
        with self.lock:
            if data["errcode"] in (1087009, 87009) or self.sessions.get(token) != session or session[0] <= time.monotonic():
                self.sessions.pop(token, None)
                raise AuthError(401, "login_required")
        if data["errcode"]:
            raise AuthError(502, "tap_check_failed")
        return {"valid": True}

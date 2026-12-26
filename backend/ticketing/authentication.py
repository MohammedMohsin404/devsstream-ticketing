"""Signed bearer token authentication (secondary to HttpOnly session cookie).

Used cleanly by CLI scripts, automated API tests, and optional WS query auth
without exposing persistent tokens in browser localStorage.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core import signing
from rest_framework import authentication, exceptions

TOKEN_SALT = "devsstream.ticketing.auth.v1"
TOKEN_MAX_AGE_SECONDS = 60 * 60 * 24 * 7  # 7 days
WS_TOKEN_SALT = "devsstream.ticketing.ws.v1"
WS_TOKEN_MAX_AGE_SECONDS = 60 * 15  # 15 minutes


def issue_auth_token(user_id: int) -> str:
    return signing.dumps({"uid": user_id}, salt=TOKEN_SALT)


def verify_auth_token(token: str):
    User = get_user_model()
    try:
        payload = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE_SECONDS)
        uid = int(payload["uid"])
    except Exception:
        return None
    return User.objects.filter(pk=uid, is_active=True).first()


def issue_ws_token(user_id: int) -> str:
    return signing.dumps({"uid": user_id}, salt=WS_TOKEN_SALT)


def verify_ws_token(token: str):
    User = get_user_model()
    try:
        payload = signing.loads(token, salt=WS_TOKEN_SALT, max_age=WS_TOKEN_MAX_AGE_SECONDS)
        uid = int(payload["uid"])
    except Exception:
        return None
    return User.objects.filter(pk=uid, is_active=True).first()


class SignedBearerAuthentication(authentication.BaseAuthentication):
    keyword = "Bearer"

    def authenticate(self, request):
        header = request.META.get("HTTP_AUTHORIZATION", "")
        if not header.startswith(f"{self.keyword} "):
            return None
        token = header[len(self.keyword) + 1 :].strip()
        if not token:
            return None
        user = verify_auth_token(token)
        if user is None:
            raise exceptions.AuthenticationFailed("Invalid or expired bearer token.")
        return (user, token)

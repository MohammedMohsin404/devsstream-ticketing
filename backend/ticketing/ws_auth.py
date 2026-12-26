"""WebSocket authentication middleware supporting session cookies and short-lived WS tokens."""

from __future__ import annotations

from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from django.contrib.auth.models import AnonymousUser

from ticketing.authentication import verify_auth_token, verify_ws_token


@database_sync_to_async
def _get_user_from_token(token: str):
    user = verify_ws_token(token)
    if user is not None:
        return user
    return verify_auth_token(token)


class TokenOrSessionAuthMiddleware:
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        user = scope.get("user")
        if user is None or not getattr(user, "is_authenticated", False):
            qs = parse_qs(scope.get("query_string", b"").decode("utf-8"))
            token_list = qs.get("token")
            if token_list:
                found = await _get_user_from_token(token_list[0])
                scope["user"] = found if found is not None else AnonymousUser()
        return await self.inner(scope, receive, send)

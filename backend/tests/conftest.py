"""Shared pytest fixtures using real PostgreSQL (no SQLite)."""

from __future__ import annotations

from datetime import datetime

import pytest
from rest_framework.test import APIClient

from common.clock import DHAKA_TZ, override_now
from ticketing.authentication import issue_auth_token
from ticketing.management.commands.seed_initial import seed_dhaka_winter_concert
from ticketing.models import Event, User
from ticketing.services.rate_limit import reset_local_rate_limits


@pytest.fixture(autouse=True)
def _clean_rate_limits():
    reset_local_rate_limits()
    yield
    reset_local_rate_limits()


@pytest.fixture
def organizer(db) -> User:
    return User.objects.create_user(
        email="org@test.local",
        password="Password123!",
        role=User.Role.ORGANIZER,
        full_name="Test Organizer",
    )


@pytest.fixture
def other_organizer(db) -> User:
    return User.objects.create_user(
        email="org2@test.local",
        password="Password123!",
        role=User.Role.ORGANIZER,
        full_name="Other Organizer",
    )


@pytest.fixture
def customer(db) -> User:
    return User.objects.create_user(
        email="cust1@test.local",
        password="Password123!",
        role=User.Role.CUSTOMER,
        full_name="Customer One",
    )


@pytest.fixture
def customer2(db) -> User:
    return User.objects.create_user(
        email="cust2@test.local",
        password="Password123!",
        role=User.Role.CUSTOMER,
        full_name="Customer Two",
    )


@pytest.fixture
def concert_event(db, organizer: User) -> Event:
    return seed_dhaka_winter_concert(organizer)


@pytest.fixture
def api_client() -> APIClient:
    return APIClient()


def auth_client(user: User) -> APIClient:
    client = APIClient()
    token = issue_auth_token(user.id)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


@pytest.fixture
def dhaka_dt():
    def _make(y, m, d, hh=0, mm=0, ss=0) -> datetime:
        return datetime(y, m, d, hh, mm, ss, tzinfo=DHAKA_TZ)

    return _make


@pytest.fixture
def frozen_clock():
    return override_now

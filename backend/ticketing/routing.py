from django.urls import re_path

from . import consumers

websocket_urlpatterns = [
    re_path(r"^ws/events/(?P<event_id>\d+)/seats/$", consumers.SeatMapConsumer.as_asgi()),
    re_path(r"^ws/organizer/events/(?P<event_id>\d+)/$", consumers.OrganizerEventConsumer.as_asgi()),
]

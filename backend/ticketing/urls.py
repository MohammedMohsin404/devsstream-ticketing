from django.urls import path

from . import views

urlpatterns = [
    path("health/", views.health_view, name="health"),
    # Auth
    path("auth/csrf/", views.auth_csrf_view, name="auth-csrf"),
    path("auth/register/", views.auth_register_view, name="auth-register"),
    path("auth/login/", views.auth_login_view, name="auth-login"),
    path("auth/logout/", views.auth_logout_view, name="auth-logout"),
    path("auth/me/", views.auth_me_view, name="auth-me"),
    # Events & seat maps
    path("events/", views.events_list_view, name="events-list"),
    path("events/<int:event_id>/seats/", views.event_detail_seats_view, name="event-seats"),
    path("events/<int:event_id>/price-preview/", views.price_preview_view, name="price-preview"),
    # Holds
    path("events/<int:event_id>/holds/", views.create_hold_view, name="create-hold"),
    path("holds/<str:hold_id>/", views.hold_detail_view, name="hold-detail"),
    path("holds/<str:hold_id>/coupon/", views.hold_coupon_view, name="hold-coupon"),
    # Bookings & Fake Payment Gateway
    path("bookings/", views.bookings_collection_view, name="bookings"),
    path("bookings/<str:booking_id>/", views.booking_detail_view, name="booking-detail"),
    path("bookings/<str:booking_id>/cancel-preview/", views.booking_cancel_preview_view, name="booking-cancel-preview"),
    path("bookings/<str:booking_id>/cancel/", views.booking_cancel_view, name="booking-cancel"),
    path("bookings/<str:booking_id>/pay/", views.fake_gateway_pay_view, name="fake-gateway-pay"),
    # Organizer Reports (RBAC enforced server-side)
    path("organizer/events/", views.organizer_events_view, name="organizer-events"),
    path("organizer/events/<int:event_id>/reports/daily/", views.organizer_daily_report_view, name="org-daily"),
    path("organizer/events/<int:event_id>/reports/sections/", views.organizer_sections_report_view, name="org-sections"),
    path("organizer/events/<int:event_id>/reports/bookings/", views.organizer_bookings_report_view, name="org-bookings"),
    path("organizer/events/<int:event_id>/alerts/", views.organizer_alerts_view, name="org-alerts"),
]

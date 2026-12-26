from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("ticketing.urls")),
    # Top-level webhook endpoint per Appendix C spec: POST /webhooks/payment
    path("webhooks/payment", include("ticketing.webhook_urls")),
]

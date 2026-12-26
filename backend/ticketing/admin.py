from django.contrib import admin

from .models import (
    Booking,
    BookingSeat,
    Coupon,
    Event,
    Hold,
    HoldSeat,
    Payment,
    Promotion,
    RefundTier,
    Row,
    Seat,
    Section,
    Ticket,
    TicketJob,
    User,
    WebhookEvent,
)

admin.site.register(User)
admin.site.register(Event)
admin.site.register(Section)
admin.site.register(Row)
admin.site.register(Seat)
admin.site.register(Promotion)
admin.site.register(Coupon)
admin.site.register(RefundTier)
admin.site.register(Hold)
admin.site.register(HoldSeat)
admin.site.register(Booking)
admin.site.register(BookingSeat)
admin.site.register(Ticket)
admin.site.register(Payment)
admin.site.register(WebhookEvent)
admin.site.register(TicketJob)

from rest_framework.permissions import BasePermission


class IsCustomerRole(BasePermission):
    message = "Customer account required."

    def has_permission(self, request, view) -> bool:
        return bool(request.user and request.user.is_authenticated and request.user.role == "customer")


class IsOrganizerRole(BasePermission):
    message = "Organizer account required."

    def has_permission(self, request, view) -> bool:
        return bool(request.user and request.user.is_authenticated and request.user.role == "organizer")

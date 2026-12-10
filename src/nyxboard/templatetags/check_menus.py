"""The "add check" menu, fed from the check types the model accepts."""

from typing import Any
from urllib.parse import urlencode

from django import template
from django.urls import reverse

from nyxboard.models import HealthCheck
from nyxmon.domain import CheckType

register = template.Library()

#: Menu icon per check type; every entry of ``HealthCheck.CHECK_TYPE_CHOICES``
#: needs one (``tests/dashboard/test_check_type_menus.py`` enforces it).
CHECK_TYPE_ICONS: dict[str, str] = {
    CheckType.HTTP: "🌐",
    CheckType.JSON_HTTP: "📋",
    CheckType.TCP: "🔌",
    CheckType.PING: "📡",
    CheckType.DNS: "🔍",
    CheckType.SMTP: "📧",
    CheckType.IMAP: "📬",
    CheckType.JSON_METRICS: "📈",
}


def check_type_menu_items(service_id: int | None = None) -> list[dict[str, str]]:
    """Return one create link per check type, scoped to a service if given."""
    if service_id is None:
        base_url = reverse("nyxboard:healthcheck_create")
    else:
        base_url = reverse(
            "nyxboard:healthcheck_create_for_service",
            kwargs={"service_id": service_id},
        )
    return [
        {
            "type": str(value),
            "label": f"{label} Check",
            "icon": CHECK_TYPE_ICONS.get(str(value), ""),
            "url": f"{base_url}?{urlencode({'type': value})}",
        }
        for value, label in HealthCheck.CHECK_TYPE_CHOICES
    ]


@register.inclusion_tag("nyxboard/partials/check-type-menu.html")
def check_type_menu(service_id: int | None = None) -> dict[str, Any]:
    """Render the dropdown menu of create links for every check type."""
    return {"items": check_type_menu_items(service_id)}

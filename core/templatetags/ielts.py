from django import template
from django.utils.safestring import mark_safe

from core.views import band_style

register = template.Library()


@register.filter
def band(value):
    """Show a band as 6.5, or a dash when there is none."""
    if value is None or value == "":
        return "–"
    try:
        return f"{float(value):.1f}"
    except (TypeError, ValueError):
        return "–"


@register.filter
def signed(value):
    if value is None:
        return "–"
    v = float(value)
    return f"+{v:.1f}" if v > 0 else f"{v:.1f}"


@register.filter
def shade(value):
    return mark_safe(band_style(value))


@register.filter
def som(value):
    """Money in so'm with spaces between thousands: 300000 -> 300 000."""
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "–"


@register.filter
def get(d, key):
    return d.get(key) if hasattr(d, "get") else None


@register.filter
def without(title, part):
    """A title under its own heading: "Easy: Exercise 1" under "Easy" is just "Exercise 1"."""
    return title[len(part) + 1:].strip() or title if title.lower().startswith(f"{part.lower()}:") else title

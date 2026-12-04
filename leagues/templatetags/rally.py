from django import template

register = template.Library()


@register.filter
def side(game, which):
    """{{ game|side:"A" }} -> team name, or the two player names in scramble."""
    return game.side_label(which)


@register.filter
def names(game, which):
    return game.side_names(which)


@register.filter
def display_name(user):
    """Organizer's full name, falling back to the username for older accounts."""
    return user.get_full_name() or user.username


@register.filter
def get(mapping, key):
    return mapping.get(key) if mapping else None


@register.simple_tag
def level_dots(level):
    from django.utils.html import format_html
    return format_html('<span class="lvl lvl-{}" title="{}"><i></i><i></i><i></i></span>', level, level.title())


@register.filter
def is_organizer(user):
    from leagues.models import is_organizer as check
    return check(user)


@register.filter
def is_player(user):
    from leagues.models import is_player as check
    return check(user)


@register.simple_tag
def line_chart(points, key, label, suffix="", ymax=None):
    """Single-series line chart as inline SVG (no JavaScript needed).

    points: list of dicts with "date" and `key`. Each point has a hover tooltip (<title>) on a
    hit target larger than the marker. Gridlines and axes are recessive; the line is 2px.
    """
    import math

    from django.utils.html import escape
    from django.utils.safestring import mark_safe

    if not points:
        return ""
    values = [p[key] for p in points]
    if ymax is None:
        ymax = max(5, math.ceil(max(values) / 5) * 5)
    w, h, left, right, top, bottom = 640, 210, 44, 18, 14, 34
    pw, ph = w - left - right, h - top - bottom

    def x(i):
        return left + (pw / 2 if len(points) == 1 else pw * i / (len(points) - 1))

    def y(v):
        return top + ph - (v / ymax) * ph

    parts = [f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(label)}">']
    for frac in (0, .25, .5, .75, 1):
        gy = y(ymax * frac)
        parts.append(f'<line class="chart-grid" x1="{left}" x2="{w - right}" y1="{gy:.1f}" y2="{gy:.1f}"/>')
        parts.append(f'<text class="chart-tick" x="{left - 8}" y="{gy + 4:.1f}" text-anchor="end">'
                     f'{round(ymax * frac)}{escape(suffix)}</text>')
    step = max(1, math.ceil(len(points) / 6))  # at most ~6 date labels
    for i, p in enumerate(points):
        if i % step == 0 or i == len(points) - 1:
            parts.append(f'<text class="chart-tick" x="{x(i):.1f}" y="{h - 10}" text-anchor="middle">'
                         f'{p["date"].strftime("%b")} {p["date"].day}</text>')
    if len(points) > 1:
        path = " ".join(f'{"M" if i == 0 else "L"}{x(i):.1f},{y(v):.1f}' for i, v in enumerate(values))
        parts.append(f'<path class="chart-line" d="{path}"/>')
    for i, p in enumerate(points):
        tip = (f'{p["date"].strftime("%a %b")} {p["date"].day}: {p[key]}{suffix} '
               f'({p["wins"]} of {p["played"]} won that day)')
        parts.append(f'<g class="chart-pt"><title>{escape(tip)}</title>'
                     f'<circle class="chart-hit" cx="{x(i):.1f}" cy="{y(p[key]):.1f}" r="14"/>'
                     f'<circle class="chart-dot" cx="{x(i):.1f}" cy="{y(p[key]):.1f}" r="4.5"/></g>')
    parts.append("</svg>")
    return mark_safe("".join(parts))


@register.filter
def initials(value):
    """'Pat Player' -> 'PP'; a user gives their full name or username; 'Chris & Pat' -> 'CP'."""
    if hasattr(value, "get_full_name"):
        value = value.get_full_name() or value.username
    words = [w for w in str(value).replace("&", " ").split() if w[:1].isalnum()]
    return "".join(w[0] for w in words[:2]).upper() or "?"

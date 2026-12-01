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

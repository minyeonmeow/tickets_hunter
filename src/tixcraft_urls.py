"""URL validation for returning a selected TixCraft tab to its activity."""

import re
from urllib.parse import urlsplit


_ACTIVITY_PATH = re.compile(r"/activity/(?:detail|game)/([A-Za-z0-9_-]+)/?")
_TICKET_PATH = re.compile(r"/ticket/(?:area|ticket|verify)/([A-Za-z0-9_-]+)(?:/[^/]+)+/?")


def _tixcraft_url(url):
    if not isinstance(url, str):
        return None
    try:
        page = urlsplit(url)
        if (
            page.scheme == "https"
            and page.hostname in ("tixcraft.com", "www.tixcraft.com")
            and page.port in (None, 443)
            and page.username is None
            and page.password is None
        ):
            return page
    except ValueError:
        pass
    return None


def get_tixcraft_restart_activity_url(url):
    """Return the canonical detail page for a configured activity URL."""
    page = _tixcraft_url(url)
    activity = _ACTIVITY_PATH.fullmatch(page.path) if page else None
    if activity:
        return f"https://{page.hostname}/activity/detail/{activity[1]}"
    return None


def is_tixcraft_restart_source_url(url, activity_url):
    """Require the attached tab to be on a known pre-order route for this activity."""
    page = _tixcraft_url(url)
    target = get_tixcraft_restart_activity_url(activity_url)
    if not page or not target:
        return False
    activity = _ACTIVITY_PATH.fullmatch(page.path) or _TICKET_PATH.fullmatch(page.path)
    return activity is not None and activity[1] == target.rsplit("/", 1)[1]

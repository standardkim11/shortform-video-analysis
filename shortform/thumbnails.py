from urllib.parse import urlsplit, urlunsplit


def safe_thumbnail_url(value: str | None) -> str:
    """Only public YouTube image hosts; never fetch thumbnails on the Python server."""
    if not isinstance(value, str) or not value:
        return ''
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ''
        if (parsed.scheme not in ('http', 'https') or parsed.username or parsed.password
                or parsed.port not in (None, 443)
                or not (host.endswith('.ytimg.com') or host == 'img.youtube.com')):
            return ''
        return urlunsplit(('https', parsed.netloc, parsed.path, parsed.query, ''))
    except ValueError:
        return ''


def select_thumbnail(thumbnails: dict | None) -> str:
    if not isinstance(thumbnails, dict):
        return ''
    for size in ('maxres', 'standard', 'high', 'medium', 'default'):
        item = thumbnails.get(size)
        if isinstance(item, dict):
            url = safe_thumbnail_url(item.get('url'))
            if url:
                return url
    return ''

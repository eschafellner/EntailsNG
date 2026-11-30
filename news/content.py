"""Article HTML allowlist, including safe embedded images and table cells."""
import html
from urllib.parse import urlsplit

from configuration.sanitizer import SafeHTMLSanitizer


def is_allowed_news_image(source):
    """Nur Bilder dieses Servers (/media/, /static/), sonst Tracking-Pixel möglich.

    Externe Bilder lassen sich mit NEWS_ALLOW_EXTERNAL_IMAGES=True wieder erlauben
    (Security-Audit 2026-11, Härtung 43).
    """
    from django.conf import settings
    if getattr(settings, 'NEWS_ALLOW_EXTERNAL_IMAGES', False):
        return True
    try:
        parts = urlsplit(source)
    except ValueError:
        return False
    path = parts.path
    if parts.scheme or parts.netloc:
        own = urlsplit(settings.PUBLIC_BASE_URL)
        if (parts.scheme, parts.netloc) != (own.scheme, own.netloc):
            return False
    if '..' in path or '\\' in path:
        return False
    return path.startswith((settings.MEDIA_URL, settings.STATIC_URL))


class NewsSanitizer(SafeHTMLSanitizer):
    ALLOWED_ATTRS = SafeHTMLSanitizer.ALLOWED_ATTRS | {'colspan', 'rowspan'}

    def handle_starttag(self, tag, attrs):
        if tag.lower() != 'img':
            return super().handle_starttag(tag, attrs)
        if self.drop_depth:
            return
        attributes = dict(attrs)
        source = attributes.get('src') or ''
        if not source or not self._is_safe_url(source):
            return
        try:
            if urlsplit(source).scheme.lower() not in ('', 'http', 'https'):
                return
        except ValueError:
            return
        if not is_allowed_news_image(source):
            return
        safe = {'src': source, 'alt': attributes.get('alt') or ''}
        for dimension in ('width', 'height'):
            value = attributes.get(dimension) or ''
            if value.isascii() and value.isdecimal() and len(value) <= 4 and 0 < int(value) <= 4096:
                safe[dimension] = value
        self.result.append('<img' + ''.join(f' {key}="{html.escape(value, quote=True)}"' for key, value in safe.items()) + '>')


def sanitize_news_html(content):
    sanitizer = NewsSanitizer()
    sanitizer.feed(content or '')
    sanitizer.close()
    return sanitizer.get_clean_html()

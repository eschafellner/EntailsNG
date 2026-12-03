"""Proxy-Header nur von vertrauenswürdigen Gegenstellen (Security-Audit 2026-11, Härtung 1/22).

Gunicorn 23 kennt für forwarded_allow_ips keine Netze, und Django liest X-Forwarded-Proto
(SECURE_PROXY_SSL_HEADER) sowie X-Real-IP/X-Forwarded-For (get_client_ip) direkt aus META.
Erreicht eine Gegenstelle außerhalb von TRUSTED_PROXY_NETWORKS die Anwendung direkt, entfernt
diese Middleware deren Proxy-Header und setzt das Schema auf http zurück.
"""
import ipaddress

from django.conf import settings

PROXY_HEADERS = (
    'HTTP_X_FORWARDED_PROTO', 'HTTP_X_FORWARDED_FOR', 'HTTP_X_FORWARDED_HOST', 'HTTP_X_FORWARDED_PORT',
    'HTTP_X_REAL_IP', 'HTTP_CF_CONNECTING_IP', 'HTTP_FORWARDED',
)


def is_trusted_proxy(remote_addr):
    try:
        address = ipaddress.ip_address((remote_addr or '').strip())
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    return any(address in network for network in settings.TRUSTED_PROXY_NETWORKS)


class TrustedProxyHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if getattr(settings, 'BEHIND_PROXY', False) and not is_trusted_proxy(request.META.get('REMOTE_ADDR')):
            for header in PROXY_HEADERS:
                request.META.pop(header, None)
            # Gunicorn kann das Schema bereits aus X-Forwarded-Proto übernommen haben.
            request.META['wsgi.url_scheme'] = 'http'
        return self.get_response(request)

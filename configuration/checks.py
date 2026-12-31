from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks import Tags, Warning, register
from django.http.request import validate_host


@register(Tags.security, deploy=True)
def public_base_url_check(app_configs, **kwargs):
    """Links in E-Mails entstehen ohne Request; ein falscher Wert fällt sonst erst Gästen auf."""
    try:
        url = urlsplit(settings.PUBLIC_BASE_URL)
        valid = url.scheme == 'https' and bool(url.hostname) and validate_host(url.hostname, settings.ALLOWED_HOSTS)
    except ValueError:
        valid = False
    if valid:
        return []
    return [Warning(
        f'PUBLIC_BASE_URL ({settings.PUBLIC_BASE_URL}) ist keine https-Adresse mit einem Host aus ALLOWED_HOSTS.',
        hint='In der .env die öffentliche Adresse eintragen, z. B. https://lan.meinedomain.de. '
             'Sonst führen Links in E-Mails (Passwort-Reset, Anmeldung, Clan-Plätze) ins Leere.',
        id='configuration.W001',
    )]

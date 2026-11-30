"""Audit 2026-11, Härtung 42, 43, 46 und 48."""
from django.test import RequestFactory, SimpleTestCase, override_settings

from configuration.sanitizer import SafeHTMLSanitizer
from info.views import own_https_origins
from knowledge.content import sanitize_content
from news.content import sanitize_news_html


def clean(html):
    sanitizer = SafeHTMLSanitizer()
    sanitizer.feed(html)
    sanitizer.close()
    return sanitizer.get_clean_html()


class ContentHardeningTests(SimpleTestCase):
    def test_rel_and_target_cannot_keep_window_opener(self):
        self.assertEqual(clean('<a href="https://x.example" rel="opener" target="namedwin">x</a>'),
                         '<a href="https://x.example">x</a>')
        self.assertEqual(clean('<a href="https://x.example" rel="opener" target="_BLANK">x</a>'),
                         '<a href="https://x.example" target="_blank" rel="noopener noreferrer">x</a>')

    @override_settings(PUBLIC_BASE_URL='https://lan.example.de', NEWS_ALLOW_EXTERNAL_IMAGES=False)
    def test_news_images_are_local_only(self):
        html = ('<img src="https://tracker.example/p.gif"><img src="//tracker.example/p.gif">'
                '<img src="/media/news/a.jpg"><img src="https://lan.example.de/static/b.png">'
                '<img src="/media/../etc/x.png">')
        result = sanitize_news_html(html)
        self.assertNotIn('tracker', result)
        self.assertNotIn('..', result)
        self.assertIn('/media/news/a.jpg', result)
        self.assertIn('https://lan.example.de/static/b.png', result)
        with self.settings(NEWS_ALLOW_EXTERNAL_IMAGES=True):
            self.assertIn('tracker.example', sanitize_news_html('<img src="https://tracker.example/p.gif">'))

    @override_settings(PUBLIC_BASE_URL='https://lan.example.de', ALLOWED_HOSTS=['lan.example.de'])
    def test_own_origin_is_recognised_behind_http_proxy(self):
        request = RequestFactory().get('/info/', HTTP_HOST='lan.example.de')
        self.assertEqual(request.scheme, 'http')
        self.assertIn('https://lan.example.de', own_https_origins(request))

    def test_knowledge_keeps_trailing_text(self):
        self.assertIn('Ende', sanitize_content('<p>Text</p>Ende'))

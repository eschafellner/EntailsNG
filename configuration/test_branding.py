from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from configuration.models import FAVICON_MAX_BYTES, SiteCustomization


def image_upload(name='favicon.png', image_format='PNG'):
    buffer = BytesIO()
    Image.new('RGB', (32, 32), (240, 160, 40)).save(buffer, format=image_format)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type='application/octet-stream')


class FaviconTests(TestCase):
    def tearDown(self):
        cache.clear()
        super().tearDown()

    def _save_favicon(self, upload):
        custom = SiteCustomization.load()
        custom.favicon = upload
        custom.full_clean()
        custom.save()
        cache.clear()
        return SiteCustomization.load()

    def test_without_favicon_no_icon_link_is_rendered(self):
        response = self.client.get(reverse('login'))
        self.assertNotContains(response, 'rel="icon"')

    def test_png_favicon_is_rendered_on_frontend_and_login(self):
        custom = self._save_favicon(image_upload())
        self.assertEqual(custom.favicon_mime_type, 'image/png')
        for url in (reverse('dashboard'), reverse('login')):
            response = self.client.get(url, follow=True)
            self.assertContains(response, f'<link rel="icon" href="{custom.favicon.url}" type="image/png">')
            self.assertContains(response, f'<link rel="apple-touch-icon" href="{custom.favicon.url}">')

    def test_ico_favicon_has_icon_type_without_apple_touch_icon(self):
        custom = self._save_favicon(image_upload('favicon.ico', 'ICO'))
        self.assertEqual(custom.favicon_mime_type, 'image/x-icon')
        response = self.client.get(reverse('login'))
        self.assertContains(response, 'type="image/x-icon"')
        self.assertNotContains(response, 'apple-touch-icon')

    def test_favicon_is_rendered_in_admin(self):
        custom = self._save_favicon(image_upload())
        admin = get_user_model().objects.create_superuser('favicon-admin', 'fav@example.invalid', 'pw')
        self.client.force_login(admin)
        response = self.client.get(reverse('admin:index'))
        self.assertContains(response, f'<link rel="icon" href="{custom.favicon.url}" type="image/png">')

    def test_disallowed_extension_is_rejected(self):
        custom = SiteCustomization.load()
        custom.favicon = SimpleUploadedFile('favicon.svg', b'<svg xmlns="http://www.w3.org/2000/svg"/>')
        with self.assertRaises(ValidationError) as ctx:
            custom.full_clean()
        self.assertIn('favicon', ctx.exception.message_dict)

    def test_oversized_favicon_is_rejected(self):
        custom = SiteCustomization.load()
        upload = image_upload()
        upload.size = FAVICON_MAX_BYTES + 1
        custom.favicon = upload
        with self.assertRaises(ValidationError) as ctx:
            custom.full_clean()
        self.assertIn('favicon', ctx.exception.message_dict)

    def test_admin_form_offers_favicon_field(self):
        admin = get_user_model().objects.create_superuser('favicon-admin2', 'fav2@example.invalid', 'pw')
        self.client.force_login(admin)
        SiteCustomization.load().save()
        response = self.client.get(reverse('admin:configuration_sitecustomization_change', args=[1]))
        self.assertContains(response, 'name="favicon"')


class HnxThemeAndNavHighlightTests(TestCase):
    def test_hnx_is_quake_99_with_amber_accent(self):
        from configuration.themes import THEME_PRESETS

        quake, hnx = THEME_PRESETS['QUAKE_99'], THEME_PRESETS['HNX']
        self.assertEqual(set(quake), set(hnx))
        self.assertEqual(hnx['--signal'], '#f8ab2d')
        self.assertEqual(hnx['--sidebar-nav-active-bg'], '#f8ab2d')
        for key in ('--ink', '--muted', '--line', '--paper', '--panel', '--navy', '--amber', '--sidebar-border'):
            self.assertEqual(hnx[key], quake[key], key)
        self.assertIn(SiteCustomization.ThemePreset.HNX, SiteCustomization.ThemePreset.values)

    def test_nav_highlight_overrides_active_menu_item_with_readable_text(self):
        from configuration.themes import build_css_variables

        light = build_css_variables('QUAKE_99', 'MD', nav_highlight_color='#fde047')
        self.assertEqual(light['--sidebar-nav-active-bg'], '#fde047')
        self.assertEqual(light['--sidebar-nav-active-text'], '#111827')

        dark = build_css_variables('WARM_AMBER', 'MD', nav_highlight_color='#1e3a8a')
        self.assertEqual(dark['--sidebar-nav-active-bg'], '#1e3a8a')
        self.assertEqual(dark['--sidebar-nav-active-text'], '#ffffff')

        default = build_css_variables('QUAKE_99', 'MD')
        self.assertEqual(default['--sidebar-nav-active-bg'], '#EA580C')

    def test_nav_highlight_is_rendered_and_validated(self):
        custom = SiteCustomization.load()
        custom.nav_highlight_color = 'rot'
        with self.assertRaises(ValidationError):
            custom.full_clean()
        custom.nav_highlight_color = '#22c55e'
        custom.save()
        cache.clear()
        response = self.client.get(reverse('login'))
        self.assertContains(response, '--sidebar-nav-active-bg: #22c55e;')

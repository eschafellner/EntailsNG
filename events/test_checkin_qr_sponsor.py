import re
from html.parser import HTMLParser
from datetime import timedelta
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from configuration.models import GeneralConfiguration
from events.models import Event, EventRegistration, TicketType
from sponsors.models import Sponsor
from users.models import GuestPhoto
from users.services import GuestPhotoService

User = get_user_model()


def image_upload(name='bild.png', fmt='PNG'):
    stream = BytesIO()
    Image.new('RGB', (40, 40), 'green').save(stream, format=fmt)
    return SimpleUploadedFile(name, stream.getvalue(), content_type=f'image/{fmt.lower()}')


class CheckinQrSponsorTests(TestCase):
    """Sponsor im Check-in-QR-Fenster, ohne QR-Code, Ticket-Code oder Gastfoto zu verdrängen."""

    @classmethod
    def setUpTestData(cls):
        cls.guest = User.objects.create_user(username='QrGast', password='pw', first_name='Qr', last_name='Gast')
        start = timezone.now() + timedelta(days=1)
        cls.event = Event.objects.create(
            title='QR LAN', slug='qr-lan', is_active=True, max_guests=100,
            status=Event.Status.REGISTRATION_OPEN, start_date=start, end_date=start + timedelta(days=2),
        )
        ticket = TicketType.objects.create(event=cls.event, name='Weekend', price=0)
        cls.registration = EventRegistration.objects.create(
            user=cls.guest, event=cls.event, ticket_type=ticket,
            payment_status=EventRegistration.PaymentStatus.PAID,
        )

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.guest)

    def configure(self, **values):
        config = GeneralConfiguration.load()
        for name, value in values.items():
            setattr(config, name, value)
        config.save()
        cache.clear()

    def create_sponsor(self, logo_typ=Sponsor.LogoTyp.BANNER):
        return Sponsor.objects.create(
            name='Hauptsponsor GmbH', logo_typ=logo_typ, url='https://sponsor.example.com',
            aktiv_modus=Sponsor.AktivModus.DAUERHAFT, bild=image_upload(),
        )

    def qr_modal(self):
        html = self.client.get(reverse('dashboard')).content.decode()
        match = re.search(r'<div id="qr-modal".*?DYNAMISCHE 4-STUFEN STATUSBAR', html, re.S)
        self.assertIsNotNone(match, 'Check-in-QR-Fenster fehlt im Dashboard')
        return match.group(0)

    def assert_checkin_essentials(self, modal):
        self.assertIn(reverse('registration_checkin_qr', args=[self.registration.pk]), modal)
        self.assertIn(self.registration.short_code, modal)

    def test_banner_sponsor_shown_without_link(self):
        sponsor = self.create_sponsor()
        modal = self.qr_modal()
        self.assertIn('qr-modal-sponsor', modal)
        self.assertIn('qr-modal-sponsor-banner', modal)
        self.assertIn(sponsor.bild.url, modal)
        self.assertNotIn('sponsor.example.com', modal)
        self.assert_checkin_essentials(modal)

    def test_logo_sponsor_shows_name(self):
        self.create_sponsor(logo_typ=Sponsor.LogoTyp.LOGO)
        modal = self.qr_modal()
        self.assertIn('qr-modal-sponsor-logo', modal)
        self.assertIn('Hauptsponsor GmbH', modal)
        self.assertNotIn('sponsor.example.com', modal)

    def test_no_sponsor_section_without_active_sponsor(self):
        modal = self.qr_modal()
        self.assertNotIn('qr-modal-sponsor', modal)
        self.assert_checkin_essentials(modal)

    def test_sponsor_section_can_be_disabled(self):
        self.create_sponsor()
        self.configure(checkin_qr_sponsor_enabled=False)
        modal = self.qr_modal()
        self.assertNotIn('qr-modal-sponsor', modal)
        self.assert_checkin_essentials(modal)

    def test_guest_photo_stays_above_sponsor_with_extended_checkin(self):
        self.configure(extended_checkin_enabled=True)
        with self.captureOnCommitCallbacks(execute=True):
            GuestPhotoService.save_photo(
                user=self.guest, upload=image_upload('foto.jpg', 'JPEG'), actor=self.guest,
                source=GuestPhoto.Source.SELF,
            )
        self.create_sponsor()
        modal = self.qr_modal()
        photo_url = reverse('guest_photo', args=[self.guest.pk])
        self.assert_checkin_essentials(modal)
        self.assertIn(photo_url, modal)
        self.assertLess(modal.index(photo_url), modal.index('qr-modal-sponsor'))
        self.assertLess(
            modal.index(reverse('registration_checkin_qr', args=[self.registration.pk])),
            modal.index('qr-modal-sponsor'),
        )


class _AncestorClassCollector(HTMLParser):
    """Merkt sich die CSS-Klassen aller Vorfahren eines Elements mit der gesuchten id."""

    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}

    def __init__(self, target_id):
        super().__init__()
        self.target_id = target_id
        self.stack = []
        self.ancestors = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get('id') == self.target_id and self.ancestors is None:
            self.ancestors = [(t, classes) for t, classes in self.stack]
        if tag not in self.VOID:
            self.stack.append((tag, set((attrs.get('class') or '').split())))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break


class CheckinQrModalPlacementTests(TestCase):
    """Regression: Das QR-Fenster darf nicht in der Ticket-Karte stecken, sonst wird es abgeschnitten."""

    setUpTestData = classmethod(CheckinQrSponsorTests.setUpTestData.__func__)
    setUp = CheckinQrSponsorTests.setUp

    def assert_modal_outside_ticket(self):
        response = self.client.get(reverse('dashboard'))
        self.assertContains(response, 'id="qr-modal"')
        self.assertNotContains(response, '{#')
        collector = _AncestorClassCollector('qr-modal')
        collector.feed(response.content.decode())
        self.assertIsNotNone(collector.ancestors)
        classes = set().union(*(c for _, c in collector.ancestors))
        for forbidden in ('onboarding-ticket', 'card', 'ticket-grid', 'ticket-main-section', 'ticket-side-section'):
            self.assertNotIn(forbidden, classes, f'#qr-modal liegt innerhalb von .{forbidden}')

    def test_qr_modal_is_not_nested_in_ticket_card(self):
        self.assert_modal_outside_ticket()

    def test_qr_modal_is_not_nested_in_ticket_card_when_event_expired(self):
        Event.objects.filter(pk=self.event.pk).update(
            start_date=timezone.now() - timedelta(days=3), end_date=timezone.now() - timedelta(days=1),
        )
        cache.clear()
        self.assert_modal_outside_ticket()

import logging
import math
from datetime import timedelta
from django import forms
from django.conf import settings
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm, UserCreationForm
from django.utils import timezone
from .rate_limits import reserve_rate_limit

logger = logging.getLogger(__name__)
User = get_user_model()


class UserBanActionForm(forms.Form):
    reason = forms.CharField(max_length=1000, strip=True, widget=forms.Textarea(attrs={'rows': 3}))
    expected_state = forms.CharField(widget=forms.HiddenInput, required=False)
    email = forms.EmailField(required=False)

    def __init__(self, *args, email_action=False, **kwargs):
        from configuration.translations import get_translation
        super().__init__(*args, **kwargs)
        self.fields['reason'].label = get_translation('ban_reason')
        if not email_action:
            self.fields.pop('email')
        else:
            self.fields['email'].required = True
            self.fields['email'].label = 'Bekannte E-Mail-Adresse'


class AccountDeletionForm(forms.Form):
    password = forms.CharField(widget=forms.PasswordInput(attrs={
        'class': 'form-control', 'autocomplete': 'current-password',
    }))
    confirm_deletion = forms.BooleanField(required=True)

    def __init__(self, *args, **kwargs):
        from configuration.translations import get_translation
        super().__init__(*args, **kwargs)
        self.fields['password'].label = get_translation('profile_current_password_label')
        self.fields['password'].error_messages['required'] = get_translation('account_delete_password_required')
        self.fields['confirm_deletion'].label = get_translation('account_delete_confirm_label')
        self.fields['confirm_deletion'].error_messages['required'] = get_translation('account_delete_confirmation_required')


class GuestPhotoForm(forms.Form):
    photo = forms.FileField(widget=forms.ClearableFileInput(attrs={'accept': 'image/jpeg,image/png,image/webp'}))
    confirm_notice = forms.BooleanField(required=True)

    def __init__(self, *args, **kwargs):
        from configuration.translations import get_translation
        super().__init__(*args, **kwargs)
        self.fields['photo'].label = get_translation('guest_photo_file_label')
        self.fields['photo'].error_messages['required'] = get_translation('guest_photo_required_file')
        self.fields['confirm_notice'].label = get_translation('guest_photo_confirm_label')
        self.fields['confirm_notice'].error_messages['required'] = get_translation('guest_photo_confirm_required')


REAL_NAME_EXTRA_CHARS = " -'’."


def validate_real_name(value):
    """Normalisiert und prüft Vor-/Nachname: Buchstaben (inkl. Umlaute/Akzente), Leerzeichen, - ' ’ ."""
    from configuration.translations import get_translation
    name = ' '.join((value or '').split())
    if not name:
        raise forms.ValidationError(get_translation('real_name_required'))
    if len(name) > 150:
        raise forms.ValidationError(get_translation('real_name_too_long'))
    if any(not (char.isalpha() or char in REAL_NAME_EXTRA_CHARS) for char in name):
        raise forms.ValidationError(get_translation('real_name_invalid_chars'))
    if sum(char.isalpha() for char in name) < 2:
        raise forms.ValidationError(get_translation('real_name_too_short'))
    return name


def real_name_field():
    return forms.CharField(max_length=150, required=True, widget=forms.TextInput(attrs={"class": "form-control"}))


def validate_birthday_date(birthday):
    if not birthday:
        return birthday
    today = timezone.now().date()
    if birthday > today:
        raise forms.ValidationError("Das Geburtsdatum darf nicht in der Zukunft liegen.")
    if birthday.year < 1900 or len(str(birthday.year)) != 4:
        raise forms.ValidationError("Bitte gib ein gültiges Geburtsdatum mit 4-stelligem Jahr an (ab 1900).")
    return birthday


class CustomUserCreationForm(UserCreationForm):
    email = forms.EmailField(
        label="E-Mail-Adresse",
        required=True,
        widget=forms.EmailInput(attrs={"class": "form-control"}),
    )
    birthday = forms.DateField(
        label="Geburtsdatum",
        required=True,
        widget=forms.DateInput(
            attrs={
                "class": "form-control",
                "type": "date",
                "min": "1900-01-01",
            }
        ),
    )

    first_name = real_name_field()
    last_name = real_name_field()

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email", "birthday")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update({"class": "form-control"})
        from configuration.translations import get_translation
        for name in ("first_name", "last_name"):
            self.fields[name].error_messages['required'] = get_translation('real_name_required')
        # Maximales Datum dynamisch auf heute setzen
        today_str = timezone.now().date().isoformat()
        self.fields["birthday"].widget.attrs["max"] = today_str

    def clean_username(self):
        # super() behält Djangos Prüfung auf Namen, die sich nur in der Schreibweise unterscheiden.
        username = (super().clean_username() or '').strip()
        if '@' in username:
            raise forms.ValidationError("Der Benutzername darf kein @-Zeichen enthalten.")
        if User.objects.filter(email__iexact=username).exists():
            raise forms.ValidationError("Dieser Benutzername entspricht einer bereits registrierten E-Mail-Adresse.")
        return username

    def full_clean(self):
        # Reject before username/email uniqueness validation can reveal a ban.
        if self.is_bound:
            from .moderation import assert_registration_allowed
            from .exceptions import RegistrationBlockedError
            try:
                assert_registration_allowed(self.data.get('email'))
            except RegistrationBlockedError as exc:
                from django.forms.utils import ErrorDict
                self._errors = ErrorDict()
                self.cleaned_data = {}
                self.add_error(None, forms.ValidationError(str(exc), code='registration_blocked'))
                return
        super().full_clean()

    def _get_validation_exclusions(self):
        # clean_email prüft die Eindeutigkeit selbst (ohne Groß-/Kleinschreibung, verwaiste
        # Altkonten ausgenommen); register_user löscht diese unter Sperre, die DB-Constraint sichert ab.
        exclude = super()._get_validation_exclusions()
        exclude.add('email')
        return exclude

    def clean_email(self):
        from .services import stale_unverified_users
        email = self.cleaned_data.get('email', '').strip().lower()
        # Nie bestätigte Altkonten blockieren die Adresse nicht dauerhaft (Security-Audit 2026-11, Fund 6).
        if User.objects.filter(email__iexact=email).exclude(pk__in=stale_unverified_users().values('pk')).exists():
            raise forms.ValidationError(
                "Diese E-Mail-Adresse wird bereits von einem anderen Konto verwendet."
            )
        if User.objects.filter(username__iexact=email).exists():
            raise forms.ValidationError(
                "Diese E-Mail-Adresse wird bereits als Benutzername verwendet."
            )
        return email

    def clean_birthday(self):
        birthday = self.cleaned_data.get('birthday')
        return validate_birthday_date(birthday)

    def clean_first_name(self):
        return validate_real_name(self.cleaned_data.get('first_name'))

    def clean_last_name(self):
        return validate_real_name(self.cleaned_data.get('last_name'))


class UserProfileForm(forms.ModelForm):
    email = forms.EmailField(
        label="E-Mail-Adresse",
        required=True,
        widget=forms.EmailInput(attrs={"class": "form-control"}),
    )
    birthday = forms.DateField(
        label="Geburtsdatum",
        required=False,
        widget=forms.DateInput(
            attrs={
                "class": "form-control",
                "type": "date",
                "min": "1900-01-01",
            }
        ),
    )

    first_name = real_name_field()
    last_name = real_name_field()
    # Nur für eine Änderung der E-Mail-Adresse nötig (Security-Audit 2026-11, Fund 3).
    current_password = forms.CharField(
        label="Aktuelles Passwort",
        required=False,
        strip=False,
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "current-password"}),
    )

    class Meta:
        model = User
        fields = ("first_name", "last_name", "email", "birthday")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.original_email = self.instance.email if (self.instance and self.instance.pk) else ""
        self.pending_new_email = None
        today_str = timezone.now().date().isoformat()
        self.fields["birthday"].widget.attrs["max"] = today_str
        from configuration.translations import get_translation
        # Gesperrte Felder: Django ignoriert übermittelte Werte und nutzt den gespeicherten Namen.
        self.real_name_locked = bool(self.instance and self.instance.is_real_name_locked)
        # Orga-Konten dürfen den Namen leer lassen, damit Bestandskonten das Profil weiter speichern können.
        self.real_name_optional = bool(self.instance and self.instance.pk and not self.instance.requires_real_name)
        for name in ("first_name", "last_name"):
            self.fields[name].error_messages['required'] = get_translation('real_name_required')
            self.fields[name].disabled = self.real_name_locked
            self.fields[name].required = not self.real_name_optional

    def _clean_real_name(self, name):
        stored = getattr(self.instance, name)
        if self.real_name_locked:
            return stored
        value = self.cleaned_data.get(name)
        # Unveränderte Altwerte von Orga-Konten (z. B. "Einlass 1") nicht nachträglich ablehnen.
        if self.real_name_optional and (not (value or '').strip() or value == stored):
            return (value or '').strip()
        return validate_real_name(value)

    def clean_first_name(self):
        return self._clean_real_name('first_name')

    def clean_last_name(self):
        return self._clean_real_name('last_name')

    def clean_email(self):
        email = self.cleaned_data.get('email', '').strip().lower()
        from .moderation import assert_registration_allowed
        from .exceptions import RegistrationBlockedError
        try:
            assert_registration_allowed(email)
        except RegistrationBlockedError as exc:
            raise forms.ValidationError(str(exc)) from exc
        query = User.objects.filter(email__iexact=email)
        if self.instance and self.instance.pk:
            query = query.exclude(pk=self.instance.pk)
        if query.exists():
            raise forms.ValidationError(
                "Diese E-Mail-Adresse wird bereits von einem anderen Konto verwendet."
            )
        if User.objects.filter(username__iexact=email).exclude(pk=self.instance.pk if self.instance else None).exists():
            raise forms.ValidationError(
                "Diese E-Mail-Adresse wird bereits als Benutzername verwendet."
            )
        return email

    def clean_birthday(self):
        birthday = self.cleaned_data.get('birthday')
        return validate_birthday_date(birthday)

    def clean(self):
        cleaned = super().clean()
        email = cleaned.get('email')
        if not (email and self.original_email and email != self.original_email.lower()):
            return cleaned
        # Eine kurz übernommene Sitzung darf die Adresse (und damit den Passwort-Reset)
        # nicht ohne das Passwort umleiten. Fehlversuche zählen wie beim Login.
        from configuration.translations import get_translation
        password = cleaned.get('current_password') or ''
        user = self.instance
        if user.is_locked():
            self.add_error('current_password', get_translation(
                'profile_email_change_locked',
                'Zu viele Passwortfehlversuche. Bitte versuche es nach Ablauf der Kontosperre erneut.'))
        elif not password or not user.check_password(password):
            if password:
                user.register_failed_login()
            self.add_error('current_password', get_translation(
                'profile_email_change_password_required',
                'Bitte gib zur Änderung der E-Mail-Adresse dein aktuelles Passwort korrekt ein.'))
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        submitted_email = self.cleaned_data.get('email', '').strip().lower()
        if self.original_email and submitted_email != self.original_email.lower():
            # Bisherige E-Mail beibehalten bis zur Double-Opt-In Bestätigung
            user.email = self.original_email
            self.pending_new_email = submitted_email
        else:
            self.pending_new_email = None

        if commit:
            # Punkt 2: Ausschließlich die tatsächlich bearbeiteten Profilfelder persistieren!
            # Sicherheitsfelder (is_active, locked_until, failed_login_attempts) dürfen nicht überschrieben werden.
            update_fields = ['birthday']
            # Erneute Prüfung beim Speichern: Zahlung kann zwischen Laden und Absenden bestätigt worden sein.
            if not self.real_name_locked and not User.objects.get(pk=user.pk).is_real_name_locked:
                update_fields += ['first_name', 'last_name']
            user.save(update_fields=update_fields)
        return user


class ThrottledPasswordChangeForm(PasswordChangeForm):
    """Passwortänderung mit denselben Fehlversuchsregeln wie Login und Kontolöschung.

    Sonst wäre das Formular für jemanden mit kurzzeitigem Sitzungszugriff ein ungebremstes
    Passwort-Orakel (Security-Audit 2026-11, Härtung 19).
    """

    def clean_old_password(self):
        from configuration.translations import get_translation
        if self.user.is_locked():
            raise forms.ValidationError(get_translation(
                'profile_password_change_locked',
                'Zu viele Passwortfehlversuche. Bitte versuche es nach Ablauf der Kontosperre erneut.'),
                code='account_locked')
        try:
            return super().clean_old_password()
        except forms.ValidationError:
            if self.cleaned_data.get('old_password'):
                self.user.register_failed_login()
            raise


class CustomAuthenticationForm(AuthenticationForm):
    username = forms.CharField(
        label="Benutzername oder E-Mail-Adresse",
        widget=forms.TextInput(attrs={"class": "form-control", "autofocus": True}),
    )
    password = forms.CharField(
        label="Passwort",
        widget=forms.PasswordInput(attrs={"class": "form-control"}),
    )

    def clean(self):
        try:
            return super().clean()
        except forms.ValidationError:
            if getattr(self.request, 'ip_rate_limited', False):
                minutes = math.ceil(settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS / 60)
                raise forms.ValidationError(
                    "Zu viele fehlgeschlagene Anmeldeversuche von deiner IP-Adresse. "
                    f"Bitte warte {minutes} {'Minute' if minutes == 1 else 'Minuten'}, bevor du es erneut versuchst."
                )
            if getattr(self.request, 'account_locked', False):
                raise forms.ValidationError(
                    "Dein Konto wurde wegen 5 fehlerhafter Anmeldeversuche für 15 Minuten gesperrt. "
                    "Du kannst dein Passwort zurücksetzen, um die Sperre sofort aufzuheben."
                )
            if getattr(self.request, 'unverified_user', None):
                unverified = getattr(self.request, 'unverified_user')
                if self.request:
                    self.request.session['pending_verification_user_id'] = unverified.id
                raise forms.ValidationError(
                    "Dein Konto ist noch nicht aktiviert. Bitte bestätige deine E-Mail-Adresse mit deinem Bestätigungscode.",
                    code='unverified_account'
                )
            raise forms.ValidationError(
                "Benutzername/E-Mail-Adresse oder Passwort ist falsch. Bitte versuche es erneut."
            )


class CustomPasswordResetForm(forms.Form):
    email = forms.EmailField(
        label="E-Mail-Adresse",
        max_length=254,
        widget=forms.EmailInput(attrs={"class": "form-control", "autofocus": True}),
    )

    def save(self, domain_override=None, subject_template_name=None, email_template_name=None, use_https=False, token_generator=None, from_email=None, request=None, html_email_template_name=None, extra_email_context=None):
        from .tokens import password_reset_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode
        from emails.services import queue_system_email
        from .auth_backends import get_client_ip

        email = self.cleaned_data["email"].strip().lower()

        # Rate Limiting: IP-basiert (max 5 Requests pro 10 Minuten)
        client_ip = get_client_ip(request) if request else '127.0.0.1'
        ip_key = f"rate_limit_pwd_reset_ip_{client_ip}"
        if not reserve_rate_limit(ip_key, limit=5, timeout=600):
            logger.warning("Password reset IP-Rate-Limit erreicht für IP %s", client_ip)
            return

        if token_generator is None:
            token_generator = password_reset_token_generator

        # Konten ohne nutzbares Passwort (vom Admin für Passwort-Login deaktiviert) bleiben es auch
        # nach einem Reset-Versuch, wie bei Djangos PasswordResetForm (Security-Audit 2026-11, Härtung 23).
        active_users = [user for user in User.objects.filter(
            email__iexact=email, is_active=True, is_banned=False, deleted_at__isnull=True,
        ) if user.has_usable_password()]
        # F-016: Das Limit pro Adresse zählt nur, wenn wirklich eine Reset-Mail entsteht, und ist so
        # bemessen, dass fremde Anfragen die Selbsthilfe eines ausgesperrten Gasts nicht schnell
        # erschöpfen (ältere Links bleiben bis PASSWORD_RESET_TIMEOUT gültig). Die Antwort ist für
        # alle Adressen gleich.
        if active_users:
            email_key = f"rate_limit_pwd_reset_email_{email}"
            if not reserve_rate_limit(email_key, limit=5, timeout=3600):
                logger.warning("Password reset E-Mail-Rate-Limit erreicht")
                return
        for user in active_users:
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = token_generator.make_token(user)

            path = reverse('password_reset_confirm', args=[uid, token])
            if domain_override:
                reset_link = f"{'https' if use_https else 'http'}://{domain_override}{path}"
            else:
                # Konfigurierte öffentliche Adresse statt Host-Header/X-Forwarded-Proto der Anfrage.
                reset_link = f"{settings.PUBLIC_BASE_URL}{path}"

            context_data = {
                "username": user.username,
                "full_name": user.get_full_name() or user.username,
                "reset_link": reset_link,
            }
            # Die Mail verfällt zusammen mit dem Link, statt verspätet einen ungültigen Link zu senden.
            expires_at = timezone.now() + timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT)
            queue_system_email("password_reset", user.email, context_data, expires_at=expires_at)

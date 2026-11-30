from django.contrib import admin
from django.db.models import Count, Q
from .forms import ClanForm
from .models import Clan, ClanMembership, ClanRemoval
from seating.clan_admin_forms import ClanQuotaForm


class ClanMembershipInline(admin.TabularInline):
    model = ClanMembership
    extra = 1
    raw_id_fields = ('user',)


class ClanAdminForm(ClanForm, ClanQuotaForm):
    class Meta(ClanQuotaForm.Meta):
        fields = '__all__'


@admin.register(Clan)
class ClanAdmin(admin.ModelAdmin):
    form = ClanAdminForm

    def changeform_view(self, request, *args, **kwargs):
        from django.db import transaction
        from seating.clan_services import lock_configuration
        if request.method == 'POST':
            with transaction.atomic():
                lock_configuration()
                return super().changeform_view(request, *args, **kwargs)
        return super().changeform_view(request, *args, **kwargs)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        form.apply_releases()

    list_display = ('name', 'tag', 'website', 'member_count', 'seat_limit_override', 'created_at')
    search_fields = ('name', 'tag', 'website')
    prepopulated_fields = {'slug': ('name',)}
    inlines = [ClanMembershipInline]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            accepted_member_count=Count('memberships', filter=Q(memberships__status=ClanMembership.Status.ACCEPTED)),
        )

    @admin.display(description="Mitglieder", ordering='accepted_member_count')
    def member_count(self, obj):
        return obj.accepted_member_count


@admin.register(ClanMembership)
class ClanMembershipAdmin(admin.ModelAdmin):
    list_display = ('user', 'clan', 'role', 'status', 'created_at')
    list_filter = ('role', 'status', 'clan')
    search_fields = ('user__username', 'user__first_name', 'user__last_name', 'clan__name')
    raw_id_fields = ('user', 'clan')


@admin.register(ClanRemoval)
class ClanRemovalAdmin(admin.ModelAdmin):
    """Die Orga kann eine Entfernung aufheben, indem sie den Eintrag löscht."""
    list_display = ('user', 'clan', 'removed_by', 'removed_at')
    list_filter = ('clan',)
    search_fields = ('user__username', 'clan__name')
    raw_id_fields = ('user', 'clan', 'removed_by')
    readonly_fields = ('removed_at',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

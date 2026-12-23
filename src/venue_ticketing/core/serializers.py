"""API representations for core data."""

from rest_framework import serializers

from .models import TenantSettings


class DisplaySettingsSerializer(serializers.ModelSerializer[TenantSettings]):
    """The tenant settings that the websites need to show amounts and times."""

    # False until the tenant goes live; the site shows a "preview" note and payments are tests.
    live = serializers.SerializerMethodField()

    def get_live(self, obj: TenantSettings) -> bool:
        """Say whether the tenant has gone live.

        Args:
            obj: The tenant settings.

        Returns:
            True once the tenant has gone live.
        """
        return obj.went_live_at is not None

    class Meta:
        model = TenantSettings
        fields = [
            "tenant_name",
            "currency_code",
            "currency_symbol",
            "symbol_position",
            "symbol_space",
            "thousands_separator",
            "decimal_separator",
            "time_zone",
            # What a buyer needs before paying: the terms and how cancelling works.
            "support_email",
            "terms_text",
            "terms_version",
            "site_cancellation_enabled",
            "site_cancellation_rules",
            "live",
        ]
        read_only_fields = fields

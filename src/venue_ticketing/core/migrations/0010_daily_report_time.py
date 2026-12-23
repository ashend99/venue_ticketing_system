"""Turn the daily report's "hour" into a time of day, keeping the hour already chosen."""

import datetime

from django.db import migrations, models


def hour_to_time(apps, schema_editor):  # type: ignore[no-untyped-def]
    """Copy each saved hour into the new time field as hour:00."""
    TenantSettings = apps.get_model("core", "TenantSettings")
    for row in TenantSettings.objects.all():
        row.daily_report_time = datetime.time(row.daily_report_hour, 0)
        row.save(update_fields=["daily_report_time"])


def time_to_hour(apps, schema_editor):  # type: ignore[no-untyped-def]
    """Going back keeps only the hour."""
    TenantSettings = apps.get_model("core", "TenantSettings")
    for row in TenantSettings.objects.all():
        row.daily_report_hour = row.daily_report_time.hour
        row.save(update_fields=["daily_report_hour"])


class Migration(migrations.Migration):
    dependencies = [("core", "0009_tenantsettings_enabled_features")]

    operations = [
        migrations.AddField(
            model_name="tenantsettings",
            name="daily_report_time",
            field=models.TimeField(default=datetime.time(8, 0)),
        ),
        migrations.RunPython(hour_to_time, time_to_hour),
        migrations.RemoveField(model_name="tenantsettings", name="daily_report_hour"),
    ]

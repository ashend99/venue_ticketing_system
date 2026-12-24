"""Events get one sales opening time; the one-or-many-dates switch goes."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("catalog", "0005_price_options")]

    operations = [
        migrations.RemoveField(model_name="event", name="sales_open_days_before"),
        migrations.RemoveField(model_name="event", name="schedule_mode"),
        migrations.AddField(
            model_name="event",
            name="sales_open_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]

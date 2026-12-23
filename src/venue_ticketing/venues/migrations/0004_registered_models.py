"""Room models move from names in the code to a register in the database."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


def register_models_in_use(apps, schema_editor):
    """Rooms that already named a model keep it, registered under a readable name."""
    Room = apps.get_model("venues", "Room")
    RoomModel = apps.get_model("venues", "RoomModel")
    for room in Room.objects.exclude(model_key=""):
        model, _ = RoomModel.objects.get_or_create(
            folder=room.model_key, defaults={"name": room.model_key.title()}
        )
        room.room_model = model
        room.save(update_fields=["room_model"])


class Migration(migrations.Migration):
    dependencies = [("venues", "0003_left_out_seats")]

    operations = [
        migrations.CreateModel(
            name="RoomModel",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=100, unique=True)),
                ("folder", models.CharField(max_length=64, unique=True)),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.AddField(
            model_name="room",
            name="room_model",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="rooms",
                to="venues.roommodel",
            ),
        ),
        migrations.RunPython(register_models_in_use, migrations.RunPython.noop),
        migrations.RemoveField(model_name="room", name="model_key"),
    ]

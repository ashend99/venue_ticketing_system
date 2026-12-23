"""The model folder, the register of models and their use by rooms."""

from pathlib import Path
from typing import Any

import pytest
from django.conf import LazySettings
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.venues.model_folders import make_model_folder
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.venues import model_files, services
from venue_ticketing.venues.models import Room, RoomModel

pytestmark = pytest.mark.django_db

A = "/api/v1/admin"
MISSING = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def folder(tmp_path: Path, settings: LazySettings) -> Path:
    """Point the app at an empty model directory."""
    settings.ROOM_MODELS_DIR = tmp_path
    return tmp_path


def _client(role: str = "owner") -> APIClient:
    client = APIClient()
    client.force_authenticate(make_user(role))
    return client


def test_only_folders_with_both_files_and_plain_names_are_listed(folder: Path) -> None:
    make_model_folder(folder, "studio")
    make_model_folder(folder, "bad name")
    (folder / "half").mkdir()
    (folder / "half" / "model.glb").write_bytes(b"x")
    assert model_files.list_folders() == ["studio"]
    with pytest.raises(model_files.ModelFileError, match=r"missing seats\.json"):
        model_files.folder_path("half")
    with pytest.raises(model_files.ModelFileError, match="not a model folder"):
        model_files.folder_path("../studio")


def test_a_missing_model_directory_lists_nothing(settings: LazySettings, tmp_path: Path) -> None:
    settings.ROOM_MODELS_DIR = tmp_path / "nowhere"
    assert model_files.list_folders() == []


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        '{"sections": []}',
        '{"sections": [{"key": "A", "name": "A"}], "seats": []}',
        '{"sections": [{"key": "A", "name": "A"}], "seats": [{"seat_key": "1", "section": "A"}]}',
        '{"sections": [{"key": "A", "name": "A"}], "seats": '
        '[{"seat_key": "1", "section": "B", "x": 1, "y": 1, "z": 1}]}',
    ],
)
def test_an_unusable_seat_file_is_refused(folder: Path, content: str) -> None:
    (make_model_folder(folder) / "seats.json").write_text(content, encoding="utf-8")
    with pytest.raises(model_files.ModelFileError, match="seat file"):
        model_files.read_folder("studio")


def test_the_camera_comes_from_the_file_or_is_worked_out(folder: Path) -> None:
    path = make_model_folder(folder)
    view = model_files.read_folder("studio")["view"]
    assert view["overview"]["target"] == [1.5, 0, 0]
    assert view["focus"][2] < 0
    data: dict[str, Any] = model_files.read_folder("studio")
    data["view"] = {"eyeHeight": 2, "overview": {}}
    make_model_folder(folder, path.name, data)
    given = model_files.read_folder("studio")["view"]
    assert given["eyeHeight"] == 2
    assert given["overview"] == view["overview"]


def test_register_rename_and_remove_a_model(folder: Path) -> None:
    make_model_folder(folder)
    make_model_folder(folder, "other")
    model = services.register_model(" Studio one ", "studio")
    assert (str(model), model.folder) == ("Studio one", "studio")
    assert AuditEntry.objects.filter(action="model.registered").exists()
    for name, target, message in [
        ("studio ONE", "other", "already used"),
        ("Two", "studio", "already registered"),
        (" ", "other", "name"),
        ("Two", "nope", "missing"),
    ]:
        with pytest.raises(services.VenueError, match=message):
            services.register_model(name, target)
    assert services.rename_model(model, "studio one").name == "studio one"
    room = Room.objects.create(
        location=services.Location.objects.create(name="Main"), name="Hall", room_model=model
    )
    with pytest.raises(services.VenueError, match="room uses"):
        services.remove_model(model)
    room.delete()
    services.remove_model(model)
    assert not RoomModel.objects.exists()


def test_the_models_api_and_rooms_that_use_a_registered_model(folder: Path) -> None:
    client = _client()
    make_model_folder(folder)
    listing = client.get(f"{A}/models").json()
    assert listing == {"registered": [], "unregistered": ["studio"]}
    preview = client.get(f"{A}/models/folders/studio").json()
    assert preview["model"]["url"] == "/api/v1/room-models/studio/model.glb"
    assert len(preview["seats"]) == 2
    assert client.get(f"{A}/models/folders/nope").status_code == 400

    made = client.post(f"{A}/models", {"name": "Studio", "folder": "studio"}, format="json")
    assert made.status_code == 201 and made.json()["seat_count"] == 2
    again = client.post(f"{A}/models", {"name": "Studio", "folder": "studio"}, format="json")
    assert again.status_code == 400
    model_id = made.json()["id"]
    assert client.get(f"{A}/venues").json()["models"] == [
        {"key": model_id, "name": "Studio", "folder": "studio"}
    ]

    # Only registered models can be given to a room.
    for bad in ("studio", MISSING):
        refused = client.post(f"{A}/rooms", {"name": "Hall", "model": bad}, format="json")
        assert refused.status_code == 400
    room = client.post(f"{A}/rooms", {"name": "Hall", "model": model_id}, format="json").json()
    layout = client.post(f"{A}/layouts", {"room": room["id"], "name": "Full"}, format="json").json()
    assert layout["seat_count"] == 2
    public = APIClient().get(f"/api/v1/layouts/{layout['id']}").json()
    assert public["model"]["url"].endswith("studio/model.glb")

    renamed = client.patch(f"{A}/models/{model_id}", {"name": "Big studio"}, format="json")
    assert renamed.json()["name"] == "Big studio" and renamed.json()["room_count"] == 1
    taken = client.patch(f"{A}/models/{model_id}", {"name": " "}, format="json")
    assert taken.status_code == 400
    assert client.delete(f"{A}/models/{model_id}").status_code == 400
    assert client.patch(f"{A}/models/{MISSING}", {"name": "x"}, format="json").status_code == 404
    assert client.delete(f"{A}/models/{MISSING}").status_code == 404
    assert _client("box_office").get(f"{A}/models").status_code == 403


def test_a_model_whose_files_are_gone_shows_no_3d_view_and_adds_no_layouts(folder: Path) -> None:
    client = _client()
    path = make_model_folder(folder)
    model = services.register_model("Studio", "studio")
    room = client.post(f"{A}/rooms", {"name": "Hall", "model": str(model.pk)}, format="json").json()
    layout = client.post(f"{A}/layouts", {"room": room["id"], "name": "Full"}, format="json").json()
    (path / "seats.json").unlink()
    assert APIClient().get(f"/api/v1/layouts/{layout['id']}").json()["model"] is None
    assert client.get(f"{A}/models").json()["registered"][0]["seat_count"] is None
    refused = client.post(f"{A}/layouts", {"room": room["id"], "name": "More"}, format="json")
    assert refused.status_code == 400
    # A model that was never chosen can be removed even when its files are gone.
    Room.objects.all().update(room_model=None)
    assert client.delete(f"{A}/models/{model.pk}").status_code == 204


def test_the_3d_file_is_public_and_only_for_real_folders(folder: Path) -> None:
    make_model_folder(folder)
    response = APIClient().get("/api/v1/room-models/studio/model.glb")
    assert response.status_code == 200
    assert response["Content-Type"] == "model/gltf-binary"
    assert b"".join(response.streaming_content) == b"glTF-test"
    assert APIClient().get("/api/v1/room-models/nope/model.glb").status_code == 404


def test_the_auditorium_that_ships_with_the_project_is_usable() -> None:
    assert "auditorium" in model_files.list_folders()
    assert len(model_files.read_folder("auditorium")["seats"]) == 150

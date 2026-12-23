"""Reading 3D room models from the model folder.

Each model is a folder inside ``settings.ROOM_MODELS_DIR`` with two files:

* ``model.glb`` - the 3D model.
* ``seats.json`` - ``sections`` and ``seats`` (the seat-list format, with x, y, z) and an optional
  ``view`` for the camera.

Nothing here touches the database, so a folder can be looked at before it is registered.
"""

import json
import re
from pathlib import Path
from typing import Any

from django.conf import settings

GLB_NAME = "model.glb"
SEATS_NAME = "seats.json"
# Folder names are used in file paths and web addresses, so only plain names are accepted.
_FOLDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


class ModelFileError(Exception):
    """A model folder that is missing something or cannot be read."""


def folder_path(folder: str) -> Path:
    """The path of a model folder that has both files.

    Args:
        folder: The folder's name, not a path.

    Returns:
        The folder's path.

    Raises:
        ModelFileError: When the name is not plain or a file is missing.
    """
    if not _FOLDER.fullmatch(folder):
        raise ModelFileError("That is not a model folder.")
    path = Path(settings.ROOM_MODELS_DIR) / folder
    missing = [name for name in (GLB_NAME, SEATS_NAME) if not (path / name).is_file()]
    if missing:
        raise ModelFileError(f"The folder {folder} is missing {' and '.join(missing)}.")
    return path


def list_folders() -> list[str]:
    """Every folder in the model directory that holds both files.

    Returns:
        Folder names in alphabetical order.
    """
    root = Path(settings.ROOM_MODELS_DIR)
    if not root.is_dir():
        return []
    return sorted(
        path.name
        for path in root.iterdir()
        if _FOLDER.fullmatch(path.name)
        and (path / GLB_NAME).is_file()
        and (path / SEATS_NAME).is_file()
    )


def _default_view(seats: list[dict[str, Any]]) -> dict[str, Any]:
    """A camera that shows all the seats, for a model that does not say its own.

    Args:
        seats: The seats, each with x, y and z.

    Returns:
        The view settings.
    """
    xs, ys, zs = ([float(seat[axis]) for seat in seats] for axis in "xyz")
    centre = [(min(v) + max(v)) / 2 for v in (xs, ys, zs)]
    span = max(max(xs) - min(xs), max(zs) - min(zs), 4.0)
    return {
        # The front of the room is taken to be the low-z side, a little beyond the first row.
        "focus": [centre[0], centre[1] + 1.5, min(zs) - span / 2],
        "eyeHeight": 0.75,
        "overview": {
            "target": centre,
            "alpha": 1.5708,
            "beta": 0.6,
            "radius": span * 1.4,
            "minRadius": span * 0.4,
            "maxRadius": span * 3,
        },
    }


def read_folder(folder: str) -> dict[str, Any]:
    """Read and check a model's seats.

    Args:
        folder: The folder's name.

    Returns:
        A dict with "sections", "seats" and "view".

    Raises:
        ModelFileError: When the files are missing or the seat file is not usable.
    """
    path = folder_path(folder)
    try:
        data = json.loads((path / SEATS_NAME).read_text(encoding="utf-8"))
        sections = {section["key"] for section in data["sections"]}
        seats = data["seats"]
        keys = {seat["seat_key"] for seat in seats}
        usable = (
            bool(seats)
            and len(keys) == len(seats)
            and all(section["name"] for section in data["sections"])
            and all(seat["section"] in sections for seat in seats)
            and all(isinstance(seat[axis], int | float) for seat in seats for axis in "xyz")
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ModelFileError(f"The seat file in {folder} cannot be read.") from error
    if not usable:
        raise ModelFileError(
            f"The seat file in {folder} needs sections and seats with unique keys and x, y, z."
        )
    # A seat file may set only some camera settings; the rest are worked out from the seats.
    view = _default_view(seats)
    given = data.get("view") or {}
    view = {**view, **given, "overview": {**view["overview"], **given.get("overview", {})}}
    return {"sections": data["sections"], "seats": seats, "view": view}


def model_url(folder: str) -> str:
    """Where the browser downloads a model's 3D file.

    Args:
        folder: The folder's name.

    Returns:
        A path on this site.
    """
    return f"/api/v1/room-models/{folder}/{GLB_NAME}"

"""Builds model folders on disk for tests."""

import json
from pathlib import Path
from typing import Any


def make_model_folder(
    root: Path, folder: str = "studio", seats: dict[str, Any] | None = None
) -> Path:
    """Write a model folder with a 3D file and a seat file.

    Args:
        root: The model directory.
        folder: The folder's name.
        seats: The seat file's content; a small valid one when left out.

    Returns:
        The folder's path.
    """
    path = root / folder
    path.mkdir(parents=True, exist_ok=True)
    (path / "model.glb").write_bytes(b"glTF-test")
    content = seats or {
        "sections": [{"key": "A", "name": "All"}],
        "seats": [
            {
                "seat_key": f"A{i}",
                "section": "A",
                "row": "A",
                "number": str(i),
                "x": i,
                "y": 0,
                "z": 0,
            }
            for i in (1, 2)
        ],
    }
    (path / "seats.json").write_text(json.dumps(content), encoding="utf-8")
    return path

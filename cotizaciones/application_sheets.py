import json
from pathlib import Path

CATALOG = json.loads(
    (
        Path(__file__).resolve().parents[1]
        / "resources/fichas_aplicacion/abb_electromagnetico.json"
    ).read_text(encoding="utf-8")
)


def controls():
    for section in CATALOG["sections"]:
        for field in section["fields"]:
            key = field["id"]
            if field["type"] == "range":
                for part in [*field["components"], "unidad"]:
                    yield key + "_" + part, field["label"] + " · " + part, field
            else:
                yield key, field["label"], field
            if field.get("otherText"):
                yield key + "_otro", field["label"] + " · Otro", field


CONTROL_MAP = {key: (label, field) for key, label, field in controls()}

import json
from pathlib import Path

from flask import abort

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


def parse_sheets(raw):
    if len(raw) > 500_000:
        abort(413)
    try:
        sheets = json.loads(raw)
    except ValueError:
        abort(400)
    if not isinstance(sheets, list):
        abort(400)
    for sheet in sheets:
        if not isinstance(sheet, dict) or sheet.get("status") not in (
            "Borrador",
            "Completa",
        ):
            abort(400)
        answers = sheet.get("answers")
        if not isinstance(answers, dict) or set(sheet) != {"status", "answers"}:
            abort(400)
        for key, value in answers.items():
            if key not in CONTROL_MAP:
                abort(400)
            field = CONTROL_MAP[key][1]
            values = value if isinstance(value, list) else [value]
            if not all(isinstance(v, str) for v in values):
                abort(400)
            if isinstance(value, list) != (
                key == field["id"] and field["type"] == "multiple"
            ):
                abort(400)
            if (
                key == field["id"]
                and "options" in field
                and any(v not in field["options"] for v in values)
            ):
                abort(400)
    return sheets

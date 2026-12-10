"""Validation and loading for optional extra-field serialization settings."""
from __future__ import annotations

import json
from pathlib import Path


def load_field_schema(value=None) -> dict:
    """Load a field schema object or JSON file and validate its public shape."""
    if value is None:
        value = {}
    elif isinstance(value, (str, Path)):
        path = Path(value)
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}: invalid field schema JSON: {exc.msg}.") from exc

    if not isinstance(value, dict):
        raise ValueError("Field schema must be a JSON object or path to one.")
    include_all = value.get("include_all_fields", False)
    if not isinstance(include_all, bool):
        raise ValueError("field_schema.include_all_fields must be true or false.")

    def string_list(name):
        items = value.get(name, [])
        if not isinstance(items, list) or any(not isinstance(item, str) or not item.strip() for item in items):
            raise ValueError(f"field_schema.{name} must be a list of non-empty strings.")
        return [item.strip() for item in items]

    include_fields = string_list("include_fields")
    exclude_fields = string_list("exclude_fields")
    raw_definitions = value.get("fields", {})
    if not isinstance(raw_definitions, dict):
        raise ValueError("field_schema.fields must be an object keyed by field name.")

    definitions = {}
    alias_owners = {}
    for name, raw_spec in raw_definitions.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(raw_spec, dict):
            raise ValueError("Each field_schema.fields entry must be a named object.")
        spec = dict(raw_spec)
        aliases = spec.get("aliases", [])
        if not isinstance(aliases, list) or any(not isinstance(alias, str) or not alias.strip() for alias in aliases):
            raise ValueError(f"field_schema.fields.{name}.aliases must be a list of non-empty strings.")
        for property_name in ("label", "description", "unit"):
            if property_name in spec and not isinstance(spec[property_name], str):
                raise ValueError(f"field_schema.fields.{name}.{property_name} must be a string.")
        categories = spec.get("categories", {})
        if not isinstance(categories, dict) or any(
            not isinstance(key, str) or not isinstance(description, str)
            for key, description in categories.items()
        ):
            raise ValueError(f"field_schema.fields.{name}.categories must map strings to descriptions.")
        for alias in [name.strip(), *(alias.strip() for alias in aliases)]:
            normalized_alias = "".join(char for char in alias.casefold() if char.isalnum())
            previous_owner = alias_owners.get(normalized_alias)
            if previous_owner is not None and previous_owner != name.strip():
                raise ValueError(f"Field schema alias {alias!r} is assigned to both {previous_owner!r} and {name.strip()!r}.")
            alias_owners[normalized_alias] = name.strip()
        definitions[name.strip()] = {
            "aliases": [alias.strip() for alias in aliases],
            "label": spec.get("label", "").strip(),
            "description": spec.get("description", "").strip(),
            "unit": spec.get("unit", "").strip(),
            "categories": categories,
        }

    return {
        "include_all_fields": include_all,
        "include_fields": include_fields,
        "exclude_fields": exclude_fields,
        "fields": definitions,
    }

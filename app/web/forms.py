"""Decode forms with dynamic field names without stringifying files or duplicate values."""

from fastapi import HTTPException, Request


async def text_form(request: Request) -> dict[str, str]:
    fields: dict[str, str] = {}
    form = await request.form()
    for key, value in form.multi_items():
        if not isinstance(value, str) or key in fields:
            raise HTTPException(422, "Expected a single text value per form field.")
        fields[key] = value
    return fields

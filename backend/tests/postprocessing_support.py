import pytest

from app.identifiers import FileId


async def unexpected_rollback(
    _document_id: FileId,
    _before: object,
    _observed: object,
) -> None:
    pytest.fail("A verified fixture write must not require rollback")

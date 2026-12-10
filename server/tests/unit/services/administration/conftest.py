import pytest

from scimodom.services.freeze import FreezeService


@pytest.fixture
def freeze_service(mocker):
    # writable unless a test sets a side effect
    return mocker.create_autospec(FreezeService, instance=True)

from unittest.mock import Mock

from sqlalchemy.orm import Session

from scimodom.services.assembly import AssemblyService


def get_db_assembly_service(session: Session) -> AssemblyService:
    """An assembly service for lookups in the database only.

    Its file, web and provider dependencies are mocks: e.g. for
    AssemblyService.get_by_name, used by other services.
    """
    return AssemblyService(
        session=session,
        external_service=Mock(),
        web_service=Mock(),
        file_service=Mock(),
        ensembl_client=Mock(),
    )

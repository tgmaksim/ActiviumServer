from src.dependencies.httpx import get_httpx_client
from src.dependencies.uow import get_app_uow_factory, get_log_uow_factory
from src.support.services.global_rating_service import GlobalRatingService


__all__ = ['main']


async def main(printing: bool = False):
    """Обновления данных глобального рейтинга"""

    uow_factory = get_app_uow_factory()
    log_uow_factory = get_log_uow_factory()
    httpx_client = get_httpx_client()

    service = GlobalRatingService(uow_factory, log_uow_factory, httpx_client)

    await service.recalculate(printing)


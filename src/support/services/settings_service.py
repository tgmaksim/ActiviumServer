from asyncio import gather
from datetime import datetime, UTC
from typing import Callable, Optional, Union

from yarl import URL
from httpx import AsyncClient
from starlette.status import HTTP_404_NOT_FOUND, HTTP_401_UNAUTHORIZED

from ...config.project_config import settings

from dnevnikru import AioDnevnikruApi, BaseDnevnikruException

from ...utils.cache import CacheService
from ...utils.auth import check_session
from ...services.log_service import LogService
from ...services.base_service import BaseService
from ..repositories.app_uow import AppUnitOfWork
from ...repositories.log_uow import LogUnitOfWork
from ...repositories.statistic_repository import StatName
from ...utils.referral_token import encode_referral_token

from ...models.parent_model import Parent
from ...models.session_model import Session

from ...schemas.error_schema import ApiError
from ...api.session_error import SessionError

from ..schemas.settings_schemas import (
    Child,
    ChildrenResult,
    ChildrenApiResponse,
    ReferralParamsResult,
    ReferralParamsResult0x45,
    ReferralParamsApiResponse,
    UpdateFirebaseApiResponse,
    StatusEANotificationsResult,
    SwitchActiveChildApiResponse,
    ReferralParamsApiResponse0x46,
    StatusMarksNotificationsResult,
    StatusEANotificationsApiResponse,
    SwitchEANotificationsApiResponse,
    StatusMarksNotificationsApiResponse,
    SwitchMarksNotificationsApiResponse,
    HideExtracurricularActivityApiResponse,
)


__all__ = ['SettingsService']


class SettingsService(BaseService[AppUnitOfWork]):
    """Сервис для управления настройками"""

    def __init__(self, uow_factory: Callable[[], AppUnitOfWork], log_uow_factory: Callable[[], LogUnitOfWork], httpx_client: AsyncClient):
        super().__init__(uow_factory)
        self.httpx_client = httpx_client
        self.log_service = LogService(log_uow_factory)

    async def getChildren(self, session_id: str) -> ChildrenApiResponse:
        async with self.uow_factory() as uow:
            session = await check_session(session_id, uow.session_repository)  # Проверка и получение сессии
            parent: Parent = session.parent

            dnr = AioDnevnikruApi(self.httpx_client, session.dnevnik_token)

            try:
                context, info = await gather(
                    dnr.get_context(),
                    dnr.get_info()
                )
            except BaseDnevnikruException as e:  # Если возникла ошибка, проверяется авторизация сессии
                if not await uow.session_repository.check_session_auth(session.session_id, dnr):
                    raise SessionError(session_id=session.session_id) from e
                raise

            if len(context['children']) == 0:  # Пользователь является ребенком
                children = [Child(
                    childId=info['personId'],
                    name=info['shortName']
                )]
            else:
                children = [
                    Child(
                        childId=child['personId'],
                        name=child['shortName']
                    )
                    for child in context['children']
                ]

            await uow.statistic_repository.add_statistic(parent.parent_id, StatName.getChildren)

            # Для родителя возвращаются дети, а для ребенка — собственный профиль
            return ChildrenApiResponse(
                answer=ChildrenResult(
                    children=children,
                    activeChildId=session.active_child_id
                )
            )

    async def setActiveChild(self, session_id: str, child_id: int) -> SwitchActiveChildApiResponse:
        async with self.uow_factory() as uow:
            session = await check_session(session_id, uow.session_repository)  # Проверка и получение сессии
            parent: Parent = session.parent

            dnr = AioDnevnikruApi(self.httpx_client, session.dnevnik_token)

            try:
                context, info = await gather(
                    dnr.get_context(),
                    dnr.get_info()
                )
            except BaseDnevnikruException as e:  # Если возникла ошибка, проверяется авторизация сессии
                if not await uow.session_repository.check_session_auth(session.session_id, dnr):
                    raise SessionError(session_id=session.session_id) from e
                raise

            # Если запрос от ребенка (владельца профиля)
            if parent.parent_id == child_id and len(context['children']) == 0:
                return SwitchActiveChildApiResponse(
                    answer=ChildrenResult(
                        children=[Child(
                            childId=int(info['personId']),
                            name=info['shortName']
                        )],
                        activeChildId=child_id
                    )
                )

            # Проверка существования ребенка (профиля), которого требуется установить
            try:
                next(filter(lambda c: c['personId'] == child_id, context['children']))
            except StopIteration:
                await self.log_service.log(
                    path='setActiveChild',
                    status=False,
                    session_id=session_id,
                    value=f"Ребенок {child_id} не найден"
                )
                raise ApiError(
                    type="ValueError",
                    errorMessage="Ребенок не найден"
                ).exception(HTTP_404_NOT_FOUND)

            child = await uow.child_repository.get_child(child_id)

            # Если ребенок (профиль) еще не добавлен
            if child is None:
                info = await dnr.get_info()
                schools = context['schools']

                for context_child in context['children']:
                    if context_child['personId'] != child_id:
                        continue

                    schools_id: list[int] = context_child['schoolIds']
                    school: dict = next(filter(lambda s: s['type'] in ('Regular', 'Professional') and s['id'] in schools_id, schools))
                    school_id = int(school['id'])

                    groups_id: list[int] = school['groupIds']
                    groups: list[dict] = context['eduGroups']
                    group: dict = next(filter(lambda g: g['type'] == 'Group' and g['id'] in groups_id, groups))
                    group_id = int(group['id'])

                    hours, minutes = map(int, info['timezone'].split(':'))
                    timezone = (hours * 60 + minutes) * 60

                    # Создается ребенок (профиль)
                    await uow.child_repository.create_child(
                        child_id=child_id,
                        school_id=school_id,
                        group_id=group_id,
                        timezone=timezone
                    )
                    break

            await uow.session_repository.set_active_child(session_id, child_id)

            await uow.statistic_repository.add_statistic(parent.parent_id, StatName.setActiveChild)

            return SwitchActiveChildApiResponse(
                answer=ChildrenResult(
                    children=[Child(
                        childId=int(child['personId']),
                        name=child['shortName']
                    ) for child in context['children']],
                    activeChildId=child_id
                )
            )

    async def getStatusMarksNotifications(self, session_id: str, child_id: Optional[int]) -> StatusMarksNotificationsApiResponse:
        async with self.uow_factory() as uow:
            session = await check_session(session_id, uow.session_repository)  # Проверка и получение сессии

            # По умолчанию используется активный ребенок (профиль)
            if child_id is None:
                child_id = session.active_child_id

            status = await uow.marks_notification_repository.get_status(session_id, child_id)

            return StatusMarksNotificationsApiResponse(
                answer=StatusMarksNotificationsResult(
                    status=status is not None
                )
            )

    async def switchMarksNotifications(self, session_id: str, child_id: Optional[int], status: bool) -> SwitchMarksNotificationsApiResponse:
        async with self.uow_factory() as uow:
            session = await check_session(session_id, uow.session_repository)  # Проверка и получение сессии
            parent: Parent = session.parent
            child = session.active_child

            # По умолчанию используется активный ребенок (профиль)
            if child_id is None:
                child_id = session.active_child_id

            if not status:
                await uow.marks_notification_repository.turn_off(session_id, child_id)
                await uow.statistic_repository.add_statistic(parent.parent_id, StatName.turnOffMarksNotifications)
                return SwitchMarksNotificationsApiResponse()

            if session.firebase_token in (None, 'null', 'None'):
                raise ApiError(
                    type="NotificationsError",
                    errorMessage="Разрешите уведомления и перезапустите приложение, чтобы включить функцию"
                ).exception(HTTP_401_UNAUTHORIZED)

            # Проверка существования ребенка (профиля)
            if child_id != session.active_child_id:
                if not await self._check_child(uow, session, child_id):
                    raise ApiError(
                        type="ValueError",
                        errorMessage="Ребенок не найден"
                    ).exception(HTTP_404_NOT_FOUND)

            dnr = AioDnevnikruApi(self.httpx_client, session.dnevnik_token)

            try:
                active_period = await CacheService.get_period(uow.cache_repository, dnr, session.session_id, child.child_id, child.group_id, datetime.now(UTC).date())
                marks, final_marks = await gather(
                    dnr.get_person_marks(child_id, child.group_id, active_period['start'], active_period['finish']),
                    dnr.get_person_final_marks(child.child_id, child.group_id)
                )
            except BaseDnevnikruException as e:
                if not await uow.session_repository.check_session_auth(session.session_id, dnr):
                    raise SessionError(session_id=session.session_id) from e
                raise

            marks.extend(final_marks['marks'])  # Итоговые оценки в конец к текущим

            await uow.marks_notification_repository.turn_on(session_id, child_id, active_period['id'], marks)
            await uow.statistic_repository.add_statistic(parent.parent_id, StatName.turnOnMarksNotifications)

            return SwitchMarksNotificationsApiResponse()

    async def update_firebase(self, session_id: str, firebase_token: str) -> UpdateFirebaseApiResponse:
        async with self.uow_factory() as uow:
            # Получение сессии, в том числе еще неавторизованной (без parent_id и других параметров) и неработающей
            session = await uow.session_repository.get_session(session_id, only_life=False)
            if session is None:
                raise SessionError(session_id=session_id)

            await uow.session_repository.update_firebase(session_id, firebase_token)

            await uow.statistic_repository.add_statistic(session.parent_id, StatName.updateFirebase)

            return UpdateFirebaseApiResponse()

    async def getStatusEANotifications(self, session_id: str, child_id: Optional[int]) -> StatusEANotificationsApiResponse:
        async with self.uow_factory() as uow:
            session = await check_session(session_id, uow.session_repository)  # Проверка и получение сессии

            # По умолчанию используется активный ребенок (профиль)
            if child_id is None:
                child_id = session.active_child_id

            status = await uow.ea_notification_repository.get_status(session_id, child_id)

            return StatusEANotificationsApiResponse(
                answer=StatusEANotificationsResult(
                    status=status is not None
                )
            )

    async def switchEANotifications(self, session_id: str, child_id: Optional[int], status: bool) -> SwitchEANotificationsApiResponse:
        async with self.uow_factory() as uow:
            session = await check_session(session_id, uow.session_repository)  # Проверка и получение сессии
            parent: Parent = session.parent

            # По умолчанию используется активный ребенок (профиль)
            if child_id is None:
                child_id = session.active_child_id

            if not status:
                await uow.hidden_extracurricular_activity_repository.unhide_ea(session_id, child_id)
                await uow.ea_notification_repository.turn_off(session_id, child_id)
                await uow.statistic_repository.add_statistic(parent.parent_id, StatName.turnOffEANotifications)
                return SwitchEANotificationsApiResponse()

            if session.firebase_token in (None, 'null', 'None'):
                raise ApiError(
                    type="NotificationsError",
                    errorMessage="Разрешите уведомления и перезапустите приложение, чтобы включить функцию"
                ).exception(HTTP_401_UNAUTHORIZED)

            # Проверка существования ребенка (профиля)
            if child_id != session.active_child_id:
                if not await self._check_child(uow, session, child_id):
                    raise ApiError(
                        type="ValueError",
                        errorMessage="Ребенок не найден"
                    ).exception(HTTP_404_NOT_FOUND)

            await uow.ea_notification_repository.turn_on(session_id, child_id)
            await uow.statistic_repository.add_statistic(parent.parent_id, StatName.turnOnEANotifications)

            return SwitchEANotificationsApiResponse()

    async def _check_child(self, uow: AppUnitOfWork, session: Session, child_id: int) -> bool:
        """
        Проверка существования и связи ребенка (профиля) с пользователем

        :param uow: объект AppUnitOfWork для взаимодействия с БД
        :param session: сессия пользователя
        :param child_id: идентификатор проверяемого ребенка (профиля)
        :return: существует и принадлежит ли ребенок (профиль) пользователю
        """

        dnr = AioDnevnikruApi(self.httpx_client, session.dnevnik_token)

        try:
            children = await dnr.get_children(session.parent_id)
        except BaseDnevnikruException as e:
            if not await uow.session_repository.check_session_auth(session.session_id, dnr):
                raise SessionError(session_id=session.session_id) from e
            raise

        try:
            next(filter(lambda c: c['id'] == child_id, children))
        except StopIteration:
            await self.log_service.log(
                path='switchMarksNotifications',
                status=False,
                session_id=session.session_id,
                value=f"Ребенок {child_id} не найден"
            )
            return False

        return True

    async def getReferralParams(self, session_id: str, api: int = None) -> Union[ReferralParamsApiResponse0x46, ReferralParamsApiResponse]:
        if api == 1:
            answer_type = ReferralParamsApiResponse
            result_type = ReferralParamsResult
        else:
            answer_type = ReferralParamsApiResponse0x46
            result_type = ReferralParamsResult0x45

        async with self.uow_factory() as uow:
            session = await check_session(session_id, uow.session_repository)  # Проверка и получение сессии
            parent: Parent = session.parent
            child = session.active_child

            dnr = AioDnevnikruApi(self.httpx_client, session.dnevnik_token)

            me_referral = await uow.referral_repository.get_me_referral(parent.parent_id)  # Кто пригласил пользователя
            count_referrals = await uow.referral_repository.get_count_my_referrals(parent.parent_id)  # Сколько пригласил пользователь

            try:
                is_parent = parent.parent_id != child.child_id
                if is_parent:
                    children = await dnr.get_children(parent.parent_id)
                    children_id = [my_child['id'] for my_child in children]
                    count_relatives = len(children_id)
                    count_active_relatives = len(await uow.parent_repository.get_parents(children_id))
                else:
                    parents = await dnr.get_me_relatives()
                    parents_id = [relative['person']['id'] for relative in parents]
                    count_relatives = len(parents_id)
                    count_active_relatives = len(await uow.parent_repository.get_parents(parents_id))
            except BaseDnevnikruException as e:
                if not await uow.session_repository.check_session_auth(session.session_id, dnr):
                    raise SessionError(session_id=session.session_id) from e

            # Ссылка для приглашения
            link = URL(settings.URL).update_query(
                referral=encode_referral_token(parent.parent_id)
            )

            return answer_type(
                answer=result_type(
                    meReferralName=me_referral and me_referral.name,
                    referralsCount=count_referrals,
                    isParent=is_parent,
                    countActiveRelatives=count_active_relatives,
                    countRelatives=count_relatives,
                    referralUrl=str(link)
                )
            )

    async def hideExtracurricularActivity(self, session_id: str, child_id: int, subject: str, place: str) -> HideExtracurricularActivityApiResponse:
        async with self.uow_factory() as uow:
            session = await check_session(session_id, uow.session_repository)  # Проверка и получение сессии

            await uow.hidden_extracurricular_activity_repository.hide_ea(session_id, child_id, subject, place)
            await uow.statistic_repository.add_statistic(session.parent_id, StatName.hideExtracurricularActivity)

            return HideExtracurricularActivityApiResponse()

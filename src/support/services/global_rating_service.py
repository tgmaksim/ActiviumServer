import asyncio

from typing import Callable, Literal
from datetime import datetime, timezone, timedelta

from httpx import AsyncClient
from src.integration.telegram import admin_notifier
from dnevnikru import AioDnevnikruApi, RequestTimeoutException, DnevnikruApiException

from ...models import Child

from ...services.log_service import LogService
from ...services.base_service import BaseService
from ..repositories.app_uow import AppUnitOfWork
from ...repositories.log_uow import LogUnitOfWork

from ...utils.cache import CacheService
from ...utils.exception import format_exception


__all__ = ['GlobalRatingService']

# Дневник.ру не отправляет mark_type для среднего балла, поэтому выбирается mark5
mark5_moods: dict[int, Literal["good", "average", "bad"]] = {
    5: "good",
    4: "good",
    3: "average",
    2: "bad",
    1: "bad"
}


class GlobalRatingService(BaseService[AppUnitOfWork]):
    """Сервис для работы с глобальным рейтингом"""

    def __init__(self, uow_factory: Callable[[], AppUnitOfWork], log_uow_factory: Callable[[], LogUnitOfWork], httpx_client: AsyncClient):
        super().__init__(uow_factory)
        self.httpx_client = httpx_client
        self.log_service = LogService(log_uow_factory)

    @staticmethod
    async def repeat_get_context(dnr: AioDnevnikruApi) -> dict:
        """Получение контекста; при ошибке timeout повторение попытки несколько раз"""

        for i in range(5):
            try:
                return await dnr.get_context()
            except RequestTimeoutException:
                if i == 4:
                    raise

            await asyncio.sleep(1)

        raise RuntimeError()

    async def recalculate(self, printing: bool = False):
        try:
            await self._recalculate(printing)
        except Exception as e:
            await self.log_service.log(
                ip='127.0.0.1',
                path='global_rating',
                status=False,
                value=format_exception(e)
            )
            if printing:
                print("Произошла ошибка, подробнее в логах")

    async def _recalculate(self, printing: bool = False):
        if printing:
            print("Пересчет глобального рейтинга...")

        logs = []

        dnrs: dict[int, AioDnevnikruApi] = {}  # parent_id -> dnr
        children: dict[int, tuple[Child, str]] = {}  # child_id -> child, name
        parent_children: dict[int, list[int]] = {}  # parent_id -> list (child_id)

        # Получение активных сессий и всех детей (профилей), которые связаны с ними
        async with self.uow_factory() as uow:
            active_sessions = await uow.session_repository.get_active_sessions()

            children_ids: set[int] = set()
            children_names: dict[int, str] = {}
            delete_sessions = []

            for i, session in enumerate(active_sessions):
                dnrs[session.parent_id] = dnr = AioDnevnikruApi(self.httpx_client, session.dnevnik_token)

                try:
                    context = await self.repeat_get_context(dnr)
                except DnevnikruApiException:
                    delete_sessions.append(i)  # Удаление сессии, которая не работает
                except Exception as e:
                    logs.append(format_exception(e))
                    delete_sessions.append(i)  # Удаление сессии, которая не работает
                else:
                    if session.parent_id == session.active_child_id:  # Сессия ребенка
                        children[session.active_child_id] = (session.active_child, context['shortName'])
                        parent_children[session.parent_id] = [session.active_child_id]
                    else:
                        children_dict = {child['personId']: child['shortName'] for child in context['children']}
                        children_ids.update(children_dict.keys())
                        parent_children[session.parent_id] = list(children_dict.keys())
                        children_names.update(children_dict)

            children_list = await uow.child_repository.get_children(list(children_ids))
            children.update({child.child_id: (child, children_names[child.child_id]) for child in children_list})

            for delete_session_index in reversed(delete_sessions):
                active_sessions.pop(delete_session_index)

        if printing:
            print("Получены все необходимые сессии и дети (профили)")

        children_result: dict[int, tuple[str, float, str, int, int]] = {}  # child_id -> name, avg, mood, global_number, school_number
        groups_avg: dict[int, list[dict]] = {}  # group_id -> group_avg_marks

        # Получение средний баллов по предметам в группах для каждого ребенка (профиля)
        for session in active_sessions:
            for child_id in parent_children[session.parent_id]:
                if child_id in children_result:
                    continue

                child, _ = children[child_id]
                dnr = dnrs[session.parent_id]

                if child.group_id in groups_avg:
                    continue

                try:
                    periods = await dnr.get_reporting_periods(child.group_id)
                    tz = timezone(timedelta(seconds=child.timezone))
                    active_period = CacheService.get_active_period(periods, datetime.now(tz).date())

                    start = active_period['start']
                    finish = active_period['finish']

                    groups_avg[child.group_id] = await dnr.get_group_avg_marks(child.group_id, start, finish)
                    await asyncio.sleep(1)  # Задержка между запросами оценок
                except Exception as e:
                    logs.append(format_exception(e))

        if printing:
            print("Получены все необходимые данные о среднем балле по предметам")

        # Подсчет среднего балла для каждого ребенка (профиля)
        for group_avg in groups_avg.values():
            for person in group_avg:
                if person['person'] not in children or (count := len(person['per-subject-averages'])) == 0:
                    continue

                child, name = children[person['person']]

                sum_marks = sum(float(mark['avg-mark-value'].replace(',', '.')) for mark in person['per-subject-averages'])
                avg_mark = round(sum_marks / count, 2)
                mood = mark5_moods[round(avg_mark)]

                children_result[child.child_id] = (name, avg_mark, mood, -1, -1)

        # Разделение детей (профилей) на образовательные организации
        schools_rating: dict[int, list[tuple[float, int]]] = {}  # school_id -> list (avg, child_id)
        for child_id in children_result:
            child, _ = children[child_id]

            if schools_rating.get(child.school_id) is None:
                schools_rating[child.school_id] = []

            schools_rating[child.school_id].append((children_result[child_id][1], child_id))

        # Сортировка рейтинга для каждой образовательной организации
        for school in schools_rating:
            schools_rating[school].sort(reverse=True)

            last_position = 0
            last_avg = None
            for i, (avg_mark, child_id) in enumerate(schools_rating[school]):
                if avg_mark != last_avg:
                    last_position = i
                last_avg = avg_mark

                name, _, mood, _, _ = children_result[child_id]
                children_result[child_id] = (name, avg_mark, mood, last_position, -1)

        # Сортировка глобального рейтинга
        global_rating: list[tuple[float, int]] = [(avg_mark, child_id) for child_id, (_, avg_mark, _, _, _) in children_result.items()]
        global_rating.sort(reverse=True)

        last_position = 0
        last_avg = None
        for i, (avg_mark, child_id) in enumerate(global_rating):
            if avg_mark != last_avg:
                last_position = i
            last_avg = avg_mark

            name, _, mood, school_number, _ = children_result[child_id]
            children_result[child_id] = (name, avg_mark, mood, school_number, last_position)

        if printing:
            print("Школьные и глобальный рейтинги подсчитаны")

        async with self.uow_factory() as uow:
            # Запись всего получившегося рейтинга
            await uow.global_rating_repository.put_ratings([
                {
                    'child_id': child_id,
                    'name': name,
                    'avg': str(avg).replace('.', ','),
                    'mood': mood,
                    'school_number': school_number,
                    'global_number': global_number
                }
                for child_id, (name, avg, mood, school_number, global_number) in children_result.items()
            ])

            # Удаление остальных записей рейтинга, которые не попали в этот раз в выборку по какой-либо причине
            await uow.global_rating_repository.delete_ratings(list(children_result.keys()))

            await uow.log_repository.add_log(
                ip='127.0.0.1',
                path='global_rating',
                method='PUT',
                value="Global rating recalculated"
            )

        try:
            await admin_notifier.send_to_admin("Глобальный рейтинг пересчитан")
        except Exception as e:
            logs.append(format_exception(e))

        for log in logs:
            await self.log_service.log(
                ip='127.0.0.1',
                path='global_rating',
                status=False,
                value=log
            )

        if printing:
            print("Работа завершена!")

import asyncio

from typing import Callable, Literal
from datetime import datetime, timezone, timedelta

from httpx import AsyncClient
from src.integration.telegram import admin_notifier
from dnevnikru import AioDnevnikruApi, RequestTimeoutException, DnevnikruApiException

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
            await self.log(e)
            if printing:
                print("Произошла ошибка, подробнее в логах")

    async def log(self, e: Exception):
        await self.log_service.log(
            ip='127.0.0.1',
            path='global_rating',
            status=False,
            value=format_exception(e)
        )

    async def _recalculate(self, printing: bool = False):
        if printing:
            print("Пересчет глобального рейтинга...")

        children: dict[int, tuple[str, int, int, int]]  # child_id -> name, school_id, group_id, timezone
        children_result: dict[int, tuple[str, float, str, int, int]]  # child_id -> name, avg, mood, school_number, global_number

        children_result, children = await self._get_children_with_result(printing)

        if printing:
            print("Получены все необходимые данные о среднем балле по предметам")

        self._calculate_school_ratings(children_result, children)
        self._calculate_global_rating(children_result)

        if printing:
            print("Школьные и глобальный рейтинги подсчитаны")

        await self._save_rating(children_result)

        try:
            await admin_notifier.send_to_admin("📈 Глобальный рейтинг пересчитан")
        except Exception as e:
            await self.log(e)

        if printing:
            print("Работа завершена!")

    async def _get_children_with_result(self, printing: bool = False) -> tuple[dict[int, tuple[str, float, str, int, int]], dict[int, tuple[str, int, int, int]]]:
        dnrs: dict[int, AioDnevnikruApi]  # parent_id -> dnr
        children: dict[int, tuple[str, int, int, int]]  # child_id -> name, school_id, group_id, timezone
        parent_children: dict[int, list[int]]  # parent_id -> list (child_id)

        dnrs, children, parent_children = await self._get_children_data()

        if printing:
            print("Получены все необходимые сессии и дети (профили)")

        return await self._get_children_result(dnrs, children, parent_children), children

    async def _get_children_data(self) -> tuple[dict[int, AioDnevnikruApi], dict[int, tuple[str, int, int, int]], dict[int, list[int]]]:
        dnrs: dict[int, AioDnevnikruApi] = {}  # parent_id -> dnr
        children: dict[int, tuple[str, int, int, int]] = {}  # child_id -> name, school_id, group_id, timezone
        parent_children: dict[int, list[int]] = {}  # parent_id -> list (child_id)

        # Получение активных сессий и всех детей (профилей), которые связаны с ними
        async with self.uow_factory() as uow:
            active_sessions = await uow.session_repository.get_active_sessions()

            children_names: dict[int, str] = {}
            delete_sessions = []

            for i, session in enumerate(active_sessions):
                dnr = AioDnevnikruApi(self.httpx_client, session.dnevnik_token)

                try:
                    context = await self.repeat_get_context(dnr)
                except DnevnikruApiException:
                    delete_sessions.append(i)  # Удаление сессии, которая не работает
                except Exception as e:
                    await self.log(e)
                    delete_sessions.append(i)  # Удаление сессии, которая не работает
                else:
                    dnrs[session.parent_id] = dnr

                    if session.parent_id == session.active_child_id:  # Сессия ребенка
                        parent_children[session.parent_id] = [session.active_child_id]
                        children[session.active_child_id] = (
                            context['shortName'],
                            session.active_child.school_id,
                            session.active_child.group_id,
                            session.active_child.timezone
                        )
                    else:
                        parent_children[session.parent_id] = []

                        for child_data in context['children']:
                            child_id = child_data['personId']

                            parent_children[session.parent_id].append(child_id)
                            children_names[child_id] = child_data['shortName']

            children_list = await uow.child_repository.get_children(list(children_names))
            children.update({child.child_id: (
                children_names[child.child_id],
                child.school_id,
                child.group_id,
                child.timezone
            ) for child in children_list})

            for delete_session_index in reversed(delete_sessions):
                active_sessions.pop(delete_session_index)

        return dnrs, children, parent_children

    async def _get_children_result(self, dnrs: dict[int, AioDnevnikruApi], children: dict[int, tuple[str, int, int, int]], parent_children: dict[int, list[int]]):
        children_result: dict[int, tuple[str, float, str, int, int]] = {}  # child_id -> name, avg, mood, school_number, global_number
        processed_groups: set[int] = set()

        # Получение средний баллов по предметам в группах для каждого ребенка (профиля)
        for parent_id, child_ids in parent_children.items():
            dnr = dnrs[parent_id]

            for child_id in child_ids:
                if child_id in children_result:  # Один ребенок (профиль) может быть у нескольких сессий
                    continue

                name, _, group_id, offset_timezone = children[child_id]

                if group_id in processed_groups:
                    continue

                try:
                    periods = await dnr.get_reporting_periods(group_id)
                    tz = timezone(timedelta(seconds=offset_timezone))
                    active_period = CacheService.get_active_period(periods, datetime.now(tz).date())

                    start = active_period['start']
                    finish = active_period['finish']

                    group_avg = await dnr.get_group_avg_marks(group_id, start, finish)
                except Exception as e:
                    await self.log(e)
                    continue

                # Подсчет среднего балла для каждого ребенка (профиля) в группе
                for person in group_avg:
                    person_id = person['person']
                    if person_id not in children or not (count := len(person['per-subject-averages'])):
                        continue

                    sum_marks = sum(
                        float(mark['avg-mark-value'].replace(',', '.'))
                        for mark in person['per-subject-averages']
                    )
                    avg_mark = round(sum_marks / count, 2)
                    mood = mark5_moods[round(avg_mark)]

                    children_result[person_id] = (
                        children[person_id][0], avg_mark, mood, -1, -1
                    )

                del group_avg
                processed_groups.add(group_id)

        return children_result

    @classmethod
    def _calculate_school_ratings(cls, children_result: dict[int, tuple[str, float, str, int, int]], children: dict[int, tuple[str, int, int, int]]):
        # Разделение детей (профилей) на образовательные организации
        schools_rating: dict[int, list[tuple[float, int]]] = {}  # school_id -> list (avg, child_id)
        for child_id in children_result:
            school_id = children[child_id][1]

            if schools_rating.get(school_id) is None:
                schools_rating[school_id] = []

            schools_rating[school_id].append((children_result[child_id][1], child_id))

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

    @classmethod
    def _calculate_global_rating(cls, children_result: dict[int, tuple[str, float, str, int, int]]):
        # Сортировка глобального рейтинга
        global_rating = sorted(
            children_result,
            key=lambda ci: children_result[ci][1],
            reverse=True
        )

        last_position = 0
        last_avg = None
        for i, child_id in enumerate(global_rating):
            name, avg_mark, mood, school_number, _ = children_result[child_id]

            if avg_mark != last_avg:
                last_position = i
            last_avg = avg_mark

            children_result[child_id] = (name, avg_mark, mood, school_number, last_position)

    async def _save_rating(self, children_result: dict[int, tuple[str, float, str, int, int]]):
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

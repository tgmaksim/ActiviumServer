from itertools import batched
from typing import Optional, Any, overload, Sequence, Literal

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy import select, String, Integer, Select, values, column, BigInteger

from ...models import Child
from ...repositories.db_queue import AsyncDBQueue
from ...models.global_rating_model import GlobalRating

from ...repositories.sqlalchemy_repository import SqlAlchemyRepository


__all__ = ['GlobalRatingRepository']


class GlobalRatingRepository(SqlAlchemyRepository[GlobalRating]):
    """Репозиторий для работы с глобальным рейтингом"""

    def __init__(self, queue: AsyncDBQueue):
        super().__init__(queue, GlobalRating)

    @classmethod
    def _build_global_rating_upsert(cls, select_statement: Select[Any], returning: bool):
        insert_statement = insert(GlobalRating).from_select(
            ["child_id", "name", "school_id", "avg", "mood", "school_number", "global_number"],
            select_statement,
        )

        # Если есть прошлая запись, то текущие данные перемещаются в last
        statement = insert_statement.on_conflict_do_update(
            index_elements=["child_id"],
            set_={
                "last_avg": GlobalRating.avg,
                "last_mood": GlobalRating.mood,
                "last_school_number": GlobalRating.school_number,
                "last_global_number": GlobalRating.global_number,
                "name": insert_statement.excluded.name,
                "school_id": insert_statement.excluded.school_id,
                "avg": insert_statement.excluded.avg,
                "mood": insert_statement.excluded.mood,
                "school_number": insert_statement.excluded.school_number,
                "global_number": insert_statement.excluded.global_number,
            },
        )

        if returning:
            statement = statement.returning(GlobalRating).execution_options(populate_existing=True)

        return statement

    @overload
    async def put_ratings(
            self,
            items: Sequence[dict[str, Any]],
            *,
            returning: Literal[True],
            chunk_size: int = 3000,
    ) -> list[GlobalRating]: ...

    @overload
    async def put_ratings(
            self,
            items: Sequence[dict[str, Any]],
            *,
            returning: Literal[False] = False,
            chunk_size: int = 3000,
    ) -> None: ...

    async def put_ratings(
            self,
            items: Sequence[dict[str, Any]],
            *,
            returning: bool = False,
            chunk_size: int = 3000,
    ) -> Optional[list[GlobalRating]]:
        """
        Запись (или обновление) глобального рейтинга

        :param items: новые данные (child_id, name, avg, mood, school_number, global_number)
        :param returning: возвращать ли новые записи
        :param chunk_size: партии обновления для БД
        :return: записи глобального рейтинга (при returning)
        """

        if not items:
            return [] if returning else None

        results: list[GlobalRating] = []

        for chunk in batched(items, chunk_size):
            incoming = (
                values(
                    column("child_id", BigInteger),
                    column("name", String(32)),
                    column("avg", String(8)),
                    column("mood", String(16)),
                    column("school_number", Integer),
                    column("global_number", Integer),
                    name="incoming_ratings",
                )
                .data(
                    [
                        (
                            item["child_id"],
                            item["name"],
                            item["avg"],
                            item["mood"],
                            item["school_number"],
                            item["global_number"],
                        )
                        for item in chunk
                    ]
                )
            )

            select_statement = (
                select(
                    incoming.c.child_id,
                    incoming.c.name,
                    Child.school_id,
                    incoming.c.avg,
                    incoming.c.mood,
                    incoming.c.school_number,
                    incoming.c.global_number,
                )
                .join(incoming, Child.child_id == incoming.c.child_id)
            )

            statement = self._build_global_rating_upsert(select_statement, returning=returning)
            res = await self.queue.execute(statement)

            if returning:
                results.extend(res.scalars().all())

        return results if returning else None

    async def delete_ratings(self, exception_children: list[int]):
        """
        Удаление записей тех, кто не попал в рейтинг при новом пересчете

        :param exception_children: идентификаторы детей (профилей), которые попали в рейтинг
        """

        return await self.delete(GlobalRating.child_id.not_in(exception_children))

    async def get_school_ratings(self, school_id: int, limit: int = 20) -> list[GlobalRating]:
        """
        Получение рейтинга образовательной организации

        :param school_id: идентификатор образовательной организации
        :param limit: число первых мест в рейтинге (общее количество строк может быть больше limit,
        если на последнем месте более одного)
        :return: список записей рейтинга в образовательной организации
        """

        return await self.get_multi(
            GlobalRating.school_id == school_id, GlobalRating.school_number <= limit,
            orders_=(GlobalRating.school_number.asc(), GlobalRating.child_id.asc())
        )

    async def get_global_rating(self, limit: int = 20) -> list[GlobalRating]:
        """
        Получение глобального рейтинга

        :param limit: число первых мест в рейтинге (общее количество строк может быть больше limit,
        если на последнем месте более одного)
        :return: список записей глобального рейтинга
        """

        return await self.get_multi(
            GlobalRating.global_number <= limit,
            orders_=(GlobalRating.global_number.asc(), GlobalRating.child_id.asc())
        )

    async def get_child(self, child_id: int) -> Optional[GlobalRating]:
        """
        Получение записи в рейтинге для ребенка (если существует)

        :param child_id: идентификатор ребенка
        :return: запись в глобальном рейтинге, если существует
        """

        return await self.get_single(GlobalRating.child_id == child_id)

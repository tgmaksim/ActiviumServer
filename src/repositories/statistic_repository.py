from enum import Enum
from typing import Optional, Union
from datetime import datetime

from sqlalchemy import select, func

from .db_queue import AsyncDBQueue
from .sqlalchemy_repository import SqlAlchemyRepository

from ..models.statistic_model import Statistic


__all__ = ['StatisticRepository', 'StatName']


class StatName(Enum):
    """Класс для централизации названий статистики"""

    ea_notifications = "Отправлено уведомление с напоминанием о внеурочном занятии"
    marks_notifications = "Отправлено уведомление о новой оценке"
    notes_notifications = "Отправлено уведомление с напоминанием о созданной заметке"
    getFinalMarks = "Запрос годовых оценок"
    getLessonRatingStats = "Запрос статистики по уроку с рейтингом в классе"
    getMarks = "Запрос своих оценок за текущий период"
    getMarksRatingStats = "Запрос статистики по оценке с рейтингом в классе"
    getMarksSubjectRating = "Запрос рейтинга по предмету"
    getSchoolRating = "Запрос рейтинга по образовательной организации"
    getGlobalRating = "Запрос глобального рейтинга"
    getSchedule = "Запрос расписания"
    getPosts = "Запрос списка школьных постов"
    seePost = "Пользователь увидел пост"
    clickPost = "Пользователь нажал на пост, чтобы посмотреть"
    viewPost = "Пользователь прочитал пост"
    likePost = "Реакция (лайк) на пост"
    unlikePost = "Удаление реакции (лайка) с поста"
    createNote = "Создание заметки к уроку"
    deleteNote = "Удаление заметки к уроку"
    highlightPerson = "Выделение одноклассника в рейтингах для отображения вверху"
    unhighlightPerson = "Отмена выделения одноклассника"
    sendPraise = "Отправка похвалы от родителя ребенку за получение оценки"
    registration = "Регистрация нового пользователя"
    registrationSchoolAdmin = "Регистрация администратора образовательной организации"
    authorization = "Повторная авторизация пользователя"
    authorizationSchoolAdmin = "Повторная авторизация администратора образовательной организации"
    checkSession = "Проверка авторизации сессии"
    login = "Создание сессии для последующей авторизации"
    createReview ="Создание отзыва"
    deleteReview = "Удаление отзыва"
    likeReview = "Реакции (лайк) на чужой отзыв"
    deleteReviewLike = "Удаление реакции на отзыв"
    getChildren = "Запрос своих профилей (у родителей - детей, у ребенка - только самого себя)"
    setActiveChild = "Выбор активного профиля"
    turnOnEANotifications = "Включение уведомлений с напоминанием о внеурочных занятиях"
    turnOffEANotifications = "Выключению уведомлений с напоминанием о внеурочных занятиях"
    turnOnMarksNotifications = "Включение уведомлений о новых оценках"
    turnOffMarksNotifications = "Выключение уведомлений о новых оценках"
    updateFirebase = "Обновление токена firebase (каждый раз при входе)"
    site = "Посещение сайта"
    siteChangelog = "Посещение страницы changelog"
    sitePrivacy = "Посещение страницы с политикой конфиденциальности"
    siteTerms = "Посещение страницы с условиями пользования"
    post = "Открытие школьного поста в приложении"
    addSchoolAdminFrom = "Добавление администратора школы через другого админа"
    deleteSchoolAdminFrom = "Удаление администратора школы через другого админа"
    createAdminStatistics = "Создание отчета со статистикой образовательной организации"
    checkInfoNotifications = "Проверка наличия информационных уведомлений (каждый раз при входе)"
    checkVersion = "Проверка версии приложения (каждый рах при входе)"
    checkNewPosts = "Проверка наличия новых постов, которые пользователь еще не видел"
    checkAccessibleAd = "Проверка наличия и получение доступного рекламного объявления"
    clickAd = "Запись клика на рекламное объявление"
    hideExtracurricularActivity = "Скрытие уведомлений о конкретном внеурочном занятии"
    teacher = "Открытие страницы Помощник учителю"
    teacherRegistration = "Регистрация учителя в Помощнике учителю"
    teacherAuthorization = "Авторизация сессии учителя в Помощнике учителю"
    teacherCreateReport = "создание отчета успеваемости в Помощнике учителю"


class StatisticRepository(SqlAlchemyRepository[Statistic]):
    """репозиторий для работы со статистикой"""

    def __init__(self, queue: AsyncDBQueue):
        super().__init__(queue, Statistic)

    async def add_statistic(self, parent_id: Optional[int], key: Union[StatName, str]):
        """Добавление статистики"""

        await self.create({
            "parent_id": parent_id,
            "key": key.name if isinstance(key, Enum) else key
        })

    async def get_count_unique_users(self, since: datetime) -> int:
        """Получение количества уникальных пользователей, совершивших хотя бы одно действие"""

        statement = select(func.count(func.distinct(Statistic.parent_id))).where(Statistic.created_at > since)

        res = await self.queue.execute(statement)
        return res.scalar_one()

    async def get_group_statistics(self, since: datetime) -> list[tuple[str, int]]:
        """
        Получение все статистики

        :return: список статистики с парами (key, count) - статистика и кол-во совершенных действий
        """

        statement = select(Statistic.key, func.count().label('count')).where(Statistic.created_at > since).group_by(Statistic.key)

        res = await self.queue.execute(statement)
        return res.all()

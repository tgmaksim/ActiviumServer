from typing import Literal, Optional

from sqlalchemy import CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.sqltypes import BigInteger, String, Integer
from sqlalchemy.sql.schema import PrimaryKeyConstraint, Index, ForeignKeyConstraint

from .base_model import BaseModel


__all__ = ['GlobalRating']


class GlobalRating(BaseModel):
    """Модель места в глобальном рейтинге с прошлым баллом"""

    __tablename__ = 'global_ratings'

    child_id: Mapped[int] = mapped_column(
        BigInteger,
        autoincrement=False,
        comment="Идентификатор ребенка"
    )
    name: Mapped[str] = mapped_column(
        String(32),
        comment="Имя обучающегося"
    )
    school_id: Mapped[int] = mapped_column(
        BigInteger,
        comment="Идентификатор образовательной организации"
    )
    avg: Mapped[str] = mapped_column(
        String(8),
        comment="Средний балл по всем предметам"
    )
    last_avg: Mapped[Optional[str]] = mapped_column(
        String(8),
        nullable=True,
        comment="Прошлый средний балл по всем предметам"
    )
    mood: Mapped[Literal["good", "average", "bad", "more"]] = mapped_column(
        String(16),
        comment="Настроение среднего балла в Дневнике.ру"
    )
    last_mood: Mapped[Optional[Literal["good", "average", "bad", "more"]]] = mapped_column(
        String(16),
        nullable=True,
        comment="Настроение прошлого среднего балла в Дневнике.ру"
    )
    school_number: Mapped[int] = mapped_column(
        Integer,
        comment="Порядковый номер ребенка в рейтинге образовательной организации (индекс - начало с 0)"
    )
    last_school_number: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
        comment="Прошлый порядковый номер ребенка в рейтинге образовательной организации (индекс - начало с 0)"
    )
    global_number: Mapped[int] = mapped_column(
        Integer,
        comment="Порядковый номер ребенка в глобальном рейтинге (индекс - начало с 0)"
    )
    last_global_number: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
        comment="Прошлый порядковый номер ребенка в глобальном рейтинге (индекс - начало с 0)"
    )

    __custom_table_args__ = (
        PrimaryKeyConstraint('child_id', name="global_ratings_child_id"),

        Index("global_ratings_school_id_school_number_child_id", 'school_id', 'school_number', 'child_id'),
        Index("global_ratings_global_number_child_id", 'global_number', 'child_id'),

        CheckConstraint(
            "((((last_avg IS NULL) = (last_mood IS NULL)) AND ((last_avg IS NULL) = (last_school_number IS NULL)) "
            "AND ((last_avg IS NULL) = (last_global_number IS NULL))))",
            name="last_rating_data"
        ),

        ForeignKeyConstraint(
            ['child_id'],
            ['children.child_id'],
            onupdate="CASCADE",
            ondelete="CASCADE",
            name="global_ratings_child_id_fkey"
        )
    )

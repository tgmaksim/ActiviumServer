import type {
    MarksOther,
    MarksSubjectRatingResult,
} from "@/api/dnevnik";

/**
 * Представление ученика в рейтинговом списке.
 *
 * isOldMark и isRatingUp добавляются для отображения
 * предыдущего места, а не приходят внутри MarksOther.
 */
export type RatingPerson = MarksOther & {
    isOldMark?: boolean;
    isRatingUp?: boolean | null;
    isEllipsis?: boolean;
};

/**
 * Формирует список предметного рейтинга.
 *
 * Предыдущее место вставляется в ту же позицию,
 * что и в Android: после последнего места,
 * которое не выше предыдущего.
 */
/**
 * Формирует список участников рейтинга.
 *
 * Предыдущее место и текущее место пользователя
 * вставляются аналогично Android.
 */
export function getSubjectRatingPeople(
    data: MarksSubjectRatingResult,
): RatingPerson[] {
    const people: RatingPerson[] = [...data.rating];

    const lastTopNumber = data.rating
        .map(person => person.number)
        .filter((number): number is number => number !== null)
        .reduce<number | null>(
            (max, number) => max === null
                ? number
                : Math.max(max, number),
            null,
        );

    const oldMark = data.oldMark?.number !== null
        ? data.oldMark
        : null;

    const unrankedPosition = data.unrankedPosition;

    // Прошлое место, если оно входит в отображаемую часть рейтинга.
    const oldMarkInTop = oldMark !== null &&
        lastTopNumber !== null &&
        oldMark.number! <= lastTopNumber;

    if (oldMarkInTop) {
        let insertIndex = -1;

        for (let index = 0; index < people.length; index++) {
            const number = people[index].number;

            if (
                number !== null &&
                oldMark.number! >= number
            ) {
                insertIndex = index;
            }
        }

        if (insertIndex !== -1) {
            people.splice(insertIndex + 1, 0, {
                ...oldMark,
                isOldMark: true,
                isRatingUp: data.isRatingUp,
            });
        }
    }

    if (unrankedPosition !== null) {
        // Разделитель между топом и остальными участниками.
        people.push({
            classId: 0xF,
            number: null,
            name: "…",
            personKey: null,
            isHighlighting: null,
            marks: [],
            isEllipsis: true,
        });

        const currentPosition: RatingPerson = {
            ...unrankedPosition,
        };

        if (oldMark !== null && !oldMarkInTop) {
            const previousPosition: RatingPerson = {
                ...oldMark,
                isOldMark: true,
                isRatingUp: data.isRatingUp,
            };

            if (
                unrankedPosition.number !== null &&
                oldMark.number! < unrankedPosition.number
            ) {
                people.push(previousPosition);
                people.push(currentPosition);
            } else {
                people.push(currentPosition);
                people.push(previousPosition);
            }
        } else {
            people.push(currentPosition);
        }
    }

    return people;
}
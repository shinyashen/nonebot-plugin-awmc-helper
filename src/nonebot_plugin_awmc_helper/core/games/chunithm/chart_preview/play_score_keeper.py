"""落雪 ``chart/sweep/score.ts`` 的实时 score/combo/gauge/counts。"""

from __future__ import annotations

from dataclasses import dataclass

from .play_chart import PlayScore, PlayRecord

SCORE_SCALE = 1010000
COMBO_LIMIT = 99999
PERCENT = 0.01
EMPTY_GAUGE_INCREMENT = 0.0001
GAUGE_CAPACITY = 12000.0
GRADE_GAUGE_GAIN = (0, 10, 80, 100, 100)
GRADE_WEIGHT = (0, 50, 100, 101, 101)
CATEGORY_WEIGHT = 100
CATEGORIES = 5
GRADES = 5
FULL_GRADE = 3
TYPE_CATEGORY = (0, 1, 2, 3, 0, 3, 4, 3, 3, 3, 3, 0, 3)
TYPE_GAUGE_KIND = (0, 1, 2, 3, 4, 5, 6, 7, 5, 7, 7, 8, 7)
GAUGE_KIND_WEIGHT = (100, 50, 50, 100, 100, 100, 100, 100, 100)
TYPES = len(TYPE_CATEGORY)


def _u32(value: int) -> int:
    return value & 0xFFFFFFFF


@dataclass(frozen=True, slots=True)
class ScoreValues:
    score: int
    combo: int
    gauge: float
    counts: tuple[int, int, int, int]


def _judgment_counts(score: PlayScore) -> list[int]:
    counts = [0] * TYPES

    def add(index: int, count: int) -> None:
        counts[index] = _u32(counts[index] + count)

    def flagged(ticks) -> int:
        return sum(1 for tick in ticks if tick.judged)

    for record in score.records:
        type_code = record.type_code
        if type_code in {0, 3, 4, 6, 11}:
            add(type_code, 1)
        elif type_code in {1, 2}:
            add(4 if record.flag_8c != 0 else 0, 1)
            add(type_code, flagged(record.primary_ticks))
        elif type_code == 9:
            add(9, len(record.samples))
        attached = record.secondary_type
        if attached == 3:
            add(3, 1)
        elif attached == 5:
            add(3, 1)
            add(5, flagged(record.secondary_ticks))
            add(
                7,
                len(record.secondary_joints) + int(record.flag_24 != 0),
            )
        elif attached == 8:
            add(3, 1)
            add(8, flagged(record.secondary_ticks))
            add(
                8,
                sum(1 for joint in record.secondary_joints if joint.flag != 0),
            )
    return counts


def _judgment_type(record: PlayRecord, part: int, phase: int) -> int:
    if part == 2:
        return 3
    type_code = record.type_code
    if type_code in {1, 2}:
        return (4 if record.flag_8c != 0 else 0) if phase == 0 else type_code
    if type_code in {0, 4, 6, 9, 11}:
        return type_code
    raise ValueError(f"A judgment on a record of type {type_code}")


class ScoreKeeper:
    """逐 judgment 复刻 ``createScoreKeeper`` 的可变累计器。"""

    def __init__(self, score: PlayScore) -> None:
        self._score = score
        counts = _judgment_counts(score)
        per_category = [0] * CATEGORIES
        for index, count in enumerate(counts):
            category = TYPE_CATEGORY[index]
            per_category[category] = _u32(per_category[category] + count)

        def weight(grade: int) -> int:
            return _u32(CATEGORY_WEIGHT * GRADE_WEIGHT[grade])

        denominator = 0
        for category in range(CATEGORIES):
            denominator = _u32(
                denominator + _u32(weight(FULL_GRADE) * per_category[category])
            )
        self._denominator = denominator
        self._scaled = self._make_scaled(denominator)

        per_kind = [0] * len(GAUGE_KIND_WEIGHT)
        for index, count in enumerate(counts):
            kind = TYPE_GAUGE_KIND[index]
            per_kind[kind] = _u32(per_kind[kind] + count)
        gauge_weights = 0.0
        for kind, count in enumerate(per_kind):
            gauge_weights = GAUGE_KIND_WEIGHT[kind] * PERCENT * count + gauge_weights
        if gauge_weights == 0:
            raise ValueError("A finite gauge share is required")
        self._per_weight = GAUGE_CAPACITY / gauge_weights

        self._graded = [[0] * GRADES for _ in range(CATEGORIES)]
        self._weighted = [0] * CATEGORIES
        self._combo = 0
        self._gauge = 0.0
        self._gauge_empty = True

    @staticmethod
    def _make_scaled(denominator: int):
        def scaled(value: int, ceiling: bool = False) -> int:
            numerator = value * SCORE_SCALE
            if denominator != 0:
                if ceiling:
                    numerator += denominator - 1
                numerator //= denominator
            return numerator & 0xFFFFFFFF

        return scaled

    def judge(
        self,
        record: int,
        part: int,
        phase: int,
        grade: int,
    ) -> ScoreValues:
        if type(grade) is not int or not 0 <= grade < GRADES:
            raise ValueError(f"Judgment of record {record} has grade {grade}")
        row = self._score.records[record]
        type_code = _judgment_type(row, part, phase)
        category = TYPE_CATEGORY[type_code]
        counted = self._graded[category]
        score = 0
        if counted[grade] != 0xFFFFFFFF:
            counted[grade] += 1
            value = 0
            for current_grade in range(GRADES):
                value = _u32(
                    value
                    + _u32(
                        GRADE_WEIGHT[current_grade]
                        * CATEGORY_WEIGHT
                        * counted[current_grade]
                    )
                )
            self._weighted[category] = value
            total = 0
            for current_category in range(CATEGORIES):
                total = _u32(total + self._weighted[current_category])
            score = self._scaled(total)
        if grade == 0:
            self._combo = 0
        else:
            self._combo = min(
                0xFFFFFFFF if self._combo >= 0xFFFFFFFE else self._combo + 1,
                COMBO_LIMIT,
            )
        share = (
            GAUGE_KIND_WEIGHT[TYPE_GAUGE_KIND[type_code]] * PERCENT * self._per_weight
        )
        gauge = self._gauge + GRADE_GAUGE_GAIN[grade] * share * PERCENT
        if self._gauge_empty and gauge > 0:
            self._gauge_empty = False
            gauge += EMPTY_GAUGE_INCREMENT
        gauge = max(0.0, min(GAUGE_CAPACITY, gauge))
        if gauge <= 0:
            self._gauge_empty = True
        self._gauge = gauge

        def grade_sum(grade_index: int) -> int:
            total = 0
            for row_values in self._graded:
                total = _u32(total + row_values[grade_index])
            return total

        counts = (
            _u32(grade_sum(4) + grade_sum(3)),
            grade_sum(2),
            grade_sum(1),
            grade_sum(0),
        )
        return ScoreValues(
            score=score,
            combo=self._combo,
            gauge=self._gauge,
            counts=counts,
        )


def create_score_keeper(score: PlayScore) -> ScoreKeeper:
    return ScoreKeeper(score)


__all__ = [
    "ScoreKeeper",
    "ScoreValues",
    "create_score_keeper",
]

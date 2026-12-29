"""Тексты интерфейса, склонения и вид иконки."""

from dataclasses import dataclass
from datetime import date, datetime, tzinfo

from PySide6.QtCore import QDate, QLocale

from sit_tracker.controller import Status
from sit_tracker.journal import DayTotals, WellbeingAnswer
from sit_tracker.presence import Check, Reason, State
from sit_tracker.settings import Mode

APP_NAME = "Учёт сидения"

MODE_NAMES = {
    Mode.SOFT: "Мягко",
    Mode.ESCALATING: "По нарастающей",
    Mode.HARD: "Жёстко",
}

_CHECK_ANSWERS = {
    Check.PERSON: "Вижу человека",
    Check.EMPTY: "Никого не вижу",
    Check.BUSY: "Камера занята другой программой",
    Check.UNAVAILABLE: "Камера недоступна или слишком темно",
}

REASON_NAMES = {
    Reason.LEFT: "Вы отошли",
    Reason.RETURNED: "Вы вернулись",
    Reason.RETURNED_CAMERA: "Камера увидела, что вы вернулись",
    Reason.SLEEP: "Компьютер спал",
    Reason.NO_INPUT: "Долго не было мыши и клавиатуры",
    Reason.CAMERA_FAULT: "Камера не работала",
    Reason.PAUSE: "Началась пауза",
    Reason.RESUME: "Пауза закончилась",
    Reason.QUIT: "Вы вышли из программы",
    Reason.CRASH: "Программа прервалась",
}
"""Чем закончился период."""

GREEN = "#2e8b57"
YELLOW = "#f2b705"
RED = "#d93025"
GRAY = "#6b7079"

_CLOSE_TO_LIMIT = 0.7
"""Доля порога, с которой иконка желтеет."""


@dataclass(frozen=True)
class IconSpec:
    """Вид иконки в трее."""

    text: str
    color: str
    """Цвет фона, #rrggbb."""
    badge: bool
    """Знак неисправности."""


def describe_error(error: Exception) -> str:
    """Текст ошибки для человека: в тексте OSError Python удваивает обратные черты пути."""
    return str(error).replace("\\\\", "\\")


def icon_spec(s: Status) -> IconSpec:
    """Вид иконки для состояния программы: цвет показывает, как близок порог."""
    match s.state:
        case State.SITTING:
            text, color = str(s.minutes), _sitting_color(s)
        case State.AWAY:
            text, color = "–", GRAY
        case State.PAUSED:
            text, color = "II", GRAY
    return IconSpec(text, color, badge=s.fault)


def _sitting_color(s: Status) -> str:
    if _is_limit_reached(s):
        return RED
    return YELLOW if s.minutes / s.limit_min >= _CLOSE_TO_LIMIT else GREEN


def _is_limit_reached(s: Status) -> bool:
    """Пора ли встать: с этого момента иконка красная и меню говорит об этом словами."""
    return s.minutes >= s.limit_min


def state_text(s: Status, tz: tzinfo | None) -> str:
    """Что сейчас значит иконка, словами; tz — пояс времени, None — пояс системы."""
    match s.state:
        case State.SITTING:
            limit = number_text(s.limit_min)
            rest = f", пора встать (порог {limit})" if _is_limit_reached(s) else f" из {limit}"
            return f"Сидите без перерыва: {s.minutes} мин{rest}"
        case State.AWAY:
            return "Вы отошли"
        case State.PAUSED if s.paused_until is None:
            return "Пауза до включения"
        case State.PAUSED:
            return f"Пауза до {datetime.fromtimestamp(s.paused_until, tz):%H:%M}"


def today_text(seconds: float, stood: int) -> str:
    """Итог за сегодня: сколько человек сидел и сколько раз вставал."""
    return f"Сегодня: {_totals_text(seconds, stood)}"


def day_totals_text(totals: DayTotals) -> str:
    """Итог дня в журнале."""
    return f"Сидели {_totals_text(totals.sat_s, totals.stood)}"


def _totals_text(seconds: float, stood: int) -> str:
    return f"{_hours_text(seconds)}, вставали {stood} {_agree(stood, 'раз', 'раза', 'раз')}"


def period_duration_text(seconds: float) -> str:
    """Длительность в полных минутах: «1 ч 15 мин», «25 мин», «меньше минуты»."""
    return _hours_text(seconds) if seconds >= 60 else "меньше минуты"


def _hours_text(seconds: float) -> str:
    hours, minutes = divmod(int(seconds // 60), 60)
    return f"{hours} ч {minutes} мин" if hours else f"{minutes} мин"


def wellbeing_text(answer: WellbeingAnswer) -> str:
    """Оценки из ответа на вечерний вопрос."""
    return f"Боль от 0 до 10: спина {answer.back}, шея {answer.neck}, голова {answer.head}"


def day_text(day: date) -> str:
    """День недели и дата: «Понедельник, 28 декабря 2026»."""
    russian = QLocale(QLocale.Language.Russian)
    date_text = russian.toString(QDate(day.year, day.month, day.day), "dddd, d MMMM yyyy")
    return date_text.capitalize()


def reminder_text(minutes: int) -> str:
    """Предупреждение о сидении длиной minutes."""
    return f"Вы сидите {_minutes_text(minutes)}. Встаньте"


def snooze_text(minutes: float) -> str:
    """Подпись кнопки, которая откладывает предупреждение на minutes."""
    return f"Ещё {_minutes_text(minutes)}"


def check_text(check: Check, seconds: float) -> str:
    """Ответ проверки камерой и сколько она длилась."""
    return f"{_CHECK_ANSWERS[check]} ({_with_comma(f'{seconds:.1f}')} с)"


def number_text(value: float) -> str:
    """Число без лишних нулей, с запятой перед дробной частью."""
    return _with_comma(f"{value:g}")


def _with_comma(number: str) -> str:
    return number.replace(".", ",")


def _minutes_text(minutes: float) -> str:
    """Минуты в винительном падеже: «31 минуту», «2,5 минуты»."""
    return f"{number_text(minutes)} {_agree(minutes, 'минуту', 'минуты', 'минут')}"


def _agree(number: float, one: str, few: str, many: str) -> str:
    """Форма слова, согласованная с числом: «1 минуту», «2 минуты», «5 минут»."""
    if number != int(number):
        return few
    if 11 <= number % 100 <= 14:
        return many
    match number % 10:
        case 1:
            return one
        case 2 | 3 | 4:
            return few
        case _:
            return many

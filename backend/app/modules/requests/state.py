"""Жизненный цикл заявки.

    new ──► accepted ──► in_progress ──► done
     │  └──────────────┴─────────────────▲        (персонал может «перепрыгнуть» вперёд:
     │                                            полотенца приносят сразу, без «принято»)
     └──► cancelled ◄── accepted, in_progress     (персонал)
          cancelled ◄── new, accepted             (гость — пока в работу не взяли)

done и cancelled — конечные. Переход в текущий же статус — не ошибка, а no-op:
повтор запроса (двойной клик, ретрай после таймаута) ничего не меняет и не пишет событие.
"""

from app.core.errors import AppError
from app.modules.requests.models import RequestStatus

S = RequestStatus

STAFF_TRANSITIONS: dict[RequestStatus, frozenset[RequestStatus]] = {
    S.NEW: frozenset({S.ACCEPTED, S.IN_PROGRESS, S.DONE, S.CANCELLED}),
    S.ACCEPTED: frozenset({S.IN_PROGRESS, S.DONE, S.CANCELLED}),
    S.IN_PROGRESS: frozenset({S.DONE, S.CANCELLED}),
    S.DONE: frozenset(),
    S.CANCELLED: frozenset(),
}

GUEST_TRANSITIONS: dict[RequestStatus, frozenset[RequestStatus]] = {
    S.NEW: frozenset({S.CANCELLED}),
    S.ACCEPTED: frozenset({S.CANCELLED}),
    S.IN_PROGRESS: frozenset(),
    S.DONE: frozenset(),
    S.CANCELLED: frozenset(),
}

# Кто взял заявку в работу — тот и исполнитель (если не назначен раньше).
ASSIGNING_STATUSES = frozenset({S.ACCEPTED, S.IN_PROGRESS, S.DONE})


class InvalidTransition(AppError):
    status_code = 409
    code = "invalid_transition"
    message = "This status change is not allowed"


def check_transition(
    table: dict[RequestStatus, frozenset[RequestStatus]],
    current: RequestStatus,
    target: RequestStatus,
) -> bool:
    """True — нужен переход; False — no-op (уже в целевом статусе). Иначе InvalidTransition."""
    if current == target:
        return False
    allowed = table[current]
    if target not in allowed:
        raise InvalidTransition(
            details={
                "from": current.value,
                "to": target.value,
                "allowed": sorted(status.value for status in allowed),
            }
        )
    return True

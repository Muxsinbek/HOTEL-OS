from uuid import UUID

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.hotels.models import Hotel


async def allocate_request_number(session: AsyncSession, hotel_id: UUID) -> int:
    """Следующий человекочитаемый номер заявки отеля («Заявка #42»).

    UPDATE ... RETURNING берёт row lock на строку отеля до конца транзакции:
    параллельные заявки одного отеля получают номера по очереди, без гонок,
    а откат транзакции откатывает и счётчик — номера идут без дыр.
    Для потока заявок одной гостиницы такая сериализация незаметна.
    """
    stmt = (
        update(Hotel)
        .where(Hotel.id == hotel_id)
        .values(last_request_number=Hotel.last_request_number + 1)
        .returning(Hotel.last_request_number)
        .execution_options(synchronize_session=False)
    )
    return (await session.execute(stmt)).scalar_one()

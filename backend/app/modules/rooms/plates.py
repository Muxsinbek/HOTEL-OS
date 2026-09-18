"""PDF с QR-табличками для печати: A4, 4 таблички A6 на лист, пунктир для резки."""

import io
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import Color, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from app.core.config import settings

FONT = "HotelOS-Regular"
FONT_BOLD = "HotelOS-Bold"
GRAY = Color(0.35, 0.35, 0.35)
CUT_LINE = Color(0.75, 0.75, 0.75)

COLUMNS, ROWS = 2, 2
PLATES_PER_PAGE = COLUMNS * ROWS
QR_SIZE = 62 * mm

ROOM_LABEL = "Room · Номер · Xona"
INSTRUCTIONS = (
    "Scan to order a taxi, housekeeping or contact reception",
    "Отсканируйте: такси, уборка, связь с ресепшеном",
    "Skanerlang: taksi, tozalash, qabulxona bilan aloqa",
)


@dataclass(frozen=True, slots=True)
class Plate:
    room_number: str
    url: str


@lru_cache(maxsize=1)
def _register_fonts() -> None:
    # Встроенные шрифты PDF не умеют кириллицу — нужен TTF.
    pdfmetrics.registerFont(TTFont(FONT, settings.pdf_font_regular))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, settings.pdf_font_bold))


def _centered(canvas: Canvas, text: str, x: float, y: float, font: str, size: float) -> None:
    canvas.setFont(font, size)
    canvas.drawCentredString(x, y, text)


def _draw_qr(canvas: Canvas, value: str, x: float, y: float, size: float) -> None:
    widget = QrCodeWidget(value, barLevel="M")
    left, bottom, right, top = widget.getBounds()
    width, height = right - left, top - bottom
    drawing = Drawing(size, size, transform=[size / width, 0, 0, size / height, 0, 0])
    drawing.add(widget)
    renderPDF.draw(drawing, canvas, x, y)


def _draw_plate(
    canvas: Canvas, hotel_name: str, plate: Plate, x: float, y: float, w: float, h: float
) -> None:
    cx = x + w / 2
    top = y + h

    canvas.setStrokeColor(CUT_LINE)
    canvas.setDash(3, 3)
    canvas.rect(x, y, w, h)
    canvas.setDash()

    canvas.setFillColor(black)
    _centered(canvas, hotel_name, cx, top - 14 * mm, FONT_BOLD, 11)
    canvas.setFillColor(GRAY)
    _centered(canvas, ROOM_LABEL, cx, top - 21 * mm, FONT, 8)
    canvas.setFillColor(black)
    _centered(canvas, plate.room_number, cx, top - 36 * mm, FONT_BOLD, 34)

    qr_y = top - 40 * mm - QR_SIZE
    _draw_qr(canvas, plate.url, cx - QR_SIZE / 2, qr_y, QR_SIZE)

    text_y = qr_y - 6 * mm
    for line in INSTRUCTIONS:
        for part in simpleSplit(line, FONT, 7.5, w - 14 * mm):
            _centered(canvas, part, cx, text_y, FONT, 7.5)
            text_y -= 3.6 * mm

    canvas.setFillColor(GRAY)
    _centered(canvas, plate.url, cx, y + 6 * mm, FONT, 6)


def render_plates(hotel_name: str, plates: Sequence[Plate]) -> bytes:
    """Синхронный рендер (CPU): из async-кода вызывать через asyncio.to_thread."""
    if not plates:
        raise ValueError("nothing to render")
    _register_fonts()
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=A4)
    canvas.setTitle(f"{hotel_name} — QR")
    canvas.setAuthor("HotelOS")

    page_w, page_h = A4
    cell_w, cell_h = page_w / COLUMNS, page_h / ROWS
    for index, plate in enumerate(plates):
        slot = index % PLATES_PER_PAGE
        if index and slot == 0:
            canvas.showPage()
        column, row = slot % COLUMNS, slot // COLUMNS
        _draw_plate(
            canvas, hotel_name, plate,
            column * cell_w, page_h - (row + 1) * cell_h, cell_w, cell_h,
        )
    canvas.save()
    return buffer.getvalue()

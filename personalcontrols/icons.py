from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

COLOURS = {"green": "#27ae60", "amber": "#f67400", "grey": "#9aa0a5"}
GRID = 22
BAR_TOPS = (4, 9, 14)
OUTLINE = 1.5


def tray_icon(state: str) -> QIcon:
    """Three stacked bars: filled for "green" and "amber", hollow for "grey"."""
    icon = QIcon()
    for size in (GRID, GRID * 2):
        icon.addPixmap(_draw(state, size))
    return icon


def _draw(state: str, size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / GRID, size / GRID)
    colour = QColor(COLOURS[state])
    for top in BAR_TOPS:
        bar = QRectF(3, top, 16, 4)
        radius = 1.5
        if state == "grey":
            # A pen straddles its path: inset it so the outline stays inside the bar.
            inset = OUTLINE / 2
            bar.adjust(inset, inset, -inset, -inset)
            radius -= inset
            painter.setPen(QPen(colour, OUTLINE))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
        painter.drawRoundedRect(bar, radius, radius)
    painter.end()
    return pixmap

"""Layouts that adapt to the window: wrapping toolbars, reflowing card grids, panels that stack when narrow."""
import re
from typing import Any

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QBoxLayout, QLayout, QLayoutItem, QSizePolicy, QSplitter, QWidget, QWidgetItem)

SETTINGS = ("Fleet Manager Pro", "Desktop")  # QSettings scope for per-user window preferences
TEXT_SIZES = {"Small": 0.9, "Normal": 1.0, "Large": 1.15, "Extra large": 1.3}


def scaled_style(style: str, factor: float) -> str:
    """Scale every 'Npt' font size in a Qt stylesheet (for the View > Text size setting)."""
    if abs(factor - 1.0) < 1e-3:
        return style
    return re.sub(r"(\d+(?:\.\d+)?)pt", lambda m: f"{float(m.group(1)) * factor:.1f}pt", style)


def apply_text_size(name: str) -> None:
    """Apply a View > Text size choice to the whole application (stylesheet point sizes scale with it)."""
    from PySide6.QtWidgets import QApplication
    from ..config import STYLE
    app = QApplication.instance()
    if app is not None:
        app.setStyleSheet(scaled_style(STYLE, TEXT_SIZES.get(name, 1.0)))


def fit_to_screen(widget: QWidget, width: int, height: int) -> None:
    """Resize a dialog to the preferred size, but never larger than ~92% of the screen it opens on."""
    screen = (widget.screen() if widget.screen() else QGuiApplication.primaryScreen()).availableGeometry()
    widget.resize(min(width, int(screen.width() * 0.92)), min(height, int(screen.height() * 0.9)))


class FlowLayout(QLayout):
    """Toolbar row that wraps onto more lines instead of clipping buttons on small screens.

    Drop-in for a QHBoxLayout toolbar: addWidget(w, stretch) / addStretch() / addSpacing() work; widgets added with
    stretch (or an Expanding horizontal size policy) share the spare width of their line.
    """

    def __init__(self, parent: QWidget | None = None, spacing: int = 8) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._stretch: dict[int, int] = {}
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    # QHBoxLayout-compatible helpers
    def addWidget(self, w: QWidget, stretch: int = 0, alignment: Any = None) -> None:  # noqa: N802
        if stretch:
            self._stretch[id(w)] = stretch
        super().addWidget(w)

    def insertWidget(self, index: int, w: QWidget, stretch: int = 0) -> None:  # noqa: N802
        self.addChildWidget(w)
        self._items.insert(index if index >= 0 else len(self._items), QWidgetItem(w))
        if stretch:
            self._stretch[id(w)] = stretch
        self.invalidate()

    def addStretch(self, stretch: int = 0) -> None:  # noqa: N802 - wrapping rows have no fixed stretch
        pass

    def addSpacing(self, size: int) -> None:  # noqa: N802
        pass

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i: int) -> QLayoutItem | None:  # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i: int) -> QLayoutItem | None:  # noqa: N802
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for it in self._items:
            if not (it.widget() and it.widget().isHidden()):
                size = size.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _grows(self, it: QLayoutItem) -> bool:
        w = it.widget()
        return bool(w) and (id(w) in self._stretch
                            or w.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding)

    def _do_layout(self, rect: QRect, test: bool) -> int:
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        gap = self.spacing()
        items = [it for it in self._items if not (it.widget() and it.widget().isHidden())]
        rows: list[list[QLayoutItem]] = []
        row: list[QLayoutItem] = []
        used = 0
        for it in items:  # break into lines using each item's preferred width
            w = min(max(it.sizeHint().width(), it.minimumSize().width()), area.width())
            if row and used + gap + w > area.width():
                rows.append(row)
                row, used = [], 0
            used += (gap if row else 0) + w
            row.append(it)
        if row:
            rows.append(row)
        y = area.y()
        for row in rows:
            widths = [min(max(it.sizeHint().width(), it.minimumSize().width()), area.width()) for it in row]
            spare = area.width() - sum(widths) - gap * (len(row) - 1)
            growers = [i for i, it in enumerate(row) if self._grows(it)]
            if spare > 0 and growers:
                for i in growers:
                    widths[i] += spare // len(growers)
            height = max(it.sizeHint().height() for it in row)
            x = area.x()
            for it, w in zip(row, widths):
                if not test:
                    h = it.sizeHint().height()
                    it.setGeometry(QRect(QPoint(x, y + (height - h) // 2), QSize(w, h)))
                x += w + gap
            y += height + gap
        return y - gap - rect.y() + m.bottom() if rows else 0


class ResponsiveGrid(QWidget):
    """Grid that picks its column count from the available width (e.g. 5 KPI cards -> 5, 3, 2 or 1 per row)."""

    def __init__(self, min_item_width: int = 210, max_columns: int = 6, spacing: int = 12) -> None:
        super().__init__()
        from PySide6.QtWidgets import QGridLayout
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(spacing)
        self.min_item_width, self.max_columns = min_item_width, max_columns
        self.items: list[QWidget] = []
        self._cols = 0

    def add(self, w: QWidget) -> None:
        self.items.append(w)
        self._relayout(force=True)

    def _columns(self) -> int:
        width = max(self.width(), 1)
        fit = max(1, (width + self.grid.spacing()) // (self.min_item_width + self.grid.spacing()))
        n = min(self.max_columns, len(self.items) or 1, fit)
        while n > 1 and len(self.items) % n and len(self.items) % n < n / 2 and n - 1 >= 2:
            n -= 1  # avoid a lonely last row (5 cards -> 3+2 rather than 4+1)
        return n

    def _relayout(self, force: bool = False) -> None:
        cols = self._columns()
        if cols == self._cols and not force:
            return
        self._cols = cols
        for w in self.items:
            self.grid.removeWidget(w)
        for c in range(self.grid.columnCount()):
            self.grid.setColumnStretch(c, 0)
        for i, w in enumerate(self.items):
            self.grid.addWidget(w, i // cols, i % cols)
        for c in range(cols):
            self.grid.setColumnStretch(c, 1)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()


class AdaptiveBox(QWidget):
    """Children side by side when wide, stacked when narrower than `breakpoint` pixels."""

    def __init__(self, breakpoint: int = 1000, spacing: int = 12) -> None:
        super().__init__()
        self.breakpoint = breakpoint
        self.box = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(spacing)

    def add(self, w: QWidget, stretch: int = 1) -> None:
        self.box.addWidget(w, stretch)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        d = (QBoxLayout.Direction.LeftToRight if self.width() >= self.breakpoint
             else QBoxLayout.Direction.TopToBottom)
        if self.box.direction() != d:
            self.box.setDirection(d)


class AdaptiveSplitter(QSplitter):
    """Splitter that turns vertical (list above details) on narrow windows."""

    def __init__(self, breakpoint: int = 1050) -> None:
        super().__init__(Qt.Orientation.Horizontal)
        self.breakpoint = breakpoint

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        o = Qt.Orientation.Horizontal if self.width() >= self.breakpoint else Qt.Orientation.Vertical
        if self.orientation() != o:
            self.setOrientation(o)
            total = self.width() if o == Qt.Orientation.Horizontal else self.height()
            self.setSizes([int(total * 0.55), int(total * 0.45)])

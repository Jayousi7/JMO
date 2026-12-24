"""The bar at the top middle of the screen. It hides itself like an auto-hiding taskbar."""

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QRect,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QCursor, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from jmo.ui.theme import icon, style_sheet

WIDTH = 560
TABS = ("Chat", "Tasks", "Notes", "Alarms")  # behind the list button, with Settings
PAGE_HEIGHT = 400  # unless the page has a wanted_height()
TABS_HEIGHT = 40
BAR_HEIGHT = 88
HANDLE = QSize(150, 7)
OPEN_DELAY, CLOSE_DELAY = 180, 600  # ms


class TopBar(QWidget):
    submitted = Signal(str)
    typed = Signal(str)
    page_shown = Signal(str)
    slid_open = Signal()
    slid_shut = Signal()

    def __init__(self, pages: dict[str, QWidget], hover: bool = True):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("JMO")
        self.pages, self.hover = pages, hover
        self.opened, self.page, self.blocked = False, "", False
        self.called = self.reached = False  # opened on purpose; and it got the keyboard
        self.last_list = "Tasks"
        self.resume = lambda: ""  # the page to show when the bar opens
        self.hold = lambda: False  # the desk says when hiding would be wrong
        self.handle = QWidget(self, objectName="handle")
        self.handle.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.handle.resize(HANDLE)

        self.card = QWidget(self, objectName="card")
        self.card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.face = QLabel()
        self.quick = QLineEdit(objectName="quick", clearButtonEnabled=True,
                               placeholderText="Ask me, or tell me what to do")
        self.quick.textChanged.connect(self.typed)
        self.quick.returnPressed.connect(lambda: self.submitted.emit(self.quick.text()))
        self.more = self._nav("Pages")
        self.more.clicked.connect(lambda on: self.show_page(self.last_list if on else ""))
        self.status = QLabel(objectName="hint")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.navs: dict[str, QPushButton] = {}
        self.tabs = QWidget()
        nav = QHBoxLayout(self.tabs)
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(4)
        for name in (*(t for t in TABS if t in pages), "Settings"):
            b = self._nav(name)
            b.clicked.connect(lambda _=False, n=name: self.show_page(n))
            self.navs[name] = b
            if name in TABS:
                b.setText(name)
            else:
                nav.addStretch()
            nav.addWidget(b)
        self.tabs.hide()
        top = QHBoxLayout()
        top.addWidget(self.face)
        middle = QVBoxLayout()
        middle.setSpacing(3)
        middle.addWidget(self.quick)
        middle.addWidget(self.status)
        top.addLayout(middle, 1)
        top.addWidget(self.more)
        self.stack = QStackedWidget()
        for page in pages.values():
            self.stack.addWidget(page)
        self.stack.hide()
        box = QVBoxLayout(self.card)
        box.setContentsMargins(14, 10, 14, 10)
        box.addLayout(top)
        box.addWidget(self.tabs)
        box.addWidget(self.stack, 1)

        self.wait = QTimer(self, singleShot=True)
        self.wait.timeout.connect(self._decide)
        self.slide = QVariantAnimation(self, duration=170,
                                       easingCurve=QEasingCurve.Type.OutCubic)
        self.slide.valueChanged.connect(self._place)
        self.slide.finished.connect(self._settled)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self).activated.connect(self.close_bar)
        self.card.hide()

    def _nav(self, name: str) -> QPushButton:
        b = QPushButton(objectName="nav", checkable=True, toolTip=name, autoDefault=False)
        b.setAccessibleName(name)
        b.setFocusPolicy(Qt.FocusPolicy.TabFocus)  # a click leaves the typing where it was
        b.setIconSize(QSize(32, 32) if name == "Pages" else QSize(24, 24))
        return b

    def apply_theme(self, skin) -> None:
        self.setStyleSheet(style_sheet(skin))
        self.setWindowIcon(skin.icon())
        self.face.setPixmap(skin.icon().pixmap(48, 48))
        self.more.setIcon(icon("tasks", skin))
        self.navs["Settings"].setIcon(icon("settings", skin))

    # Geometry: the window sits at the top edge and only its height changes, so it never
    # slides onto a monitor above this one.
    def _area(self) -> QRect:
        screen = self.screen() if self.opened else QGuiApplication.primaryScreen()
        return (screen or QGuiApplication.primaryScreen()).availableGeometry()

    def full_height(self) -> int:
        bar = self.card.layout().sizeHint().height()
        if self.page:
            wanted = getattr(self.pages[self.page], "wanted_height", lambda: PAGE_HEIGHT)
            bar = BAR_HEIGHT + wanted() + (0 if self.tabs.isHidden() else TABS_HEIGHT)
        return min(bar, self._area().height() - 20)

    def _place(self, height) -> None:
        area, full = self._area(), self.full_height()
        width = min(WIDTH, area.width())
        self.setGeometry(area.center().x() - width // 2, area.top(), width, max(1, int(height)))
        self.card.setGeometry(0, int(height) - full, width, full)

    def _to_handle(self) -> None:
        self.card.hide()
        self.handle.show()
        area = self._area()
        self.setGeometry(QRect(QPoint(area.center().x() - HANDLE.width() // 2, area.top()),
                               HANDLE))
        self.setVisible(self.hover and not self.blocked)

    def start(self) -> None:
        self._to_handle()

    def set_hover(self, on: bool) -> None:
        self.hover = on
        if not self.opened:
            self._to_handle()

    def set_blocked(self, blocked: bool) -> None:
        """Keep the handle off full-screen games and videos."""
        if blocked != self.blocked:
            self.blocked = blocked
            if not self.opened:
                self._to_handle()

    # Opening and closing
    def _animate(self, start: int, end: int) -> None:
        self.slide.stop()
        self.slide.setStartValue(start)
        self.slide.setEndValue(end)
        self.slide.start()

    def open_bar(self, page: str | None = None, focus: bool = True) -> None:
        """Slide down. page: a name to show, "" for the bar alone, None to leave it."""
        self.wait.stop()
        if page is not None:
            self.show_page(page)
        if not self.opened:
            self.opened = True
            self.handle.hide()
            self._place(1)
            self.card.show()
            self.show()
            self._animate(1, self.full_height())
            self.slid_open.emit()
        self.raise_()
        if focus:
            self.called, self.reached = True, self.isActiveWindow()
            self.activateWindow()
            if self.page in ("", "Chat"):
                self.quick.setFocus()

    def call(self) -> None:
        """The global shortcut: open ready to type, or close if it already is."""
        waiting = self.called and not self.reached  # the system refused it the keyboard
        if self.opened and (self.isActiveWindow() or waiting):
            self.close_bar()
        else:
            self.open_bar(None if self.opened else self.resume())

    def close_bar(self) -> None:
        self.wait.stop()
        self.called = False
        if self.opened:
            self.opened = False
            self._animate(self.height(), 1)

    def _settled(self) -> None:
        if not self.opened:
            self.show_page("")
            self._to_handle()
            self.slid_shut.emit()

    def show_page(self, name: str) -> None:
        if self.page and self.page != name:
            self.pages[self.page].leave()
        self.page = name
        for n, b in self.navs.items():
            b.setChecked(n == name)
        listed = bool(name) and name != "Commands"
        if name in TABS:
            self.last_list = name
        self.more.setChecked(listed)
        self.tabs.setVisible(listed)
        self.stack.setVisible(bool(name))
        if name:
            self.pages[name].refresh()
            self.stack.setCurrentWidget(self.pages[name])
            self.page_shown.emit(name)
        if self.opened:
            self._animate(self.height(), self.full_height())

    def fit_page(self) -> None:
        """The page wants another height, for example because the chat grew."""
        if self.opened and self.slide.endValue() != self.full_height():
            self._animate(self.height(), self.full_height())

    def in_use(self) -> bool:
        """Busy with something that hiding would interrupt."""
        if self.hold() or QApplication.activePopupWidget():
            return True
        return self.isActiveWindow() and bool(
            self.called or self.page or self.quick.text().strip())

    def _pointer_inside(self) -> bool:
        return self.frameGeometry().contains(QCursor.pos())

    def _decide(self) -> None:
        inside = self._pointer_inside()
        if not self.opened:
            if inside and self.hover and not self.blocked:
                self.open_bar(self.resume(), focus=False)
        elif not inside:
            if self.in_use():
                self.wait.start(CLOSE_DELAY)  # look again: popups send no event when they close
            else:
                self.close_bar()

    def enterEvent(self, event):
        if not self.opened:
            self.wait.start(OPEN_DELAY)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.wait.start(CLOSE_DELAY)
        super().leaveEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.ActivationChange and self.opened:
            self.reached = self.reached or self.isActiveWindow()
            self.wait.start(CLOSE_DELAY)
        super().changeEvent(event)

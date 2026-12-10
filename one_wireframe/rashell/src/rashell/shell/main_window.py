"""AppContext and AppShell: the framed window with rail, drawer and page stack."""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QEasingCurve, Qt, QTimer, Signal, QVariantAnimation
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence
from PySide6.QtWidgets import QSizeGrip

from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from rashell.chrome.drawer import Drawer
from rashell.chrome.frame import ShellFrame
from rashell.chrome.panel import _Panel
from rashell.chrome.side_panel import SidePanel
from rashell.chrome.titlebar import TitleBar
from rashell.core.constants import (
    EDGE,
    HOME,
    MAC_LIGHTS_INSET,
    MIN_WINDOW,
    SETTINGS,
    SIDE_PANEL_DEFAULT,
    SIDE_PANEL_MIN,
    DRAWER_DEFAULT,
    TITLEBAR_HEIGHT,
    TRANSLUCENT_OK,
)
from rashell.core.utils import shortcut_text
from rashell.settings.page import SettingsPage
from rashell.chrome.workspace_pill import WorkspacePillRail, WorkspaceRailScroller
from rashell.platform.native import apply_backdrop, capabilities
from rashell.services.actions import ActionRegistry
from rashell.diagnostics import debug_exception
from rashell.i18n import tr
from rashell.shell.traffic_lights import TrafficLights
from rashell.shell.page_router import PageRouter
from rashell.widgets.icons import IconButton
from rashell.widgets.tfcc_cards import (
    CardList,
    card_row,
    section_header,
)


WORKSPACE_PILL_MS = 220  # slide time of the shared workspace pill

if TYPE_CHECKING:
    from rashell.core.prefs import Prefs
    from rashell.style.ui_style import UIStyle


@dataclass
class AppContext:
    """Everything the shell hands to a window. New services can be added here
    later without breaking subclasses."""

    prefs: Prefs
    ui: UIStyle
    app_name: str = "App"
    org: str = ""


class AppShell(QMainWindow):
    """Native window frame + workspace rail + framed panel (drawer + page stack) + settings.

    The window uses the operating system's native title bar by default (title,
    drag, snap, minimise/maximise/close, double-click zoom). The pill workspace
    rail is an ordinary toolbar row directly beneath it. A custom frameless
    window is still available through the ``window_frame`` preference.

    Class-level config (read by run()/make_shell()):
        app_name, org, defaults  (defaults overrides e.g. {"theme": "nord"})
        workspace_tabs           tuple of (route_key, label) for pill tabs in title bar

    Lifecycle hooks (all optional):
        setup()                              create models/services (before build_*)
        build_drawer_body()                  -> QWidget | None   (None: no drawer)
        build_main_page()                    -> QWidget
        build_settings_sections(settings)    -> None  (call settings.add_section)
        on_ready()                           everything exists
        can_close()                          -> bool  (False vetoes closing)

    Signals:
        pageChanged(key)
        userRequested()      the rail's user button was clicked

    Subclasses overriding __init__ should forward `*args, **kwargs`.
    """

    app_name = "Rama Base"
    org = "Rama"
    # Workspace tabs: (route_key, label) pairs for pill-shaped tabs in title bar
    # Set to empty tuple to disable, or override in subclasses
    workspace_tabs: tuple[tuple[str, str], ...] = (
        (HOME, "Home"),
        (SETTINGS, "Settings"),
    )
    closable_workspace_tabs: tuple[str, ...] = ()
    reorder_workspace_tabs = True
    # Shell defaults follow the reference Rashell UI: left drawer and right
    # inspector both open, at the widths in core.constants. A subclass that
    # sets its own `defaults` replaces this dict, so merge it in if needed.
    defaults: Mapping[str, Any] = {
        "theme": "daylight",
        "drawer_expanded": True,
        "drawer_width": DRAWER_DEFAULT,
        "side_panel_width": SIDE_PANEL_DEFAULT,
        "side_panel_visible": True,
    }

    # Chrome metrics: optional hidden title bar whose controls move to the rail
    # or, for the drawer toggle, into the drawer itself.
    rail_width: int = 0          # 0: no icon rail; the left drawer is the navigation
    rail_button_size: int = 32
    rail_top_gap: int = 20
    edge_inset_all: bool = True
    title_bar_visible: bool = True   # False: hide the app toolbar row
    drawer_toggle_in_drawer: bool = False
    unified_titlebar: bool = False   # macOS only: draw the rail row inside the native title bar
    dynamic_window_title: bool = True  # native title bar reads "<page> — <app>"

    # Optional frame refinements; None keeps the existing Rashell defaults.
    edge_px: int | None = None
    panel_top_gap: int | None = None
    panel_radius: int | None = 14  # Match TFCC inner panel radius
    title_bar_height: int | None = None
    title_margin_x: int | None = None
    side_button_inset: int = 10

    # Title bar and drawer chrome of the reference UI.
    show_page_title: bool = False        # the workspace tabs replace the page title
    show_drawer_title: bool = False      # the drawer opens straight onto its content
    settings_in_title_bar: bool = False  # gear in the title bar when there is no rail

    pageChanged = Signal(str)
    userRequested = Signal()

    def __init__(self, ctx: AppContext | Prefs, ui: UIStyle | None = None, title: str | None = None):
        super().__init__()
        if not isinstance(ctx, AppContext):  # legacy: AppShell(prefs, ui, title)
            ctx = AppContext(ctx, ui, title or type(self).app_name, type(self).org)
        elif title:
            ctx = replace(ctx, app_name=title)
        self.ctx = ctx
        self.prefs, self.ui = ctx.prefs, ctx.ui
        prefs, ui = self.prefs, self.ui
        self._pages: dict[str, tuple[QWidget, str]] = {}
        self._lazy: dict[str, tuple[Callable[[], QWidget], str]] = {}
        self._icon_buttons: list[IconButton] = []
        self._rail_buttons: dict[str, IconButton] = {}
        self._history: list[str] = []
        self._drawer_available = True
        self._return_page = HOME
        self.current_page = HOME
        self.setWindowTitle(ctx.app_name or QApplication.applicationName() or tr("App"))
        self.resize(1100, 720)   # minimum size is set (zoom-aware) in _apply_metrics

        self.setup()

        # See-through frame/drawer (macOS). Always created translucent so the
        # "Reduce transparency" switch can flip at runtime; opaque colours
        # simply cover it.
        if TRANSLUCENT_OK:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        # Frame. The native frame (default) keeps the operating system's title
        # bar and window controls; the rail below it is a normal toolbar row.
        # ``window_frame = "custom"`` drops the native frame, and then the rail
        # row doubles as the title bar and drags the window.
        self._custom_frame = self._wants_custom_frame()
        self._unified = False
        if self._custom_frame:
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
            self.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
            self._unified = True
        elif sys.platform == "darwin" and (
            self.unified_titlebar or prefs.get("unified_titlebar", False)
        ):
            flags = [
                getattr(Qt.WindowType, name, None)
                for name in ("ExpandedClientAreaHint", "NoTitleBarBackgroundHint")
            ]
            if all(flag is not None for flag in flags):
                for flag in flags:
                    self.setWindowFlag(flag, True)
                self._unified = True

        # Frame: title bar on top; rail + panel below; thin edge right/bottom.
        root = ShellFrame(ui, rounded=self._custom_frame)
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.title_bar = self._build_title_bar()
        if self._unified:
            self.title_bar.setObjectName("rail")   # same styling as left rail
            self.title_bar.setStyleSheet("background: transparent; border: none;")
        outer.addWidget(self.title_bar)

        self._middle = QHBoxLayout()
        self._middle.setSpacing(0)
        self.rail = self._build_rail()
        self._middle.addWidget(self.rail)
        self.rail.setVisible(bool(self.rail_width))

        self.panel = _Panel(ui)
        self.panel.radius_px = self.panel_radius
        panel_row = QHBoxLayout(self.panel)
        panel_row.setContentsMargins(0, 0, 0, 0)
        panel_row.setSpacing(0)
        self.drawer = Drawer(self.windowTitle(), ui)
        self.drawer.title_label.setVisible(self.show_drawer_title)
        if self.drawer_toggle_in_drawer:
            self.drawer.set_collapsed_width(60)
        self.drawer.widthCommitted.connect(lambda w: self.prefs.set("drawer_width", w))
        panel_row.addWidget(self.drawer)
        self.stack = QStackedWidget()
        self.router = PageRouter(self.stack)
        self._pages = self.router.pages
        self._lazy = self.router.lazy
        panel_row.addWidget(self.stack, 1)
        self.side_panel = SidePanel(ui)
        self.side_panel.widthCommitted.connect(
            lambda w: self.prefs.set("side_panel_width", w))
        self.side_panel.widthLiveChanged.connect(self._side_drag_live)
        panel_row.addWidget(self.side_panel)
        self._middle.addWidget(self.panel, 1)
        outer.addLayout(self._middle, 1)

        self._size_grip = QSizeGrip(self) if self._custom_frame else None
        self.rail.installEventFilter(self)
        self._drag_pos = None
        self._build_actions()

        # Hooks
        self.set_drawer_body(self.build_drawer_body())
        self.add_page(HOME, self.build_main_page(), self.windowTitle())
        self.settings_page = SettingsPage(prefs, ui)
        self.settings_page.backRequested.connect(lambda: self.show_page(HOME))
        self.add_page(SETTINGS, self.settings_page, "Settings")
        self.build_settings_sections(self.settings_page)

        self.drawer.set_state(prefs["drawer_width"], prefs["drawer_expanded"], animate=False)
        self.side_panel.set_state(
            prefs["side_panel_width"], prefs["side_panel_expanded"], animate=False)
        prefs.changed.connect(self._on_pref)
        ui.changed.connect(self._apply_metrics)
        self._apply_metrics()
        self._relocate_title_bar()
        self.show_page(HOME)
        self.panel.raise_edge()

        # right-panel chrome: floating toggle + expand buttons, parented to
        # the panel so they ride its top-right corner
        self.side_toggle = self._icon_button("sidepanel", "Toggle side panel")
        self.side_toggle.setParent(self.panel)
        self.side_toggle.setToolTip(tr("Toggle right inspector drawer"))
        self.side_toggle.setAccessibleName(tr("Toggle right inspector drawer"))
        self.side_toggle.show()
        self.side_toggle.clicked.connect(self.toggle_side_panel)
        self.side_expand = self._icon_button("expand", "Slide panel fully left")
        self.side_expand.setParent(self.panel)
        self.side_expand.setAccessibleName(tr("Expand right inspector drawer"))
        self.side_expand.clicked.connect(lambda: self._set_side_expanded(True))

        # Apply initial side panel visibility from preferences
        self.side_panel.setVisible(prefs.get("side_panel_visible", True))
        self.side_toggle.setVisible(prefs.get("side_panel_visible", True))
        self._side_expanded = False
        self._side_saved_w = SIDE_PANEL_DEFAULT
        self._side_anim: QVariantAnimation | None = None
        self._side_sliding = False
        self.side_panel._anim.valueChanged.connect(lambda _v: self._place_side_buttons())
        self.drawer._anim.valueChanged.connect(lambda _v: self._place_side_buttons())
        QTimer.singleShot(0, self._place_side_buttons)
        self.on_ready()

    def _wants_custom_frame(self) -> bool:
        """True when the window drops the native frame (see the window_frame preference)."""
        caps = capabilities()
        return (
            self.prefs.get("window_frame", "native") == "custom"
            and caps.frameless
            and caps.system == "macos"
        )

    def _relocate_title_bar(self) -> None:
        """Hide the app toolbar row and relocate controls to the rail or drawer."""
        if self.title_bar_visible or getattr(self, "title_bar", None) is None:
            return
        tb_layout = self.title_bar.layout()
        if tb_layout is None:
            return
        controls: list[QWidget] = [self.back_button, self.page_title]
        if self.drawer_toggle_in_drawer:
            tb_layout.removeWidget(self.toggle_button)
        else:
            controls.insert(0, self.toggle_button)
        for w in controls:
            if w is None:
                continue
            tb_layout.removeWidget(w)
            self.rail_top.addWidget(w)
        self.back_button.setText("\u2039")  # icon-only
        self.page_title.hide()
        self.title_bar.hide()

    # -- hooks ---------------------------------------------------------------
    def setup(self) -> None:
        """Create models/services. Runs before any widget of the shell exists."""

    def on_ready(self) -> None:
        """Everything exists: add rail pages, header actions, restore state."""
        # Add workspace pill tabs to title bar if configured
        if self.workspace_tabs:
            self.add_workspace_tabs(
                self.workspace_tabs, self.open_workspace, selected=HOME,
                closable=self.closable_workspace_tabs,
                reorderable=self.reorder_workspace_tabs,
            )
        # Populate drawer if it has a list
        if hasattr(self, "drawer_list"):
            self._fill_drawer()

    def open_workspace(self, key: str) -> None:
        """Route to a workspace (pill tab). Subclasses can override to add pages."""
        # Default behavior: if the page exists, show it; otherwise show HOME
        if key in self._pages:
            self.show_page(key)
        else:
            # For unregistered workspace keys, show HOME or let subclasses handle
            self.show_page(HOME)

    def can_close(self) -> bool:
        """Return False to veto closing (e.g. unsaved changes)."""
        return True

    def build_main_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        m = self.ui.s(24)
        layout.setContentsMargins(m, m, m, m)
        layout.addStretch(1)
        title = QLabel(tr("Blank page"))
        title.setObjectName("emptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint = QLabel(tr(
            "Toggle the drawer with the button or {drawer_shortcut}. "
            "Settings: the gear at the bottom left ({settings_shortcut})."
        ).format(
            drawer_shortcut=shortcut_text("Ctrl+B"),
            settings_shortcut=shortcut_text("Ctrl+,"),
        ))
        hint.setObjectName("emptyHint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addStretch(1)
        return page

    def build_drawer_body(self) -> QWidget | None:
        """Return the drawer content. None (default) hides the drawer, its
        toggle button and Ctrl+B until set_drawer_body() is called."""
        from PySide6.QtWidgets import QVBoxLayout, QWidget

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.drawer_list = CardList()
        self.drawer_list.setObjectName("drawerList")
        self.drawer_list.setAccessibleName(tr("Application navigation"))
        self.drawer_list.setSpacing(self.ui.s(4))
        if self.drawer_toggle_in_drawer:
            self.drawer_list.setVisible(self.prefs.get("drawer_expanded", True))
        self.drawer_list.currentItemChanged.connect(self._on_drawer_row)
        if self.drawer_toggle_in_drawer:
            toggle_row = QHBoxLayout()
            toggle_row.setContentsMargins(0, 0, 0, 0)
            toggle_row.addWidget(
                self.toggle_button, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
            toggle_row.addStretch(1)
            lay.addLayout(toggle_row)
        lay.addWidget(self.drawer_list, 1)
        self._fill_drawer()
        return body

    def _fill_drawer(self) -> None:
        """Populate the drawer with workspace tabs and folders."""
        lst = getattr(self, "drawer_list", None)
        if lst is None:
            return
        lst.blockSignals(True)
        lst.clear()
        # Add workspaces section
        lst.addItem(section_header(tr("Workspaces")))
        for key, label in self.workspace_tabs:
            lst.addItem(card_row(tr(label), ("ws", key)))
        # Add extra sections
        lst.addItem(section_header(tr("Folders")))
        lst.addItem(card_row(tr("All documents"), ("folder", ""), subtitle=tr("0 documents")))
        lst.blockSignals(False)

    def _on_drawer_row(self, current, _previous) -> None:
        """Handle drawer row selection."""
        if current is None:
            return
        role = current.data(Qt.ItemDataRole.UserRole)
        if not isinstance(role, tuple) or not role:
            return
        if role[0] == "ws":
            self.open_workspace(role[1])
        elif role[0] == "folder":
            # Folder selection - subclasses can override
            pass

    def _sync_drawer_selection(self, key: str) -> None:
        """Sync the drawer selection with the current page."""
        lst = getattr(self, "drawer_list", None)
        if lst is None:
            return
        lst.blockSignals(True)
        for i in range(lst.count()):
            item = lst.item(i)
            role = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(role, tuple) and role[0] == "ws" and role[1] == key:
                lst.setCurrentItem(item)
                break
        lst.blockSignals(False)

    def build_settings_sections(self, settings: SettingsPage) -> None:
        pass

    # -- chrome --------------------------------------------------------------
    def _icon_button(self, kind: str, tooltip: str) -> IconButton:
        button = IconButton(kind, self.ui, tooltip)
        self._icon_buttons.append(button)
        return button

    def _build_title_bar(self) -> QWidget:
        bar = TitleBar(self._unified)
        layout = QHBoxLayout(bar)
        layout.setSpacing(6)
        self._title_layout = layout

        self.toggle_button = self._icon_button(
            "sidebar", f"Toggle drawer ({shortcut_text('Ctrl+B')})"
        )
        self.toggle_button.clicked.connect(self.toggle_drawer)
        self.back_button = QPushButton(tr("\u2039  Back"))
        self.back_button.setObjectName("headerButton")
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.clicked.connect(self.go_back)
        self.page_title = QLabel()
        self.page_title.setObjectName("headerTitle")
        self.header_extras = QHBoxLayout()
        self.header_extras.setSpacing(6)

        self._title_left = self._title_right = None
        if self.workspace_tabs and not self.show_page_title:
            # Workspace rail row: [drawer toggle] ..centred pill tabs.. [header actions]
            left_cluster = QWidget()
            left_layout = QHBoxLayout(left_cluster)
            left_layout.setContentsMargins(0, 0, 0, 0)
            left_layout.setSpacing(8)
            if self._custom_frame and sys.platform == "darwin":
                # Frameless window: paint our own traffic lights.
                self.traffic_lights = TrafficLights(left_cluster, ui=self.ui)
                self.traffic_lights.bind(self, zoom="maximize")
                left_layout.addWidget(self.traffic_lights)
            elif self._unified and not self._custom_frame:
                # macOS unified title bar: the native lights sit in this row; leave room.
                left_layout.addSpacing(MAC_LIGHTS_INSET)
            left_layout.addWidget(self.toggle_button)
            layout.addWidget(left_cluster)

            pill_container = QFrame()
            pill_container.setObjectName("rashellTopPillContainer")
            pill_container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            pill_layout = QHBoxLayout(pill_container)
            pill_layout.setContentsMargins(0, 0, 0, 0)
            pill_layout.setSpacing(0)
            pill_layout.addStretch(1)   # replaced by the rail in add_workspace_tabs()
            layout.addStretch(1)
            layout.addWidget(pill_container)
            layout.addStretch(1)

            right_cluster = QWidget()
            right_layout = QHBoxLayout(right_cluster)
            right_layout.setContentsMargins(0, 0, 0, 0)
            right_layout.setSpacing(6)
            right_layout.addLayout(self.header_extras)   # header widgets/actions land here
            layout.addWidget(right_cluster)
            self._title_left, self._title_right = left_cluster, right_cluster
        else:
            # Traditional header with back button and page title
            if self._unified:
                m = layout.contentsMargins()
                layout.setContentsMargins(0, m.top(), 14, m.bottom())
                layout.addSpacing(MAC_LIGHTS_INSET)   # room for the native traffic lights
            layout.addWidget(self.toggle_button)
            layout.addWidget(self.back_button)
            layout.addWidget(self.page_title)
            self.page_title.setVisible(self.show_page_title)
            layout.addStretch(1)
            layout.addLayout(self.header_extras)
        if self.settings_in_title_bar and not self.rail_width:
            # The rail carries Settings and Account; without it the title bar does.
            self.title_settings_button = self._icon_button(
                "gear", f"Settings ({shortcut_text('Ctrl+,')})")
            self.title_settings_button.clicked.connect(self.toggle_settings)
            self.header_extras.addWidget(self.title_settings_button)
        return bar

    def _build_rail(self) -> QWidget:
        rail = QWidget()
        rail.setObjectName("rail")
        layout = QVBoxLayout(rail)
        self._rail_layout = layout

        self.home_button = self._icon_button("home", "Home")
        self.home_button.scale = 0.7
        self.home_button.clicked.connect(lambda: self.show_page(HOME))
        self.settings_button = self._icon_button(
            "gear", f"Settings ({shortcut_text('Ctrl+,')})"
        )
        self.settings_button.clicked.connect(self.toggle_settings)
        self.user_button = self._icon_button("user", "Account")
        self.user_button.clicked.connect(self.userRequested)
        self._rail_buttons[HOME] = self.home_button
        self._rail_buttons[SETTINGS] = self.settings_button

        self.rail_top = QVBoxLayout()
        self.rail_top.setContentsMargins(0, 0, 0, 0)
        self.rail_top.setSpacing(6)
        self.rail_top.addWidget(self.home_button, 0, Qt.AlignmentFlag.AlignHCenter)

        layout.addLayout(self.rail_top)
        layout.addStretch(1)
        layout.addWidget(self.settings_button)
        layout.addWidget(self.user_button)
        return rail

    def eventFilter(self, obj, event):
        if obj is self.rail and self._unified:
            from PySide6.QtCore import QEvent
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            if event.type() == QEvent.Type.MouseMove and self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
                self.move(event.globalPosition().toPoint() - self._drag_pos)
                return True
            if event.type() == QEvent.Type.MouseButtonRelease:
                self._drag_pos = None
                return True
        return super().eventFilter(obj, event)

    def _apply_metrics(self) -> None:
        s = self.ui.s
        if self.title_bar_height:
            self.title_bar.setFixedHeight(s(self.title_bar_height))
        elif not self._unified:
            self.title_bar.setFixedHeight(s(TITLEBAR_HEIGHT))
        if self.title_margin_x is not None:
            margin = s(self.title_margin_x)
            self._title_layout.setContentsMargins(margin, 0, margin, 0)
        elif not self._unified:
            left = s(12)
            self._title_layout.setContentsMargins(left, 0, s(14), 0)
        left_w = getattr(self, "_title_left", None)
        right_w = getattr(self, "_title_right", None)
        if left_w is not None and right_w is not None:
            right_w.setMinimumWidth(0)
            left_w.setMinimumWidth(0)
            balance = max(left_w.sizeHint().width(), right_w.sizeHint().width())
            left_w.setMinimumWidth(balance)
            right_w.setMinimumWidth(balance)
        edge = s(self.edge_px if self.edge_px is not None else EDGE)
        top = s(self.panel_top_gap) if self.panel_top_gap is not None else (
            edge if self.edge_inset_all else 0)
        # Apps that suppress the icon rail still get the same inset edge on
        # the left as on the other three sides.
        left = edge if self.edge_inset_all and not self.rail_width else 0
        self._middle.setContentsMargins(left, top, edge, edge)
        self.rail.setFixedWidth(s(self.rail_width))
        pad = max(0, (s(self.rail_width) - s(self.rail_button_size)) // 2)
        self._rail_layout.setContentsMargins(pad, s(4), pad, s(10))
        self._rail_layout.setSpacing(s(6))
        self.rail_top.setSpacing(s(6))
        if self.rail_top_gap and not getattr(self, "_rail_gap_done", False):
            self.rail_top.insertSpacing(0, s(self.rail_top_gap))
            self._rail_gap_done = True
        for button in self._icon_buttons:
            button.rescale()
            button.setFixedSize(s(self.rail_button_size), s(self.rail_button_size))
        for extra in (getattr(self, "toggle_button", None), getattr(self, "back_button", None)):
            if extra is not None:
                try:
                    extra.setFixedSize(s(self.rail_button_size), s(self.rail_button_size))
                except RuntimeError:
                    pass
        self.drawer.rescale()
        self.side_panel.rescale()
        self.panel.raise_edge()
        # [FIX 9] minimum window size follows zoom, but never exceeds the screen.
        w, h = s(MIN_WINDOW[0]), s(MIN_WINDOW[1])
        screen = self.screen()
        if screen is not None:
            avail = screen.availableGeometry()
            w, h = min(w, avail.width()), min(h, avail.height())
        self.setMinimumSize(w, h)

    def _build_actions(self) -> None:
        def action(text: str, key: str, slot: Callable[[], object]) -> QAction:
            act = QAction(text, self)
            act.setShortcut(QKeySequence(key))
            act.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            act.triggered.connect(slot)
            self.addAction(act)
            return act

        self._drawer_action = action("Toggle Drawer", "Ctrl+B", self.toggle_drawer)
        action("Settings", "Ctrl+,", self.toggle_settings)
        # [FIX 5] Esc is only claimed while Settings is showing (see show_page),
        # so editors / search boxes / views on other pages still receive it.
        self._escape_action = action("Close Settings", "Esc", self._escape)
        self._escape_action.setEnabled(False)
        action("Zoom In", "Ctrl+=", lambda: self._zoom_by(0.1))
        action("Zoom Out", "Ctrl+-", lambda: self._zoom_by(-0.1))
        action("Reset Zoom", "Ctrl+0", lambda: self.prefs.set("ui_zoom", 1.0))

    def _zoom_by(self, delta: float) -> None:
        self.prefs.set("ui_zoom", round(self.prefs["ui_zoom"] + delta, 2))

    def _escape(self) -> None:
        if self.current_page == SETTINGS:
            self.close_settings()

    def _sync_drawer_controls(self) -> None:
        """[FIX 11] The drawer is suppressed (not collapsed) on the Settings page."""
        on_settings = self.current_page == SETTINGS
        usable = self._drawer_available and not on_settings
        self.toggle_button.setVisible(self._drawer_available)
        self.toggle_button.setEnabled(usable)
        self._drawer_action.setEnabled(usable)
        self.drawer.set_suppressed(on_settings)
        self.side_panel.set_suppressed(on_settings)
        if hasattr(self, "side_toggle"):
            self.side_toggle.setEnabled(usable)

    # -- public API: pages ---------------------------------------------------
    def add_page(self, key: str, widget: QWidget, title: str | None = None) -> None:
        """Register a page. Re-using a key REPLACES the old page. [SMALL 5]"""
        title = tr(title or key.title())
        old, same_widget = self.router.add_page(key, widget, title)
        if same_widget:
            if self.current_page == key:
                self.page_title.setText(title)
            return
        if old is not None:
            if self.current_page == key:
                self.stack.setCurrentWidget(widget)
                self.page_title.setText(title)

    def show_page(self, key: str, *, _record: bool = True) -> None:
        widget, title = self.router.resolve(key)
        previous = self.current_page
        if _record and previous != key and (not self._history or self._history[-1] != previous):
            self._history.append(previous)
            del self._history[:-50]
        if key != SETTINGS:
            self._return_page = key
        self.current_page = key
        self.stack.setCurrentWidget(widget)
        self.page_title.setText(title)
        if self.dynamic_window_title:
            base = self.ctx.app_name or QApplication.applicationName() or "App"
            self.setWindowTitle(base if key == HOME else f"{title} \u2014 {base}")
        self.back_button.setVisible(key != HOME)
        for button_key, button in self._rail_buttons.items():
            button.set_active(button_key == key)
        self._escape_action.setEnabled(key == SETTINGS)   # [FIX 5]
        self._sync_drawer_controls()                      # [FIX 11]
        self._sync_drawer_selection(key)                  # Sync drawer with current page
        self.set_workspace_tab(key)                       # Sync workspace pill tab
        self.pageChanged.emit(key)

    def set_page_title(self, key: str, title: str) -> None:
        title = tr(title)
        self.router.set_title(key, title)
        if self.current_page == key:
            self.page_title.setText(title)

    def add_rail_page(
        self,
        key: str,
        *,
        icon: str,
        tooltip: str,
        page: QWidget | Callable[[], QWidget],
        title: str | None = None,
    ) -> IconButton:
        """Rail button + page in one call. `page` may be a widget or a factory
        (built the first time the page is shown). `icon` is a built-in glyph
        or a register_icon() name. The button highlights while its page is current."""
        title = title or tooltip
        button = self._icon_button(icon, tooltip)
        button.clicked.connect(lambda _=False, k=key: self.show_page(k))
        self.rail_top.addWidget(button)
        self._rail_buttons[key] = button
        if isinstance(page, QWidget):
            self.add_page(key, page, title)
        else:
            self.router.add_lazy(key, page, title)
        button.set_active(self.current_page == key)
        return button

    def go_back(self) -> None:
        """Back through the page history (falls back to the page before
        Settings, then Home)."""
        while self._history:
            key = self._history.pop()
            if key != self.current_page and (key in self._pages or key in self._lazy):
                self.show_page(key, _record=False)
                return
        fallback = self._return_page if self.current_page == SETTINGS else HOME
        self.show_page(fallback, _record=False)

    def open_settings(self) -> None:
        self.show_page(SETTINGS)

    def close_settings(self) -> None:
        if self.current_page == SETTINGS:
            self.go_back()

    def toggle_settings(self) -> None:
        self.close_settings() if self.current_page == SETTINGS else self.open_settings()

    # -- public API: header + rail extras ---------------------------------------
    def add_header_widget(self, widget: QWidget) -> None:
        """Add a widget to the right side of the title bar."""
        self.header_extras.addWidget(widget)

    def add_rail_leading(self, widget: QWidget) -> None:
        """Add an app-owned control at the leading edge of the workspace row."""
        if self._title_left is not None:
            layout = self._title_left.layout()
            if layout is not None:
                layout.addWidget(widget)
        else:
            self.add_header_widget(widget)

    def add_rail_trailing(self, widget: QWidget) -> None:
        """Add an app-owned control at the trailing edge of the workspace row."""
        if self._title_right is not None:
            layout = self._title_right.layout()
            if layout is not None:
                layout.addWidget(widget)
        else:
            self.add_header_widget(widget)

    def set_command_palette(self, registry: ActionRegistry) -> None:
        """Attach the shared command palette to a compact rail search field."""
        from rashell.services.command_palette import CommandPalette

        self.command_palette = CommandPalette(registry, self, self.prefs)
        self.command_search = QLineEdit(self.title_bar)
        self.command_search.setPlaceholderText("Search commands")
        self.command_search.setClearButtonEnabled(True)
        self.command_search.setAccessibleName(tr("Search commands"))
        self.command_search.setMaximumWidth(self.ui.s(220))
        self.command_search.returnPressed.connect(self._open_command_palette)
        self.add_rail_trailing(self.command_search)
        action = QAction("Command Palette", self)
        action.setShortcut(QKeySequence("Ctrl+K"))
        action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        action.triggered.connect(self.command_palette.open)
        self.addAction(action)

    def _open_command_palette(self) -> None:
        self.command_palette.open()
        self.command_palette.search.setText(self.command_search.text())
        self.command_palette.search.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def add_workspace_tabs(
        self,
        items: list[tuple[str, str]] | tuple[tuple[str, str], ...],
        callback: Callable[[str], None],
        *,
        selected: str | None = None,
        closable: Iterable[str] = (),
        on_close: Callable[[str], None] | None = None,
        reorderable: bool = True,
    ) -> dict[str, QPushButton]:
        """Add shared, theme-aware pill tabs to the title rail.

        Each item is ``(route_key, label)``. All tabs share one pill that slides
        to the selected tab (instant when Reduce motion is on). Use
        :meth:`set_workspace_tab` to synchronize selection after routing from
        another control.
        """
        duration = 0 if self.prefs.get("reduce_motion", False) else WORKSPACE_PILL_MS
        rail = WorkspacePillRail(
            items, callback, duration_ms=duration, closable=closable,
            reorderable=reorderable,
        )
        scroller = WorkspaceRailScroller(rail)

        # Insert rail into the center of the pill container for the new design
        if self.workspace_tabs and not self.show_page_title:
            # Find the pill container and its layout
            pill_container = self.title_bar.findChild(QFrame, "rashellTopPillContainer")
            if pill_container:
                pill_layout = pill_container.layout()
                if pill_layout is not None:
                    # Replace the stretch item with the rail
                    for i in range(pill_layout.count()):
                        item = pill_layout.itemAt(i)
                        if item and item.spacerItem():
                            pill_layout.insertWidget(i, scroller, 1)
                            pill_layout.removeItem(item)
                            break
            else:
                # Fallback: insert into title layout
                self._title_layout.insertWidget(max(0, self._title_layout.count() - 1), scroller, 1)
        else:
            # Traditional placement
            self._title_layout.insertWidget(max(0, self._title_layout.count() - 1), scroller, 1)

        self._workspace_tab_buttons = rail.buttons
        self._workspace_tab_rail = rail
        self._workspace_tab_scroller = scroller
        self._workspace_callback = callback
        self._workspace_labels = {key: label for key, label in items}
        rail.closeRequested.connect(
            on_close if on_close is not None else self.close_workspace_tab
        )
        rail.orderChanged.connect(self._sync_workspace_tab_order)
        self._workspace_overflow = QToolButton(self.title_bar)
        self._workspace_overflow.setText("\u22ef")
        self._workspace_overflow.setToolTip(tr("Show all workspaces"))
        self._workspace_overflow.setAccessibleName(tr("Show all workspaces"))
        self._workspace_overflow.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._workspace_overflow_menu = QMenu(self._workspace_overflow)
        self._workspace_overflow.setMenu(self._workspace_overflow_menu)
        for key, label in items:
            action = self._workspace_overflow_menu.addAction(tr(label))
            action.setCheckable(True)
            action.setData(key)
            action.triggered.connect(
                lambda _checked=False, route=key: callback(route)
            )
        self._workspace_overflow.hide()
        self._workspace_overflow_menu.aboutToShow.connect(self._sync_workspace_overflow)
        scroller.horizontalScrollBar().rangeChanged.connect(
            lambda _minimum, maximum: self._workspace_overflow.setVisible(maximum > 0)
        )
        if self._title_right is not None:
            layout = self._title_right.layout()
            if layout is not None:
                layout.insertWidget(0, self._workspace_overflow)
        else:
            self.header_extras.addWidget(self._workspace_overflow)

        self._workspace_shortcuts = []
        for index, key in enumerate(rail.buttons):
            if index >= 9:
                break
            button = rail.buttons[key]
            button.setToolTip(f"{button.text()}  Ctrl+{index + 1}")
            shortcut = QAction(self)
            shortcut.setShortcut(QKeySequence(f"Ctrl+{index + 1}"))
            shortcut.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.triggered.connect(
                lambda _checked=False, slot=index: self._open_workspace_shortcut_index(slot)
            )
            self.addAction(shortcut)
            self._workspace_shortcuts.append(shortcut)
        next_tab = QAction(self)
        next_tab.setShortcut(QKeySequence("Ctrl+Tab"))
        next_tab.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        next_tab.triggered.connect(lambda: self._cycle_workspace(1))
        self.addAction(next_tab)
        previous_tab = QAction(self)
        previous_tab.setShortcut(QKeySequence("Ctrl+Shift+Tab"))
        previous_tab.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        previous_tab.triggered.connect(lambda: self._cycle_workspace(-1))
        self.addAction(previous_tab)
        self.ui.changed.connect(self._style_workspace_tabs)
        self._style_workspace_tabs()
        self.set_workspace_tab(selected)
        self._sync_workspace_tab_order(tuple(rail.buttons))
        return rail.buttons

    def _open_workspace_shortcut(self, key: str) -> None:
        button = self._workspace_tab_buttons.get(key)
        self.open_workspace(key)
        if button is not None:
            button.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _open_workspace_shortcut_index(self, index: int) -> None:
        keys = tuple(self._workspace_tab_buttons)
        if index < len(keys):
            self._open_workspace_shortcut(keys[index])

    def close_workspace_tab(self, key: str) -> None:
        """Close a registered non-core workspace and remove its page."""
        if key in (HOME, SETTINGS):
            raise ValueError(f"Core workspace {key!r} cannot be closed")
        rail = getattr(self, "_workspace_tab_rail", None)
        if rail is None or key not in rail.buttons:
            raise KeyError(f"Unknown workspace tab: {key}")
        if self.current_page == key:
            self.show_page(HOME)
        self.router.remove(key)
        rail.remove_tab(key)

    def _sync_workspace_tab_order(self, keys: Iterable[str]) -> None:
        order = tuple(keys)
        if not hasattr(self, "_workspace_labels"):
            return
        self.workspace_tabs = tuple(
            (key, self._workspace_labels[key])
            for key in order if key in self._workspace_labels
        )
        menu = getattr(self, "_workspace_overflow_menu", None)
        if menu is not None:
            menu.clear()
            for key, label in self.workspace_tabs:
                action = menu.addAction(tr(label))
                action.setCheckable(True)
                action.setData(key)
                action.triggered.connect(
                    lambda _checked=False, route=key: self._workspace_callback(route)
                )
        for index, shortcut in enumerate(getattr(self, "_workspace_shortcuts", ())):
            if index < len(order):
                shortcut.setShortcut(QKeySequence(f"Ctrl+{index + 1}"))
                shortcut.setEnabled(True)
                button = self._workspace_tab_buttons[order[index]]
                button.setToolTip(f"{button.text()}  Ctrl+{index + 1}")
            else:
                shortcut.setEnabled(False)
        if hasattr(self, "drawer_list"):
            self._fill_drawer()

    def _cycle_workspace(self, delta: int) -> None:
        keys = tuple(self._workspace_tab_buttons)
        if not keys:
            return
        try:
            index = keys.index(self._workspace_tab_rail.selected)
        except ValueError:
            index = 0
        key = keys[(index + delta) % len(keys)]
        self.open_workspace(key)
        self._workspace_tab_buttons[key].setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _sync_workspace_overflow(self) -> None:
        selected = self._workspace_tab_rail.selected
        for action in self._workspace_overflow_menu.actions():
            action.setChecked(action.data() == selected)

    def set_workspace_activity(self, key: str, active: bool) -> None:
        """Mark a workspace tab with an activity dot and accessible status."""
        button = self._workspace_tab_buttons.get(key)
        if button is None:
            raise KeyError(f"Unknown workspace tab: {key}")
        label = button.property("workspaceLabel") or button.accessibleName()
        button.setText(f"{label} \u2022" if active else label)
        button.setAccessibleDescription(tr("Activity available") if active else "")
        button.setProperty("hasActivity", bool(active))

    def set_workspace_tab(self, key: str | None) -> None:
        """Select a workspace pill without invoking its navigation callback."""
        rail = getattr(self, "_workspace_tab_rail", None)
        if rail is not None:
            rail.select(key)

    def _style_workspace_tabs(self) -> None:
        rail = getattr(self, "_workspace_tab_rail", None)
        if rail is not None:
            rail.restyle(self.ui.s, self.ui.colors)
            scroller = getattr(self, "_workspace_tab_scroller", None)
            if scroller is not None:
                scroller.refit()
                scroller.set_fade_color(self.ui.colors["window"])

        # Style the top pill container (now only contains workspace tabs)
        pill_container = self.title_bar.findChild(QFrame, "rashellTopPillContainer")
        if pill_container is not None:
            s = self.ui.s
            colors = self.ui.colors
            pill_container.setStyleSheet(
                f"QFrame#rashellTopPillContainer {{ "
                f"background: {colors['hover']}; "
                f"border: 1px solid {colors['border']}; "
                f"border-radius: {s(21)}px; "
                f"margin: 0; "
                f"}}")


    def set_side_panel_toggle_visible(self, visible: bool) -> None:
        """Show/hide the built-in right inspector drawer button."""
        self.side_toggle.setVisible(bool(visible))
        if not visible:
            self.side_expand.hide()

    def add_header_action(
        self,
        content: str | QIcon | QAction,
        callback: Callable[[], None] | None = None,
        tooltip: str = "",
    ) -> QPushButton:
        """A flat title-bar button from text, an icon, or an existing QAction
        (handy for old toolbar items). Checkable actions stay in sync. [SMALL 6]"""
        button = QPushButton()
        button.setObjectName("headerButton")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if isinstance(content, QAction):
            act = content
            button.setText(act.text().replace("&", ""))
            button.setIcon(act.icon())
            button.setToolTip(tooltip or act.toolTip())
            button.setEnabled(act.isEnabled())
            if act.isCheckable():
                button.setCheckable(True)
                button.setChecked(act.isChecked())
            button.clicked.connect(lambda _=False: act.trigger())

            def sync() -> None:
                try:
                    button.setEnabled(act.isEnabled())
                    button.setText(act.text().replace("&", ""))
                    if act.isCheckable():
                        button.setChecked(act.isChecked())
                except RuntimeError:
                    pass

            act.changed.connect(sync)
        else:
            if isinstance(content, QIcon):
                button.setIcon(content)
            else:
                button.setText(str(content))
            button.setToolTip(tooltip)
        if callback is not None:
            button.clicked.connect(lambda _=False: callback())
        self.header_extras.addWidget(button)
        return button

    def add_rail_widget(self, widget: QWidget) -> None:
        """Add a widget to the rail, under the Home button."""
        self.rail_top.addWidget(widget)

    # -- public API: drawer ----------------------------------------------------
    def toggle_drawer(self) -> None:
        if self._drawer_available:
            self.prefs.set("drawer_expanded", not self.drawer.expanded)

    def set_drawer_body(self, widget: QWidget | None) -> None:
        """Set the drawer content. None hides the drawer, its toggle and Ctrl+B."""
        self.drawer.set_body(widget)
        self._drawer_available = widget is not None
        self.drawer.set_available(self._drawer_available)
        self._sync_drawer_controls()

    def set_drawer_title(self, title: str) -> None:
        self.drawer.set_title(title)
        self.drawer.title_label.setVisible(self.show_drawer_title and bool(title))

    # -- public API: side panel -------------------------------------------------
    def toggle_side_panel(self) -> None:
        self.prefs.set("side_panel_expanded", not self.side_panel.expanded)

    def set_side_panel_body(self, widget: QWidget | None) -> None:
        """Set the right-panel content (None leaves it empty)."""
        self.side_panel.set_body(widget)

    def set_side_panel_title(self, title: str) -> None:
        self.side_panel.set_title(title)

    # -- side panel chrome ------------------------------------------------------
    def _place_side_buttons(self) -> None:
        if not hasattr(self, "side_toggle"):
            return
        inset = self.ui.s(self.side_button_inset)
        x = self.panel.width() - self.side_toggle.width() - inset
        self.side_toggle.move(x, inset)
        self.side_toggle.raise_()
        self.side_expand.move(x - self.side_expand.width() - self.ui.s(6), inset)
        self.side_expand.raise_()
        want = self.side_panel.width() > 1 and not self._side_expanded
        self.side_expand.setVisible(want)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_side_buttons()
        grip = getattr(self, "_size_grip", None)
        if grip is not None:
            grip.move(self.width() - grip.width(), self.height() - grip.height())

    def _side_full_width(self) -> int:
        # cover the page stack, keep the left drawer
        return max(SIDE_PANEL_MIN, int(self.panel.width() - self.drawer.width()))

    def _restore_stack(self) -> None:
        self.stack.setMinimumWidth(0)
        self.stack.setMaximumWidth(16777215)

    def _stop_side_slide(self) -> None:
        if self._side_anim is not None:
            self._side_anim.stop()
            self._side_anim = None
        self._side_sliding = False

    def _set_side_expanded(self, on: bool) -> None:
        """Slide the side panel max to the left, covering the page stack."""
        if on == self._side_expanded:
            return
        self._side_expanded = on
        self._stop_side_slide()
        if on:
            self._side_saved_w = self.side_panel.full_width
            self._side_slide_from = (self.side_panel.width(), self.stack.width())
            self._side_slide_to = self._side_full_width()
            self._side_sliding = True
            self._side_anim = QVariantAnimation(self)
            self._side_anim.setDuration(300)
            self._side_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
            self._side_anim.valueChanged.connect(self._side_slide_tick)
            self._side_anim.finished.connect(self._side_slide_done)
            self._side_anim.setStartValue(0.0)
            self._side_anim.setEndValue(1.0)
            self._side_anim.start()
        else:
            self.side_panel.set_state(self._side_saved_w, True)
            self._restore_stack()
        self._place_side_buttons()

    def _side_slide_tick(self, v: float) -> None:
        t = float(v)
        p0, m0 = self._side_slide_from
        self.side_panel.set_width(int(p0 + (self._side_slide_to - p0) * t))
        self.stack.setFixedWidth(int(m0 * (1.0 - t)))
        self._place_side_buttons()

    def _side_slide_done(self) -> None:
        self._side_anim = None
        self._side_sliding = False
        self.side_panel.set_width(self._side_slide_to)
        self.stack.setFixedWidth(0)
        self._place_side_buttons()

    def _side_drag_live(self, _px: int) -> None:
        """Grip drag while expanded: slide the page stack back out."""
        if self._side_expanded and not self._side_sliding:
            self._side_expanded = False
            self._stop_side_slide()
            self._restore_stack()
            self._place_side_buttons()

    # -- events --------------------------------------------------------------
    def _on_pref(self, key: str, _value: object) -> None:
        if key in ("drawer_width", "drawer_expanded"):
            if key == "drawer_expanded" and self.drawer_toggle_in_drawer:
                drawer_list = getattr(self, "drawer_list", None)
                if drawer_list is not None:
                    drawer_list.setVisible(bool(_value))
            self.drawer.set_state(self.prefs["drawer_width"], self.prefs["drawer_expanded"])
        elif key in ("side_panel_width", "side_panel_expanded"):
            expanded = self.prefs["side_panel_expanded"]
            if not expanded:
                self._side_expanded = False
                self._stop_side_slide()
                self._restore_stack()
            self.side_panel.set_state(
                self.prefs["side_panel_width"], expanded)
            self._place_side_buttons()
        elif key == "side_panel_visible":
            visible = self.prefs["side_panel_visible"]
            self.side_panel.setVisible(visible)
            if hasattr(self, "side_toggle"):
                self.side_toggle.setVisible(visible)
            if hasattr(self, "side_expand"):
                self.side_expand.setVisible(visible and not self._side_expanded)
        elif key in ("backdrop", "reduce_transparency"):
            self._apply_window_backdrop()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_window_backdrop()
        if not getattr(self, "_cp_installed_app", False):
            self._cp_installed_app = True
            try:
                from ..widgets.context_panel import install_app_context
                install_app_context(self)
            except ImportError as exc:
                debug_exception("installing app context menu", exc)
                pass
            try:
                from ..widgets.tool_tips import install_hover_tips
                install_hover_tips()
            except ImportError as exc:
                debug_exception("installing hover tooltips", exc)
                pass

    def _apply_window_backdrop(self) -> None:
        caps = capabilities()
        if not caps.backdrop or self.prefs.get("reduce_transparency", False):
            return
        kind = self.prefs.get("backdrop", "mica")
        if kind == "none":
            return
        dark = QColor(self.ui.colors["window"]).lightness() < 128
        apply_backdrop(self, kind, dark=dark)

    def closeEvent(self, event) -> None:
        if not self.can_close():
            event.ignore()
            return
        self.prefs.save_geometry(self)
        self.prefs.sync()
        super().closeEvent(event)

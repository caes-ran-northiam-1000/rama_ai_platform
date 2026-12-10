# Public API

Generated from `rashell.__all__`.

## `FILTERS`

dict() -> new empty dictionary

## `Button`

An action row; callback is invoked when the button is pressed.

## `Color`

Validated colour value with a native colour chooser.

## `Info`

Read-only explanatory content; does not register a preference.

## `Keybinding`

Keyboard shortcut preference edited with Qt's key sequence control.

## `List`

A simple string-list preference edited as comma-separated values.

## `Password`

Secret preference; stored in the OS keyring when available, never in profiles.

## `PathField`

Filesystem path picker; use ``directory=True`` for folder selection.

## `HOME`

str(object='') -> str

## `SETTINGS`

str(object='') -> str

## `THEMES`

dict() -> new empty dictionary

## `AppContext`

Everything the shell hands to a window. New services can be added here

## `Capabilities`

What the current platform can do for the shell chrome.

## `AppShell`

Native window frame + workspace rail + framed panel (drawer + page stack) + settings.

## `TFCCShell`

AppShell preset with the TFCC Studio layout.

## `CardList`

QListWidget with animated hover and press state for :class:`CardDelegate`.

## `CardItemDelegate`

Draw enabled rows as quiet cards for drawers and recent-item lists.

## `RecentBar`

The "Recent:" picker above a viewer: a label and a :class:`SquircleCombo`.

## `RecentsPanel`

Side-panel "Recents": heading, search box and a searchable card list.

## `SquircleCombo`

QComboBox-compatible dropdown drawn with :class:`SquircleSelect`.

## `EventBus`

Publish named events without coupling pages to one another.

## `Choice`

Choice(key: 'str', label: 'str', *, default: 'Any' = None, hint: 'str' = '', validator: 'Callable[[Any], str | bool | None] | None' = None, restart_required: 'bool' = False, visible_if: 'Callable[[Any], bool] | None' = None, enabled_if: 'Callable[[Any], bool] | None' = None, on_change: 'Callable[..., None] | None' = None, options: 'Any' = ())

## `ColorFilter`

ColorFilter(key: 'str', label: 'str', fn: 'Callable[[float, float, float], RGB]')

## `ColorFilterSettings`

A preset plus fine adjusters. Percent-style ints, easy to persist.

## `Drawer`

Collapsible, resizable side drawer.

## `DropDown`

Custom select: trigger button + independent floating option popup.

## `Field`

Base declarative setting field.

## `FontChoice`

A family + style pair. Empty family means 'system default'.

## `FontPickerDialog`

Search + family list + style list + live preview.

## `FlowLayout`

QLayout(self, /, parent: PySide6.QtWidgets.QWidget | None = None, *, spacing: int | None = None, contentsMargins: PySide6.QtCore.QMargins | None = None, sizeConstraint: PySide6.QtWidgets.QLayout.SizeConstraint | None = None, horizontalSizeConstraint: PySide6.QtWidgets.QLayout.SizeConstraint | None = None, verticalSizeConstraint: PySide6.QtWidgets.QLayout.SizeConstraint | None = None) -> None

## `HoverButton`

Mix in *before* the Qt widget class. Reads self._hv/_pr/_ck/_fr in

## `IconButton`

Flat, custom-painted icon button that follows the theme and zoom.

## `Number`

Number(key: 'str', label: 'str', *, default: 'Any' = 0, hint: 'str' = '', validator: 'Callable[[Any], str | bool | None] | None' = None, restart_required: 'bool' = False, visible_if: 'Callable[[Any], bool] | None' = None, enabled_if: 'Callable[[Any], bool] | None' = None, on_change: 'Callable[..., None] | None' = None, lo: 'float' = 0, hi: 'float' = 100, step: 'float' = 1, suffix: 'str' = '')

## `OptionPopup`

Independent floating popup: scrollable options, click/Escape to close.

## `OptionRow`

Single selectable row: top-aligned check + wrapped label.

## `Pref`

Handle for one preference: ``.value``, ``.set(v)``, ``.reset()`` and ``.changed(value)``.

## `Prefs`

Typed preference store backed by QSettings.

## `PrefError`

Unknown preference key (readable message, unlike a bare KeyError).

## `PrefValidationError`

A value was rejected by a validator.

## `Tokens`

Tokens(colors: 'Mapping[str, str]', spacing: 'Mapping[str, int]', radius: 'Mapping[str, int]', motion: 'MotionTokens', qss_values: 'Mapping[str, str]')

## `ScopedPrefs`

``prefs.scope("myapp")``: every key is prefixed with ``myapp.``.

## `SelectTrigger`

Value box + right chevron that flips when the popup is open.

## `SettingsPage`

Scrollable settings with a section registry and a generated jump bar.

## `Slider`

Slider(key: 'str', label: 'str', *, default: 'Any' = 0, hint: 'str' = '', validator: 'Callable[[Any], str | bool | None] | None' = None, restart_required: 'bool' = False, visible_if: 'Callable[[Any], bool] | None' = None, enabled_if: 'Callable[[Any], bool] | None' = None, on_change: 'Callable[..., None] | None' = None, lo: 'int' = 0, hi: 'int' = 100)

## `Stepper`

Rounded value box + separate round shell holding up/down arrows.

## `Text`

Text(key: 'str', label: 'str', *, default: 'Any' = '', hint: 'str' = '', validator: 'Callable[[Any], str | bool | None] | None' = None, restart_required: 'bool' = False, visible_if: 'Callable[[Any], bool] | None' = None, enabled_if: 'Callable[[Any], bool] | None' = None, on_change: 'Callable[..., None] | None' = None, placeholder: 'str' = '')

## `Theme`

A colour theme.

## `Toggle`

Toggle(key: 'str', label: 'str', *, default: 'Any' = False, hint: 'str' = '', validator: 'Callable[[Any], str | bool | None] | None' = None, restart_required: 'bool' = False, visible_if: 'Callable[[Any], bool] | None' = None, enabled_if: 'Callable[[Any], bool] | None' = None, on_change: 'Callable[..., None] | None' = None)

## `UIStyle`

Single owner of theme, filter, zoom, transparency, motion and interface font.

## `Motion`

Public symbol.

## `SmoothHoverMixin`

Mix in *before* the Qt widget class. Reads self._hv/_pr/_ck/_fr in

## `WrapDelegate`

Word-wrap item text and auto-size each row.

## `SectionedNav`

QWidget(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, modal: bool | None = None, windowModality: PySide6.QtCore.Qt.WindowModality | None = None, enabled: bool | None = None, geometry: PySide6.QtCore.QRect | None = None, frameGeometry: PySide6.QtCore.QRect | None = None, normalGeometry: PySide6.QtCore.QRect | None = None, x: int | None = None, y: int | None = None, pos: PySide6.QtCore.QPoint | None = None, frameSize: PySide6.QtCore.QSize | None = None, size: PySide6.QtCore.QSize | None = None, width: int | None = None, height: int | None = None, rect: PySide6.QtCore.QRect | None = None, childrenRect: PySide6.QtCore.QRect | None = None, childrenRegion: PySide6.QtGui.QRegion | None = None, sizePolicy: PySide6.QtWidgets.QSizePolicy | None = None, minimumSize: PySide6.QtCore.QSize | None = None, maximumSize: PySide6.QtCore.QSize | None = None, minimumWidth: int | None = None, minimumHeight: int | None = None, maximumWidth: int | None = None, maximumHeight: int | None = None, sizeIncrement: PySide6.QtCore.QSize | None = None, baseSize: PySide6.QtCore.QSize | None = None, palette: PySide6.QtGui.QPalette | None = None, font: PySide6.QtGui.QFont | None = None, cursor: PySide6.QtGui.QCursor | None = None, mouseTracking: bool | None = None, tabletTracking: bool | None = None, isActiveWindow: bool | None = None, focusPolicy: PySide6.QtCore.Qt.FocusPolicy | None = None, focus: bool | None = None, contextMenuPolicy: PySide6.QtCore.Qt.ContextMenuPolicy | None = None, updatesEnabled: bool | None = None, visible: bool | None = None, minimized: bool | None = None, maximized: bool | None = None, fullScreen: bool | None = None, sizeHint: PySide6.QtCore.QSize | None = None, minimumSizeHint: PySide6.QtCore.QSize | None = None, acceptDrops: bool | None = None, windowTitle: str | None = None, windowIcon: PySide6.QtGui.QIcon | None = None, windowIconText: str | None = None, windowOpacity: float | None = None, windowModified: bool | None = None, toolTip: str | None = None, toolTipDuration: int | None = None, statusTip: str | None = None, whatsThis: str | None = None, accessibleName: str | None = None, accessibleDescription: str | None = None, accessibleIdentifier: str | None = None, layoutDirection: PySide6.QtCore.Qt.LayoutDirection | None = None, autoFillBackground: bool | None = None, styleSheet: str | None = None, locale: PySide6.QtCore.QLocale | None = None, windowFilePath: str | None = None, inputMethodHints: PySide6.QtCore.Qt.InputMethodHint | None = None) -> None

## `__version__`

str(object='') -> str

## `MaterialCard`

Material Design 3 Card.

## `CardVariant`

Card variant types.

## `MaterialChip`

Material Design 3 Chip.

## `ChipVariant`

Chip variant types.

## `MaterialBottomSheet`

A sheet anchored to the bottom of a parent widget.

## `SheetType`

Create a collection of name/value pairs.

## `MaterialNavigationRail`

Material Design 3 Navigation Rail.

## `NavigationItem`

A navigation item for the rail.

## `MaterialButton`

Material Design 3 Button.

## `ButtonVariant`

Button variant types.

## `ButtonSize`

Button size presets.

## `MaterialTextField`

Material Design 3 Text Field.

## `TextFieldVariant`

Text field variant types.

## `MaterialSwitch`

Accessible switch semantics on top of Qt's keyboard-operable checkbox.

## `MaterialBadge`

QLabel(self, text: str, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, textFormat: PySide6.QtCore.Qt.TextFormat | None = None, pixmap: PySide6.QtGui.QPixmap | None = None, scaledContents: bool | None = None, alignment: PySide6.QtCore.Qt.AlignmentFlag | None = None, wordWrap: bool | None = None, margin: int | None = None, indent: int | None = None, openExternalLinks: bool | None = None, textInteractionFlags: PySide6.QtCore.Qt.TextInteractionFlag | None = None, hasSelectedText: bool | None = None, selectedText: str | None = None) -> None

## `MaterialProgressRing`

A lightweight determinate ring; set value=None for an indeterminate visual.

## `MaterialSegmentedControl`

QWidget(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, modal: bool | None = None, windowModality: PySide6.QtCore.Qt.WindowModality | None = None, enabled: bool | None = None, geometry: PySide6.QtCore.QRect | None = None, frameGeometry: PySide6.QtCore.QRect | None = None, normalGeometry: PySide6.QtCore.QRect | None = None, x: int | None = None, y: int | None = None, pos: PySide6.QtCore.QPoint | None = None, frameSize: PySide6.QtCore.QSize | None = None, size: PySide6.QtCore.QSize | None = None, width: int | None = None, height: int | None = None, rect: PySide6.QtCore.QRect | None = None, childrenRect: PySide6.QtCore.QRect | None = None, childrenRegion: PySide6.QtGui.QRegion | None = None, sizePolicy: PySide6.QtWidgets.QSizePolicy | None = None, minimumSize: PySide6.QtCore.QSize | None = None, maximumSize: PySide6.QtCore.QSize | None = None, minimumWidth: int | None = None, minimumHeight: int | None = None, maximumWidth: int | None = None, maximumHeight: int | None = None, sizeIncrement: PySide6.QtCore.QSize | None = None, baseSize: PySide6.QtCore.QSize | None = None, palette: PySide6.QtGui.QPalette | None = None, font: PySide6.QtGui.QFont | None = None, cursor: PySide6.QtGui.QCursor | None = None, mouseTracking: bool | None = None, tabletTracking: bool | None = None, isActiveWindow: bool | None = None, focusPolicy: PySide6.QtCore.Qt.FocusPolicy | None = None, focus: bool | None = None, contextMenuPolicy: PySide6.QtCore.Qt.ContextMenuPolicy | None = None, updatesEnabled: bool | None = None, visible: bool | None = None, minimized: bool | None = None, maximized: bool | None = None, fullScreen: bool | None = None, sizeHint: PySide6.QtCore.QSize | None = None, minimumSizeHint: PySide6.QtCore.QSize | None = None, acceptDrops: bool | None = None, windowTitle: str | None = None, windowIcon: PySide6.QtGui.QIcon | None = None, windowIconText: str | None = None, windowOpacity: float | None = None, windowModified: bool | None = None, toolTip: str | None = None, toolTipDuration: int | None = None, statusTip: str | None = None, whatsThis: str | None = None, accessibleName: str | None = None, accessibleDescription: str | None = None, accessibleIdentifier: str | None = None, layoutDirection: PySide6.QtCore.Qt.LayoutDirection | None = None, autoFillBackground: bool | None = None, styleSheet: str | None = None, locale: PySide6.QtCore.QLocale | None = None, windowFilePath: str | None = None, inputMethodHints: PySide6.QtCore.Qt.InputMethodHint | None = None) -> None

## `MaterialEmptyState`

QFrame(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, frameShape: PySide6.QtWidgets.QFrame.Shape | None = None, frameShadow: PySide6.QtWidgets.QFrame.Shadow | None = None, lineWidth: int | None = None, midLineWidth: int | None = None, frameWidth: int | None = None, frameRect: PySide6.QtCore.QRect | None = None) -> None

## `MaterialDataTable`

Accessible table wrapper with sensible defaults and theme-reactive grid styling.

## `MaterialInfoBar`

QFrame(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, frameShape: PySide6.QtWidgets.QFrame.Shape | None = None, frameShadow: PySide6.QtWidgets.QFrame.Shadow | None = None, lineWidth: int | None = None, midLineWidth: int | None = None, frameWidth: int | None = None, frameRect: PySide6.QtCore.QRect | None = None) -> None

## `MaterialCheckbox`

Keyboard-native checkbox with an explicit focus indicator and theme binding.

## `MaterialListItem`

Reusable two-line list row with optional leading and trailing widgets.

## `MaterialDialog`

Accessible themed dialog with an owned content slot and standard buttons.

## `FluentCard`

Fluent Design Card.

## `FluentAcrylicEffect`

Fluent Design Acrylic Effect.

## `AcrylicWidget`

A widget with acrylic background effect.

## `AcrylicType`

Acrylic material type.

## `FluentDepthEffect`

Fluent Design Depth Effect.

## `DepthCard`

A card with depth effect and optional mouse/keyboard activation.

## `DepthLevel`

Depth/elevation levels for Fluent Design.

## `FluentButton`

Fluent Design Button.

## `FluentRevealFocus`

Fluent Design Reveal Focus effect.

## `RevealFocusWrapper`

Overlay a reveal border over a child widget without stealing its input.

## `FluentSwitch`

Accessible switch semantics on top of Qt's keyboard-operable checkbox.

## `FluentBadge`

QLabel(self, text: str, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, textFormat: PySide6.QtCore.Qt.TextFormat | None = None, pixmap: PySide6.QtGui.QPixmap | None = None, scaledContents: bool | None = None, alignment: PySide6.QtCore.Qt.AlignmentFlag | None = None, wordWrap: bool | None = None, margin: int | None = None, indent: int | None = None, openExternalLinks: bool | None = None, textInteractionFlags: PySide6.QtCore.Qt.TextInteractionFlag | None = None, hasSelectedText: bool | None = None, selectedText: str | None = None) -> None

## `FluentProgressRing`

A lightweight determinate ring; set value=None for an indeterminate visual.

## `FluentSegmentedControl`

QWidget(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, modal: bool | None = None, windowModality: PySide6.QtCore.Qt.WindowModality | None = None, enabled: bool | None = None, geometry: PySide6.QtCore.QRect | None = None, frameGeometry: PySide6.QtCore.QRect | None = None, normalGeometry: PySide6.QtCore.QRect | None = None, x: int | None = None, y: int | None = None, pos: PySide6.QtCore.QPoint | None = None, frameSize: PySide6.QtCore.QSize | None = None, size: PySide6.QtCore.QSize | None = None, width: int | None = None, height: int | None = None, rect: PySide6.QtCore.QRect | None = None, childrenRect: PySide6.QtCore.QRect | None = None, childrenRegion: PySide6.QtGui.QRegion | None = None, sizePolicy: PySide6.QtWidgets.QSizePolicy | None = None, minimumSize: PySide6.QtCore.QSize | None = None, maximumSize: PySide6.QtCore.QSize | None = None, minimumWidth: int | None = None, minimumHeight: int | None = None, maximumWidth: int | None = None, maximumHeight: int | None = None, sizeIncrement: PySide6.QtCore.QSize | None = None, baseSize: PySide6.QtCore.QSize | None = None, palette: PySide6.QtGui.QPalette | None = None, font: PySide6.QtGui.QFont | None = None, cursor: PySide6.QtGui.QCursor | None = None, mouseTracking: bool | None = None, tabletTracking: bool | None = None, isActiveWindow: bool | None = None, focusPolicy: PySide6.QtCore.Qt.FocusPolicy | None = None, focus: bool | None = None, contextMenuPolicy: PySide6.QtCore.Qt.ContextMenuPolicy | None = None, updatesEnabled: bool | None = None, visible: bool | None = None, minimized: bool | None = None, maximized: bool | None = None, fullScreen: bool | None = None, sizeHint: PySide6.QtCore.QSize | None = None, minimumSizeHint: PySide6.QtCore.QSize | None = None, acceptDrops: bool | None = None, windowTitle: str | None = None, windowIcon: PySide6.QtGui.QIcon | None = None, windowIconText: str | None = None, windowOpacity: float | None = None, windowModified: bool | None = None, toolTip: str | None = None, toolTipDuration: int | None = None, statusTip: str | None = None, whatsThis: str | None = None, accessibleName: str | None = None, accessibleDescription: str | None = None, accessibleIdentifier: str | None = None, layoutDirection: PySide6.QtCore.Qt.LayoutDirection | None = None, autoFillBackground: bool | None = None, styleSheet: str | None = None, locale: PySide6.QtCore.QLocale | None = None, windowFilePath: str | None = None, inputMethodHints: PySide6.QtCore.Qt.InputMethodHint | None = None) -> None

## `FluentEmptyState`

QFrame(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, frameShape: PySide6.QtWidgets.QFrame.Shape | None = None, frameShadow: PySide6.QtWidgets.QFrame.Shadow | None = None, lineWidth: int | None = None, midLineWidth: int | None = None, frameWidth: int | None = None, frameRect: PySide6.QtCore.QRect | None = None) -> None

## `FluentDataTable`

Accessible table wrapper with sensible defaults and theme-reactive grid styling.

## `FluentInfoBar`

QFrame(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, frameShape: PySide6.QtWidgets.QFrame.Shape | None = None, frameShadow: PySide6.QtWidgets.QFrame.Shadow | None = None, lineWidth: int | None = None, midLineWidth: int | None = None, frameWidth: int | None = None, frameRect: PySide6.QtCore.QRect | None = None) -> None

## `FluentCheckbox`

Keyboard-native checkbox with an explicit focus indicator and theme binding.

## `FluentListItem`

Reusable two-line list row with optional leading and trailing widgets.

## `FluentDialog`

Accessible themed dialog with an owned content slot and standard buttons.

## `FluentTextField`

Fluent text input with a scoped theme subscription and accessible name.

## `FluentNavigationView`

Compact keyboard-operable navigation list for Fluent-style application pages.

## `FluentCommandBar`

Horizontal row of keyboard-accessible contextual actions.

## `AnimationManager`

Manages animations for widgets with a clean API.

## `Easing`

Easing functions for animations.

## `Transition`

Configuration for a UI transition.

## `DesignSystem`

A complete design system with tokens and configuration.

## `DesignToken`

A single design token with metadata.

## `DesignTokenRegistry`

An application-owned registry for design-system token profiles.

## `create_fluent_tokens`

Create Fluent Design tokens.

## `create_material_tokens`

Create Material Design 3 design tokens.

## `BadgeTone`

Create a collection of name/value pairs.

## `DataTable`

Accessible table wrapper with sensible defaults and theme-reactive grid styling.

## `EmptyState`

QFrame(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, frameShape: PySide6.QtWidgets.QFrame.Shape | None = None, frameShadow: PySide6.QtWidgets.QFrame.Shadow | None = None, lineWidth: int | None = None, midLineWidth: int | None = None, frameWidth: int | None = None, frameRect: PySide6.QtCore.QRect | None = None) -> None

## `InfoBar`

QFrame(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, frameShape: PySide6.QtWidgets.QFrame.Shape | None = None, frameShadow: PySide6.QtWidgets.QFrame.Shadow | None = None, lineWidth: int | None = None, midLineWidth: int | None = None, frameWidth: int | None = None, frameRect: PySide6.QtCore.QRect | None = None) -> None

## `ProgressRing`

A lightweight determinate ring; set value=None for an indeterminate visual.

## `SegmentedControl`

QWidget(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, modal: bool | None = None, windowModality: PySide6.QtCore.Qt.WindowModality | None = None, enabled: bool | None = None, geometry: PySide6.QtCore.QRect | None = None, frameGeometry: PySide6.QtCore.QRect | None = None, normalGeometry: PySide6.QtCore.QRect | None = None, x: int | None = None, y: int | None = None, pos: PySide6.QtCore.QPoint | None = None, frameSize: PySide6.QtCore.QSize | None = None, size: PySide6.QtCore.QSize | None = None, width: int | None = None, height: int | None = None, rect: PySide6.QtCore.QRect | None = None, childrenRect: PySide6.QtCore.QRect | None = None, childrenRegion: PySide6.QtGui.QRegion | None = None, sizePolicy: PySide6.QtWidgets.QSizePolicy | None = None, minimumSize: PySide6.QtCore.QSize | None = None, maximumSize: PySide6.QtCore.QSize | None = None, minimumWidth: int | None = None, minimumHeight: int | None = None, maximumWidth: int | None = None, maximumHeight: int | None = None, sizeIncrement: PySide6.QtCore.QSize | None = None, baseSize: PySide6.QtCore.QSize | None = None, palette: PySide6.QtGui.QPalette | None = None, font: PySide6.QtGui.QFont | None = None, cursor: PySide6.QtGui.QCursor | None = None, mouseTracking: bool | None = None, tabletTracking: bool | None = None, isActiveWindow: bool | None = None, focusPolicy: PySide6.QtCore.Qt.FocusPolicy | None = None, focus: bool | None = None, contextMenuPolicy: PySide6.QtCore.Qt.ContextMenuPolicy | None = None, updatesEnabled: bool | None = None, visible: bool | None = None, minimized: bool | None = None, maximized: bool | None = None, fullScreen: bool | None = None, sizeHint: PySide6.QtCore.QSize | None = None, minimumSizeHint: PySide6.QtCore.QSize | None = None, acceptDrops: bool | None = None, windowTitle: str | None = None, windowIcon: PySide6.QtGui.QIcon | None = None, windowIconText: str | None = None, windowOpacity: float | None = None, windowModified: bool | None = None, toolTip: str | None = None, toolTipDuration: int | None = None, statusTip: str | None = None, whatsThis: str | None = None, accessibleName: str | None = None, accessibleDescription: str | None = None, accessibleIdentifier: str | None = None, layoutDirection: PySide6.QtCore.Qt.LayoutDirection | None = None, autoFillBackground: bool | None = None, styleSheet: str | None = None, locale: PySide6.QtCore.QLocale | None = None, windowFilePath: str | None = None, inputMethodHints: PySide6.QtCore.Qt.InputMethodHint | None = None) -> None

## `StatusBadge`

QLabel(self, text: str, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, textFormat: PySide6.QtCore.Qt.TextFormat | None = None, pixmap: PySide6.QtGui.QPixmap | None = None, scaledContents: bool | None = None, alignment: PySide6.QtCore.Qt.AlignmentFlag | None = None, wordWrap: bool | None = None, margin: int | None = None, indent: int | None = None, openExternalLinks: bool | None = None, textInteractionFlags: PySide6.QtCore.Qt.TextInteractionFlag | None = None, hasSelectedText: bool | None = None, selectedText: str | None = None) -> None

## `SwitchControl`

Accessible switch semantics on top of Qt's keyboard-operable checkbox.

## `ThemeReactive`

Mixin for shared widgets: one scoped UIStyle subscription per instance.

## `CheckboxControl`

Keyboard-native checkbox with an explicit focus indicator and theme binding.

## `ListItem`

Reusable two-line list row with optional leading and trailing widgets.

## `ThemedDialog`

Accessible themed dialog with an owned content slot and standard buttons.

## `ActionInfo`

ActionInfo(id: 'str', title: 'str', category: 'str', description: 'str', shortcut: 'str', action: 'QAction')

## `ActionRegistry`

Owns named QActions so menus, toolbars and the command palette share them.

## `ShortcutManager`

Registers window-scoped shortcuts and supports deterministic teardown.

## `CommandPalette`

Search and invoke registered actions with Ctrl+K / a caller-owned shortcut.

## `LogEntry`

LogEntry(timestamp: 'datetime', level: 'str', logger: 'str', message: 'str')

## `LogModel`

QAbstractTableModel(self, /, parent: PySide6.QtCore.QObject | None = None) -> None

## `LogViewer`

QWidget(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, modal: bool | None = None, windowModality: PySide6.QtCore.Qt.WindowModality | None = None, enabled: bool | None = None, geometry: PySide6.QtCore.QRect | None = None, frameGeometry: PySide6.QtCore.QRect | None = None, normalGeometry: PySide6.QtCore.QRect | None = None, x: int | None = None, y: int | None = None, pos: PySide6.QtCore.QPoint | None = None, frameSize: PySide6.QtCore.QSize | None = None, size: PySide6.QtCore.QSize | None = None, width: int | None = None, height: int | None = None, rect: PySide6.QtCore.QRect | None = None, childrenRect: PySide6.QtCore.QRect | None = None, childrenRegion: PySide6.QtGui.QRegion | None = None, sizePolicy: PySide6.QtWidgets.QSizePolicy | None = None, minimumSize: PySide6.QtCore.QSize | None = None, maximumSize: PySide6.QtCore.QSize | None = None, minimumWidth: int | None = None, minimumHeight: int | None = None, maximumWidth: int | None = None, maximumHeight: int | None = None, sizeIncrement: PySide6.QtCore.QSize | None = None, baseSize: PySide6.QtCore.QSize | None = None, palette: PySide6.QtGui.QPalette | None = None, font: PySide6.QtGui.QFont | None = None, cursor: PySide6.QtGui.QCursor | None = None, mouseTracking: bool | None = None, tabletTracking: bool | None = None, isActiveWindow: bool | None = None, focusPolicy: PySide6.QtCore.Qt.FocusPolicy | None = None, focus: bool | None = None, contextMenuPolicy: PySide6.QtCore.Qt.ContextMenuPolicy | None = None, updatesEnabled: bool | None = None, visible: bool | None = None, minimized: bool | None = None, maximized: bool | None = None, fullScreen: bool | None = None, sizeHint: PySide6.QtCore.QSize | None = None, minimumSizeHint: PySide6.QtCore.QSize | None = None, acceptDrops: bool | None = None, windowTitle: str | None = None, windowIcon: PySide6.QtGui.QIcon | None = None, windowIconText: str | None = None, windowOpacity: float | None = None, windowModified: bool | None = None, toolTip: str | None = None, toolTipDuration: int | None = None, statusTip: str | None = None, whatsThis: str | None = None, accessibleName: str | None = None, accessibleDescription: str | None = None, accessibleIdentifier: str | None = None, layoutDirection: PySide6.QtCore.Qt.LayoutDirection | None = None, autoFillBackground: bool | None = None, styleSheet: str | None = None, locale: PySide6.QtCore.QLocale | None = None, windowFilePath: str | None = None, inputMethodHints: PySide6.QtCore.Qt.InputMethodHint | None = None) -> None

## `QtLogHandler`

Thread-safe logging handler; Qt queues worker-thread records to the model.

## `Notification`

Notification(title: 'str', message: 'str', severity: 'Severity' = 'info', created_at: 'datetime' = datetime.datetime(1, 1, 1, 0, 0, tzinfo=datetime.timezone.utc))

## `NotificationCenter`

QObject(self, /, parent: PySide6.QtCore.QObject | None = None, *, objectName: str | None = None) -> None

## `Toast`

QFrame(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, frameShape: PySide6.QtWidgets.QFrame.Shape | None = None, frameShadow: PySide6.QtWidgets.QFrame.Shadow | None = None, lineWidth: int | None = None, midLineWidth: int | None = None, frameWidth: int | None = None, frameRect: PySide6.QtCore.QRect | None = None) -> None

## `PluginManager`

Loads Python entry points only when asked; failures never abort the host app.

## `PluginResult`

PluginResult(name: 'str', group: 'str', loaded: 'bool', value: 'Any' = None, error: 'str' = '')

## `ConfigProfileManager`

Persist validated preference profiles without ever serializing secrets.

## `ProfileError`

Inappropriate argument value (of correct type).

## `ThemeEditorDialog`

QDialog(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, sizeGripEnabled: bool | None = None, modal: bool | None = None) -> None

## `TrayService`

Public symbol.

## `adopt_main_window`

Bind an already-created window to the active Prefs/UIStyle context.

## `apply_backdrop`

Ask Windows 11 for a Mica/Acrylic backdrop behind *window* (best effort).

## `best_text_on`

Whichever of *light* / *dark* reads better on *bg* (by real contrast).

## `contrast_ratio`

WCAG contrast ratio, 1..21.

## `ensure_contrast`

Nudge *fg* away from *bg* until the WCAG ratio reaches *minimum*.

## `is_valid_color`

True for ``#rgb``, ``#rrggbb`` and the few supported names.

## `set_accessible`

Set screen-reader metadata and ensure a meaningful focus policy.

## `set_focus_ring`

Toggle the semantic focus-ring property used by the shell stylesheet.

## `tr`

Translate a user-facing string through Qt's installed translators.

## `install_catalog`

Install a Qt ``.qm`` catalog and mirror widgets for right-to-left locales.

## `set_locale_direction`

Set application layout direction from a BCP-47 or Qt locale identifier.

## `capabilities`

The active capability set (override-aware, cheap to call).

## `override_capabilities`

Force capabilities (tests, screenshots). Pass ``None`` to go back to detection.

## `apply_color_filter`

Run every colour of a palette through the preset + adjusters.

## `blend`

Linear mix: ``t=0`` gives *a*, ``t=1`` gives *b*.

## `css_color`

Hex colour, or ``rgba()`` when translucent (QSS wants alpha as 0-255).

## `get_prefs`

The running app's Prefs (available once make_shell()/run() started).

## `get_ui`

The running app's UIStyle (available once make_shell()/run() started).

## `make_font`

Public symbol.

## `make_palette`

Public symbol.

## `make_shell`

Build the app + window WITHOUT showing it or entering the event loop.

## `register_filter`

Public symbol.

## `register_icon`

Add a rail/title-bar glyph: `factory()` returns a stroke path in a 24x24 box.

## `register_theme`

Add (or replace) a theme. Call before building the window.

## `export_theme_pack`

Serialize selected themes (or all registered themes) to a portable JSON pack.

## `import_theme_pack`

Validate a complete theme pack before registering any of its themes.

## `save_theme_pack`

Atomically save a portable theme pack and return its absolute path.

## `load_theme_directory`

Load all valid ``*.json`` theme packs from a directory; return readable errors.

## `run`

Create the app, apply theme/font, show the window, run the event loop.

## `run_widget`

Fast path: host an existing widget in the shell.

## `shortcut_text`

Platform-native text for a shortcut (Ctrl+B -> ⌘B on macOS).

## `TrafficLights`

QWidget(self, /, parent: PySide6.QtWidgets.QWidget | None = None, f: PySide6.QtCore.Qt.WindowType = Default(Qt.WindowFlags), *, modal: bool | None = None, windowModality: PySide6.QtCore.Qt.WindowModality | None = None, enabled: bool | None = None, geometry: PySide6.QtCore.QRect | None = None, frameGeometry: PySide6.QtCore.QRect | None = None, normalGeometry: PySide6.QtCore.QRect | None = None, x: int | None = None, y: int | None = None, pos: PySide6.QtCore.QPoint | None = None, frameSize: PySide6.QtCore.QSize | None = None, size: PySide6.QtCore.QSize | None = None, width: int | None = None, height: int | None = None, rect: PySide6.QtCore.QRect | None = None, childrenRect: PySide6.QtCore.QRect | None = None, childrenRegion: PySide6.QtGui.QRegion | None = None, sizePolicy: PySide6.QtWidgets.QSizePolicy | None = None, minimumSize: PySide6.QtCore.QSize | None = None, maximumSize: PySide6.QtCore.QSize | None = None, minimumWidth: int | None = None, minimumHeight: int | None = None, maximumWidth: int | None = None, maximumHeight: int | None = None, sizeIncrement: PySide6.QtCore.QSize | None = None, baseSize: PySide6.QtCore.QSize | None = None, palette: PySide6.QtGui.QPalette | None = None, font: PySide6.QtGui.QFont | None = None, cursor: PySide6.QtGui.QCursor | None = None, mouseTracking: bool | None = None, tabletTracking: bool | None = None, isActiveWindow: bool | None = None, focusPolicy: PySide6.QtCore.Qt.FocusPolicy | None = None, focus: bool | None = None, contextMenuPolicy: PySide6.QtCore.Qt.ContextMenuPolicy | None = None, updatesEnabled: bool | None = None, visible: bool | None = None, minimized: bool | None = None, maximized: bool | None = None, fullScreen: bool | None = None, sizeHint: PySide6.QtCore.QSize | None = None, minimumSizeHint: PySide6.QtCore.QSize | None = None, acceptDrops: bool | None = None, windowTitle: str | None = None, windowIcon: PySide6.QtGui.QIcon | None = None, windowIconText: str | None = None, windowOpacity: float | None = None, windowModified: bool | None = None, toolTip: str | None = None, toolTipDuration: int | None = None, statusTip: str | None = None, whatsThis: str | None = None, accessibleName: str | None = None, accessibleDescription: str | None = None, accessibleIdentifier: str | None = None, layoutDirection: PySide6.QtCore.Qt.LayoutDirection | None = None, autoFillBackground: bool | None = None, styleSheet: str | None = None, locale: PySide6.QtCore.QLocale | None = None, windowFilePath: str | None = None, inputMethodHints: PySide6.QtCore.Qt.InputMethodHint | None = None) -> None

## `WidgetShell`

Shell frame driven by a ``PAGES`` mapping instead of demo content.

## `install_hover_tips`

Call once after creating QApplication.

## `tip`

Convenience: set a structured tip on any widget.

## `set_tip_mode`

Public symbol.

## `VRIEViewer`

View-only rich document surface with smooth streaming.

## `VRIESidePanel`

Right-hand 'Recents' panel: label, search field, card list.

## `VRIEWorkspace`

Viewer plus a collapsible Recents panel — one embeddable unit.

## `markdown_to_html`

Small Markdown subset → HTML: headings, lists, quotes, code fences,

## `PillScrollBar`

Draw a rounded track and thumb while retaining native scrollbar behavior.

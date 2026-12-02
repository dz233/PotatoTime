"""集中管理主题，控件和计时环共用相同配色。"""

THEMES = {
    "light": dict(name="清爽浅色", bg="#f3f5fa", card="#ffffff", text="#252c39", muted="#657187", line="#e2e7f0", accent="#0078d4", hover="#edf5ff", side="#ffffff", second="#ffffff", third="#ffffff"),
    "dark": dict(name="静夜深色", bg="#171b24", card="#222835", text="#edf0f7", muted="#a5afc1", line="#394254", accent="#449de4", hover="#29374b", side="#222835", second="#222835", third="#222835"),
    "newsprint": dict(name="报刊纸", bg="#f4f0e7", card="#fffcf5", text="#332d27", muted="#766655", line="#ddd3c4", accent="#965133", hover="#eee3d3", side="#eae3d6", second="#faf4e7", third="#fffcf5"),
    "dopamine": dict(name="多巴胺", bg="#fff7fb", card="#f0eaff", text="#302742", muted="#71647f", line="#dcd0eb", accent="#7250b2", hover="#e2d5fa", side="#e7f3ff", second="#e4f5eb", third="#fff3cf"),
}


def palette(value="light"):
    key = ("dark" if value else "light") if isinstance(value, bool) else value
    return THEMES.get(key, THEMES["light"])


def stylesheet(value="light"):
    p = palette(value)
    return f"""
    QWidget {{font-size:13px;color:{p['text']};}}
    QMainWindow,QDialog {{background:{p['bg']};}}
    QWidget#sidebar {{background:{p['side']};border-right:1px solid {p['line']};}}
    QFrame#card,QWidget#card {{background:{p['card']};border:1px solid {p['line']};border-radius:14px;}}
    QFrame#card[colorRole="second"] {{background:{p['second']};}}
    QFrame#card[colorRole="third"] {{background:{p['third']};}}
    QLabel#heading {{font-size:26px;font-weight:600;}}
    QLabel#subheading {{font-size:17px;font-weight:600;}}
    QLabel#muted {{color:{p['muted']};}}
    QLabel#stat {{font-size:24px;font-weight:600;color:{p['accent']};}}
    QPushButton {{background:{p['card']};border:1px solid {p['line']};border-radius:7px;padding:8px 14px;}}
    QPushButton:hover {{border-color:{p['accent']};background:{p['hover']};}}
    QPushButton:disabled {{color:{p['muted']};}}
    QPushButton#primary {{background:{p['accent']};color:white;border:none;}}
    QPushButton#primary:hover {{background:{p['accent']};}}
    QPushButton#primary:disabled {{background:#91abc8;color:#edf3fa;}}
    QPushButton#nav {{text-align:left;padding:13px 20px;border:none;background:transparent;}}
    QPushButton#nav:checked {{background:{p['hover']};color:{p['accent']};font-weight:600;}}
    QPushButton#mode:checked {{background:{p['hover']};color:{p['accent']};border:1px solid {p['accent']};font-weight:600;}}
    QLineEdit,QPlainTextEdit,QSpinBox,QDoubleSpinBox,QComboBox,QDateEdit,QDateTimeEdit {{background:{p['card']};border:1px solid {p['line']};border-radius:6px;padding:6px;selection-background-color:{p['accent']};}}
    QCalendarWidget, QCalendarWidget QTableView {{background:{p['card']};selection-background-color:{p['accent']};selection-color:white;}}
    QCalendarWidget QWidget#qt_calendar_navigationbar {{background:{p['bg']};}}
    QTableWidget,QTreeWidget,QListWidget {{background:{p['card']};border:1px solid {p['line']};border-radius:8px;alternate-background-color:{p['bg']};}}
    QHeaderView::section {{background:{p['bg']};border:none;padding:9px;color:{p['muted']};}}
    QTableWidget::item,QTreeWidget::item,QListWidget::item {{padding:7px;}}
    QScrollArea {{border:none;background:transparent;}}
    QScrollArea > QWidget > QWidget {{background:transparent;}}
    QStatusBar {{background:{p['card']};color:{p['muted']};}}
    QToolTip {{background:{p['card']};color:{p['text']};border:1px solid {p['line']};}}
    """ + ("QLabel#heading {font-family:'Georgia';}" if value == "newsprint" else "")

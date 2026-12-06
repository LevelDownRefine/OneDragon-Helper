"""单脚本配置弹窗（SingleScriptConfigDialog）。

自包含模块：样式常量（原 src/gui/theme.py 子集）与工具函数（styled_msg_box，
原 src/gui/utils.py）已并入本文件（2026-08-16），src/gui 其余
模块随之删除。依赖仅剩 config/service 业务层与 PySide6。

对外接口：
- ``SingleScriptConfigDialog``：单脚本配置弹窗（名称/路径/类型/参数/完成检测/
  关闭脚本/关闭游戏/阻塞/游戏进程/每周超时/任务开关），保存后经 ``pending_changes`` 返回，
  写盘由调用方经 ``AppService.update_script`` 委托 ``src.service.script_service.update``。脚本删除改由左侧列表交互完成。
- 「启动全部」前的运行确认弹窗已独立为 ``src/gui/run_confirm_dialog.py``
  （单一职责：仅承载运行前确认交互，复用本模块的基类与主题常量）。
"""

import os
import webbrowser
from copy import deepcopy

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QIntValidator,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from src.service.app_service import AppService
from src.service.script_service import InvalidScript, ScriptEdit

# ═══════════════════════ 弹窗样式（原 src/gui/theme.py 子集，2026-08-16 并入）═══════
# 与 QML Theme.js 保持同一套蓝灰配色。
DARK_BLUE = "#306CD0"  # 深蓝（主按钮 hover / pressed）
BLUE = "#3E83EE"  # 蓝色（主按钮 / 焦点 / 悬停描边）
SKY_BLUE = "#8CB9FF"  # 高亮文字 / 图标

TEXT = "#F2F6FC"  # 正文
TEXT_MUTED = "#A4B3C8"  # 次要文字
TEXT_FAINT = "#4A5568"  # 弱文字 / 占位
BG_INPUT = "#1D2B40"  # 输入框底（比卡片底略亮）
BG_CARD = "#121D2E"  # 卡片底
BG_DIALOG = "#EB121D2E"  # 与 QML Theme.panel 一致，背景半透明，文字保持不透明
BG_HOVER = "#2B405C"  # 悬停底
BORDER = "#36465E"  # 中性边框
DISABLED = "#2A3040"  # 禁用底色
BORDER_WIDTH = "1px"  # 统一边框宽度（QSS 模板引用）

FONT_FAMILY = '"Microsoft YaHei", "Segoe UI", sans-serif'

FONT_SIZE_BODY = 11  # 正文：输入框 / 下拉框 / 表单标签
FONT_SIZE_BTN = 12  # 按钮：主 / 次级 / 危险

LABEL_WIDTH = 64  # 表单标签固定宽


def make_font(*, size: int = FONT_SIZE_BODY, bold: bool = False) -> QFont:
    """统一构造像素字号的 QFont（避免 point size 与 QSS px 差异 + 字体名硬编码）。"""
    font = QFont("Microsoft YaHei")
    font.setPixelSize(size)
    if bold:
        font.setBold(True)
    return font


def primary_button_qss(*, radius: int = 10, font_size: int = FONT_SIZE_BTN) -> str:
    """主按钮：钢蓝纯色底 + 白字（平面风格，无渐变）。"""
    return f"""
        QPushButton {{
            background: {BLUE};
            color: white;
            border: none;
            border-radius: {radius}px;
            font-size: {font_size}px;
        }}
        QPushButton:hover {{ background: {DARK_BLUE}; }}
        QPushButton:pressed {{ background: {DARK_BLUE}; }}
        QPushButton:disabled {{ background: {DISABLED}; color: #F0F3F8; }}
    """


def outlined_qss(
    *,
    selector: str = "QPushButton",
    accent: str = BLUE,
    radius: int = 8,
    font_size: int = FONT_SIZE_BODY,
    color: str = DARK_BLUE,
    border: str = BORDER,
    padding: str = "4px 10px",
) -> str:
    """轮廓控件模板（次级按钮 / 危险按钮共用）：透明底 + 圆角边框，hover 变色。"""
    return f"""
        {selector} {{
            border: {BORDER_WIDTH} solid {border};
            border-radius: {radius}px;
            background: transparent;
            font-family: {FONT_FAMILY};
            font-size: {font_size}px;
            color: {color};
            padding: {padding};
        }}
        {selector}:hover {{ border-color: {accent}; color: {accent}; }}
        {selector}:disabled {{ color: {TEXT_FAINT}; border-color: {DISABLED}; }}
    """


def line_edit_qss(
    *,
    radius: int = 8,
    font_size: int = FONT_SIZE_BODY,
    padding: str = "6px 12px",
) -> str:
    """文本输入框：深底圆角，focus 钢蓝边框。"""
    return f"""
        QLineEdit {{
            border: {BORDER_WIDTH} solid {BORDER};
            border-radius: {radius}px;
            padding: {padding};
            background: {BG_INPUT};
            font-size: {font_size}px;
            color: {TEXT};
            placeholder-text-color: {TEXT_MUTED};
            selection-background-color: {DARK_BLUE};
        }}
        QLineEdit:focus {{ border-color: {BLUE}; outline: none; }}
        QLineEdit:disabled {{
            color: {TEXT_FAINT}; background: {DISABLED}; border-color: {DISABLED};
        }}
    """


def small_line_edit_qss(
    *, radius: int = 6, font_size: int = FONT_SIZE_BODY, text_align: str = "center"
) -> str:
    """紧凑文本输入框（每周超时数字框）：居中或右对齐显示。"""
    return f"""
        QLineEdit {{
            border: {BORDER_WIDTH} solid {BORDER};
            border-radius: {radius}px;
            padding: 4px 8px;
            background: {BG_INPUT};
            font-size: {font_size}px;
            text-align: {text_align};
            color: {TEXT};
            placeholder-text-color: {TEXT_MUTED};
            selection-background-color: {DARK_BLUE};
        }}
        QLineEdit:focus {{ border-color: {BLUE}; outline: none; }}
        QLineEdit:disabled {{
            color: {TEXT_FAINT}; background: {DISABLED}; border-color: {DISABLED};
        }}
    """


def combo_box_qss(*, radius: int = 8, font_size: int = FONT_SIZE_BODY) -> str:
    """下拉框：深底灰边，drop-down 无独立边框。"""
    return f"""
        QComboBox {{
            border: {BORDER_WIDTH} solid {BORDER};
            border-radius: {radius}px;
            padding: 4px 12px;
            background: {BG_INPUT};
            font-size: {font_size}px;
            color: {TEXT};
        }}
        QComboBox:hover {{ border-color: {BLUE}; }}
        QComboBox::drop-down {{ border: none; width: 20px; }}
        QComboBox:disabled {{
            color: {TEXT_FAINT}; background: {DISABLED}; border-color: {DISABLED};
        }}
    """


def spin_box_qss(*, radius: int = 8, font_size: int = FONT_SIZE_BODY) -> str:
    """数字/时间输入框（QAbstractSpinBox 系）：深底圆角，悬停描边。"""
    return f"""
        QAbstractSpinBox {{
            border: {BORDER_WIDTH} solid {BORDER};
            border-radius: {radius}px;
            padding: 4px 12px;
            background: {BG_INPUT};
            font-size: {font_size}px;
            color: {TEXT};
            selection-background-color: {DARK_BLUE};
        }}
        QAbstractSpinBox:hover {{ border-color: {BLUE}; }}
        QAbstractSpinBox:disabled {{
            color: {TEXT_FAINT}; background: {DISABLED}; border-color: {DISABLED};
        }}
    """


def check_box_qss(*, size: int = 16) -> str:
    """复选框：自绘 indicator（深底灰框），checked 钢蓝填充，深色下清晰可辨。"""
    return f"""
        QCheckBox {{
            color: {TEXT};
            spacing: 8px;
            background: transparent;
        }}
        QCheckBox:disabled {{ color: {TEXT_FAINT}; }}
        QCheckBox::indicator {{
            width: {size}px; height: {size}px;
            border: {BORDER_WIDTH} solid {BORDER};
            border-radius: 4px;
            background: {BG_HOVER};
        }}
        QCheckBox::indicator:hover {{ border-color: {BLUE}; }}
        QCheckBox::indicator:checked {{
            background: {BLUE}; border-color: {BLUE};
        }}
        QCheckBox::indicator:checked:hover {{
            background: {SKY_BLUE}; border-color: {SKY_BLUE};
        }}
        QCheckBox::indicator:disabled {{
            background: {DISABLED}; border-color: {DISABLED};
        }}
    """


def rounded_dialog_qss(selector: str, *, radius: int = 12) -> str:
    """无边框弹窗的半透明深底模板：背景裁切 + 圆角描边。

    窗口设为无边框 + ``Qt.WA_TranslucentBackground`` 后，QSS 的 border-radius 把
    背景裁成圆角矩形、四角全透明；radius 须 ≤ 内容布局边距，否则角落内容被裁。
    表单弹窗与深色消息框共用此模板。
    """
    return f"""
        {selector} {{
            background-color: {BG_DIALOG};
            border: {BORDER_WIDTH} solid {BORDER};
            border-radius: {radius}px;
        }}
    """


def message_box_qss(*, radius: int = 10) -> str:
    """消息框：圆角深底白字 + 中性深色按钮（本体背景复用 rounded_dialog_qss）。"""
    return f"""
        {rounded_dialog_qss("QMessageBox", radius=radius)}
        QMessageBox QLabel {{ color: {TEXT}; background-color: transparent; }}
        QMessageBox QPushButton {{
            background-color: {BG_INPUT}; color: {TEXT};
            border: {BORDER_WIDTH} solid {BORDER}; border-radius: 6px; padding: 6px 16px;
        }}
        QMessageBox QPushButton:hover {{ background-color: {BG_HOVER}; }}
    """


# ═══════════════════════ 弹窗工具（原 src/gui/utils.py，2026-08-16 并入）════════
class FramelessWindowMixin:
    """无边框窗口基底：去掉系统标题栏，点击空白处可拖动（系统级 startSystemMove）。

    弹窗与主窗口（QML 无边框深色）视觉统一——native 标题栏是浅色，与深色窗体
    不协调；空白处按下即交给系统拖动，控件自身点击（按钮/输入框）已被消费，
    到不了这里。QWindow.startSystemMove 须在窗口已显示后调用。
    """

    def _make_frameless(self) -> None:
        self.setWindowFlags(self.windowFlags() | Qt.FramelessWindowHint)

    def _make_round_style(self, selector: str = "QDialog", *, radius: int = 12) -> None:
        """透明窗口 + 圆角深底背景；背景最终由 paintEvent 自绘（QSS 仅平台兜底）。"""
        self._round_radius = radius
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(rounded_dialog_qss(selector, radius=radius))

    def paintEvent(self, event) -> None:
        """自绘圆角深底：透明窗口下 QSS 背景不会自动绘制，必须显式画。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        radius = getattr(self, "_round_radius", 12)
        body = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(body, radius, radius)
        painter.fillPath(path, QColor(getattr(self, "_dialog_background", BG_DIALOG)))
        painter.setPen(QPen(QColor(BORDER), 1))
        painter.drawPath(path)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.windowHandle() is not None:
            self.windowHandle().startSystemMove()
            return
        super().mousePressEvent(event)


class _StyledMessageBox(FramelessWindowMixin, QMessageBox):
    """深色无边框消息框：样式 + 空白拖动（供 styled_msg_box 使用）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._make_frameless()
        self._make_round_style("QMessageBox", radius=10)


def styled_msg_box(parent, icon, title, text):
    """构造一个样式固定的深色消息框（无边框，带图标），直接 .exec() 即可。"""
    box = _StyledMessageBox(parent)
    box.setIcon(icon)
    box.setWindowTitle(title)
    box.setText(text)
    box.setTextFormat(Qt.PlainText)
    box.setStyleSheet(message_box_qss())
    return box


def choose_script_to_add(presets):
    """返回已确认的添加参数，取消时返回 None。"""
    dialog = _ScriptPresetDialog(presets)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return dialog.selection


def show_warning(parent, text: str) -> None:
    """模态警告框（深色无边框样式，仅提示，不看结果直接返回）。"""
    styled_msg_box(parent, QMessageBox.Warning, "警告", text).exec()


# ═══════════════════════ 弹窗逻辑 ═══════════════════════════════════════════
# 脚本文件选择过滤器（路径选择弹窗用）
SCRIPT_FILE_FILTER = (
    "可执行文件 Executable files (*.exe *.bat *.py);;所有文件 All files (*.*)"
)

# 表单输入控件默认尺寸（限制 input 不拉满整个弹窗，保留右侧空白感）
INPUT_FIXED_W = 320
INPUT_FIXED_H = 30

# 下拉框选项
SCRIPT_TYPES = ["external", "python"]
CHECK_DONE_OPTIONS = ["game_or_script_closed", "script_closed", "game_closed"]

# 每周超时：周一到周日 7 个数字框，秒数上限 24h
WEEKDAY_SHORT_NAMES = ["一", "二", "三", "四", "五", "六", "日"]
MAX_DAILY_TIMEOUT_SECONDS = 86400


# 文件选择起始目录记忆：同一次会话记住上次选择的目录，避免每次都从系统默认目录弹起。
_last_dir = ""


def pick_file(parent, title: str, file_filter: str) -> str:
    """弹文件选择框，返回选中路径；取消返回空串。成功后记忆所在目录，下次以此起始。

    Args:
        parent: 父窗口。
        title: 文件框标题。
        file_filter: 文件类型过滤器（QFileDialog 过滤器语法）。
    """
    global _last_dir
    path, _ = QFileDialog.getOpenFileName(parent, title, _last_dir, file_filter)
    if path:
        _last_dir = os.path.dirname(path)
    return path


def _browse_script_file(parent, target_edit):
    """弹出文件选择对话框，选中后规范化为系统路径写入 target_edit"""
    file_path = pick_file(
        parent, "选择脚本文件", "脚本文件 (*.exe *.cmd *.bat *.py);;所有文件 (*.*)"
    )
    if file_path:
        target_edit.setText(os.path.normpath(file_path))


class FormDialogBase(FramelessWindowMixin, QDialog):
    """表单弹窗基类：共享样式常量与控件/label/按钮行构造（无边框深色）。"""

    _LINE_EDIT_STYLE = line_edit_qss()
    _COMBO_STYLE = combo_box_qss()
    _CHECK_STYLE = check_box_qss()
    _PRIMARY_BTN_STYLE = primary_button_qss(radius=6, font_size=FONT_SIZE_BODY)
    _SECONDARY_BTN_STYLE = outlined_qss(
        selector="QPushButton",
        radius=10,
        font_size=FONT_SIZE_BODY,
        color=TEXT,
        padding="0 16px",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self._make_frameless()
        self._make_round_style()
        self._pending = False

    def set_pending(self, pending):
        """提交期间保留表单，禁止取消已发出的写操作。"""
        self._pending = pending
        self.setEnabled(not pending)

    def reject(self):
        if not self._pending:
            super().reject()

    def closeEvent(self, event):
        if self._pending:
            event.ignore()
        else:
            super().closeEvent(event)

    def _make_label(self, text) -> QLabel:
        """构造固定宽度的表单字段标签（无边框透明背景）。"""
        label = QLabel(text)
        label.setFont(make_font(size=FONT_SIZE_BODY))
        label.setFixedWidth(LABEL_WIDTH)
        label.setStyleSheet(f"color: {TEXT}; border: none; background: transparent;")
        return label

    def _make_line_edit(
        self,
        *,
        placeholder: str = "",
        read_only: bool = False,
        width: int = INPUT_FIXED_W,
        height: int = INPUT_FIXED_H,
        style: str | None = None,
    ) -> QLineEdit:
        """构造统一样式的文本输入框（字体/尺寸/QSS 一次配齐）。"""
        edit = QLineEdit(self)
        edit.setFont(make_font(size=FONT_SIZE_BODY))
        if placeholder:
            edit.setPlaceholderText(placeholder)
        if read_only:
            edit.setReadOnly(True)
        edit.setFixedWidth(width)
        edit.setFixedHeight(height)
        edit.setStyleSheet(style or self._LINE_EDIT_STYLE)
        return edit

    def _make_combo(self, items: list[str]) -> QComboBox:
        """构造统一样式的下拉框（选项/字体/尺寸/QSS 一次配齐）。"""
        combo = QComboBox(self)
        combo.addItems(items)
        combo.setFont(make_font(size=FONT_SIZE_BODY))
        combo.setFixedWidth(INPUT_FIXED_W)
        combo.setFixedHeight(INPUT_FIXED_H)
        combo.setStyleSheet(self._COMBO_STYLE)
        return combo

    def _make_checkbox(self, text: str) -> QCheckBox:
        """构造统一样式的复选框（字体/QSS 一次配齐）。"""
        cb = QCheckBox(text, self)
        cb.setFont(make_font(size=FONT_SIZE_BODY))
        cb.setStyleSheet(self._CHECK_STYLE)
        return cb

    def _make_footer(
        self,
        primary_text: str,
        primary_slot,
        *,
        left_widgets: tuple = (),
        secondary_actions: tuple = (),
    ) -> QHBoxLayout:
        """附加次要操作紧挨取消按钮，主操作位于最右侧。"""
        footer = QHBoxLayout()
        footer.setSpacing(8)
        for w in left_widgets:
            footer.addWidget(w)

        footer.addStretch()
        for text, slot in (*secondary_actions, ("取消", self.reject)):
            button = QPushButton(text)
            button.setFixedHeight(28)
            button.setMinimumWidth(80)
            button.setFont(make_font(size=FONT_SIZE_BODY))
            button.setStyleSheet(self._SECONDARY_BTN_STYLE)
            button.clicked.connect(slot)
            footer.addWidget(button)

        primary_btn = QPushButton(primary_text)
        primary_btn.setFixedHeight(28)
        primary_btn.setMinimumWidth(80)
        primary_btn.setFont(make_font(size=FONT_SIZE_BTN, bold=True))
        primary_btn.setStyleSheet(self._PRIMARY_BTN_STYLE)
        primary_btn.clicked.connect(primary_slot)

        footer.addWidget(primary_btn)
        return footer

    def browse_file(self):
        """弹出文件选择对话框，选中后写入 self.path_input。"""
        _browse_script_file(self, self.path_input)


class _ScriptPresetDialog(FormDialogBase):
    def __init__(self, presets):
        super().__init__()
        self.setWindowTitle("添加脚本")
        self.selection = {}
        self.file_path = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.addWidget(self._make_label("快捷添加"))
        if presets:
            row = QHBoxLayout()
            self.combo = self._make_combo([])
            for item in presets:
                self.combo.addItem(item["display_name"], item["script_name"])
            row.addWidget(self.combo)
            add = QPushButton("添加")
            add.setStyleSheet(self._PRIMARY_BTN_STYLE)
            add.setFixedSize(100, INPUT_FIXED_H)
            add.clicked.connect(self._add_preset)
            row.addWidget(add)
            layout.addLayout(row)
        else:
            empty = QLabel("所有内置脚本均已添加。")
            empty.setStyleSheet(
                f"color: {TEXT_MUTED}; border: none; background: transparent;"
            )
            layout.addWidget(empty)

        layout.addWidget(self._make_label("从本地添加"))
        local_row = QHBoxLayout()
        self.browse = QPushButton("选择文件…")
        self.browse.setStyleSheet(self._SECONDARY_BTN_STYLE)
        self.browse.setFixedSize(INPUT_FIXED_W, INPUT_FIXED_H)
        self.browse.clicked.connect(self._choose_file)
        local_row.addWidget(self.browse)
        self.add_local = QPushButton("添加")
        self.add_local.setStyleSheet(self._PRIMARY_BTN_STYLE)
        self.add_local.setFixedSize(100, INPUT_FIXED_H)
        self.add_local.setEnabled(False)
        self.add_local.clicked.connect(self._add_file)
        local_row.addWidget(self.add_local)
        layout.addLayout(local_row)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel = QPushButton("取消")
        cancel.setStyleSheet(self._SECONDARY_BTN_STYLE)
        cancel.setMinimumSize(80, 28)
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        layout.addLayout(footer)

    def _add_preset(self):
        self.selection = {"preset": self.combo.currentData()}
        self.accept()

    def _choose_file(self):
        path = pick_file(self, "选择脚本文件", SCRIPT_FILE_FILTER)
        if path:
            self.file_path = path
            self.browse.setText(
                self.browse.fontMetrics().elidedText(
                    os.path.basename(path), Qt.ElideMiddle, INPUT_FIXED_W - 40
                )
            )
            self.browse.setToolTip(path)
            self.add_local.setEnabled(True)

    def _add_file(self):
        assert self.file_path
        self.selection = {"file_path": self.file_path}
        self.accept()


class CountdownConfirmDialogBase(FormDialogBase):
    """倒计时确认窗基类：显示即起倒计时，归零或点主按钮 → accept，取消/关窗 → reject。

    子类只需声明文案常量（窗口标题 / 主按钮文字 / 剩余秒模板），倒计时生命周期、
    WindowStaysOnTopHint、定时器起停全部由本基类托管。归零即 accept，是否执行
    由调用方据 exec() 结果决定（如启动全部 / 关机）。
    """

    _TITLE = ""
    _ACTION_TEXT = "确认"
    _HINT_TEMPLATE = "将在 {remain} 秒后…"

    def __init__(self, countdown: int, parent=None):
        super().__init__(parent)
        # 调用方仅在 countdown>0 时弹窗，0/负数是编程错误。
        assert countdown > 0
        self._remain = countdown

        self.setWindowTitle(self._TITLE)
        self.setWindowFlag(Qt.WindowStaysOnTopHint)
        self.setMinimumWidth(360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        self._label = QLabel(self)
        self._label.setFont(make_font(size=FONT_SIZE_BODY))
        self._label.setStyleSheet(f"color: {TEXT}; background: transparent;")
        layout.addWidget(self._label)

        layout.addLayout(self._make_footer(self._ACTION_TEXT, self.accept))

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._show_remain()

    def _show_remain(self) -> None:
        """按剩余秒数刷新文案。"""
        self._label.setText(self._HINT_TEMPLATE.format(remain=self._remain))

    def _tick(self) -> None:
        """每秒递减一秒；归零停表并接受（触发实际动作）。"""
        self._remain -= 1
        self._show_remain()
        if self._remain <= 0:
            self._timer.stop()
            self.accept()

    def showEvent(self, event) -> None:
        """显示即起倒计时（exec() 为模态，显示后才计时才不会提前流逝）。"""
        super().showEvent(event)
        self._timer.start()

    def hideEvent(self, event) -> None:
        """关闭即停表（accept/reject 都会走到），避免挂窗后定时器空转。"""
        self._timer.stop()
        super().hideEvent(event)


def task_groups(switches: list[dict], options: list[dict]) -> list[dict]:
    """按任务关联子设置；没有主开关的组仅显示名称，不虚构开关。"""
    groups = {}
    for row in options:
        name = row["group"]
        if name not in groups:
            groups[name] = {
                "name": name,
                "switches": [],
                "options": [],
                "tasks": row.get("tasks", [name]),
            }  # 旧响应按组名关联。
        groups[name]["options"].append(row)
    result = []
    seen = set()
    for switch in switches:
        matched = next(
            (group for group in groups.values() if switch["name"] in group["tasks"]),
            None,
        )
        if matched is None:
            result.append({"name": switch["name"], "switches": [switch], "options": []})
        else:
            matched["switches"].append(switch)
            if matched["name"] not in seen:
                result.append(matched)
                seen.add(matched["name"])
    result.extend(group for name, group in groups.items() if name not in seen)
    return result


class SingleScriptConfigDialog(FormDialogBase):
    """单个脚本的配置弹窗（路径选择 + 每周超时时间，删除改由左侧列表交互完成）。"""

    _TIMEOUT_INPUT_STYLE = small_line_edit_qss(text_align="right")
    downloadRequested = Signal()
    entryRequested = Signal(str)
    saveRequested = Signal(object)

    def __init__(
        self,
        script_name,
        display_name,
        script_path="",
        parent=None,
        app_service=None,
        edit_view=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"配置 {display_name}")

        self.script_name = (
            script_name  # 内部标识：exe 用进程名，脚本文件用 display_name
        )
        self.display_name = display_name  # 展示名
        self.script_path = script_path
        self._app_service = (app_service or AppService()) if edit_view is None else None
        self._edit_view = edit_view
        self.pending_changes: ScriptEdit | None = None
        # 原生任务开关：构造期读一次，init_ui 按它建行、load_data 按它回显
        self._switches = (
            edit_view["switches"]
            if edit_view is not None
            else self._app_service.get_script_switches(self.script_name)
        )
        self._task_options = (
            edit_view.get("task_options", [])  # 旧表单响应未包含附带选项。
            if edit_view is not None
            else self._app_service.get_script_options(self.script_name)
        )
        self._original_options = {
            row["id"]: deepcopy(row["value"]) for row in self._task_options
        }

        self.init_ui()
        self.load_data()

    _dialog_background = BG_CARD

    def browse_file(self):
        if not self._download_available:
            return super().browse_file()
        menu = QMenu(self)
        menu.setFont(self.path_input.font())
        menu.setStyleSheet(
            f"QMenu {{background: {BG_CARD}; color: {TEXT}; border: 1px solid {BORDER};}} QMenu::item {{padding: 5px 12px;}} QMenu::item:selected {{background: {BLUE};}}"
        )
        file = menu.addAction("选择启动文件")
        folder = menu.addAction("选择安装目录")
        selected = menu.exec(
            self.path_input.mapToGlobal(self.path_input.rect().bottomLeft())
        )
        menu.deleteLater()
        if selected == file:
            super().browse_file()
        elif selected == folder:
            directory = QFileDialog.getExistingDirectory(self, "选择脚本安装或解压目录")
            if directory:
                self.entryRequested.emit(directory)

    def find_local_entry(self, directory):
        try:
            path = self._app_service.find_script_entry(self.script_name, directory)
        except InvalidScript as exc:
            show_warning(self, str(exc))
        else:
            self.path_input.setText(path)

    def open_download(self, target):
        self.set_pending(False)
        if (
            target["kind"] == "path"
            and isinstance(target["value"], str)
            and target["value"]
        ):
            self.path_input.setText(target["value"])
            tag = target.get("tag", "")
            self.install_status.setText(f"已安装 {tag}".rstrip() + "，保存后使用此路径")
            return
        self.install_status.hide()
        if target["kind"] == "release_page":
            box = styled_msg_box(
                self, QMessageBox.Warning, "脚本下载", target["reason"]
            )
            open_page = box.addButton("打开官方发布页", QMessageBox.ActionRole)
            cancel = box.addButton("取消", QMessageBox.RejectRole)
            box.setDefaultButton(cancel)
            box.exec()
            if box.clickedButton() == open_page and not webbrowser.open(
                target["value"]
            ):
                show_warning(self, "无法打开官方发布页")
        elif target["kind"] == "unavailable":
            show_warning(self, target["reason"])
        else:
            show_warning(self, "安装结果缺少启动文件")

    def install_progress(self, received=0, total=0):
        self.set_pending(True)
        text = (
            "正在获取安装包…"
            if not total
            else (
                f"正在下载 {received * 100 // total}%"
                f"（{received / 1048576:.1f} / {total / 1048576:.1f} MiB）"
                if received < total
                else "正在校验并安装…"
            )
        )
        self.install_status.setText(text)
        self.install_status.show()

    def local_install(self):
        from src.utils.utils_job import InvalidJob

        try:
            job = self._app_service.start_script_install(self.script_name)
        except InvalidJob as exc:
            show_warning(self, str(exc))
            return
        self.install_progress()

        def poll():
            reply = self._app_service.poll_job(job["id"])
            if reply["state"] == "running":
                if "progress" in reply:
                    progress = reply["progress"]
                    self.install_progress(progress["received"], progress["total"])
                QTimer.singleShot(400, self, poll)
            elif reply["state"] == "succeeded":
                self.open_download(reply["result"])
            else:
                self.set_pending(False)
                self.install_status.hide()
                show_warning(self, reply["error"])

        poll()

    def init_ui(self):
        """用 QGridLayout：所有 label 在 col 0、input 在 col 1（固定宽），自动等宽对齐。"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        grid = QGridLayout()
        grid.setAlignment(Qt.AlignTop)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 0)

        # 行 0：脚本名称 + name_input
        self.name_input = self._make_line_edit(placeholder="脚本显示名称，例如：1999")
        grid.addWidget(self._make_label("脚本名称:"), 0, 0)
        grid.addWidget(self.name_input, 0, 1)

        # 行 1：脚本路径 + path_input（点击触发文件选择）
        self.path_input = self._make_line_edit(read_only=True)
        self.path_input.setText(self.script_path)
        path_orig_press = self.path_input.mousePressEvent

        def _path_press(event):
            if event.button() == Qt.LeftButton:
                self.browse_file()
            path_orig_press(event)

        self.path_input.mousePressEvent = _path_press
        grid.addWidget(self._make_label("脚本路径:"), 1, 0)
        grid.addWidget(self.path_input, 1, 1)

        # 行 2：脚本类型 + type_combo
        self.type_combo = self._make_combo(SCRIPT_TYPES)
        grid.addWidget(self._make_label("脚本类型:"), 2, 0)
        grid.addWidget(self.type_combo, 2, 1)

        # 行 3：启动参数 + args_input（横跨 col 1-2）
        self.args_input = self._make_line_edit(placeholder="可选，传给脚本的命令行参数")
        grid.addWidget(self._make_label("启动参数:"), 3, 0)
        grid.addWidget(self.args_input, 3, 1, 1, 2)

        # 行 4：完成检测 + check_done_combo（横跨 col 1-2）
        self.check_done_combo = self._make_combo(CHECK_DONE_OPTIONS)
        grid.addWidget(self._make_label("完成检测:"), 4, 0)
        grid.addWidget(self.check_done_combo, 4, 1, 1, 2)

        # 行 5：复选框行（横跨 col 1-2）
        checkbox_row = QHBoxLayout()
        checkbox_row.setSpacing(12)
        self.kill_script_cb = self._make_checkbox("结束后关闭脚本")
        self.kill_game_cb = self._make_checkbox("结束后关闭游戏")
        self.block_cb = self._make_checkbox("阻塞运行")
        self.rdp_launch_cb = self._make_checkbox("在 RDP 会话中启动脚本和游戏")
        checkbox_row.addWidget(self.kill_script_cb)
        checkbox_row.addWidget(self.kill_game_cb)
        checkbox_row.addWidget(self.block_cb)
        checkbox_row.addStretch()
        controls = QVBoxLayout()
        controls.addLayout(checkbox_row)
        controls.addWidget(self.rdp_launch_cb)
        grid.addLayout(controls, 5, 1, 1, 2)

        # 行 6：游戏进程 + game_process_input（横跨 col 1-2）
        self.game_process_input = self._make_line_edit(
            placeholder="关闭游戏时必填，例如 YuanShen.exe"
        )
        grid.addWidget(self._make_label("游戏进程:"), 6, 0)
        grid.addWidget(self.game_process_input, 6, 1, 1, 2)

        # 行 7：游戏路径 + game_path_input（横跨 col 1-2）
        # 非空时 runner 会先打开该游戏再启动本脚本；留空表示由脚本/启动器自行负责。
        self.game_path_input = self._make_line_edit(
            placeholder="仅在使用MaaEnd时填，填Endfield.exe路径"
        )
        grid.addWidget(self._make_label("游戏路径:"), 7, 0)
        grid.addWidget(self.game_path_input, 7, 1, 1, 2)

        # 每周超时（行 8；4×2 Grid 让同列等宽，数字右对齐）
        self.game_args_input = self._make_line_edit(
            placeholder="例如 -screen-fullscreen 0；含空格的值用双引号"
        )
        grid.addWidget(self._make_label("游戏参数:"), 8, 0)
        grid.addWidget(self.game_args_input, 8, 1, 1, 2)
        timeout_row = 9
        timeout_grid = QGridLayout()
        timeout_grid.setHorizontalSpacing(4)
        timeout_grid.setVerticalSpacing(2)
        self.timeout_inputs = []
        for day_idx, day_name in enumerate(WEEKDAY_SHORT_NAMES):
            row = day_idx // 4
            col = (day_idx % 4) * 2
            day_label = QLabel(f"周{day_name}")
            day_label.setFont(make_font(size=FONT_SIZE_BODY))
            day_label.setStyleSheet(
                f"color: {TEXT_MUTED}; border: none; background: transparent;"
            )
            day_label.setFixedWidth(22)
            timeout_edit = self._make_line_edit(
                width=50, height=INPUT_FIXED_H, style=self._TIMEOUT_INPUT_STYLE
            )
            timeout_edit.setValidator(QIntValidator(0, MAX_DAILY_TIMEOUT_SECONDS, self))
            timeout_edit.setAlignment(Qt.AlignRight)  # 数字右对齐
            timeout_grid.addWidget(day_label, row, col)
            timeout_grid.addWidget(timeout_edit, row, col + 1)
            self.timeout_inputs.append(timeout_edit)
        grid.addWidget(self._make_label("每周超时:"), timeout_row, 0)
        grid.addLayout(timeout_grid, timeout_row, 1, 1, 2)

        no_log_row = QHBoxLayout()
        no_log_row.setSpacing(8)
        field_width = (INPUT_FIXED_W - no_log_row.spacing()) // 2
        self.no_log_timeout_input = self._make_line_edit(width=field_width)
        self.no_log_retries_input = self._make_line_edit(width=field_width)
        for control, title, unit in (
            (self.no_log_timeout_input, "超时", "秒"),
            (self.no_log_retries_input, "重试", "次"),
        ):
            control.setValidator(QIntValidator(0, 2147483647, self))
            control.setAlignment(Qt.AlignRight)
            control.setTextMargins(34, 0, 22, 0)
            control.setAccessibleName(f"无日志{title}（{unit}）")
            for text, left, width in ((title, 12, 28), (unit, field_width - 24, 16)):
                label = QLabel(text, control)
                label.setFont(make_font(size=FONT_SIZE_BODY))
                label.setGeometry(left, 0, width, INPUT_FIXED_H)
                label.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
                label.setAttribute(Qt.WA_TransparentForMouseEvents)
                label.setStyleSheet(
                    f"QLabel {{ color: {TEXT_MUTED}; background: transparent; border: none; }}"
                    f"QLabel:disabled {{ color: {TEXT_FAINT}; }}"
                )
        no_log_hint = (
            "仅对阻塞运行的外部脚本生效，检测控制台输出和实时日志文件变化。"
            "超时 0 秒关闭检测；重试 0 次表示超时后关闭脚本、不重试。"
        )
        no_log_label = self._make_label("无日志:")
        no_log_label.setToolTip(no_log_hint)
        self.no_log_timeout_input.setToolTip(no_log_hint)
        self.no_log_retries_input.setToolTip(no_log_hint)
        no_log_row.addWidget(self.no_log_timeout_input)
        no_log_row.addWidget(self.no_log_retries_input)
        no_log_row.addStretch()
        grid.addWidget(no_log_label, timeout_row + 1, 0)
        grid.addLayout(no_log_row, timeout_row + 1, 1, 1, 2)
        self.type_combo.currentTextChanged.connect(self._update_no_log_controls)
        self.block_cb.toggled.connect(self._update_no_log_controls)
        self.no_log_timeout_input.textChanged.connect(self._update_no_log_controls)

        self.switch_checks: dict[str, QCheckBox] = {}
        self.option_controls = {}
        groups = task_groups(self._switches, self._task_options)
        if groups:
            tasks = QVBoxLayout()
            tasks.setSpacing(12)
            for group in groups:
                section = QVBoxLayout()
                section.setSpacing(6)
                switches = group["switches"]
                standalone = (
                    not switches
                    and len(group["options"]) == 1
                    and group["options"][0]["display_name"] == group["name"]
                )
                if len(switches) == 1 and switches[0]["name"] == group["name"]:
                    switch = switches[0]
                    checkbox = self._make_checkbox(switch["name"])
                    section.addWidget(checkbox, alignment=Qt.AlignLeft)
                    self.switch_checks[switch["name"]] = checkbox
                elif not standalone:
                    heading = QLabel(group["name"])
                    heading.setFont(make_font(size=FONT_SIZE_BODY, bold=True))
                    heading.setStyleSheet(f"color: {TEXT}; background: transparent;")
                    section.addWidget(heading)
                    for switch in switches:
                        checkbox = self._make_checkbox(switch["name"])
                        section.addWidget(checkbox, alignment=Qt.AlignLeft)
                        self.switch_checks[switch["name"]] = checkbox
                if group["options"]:
                    children = QGridLayout()
                    children.setContentsMargins(0 if standalone else 24, 0, 0, 0)
                    children.setHorizontalSpacing(12)
                    children.setVerticalSpacing(6)
                    children.setColumnStretch(2, 1)
                    for index, row in enumerate(group["options"]):
                        if row["type"] == "bool":
                            control = self._make_checkbox(row["display_name"])
                            control.setChecked(row["value"])
                            children.addWidget(control, index, 0, 1, 2, Qt.AlignLeft)
                        else:
                            label = self._make_label(row["display_name"])
                            label.setFixedWidth(100)
                            label.setWordWrap(True)
                            children.addWidget(label, index, 0, Qt.AlignVCenter)
                            if row["type"] == "choice":
                                control = self._make_combo([])
                                control.setFixedHeight(
                                    self.kill_script_cb.sizeHint().height()
                                )
                                control.setStyleSheet(
                                    self._COMBO_STYLE
                                    + "QComboBox { padding: 0px 8px; border-radius: 4px; }"
                                )
                                for choice in row["choices"]:
                                    control.addItem(
                                        choice["display_name"], choice["physical_name"]
                                    )
                                control.setCurrentIndex(control.findData(row["value"]))

                                def fit_choice_width(text, combo=control):
                                    combo.setFixedWidth(
                                        min(
                                            128,
                                            max(
                                                64,
                                                combo.fontMetrics().horizontalAdvance(
                                                    text
                                                )
                                                + 32,
                                            ),
                                        )
                                    )

                                fit_choice_width(control.currentText())
                                control.currentTextChanged.connect(fit_choice_width)
                                children.addWidget(control, index, 1, Qt.AlignLeft)
                            else:
                                control = {}
                                selections = QVBoxLayout()
                                selections.setSpacing(4)
                                for choice in row["choices"]:
                                    checkbox = self._make_checkbox(
                                        choice["display_name"]
                                    )
                                    checkbox.setChecked(
                                        choice["physical_name"] in row["value"]
                                    )
                                    control[choice["physical_name"]] = checkbox
                                    selections.addWidget(checkbox)
                                children.addLayout(selections, index, 1)
                        self.option_controls[row["id"]] = control
                    section.addLayout(children)
                tasks.addLayout(section)
            grid.addWidget(self._make_label("任务:"), timeout_row + 2, 0, Qt.AlignTop)
            grid.addLayout(tasks, timeout_row + 2, 1, 1, 2)
        self._download_available = (
            self._edit_view.get("download_available", False)
            if self._edit_view is not None
            else self._app_service.script_download_available(self.script_name)
        )
        if self._download_available and self._edit_view is None:
            self.entryRequested.connect(self.find_local_entry)
            self.downloadRequested.connect(self.local_install)
        footer = self._make_footer(
            "保存",
            self.save_data,
            secondary_actions=(("下载安装", self.downloadRequested.emit),)
            if self._download_available
            else (),
        )

        if groups:
            grid.setContentsMargins(0, 0, 0, 0)
            body = QWidget(self)
            body.setLayout(grid)
            scroll = QScrollArea(self)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.NoFrame)
            scroll.setStyleSheet(
                f"""QScrollArea {{ background: transparent; border: none; }}
                QScrollBar:vertical {{ background: {BG_CARD}; width: 8px; margin: 0; }}
                QScrollBar::handle:vertical {{ background: {BORDER}; min-height: 24px; border-radius: 4px; }}
                QScrollBar::handle:vertical:hover {{ background: {TEXT_MUTED}; }}
                QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
                QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
                """
            )
            scroll.setWidget(body)
            scroll.viewport().setAutoFillBackground(False)
            body.setAutoFillBackground(False)
            layout.addWidget(scroll)
            self.setFixedWidth(grid.minimumSize().width() + 32 + 8)
            self.resize(self.width(), 720)
        else:
            layout.addLayout(grid)
        self.install_status = QLabel(self)
        self.install_status.setStyleSheet(f"color: {TEXT_MUTED};")
        self.install_status.hide()
        layout.addWidget(self.install_status)
        layout.addLayout(footer)

    def _update_no_log_controls(self):
        enabled = (
            self.type_combo.currentText() == "external" and self.block_cb.isChecked()
        )
        self.no_log_timeout_input.setEnabled(enabled)
        text = self.no_log_timeout_input.text().strip()
        self.no_log_retries_input.setEnabled(
            enabled
            and self.no_log_timeout_input.hasAcceptableInput()
            and text.isdecimal()
            and int(text) > 0
        )

    def _find_script_data(self) -> dict:
        """从 config.yml 读取本脚本的完整数据字典；脚本不在表中返回空 dict。"""
        if self._edit_view is not None:
            return self._edit_view["script"]
        script = self._app_service.get_script(self.script_name)
        return script if script is not None else {}

    def load_data(self):
        script_data = self._find_script_data()

        # 脚本名称
        self.name_input.setText(self.display_name)
        # 脚本类型
        self.type_combo.setCurrentText(script_data.get("script_type", "external"))
        # 启动参数
        self.args_input.setText(script_data.get("script_arguments", ""))
        # 完成检测
        self.check_done_combo.setCurrentText(
            script_data.get("check_done", "script_closed")
        )
        # 关闭脚本 / 关闭游戏
        self.kill_script_cb.setChecked(script_data.get("kill_script_after_done", True))
        self.kill_game_cb.setChecked(script_data.get("kill_game_after_done", False))
        self.game_process_input.setText(script_data.get("game_process_name", ""))
        self.game_path_input.setText(script_data.get("game_path", ""))
        if "game_arguments" in script_data:
            self.game_args_input.setText(script_data["game_arguments"])
        # 阻塞运行：缺字段视为 True（默认阻塞）
        self.block_cb.setChecked(script_data.get("block", True))
        self.rdp_launch_cb.setChecked(script_data.get("rdp_launch", False) is True)

        # 旧配置缺字段时沿用 runner 默认值，不自动启用检测。
        self.no_log_timeout_input.setText(
            str(script_data["no_log_timeout_seconds"])
            if "no_log_timeout_seconds" in script_data
            else "0"
        )
        self.no_log_retries_input.setText(
            str(script_data["no_log_max_retries"])
            if "no_log_max_retries" in script_data
            else "3"
        )
        self._update_no_log_controls()

        # 每周超时
        timeouts = (
            self._edit_view["weekly_timeouts"]
            if self._edit_view is not None
            else self._app_service.weekly_inputs(self.script_name)
        )
        for idx, timeout_edit in enumerate(self.timeout_inputs):
            timeout_edit.setText(str(timeouts[idx]))

        # 任务开关
        for switch in self._switches:
            self.switch_checks[switch["name"]].setChecked(switch["enabled"])

    def save_data(self):
        """收集表单数据存入 self.pending_changes 后 accept()；写盘由调用方完成。

        返回完整 ScriptEdit；校验与保存流程归 service.script_service。
        """
        if self.kill_game_cb.isChecked() and not self.game_process_input.text().strip():
            show_warning(
                self,
                "已勾选「结束后关闭游戏」但未填写游戏进程名，保存后该选项将自动取消。",
            )

        timeouts = []
        for timeout_edit in self.timeout_inputs:
            text = timeout_edit.text().strip()
            if text and not timeout_edit.hasAcceptableInput():
                show_warning(self, "每周超时须为 0～86400 秒或留空")
                return
            timeouts.append(int(text) if text else None)

        for control in (self.no_log_timeout_input, self.no_log_retries_input):
            if (
                not control.hasAcceptableInput()
                or not control.text().strip().isdecimal()
            ):
                show_warning(self, "无日志超时和重试次数须为 0～2147483647 的整数")
                return

        edit = ScriptEdit(
            script_name=self.script_name,
            display_name=self.name_input.text().strip(),
            config_patch={
                "script_path": self.path_input.text().strip(),
                "script_type": self.type_combo.currentText(),
                "script_arguments": self.args_input.text().strip(),
                "check_done": self.check_done_combo.currentText(),
                "kill_script_after_done": self.kill_script_cb.isChecked(),
                "kill_game_after_done": self.kill_game_cb.isChecked(),
                "game_process_name": self.game_process_input.text().strip(),
                "game_path": self.game_path_input.text().strip(),
                "game_arguments": self.game_args_input.text().strip(),
                "block": self.block_cb.isChecked(),
                "rdp_launch": self.rdp_launch_cb.isChecked(),
                "no_log_timeout_seconds": int(self.no_log_timeout_input.text()),
                "no_log_max_retries": int(self.no_log_retries_input.text()),
            },
            weekly_timeouts=timeouts,
            switches={
                name: checkbox.isChecked()
                for name, checkbox in self.switch_checks.items()
            },
            task_options=self._collect_task_options(),
        )
        if self._edit_view is not None:
            self.pending_changes = edit
            self.saveRequested.emit(edit)
            return
        try:
            self.pending_changes = self._app_service.validate_script_edit(edit)
        except InvalidScript as exc:
            show_warning(self, str(exc))
            return
        self.accept()

    def _collect_task_options(self) -> dict:
        """只提交相对打开时发生变化的选项；未触碰的原生字段不回写。"""
        changed = {}
        for row in self._task_options:
            control = self.option_controls[row["id"]]
            if row["type"] == "bool":
                value = control.isChecked()
            elif row["type"] == "choice":
                value = control.currentData()
            else:
                original = self._original_options[row["id"]]
                selected = [
                    name for name, checkbox in control.items() if checkbox.isChecked()
                ]
                value = [name for name in original if name in selected]
                value.extend(name for name in selected if name not in original)
            if value != self._original_options[row["id"]]:
                changed[row["id"]] = value
        return changed

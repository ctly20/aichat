"""Interactive, world-scoped visualization of directed NPC relations and awareness."""
from math import atan2, cos, pi, sin

from PySide6.QtCore import QPointF, QLineF, QTimer, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QDialog,
    QGraphicsEllipseItem,
    QGraphicsPolygonItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from characters.character_manager import CharacterManager


class ZoomableGraphView(QGraphicsView):
    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)

    def wheelEvent(self, event):
        factor = 1.18 if event.angleDelta().y() > 0 else 1 / 1.18
        self.scale(factor, factor)
        event.accept()


class RelationshipGraphDialog(QDialog):
    """Refreshes from persisted world data; solid and dashed arrows have different meanings."""

    def __init__(self, db, world_id, parent=None):
        super().__init__(parent)
        self.db = db
        self.world_id = world_id
        self.manager = CharacterManager(db)
        self.setWindowTitle("动态角色关系网")
        self.resize(940, 700)
        root = QVBoxLayout(self)
        header = QHBoxLayout()
        title = QLabel("角色关系网")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        header.addWidget(title, 1)
        self.refresh_button = QPushButton("刷新")
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.refresh_button)
        root.addLayout(header)

        self.scene = QGraphicsScene(self)
        self.view = ZoomableGraphView(self.scene, self)
        self.view.setBackgroundBrush(QBrush(QColor("#171b23")))
        root.addWidget(self.view, 1)

        self.legend = QLabel(
            "实线箭头：已记录的人物关系（方向可能不对称）　"
            "虚线箭头：箭头起点单方面知道终点　滚轮缩放，拖动空白区域平移"
        )
        self.legend.setWordWrap(True)
        root.addWidget(self.legend)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(3000)
        self._refresh_timer.timeout.connect(self._safe_refresh)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._refresh_timer.start()

    def hideEvent(self, event):
        self._refresh_timer.stop()
        super().hideEvent(event)

    def _safe_refresh(self):
        try:
            self.refresh()
        except Exception as exc:
            # A concurrent world-state write should not close the graph window.
            self.legend.setText(
                "关系网同步暂时遇到问题，将自动重试。\n"
                + str(exc)[:180]
            )

    def _add_arrow(self, start, end, label, color, dashed=False, width=2.0, offset=0.0):
        dx = end.x() - start.x()
        dy = end.y() - start.y()
        distance = max(1.0, (dx * dx + dy * dy) ** 0.5)
        ux, uy = dx / distance, dy / distance
        px, py = -uy, ux
        sx = start.x() + ux * 66 + px * offset
        sy = start.y() + uy * 38 + py * offset
        ex = end.x() - ux * 66 + px * offset
        ey = end.y() - uy * 38 + py * offset
        line = QLineF(QPointF(sx, sy), QPointF(ex, ey))
        pen = QPen(QColor(color), width)
        pen.setStyle(Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine)
        self.scene.addLine(line, pen).setZValue(-2)

        angle = atan2(ey - sy, ex - sx)
        tip = QPointF(ex, ey)
        back = QPointF(ex - cos(angle) * 13, ey - sin(angle) * 13)
        left = QPointF(back.x() + cos(angle + pi / 2) * 5, back.y() + sin(angle + pi / 2) * 5)
        right = QPointF(back.x() + cos(angle - pi / 2) * 5, back.y() + sin(angle - pi / 2) * 5)
        arrow = self.scene.addPolygon(QPolygonF([tip, left, right]), QPen(QColor(color)), QBrush(QColor(color)))
        arrow.setZValue(-1)

        if label:
            text = QGraphicsSimpleTextItem(str(label)[:36])
            text.setBrush(QBrush(QColor(color)))
            text.setFont(QFont("Microsoft YaHei UI", 8))
            midpoint = QPointF((sx + ex) / 2 + px * 9, (sy + ey) / 2 + py * 9)
            text.setPos(midpoint.x() - text.boundingRect().width() / 2,
                        midpoint.y() - text.boundingRect().height() / 2)
            text.setZValue(-1)
            self.scene.addItem(text)

    def refresh(self):
        self.scene.clear()
        characters = self.manager.list_world(self.world_id, include_ignored=False)
        if not characters:
            empty = self.scene.addText("当前世界还没有角色")
            empty.setDefaultTextColor(QColor("#e8edf5"))
            self.scene.setSceneRect(-200, -100, 400, 200)
            return

        count = len(characters)
        radius = max(190.0, 54.0 * count)
        positions = {}
        for index, character in enumerate(characters):
            angle = 2 * pi * index / count - pi / 2
            positions[character["character_id"]] = QPointF(
                cos(angle) * radius, sin(angle) * radius
            )

        # Draw relationship edges first so the character nodes remain above them.
        for relation in self.manager.list_relationships(self.world_id):
            start = positions.get(relation["from_character_id"])
            end = positions.get(relation["to_character_id"])
            if start is None or end is None:
                continue
            direction_offset = 5 if relation["from_character_id"] < relation["to_character_id"] else -5
            strength = max(1.4, min(4.0, 1.4 + abs(int(relation.get("strength", 0))) / 45))
            self._add_arrow(
                start, end,
                f'{relation.get("relation_type", "关系")} · {relation.get("strength", 0)}',
                "#75b8f0", False, strength, direction_offset,
            )

        for cognition in self.manager.list_cognition_records(self.world_id):
            if cognition["awareness"] == "unknown":
                continue
            start = positions.get(cognition["observer_character_id"])
            end = positions.get(cognition["target_character_id"])
            if start is None or end is None:
                continue
            awareness_label = {
                "heard_of": "听说过",
                "met": "见过",
                "acquainted": "认识",
            }.get(cognition["awareness"], "认知")
            self._add_arrow(
                start, end, awareness_label,
                "#d8b36b", True, 1.5,
            )

        for character in characters:
            center = positions[character["character_id"]]
            rect = QGraphicsEllipseItem(center.x() - 62, center.y() - 34, 124, 68)
            rect.setPen(QPen(QColor("#c7d4e5"), 1.5))
            rect.setBrush(QBrush(QColor("#28384b")))
            rect.setToolTip(character["canonical_name"])
            self.scene.addItem(rect)
            label = QGraphicsSimpleTextItem(character["canonical_name"])
            label.setBrush(QBrush(QColor("#f4f7fb")))
            label.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold))
            label.setPos(center.x() - label.boundingRect().width() / 2,
                         center.y() - label.boundingRect().height() / 2)
            self.scene.addItem(label)

        margin = radius + 180
        self.scene.setSceneRect(-margin, -margin, margin * 2, margin * 2)
        self.view.resetTransform()
        self.view.fitInView(self.scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

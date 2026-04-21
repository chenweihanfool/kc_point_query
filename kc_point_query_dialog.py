from qgis.PyQt.QtWidgets import (
    QDockWidget, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QComboBox,
    QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QMessageBox, QSizePolicy
)
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QFont, QColor
from qgis.core import (
    QgsProject, QgsMapLayer, QgsExpression,
    QgsFeatureRequest, QgsRectangle
)


# 圖層名稱對應的點號欄位（table name -> point_no field）
LAYER_POINT_FIELD_MAP = {
    "n_kc_ctl":  "ptn",
    "kc_pt":     "point_no",
    "kc_ctl_n":  "id",
    "kc_ct2":    "code",
    "kc_cada":   "lot_no",
}

# 友善顯示名稱（用於 UI 顯示）
LAYER_DISPLAY_NAMES = {
    "n_kc_ctl":  "圖根點 (n_kc_ctl)",
    "kc_pt":     "補點 (kc_pt)",
    "kc_ctl_n":  "新設圖根點 (kc_ctl_n)",
    "kc_ct2":    "補點2 (kc_ct2)",
    "kc_cada":   "地籍圖 (kc_cada)",
}


def _get_layer_table_name(layer):
    """從 postgres datasource 中取得 table 名稱"""
    if layer.providerType() != "postgres":
        return None
    import re
    ds = layer.dataProvider().dataSourceUri()
    m = re.search(r'table="[^"]*"\."([^"]+)"', ds)
    return m.group(1) if m else None


class KcPointQueryDock(QDockWidget):
    def __init__(self, iface):
        super().__init__("KC 點號查詢", iface.mainWindow())
        self.iface = iface
        self.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.setMinimumWidth(380)

        self._build_ui()
        self._populate_layers()

        # 當專案圖層變動時刷新清單
        QgsProject.instance().layersAdded.connect(self._populate_layers)
        QgsProject.instance().layersRemoved.connect(self._populate_layers)

    # ------------------------------------------------------------------ UI --

    def _build_ui(self):
        container = QWidget()
        self.setWidget(container)
        root = QVBoxLayout(container)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        # ── 標題 ──
        title = QLabel("KC 點號查詢工具")
        title.setAlignment(Qt.AlignCenter)
        font = QFont()
        font.setBold(True)
        font.setPointSize(11)
        title.setFont(font)
        root.addWidget(title)

        # ── 圖層選擇 ──
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("圖層："))
        self.layer_combo = QComboBox()
        self.layer_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.layer_combo.currentIndexChanged.connect(self._on_layer_changed)
        row1.addWidget(self.layer_combo)
        root.addLayout(row1)

        # ── 搜尋欄位說明 ──
        self.field_label = QLabel("搜尋欄位：—")
        self.field_label.setStyleSheet("color: #555; font-size: 10px;")
        root.addWidget(self.field_label)

        # ── 點號輸入 ──
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("點號："))
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("輸入點號（支援 * 萬用字元）")
        self.search_input.returnPressed.connect(self._do_search)
        row2.addWidget(self.search_input)
        self.search_btn = QPushButton("查詢")
        self.search_btn.setFixedWidth(60)
        self.search_btn.clicked.connect(self._do_search)
        row2.addWidget(self.search_btn)
        root.addLayout(row2)

        # ── 功能按鈕列 ──
        row3 = QHBoxLayout()
        self.clear_btn = QPushButton("清除")
        self.clear_btn.clicked.connect(self._clear_results)
        self.zoom_btn = QPushButton("定位選取")
        self.zoom_btn.clicked.connect(self._zoom_to_selected)
        self.zoom_btn.setEnabled(False)
        self.select_map_btn = QPushButton("地圖選取")
        self.select_map_btn.clicked.connect(self._select_on_map)
        self.select_map_btn.setEnabled(False)
        for btn in (self.clear_btn, self.zoom_btn, self.select_map_btn):
            row3.addWidget(btn)
        root.addLayout(row3)

        # ── 結果數量標籤 ──
        self.result_label = QLabel("尚未查詢")
        self.result_label.setAlignment(Qt.AlignCenter)
        self.result_label.setStyleSheet("color: #333;")
        root.addWidget(self.result_label)

        # ── 結果表格 ──
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)
        self.table.doubleClicked.connect(self._zoom_to_selected)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        root.addWidget(self.table)

        # ── 提示文字 ──
        hint = QLabel("💡 雙擊列可在地圖上定位該點")
        hint.setStyleSheet("color: #888; font-size: 10px;")
        hint.setAlignment(Qt.AlignCenter)
        root.addWidget(hint)

    # -------------------------------------------------------------- layers --

    def _populate_layers(self):
        self.layer_combo.blockSignals(True)
        prev_table = self.layer_combo.currentData()
        self.layer_combo.clear()

        # 加入「所有支援圖層」選項
        self.layer_combo.addItem("── 所有可搜尋圖層 ──", None)

        layers = QgsProject.instance().mapLayers().values()
        for layer in layers:
            if layer.type() != QgsMapLayer.VectorLayer:
                continue
            table_name = _get_layer_table_name(layer)
            if table_name and table_name in LAYER_POINT_FIELD_MAP:
                display = LAYER_DISPLAY_NAMES.get(table_name, table_name)
                self.layer_combo.addItem(display, (layer.id(), table_name))

        # 若沒有偵測到預設圖層，則允許自訂
        if self.layer_combo.count() == 1:
            self._add_all_vector_layers()

        # 恢復之前選取
        if prev_table:
            for i in range(self.layer_combo.count()):
                data = self.layer_combo.itemData(i)
                if data and data[1] == prev_table[1]:
                    self.layer_combo.setCurrentIndex(i)
                    break

        self.layer_combo.blockSignals(False)
        self._on_layer_changed()

    def _add_all_vector_layers(self):
        """當找不到預設圖層時，把所有向量圖層都加進去"""
        layers = QgsProject.instance().mapLayers().values()
        for layer in layers:
            if layer.type() != QgsMapLayer.VectorLayer:
                continue
            self.layer_combo.addItem(f"{layer.name()} (自動)", (layer.id(), None))

    def _on_layer_changed(self):
        data = self.layer_combo.currentData()
        if data is None:
            self.field_label.setText("搜尋欄位：（各圖層依預設欄位）")
        else:
            layer_id, table_name = data
            field = LAYER_POINT_FIELD_MAP.get(table_name, "—")
            self.field_label.setText(f"搜尋欄位：{field}")

    # --------------------------------------------------------------- search --

    def _do_search(self):
        keyword = self.search_input.text().strip()
        if not keyword:
            QMessageBox.warning(self, "提示", "請輸入點號")
            return

        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        self._stored_features = []  # (layer, feature)

        data = self.layer_combo.currentData()
        if data is None:
            # 搜尋所有支援圖層
            targets = self._get_all_supported_layers()
        else:
            layer_id, table_name = data
            layer = QgsProject.instance().mapLayer(layer_id)
            if not layer:
                QMessageBox.warning(self, "錯誤", "找不到圖層")
                return
            targets = [(layer, LAYER_POINT_FIELD_MAP.get(table_name))]

        all_results = []  # list of (layer, feature, field_names)
        common_fields = None

        for layer, point_field in targets:
            if not layer:
                continue
            fields = [f.name() for f in layer.fields()]
            if point_field and point_field not in fields:
                # 欄位不存在，跳過
                continue

            expr_str = self._build_expr(keyword, point_field, fields)
            request = QgsFeatureRequest(QgsExpression(expr_str))
            feats = list(layer.getFeatures(request))

            for feat in feats:
                all_results.append((layer, feat, fields))

            if feats and common_fields is None:
                common_fields = fields

        if not all_results:
            self.result_label.setText("查無結果")
            self.table.setSortingEnabled(True)
            return

        # 合併所有欄位
        all_field_names = []
        seen = set()
        for _, _, fnames in all_results:
            for fn in fnames:
                if fn not in seen:
                    seen.add(fn)
                    all_field_names.append(fn)

        # 加入「圖層」欄位
        cols = ["圖層"] + all_field_names
        self.table.setColumnCount(len(cols))
        self.table.setHorizontalHeaderLabels(cols)

        self._stored_features = []
        for row_idx, (layer, feat, fnames) in enumerate(all_results):
            self.table.insertRow(row_idx)
            self._stored_features.append((layer, feat))

            # 圖層名稱
            item = QTableWidgetItem(layer.name())
            item.setForeground(QColor("#1a5276"))
            self.table.setItem(row_idx, 0, item)

            for col_idx, fname in enumerate(all_field_names, start=1):
                val = feat[fname] if fname in fnames else ""
                cell = QTableWidgetItem(str(val) if val is not None else "")
                self.table.setItem(row_idx, col_idx, cell)

        self.result_label.setText(f"共找到 {len(all_results)} 筆結果")
        self.table.setSortingEnabled(True)
        self.zoom_btn.setEnabled(True)
        self.select_map_btn.setEnabled(True)

        # 若只有一筆，自動定位
        if len(all_results) == 1:
            self.table.selectRow(0)
            QTimer.singleShot(100, self._zoom_to_selected)

    def _build_expr(self, keyword, point_field, fields):
        """建立 QGIS expression，支援 * 萬用字元"""
        keyword_esc = keyword.replace("'", "''")
        if point_field:
            # 以指定欄位搜尋
            if "*" in keyword:
                like_val = keyword_esc.replace("*", "%")
                return f'"{point_field}" ILIKE \'{like_val}\''
            else:
                return f'"{point_field}" = \'{keyword_esc}\''
        else:
            # 對所有文字型欄位做全域搜尋
            parts = []
            for fn in fields:
                if "*" in keyword:
                    like_val = keyword_esc.replace("*", "%")
                    parts.append(f'"{fn}" ILIKE \'{like_val}\'')
                else:
                    parts.append(f'"{fn}" = \'{keyword_esc}\'')
            return " OR ".join(parts) if parts else "FALSE"

    def _get_all_supported_layers(self):
        results = []
        for layer in QgsProject.instance().mapLayers().values():
            if layer.type() != QgsMapLayer.VectorLayer:
                continue
            table_name = _get_layer_table_name(layer)
            if table_name and table_name in LAYER_POINT_FIELD_MAP:
                results.append((layer, LAYER_POINT_FIELD_MAP[table_name]))
        return results

    # ------------------------------------------------------ map interaction --

    def _on_selection_changed(self):
        has_sel = bool(self.table.selectedItems())
        self.zoom_btn.setEnabled(has_sel)

    def _zoom_to_selected(self):
        rows = {idx.row() for idx in self.table.selectedIndexes()}
        if not rows or not hasattr(self, "_stored_features"):
            return

        extent = None
        for row in rows:
            if row >= len(self._stored_features):
                continue
            layer, feat = self._stored_features[row]
            geom = feat.geometry()
            if geom.isEmpty():
                continue
            bbox = geom.boundingBox()
            if bbox.isNull():
                # 點要素：建立小範圍
                pt = geom.asPoint()
                bbox = QgsRectangle(pt.x() - 5, pt.y() - 5,
                                    pt.x() + 5, pt.y() + 5)
            extent = bbox if extent is None else extent.combineExtentWith(bbox)

        if extent:
            # 放大一些邊距
            extent.grow(max(extent.width(), extent.height()) * 0.3 + 10)
            canvas = self.iface.mapCanvas()
            canvas.setExtent(extent)
            canvas.refresh()

    def _select_on_map(self):
        """將查詢結果在對應圖層上選取"""
        rows = {idx.row() for idx in self.table.selectedIndexes()}
        if not rows or not hasattr(self, "_stored_features"):
            rows = set(range(len(self._stored_features)))

        by_layer = {}
        for row in rows:
            if row >= len(self._stored_features):
                continue
            layer, feat = self._stored_features[row]
            by_layer.setdefault(layer, []).append(feat.id())

        for layer, fids in by_layer.items():
            layer.selectByIds(fids)

    def _clear_results(self):
        self.search_input.clear()
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        self.result_label.setText("尚未查詢")
        self.zoom_btn.setEnabled(False)
        self.select_map_btn.setEnabled(False)
        self._stored_features = []

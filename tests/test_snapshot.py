"""Chụp vùng (biểu tượng máy ảnh) và dán ảnh: sang trang khác, tab khác, ảnh chép từ ứng dụng khác."""
import json

import pypdfium2.raw as C
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from app.document import blank_document
from app.mainwindow import SNAP_MIME, MainWindow

from .test_gui import pump
from .test_gui_phase5 import _drag, _open, lib_path, qapp, win  # noqa: F401


def _n_images(doc, i):
    page = doc.page(i)
    return sum(1 for k in range(C.FPDFPage_CountObjects(page.raw))
               if C.FPDFPageObj_GetType(C.FPDFPage_GetObject(page.raw, k)) == C.FPDF_PAGEOBJ_IMAGE)


def _red_block(doc, i, rect):
    img = QImage(40, 20, QImage.Format_ARGB32)
    img.fill(QColor("#e00000"))
    doc.insert_image(i, rect, bytes(img.constBits()), 40, 20, img.bytesPerLine(), order="bgra")


def test_render_region_size_and_content():
    d = blank_document(1, (595, 842))
    _red_block(d, 0, (100, 200, 300, 300))
    img = MainWindow.render_region(d, 0, (100, 200, 300, 300))
    assert abs(img.width() - 200 / 72 * 300) <= 2 and abs(img.height() - 100 / 72 * 300) <= 2   # 300 dpi
    c = img.pixelColor(img.width() // 2, img.height() // 2)
    assert c.red() > 200 and c.green() < 40
    out = MainWindow.render_region(d, 0, (0, 0, 90, 90))      # vùng trắng ngoài khối đỏ
    assert out.pixelColor(10, 10).green() > 240
    huge = MainWindow.render_region(d, 0, (0, 0, 595, 842), max_px=1_000_000)   # vùng to: tự hạ dpi
    assert huge.width() * huge.height() <= 1_050_000


def test_render_region_rotated_page():
    d = blank_document(1, (595, 842))
    d.rotate_pages([0], 90)
    pw, ph = d.page_size_pt(0)
    assert pw > ph                                               # trang nằm ngang khi hiển thị
    _red_block(d, 0, (600, 100, 700, 200))
    img = MainWindow.render_region(d, 0, (600, 100, 700, 200), dpi=72)
    c = img.pixelColor(img.width() // 2, img.height() // 2)
    assert abs(img.width() - 100) <= 2 and c.red() > 200 and c.green() < 40


def test_snapshot_tool_copy_and_paste_to_other_tab(win, qapp, tmp_path):
    tab = _open(win, qapp, tmp_path, 2)
    _red_block(tab.doc, 0, (100, 300, 300, 400))
    tab.refresh()
    win.run("snapshot")
    assert tab.view.tool is not None and tab.view.tool.kind == "snapshot"
    _drag(tab.view, 0, (100, 300), (300, 400))
    pump(qapp)
    md = QApplication.clipboard().mimeData()
    assert md.hasImage() and md.hasFormat(SNAP_MIME)
    meta = json.loads(bytes(md.data(SNAP_MIME)).decode())
    assert abs(meta["w_pt"] - 200) < 1 and abs(meta["h_pt"] - 100) < 1
    assert not tab.doc.modified or _n_images(tab.doc, 0) == 1     # chụp không làm đổi file
    win.stop_tool()

    tab2 = _open(win, qapp, tmp_path, 1, name="khac.pdf")       # dán sang tab / file khác
    assert tab2 is not tab
    win.clipboard_action(tab2, "paste", at=(0, 300, 500))
    pl = tab2.view.placement
    assert pl is not None and abs(pl.rect.width() - 200) < 1.5 and abs(pl.rect.center().x() - 300) < 1
    tab2.view.commit_placement()
    pump(qapp)
    assert _n_images(tab2.doc, 0) == 1 and tab2.doc.can_undo
    got = MainWindow.render_region(tab2.doc, 0, (250, 480, 350, 520), dpi=72)
    c = got.pixelColor(got.width() // 2, got.height() // 2)
    assert c.red() > 200 and c.green() < 60                     # đúng nội dung vùng chụp, đúng chỗ

    win.clipboard_action(tab, "paste", at=(1, 200, 200))        # dán sang trang 2 của file gốc
    tab.view.commit_placement()
    assert _n_images(tab.doc, 1) == 1


def test_paste_image_from_other_app(win, qapp, tmp_path):
    tab = _open(win, qapp, tmp_path, 1)
    img = QImage(300, 150, QImage.Format_RGB32)
    img.fill(QColor("#0050c0"))
    QApplication.clipboard().setImage(img)                       # vd. ảnh chụp màn hình, ảnh chép từ Word
    win._clip = None
    assert win._can_paste()
    win.clipboard_action(tab, "paste")
    assert tab.view.placement is not None
    tab.view.commit_placement()
    assert _n_images(tab.doc, 0) == 1


def test_copy_selected_image_and_duplicate(win, qapp, tmp_path):
    tab = _open(win, qapp, tmp_path, 1)
    _red_block(tab.doc, 0, (100, 300, 300, 400))
    tab.refresh()
    win.page_pressed(0, 200, 350)                                # bấm chọn ảnh có sẵn trên trang
    assert tab.view.placement is not None and win._img_ctx and win._img_ctx.get("edit")
    win.clipboard_action(tab, "copy")
    md = QApplication.clipboard().mimeData()
    assert md.hasFormat(SNAP_MIME) and abs(win._img_clip["w_pt"] - 200) < 1
    tab.view.commit_placement()
    win.clipboard_action(tab, "paste", at=(0, 400, 600))
    tab.view.commit_placement()
    assert _n_images(tab.doc, 0) == 2
    win.page_pressed(0, 200, 350)
    win.clipboard_action(tab, "dup")                             # Ctrl+D: nhân bản ngay cạnh
    assert tab.view.placement is not None
    tab.view.commit_placement()
    assert _n_images(tab.doc, 0) == 3


def test_snapshot_blocked_when_copy_forbidden(win, qapp, tmp_path, monkeypatch):
    tab = _open(win, qapp, tmp_path, 1)
    monkeypatch.setattr(type(tab.doc), "can_copy", property(lambda self: False))
    shown = []
    monkeypatch.setattr("app.mainwindow.QMessageBox.information", lambda *a, **k: shown.append(a))
    assert not win.snapshot_region(tab, 0, (10, 10, 100, 100)) and shown

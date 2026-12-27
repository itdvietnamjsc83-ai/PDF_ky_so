"""1.0.26: in sắc nét, bản in từ Word lưu cạnh file gốc, chuyển Word nhanh hơn (Office chạy nền, chuyển ngay khi thả)."""
import os
import shutil
import threading
import time

import pymupdf
import pytest
from PySide6.QtWidgets import QApplication

from app import office, office_live, office_server, printing
from app.document import PdfDocument
from app.mainwindow import MainWindow

from .conftest import _font_page
from .test_gui import _Settings, pump


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def win(qapp, monkeypatch):
    monkeypatch.setattr("app.mainwindow.QSettings", lambda *a: _Settings())
    w = MainWindow()
    w.resize(1280, 860)
    w.show()
    qapp.processEvents()
    yield w
    for i in range(w.tabs.count()):
        w.tabs.widget(i).doc.modified = False
    w.close()


@pytest.fixture
def text_pdf(tmp_path):
    d = pymupdf.open()
    _font_page(d)
    p = tmp_path / "ban_in.pdf"
    d.save(str(p))
    return str(p)


# ---------------------------------------------------------------- 1a. in sắc nét
def test_print_crisp_no_gray_edges(tmp_path, qapp):
    """Khi in thật: chữ không làm mịn viền (không có điểm xám quanh chữ) và mặc định 600 dpi."""
    from PySide6.QtGui import QImage
    assert printing.PrintOptions().max_dpi == 600
    d = pymupdf.open()
    pg = d.new_page(width=300, height=120)
    pg.insert_text((20, 60), "Cong hoa xa hoi chu nghia Viet Nam", fontsize=12)
    pg.draw_line((20, 80), (280, 85), width=0.6)
    d.save(str(tmp_path / "t.pdf"))
    doc = PdfDocument(str(tmp_path / "t.pdf"))
    slot = printing.Slot(0, (0, 0, 300, 120), rotate=False, scale=1.0)
    opts = printing.PrintOptions()

    def grays(crisp):
        img = printing.page_image(doc, slot, 300 / 72, opts, None, crisp).convertToFormat(QImage.Format_Grayscale8)
        raw = bytes(img.constBits())
        return sum(raw.count(bytes([v])) for v in range(41, 215))
    soft, crisp = grays(False), grays(True)
    assert soft > 500                         # xem trước: vẫn làm mịn (đẹp trên màn hình)
    assert crisp < soft / 5                   # in: chữ, nét kẻ gần như chỉ đen / trắng (Windows còn ít điểm do phông)


# ---------------------------------------------------------------- 2. bản in lưu cạnh file gốc
def test_clean_job_name():
    assert office_live.clean_job_name("Microsoft Word - Báo cáo.docx") == "Báo cáo.docx"
    assert office_live.clean_job_name(" To trinh.docx ") == "To trinh.docx"


def test_pick_source(tmp_path):
    a = tmp_path / "Báo cáo.docx"
    b = tmp_path / "Bang.xlsx"
    for f in (a, b):
        f.write_bytes(b"x")
    docs = [("word", False, str(a)), ("excel", True, str(b)), ("word", True, "Document1")]
    assert office_live.pick_source("Microsoft Word - Báo cáo.docx", docs) == str(a)
    assert office_live.pick_source("Báo cáo", docs) == str(a)                  # khớp theo tên không đuôi
    assert office_live.pick_source("Khac.docx", docs) is None                 # có tên mà không khớp: không đoán
    assert office_live.pick_source("", docs) == str(b)                        # không có tên: tài liệu đang làm việc
    assert office_live.pick_source("", [("word", True, "Document1")]) is None  # chưa lưu lần nào


def test_unique_pdf_beside(tmp_path):
    src = tmp_path / "Tờ trình.docx"
    src.write_bytes(b"x")
    assert office_live.unique_pdf_beside(str(src)) == str(tmp_path / "Tờ trình.pdf")
    (tmp_path / "Tờ trình.pdf").write_bytes(b"%PDF")
    assert office_live.unique_pdf_beside(str(src)) == str(tmp_path / "Tờ trình_2.pdf")   # không ghi đè


def test_spool_open_saved_beside_original(win, qapp, text_pdf, tmp_path, monkeypatch):
    goc = tmp_path / "ho_so" / "Công văn.docx"
    goc.parent.mkdir()
    goc.write_bytes(b"x")
    monkeypatch.setattr(office_live, "find_printed_source", lambda kind, hint="": str(goc))
    root = tmp_path / "spool"
    win.start_spool(str(root))
    shutil.copy(text_pdf, root / "open" / "ban_in.pdf")
    for _ in range(3):
        win.spool.scan()
        pump(qapp, 50)
    saved = goc.parent / "Công văn.pdf"
    assert saved.exists()
    tab = win.current()
    assert tab is not None and os.path.abspath(tab.doc.path) == str(saved) and not tab.from_spool


def test_spool_not_found_keeps_old_behaviour(win, qapp, text_pdf, tmp_path, monkeypatch):
    monkeypatch.setattr(office_live, "find_printed_source", lambda kind, hint="": None)
    root = tmp_path / "spool"
    win.start_spool(str(root))
    shutil.copy(text_pdf, root / "open" / "ban_in.pdf")
    for _ in range(3):
        win.spool.scan()
        pump(qapp, 50)
    tab = win.current()
    assert tab is not None and tab.from_spool and os.path.dirname(tab.doc.path) == str(root / "inbox")
    called = []
    monkeypatch.setattr(win, "save_as", lambda: called.append(1) or False)
    win.save(tab)                               # Ctrl+S bản in chưa lưu: hỏi nơi lưu (trước: "chưa có thay đổi")
    assert called


def test_spool_mac_name_hint(tmp_path, qapp, text_pdf):
    from app.spool import SpoolWatcher
    w = SpoolWatcher(str(tmp_path / "sp"))
    got = []
    w.fileArrived.connect(lambda k, p: got.append(p))
    shutil.copy(text_pdf, tmp_path / "sp" / "open" / "20261208-101500-Báo cáo.docx.pdf")
    for _ in range(3):
        w.scan()
    assert got and w.names[got[0]] == "Báo cáo.docx"


# ---------------------------------------------------------------- 3. chuyển nhanh
def test_background_conversion_waited(tmp_path, monkeypatch):
    """Thả file Word: chuyển ngay ở nền; mở file sau đó chờ đúng việc đang chạy, không chuyển lại."""
    monkeypatch.setattr(office.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    gate = threading.Event()
    calls = []

    def fake_batch(jobs, kind):
        calls.append([j["src"] for j in jobs])
        gate.wait(5)
        for j in jobs:
            open(j["dst"], "wb").write(b"%PDF-1.4 ok")
        return "Word.Application", {}
    monkeypatch.setattr(office, "_via_com_batch", fake_batch)
    monkeypatch.setattr(office, "to_pdf", lambda *a, **k: (_ for _ in ()).throw(AssertionError("không chuyển lại")))
    src = tmp_path / "a.docx"
    src.write_bytes(b"x")
    xl = tmp_path / "b.xlsx"
    xl.write_bytes(b"x")
    assert office.start_background([str(src), str(xl)]) == 1       # Excel chờ tùy chọn sheet -> không chuyển trước
    threading.Timer(0.3, gate.set).start()
    t = time.monotonic()
    pdf, how = office.cached_pdf(str(src))
    assert os.path.exists(pdf) and time.monotonic() - t >= 0.2 and calls == [[str(src)]]


def test_server_disabled_in_tests():
    assert not office_server.enabled()                 # conftest tắt tiến trình nền


def test_parse_batch():
    jobs = [{"dst": "/khong/co.pdf"}]
    has, noapp, errs = office._parse_batch("NOAPP\tRetrieving the COM class factory 80040154", "", jobs)
    assert not has
    has, noapp, errs = office._parse_batch("ERR\t0\tFile hỏng\n", "", jobs)
    assert has and noapp is None and errs == {0: "File hỏng"}


def test_ps_scripts_safe_json():
    """PowerShell 5.1: đọc mảng JSON không qua ống | (tránh bọc thêm một lớp mảng); Word ẩn không chạy macro."""
    for s in (office._PS, office_server._PS_SERVER):
        assert "ConvertFrom-Json -InputObject" in s and "AutomationSecurity = 3" in s


# ---------------------------------------------------------------- 1b. in vector (Windows) – thử bằng GDI giả
def test_print_vector_calls(tmp_path, qapp, monkeypatch):
    import ctypes
    import pypdfium2.raw as pdfium_c
    from app import winprint
    d = pymupdf.open()
    for _ in range(3):
        _font_page(d)
    d.save(str(tmp_path / "v.pdf"))
    doc = PdfDocument(str(tmp_path / "v.pdf"))
    calls = []

    class Fn:
        def __init__(self, name, ret=1):
            self.name, self.ret = name, ret

        def __call__(self, *a):
            calls.append(self.name)
            if self.name == "DocumentPropertiesW" and a[3] is None:
                return ctypes.sizeof(winprint.DEVMODEW)
            if self.name == "GetDeviceCaps":
                return {88: 600, 90: 600}.get(a[1], 0)
            return self.ret

    class Lib:
        def __getattr__(self, n):
            f = Fn(n, 12345 if n == "CreateDCW" else 1)
            setattr(self, n, f)
            return f
    monkeypatch.setattr(winprint, "_api", lambda: (Lib(), Lib()))
    rendered = []
    monkeypatch.setattr(pdfium_c, "FPDF_RenderPage", lambda *a: rendered.append(a[2:7]), raising=False)
    monkeypatch.setattr(pdfium_c, "FPDF_SetPrintMode", lambda m: None, raising=False)

    class Pr:
        def printerName(self): return "May in"
        def duplex(self): return 0
        def copyCount(self): return 2
        def collateCopies(self): return True
        def docName(self): return "v.pdf"
    sizes = [doc.page_size_pt(i) for i in range(doc.page_count)]
    opts = printing.PrintOptions(nup=2)
    sheets = printing.plan_sheets(sizes, [0, 1, 2], (595.3, 841.9), (0, 0, 0, 0), opts)
    n = winprint.print_vector(doc, Pr(), sheets, (595.3, 841.9), opts)
    assert n == len(sheets) == 2 and len(rendered) == 3
    assert calls.count("StartPage") == 2 and "EndDoc" in calls and "AbortDoc" not in calls
    assert all(w > 1000 and h > 1000 for _x, _y, w, h, _r in rendered)     # tọa độ thiết bị 600 dpi


def test_text_selection_is_one_even_band_per_line(tmp_path):
    """Bôi đen chữ: mỗi dòng một dải liền, cao đều – kể cả khi dòng gồm nhiều cụm phông (đậm/nghiêng)."""
    import pymupdf
    from app.document import PdfDocument
    src = tmp_path / "cum.pdf"
    d = pymupdf.open()
    p = d.new_page(width=595, height=842)
    for y in (100, 118):
        x = 72
        for i, w in enumerate("Hop dong mua ban so 123, ngay (gia tri: yeu cau) ...".split()):
            f = "tibo" if i % 3 == 1 else "tiro"
            p.insert_text((x, y), w, fontsize=13, fontname=f)
            x += pymupdf.get_text_length(w + " ", fontname=f, fontsize=13)
    d.save(str(src))
    doc = PdfDocument(str(src))
    tp = doc.page(0).get_textpage()
    try:
        n = tp.count_chars()
        assert len(doc.text_rects(0, tp, 0, n)) > 4            # PDFium cắt nhiều khung lởm chởm
        rects = doc.text_line_rects(0, tp, 0, n)
        assert len(rects) == 2                                   # đúng 2 dòng -> 2 dải
        (a0, a1, a2, a3), (b0, b1, b2, b3) = rects
        assert abs((a3 - a1) - (b3 - b1)) < 0.2                  # cao đều
        assert a1 < 100 - 9 and a3 > 100 + 2                     # phủ trọn chữ hoa và phần chân chữ
        assert abs(a0 - b0) < 0.5 and a2 > 260
    finally:
        tp.close()

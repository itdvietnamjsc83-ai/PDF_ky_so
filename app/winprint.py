"""1.0.26 – In VECTOR trên Windows: PDFium vẽ thẳng lên máy in (GDI) như Adobe / Foxit / Word.

Cách in thường của phần mềm vẽ trang thành ảnh (600 dpi, chữ không làm mịn) rồi gửi ảnh cho máy in. Cách này gửi
chữ, nét kẻ dạng vector -> máy in tự in ở độ phân giải của nó (600/1200 dpi), chữ sắc nét như in từ Word, lệnh in
nhỏ và nhanh hơn với văn bản nhiều trang.

- Thiết lập máy in tạo lại từ các lựa chọn trong hộp thoại In (máy in, khổ giấy, hướng, số bản, đối chiếu, 2 mặt,
  đen trắng). Thiết lập riêng của driver chọn trong "Thuộc tính máy in" (khay giấy, chất lượng…) không mang sang được
  -> cần các thiết lập đó thì bỏ chọn "In vector".
- Trang có ô biểu mẫu / khung chữ ký số (widget): vẽ thành ảnh 600 dpi như cách thường (PDFium chỉ vẽ biểu mẫu lên
  ảnh), các trang khác vẫn vector.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes as W

MM = 72 / 25.4

DM_ORIENTATION, DM_PAPERSIZE, DM_PAPERLENGTH, DM_PAPERWIDTH = 0x1, 0x2, 0x4, 0x8
DM_COPIES, DM_COLOR, DM_DUPLEX, DM_COLLATE = 0x100, 0x800, 0x1000, 0x8000
DM_OUT_BUFFER, DM_IN_BUFFER = 2, 8
DMPAPER_USER = 256
# khổ giấy chuẩn (mm, dọc) -> mã DMPAPER của Windows
PAPER_CODES = {(210, 297): 9, (297, 420): 8, (148, 210): 11, (216, 279): 1, (216, 356): 5, (182, 257): 13}
LOGPIXELSX, LOGPIXELSY = 88, 90
PHYSICALOFFSETX, PHYSICALOFFSETY = 112, 113


class NotStarted(OSError):
    """Chưa gửi gì tới máy in -> có thể in lại bằng cách thường."""


class DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", W.WCHAR * 32), ("dmSpecVersion", W.WORD), ("dmDriverVersion", W.WORD),
                ("dmSize", W.WORD), ("dmDriverExtra", W.WORD), ("dmFields", W.DWORD),
                ("dmOrientation", ctypes.c_short), ("dmPaperSize", ctypes.c_short),
                ("dmPaperLength", ctypes.c_short), ("dmPaperWidth", ctypes.c_short),
                ("dmScale", ctypes.c_short), ("dmCopies", ctypes.c_short), ("dmDefaultSource", ctypes.c_short),
                ("dmPrintQuality", ctypes.c_short), ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
                ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
                ("dmFormName", W.WCHAR * 32), ("dmLogPixels", W.WORD), ("dmBitsPerPel", W.DWORD),
                ("dmPelsWidth", W.DWORD), ("dmPelsHeight", W.DWORD), ("dmDisplayFlags", W.DWORD),
                ("dmDisplayFrequency", W.DWORD), ("dmICMMethod", W.DWORD), ("dmICMIntent", W.DWORD),
                ("dmMediaType", W.DWORD), ("dmDitherType", W.DWORD), ("dmReserved1", W.DWORD),
                ("dmReserved2", W.DWORD), ("dmPanningWidth", W.DWORD), ("dmPanningHeight", W.DWORD)]


class DOCINFOW(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_int), ("lpszDocName", W.LPCWSTR), ("lpszOutput", W.LPCWSTR),
                ("lpszDatatype", W.LPCWSTR), ("fwType", W.DWORD)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                ("biClrImportant", W.DWORD)]


def available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import pypdfium2.raw as pdfium_c
        return hasattr(pdfium_c, "FPDF_RenderPage")
    except Exception:
        return False


def paper_code(paper_pt) -> int:
    w, h = sorted(paper_pt)
    key = (round(w / MM), round(h / MM))
    for (pw, ph), code in PAPER_CODES.items():
        if abs(key[0] - pw) <= 1 and abs(key[1] - ph) <= 1:
            return code
    return DMPAPER_USER


def _api():
    winspool = ctypes.WinDLL("winspool.drv")
    gdi = ctypes.WinDLL("gdi32")
    winspool.OpenPrinterW.argtypes = (W.LPCWSTR, ctypes.POINTER(W.HANDLE), ctypes.c_void_p)
    winspool.DocumentPropertiesW.argtypes = (W.HWND, W.HANDLE, W.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, W.DWORD)
    winspool.DocumentPropertiesW.restype = ctypes.c_long
    winspool.ClosePrinter.argtypes = (W.HANDLE,)
    gdi.CreateDCW.argtypes = (W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, ctypes.c_void_p)
    gdi.CreateDCW.restype = W.HDC
    gdi.ResetDCW.argtypes = (W.HDC, ctypes.c_void_p)
    gdi.ResetDCW.restype = W.HDC
    gdi.StartDocW.argtypes = (W.HDC, ctypes.POINTER(DOCINFOW))
    for f in ("StartPage", "EndPage", "EndDoc", "AbortDoc", "DeleteDC", "SaveDC"):
        getattr(gdi, f).argtypes = (W.HDC,)
    gdi.RestoreDC.argtypes = (W.HDC, ctypes.c_int)
    gdi.GetDeviceCaps.argtypes = (W.HDC, ctypes.c_int)
    gdi.IntersectClipRect.argtypes = (W.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
    gdi.StretchDIBits.argtypes = (W.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_uint, W.DWORD)
    gdi.SetStretchBltMode.argtypes = (W.HDC, ctypes.c_int)
    return winspool, gdi


def _devmode(winspool, name: str, paper_pt, landscape: bool, copies: int, collate: bool, duplex: int,
             gray: bool):
    h = W.HANDLE()
    if not winspool.OpenPrinterW(name, ctypes.byref(h), None):
        raise NotStarted(f"Không mở được máy in {name}")
    try:
        size = winspool.DocumentPropertiesW(None, h, name, None, None, 0)
        if size <= 0:
            raise NotStarted("Không đọc được thiết lập máy in")
        buf = ctypes.create_string_buffer(size)
        if winspool.DocumentPropertiesW(None, h, name, buf, None, DM_OUT_BUFFER) < 0:
            raise NotStarted("Không đọc được thiết lập máy in")
        dm = DEVMODEW.from_buffer(buf)
        code = paper_code(paper_pt)
        dm.dmPaperSize = code
        dm.dmFields |= DM_PAPERSIZE | DM_ORIENTATION | DM_COPIES | DM_COLLATE | DM_COLOR | DM_DUPLEX
        if code == DMPAPER_USER:
            w, hh = sorted(paper_pt)
            dm.dmPaperWidth = int(round(w / MM * 10))         # đơn vị 0,1 mm
            dm.dmPaperLength = int(round(hh / MM * 10))
            dm.dmFields |= DM_PAPERWIDTH | DM_PAPERLENGTH
        dm.dmOrientation = 2 if landscape else 1
        dm.dmCopies = max(1, min(copies, 9999))
        dm.dmCollate = 1 if collate else 0
        dm.dmDuplex = {0: 1, 1: 2, 2: 3}.get(duplex, 1)       # 1 một mặt, 2 lật cạnh dài, 3 lật cạnh ngắn
        dm.dmColor = 1 if gray else 2                          # 1 đen trắng, 2 màu
        del dm
        out = ctypes.create_string_buffer(size)
        if winspool.DocumentPropertiesW(None, h, name, out, buf, DM_IN_BUFFER | DM_OUT_BUFFER) < 0:
            return buf
        return out
    finally:
        winspool.ClosePrinter(h)


def _has_widgets(page) -> bool:
    import pypdfium2.raw as pdfium_c
    widget = getattr(pdfium_c, "FPDF_ANNOT_WIDGET", 20)
    for k in range(pdfium_c.FPDFPage_GetAnnotCount(page.raw)):
        a = pdfium_c.FPDFPage_GetAnnot(page.raw, k)
        try:
            if pdfium_c.FPDFAnnot_GetSubtype(a) == widget:
                return True
        finally:
            pdfium_c.FPDFPage_CloseAnnot(a)
    return False


def _blit(gdi, hdc, img, x, y, w, h):
    """Vẽ QImage (đã đúng cỡ) lên máy in bằng StretchDIBits."""
    from PySide6.QtGui import QImage
    img = img.convertToFormat(QImage.Format_BGR888)          # GDI: BGR, mỗi dòng chia hết cho 4 byte (QImage có sẵn)
    bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), img.width(), -img.height(), 1, 24, 0, 0, 0, 0, 0, 0)
    bits = bytes(img.constBits())
    gdi.SetStretchBltMode(hdc, 4)                            # HALFTONE
    gdi.StretchDIBits(hdc, x, y, w, h, 0, 0, img.width(), img.height(), bits, ctypes.byref(bmi), 0, 0x00CC0020)


def print_vector(doc, printer, sheets, paper, opts, progress=None) -> int:
    """In các tờ đã xếp (printing.plan_sheets) bằng GDI. Trả về số tờ đã in. Lỗi trước khi bắt đầu in: NotStarted
    (printing.py quay về cách in ảnh)."""
    import pypdfium2.raw as pdfium_c
    from PySide6.QtPrintSupport import QPrinter
    from .printing import page_image
    winspool, gdi = _api()
    name = printer.printerName()
    duplex = {QPrinter.DuplexNone: 0, QPrinter.DuplexLongSide: 1, QPrinter.DuplexShortSide: 2}.get(printer.duplex(), 0)
    land = sheets[0].landscape
    dm = _devmode(winspool, name, paper, land, printer.copyCount(), printer.collateCopies(), duplex, opts.gray)
    hdc = gdi.CreateDCW("WINSPOOL", name, None, dm)
    if not hdc:
        raise NotStarted("Không tạo được kết nối tới máy in")
    try:
        pdfium_c.FPDF_SetPrintMode(0)                          # EMF (mặc định của PDFium)
    except Exception:
        pass
    di = DOCINFOW(ctypes.sizeof(DOCINFOW), printer.docName() or doc.name, None, None, 0)
    if gdi.StartDocW(hdc, ctypes.byref(di)) <= 0:
        gdi.DeleteDC(hdc)
        raise NotStarted("Máy in không nhận lệnh in")
    count = 0
    ok = False
    try:
        for sh in sheets:
            if sh.landscape != land:                           # đổi hướng giấy giữa các tờ
                land = sh.landscape
                d = DEVMODEW.from_buffer(dm)
                d.dmOrientation = 2 if land else 1
                d.dmFields |= DM_ORIENTATION
                del d
                gdi.ResetDCW(hdc, dm)
            if gdi.StartPage(hdc) <= 0:
                raise RuntimeError("Máy in báo lỗi khi bắt đầu trang")
            dpx = gdi.GetDeviceCaps(hdc, LOGPIXELSX) / 72.0
            dpy = gdi.GetDeviceCaps(hdc, LOGPIXELSY) / 72.0
            ox = gdi.GetDeviceCaps(hdc, PHYSICALOFFSETX)
            oy = gdi.GetDeviceCaps(hdc, PHYSICALOFFSETY)
            for slot in sh.slots:
                x, y, w, h = slot.rect
                X, Y = int(round(x * dpx)) - ox, int(round(y * dpy)) - oy
                Wd, Hd = max(1, int(round(w * dpx))), max(1, int(round(h * dpy)))
                page = doc.page(slot.page)
                st = gdi.SaveDC(hdc)
                gdi.IntersectClipRect(hdc, X, Y, X + Wd, Y + Hd)
                try:
                    if _has_widgets(page):                     # ô biểu mẫu / chữ ký số: vẽ ảnh 600 dpi
                        img = page_image(doc, slot, min(dpx, 600 / 72), opts, None, crisp=True)
                        _blit(gdi, hdc, img, X, Y, Wd, Hd)
                    else:
                        _render_vector(doc, slot.page, hdc, X, Y, Wd, Hd, 1 if slot.rotate else 0, opts.notes)
                finally:
                    gdi.RestoreDC(hdc, st)
            if gdi.EndPage(hdc) <= 0:
                raise RuntimeError("Máy in báo lỗi khi kết thúc trang")
            count += 1
            if progress is not None and progress(count, len(sheets)) is False:
                break
        ok = True
    finally:
        if ok:
            gdi.EndDoc(hdc)
        else:
            gdi.AbortDoc(hdc)
        gdi.DeleteDC(hdc)
    return count


def _render_vector(doc, i, hdc, x, y, w, h, rotate, notes):
    import pypdfium2.raw as pdfium_c
    flags = pdfium_c.FPDF_ANNOT | pdfium_c.FPDF_PRINTING
    anns, old = [], []
    if not notes:                                              # ẩn tạm biểu tượng ghi chú (file không đổi)
        anns = doc._note_annots(i)
        H = getattr(pdfium_c, "FPDF_ANNOT_FLAG_HIDDEN", 2)
        old = [pdfium_c.FPDFAnnot_GetFlags(a) for a in anns]
        for a, f in zip(anns, old):
            pdfium_c.FPDFAnnot_SetFlags(a, f | H)
    try:
        pdfium_c.FPDF_RenderPage(ctypes.c_void_p(hdc), doc.page(i).raw, x, y, w, h, rotate, flags)
    finally:
        for a, f in zip(anns, old):
            pdfium_c.FPDFAnnot_SetFlags(a, f)
            pdfium_c.FPDFPage_CloseAnnot(a)

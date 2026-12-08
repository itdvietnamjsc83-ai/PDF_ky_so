"""1.0.26 – làm việc với Word / Excel / PowerPoint ĐANG MỞ trên máy.

1) Bản in từ máy in ảo lưu cạnh file gốc: lệnh in không mang đường dẫn file gốc (chỉ có tên tài liệu), nên khi nhận
   bản in, phần mềm hỏi Word / Excel / PowerPoint đang chạy danh sách tài liệu đang mở (đường dẫn đầy đủ) và chọn
   tài liệu vừa in:
   - Windows: tên lệnh in lấy từ hàng đợi máy in ảo (bộ cài bật "giữ lại lệnh đã in" – KeepPrintedJobs); có tên thì
     khớp theo tên file; không có thì lấy tài liệu đang làm việc (Word ưu tiên).
   - macOS: PDF Services chuyển kèm tên tài liệu -> khớp theo tên.
   Không tìm được (file chưa lưu lần nào, Office đã đóng…) -> giữ cách cũ (hỏi nơi lưu).
2) Lệnh "Chuyển Word đang mở": bảo chính Word đang mở xuất PDF (không khởi động Word mới, không qua máy in ảo ->
   nhanh, đúng khổ giấy tự đặt, chữ nét như bản gốc) rồi lưu cạnh file gốc.
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

PRINTERS = {"sign": "PDF Ky so", "open": "PDF Ky so - Mo file", "tray": "PDF Khay ghep"}

# ---------------------------------------------------------------- Windows (PowerShell + COM)
# Đầu ra: "JOB<tab>b64(tên lệnh in)", "DOC<tab>loại<tab>đang làm việc 1/0<tab>b64(đường dẫn)"; đường dẫn mã hóa base64
# UTF-8 để tên thư mục có dấu không bị đổi bảng mã.
_PS_FIND = r"""
param([string]$Printer)
$ErrorActionPreference = 'Stop'
function B([string]$s) { return [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($s)) }
$job = ''
if ($Printer) {
  try {
    $jobs = @(Get-PrintJob -PrinterName $Printer -ErrorAction Stop | Sort-Object SubmittedTime)
    if ($jobs.Count -gt 0) {
      $job = [string]$jobs[$jobs.Count - 1].DocumentName
      foreach ($x in $jobs) { try { Remove-PrintJob -InputObject $x -ErrorAction Stop } catch {} }
    }
  } catch {}
}
Write-Output ("JOB`t" + (B $job))
$apps = @(@('word', 'Word.Application'), @('word', 'KWPS.Application'), @('excel', 'Excel.Application'),
          @('excel', 'KET.Application'), @('powerpoint', 'PowerPoint.Application'), @('powerpoint', 'KWPP.Application'))
foreach ($pair in $apps) {
  try { $app = [Runtime.InteropServices.Marshal]::GetActiveObject($pair[1]) } catch { continue }
  try {
    $act = ''
    if ($pair[0] -eq 'word') { try { $act = $app.ActiveDocument.FullName } catch {} ; $docs = $app.Documents }
    elseif ($pair[0] -eq 'excel') { try { $act = $app.ActiveWorkbook.FullName } catch {} ; $docs = $app.Workbooks }
    else { try { $act = $app.ActivePresentation.FullName } catch {} ; $docs = $app.Presentations }
    foreach ($d in $docs) {
      try { $f = [string]$d.FullName; Write-Output ("DOC`t" + $pair[0] + "`t" + [int]($f -eq $act) + "`t" + (B $f)) } catch {}
    }
  } catch {}
}
"""

# Xuất tài liệu Word đang làm việc ra PDF ($Dst) -> "OK<tab>b64(đường dẫn file Word)"; "NOWORD"; "NODOC";
# "ERR<tab>lỗi".
_PS_EXPORT = r"""
param([string]$Dst)
$ErrorActionPreference = 'Stop'
function B([string]$s) { return [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($s)) }
$app = $null
foreach ($p in @('Word.Application', 'KWPS.Application')) {
  try { $a = [Runtime.InteropServices.Marshal]::GetActiveObject($p); if ($a.Visible) { $app = $a; break } } catch {}
}
if (-not $app) { Write-Output 'NOWORD'; exit 0 }
try { $doc = $app.ActiveDocument } catch { Write-Output 'NODOC'; exit 0 }
if (-not $doc) { Write-Output 'NODOC'; exit 0 }
try {
  $doc.ExportAsFixedFormat($Dst, 17, $false, 0, 0, 0, 0, 0, $true, $true, 1, $false, $true, $false)
  Write-Output ("OK`t" + (B ([string]$doc.FullName)))
} catch {
  Write-Output ("ERR`t" + ($_.Exception.Message -replace "`r?`n", " "))
}
"""


def _ps(script: str, args: list[str], timeout: int) -> str:
    fd, path = tempfile.mkstemp(prefix="pdfkyso_live_", suffix=".ps1")
    with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
        f.write(script)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", path]
                           + args, capture_output=True, text=True, errors="replace", timeout=timeout,
                           creationflags=0x08000000 if sys.platform == "win32" else 0)
        return r.stdout or ""
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _b64(s: str) -> str:
    try:
        return base64.b64decode(s.strip()).decode("utf-8")
    except Exception:
        return ""


# ---------------------------------------------------------------- macOS (AppleScript)
_OSA_FIND = r'''
set out to ""
set appsList to {{"word", "Microsoft Word"}, {"excel", "Microsoft Excel"}, {"powerpoint", "Microsoft PowerPoint"}}
repeat with pr in appsList
  set k to item 1 of pr
  set n to item 2 of pr
  if application n is running then
    try
      if k is "word" then
        tell application "Microsoft Word" to set fs to full name of documents
        try
          tell application "Microsoft Word" to set act to full name of active document
        on error
          set act to ""
        end try
      else if k is "excel" then
        tell application "Microsoft Excel" to set fs to full name of workbooks
        try
          tell application "Microsoft Excel" to set act to full name of active workbook
        on error
          set act to ""
        end try
      else
        tell application "Microsoft PowerPoint" to set fs to full name of presentations
        try
          tell application "Microsoft PowerPoint" to set act to full name of active presentation
        on error
          set act to ""
        end try
      end if
      repeat with f in fs
        set f to f as text
        if f is act then
          set a to "1"
        else
          set a to "0"
        end if
        if f does not start with "/" then
          try
            set f to POSIX path of f
          end try
        end if
        set out to out & "DOC" & tab & k & tab & a & tab & f & linefeed
      end repeat
    end try
  end if
end repeat
return out
'''

_OSA_EXPORT = r'''
on run argv
  set dst to item 1 of argv
  if application "Microsoft Word" is not running then return "NOWORD"
  tell application "Microsoft Word"
    try
      set d to active document
    on error
      return "NODOC"
    end try
    set fn to full name of d
    try
      save as d file name dst file format format PDF
    on error errMsg
      try
        save as d file name ((POSIX file dst) as string) file format format PDF
      on error errMsg2
        return "ERR" & tab & errMsg2
      end try
    end try
  end tell
  set fn to fn as text
  if fn does not start with "/" then
    try
      set fn to POSIX path of fn
    end try
  end if
  return "OK" & tab & fn
end run
'''


def _osa(script: str, args: list[str], timeout: int) -> str:
    r = subprocess.run(["/usr/bin/osascript", "-e", script] + args, capture_output=True, text=True,
                       errors="replace", timeout=timeout)
    return r.stdout or ""


# ---------------------------------------------------------------- chọn tài liệu nguồn
def clean_job_name(name: str) -> str:
    """Tên lệnh in -> tên file: bỏ tiền tố "Microsoft Word - ", phần mở rộng .pdf do PDF Services thêm…"""
    n = (name or "").strip()
    n = re.sub(r"^(Microsoft (Word|Excel|PowerPoint)|WPS (Writer|Spreadsheets|Presentation))\s*-\s*", "", n, flags=re.I)
    return n.strip()


def _norm(s: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFC", s).casefold()


def pick_source(job: str, docs: list[tuple[str, bool, str]]) -> str | None:
    """docs: [(loại, đang làm việc?, đường dẫn)]. Chọn file gốc của bản in. Chỉ nhận file đã lưu (có thư mục)."""
    docs = [(k, a, p) for k, a, p in docs if p and os.path.isabs(p) and os.path.isfile(p)]
    if not docs:
        return None
    name = clean_job_name(job)
    if name:
        n = _norm(name)
        stem = _norm(os.path.splitext(name)[0])
        hits = [d for d in docs if _norm(os.path.basename(d[2])) == n] or \
               [d for d in docs if _norm(os.path.splitext(os.path.basename(d[2]))[0]) == stem]
        if hits:
            hits.sort(key=lambda d: not d[1])                 # tài liệu đang làm việc trước
            return hits[0][2]
        return None                                          # có tên lệnh in mà không khớp: không đoán
    active = [d for d in docs if d[1]]
    if len(active) == 1:
        return active[0][2]
    for k in ("word", "excel", "powerpoint"):
        for d in active:
            if d[0] == k:
                return d[2]
    return None


def _parse_docs(out: str, encoded: bool) -> tuple[str, list[tuple[str, bool, str]]]:
    job, docs = "", []
    for ln in out.splitlines():
        parts = ln.rstrip("\r").split("\t")
        if parts[0] == "JOB" and len(parts) >= 2:
            job = _b64(parts[1]) if encoded else parts[1]
        elif parts[0] == "DOC" and len(parts) >= 4:
            path = _b64(parts[3]) if encoded else "\t".join(parts[3:])
            docs.append((parts[1], parts[2] == "1", path))
    return job, docs


def find_printed_source(kind: str, hint: str = "", timeout: int = 20) -> str | None:
    """Đường dẫn file Word / Excel / PowerPoint vừa in ra máy in ảo (kind: sign | open | tray), None nếu không rõ."""
    try:
        if sys.platform == "win32":
            job, docs = _parse_docs(_ps(_PS_FIND, ["-Printer", PRINTERS.get(kind, "")], timeout), True)
        elif sys.platform == "darwin":
            _j, docs = _parse_docs(_osa(_OSA_FIND, [], timeout), False)
            job = hint
        else:
            return None
    except (OSError, subprocess.SubprocessError):
        return None
    return pick_source(job or hint, docs)


def unique_pdf_beside(src: str) -> str:
    """<thư mục file gốc>/<tên file gốc>.pdf; đã có thì thêm _2, _3… (không ghi đè)."""
    folder = os.path.dirname(src)
    stem = os.path.splitext(os.path.basename(src))[0]
    out = os.path.join(folder, stem + ".pdf")
    k = 2
    while os.path.exists(out):
        out = os.path.join(folder, f"{stem}_{k}.pdf")
        k += 1
    return out


def save_beside(pdf: str, src: str) -> str | None:
    """Chép bản PDF vào cạnh file gốc. Trả về đường dẫn mới, None nếu thư mục không ghi được."""
    try:
        dst = unique_pdf_beside(src)
        shutil.copyfile(pdf, dst)
        return dst
    except OSError:
        return None


class LiveError(Exception):
    pass


def export_active_word(timeout: int = 300) -> tuple[str, str]:
    """Bảo Word đang mở xuất tài liệu đang làm việc ra PDF, lưu cạnh file gốc.
    Trả về (đường dẫn PDF, đường dẫn file Word). Lỗi: LiveError (thông báo cho người dùng)."""
    tag = "pdfkyso_" + uuid.uuid4().hex[:12] + ".pdf"
    if sys.platform == "win32":
        from .office import cache_dir
        tmp = os.path.join(cache_dir(), tag)
        try:
            out = _ps(_PS_EXPORT, ["-Dst", tmp], timeout).strip()
        except subprocess.TimeoutExpired:
            raise LiveError("Word không phản hồi (quá thời gian). Hãy đóng hộp thoại đang mở trong Word rồi thử lại.")
        src = _b64(out.split("\t", 1)[1]) if out.startswith("OK\t") else ""
    elif sys.platform == "darwin":
        from .macintegration import office_work_dir
        work = office_work_dir()                       # thư mục Word (hộp cát) đã được cấp quyền ghi
        os.makedirs(work, exist_ok=True)
        tmp = os.path.join(work, tag)
        try:
            out = _osa(_OSA_EXPORT, [tmp], timeout).strip()
        except subprocess.TimeoutExpired:
            raise LiveError("Word không phản hồi (quá thời gian). Hãy đóng hộp thoại đang mở trong Word rồi thử lại.")
        src = out.split("\t", 1)[1] if out.startswith("OK\t") else ""
    else:
        raise LiveError("Chức năng này cần Microsoft Word trên Windows hoặc macOS.")
    if out.startswith("NOWORD") or not out:
        raise LiveError("Chưa mở Microsoft Word. Hãy mở tài liệu trong Word rồi bấm lại.")
    if out.startswith("NODOC"):
        raise LiveError("Word chưa mở tài liệu nào.")
    if out.startswith("ERR"):
        raise LiveError("Word báo lỗi khi xuất PDF:\n" + out[4:][-600:])
    made = next((p for p in (tmp, tmp + ".pdf") if os.path.exists(p) and os.path.getsize(p) > 0), None)
    if not made:
        raise LiveError("Word không tạo được file PDF.")
    folder_ok = bool(src) and os.path.isabs(src) and os.path.isdir(os.path.dirname(src))
    if folder_ok:
        try:
            dst = unique_pdf_beside(src)
            shutil.move(made, dst)
            return dst, src
        except OSError:
            pass
    # tài liệu chưa lưu lần nào (Document1) / thư mục không ghi được: để ở bộ nhớ đệm, người dùng tự Lưu thành
    return made, src

"""1.0.26 – Office chạy nền để chuyển Word / Excel / PowerPoint sang PDF nhanh hơn (chỉ Windows).

Trước đây mỗi lần chuyển: khởi động PowerShell + khởi động Word ẩn + xuất PDF + tắt Word (3–6 giây chỉ để khởi động).
Nay:
- MỘT tiến trình PowerShell giữ kết nối tới Office, nhận việc qua stdin (mỗi dòng = danh sách việc dạng JSON mã hóa
  base64, để đường dẫn có dấu tiếng Việt không bị đổi bảng mã), trả "OK<tab>id" / "ERR<tab>id<tab>lỗi" rồi "END".
- Word: nếu người dùng ĐANG MỞ Word thì dùng luôn Word đó (mở tài liệu ẩn, xuất xong đóng) -> không phải khởi động
  Word. File đang mở sẵn trong Word (đã lưu) thì xuất thẳng, không mở lại. Không có Word đang chạy: tạo Word ẩn riêng,
  giữ lại IDLE giây sau lần chuyển cuối (chuyển tiếp file sau gần như tức thì) rồi tự tắt.
- Word ẩn riêng không chạy macro tự động (AutomationSecurity = 3), không hiện hộp thoại (DisplayAlerts = 0).
- Kiểm tra định kỳ (TICK): nếu Windows "gửi nhầm" tài liệu người dùng mở (nhấp đúp file .docx) vào Word ẩn của mình
  thì hiện Word đó lên và trả lại cho người dùng, không tắt.
Lỗi bất thường của tiến trình nền -> office.py tự quay về cách cũ (mỗi lần một PowerShell).
"""
from __future__ import annotations

import atexit
import base64
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

IDLE = 120                 # giây: Word ẩn riêng tự tắt khi không có việc
TICK = 3                   # giây: chu kỳ kiểm tra Word ẩn có bị người dùng mở tài liệu vào không

_PS_SERVER = r"""
param([string]$Kind, [string]$Prog)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch {}   # không BOM
function Say([string]$s) { [Console]::Out.WriteLine($s); [Console]::Out.Flush() }
function Msg($e) { return ($e.Exception.Message -replace "`r?`n", " ") }
$script:own = $null
$script:app = $null
$script:isOwn = $true

function Count-Docs($a) {
  if ($Kind -eq 'word') { return $a.Documents.Count }
  if ($Kind -eq 'excel') { return $a.Workbooks.Count }
  return $a.Presentations.Count
}

function Get-App {
  if ($Kind -eq 'word') {
    # Word người dùng đang mở (đang hiện) -> dùng luôn, khỏi khởi động Word
    try {
      $a = [Runtime.InteropServices.Marshal]::GetActiveObject($Prog)
      if ($a -and $a.Visible) { $script:app = $a; $script:isOwn = $false; return }
    } catch {}
  }
  if ($script:own) {
    try { $null = $script:own.Name } catch { $script:own = $null }      # người dùng đã tắt / Office bị treo
  }
  if (-not $script:own) {
    $script:own = New-Object -ComObject $Prog
    try { $script:own.DisplayAlerts = 0 } catch {}
    if ($Kind -ne 'powerpoint') { try { $script:own.Visible = $false } catch {} }
    try { $script:own.AutomationSecurity = 3 } catch {}
  }
  $script:app = $script:own; $script:isOwn = $true
}

function Release-Own {
  # Word ẩn của mình có tài liệu người dùng mở vào -> hiện lên, trả lại cho người dùng (không tắt)
  if (-not $script:own) { return }
  try {
    if ((Count-Docs $script:own) -gt 0) {
      try { $script:own.ScreenUpdating = $true } catch {}
      try { $script:own.DisplayAlerts = -1 } catch {}
      try { $script:own.Visible = $true } catch {}
      $script:own = $null
    }
  } catch { $script:own = $null }
}

function Do-Word($app, $j, $isOwn) {
  $doc = $null; $close = $true; $src = $j.src; $tmp = $null
  if (-not $isOwn) {
    foreach ($d in $app.Documents) {
      try { if ($d.FullName -eq $j.src) { $doc = $d; break } } catch {}
    }
    if ($doc) {
      if ($doc.Saved) { $close = $false }
      else {
        # đang mở và đang sửa dở: xuất bản đã lưu trên đĩa (bản chép tạm), không đụng tài liệu người dùng đang sửa
        $tmp = Join-Path $env:TEMP ("pdfkyso_" + [guid]::NewGuid().ToString('N') + [IO.Path]::GetExtension($j.src))
        Copy-Item -LiteralPath $j.src -Destination $tmp
        $src = $tmp; $doc = $null
      }
    }
  }
  $oldSec = $null
  try {
    if (-not $doc) {
      if (-not $isOwn) { try { $oldSec = $app.AutomationSecurity; $app.AutomationSecurity = 3 } catch {} }
      try {
        # Open(File, ConfirmConversions, ReadOnly, AddToRecentFiles, ..., Visible=$false)
        $doc = $app.Documents.Open($src, $false, $true, $false, [Type]::Missing, [Type]::Missing, [Type]::Missing,
                                   [Type]::Missing, [Type]::Missing, [Type]::Missing, [Type]::Missing, $false)
      } catch {
        $doc = $app.Documents.Open($src, $false, $true, $false)
      }
    }
    $doc.ExportAsFixedFormat($j.dst, 17, $false, 0, 0, 0, 0, 0, $true, $true, 1, $false, $true, $false)
  } finally {
    if ($doc -and $close) { try { $doc.Close($false) } catch {} }
    if ($oldSec -ne $null) { try { $app.AutomationSecurity = $oldSec } catch {} }
    if ($tmp) { try { Remove-Item -LiteralPath $tmp -Force } catch {} }
  }
}

function Do-Other($app, $j) {
  $doc = $null
  try {
    if ($Kind -eq 'excel') {
      $doc = $app.Workbooks.Open($j.src, 0, $true)
      $want = @()
      if ($j.sheets) { $want = $j.sheets -split '\|' }
      foreach ($ws in $doc.Worksheets) {
        if ($want.Count -gt 0 -and -not ($want -contains $ws.Name)) { try { $ws.Visible = 0 } catch {} ; continue }
        if ($j.fit -or $j.orient) {
          try {
            $ps = $ws.PageSetup
            if ($j.fit -eq 'page') { $ps.Zoom = $false; $ps.FitToPagesWide = 1; $ps.FitToPagesTall = 1 }
            elseif ($j.fit -eq 'width') { $ps.Zoom = $false; $ps.FitToPagesWide = 1; $ps.FitToPagesTall = $false }
            if ($j.orient -eq 'portrait') { $ps.Orientation = 1 } elseif ($j.orient -eq 'landscape') { $ps.Orientation = 2 }
          } catch {}
        }
      }
      $doc.ExportAsFixedFormat(0, $j.dst, 0, $true, $false)
    } else {
      $doc = $app.Presentations.Open($j.src, $true, $false, $false)
      $doc.SaveAs($j.dst, 32)
    }
  } finally {
    if ($doc) { try { $doc.Close($false) } catch { try { $doc.Close() } catch {} } }
  }
}

try {
  Say 'READY'
  while ($true) {
    $line = [Console]::In.ReadLine()
    if ($line -eq $null -or $line -eq 'QUIT') { break }
    if ($line -eq 'TICK') { Release-Own; Say 'TOCK'; continue }
    # -InputObject (không qua ống |): PowerShell 5.1 không bọc mảng JSON thêm một lớp
    $list = ConvertFrom-Json -InputObject ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($line)))
    try { Get-App } catch { Say ("NOAPP`t" + (Msg $_)); Say 'END'; continue }
    foreach ($j in $list) {
      try {
        if ($Kind -eq 'word') { Do-Word $script:app $j $script:isOwn } else { Do-Other $script:app $j }
        Say ("OK`t" + $j.id)
      } catch {
        Say ("ERR`t" + $j.id + "`t" + (Msg $_))
      }
    }
    Release-Own
    Say 'END'
  }
} finally {
  if ($script:own) {
    try {
      if ((Count-Docs $script:own) -eq 0) { $script:own.Quit() } else { $script:own.Visible = $true }
    } catch {}
    try { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($script:own) } catch {}
  }
}
"""


class ServerBroken(Exception):
    """Tiến trình nền không dùng được -> office.py quay về cách cũ."""


def enabled() -> bool:
    return (os.name == "nt" and sys.platform == "win32" and not os.environ.get("PDFKYSO_NO_OFFICE_SERVER")
            and bool(shutil.which("powershell")))


_script_path: str | None = None


def _script() -> str:
    global _script_path
    if _script_path and os.path.exists(_script_path):
        return _script_path
    fd, p = tempfile.mkstemp(prefix="pdfkyso_office_", suffix=".ps1")
    with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
        f.write(_PS_SERVER)
    _script_path = p
    return p


class _Server:
    def __init__(self, kind: str, prog: str):
        self.kind, self.prog = kind, prog
        self.lock = threading.Lock()
        self.last = time.monotonic()
        flags = 0x08000000                                 # CREATE_NO_WINDOW
        try:
            self.proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", _script(),
                 "-Kind", kind, "-Prog", prog],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=flags)
        except OSError as e:
            raise ServerBroken(str(e))
        self.q: queue.Queue = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        if self._line(30) != "READY":
            self.kill()
            raise ServerBroken("PowerShell không khởi động")

    def _reader(self):
        try:
            for ln in self.proc.stdout:
                self.q.put(ln.rstrip("\r\n").lstrip("\ufeff"))
        except Exception:
            pass
        self.q.put(None)

    def _line(self, timeout: float):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return "TIMEOUT"

    def alive(self) -> bool:
        return self.proc.poll() is None

    def _send(self, s: str):
        try:
            self.proc.stdin.write(s + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError) as e:
            raise ServerBroken(str(e))

    def run(self, data: list[dict], timeout: float) -> str:
        """Gửi một lô việc, trả về các dòng kết quả (giống đầu ra của cách cũ). Quá giờ: TimeoutError."""
        with self.lock:
            line = base64.b64encode(json.dumps(data, ensure_ascii=False).encode("utf-8")).decode("ascii")
            self._send(line)
            out = []
            end = time.monotonic() + timeout
            while True:
                ln = self._line(max(0.1, end - time.monotonic()))
                if ln == "END":
                    break
                if ln is None:
                    raise ServerBroken("tiến trình nền dừng giữa chừng")
                if ln == "TIMEOUT":
                    self.kill()
                    raise TimeoutError
                if ln != "TOCK":
                    out.append(ln)
            self.last = time.monotonic()
            return "\n".join(out) + "\n"

    def tick(self):
        if not self.lock.acquire(blocking=False):
            return
        try:
            self._send("TICK")
            while True:
                ln = self._line(20)
                if ln in ("TOCK", None, "TIMEOUT"):
                    break
        except ServerBroken:
            pass
        finally:
            self.lock.release()

    def quit(self):
        try:
            with self.lock:
                self._send("QUIT")
            self.proc.wait(timeout=15)
        except Exception:
            self.kill()

    def kill(self):
        try:
            self.proc.kill()
        except Exception:
            pass


_servers: dict[tuple[str, str], _Server] = {}
_glock = threading.Lock()
_watch_started = False


def _watch():
    while True:
        time.sleep(TICK)
        with _glock:
            items = list(_servers.items())
        for key, s in items:
            if not s.alive():
                with _glock:
                    _servers.pop(key, None)
                continue
            if time.monotonic() - s.last > IDLE and not s.lock.locked():
                with _glock:
                    _servers.pop(key, None)
                s.quit()
            else:
                s.tick()


def get(kind: str, prog: str) -> _Server:
    global _watch_started
    with _glock:
        s = _servers.get((kind, prog))
        if s is not None and s.alive():
            return s
    s = _Server(kind, prog)
    with _glock:
        _servers[(kind, prog)] = s
        if not _watch_started:
            _watch_started = True
            threading.Thread(target=_watch, daemon=True).start()
    return s


def drop(kind: str, prog: str):
    with _glock:
        s = _servers.pop((kind, prog), None)
    if s is not None:
        s.kill()


def run(kind: str, prog: str, data: list[dict], timeout: float) -> str:
    """Chạy lô việc trên tiến trình nền (tạo nếu chưa có). Tiến trình hỏng giữa chừng: thử tạo lại một lần."""
    for attempt in (0, 1):
        s = get(kind, prog)
        try:
            return s.run(data, timeout)
        except ServerBroken:
            drop(kind, prog)
            if attempt:
                raise
    raise ServerBroken("không chạy được")


def warm_up(kind: str = "word", prog: str = "Word.Application"):
    """Khởi động sẵn PowerShell (Office chỉ khởi động khi có việc đầu tiên)."""
    if not enabled():
        return
    threading.Thread(target=lambda: _safe(get, kind, prog), daemon=True).start()


def _safe(fn, *a):
    try:
        fn(*a)
    except Exception:
        pass


@atexit.register
def shutdown():
    with _glock:
        items = list(_servers.values())
        _servers.clear()
    for s in items:
        s.quit()
    if _script_path:
        try:
            os.remove(_script_path)
        except OSError:
            pass

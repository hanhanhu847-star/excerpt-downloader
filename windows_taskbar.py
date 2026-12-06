"""Windows taskbar identity and relaunch icon for the Tk downloader."""
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import os
import subprocess
import uuid

APP_ID = 'LocalArchive.ExcerptDownloader.Desktop'

class GUID(c.Structure):
    _fields_ = [('data', c.c_ubyte * 16)]

    @classmethod
    def parse(cls, value):
        return cls.from_buffer_copy(uuid.UUID(value).bytes_le)

class KEY(c.Structure):
    _fields_ = [('fmtid', GUID), ('pid', w.DWORD)]

# PROPVARIANT's union has room for a pointer and an aligned counted array.
class DATA(c.Union):
    _fields_ = [('string', w.LPWSTR), ('align', c.c_void_p * 2),
                ('large', c.c_uint64)]

class VALUE(c.Structure):
    _fields_ = [('vt', w.WORD), ('reserved', w.WORD * 3), ('data', DATA)]

def _status(code):
    if code < 0:
        raise OSError(f'Windows shell HRESULT 0x{code & 0xffffffff:08x}')

def taskbar_identity(root, icon, launcher):
    if os.name != 'nt' or not Path(launcher).is_file():
        return
    win = c.WinDLL('user32')
    win.GetAncestor.argtypes = (w.HWND, w.UINT)
    win.GetAncestor.restype = w.HWND
    win.GetParent.argtypes = (w.HWND,)
    win.GetParent.restype = w.HWND
    root.update_idletasks()
    child = root.winfo_id()
    hwnd = win.GetAncestor(child, 2)
    if not hwnd or hwnd == child:
        hwnd = win.GetParent(child) or child
    shell = c.WinDLL('shell32')
    get_store = shell.SHGetPropertyStoreForWindow
    get_store.argtypes = (w.HWND, c.POINTER(GUID), c.POINTER(c.c_void_p))
    get_store.restype = c.c_long
    obj = c.c_void_p()
    iid = GUID.parse('886d8eeb-8cf2-4446-8d02-cdba1dbdcf99')
    _status(get_store(hwnd, c.byref(iid), c.byref(obj)))
    t = c.cast(obj, c.POINTER(c.POINTER(c.c_void_p))).contents
    release = c.WINFUNCTYPE(w.ULONG, c.c_void_p)(t[2])
    put = c.WINFUNCTYPE(c.c_long, c.c_void_p, c.POINTER(KEY), c.POINTER(VALUE))(t[6])
    commit = c.WINFUNCTYPE(c.c_long, c.c_void_p)(t[7])
    read = c.WINFUNCTYPE(c.c_long, c.c_void_p, c.POINTER(KEY), c.POINTER(VALUE))(t[5])
    clear = c.WinDLL('ole32').PropVariantClear
    clear.argtypes = (c.POINTER(VALUE),)
    fmt = GUID.parse('9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3')
    cmd = subprocess.list2cmdline([str(Path(os.environ['SystemRoot'])/'System32'/'wscript.exe'), str(launcher)])
    values = [(2, cmd), (3, f'{icon},0'), (4, '摘录下载器'), (5, APP_ID)]
    try:
        for pid, name in values:
            key = KEY(fmt, pid)
            val = VALUE()
            val.vt = 31
            chars = c.create_unicode_buffer(name)
            val.data.string = c.cast(chars, w.LPWSTR)
            _status(put(obj, c.byref(key), c.byref(val)))
        _status(commit(obj))
        for pid, name in values:
            val = VALUE()
            try:
                _status(read(obj, c.byref(KEY(fmt, pid)), c.byref(val)))
                if val.vt != 31 or val.data.string != name:
                    raise OSError(f'Taskbar property {pid} did not round-trip')
            finally:
                clear(c.byref(val))
    finally:
        release(obj)
    return hwnd

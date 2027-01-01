"""Windows current-user DPAPI, no plaintext files or command-line secrets."""
import ctypes as C, base64, os
from pathlib import Path
from ctypes import wintypes as W
class Blob(C.Structure):
    _fields_=[("cbData",W.DWORD),("pbData",C.POINTER(C.c_ubyte))]
def _crypt(data,unprotect=False):
    if os.name!="nt":raise RuntimeError("Windows DPAPI unavailable")
    raw=C.create_string_buffer(data); src=Blob(len(data),C.cast(raw,C.POINTER(C.c_ubyte))); dst=Blob()
    dll=C.WinDLL("Crypt32",use_last_error=True)
    fun=dll.CryptUnprotectData if unprotect else dll.CryptProtectData
    fun.argtypes=[C.POINTER(Blob),C.c_void_p,C.c_void_p,C.c_void_p,C.c_void_p,W.DWORD,C.POINTER(Blob)]
    fun.restype=W.BOOL
    if not fun(C.byref(src),None,None,None,None,1,C.byref(dst)):raise C.WinError(C.get_last_error())
    try:return C.string_at(dst.pbData,dst.cbData)
    finally:
        free=C.WinDLL("Kernel32",use_last_error=True).LocalFree
        free.argtypes=[C.c_void_p];free.restype=C.c_void_p;free(C.cast(dst.pbData,C.c_void_p))
def store(path,value):
    p=Path(path);data=_crypt(value.encode("utf-8"))
    result="PILATUS_DPAPI_BASE64:"+base64.b64encode(data).decode("ascii")
    if _crypt(base64.b64decode(result.split(":",1)[1]),True).decode()!=value:raise RuntimeError("DPAPI roundtrip failed")
    tmp=p.with_suffix(".tmp");tmp.write_text(result,encoding="ascii");os.replace(tmp,p)
def load(path):
    t=Path(path).read_text(encoding="ascii").strip()
    if not t.startswith("PILATUS_DPAPI_BASE64:"):raise RuntimeError("Credential storage invalid; no plaintext recovery")
    return _crypt(base64.b64decode(t.split(":",1)[1]),True).decode("utf-8")


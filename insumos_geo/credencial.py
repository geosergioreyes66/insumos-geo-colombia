"""Guarda la cuenta de NASA Earthdata en el Administrador de credenciales de Windows (26 dic 2026, pedido de Sergio).

El almacén de QGIS pide la «contraseña maestra», que mucha gente no recuerda haber puesto. El de Windows cifra con la
sesión del usuario y no pregunta nada. El usuario la puede ver o borrar en Panel de control > Administrador de
credenciales > Credenciales de Windows. En Mac y Linux 'DISPONIBLE' es False y se usa el almacén de QGIS."""
import ctypes
import os
from ctypes import wintypes

DISPONIBLE = os.name == "nt"
NOMBRE = "Insumos geo Colombia: NASA Earthdata"
_GENERICA, _EN_ESTE_EQUIPO = 1, 2          # CRED_TYPE_GENERIC, CRED_PERSIST_LOCAL_MACHINE


class _Credencial(ctypes.Structure):       # CREDENTIALW de wincred.h
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


def _api():
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    a.CredWriteW.argtypes = [ctypes.POINTER(_Credencial), wintypes.DWORD]
    a.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            ctypes.POINTER(ctypes.POINTER(_Credencial))]
    a.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    a.CredFree.argtypes = [ctypes.c_void_p]
    a.CredFree.restype = None
    for f in (a.CredWriteW, a.CredReadW, a.CredDeleteW):
        f.restype = wintypes.BOOL
    return a


def guardar(usuario, clave):
    """True si Windows la guardó."""
    datos = clave.encode("utf-16-le")
    bufer = (ctypes.c_ubyte * max(1, len(datos))).from_buffer_copy(datos or b"\0")
    c = _Credencial(Type=_GENERICA, TargetName=NOMBRE, UserName=usuario, Persist=_EN_ESTE_EQUIPO,
                    CredentialBlobSize=len(datos), CredentialBlob=bufer)
    return bool(_api().CredWriteW(ctypes.byref(c), 0))


def leer():
    """(usuario, clave) o None."""
    a, p = _api(), ctypes.POINTER(_Credencial)()
    if not a.CredReadW(NOMBRE, _GENERICA, 0, ctypes.byref(p)):
        return None
    try:
        c = p.contents
        clave = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-16-le")
        return (c.UserName, clave) if c.UserName and clave else None
    finally:
        a.CredFree(p)


def borrar():
    _api().CredDeleteW(NOMBRE, _GENERICA, 0)

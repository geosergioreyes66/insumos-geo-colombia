"""Lector del formato Global Mapper Grid (.gmg) en Python puro + numpy.

Se escribió analizando archivos y comparando contra exportaciones de Global Mapper
(teselas SRTM 90 m y ASTER GDEM v3 de Blue Marble, y grillas sintéticas): todos los
píxeles y huecos coinciden. No usa código de Global Mapper.

Estructura (little endian):
  - Cabecera: offset del texto de proyección (int32), marca 0x0BADBAD0, x/y del
    primer punto (double, esquina noroeste en registro por puntos), paso x/y (double),
    ancho y alto (int32), 3 bytes (el tercero: unidades 0 = m, 1 = dm), mín y máx
    (int32) y 8 int32 con offsets: proyección, largo, estructura de bloques, -, -,
    tabla de tamaños, bytes por entrada de la tabla y comienzo de los datos.
  - Estructura de bloques: 1 byte + int32 + número de bloques en x e y (int32).
  - Tabla: tamaño de cada bloque (uint16), fila por fila desde el noroeste.
  - Cada bloque de 32 x 32: 1 byte de tipo (bits 0-4 método, bits 5-6 escala 2^n)
    y su contenido; casi todos empiezan con un int32 base.
"""
import struct

import numpy as np

MARCA = b"\xd0\xba\xad\x0b"


class GmgError(Exception):
    pass


class _Bits:
    """Lector de bits, del menos significativo al más significativo de cada byte."""
    __slots__ = ("d", "p")

    def __init__(self, data):
        self.d = data
        self.p = 0

    def leer(self, n):
        v = 0
        d, p = self.d, self.p
        for k in range(n):
            v |= ((d[p >> 3] >> (p & 7)) & 1) << k
            p += 1
        self.p = p
        return v


_SERP = {}


def _serpentina(n):
    if n not in _SERP:
        idx = np.arange(n * n).reshape(n, n)
        idx[1::2] = idx[1::2, ::-1]
        _SERP[n] = idx.flatten()
    return _SERP[n]


def _bloque(tipo, pay, n):
    """Decodifica un bloque. Devuelve (valores int64 en orden fila-mayor, máscara de válidos)."""
    met = tipo & 0x1F
    total = n * n
    vals = np.zeros(total, dtype=np.int64)
    ok = np.ones(total, dtype=bool)
    if met == 1:                                       # vacío: todo sin dato
        ok[:] = False
        return vals, ok
    base = struct.unpack_from("<i", pay, 0)[0]
    d = pay[4:]
    if met == 0:                                       # constante
        vals[:] = base
    elif met == 3:                                     # 4 bits por píxel, nibble alto primero; sin huecos
        a = np.frombuffer(d, dtype=np.uint8, count=total // 2)   # (0xF es un valor válido: base + 15,
        vals[0::2] = a >> 4                                      #  verificado contra Global Mapper)
        vals[1::2] = a & 0x0F
        vals += base
    elif met == 4:                                     # 8 bits por píxel; 0xFF = hueco
        crudo = np.frombuffer(d, dtype=np.uint8, count=total).astype(np.int64)
        ok = crudo != 0xFF
        vals = crudo + base
    elif met == 5:                                     # 16 bits por píxel; 0xFFFF = hueco
        crudo = np.frombuffer(d, dtype="<u2", count=total).astype(np.int64)
        ok = crudo != 0xFFFF
        vals = crudo + base
    elif met == 8:                                     # PackBits: n >= 0 literales de 8 bits, n < 0 huecos
        k = q = 0
        while k < total:
            c = struct.unpack_from("b", d, q)[0]
            q += 1
            if c >= 0:
                m = c if c else 128
                vals[k:k + m] = np.frombuffer(d, dtype=np.uint8, count=m, offset=q).astype(np.int64) + base
                q += m
            else:
                m = -c
                ok[k:k + m] = False
            k += m
    elif met == 9:                                     # PackBits de 16 bits: n > 0 literales uint16, n <= 0 huecos
        k = q = 0                                      # (verificado contra Global Mapper, SRTM 30 m z11)
        while k < total:
            c = struct.unpack_from("b", d, q)[0]
            q += 1
            if c > 0:
                vals[k:k + c] = np.frombuffer(d, dtype="<u2", count=c, offset=q).astype(np.int64) + base
                q += 2 * c
                k += c
            else:
                m = -c if c else 128
                ok[k:k + m] = False
                k += m
    elif met == 10:                                    # rachas: n > 0 valor base, n < 0 huecos
        k = q = 0
        while k < total:
            c = struct.unpack_from("b", d, q)[0]
            q += 1
            if c > 0:
                vals[k:k + c] = base
                k += c
            else:
                m = -c if c else 128
                ok[k:k + m] = False
                k += m
    elif met == 11:                                    # (cantidad, valor de 8 bits); 0xFF = hueco
        k = q = 0
        while k < total:
            c, v = d[q], d[q + 1]
            q += 2
            if v == 0xFF:
                ok[k:k + c] = False
            else:
                vals[k:k + c] = base + v
            k += c
    elif met == 12:                                    # (cantidad, valor de 16 bits); 0xFFFF = hueco
        k = q = 0
        while k < total:
            c = d[q]
            v = struct.unpack_from("<H", d, q + 1)[0]
            q += 3
            if v == 0xFFFF:
                ok[k:k + c] = False
            else:
                vals[k:k + c] = base + v
            k += c
    elif met == 14:                                    # diferencias en serpentina: signo + magnitud con escape
        bs = _Bits(d)
        w = 4 + bs.leer(4)
        tope = (1 << w) - 1
        res = np.zeros(total, dtype=np.int64)
        for k in range(1, total):
            s = bs.leer(1)
            m = 0
            while True:
                c = bs.leer(w)
                m += c
                if c != tope:
                    break
            res[k] = -m if s else m
        vals[_serpentina(n)] = base + np.cumsum(res)
    else:
        raise GmgError(f"método de bloque no soportado: {met} (tipo {tipo:#04x})")
    return vals, ok


def leer_cabecera(b):
    if b[4:8] != MARCA:
        raise GmgError("no es un archivo Global Mapper Grid (falta la marca 0x0BADBAD0)")
    x0, y0, dx, dy = struct.unpack_from("<4d", b, 8)
    ancho, alto = struct.unpack_from("<2i", b, 40)
    unidades = b[50]
    vmin, vmax = struct.unpack_from("<2i", b, 51)
    off_proj, len_proj, off_bloques, _, _, off_tabla, bytes_entrada, off_datos = struct.unpack_from("<8i", b, 59)
    proj = b[off_proj:off_proj + len_proj].split(b"\x00")[0].decode("latin1")
    nbx, nby = struct.unpack_from("<2i", b, off_bloques + 5)
    return dict(x0=x0, y0=y0, dx=dx, dy=dy, ancho=ancho, alto=alto, unidades=unidades,
                vmin=vmin, vmax=vmax, proj=proj, nbx=nbx, nby=nby, off_tabla=off_tabla,
                bytes_entrada=bytes_entrada, off_datos=off_datos)


def leer(datos):
    """Lee un .gmg (bytes o ruta). Devuelve (matriz float32 en metros, NaN = sin dato; cabecera)."""
    if isinstance(datos, str):
        with open(datos, "rb") as fh:
            datos = fh.read()
    b = bytes(datos)
    c = leer_cabecera(b)
    nb = c["nbx"] * c["nby"]
    n = -(-c["ancho"] // c["nbx"])                     # lado del bloque (32)
    fmt = {2: "H", 4: "I"}.get(c["bytes_entrada"])
    if fmt is None:
        raise GmgError(f"tabla de bloques con {c['bytes_entrada']} bytes por entrada")
    tam = struct.unpack_from("<" + fmt * nb, b, c["off_tabla"])
    salida = np.full((c["nby"] * n, c["nbx"] * n), np.nan, dtype=np.float32)
    factor = 0.1 if c["unidades"] == 1 else 1.0
    o = c["off_datos"]
    for i in range(nb):
        tipo = b[o]
        pay = b[o + 1:o + 1 + tam[i]]
        o += 1 + tam[i]
        if tipo & 0x1F == 1:
            continue
        vals, ok = _bloque(tipo, pay, n)
        blk = (vals * (1 << ((tipo >> 5) & 3))).astype(np.float32) * np.float32(factor)
        blk[~ok] = np.nan
        r, col = divmod(i, c["nbx"])
        salida[r * n:(r + 1) * n, col * n:(col + 1) * n] = blk.reshape(n, n)
    return salida[:c["alto"], :c["ancho"]], c

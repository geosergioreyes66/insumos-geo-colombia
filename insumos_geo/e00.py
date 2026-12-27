"""Coberturas ArcInfo «.e00» comprimidas.

ArcInfo podía exportar el E00 comprimido, y el SGC dejó así el de algunas planchas (la 205). GDAL no lo lee: lanza
«This looks like a compressed E00 file and cannot be processed directly». La primera línea dice «EXP  1» (la de uno
normal, «EXP  0») y todo lo demás es un chorro de texto partido en líneas de 80, con estos códigos:
  «~}»        fin de línea
  «~ » + c    tantos espacios como c − 32
  «~~» «~-»   los signos «~» y «-»
  «~» + c     número: c dice dónde va el punto, si hay exponente y si sobra el último dígito; siguen los dígitos,
              dos por carácter (c − 33; si da 92, se le suma el carácter siguiente), hasta un espacio o «~» (el «-» ahí es el dígito 12). Ese «~» solo
              cierra el número: si no le sigue «}» ni un espacio, lo que viene después es texto corriente
              («~!5*-&~</CreaDate>» es «20091205</CreaDate>»)."""


def comprimido(datos):
    """¿El E00 (bytes) viene comprimido?"""
    return datos[:16].split()[:2] == [b"EXP", b"1"]


def _numero(codigo, digitos):
    """El número que arma «~codigo» con sus dígitos ya expandidos."""
    n = codigo - 33
    impar, n = n >= 45, n % 45
    exponente, punto = ("", "E+", "E-")[n // 15], n % 15
    if impar:
        digitos = digitos[:-1]
    cola = ""
    if exponente:
        digitos, cola = digitos[:-2], exponente + digitos[-2:]
    if punto:
        digitos = digitos[:punto] + "." + digitos[punto:]
    return digitos + cola


def descomprimir(datos):
    """Los bytes del E00 sin comprimir, que GDAL ya puede leer. ValueError si el texto no es válido."""
    lineas = datos.replace(b"\r\n", b"\n").split(b"\n")
    s = b"".join(lineas[1:])
    cabeza = lineas[0].decode("latin-1").rstrip()
    sale, linea, i, n = ["EXP  0" + cabeza[6:]], [], 0, len(s)
    while i < n:
        c = s[i]
        i += 1
        if c != 126:                       # texto corriente
            linea.append(chr(c))
            continue
        if i >= n:
            raise ValueError("el E00 comprimido está cortado")
        c = s[i]
        i += 1
        if c == 125:                       # ~}
            sale.append("".join(linea))
            linea = []
        elif c == 32:                      # ~ + espacios
            linea.append(" " * (s[i] - 32))
            i += 1
        elif c in (126, 45):               # ~~ y ~-
            linea.append(chr(c))
        elif 33 <= c <= 122:
            digitos = []
            while i < n and s[i] not in (32, 126):
                d = s[i] - 33
                i += 1
                if d == 92 and i < n:
                    d += s[i] - 33
                    i += 1
                if not 0 <= d <= 99:
                    raise ValueError("número ilegible en el E00 comprimido")
                digitos.append(f"{d:02d}")
            linea.append(_numero(c, "".join(digitos)))
            if s[i:i + 1] == b"~" and s[i + 1:i + 2] not in (b"}", b" "):
                i += 1
        else:
            raise ValueError("código desconocido en el E00 comprimido")
    if linea:
        sale.append("".join(linea))
    return ("\r\n".join(sale) + "\r\n").encode("latin-1")


VACIO = -9          # lo que pone marcar_vacios en una casilla en blanco; ningún rumbo ni buzamiento es negativo


def _ancho(tipo, bytes_):
    """Letras que ocupa un campo en las filas del E00, según su tipo de INFO."""
    return {10: 8, 40: 14, 50: 11 if bytes_ == 4 else 6, 60: 14 if bytes_ == 4 else 24}.get(tipo, bytes_)


def marcar_vacios(datos, campos):
    """El E00 (bytes, sin comprimir) con -9 en las casillas en blanco de esos campos de la tabla de puntos (.PAT).
    GDAL lee como 0 una casilla vacía, y un buzamiento que el SGC no escribió salía como capa horizontal.
    Si la tabla no tiene la forma esperada, devuelve los datos como estaban."""
    lineas = datos.decode("latin-1").replace("\r\n", "\n").split("\n")
    try:
        k = next(i for i, linea in enumerate(lineas) if linea[:32].rstrip().upper().endswith(".PAT"))
        n_campos, filas = int(lineas[k][34:38]), int(lineas[k][46:56])
        donde, x = [], 0
        for linea in lineas[k + 1:k + 1 + n_campos]:
            nombre, bytes_, tipo = linea[:16].strip().upper(), int(linea[16:19]), int(linea[34:37])
            ancho = _ancho(tipo, bytes_)
            if nombre in campos and tipo in (20, 30, 40) and ancho >= 2:
                donde.append((x, ancho))
            x += ancho
        por_fila, ini = -(-x // 80), k + 1 + n_campos
        sigue = lineas[ini + filas * por_fila]
        if sigue.strip() != "EOI" and sigue[32:34] not in ("XX", "  "):
            return datos
        for f in range(ini, ini + filas * por_fila, por_fila):
            fila = "".join(linea.ljust(80) for linea in lineas[f:f + por_fila])
            nueva = fila
            for x, ancho in donde:
                if not nueva[x:x + ancho].strip():
                    nueva = nueva[:x] + str(VACIO).rjust(ancho) + nueva[x + ancho:]
            if nueva != fila:
                lineas[f:f + por_fila] = [nueva[i:i + 80].rstrip() for i in range(0, 80 * por_fila, 80)]
    except (StopIteration, ValueError, IndexError):
        return datos
    return "\r\n".join(lineas).encode("latin-1")

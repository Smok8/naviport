"""smokcore.py - Núcleo común de las apps Python de Smok para PortMaster.

Utilidades sin dependencias (solo stdlib) compartidas por RadioPort,
NaviPort, ComicPort y TubePort (idéntico en las cuatro):

- atomic_write_json: escritura JSON atómica (temporal + fsync + rename),
  con copia .bak opcional del contenido anterior y permisos opcionales.
  Un corte de luz a mitad de escritura no corrompe el fichero destino:
  o queda el viejo entero o el nuevo entero.
- read_json: lectura tolerante; si el fichero principal está corrupto
  intenta la copia ``<ruta>.bak`` antes de devolver el valor por defecto.
- truncar: recorte de texto para la UI con elipsis.
- leer_bateria: porcentaje de batería desde sysfs (rutas H700 y comunes).
- limited_read: lectura de una respuesta HTTP con tope de bytes, para que
  una carátula o respuesta desbocada no llene la RAM de la consola.

Sin pygame a propósito: se puede probar con unittest en cualquier máquina.
"""

import copy
import json
import os
import shutil
import tempfile

RUTAS_BATERIA = (
    "/sys/class/power_supply/axp2202-battery/capacity",
    "/sys/class/power_supply/BAT0/capacity",
    "/sys/class/power_supply/battery/capacity",
    "/sys/class/power_supply/axp20x-battery/capacity",
    "/sys/class/power_supply/rk818-battery/capacity",
)


def _fsync_dir(directorio):
    """fsync del directorio para que el rename sobreviva a un corte.

    Best-effort: en algunos sistemas de ficheros (FAT/exFAT de la SD)
    puede fallar, y eso no debe tumbar la escritura.
    """
    try:
        fd = os.open(directorio or ".", os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def atomic_write_json(path, data, *, backup=False, mode=None):
    """Escribe ``data`` como JSON en ``path`` de forma atómica.

    - Escribe a un temporal en el mismo directorio, hace fsync y renombra
      con os.replace (atómico en el mismo sistema de ficheros).
    - Si ``backup`` y ya existía ``path``, guarda antes una copia en
      ``path + ".bak"`` (también vía temporal + rename).
    - Si ``mode`` no es None (p. ej. 0o600), aplica esos permisos al
      fichero final (y al temporal antes del rename, para que nunca
      exista ni un instante con permisos más abiertos).
    Devuelve True si escribió; propaga OSError si no pudo, dejando el
    fichero anterior intacto.
    """
    path = os.fspath(path)
    directorio = os.path.dirname(os.path.abspath(path))
    os.makedirs(directorio, exist_ok=True)

    if backup and os.path.exists(path):
        bak = path + ".bak"
        fd, tmp_bak = tempfile.mkstemp(dir=directorio, prefix=".bak-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as dst, open(path, "rb") as src:
                shutil.copyfileobj(src, dst)
                dst.flush()
                os.fsync(dst.fileno())
            if mode is not None:
                os.chmod(tmp_bak, mode)
            os.replace(tmp_bak, bak)
        except BaseException:
            try:
                os.unlink(tmp_bak)
            except OSError:
                pass
            raise

    fd, tmp = tempfile.mkstemp(dir=directorio, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    if mode is not None:
        try:
            os.chmod(path, mode)
        except OSError:
            pass
    _fsync_dir(directorio)
    return True


def read_json(path, default=None):
    """Lee JSON de ``path``; ante ausencia/corrupción prueba ``path.bak``.

    Devuelve ``default`` si ni el principal ni la copia son legibles.
    No crea ni modifica ningún fichero.
    """
    for candidato in (os.fspath(path), os.fspath(path) + ".bak"):
        try:
            with open(candidato, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return copy.deepcopy(default)


def truncar(texto, n):
    """Recorta ``texto`` a ``n`` caracteres con elipsis si sobra.

    Con n <= 3 devuelve simplemente los primeros n caracteres.
    """
    texto = "" if texto is None else str(texto)
    if n <= 0:
        return ""
    if len(texto) <= n:
        return texto
    if n <= 3:
        return texto[:n]
    return texto[: n - 3] + "..."


def leer_bateria(rutas=None):
    """Devuelve el porcentaje de batería como '87%' o '??' si no se sabe."""
    for ruta in (RUTAS_BATERIA if rutas is None else rutas):
        try:
            with open(ruta) as f:
                valor = f.read().strip()
            nivel = int(valor)
            if 0 <= nivel <= 100:
                return f"{nivel}%"
        except (OSError, ValueError):
            continue
    return "??"


def limited_read(resp, max_bytes, chunk_size=65536):
    """Lee el cuerpo de ``resp`` con un tope duro de ``max_bytes``.

    Devuelve los bytes leídos, o None si el cuerpo supera el tope (en
    cuyo caso deja de leer en cuanto lo detecta, sin cargar el resto en
    RAM). Si la respuesta declara un Content-Length mayor que el tope,
    devuelve None sin leer nada.
    """
    if max_bytes is None or max_bytes < 0:
        raise ValueError("max_bytes debe ser >= 0")
    headers = getattr(resp, "headers", None)
    if headers is not None:
        try:
            declarado = headers.get("Content-Length")
            if declarado is not None and int(declarado) > max_bytes:
                return None
        except (TypeError, ValueError, AttributeError):
            pass
    trozos = []
    total = 0
    while True:
        trozo = resp.read(chunk_size)
        if not trozo:
            break
        total += len(trozo)
        if total > max_bytes:
            return None
        trozos.append(trozo)
    return b"".join(trozos)

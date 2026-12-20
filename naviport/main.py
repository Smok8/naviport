"""
NaviPort v0.5.0 - Cliente Navidrome/Subsonic para PortMaster
Copia mejorada (sin publicar): título de ventana corregido a v0.5.0,
config.json con permisos 600 y plantilla sin credenciales, aviso si
server_url es http (sin bloquear LAN), carátulas con tope de descarga
de 1 MB y utilidades comunes en smokcore.py. API Subsonic intacta.
Mejoras sobre v0.3.1-fix:
  - Búsqueda de canciones/artistas/álbumes (tecla TAB / botón SELECT de PortMaster)
  - Favoritos via API star/unstar (tecla F1)
  - Indicador visual de scroll (scrollbar lateral) en listas largas
  - Race-condition fix en carga asíncrona (generation_id)
  - Config ausente → pantalla de error amigable, no crash
  - Throttle de llamadas IPC a mpv (tiempo_actual se cachea 500 ms)
  - Caché de carátulas solo en RAM (sin escritura en SD)
  - Inputs 100% via SDL key events (compatible con el mapeo de PortMaster)
"""

import sys
import os
import json
import hashlib
import random
import string
import urllib.request
import urllib.parse
import traceback
import subprocess
import signal
import io
import pygame
import threading
import socket
import time
from datetime import datetime

from smokcore import atomic_write_json, read_json, truncar, leer_bateria, limited_read

# ---------------------------------------------------------------------------
# Entorno SDL / PortMaster
# ---------------------------------------------------------------------------
os.environ["SDL_VIDEO_ALLOW_SCREENSAVER"]          = "0"
os.environ["SDL_VIDEO_MINIMIZE_ON_FOCUS_LOSS"]     = "0"   # Evita congelación por Hotkeys
os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "0"   # Apagado para evitar conflictos con PortMaster

sys.stdout.reconfigure(line_buffering=True)
sys.stderr.reconfigure(line_buffering=True)

# ---------------------------------------------------------------------------
# Constantes de estado
# ---------------------------------------------------------------------------
STATE_MENU_PRINCIPAL = "MENU"
STATE_LOADING        = "LOADING"
STATE_ALBUMS         = "ALBUMS"
STATE_ARTISTS        = "ARTISTS"
STATE_PLAYLISTS      = "PLAYLISTS"
STATE_TRACKS         = "TRACKS"
STATE_SEARCH         = "SEARCH"
STATE_SEARCH_RESULTS = "SEARCH_RESULTS"
STATE_ERROR_CONFIG   = "ERROR_CONFIG"

MENU_ITEMS = [
    {"title": "Álbumes (Aleatorios)", "action": "album_random"},
    {"title": "Álbumes (Recientes)",  "action": "album_recent"},
    {"title": "Álbumes (Alfabético)", "action": "album_alpha"},
    {"title": "Artistas",             "action": "artists"},
    {"title": "Playlists",            "action": "playlists"},
    {"title": "Buscar...",            "action": "search"},
]

# ---------------------------------------------------------------------------
# Rutas y caché (solo RAM, sin escritura en SD)
# ---------------------------------------------------------------------------
BASE_DIR    = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
VERSION     = "0.5.0"
# Tope de descarga de carátulas: una imagen desbocada no debe llenar la RAM.
MAX_COVER_BYTES = 1 * 1024 * 1024
MPV_SOCKET  = "/tmp/naviport_mpv_socket"

cover_cache: dict = {}   # RAM: {album_id: pygame.Surface}
MAX_CACHE_SIZE    = 20
cover_queue: list = []   # Cola de bytes descargados listos para convertir

# ---------------------------------------------------------------------------
# Estado global de audio
# ---------------------------------------------------------------------------
audio_process    = None
is_audio_paused  = False

# ---------------------------------------------------------------------------
# Estado asíncrono con generation_id para evitar race-conditions
# ---------------------------------------------------------------------------
async_state = {
    "status":      "idle",    # idle | loading | done | error
    "data":        [],
    "error":       None,
    "target_state": None,
    "generation":  0,         # ← se incrementa en cada nueva carga
}
_current_generation = 0      # generación que el hilo principal acepta

# ---------------------------------------------------------------------------
# Telemetría
# ---------------------------------------------------------------------------
nivel_bateria = "??"

def leer_bateria_sistema() -> str:
    # smokcore lee las mismas rutas sysfs (H700 y comunes) sin subprocess.
    return leer_bateria()

def worker_actualizar_telemetria():
    global nivel_bateria
    while True:
        nivel_bateria = leer_bateria_sistema()
        time.sleep(30)

# ---------------------------------------------------------------------------
# IPC con mpv
# ---------------------------------------------------------------------------
_ipc_cache_tiempo   = 0.0
_ipc_cache_ts       = 0.0
_IPC_THROTTLE_SECS  = 0.5   # consulta mpv como máximo cada 500 ms

def enviar_comando_mpv(comando):
    if not os.path.exists(MPV_SOCKET):
        return None
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.15)
        s.connect(MPV_SOCKET)
        s.sendall((json.dumps({"command": comando}) + "\n").encode())
        data = s.recv(1024)
        s.close()
        if data:
            return json.loads(data.decode())
    except Exception:
        pass
    return None

def obtener_tiempo_mpv() -> float:
    global _ipc_cache_tiempo, _ipc_cache_ts
    ahora = time.monotonic()
    if ahora - _ipc_cache_ts < _IPC_THROTTLE_SECS:
        return _ipc_cache_tiempo
    res = enviar_comando_mpv(["get_property", "time-pos"])
    if res and "data" in res and res["data"] is not None:
        _ipc_cache_tiempo = float(res["data"])
    _ipc_cache_ts = ahora
    return _ipc_cache_tiempo

def alternar_pausa_sistema() -> bool:
    global is_audio_paused
    res = enviar_comando_mpv(["get_property", "pause"])
    if res and "data" in res:
        nuevo = not res["data"]
        enviar_comando_mpv(["set_property", "pause", nuevo])
        is_audio_paused = nuevo
        return True
    return False

def detener_audio_sistema():
    global audio_process, is_audio_paused
    enviar_comando_mpv(["quit"])
    if audio_process:
        try:
            audio_process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            audio_process.kill()
        except Exception:
            pass
    audio_process     = None
    is_audio_paused   = False
    try:
        if os.path.exists(MPV_SOCKET):
            os.remove(MPV_SOCKET)
    except Exception:
        pass

def reproducir_stream_sistema(url: str) -> bool:
    global audio_process, is_audio_paused
    if not url:
        return False
    detener_audio_sistema()
    cmd = [
        "mpv", "--vid=no", "--vo=null", "--cache=yes",
        "--demuxer-max-bytes=8MiB", "--cache-secs=15", "--quiet",
        f"--input-ipc-server={MPV_SOCKET}", url,
    ]
    try:
        audio_process   = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        is_audio_paused = False
        return True
    except Exception:
        return False

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------
# Plantilla sin credenciales: se crea config.json con esto (permisos 600)
# si no existe, para que el usuario solo tenga que editar los valores.
CONFIG_PLANTILLA = {
    "server_url": "http://192.168.1.X:4533",
    "username": "tu_usuario",
    "password": "tu_contraseña",
}
_PLACEHOLDERS = {"", "tu_usuario", "tu_contraseña", "xxxx",
                 "http://192.168.1.X:4533", "http://xx.xxx.xxx.x"}

# Aviso http: se muestra en pantalla y en el log, sin bloquear (en LAN
# puede ser la única opción). Se avisa una vez por URL en el log.
aviso_http = False
_http_avisado_para = None

def _asegurar_permisos_config():
    """config.json lleva la contraseña: permisos 600 siempre que se pueda."""
    try:
        if os.path.exists(CONFIG_PATH):
            modo = os.stat(CONFIG_PATH).st_mode & 0o777
            if modo != 0o600:
                os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass  # FAT/exFAT en la SD puede no soportar permisos; no bloquear.

def cargar_config() -> dict | None:
    global aviso_http, _http_avisado_para
    if not os.path.exists(CONFIG_PATH):
        try:
            atomic_write_json(CONFIG_PATH, CONFIG_PLANTILLA, mode=0o600)
            print("[NaviPort] Creada plantilla config.json (permisos 600); "
                  "edítala con tu servidor, usuario y contraseña.", flush=True)
        except Exception as e:
            print(f"[NaviPort] No se pudo crear config.json: {e}", flush=True)
        return None
    _asegurar_permisos_config()
    cfg = read_json(CONFIG_PATH, default=None)
    if not isinstance(cfg, dict):
        return None
    if not all(k in cfg for k in ("server_url", "username", "password")):
        return None
    if any(str(cfg[k]).strip() in _PLACEHOLDERS for k in cfg):
        return None  # plantilla sin rellenar: pantalla de ayuda, no conectar
    url = str(cfg["server_url"]).strip()
    aviso_http = url.lower().startswith("http://")
    if aviso_http and _http_avisado_para != url:
        _http_avisado_para = url
        print("[NaviPort] AVISO: server_url usa http sin cifrar; el token de "
              "acceso viaja en claro. En tu red local puede valer, pero para "
              "acceso desde fuera usa https.", flush=True)
    return cfg

# ---------------------------------------------------------------------------
# API Subsonic/Navidrome
# ---------------------------------------------------------------------------
def generar_url_api(endpoint: str, params: dict = {}) -> str | None:
    cfg = cargar_config()
    if not cfg:
        return None
    base  = cfg["server_url"].rstrip("/")
    salt  = "".join(random.choices(string.ascii_letters + string.digits, k=8))
    token = hashlib.md5((cfg["password"] + salt).encode()).hexdigest()
    base_params = {
        "u": cfg["username"], "t": token, "s": salt,
        "v": "1.16.1", "c": "NaviPort", "f": "json",
    }
    base_params.update(params)
    return f"{base}/rest/{endpoint}?{urllib.parse.urlencode(base_params)}"

def _request(url: str, timeout: int = 8) -> dict | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"NaviPort/{VERSION}"})
        with urllib.request.urlopen(req, timeout=timeout) as res:
            cuerpo = limited_read(res, 8 * 1024 * 1024)
            if cuerpo is None:
                print("[NaviPort] Respuesta del servidor demasiado grande; descartada.", flush=True)
                return None
            return json.loads(cuerpo.decode())
    except Exception:
        return None

def fetch_albumes(tipo_filtro: str) -> list:
    size = 500 if tipo_filtro == "alphabeticalByName" else 50
    url  = generar_url_api("getAlbumList2.view", {"type": tipo_filtro, "size": size})
    if not url:
        return []
    data = _request(url)
    if not data:
        return []
    albums = data.get("subsonic-response", {}).get("albumList2", {}).get("album", [])
    if isinstance(albums, dict):
        albums = [albums]
    return [
        {"id": a.get("id",""), "title": a.get("title", a.get("name","Sin título")),
         "artist": a.get("artist","Desconocido"), "duration": a.get("duration",0)}
        for a in albums
    ]

def fetch_artistas() -> list:
    url  = generar_url_api("getArtists.view")
    if not url:
        return []
    data = _request(url)
    if not data:
        return []
    indices = data.get("subsonic-response", {}).get("artists", {}).get("index", [])
    lista   = []
    for i in indices:
        arts = i.get("artist", [])
        if isinstance(arts, dict):
            arts = [arts]
        for a in arts:
            lista.append({"id": a.get("id",""), "title": a.get("name","Desconocido")})
    return lista

def fetch_playlists() -> list:
    url  = generar_url_api("getPlaylists.view")
    if not url:
        return []
    data = _request(url)
    if not data:
        return []
    pls = data.get("subsonic-response", {}).get("playlists", {}).get("playlist", [])
    if isinstance(pls, dict):
        pls = [pls]
    return [
        {"id": p.get("id",""), "title": p.get("name","Sin título"), "count": p.get("songCount",0)}
        for p in pls
    ]

def fetch_canciones(tipo: str, id_item: str) -> list:
    endpoint = "getAlbum.view" if tipo == "album" else "getPlaylist.view"
    url      = generar_url_api(endpoint, {"id": id_item})
    if not url:
        return []
    data = _request(url)
    if not data:
        return []
    nodo  = data.get("subsonic-response", {}).get(tipo, {})
    songs = nodo.get("song", []) if tipo == "album" else nodo.get("entry", [])
    if isinstance(songs, dict):
        songs = [songs]
    return [
        {"id": s.get("id",""), "title": s.get("title","Sin título"),
         "duration": int(s.get("duration",0)), "starred": bool(s.get("starred"))}
        for s in songs
    ]

def fetch_albumes_artista(artist_id: str) -> list:
    url  = generar_url_api("getArtist.view", {"id": artist_id})
    if not url:
        return []
    data = _request(url)
    if not data:
        return []
    albums = data.get("subsonic-response", {}).get("artist", {}).get("album", [])
    if isinstance(albums, dict):
        albums = [albums]
    return [
        {"id": a.get("id",""), "title": a.get("title", a.get("name","Sin título")),
         "artist": a.get("artist","Desconocido")}
        for a in albums
    ]

def fetch_busqueda(query: str) -> list:
    """Busca canciones, álbumes y artistas y los agrupa en una lista plana."""
    url  = generar_url_api("search3.view", {"query": query, "songCount": 20,
                                            "albumCount": 10, "artistCount": 10})
    if not url:
        return []
    data = _request(url, timeout=10)
    if not data:
        return []
    res    = data.get("subsonic-response", {}).get("searchResult3", {})
    lista  = []
    for s in res.get("song", []):
        lista.append({"id": s.get("id",""), "title": f"♪ {s.get('title','?')}",
                      "duration": int(s.get("duration",0)), "_tipo": "song"})
    for a in res.get("album", []):
        lista.append({"id": a.get("id",""), "title": f"💿 {a.get('title', a.get('name','?'))}",
                      "artist": a.get("artist",""), "_tipo": "album"})
    for a in res.get("artist", []):
        lista.append({"id": a.get("id",""), "title": f"👤 {a.get('name','?')}", "_tipo": "artist"})
    return lista

# ---------------------------------------------------------------------------
# Favoritos
# ---------------------------------------------------------------------------
def toggle_favorito(song_id: str, es_favorito: bool) -> bool:
    endpoint = "unstar.view" if es_favorito else "star.view"
    url = generar_url_api(endpoint, {"id": song_id})
    if not url:
        return False
    data = _request(url, timeout=5)
    return data is not None

# ---------------------------------------------------------------------------
# Workers asíncronos
# ---------------------------------------------------------------------------
def worker_carga_datos(funcion_fetch, args, target_state, gen_id):
    global async_state
    try:
        resultado = funcion_fetch(*args)
        if async_state["generation"] == gen_id:   # descartamos cargas obsoletas
            async_state["data"]         = resultado
            async_state["target_state"] = target_state
            async_state["status"]       = "done"
    except Exception as e:
        if async_state["generation"] == gen_id:
            async_state["error"]  = str(e)
            async_state["status"] = "error"

def iniciar_carga_background(funcion_fetch, args, target_state):
    global _current_generation
    _current_generation           += 1
    async_state["status"]          = "loading"
    async_state["generation"]      = _current_generation
    async_state["data"]            = []
    async_state["error"]           = None
    t = threading.Thread(
        target=worker_carga_datos,
        args=(funcion_fetch, args, target_state, _current_generation),
        daemon=True,
    )
    t.start()

# ---------------------------------------------------------------------------
# Caché de carátulas (solo RAM)
# ---------------------------------------------------------------------------
def worker_descarga_caratula(album_id: str):
    url = generar_url_api("getCoverArt.view", {"id": album_id, "size": 300})
    if not url:
        return
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"NaviPort/{VERSION}"})
        with urllib.request.urlopen(req, timeout=5) as res:
            datos = limited_read(res, MAX_COVER_BYTES)
            if datos is None:
                print(f"[NaviPort] Carátula {album_id} supera 1 MB; descartada.", flush=True)
                return
            cover_queue.append((album_id, datos))
    except Exception:
        pass

def solicitar_caratula(album_id: str):
    if album_id in cover_cache:
        return
    threading.Thread(target=worker_descarga_caratula, args=(album_id,), daemon=True).start()

# ---------------------------------------------------------------------------
# Utilidades UI
# ---------------------------------------------------------------------------
def truncar_texto(texto: str, n: int = 32) -> str:
    return truncar(texto, n)

def animar_texto_largo(texto: str, ticks: int, n: int = 30) -> str:
    if len(texto) <= n:
        return texto
    t2        = texto + "        "
    offset    = (ticks // 10) % len(t2)
    rotado    = t2[offset:] + t2[:offset]
    return rotado[:n]

def formatear_tiempo(segundos: float) -> str:
    s = int(segundos)
    return f"{s // 60:02d}:{s % 60:02d}"

def dibujar_scrollbar(screen, x, y, w, h, total, visible, offset, color):
    if total <= visible:
        return
    pygame.draw.rect(screen, (40, 40, 46), (x, y, w, h))
    ratio    = visible / total
    bar_h    = max(int(h * ratio), 12)
    bar_y    = y + int((h - bar_h) * (offset / max(total - visible, 1)))
    pygame.draw.rect(screen, color, (x, bar_y, w, bar_h), border_radius=3)

# ---------------------------------------------------------------------------
# Render: teclado virtual de búsqueda
# ---------------------------------------------------------------------------
KEYBOARD_CHARS = [
    list("QWERTYUIOP"),
    list("ASDFGHJKL"),
    list("ZXCVBNM"),
    [".", ",", "-", "_", "?", "!"], 
    ["<DEL>", "SPACE", "OK"],
]

def render_teclado_virtual(screen, font_small, query: str, kb_row: int, kb_col: int,
                            WIDTH, HEIGHT, BG_COLOR, SELECT_COLOR, TEXT_COLOR, TEXT_MUTED):
    overlay = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
    overlay.fill((10, 10, 14, 220))
    screen.blit(overlay, (0, 0))

    # Texto de búsqueda
    txt = font_small.render(f"> {query}_", True, SELECT_COLOR)
    screen.blit(txt, (int(WIDTH * 0.05), int(HEIGHT * 0.1)))

    cell_w  = int(WIDTH * 0.09)
    cell_h  = int(HEIGHT * 0.1)
    pad     = 4
    start_y = int(HEIGHT * 0.22)

    for r, row in enumerate(KEYBOARD_CHARS):
        row_w   = len(row) * (cell_w + pad)
        start_x = (WIDTH - row_w) // 2
        for c, ch in enumerate(row):
            x = start_x + c * (cell_w + pad)
            y = start_y + r * (cell_h + pad)
            selected = (r == kb_row and c == kb_col)
            color    = SELECT_COLOR if selected else (50, 50, 58)
            pygame.draw.rect(screen, color, (x, y, cell_w, cell_h), border_radius=4)
            label    = font_small.render(ch, True, TEXT_COLOR if selected else TEXT_MUTED)
            lx       = x + (cell_w - label.get_width()) // 2
            ly       = y + (cell_h - label.get_height()) // 2
            screen.blit(label, (lx, ly))

# ---------------------------------------------------------------------------
# BUCLE PRINCIPAL
# ---------------------------------------------------------------------------
def main():
    global audio_process, is_audio_paused

    pygame.init()
    pygame.display.set_allow_screensaver(False)

    info   = pygame.display.Info()
    WIDTH  = info.current_w  if info.current_w  > 0 else 640
    HEIGHT = info.current_h if info.current_h > 0 else 480
    screen = pygame.display.set_mode(
        (WIDTH, HEIGHT),
        pygame.FULLSCREEN | pygame.SCALED,
    )
    pygame.display.set_caption(f"NaviPort v{VERSION}")

    # Hilos de fondo
    threading.Thread(target=worker_actualizar_telemetria, daemon=True).start()

    # --- Colores ---
    BG_COLOR      = (18,  18,  22)
    TEXT_COLOR    = (220, 220, 225)
    TEXT_MUTED    = (130, 130, 140)
    SELECT_COLOR  = (255, 122,  0)
    PLAYING_COLOR = (0,  200, 100)
    PAUSE_COLOR   = (200, 160,  0)
    BAR_BG_COLOR  = (45,  45,  50)
    FAV_COLOR     = (255,  60,  80)   # para uso futuro

    font       = pygame.font.Font(None, int(HEIGHT * 0.05))
    font_small = pygame.font.Font(None, int(HEIGHT * 0.04))
    clock      = pygame.time.Clock()

    # --- Estado de navegación ---
    nav_stack: list = []

    estado_actual       = STATE_MENU_PRINCIPAL
    lista_actual        = list(MENU_ITEMS)
    canciones_actuales: list = []

    index_seleccionado  = 0
    scroll_offset       = 0
    index_cancion_sonando = -1

    id_item_contexto    = ""
    titulo_contexto     = ""

    modo_aleatorio      = False
    volumen_sistema     = 70
    tiempo_total_segundos = 0.0

    cooldown_scroll_ms  = 0
    tiempo_dir_pulsada  = 0
    ticks_animacion     = 0

    # Búsqueda
    query_busqueda      = ""
    kb_row, kb_col      = 0, 0

    # Verificar config al arrancar
    if not cargar_config():
        estado_actual = STATE_ERROR_CONFIG

    running = True

    while running:
        dt_ms          = clock.tick(30)
        ticks_animacion += 1

        # ── 1. Procesar cola de imágenes ──────────────────────────────────
        while cover_queue:
            a_id, img_b = cover_queue.pop(0)
            try:
                surf = pygame.image.load(io.BytesIO(img_b))
                surf = pygame.transform.scale(surf, (int(HEIGHT * 0.4), int(HEIGHT * 0.4)))
                if len(cover_cache) >= MAX_CACHE_SIZE:
                    cover_cache.pop(next(iter(cover_cache)))
                cover_cache[a_id] = surf
            except Exception:
                pass

        # ── 2. Auto-avance al terminar canción ───────────────────────────
        if audio_process and audio_process.poll() is not None:
            audio_process = None
            is_audio_paused = False
            if canciones_actuales and index_cancion_sonando != -1:
                if modo_aleatorio:
                    index_cancion_sonando = random.randint(0, len(canciones_actuales) - 1)
                else:
                    index_cancion_sonando = (index_cancion_sonando + 1) % len(canciones_actuales)

                if estado_actual == STATE_TRACKS:
                    index_seleccionado = index_cancion_sonando
                    spacing_t = int(HEIGHT * 0.08)
                    vis_t     = (HEIGHT - int(HEIGHT * 0.35)) // spacing_t
                    if index_seleccionado < scroll_offset:
                        scroll_offset = index_seleccionado
                    elif index_seleccionado >= scroll_offset + vis_t:
                        scroll_offset = index_seleccionado - vis_t + 1

                sig = canciones_actuales[index_cancion_sonando]
                tiempo_total_segundos = sig.get("duration", 0)
                reproducir_stream_sistema(generar_url_api("stream.view", {"id": sig["id"]}))

        musica_activa     = audio_process and audio_process.poll() is None
        tiempo_actual_mpv = obtener_tiempo_mpv() if musica_activa else 0.0

        # ── 3. Transición asíncrona ───────────────────────────────────────
        if estado_actual == STATE_LOADING:
            if async_state["status"] == "done":
                lista_actual       = async_state["data"]
                estado_actual      = async_state["target_state"]
                index_seleccionado = 0
                scroll_offset      = 0
                #if estado_actual == STATE_TRACKS:
                #    canciones_actuales = lista_actual
            elif async_state["status"] == "error":
                lista_actual  = [{"id": "", "title": f"Error: {async_state['error']}"}]
                estado_actual = async_state.get("target_state", STATE_MENU_PRINCIPAL)

        # ── 4. Inputs ─────────────────────────────────────────────────────
        mover_y = mover_x = 0
        accion_aceptar = accion_volver = accion_pausa = accion_shuffle = False
        accion_buscar  = accion_favorito = False
        cambio_volumen = 0

        if cooldown_scroll_ms > 0:
            cooldown_scroll_ms -= dt_ms

        # Bloque seguro para eventos SDL (PortMaster mapea el mando a teclas)
        try:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    k = event.key
                    if   k == pygame.K_ESCAPE:    running = True
                    elif k == pygame.K_RETURN:    accion_aceptar  = True
                    elif k == pygame.K_BACKSPACE:  accion_volver   = True
                    elif k == pygame.K_SPACE:      accion_pausa    = True
                    elif k == pygame.K_y:          accion_shuffle  = True
                    elif k == pygame.K_PAGEUP:     cambio_volumen  =  5
                    elif k == pygame.K_PAGEDOWN:   cambio_volumen  = -5
                    #elif k == pygame.K_TAB:        accion_buscar   = True
                    #elif k == pygame.K_F1:         accion_favorito = True
                    elif k == pygame.K_TAB:        accion_favorito = True
                    else: pass  # Teclas no mapeadas, ignorar
        except Exception:
            pass  # Ignoramos eventos no mapeables o corrupciones del OS

        # Bloque seguro para teclas mantenidas
        try:
            keys = pygame.key.get_pressed()
            if keys[pygame.K_UP]:    mover_y = -1
            elif keys[pygame.K_DOWN]: mover_y =  1
            if keys[pygame.K_LEFT]:  mover_x = -1
            elif keys[pygame.K_RIGHT]:mover_x =  1
        except Exception:
            pass

        # Volumen
        if cambio_volumen != 0:
            volumen_sistema = max(0, min(100, volumen_sistema + cambio_volumen))
            try:
                subprocess.Popen(
                    ["amixer", "set", "Master", f"{volumen_sistema}%"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass

        if accion_shuffle: modo_aleatorio = not modo_aleatorio
        if accion_pausa:   alternar_pausa_sistema()

        # ── Favorito ──────────────────────────────────────────────────────
        if accion_favorito and estado_actual == STATE_TRACKS and lista_actual:
            item_fav = lista_actual[index_seleccionado]
            era_fav  = item_fav.get("starred", False)
            if toggle_favorito(item_fav["id"], era_fav):
                item_fav["starred"] = not era_fav

        # ── Búsqueda ──────────────────────────────────────────────────────
        if accion_buscar and estado_actual not in (STATE_LOADING, STATE_ERROR_CONFIG):
            if estado_actual != STATE_SEARCH:
                nav_stack.append({
                    "state": estado_actual, "list": lista_actual,
                    "index": index_seleccionado, "scroll": scroll_offset,
                    "id_contexto": id_item_contexto, "titulo_contexto": titulo_contexto,
                })
                estado_actual  = STATE_SEARCH
                query_busqueda = ""
                kb_row, kb_col = 0, 0

        # ── Lógica de teclado virtual ─────────────────────────────────────
        if estado_actual == STATE_SEARCH:
            fila_actual = KEYBOARD_CHARS[kb_row]
            if mover_y != 0 and cooldown_scroll_ms <= 0:
                cooldown_scroll_ms = 130
                kb_row = (kb_row + mover_y) % len(KEYBOARD_CHARS)
                kb_col = min(kb_col, len(KEYBOARD_CHARS[kb_row]) - 1)
            if mover_x != 0 and cooldown_scroll_ms <= 0:
                cooldown_scroll_ms = 130
                kb_col = (kb_col + mover_x) % len(KEYBOARD_CHARS[kb_row])

            if accion_aceptar:
                ch = KEYBOARD_CHARS[kb_row][kb_col]
                if ch == "<DEL>":
                    query_busqueda = query_busqueda[:-1]
                elif ch == "SPACE":
                    query_busqueda += " "
                elif ch == "OK":
                    if query_busqueda.strip():
                        estado_actual = STATE_LOADING
                        iniciar_carga_background(fetch_busqueda, (query_busqueda.strip(),), STATE_SEARCH_RESULTS)
                    else:
                        if nav_stack:
                            r = nav_stack.pop()
                            estado_actual, lista_actual = r["state"], r["list"]
                            index_seleccionado, scroll_offset = r["index"], r["scroll"]
                else:
                    query_busqueda += ch.lower()
            mover_y = mover_x = 0   # consumimos movimiento

        # ── 5. Scroll ─────────────────────────────────────────────────────
        spacing = int(HEIGHT * 0.10) if estado_actual in (STATE_ALBUMS, STATE_PLAYLISTS) else int(HEIGHT * 0.08)
        max_vis = (HEIGHT - int(HEIGHT * 0.35)) // spacing

        if (mover_y != 0 or mover_x != 0) and estado_actual not in (STATE_LOADING, STATE_SEARCH):
            tiempo_dir_pulsada += dt_ms
            delay = 45 if tiempo_dir_pulsada > 500 else 160

            if cooldown_scroll_ms <= 0 and lista_actual:
                cooldown_scroll_ms = delay

                if mover_y != 0:
                    index_seleccionado = (index_seleccionado + mover_y) % len(lista_actual)
                    if index_seleccionado < scroll_offset:
                        scroll_offset = index_seleccionado
                    elif index_seleccionado >= scroll_offset + max_vis:
                        scroll_offset = index_seleccionado - max_vis + 1

                elif mover_x != 0:
                    if estado_actual == STATE_TRACKS and canciones_actuales:
                        cooldown_scroll_ms = 250
                        if modo_aleatorio and mover_x == 1:
                            index_cancion_sonando = random.randint(0, len(canciones_actuales) - 1)
                        else:
                            index_cancion_sonando = (index_cancion_sonando + mover_x) % len(canciones_actuales)
                        index_seleccionado = index_cancion_sonando
                        if index_seleccionado < scroll_offset:
                            scroll_offset = index_seleccionado
                        elif index_seleccionado >= scroll_offset + max_vis:
                            scroll_offset = index_seleccionado - max_vis + 1
                        sig = canciones_actuales[index_cancion_sonando]
                        tiempo_total_segundos = sig.get("duration", 0)
                        reproducir_stream_sistema(generar_url_api("stream.view", {"id": sig["id"]}))

                    elif estado_actual in (STATE_ALBUMS, STATE_ARTISTS, STATE_PLAYLISTS, STATE_SEARCH_RESULTS):
                        index_seleccionado = (index_seleccionado + mover_x * 10) % len(lista_actual)
                        if index_seleccionado < scroll_offset:
                            scroll_offset = index_seleccionado
                        elif index_seleccionado >= scroll_offset + max_vis:
                            scroll_offset = max(0, index_seleccionado - max_vis + 1)
        else:
            tiempo_dir_pulsada = 0

        # ── 6. Acción aceptar ─────────────────────────────────────────────
        if accion_aceptar and lista_actual and estado_actual not in (STATE_LOADING, STATE_SEARCH, STATE_ERROR_CONFIG):
            item  = lista_actual[index_seleccionado]
            saliente = {
                "state": estado_actual, "list": lista_actual,
                "index": index_seleccionado, "scroll": scroll_offset,
                "id_contexto": id_item_contexto, "titulo_contexto": titulo_contexto,
            }

            if estado_actual == STATE_MENU_PRINCIPAL:
                nav_stack.append(saliente)
                accion = item["action"]
                if accion == "search":
                    estado_actual  = STATE_SEARCH
                    query_busqueda = ""
                    kb_row, kb_col = 0, 0
                else:
                    estado_actual = STATE_LOADING
                    if   accion == "album_random": iniciar_carga_background(fetch_albumes, ("random",),              STATE_ALBUMS)
                    elif accion == "album_recent": iniciar_carga_background(fetch_albumes, ("recent",),              STATE_ALBUMS)
                    elif accion == "album_alpha":  iniciar_carga_background(fetch_albumes, ("alphabeticalByName",),  STATE_ALBUMS)
                    elif accion == "artists":      iniciar_carga_background(fetch_artistas, (),                      STATE_ARTISTS)
                    elif accion == "playlists":    iniciar_carga_background(fetch_playlists, (),                     STATE_PLAYLISTS)

            elif estado_actual in (STATE_ALBUMS, STATE_PLAYLISTS):
                nav_stack.append(saliente)
                tipo_req       = "album" if estado_actual == STATE_ALBUMS else "playlist"
                id_item_contexto = item["id"]
                titulo_contexto  = item.get("title", item.get("name", "Desconocido"))
                estado_actual  = STATE_LOADING
                if tipo_req == "album":
                    solicitar_caratula(id_item_contexto)
                iniciar_carga_background(fetch_canciones, (tipo_req, id_item_contexto), STATE_TRACKS)

            elif estado_actual == STATE_ARTISTS:
                nav_stack.append(saliente)
                estado_actual = STATE_LOADING
                iniciar_carga_background(fetch_albumes_artista, (item["id"],), STATE_ALBUMS)

            elif estado_actual == STATE_TRACKS:
                canciones_actuales    = lista_actual
                index_cancion_sonando = index_seleccionado
                tiempo_total_segundos = item.get("duration", 0)
                reproducir_stream_sistema(generar_url_api("stream.view", {"id": item["id"]}))

            elif estado_actual == STATE_SEARCH_RESULTS:
                tipo = item.get("_tipo", "")
                if tipo == "song":
                    # Reproducción directa
                    nav_stack.append(saliente)
                    canciones_actuales    = [item]
                    index_cancion_sonando = 0
                    tiempo_total_segundos = item.get("duration", 0)
                    reproducir_stream_sistema(generar_url_api("stream.view", {"id": item["id"]}))
                elif tipo == "album":
                    nav_stack.append(saliente)
                    id_item_contexto = item["id"]
                    titulo_contexto  = item.get("title","?").lstrip("💿 ")
                    estado_actual    = STATE_LOADING
                    solicitar_caratula(id_item_contexto)
                    iniciar_carga_background(fetch_canciones, ("album", id_item_contexto), STATE_TRACKS)
                elif tipo == "artist":
                    nav_stack.append(saliente)
                    estado_actual = STATE_LOADING
                    iniciar_carga_background(fetch_albumes_artista, (item["id"],), STATE_ALBUMS)

        # ── 7. Volver ─────────────────────────────────────────────────────
        if accion_volver and estado_actual not in (STATE_LOADING,):
            if estado_actual == STATE_SEARCH:
                if nav_stack:
                    r = nav_stack.pop()
                    estado_actual, lista_actual = r["state"], r["list"]
                    index_seleccionado, scroll_offset = r["index"], r["scroll"]
                    id_item_contexto, titulo_contexto = r["id_contexto"], r["titulo_contexto"]
            elif nav_stack:
                r = nav_stack.pop()
                estado_actual, lista_actual = r["state"], r["list"]
                index_seleccionado, scroll_offset = r["index"], r["scroll"]
                id_item_contexto, titulo_contexto = r["id_contexto"], r["titulo_contexto"]

        # ════════════════════════════════════════════════════════════════
        # RENDERIZADO
        # ════════════════════════════════════════════════════════════════
        screen.fill(BG_COLOR)

        # HUD superior
        hora   = datetime.now().strftime("%H:%M")
        txt_hud_top = font_small.render(f"BAT: {nivel_bateria}  {hora}", True, TEXT_MUTED)
        screen.blit(txt_hud_top, (WIDTH - txt_hud_top.get_width() - int(WIDTH * 0.03), int(HEIGHT * 0.025)))

        # HUD inferior
        hud_h = int(HEIGHT * 0.16)
        hud_y = HEIGHT - hud_h
        pygame.draw.rect(screen, (26, 26, 32), (0, hud_y, WIDTH, hud_h))

        if aviso_http:
            aviso = font_small.render("[!] HTTP sin cifrar (ok en LAN; usa HTTPS fuera)",
                                      True, (255, 180, 0))
            screen.blit(aviso, (int(WIDTH * 0.05), hud_y - int(HEIGHT * 0.045)))

        vol_txt = font_small.render(f"VOL: {volumen_sistema}%", True, TEXT_MUTED)
        screen.blit(vol_txt, (int(WIDTH * 0.75), hud_y + int(hud_h * 0.12)))
        pygame.draw.rect(screen, BAR_BG_COLOR, (int(WIDTH * 0.75), hud_y + int(hud_h * 0.42), int(WIDTH * 0.2), 6))
        pygame.draw.rect(screen, SELECT_COLOR, (int(WIDTH * 0.75), hud_y + int(hud_h * 0.42), int(WIDTH * 0.2 * volumen_sistema // 100), 6))

        shuf_pfx = "[A] " if modo_aleatorio else ""
        if musica_activa and 0 <= index_cancion_sonando < len(canciones_actuales):
            c_hud = PAUSE_COLOR if is_audio_paused else PLAYING_COLOR
            estado_str = "PAUSA" if is_audio_paused else "PLAY"
            raw_title = canciones_actuales[index_cancion_sonando]["title"]
            fav_pfx   = "[F] " if canciones_actuales[index_cancion_sonando].get("starred") else ""
            anim_t    = animar_texto_largo(raw_title, ticks_animacion, 22)
            s_time    = f"{formatear_tiempo(tiempo_actual_mpv)} / {formatear_tiempo(tiempo_total_segundos)}"
            txt_play  = font_small.render(f"{shuf_pfx}{fav_pfx}{estado_str}: {anim_t} | {s_time}", True, c_hud)

            # Barra de progreso
            bx, by = int(WIDTH * 0.05), hud_y + int(hud_h * 0.68)
            bw, bh = int(WIDTH * 0.9), int(HEIGHT * 0.015)
            pygame.draw.rect(screen, BAR_BG_COLOR, (bx, by, bw, bh))
            if tiempo_total_segundos > 0:
                p = min(max(tiempo_actual_mpv / tiempo_total_segundos, 0.0), 1.0)
                pygame.draw.rect(screen, c_hud, (bx, by, int(bw * p), bh))
        else:
            txt_play = font_small.render(f"{shuf_pfx}Sin reproducción", True, TEXT_MUTED)

        screen.blit(txt_play, (int(WIDTH * 0.05), hud_y + int(hud_h * 0.12)))

        start_y = int(HEIGHT * 0.15)

        # ── Render por estado ─────────────────────────────────────────────
        if estado_actual == STATE_ERROR_CONFIG:
            lines = [
                "NaviPort v0.5.0",
                "",
                "No se encontró config.json",
                "o le faltan campos:",
                "  server_url / username / password",
                "",
                "Crea el archivo en el mismo directorio",
                "que main.py y reinicia.",
                "",
                "Consejo: usa https si accedes desde fuera",
                "de tu red local; el archivo se guarda",
                "con permisos 600.",
            ]
            for i, l in enumerate(lines):
                c  = SELECT_COLOR if i == 0 else TEXT_COLOR
                t  = font_small.render(l, True, c)
                screen.blit(t, (int(WIDTH * 0.1), int(HEIGHT * 0.15) + i * int(HEIGHT * 0.07)))

        elif estado_actual == STATE_LOADING:
            puntos = "." * ((ticks_animacion // 10) % 4)
            t = font.render(f"Cargando{puntos}", True, SELECT_COLOR)
            screen.blit(t, (int(WIDTH * 0.05), start_y))

        elif estado_actual == STATE_SEARCH:
            render_teclado_virtual(screen, font_small, query_busqueda, kb_row, kb_col,
                                   WIDTH, HEIGHT, BG_COLOR, SELECT_COLOR, TEXT_COLOR, TEXT_MUTED)

        else:
            # Cabecera
            if estado_actual == STATE_TRACKS:
                cab_txt = f"Pistas: {truncar_texto(titulo_contexto, 15)}"
            elif estado_actual == STATE_SEARCH_RESULTS:
                cab_txt = f"Resultados: «{truncar_texto(query_busqueda, 12)}»"
            else:
                nombres = {STATE_MENU_PRINCIPAL:"MENÚ", STATE_ALBUMS:"ÁLBUMES",
                           STATE_ARTISTS:"ARTISTAS", STATE_PLAYLISTS:"PLAYLISTS"}
                cab_txt = f"NaviPort · {nombres.get(estado_actual, estado_actual)}"

            cab = font.render(cab_txt, True, SELECT_COLOR)
            screen.blit(cab, (int(WIDTH * 0.05), int(HEIGHT * 0.05)))

            # Zona de lista
            list_x = int(WIDTH * 0.05)
            if estado_actual == STATE_TRACKS:
                list_x = int(WIDTH * 0.45)
                if id_item_contexto in cover_cache:
                    screen.blit(cover_cache[id_item_contexto], (int(WIDTH * 0.05), start_y))
                else:
                    pygame.draw.rect(screen, (35, 35, 40),
                                     (int(WIDTH * 0.05), start_y, int(HEIGHT * 0.4), int(HEIGHT * 0.4)))

            items_vis = lista_actual[scroll_offset:scroll_offset + max_vis]
            for i_vis, item in enumerate(items_vis):
                i_real = scroll_offset + i_vis
                py     = start_y + i_vis * spacing
                sel    = (i_real == index_seleccionado)
                c_txt  = SELECT_COLOR if sel else TEXT_COLOR
                pref   = ">" if sel else " "

                if estado_actual == STATE_TRACKS and musica_activa and i_real == index_cancion_sonando:
                    c_txt = PLAYING_COLOR if not is_audio_paused else PAUSE_COLOR

                raw_t = item.get("title", item.get("name", ""))
                disp  = animar_texto_largo(raw_t, ticks_animacion, 28) if sel else truncar_texto(raw_t, 28)

                # ★ favorito
                fav_s = "[F]" if item.get("starred") else ""
                txt   = font.render(f"{pref} {fav_s}{disp}", True, c_txt)
                screen.blit(txt, (list_x, py))

                # Subtítulo (artista / nº canciones)
                if estado_actual in (STATE_ALBUMS, STATE_PLAYLISTS):
                    sub_y = py + int(HEIGHT * 0.045)
                    sub_x = list_x + int(WIDTH * 0.03)
                    if estado_actual == STATE_ALBUMS and "artist" in item:
                        ts = font_small.render(truncar_texto(item["artist"], 35), True, TEXT_MUTED)
                        screen.blit(ts, (sub_x, sub_y))
                    elif estado_actual == STATE_PLAYLISTS and "count" in item:
                        ts = font_small.render(f"{item['count']} canciones", True, TEXT_MUTED)
                        screen.blit(ts, (sub_x, sub_y))

            # Scrollbar lateral
            sb_x = WIDTH - int(WIDTH * 0.025)
            sb_y = start_y
            sb_h = hud_y - start_y - 4
            dibujar_scrollbar(screen, sb_x, sb_y, int(WIDTH * 0.012), sb_h,
                              len(lista_actual), max_vis, scroll_offset, SELECT_COLOR)

        pygame.display.flip()

    detener_audio_sistema()
    pygame.quit()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc(file=sys.stdout)
        detener_audio_sistema()
        pygame.quit()
        sys.exit(1)

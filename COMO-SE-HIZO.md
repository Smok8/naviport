# 🛠️ Cómo se hizo — NaviPort v0.5.0 (copia mejorada)

Fecha: 2026-12-17. Partimos del análisis en `../../ESTUDIO.md` y de la
v0.5.0 de Smok **sin tocar los originales**: todo el trabajo vive en esta
copia (`apps-python/mejoradas/naviport/`). Publicado como experimental, sin probar aún en hardware y **sin credenciales reales ni red a su servidor** en ninguna
prueba. La API Subsonic queda intacta (mismos endpoints y parámetros).

## Estructura PortMaster estándar

```
naviport/                  # raíz del paquete (lo que iría en el zip)
├── NaviPort.sh            # lanzador
├── port.json              # autoinstall: version=4 (ESQUEMA, no paquete),
│                          #   reqs=[] (hardware; nunca runtimes),
│                          #   porter=["Smok"], rtr=true
├── gameinfo.xml           # ficha para el frontend, imagen → cover
├── README.md  COMO-SE-HIZO.md  PRUEBAS.md
└── naviport/              # carpeta de la app, minúscula
    ├── main.py  smokcore.py  naviport.gptk
    ├── config.json            # plantilla SIN credenciales, modo 600
    ├── config.example.json    # la misma plantilla, de referencia
    ├── icon.png               # icono original, conservado
    ├── cover.png  screenshot.png   # 640×480
    └── tests/test_naviport.py
```

## Lanzador defensivo (`NaviPort.sh`)

Misma plantilla que RadioPort (ver su COMO-SE-HIZO.md para el detalle):
log abierto antes de cualquier salida, GAMEDIR detectando `main.py` en
`naviport/` junto al .sh o aplanado junto al .sh, `PYTHONUNBUFFERED=1`,
chequeo de dependencias en el log (`python3`/`pygame` fatal, `mpv`/
`amixer` aviso), gptokeyb matado por su PID propio (fuera el
`$KILLALL gptokeyb` original) y limpieza de tty1 al salir como hacía el
lanzador original. El log sigue siendo `naviport/log.txt`.

## `smokcore.py` (núcleo común)

Idéntico al de RadioPort (mismo MD5), solo stdlib:
`atomic_write_json`, `read_json` con fallback `.bak`, `truncar`,
`leer_bateria` y `limited_read`. Detalle en el COMO-SE-HIZO de RadioPort.

## Cambios en `main.py`

- **Título corregido**: `VERSION = "0.5.0"` y
  `set_caption(f"NaviPort v{VERSION}")` (decía v0.3.0). El User-Agent HTTP
  pasa de `NaviPort/0.3` a `NaviPort/0.5.0`.
- **Config con permisos 600**: `cargar_config()` fuerza `chmod 600` al
  leer (si el sistema de ficheros lo permite; en FAT/exFAT no bloquea) y
  la plantilla se crea con `atomic_write_json(..., mode=0o600)`.
- **Plantilla sin credenciales**: si no existe `config.json`, se crea con
  `server_url/username/password` de plantilla y se devuelve None →
  pantalla de ayuda. Los valores de plantilla se detectan como
  placeholders: la app no intenta conectar con ellos. Esto rompe el
  zero-write solo en ese primer arranque sin config, a cambio de que el
  usuario solo tenga que editar valores.
- **Aviso http sin bloquear**: si `server_url` empieza por `http://`, se
  dibuja `[!] HTTP sin cifrar (ok en LAN; usa HTTPS fuera)` sobre el HUD
  y se loguea una vez por URL. La conexión sigue funcionando igual (LAN).
- **Carátulas ≤ 1 MB**: `worker_descarga_caratula` usa
  `limited_read(res, MAX_COVER_BYTES)`; si supera el tope se descarta y se
  loguea. Las respuestas JSON de `_request` llevan tope de 8 MB.
- `leer_bateria_sistema`/`truncar_texto` delegan en smokcore (la batería
  ya no hace fallback con subprocess `cat`).
- Pantalla de error de config: añade el consejo https/permisos 600.
- Controles y `.gptk`: **sin tocar**. Queda documentado en el README que
  Tab (favorita) no está mapeado en el `.gptk` actual y que los rótulos
  físicos están por confirmar en hardware.

## Portada y screenshot

`cover.png` sale del `icon.png` existente (640×478 → 640×480, estirado
mínimo del 0,4 %). El `screenshot.png` es una **composición fiel a la UI**
(menú principal, HUD y aviso http), no una captura de hardware; sustituir
por captura real cuando se pruebe en consola contra su servidor.

## Qué no se hizo

- No se publicó nada ni se entregó zip al usuario.
- Sin pantalla de configuración en la app, cola visible, scrobbling ni
  offline (mejoras del estudio, para otra iteración).
- Sin tocar endpoints, auth token+salt ni el flujo de navegación.

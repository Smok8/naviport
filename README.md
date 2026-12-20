# 🧭 NaviPort v0.5.0 (PortMaster)

> ⚠️ **Experimental v0.5.0:** versión mejorada aún **sin probar en hardware** (RG40XX H/Knulli). Probada en taller/Oracle; si la pruebas, deja el log. Instalación: zip de la release en `ports/autoinstall`, abrir PortMaster.

![Portada](screenshots/cover.png)

![Captura](screenshots/screenshot.png)

Cliente [Navidrome](https://www.navidrome.org/)/Subsonic para consolas
Linux con PortMaster, de **Smok**. Álbumes, artistas, playlists, búsqueda,
favoritos (star/unstar) y streaming con mpv; las carátulas viven solo en
RAM (diseño zero-write).

> Copia mejorada de la v0.5.0, **experimental, sin probar aún en hardware**. El cómo está en
> [COMO-SE-HIZO.md](COMO-SE-HIZO.md) y las pruebas en
> [PRUEBAS.md](PRUEBAS.md). La API Subsonic no ha cambiado.

![Portada](naviport/cover.png)

## ✨ Mejoras de esta copia

- **Título de ventana corregido**: decía v0.3.0, ahora v0.5.0 (y el
  User-Agent HTTP también).
- **`config.json` con permisos 600** al leerlo y al crearlo: lleva tu
  contraseña y ya no queda legible para todo el mundo (en FAT/exFAT puede
  no aplicar; no bloquea el arranque).
- **Plantilla sin credenciales**: el paquete trae `config.json` de
  plantilla y `config.example.json`; si falta `config.json`, la app lo
  crea con la plantilla (600) y muestra la pantalla de ayuda en vez de
  intentar conectar con datos de mentira.
- **Aviso si `server_url` es http**: se ve en pantalla y en el log, sin
  bloquear — en tu LAN puede ser la única opción —, pero el token de
  acceso viaja en claro; para entrar desde fuera usa https.
- **Carátulas con tope de 1 MB**: una imagen desbocada se descarta en vez
  de llenar la RAM de la consola.
- **Envoltorio PortMaster estándar**: `port.json` (autoinstall), portada y
  screenshot 640×480, `gameinfo.xml` y lanzador defensivo con log.
- **Núcleo común `smokcore.py`**, compartido con RadioPort.

## ⚙️ Configuración

Edita `naviport/config.json` con tu servidor:

```json
{
  "server_url": "http://192.168.1.X:4533",
  "username": "tu_usuario",
  "password": "tu_contraseña"
}
```

La autenticación Subsonic va por token+salt MD5 (la contraseña no viaja),
pero con http el token sí va en claro y es reutilizable: https recomendado
fuera de tu red local.

## 🕹️ Controles

Mapeo en `naviport/naviport.gptk` (gptokeyb → teclas → app), tal cual la
v0.5.0 y pendiente de confirmar rótulos físicos en consola:

| Acción en la app | Tecla | Entrada gptk |
|---|---|---|
| Moverse / salto de página o pista | Cruceta | `up/down/left/right` |
| Confirmar / reproducir | Enter | `b` |
| Volver | Backspace | `a` |
| Aleatorio (shuffle) | `y` | `x` |
| Pausa | Space | `y` |
| Favorita [F] en lista de pistas | Tab | *(sin mapear en el .gptk actual)* |
| Volumen − / + | PageDown / PageUp | `l1` / `r1` |
| Salir | — | Select+Start (gptokeyb) |

⚠️ No añadas `select` al `.gptk`: gptokeyb lo reserva para Select+Start y
mapearlo congela la app (aviso del README original). Queda pendiente
decidir qué botón físico lleva Tab (favorita) y alinear los hints.

## 📦 Instalación

Requiere Wi-Fi, tu servidor Navidrome/Subsonic y que el firmware traiga
`python3`, `pygame` y `mpv`. Con el zip de la release: déjalo en la
carpeta de autoinstall de PortMaster y abre PortMaster. Si no arranca,
mira `naviport/log.txt`.

```
ports/
├── NaviPort.sh
└── naviport/
    ├── main.py  smokcore.py  naviport.gptk
    ├── config.json          # tu servidor (permisos 600)
    ├── config.example.json  # plantilla sin credenciales
    ├── icon.png  cover.png  screenshot.png
    └── log.txt
```

## 🔧 Ajustes

- Tope de carátula: `MAX_COVER_BYTES` en `main.py` (1 MB por defecto).
- Caché de carátulas en RAM: `MAX_CACHE_SIZE` en `main.py` (20).
- Tope de respuesta JSON del servidor: 8 MB en `_request` (`main.py`).

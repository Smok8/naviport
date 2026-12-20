#!/bin/bash
# NaviPort.sh - Lanzador PortMaster defensivo de NaviPort (Smok)
# - Abre el log ANTES de cualquier salida temprana: un fallo en consola
#   siempre deja rastro en naviport/log.txt.
# - GAMEDIR defensivo: busca main.py en la subcarpeta naviport/ junto al
#   .sh, o junto al propio .sh si el instalador aplanó la carpeta.
# - gptokeyb se mata por su PID propio, nunca con pidof/killall (podría
#   matar un gptokeyb ajeno).
# - Chequeo de dependencias (python3, pygame, mpv, amixer) en el log.

APP="NaviPort"
SUBDIR="naviport"
ENTRY="main.py"
GPTK="naviport.gptk"

# --- Directorio del .sh, absoluto ---
SCRIPT_DIR="$(cd "$(dirname "$0")" 2>/dev/null && pwd)"
[ -z "$SCRIPT_DIR" ] && SCRIPT_DIR="$PWD"

# --- GAMEDIR: subcarpeta junto al .sh, o el propio .sh (aplanado) ---
GAMEDIR=""
if [ -f "$SCRIPT_DIR/$SUBDIR/$ENTRY" ]; then
  GAMEDIR="$SCRIPT_DIR/$SUBDIR"
elif [ -f "$SCRIPT_DIR/$ENTRY" ]; then
  GAMEDIR="$SCRIPT_DIR"
fi

# --- Log antes de salir: en GAMEDIR si se puede, si no junto al .sh,
#     y como último recurso en /tmp ---
LOGFILE=""
for candidato in "$GAMEDIR" "$SCRIPT_DIR" "/tmp"; do
  [ -n "$candidato" ] || continue
  if ( >>"$candidato/log.txt" ) 2>/dev/null; then
    LOGFILE="$candidato/log.txt"
    break
  fi
done
[ -z "$LOGFILE" ] && LOGFILE="/tmp/${APP}-log.txt"
exec >"$LOGFILE" 2>&1

echo "=== $APP lanzador ==="
echo "Fecha: $(date 2>/dev/null)"
echo "SCRIPT_DIR=$SCRIPT_DIR"
echo "GAMEDIR=${GAMEDIR:-<sin detectar>}"
echo "LOGFILE=$LOGFILE"

# --- PortMaster: control.txt (rutas conocidas) ---
XDG_DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}
controlfolder=""
for candidato in "/opt/system/Tools/PortMaster" "/opt/tools/PortMaster" \
                 "$XDG_DATA_HOME/PortMaster" "/roms/ports/PortMaster"; do
  if [ -d "$candidato" ]; then
    controlfolder="$candidato"
    break
  fi
done
if [ -n "$controlfolder" ] && [ -f "$controlfolder/control.txt" ]; then
  echo "PortMaster: $controlfolder"
  # shellcheck disable=SC1091
  source "$controlfolder/control.txt"
  if command -v get_controls >/dev/null 2>&1; then
    get_controls
  fi
else
  echo "AVISO: no se encontró PortMaster/control.txt; sigo sin gptokeyb (¿prueba en escritorio?)"
fi

# --- Último intento de GAMEDIR con la ruta clásica de PortMaster ---
if [ -z "$GAMEDIR" ] && [ -n "$directory" ] && [ -f "/$directory/ports/$SUBDIR/$ENTRY" ]; then
  GAMEDIR="/$directory/ports/$SUBDIR"
  echo "GAMEDIR (ruta clásica PortMaster)=$GAMEDIR"
fi

if [ -z "$GAMEDIR" ] || [ ! -f "$GAMEDIR/$ENTRY" ]; then
  echo "ERROR: no encuentro $ENTRY ni en $SCRIPT_DIR/$SUBDIR ni en $SCRIPT_DIR."
  echo "       Revisa que la carpeta $SUBDIR quedó junto a $APP.sh al instalar."
  exit 1
fi

cd "$GAMEDIR" || { echo "ERROR: no pude entrar en $GAMEDIR"; exit 1; }
export PYTHONUNBUFFERED=1
echo "PWD=$PWD"

# --- Chequeo de dependencias (queda en el log) ---
FALLO_FATAL=0
if command -v python3 >/dev/null 2>&1; then
  echo "python3: $(command -v python3) ($(python3 --version 2>&1))"
  if python3 -c "import pygame; print('pygame:', pygame.version.ver)" 2>&1; then
    :
  else
    echo "ERROR: python3 existe pero no puede importar pygame."
    FALLO_FATAL=1
  fi
else
  echo "ERROR: no hay python3 en el firmware."
  FALLO_FATAL=1
fi
for cmd in mpv amixer; do
  if command -v "$cmd" >/dev/null 2>&1; then
    echo "$cmd: $(command -v "$cmd")"
  else
    echo "AVISO: falta $cmd; la app abre pero sin audio/volumen."
  fi
done
if [ "$FALLO_FATAL" -ne 0 ]; then
  echo "ERROR: dependencias imprescindibles ausentes; no arranco."
  exit 1
fi

# --- gptokeyb con PID propio ---
GPTOKEYB_PID=""
limpiar_gptokeyb() {
  if [ -n "$GPTOKEYB_PID" ]; then
    kill "$GPTOKEYB_PID" 2>/dev/null
    wait "$GPTOKEYB_PID" 2>/dev/null
    GPTOKEYB_PID=""
  fi
}
trap limpiar_gptokeyb EXIT INT TERM

if [ -n "$GPTOKEYB" ] && [ -f "$GAMEDIR/$GPTK" ]; then
  echo "gptokeyb: $GPTOKEYB -c $GAMEDIR/$GPTK"
  # $GPTOKEYB sin comillas a propósito: control.txt puede traer ruta+args.
  $GPTOKEYB "python3" -c "$GAMEDIR/$GPTK" &
  GPTOKEYB_PID=$!
  echo "gptokeyb PID=$GPTOKEYB_PID"
else
  echo "AVISO: sin gptokeyb (GPTOKEYB='${GPTOKEYB:-}', gptk=$GAMEDIR/$GPTK); controles solo por teclado."
fi

# --- A jugar ---
echo "Lanzando: python3 $GAMEDIR/$ENTRY"
python3 "$GAMEDIR/$ENTRY"
CODIGO=$?
echo "$APP terminó con código $CODIGO"

limpiar_gptokeyb
trap - EXIT INT TERM
# Limpiar la consola virtual al salir (como el lanzador original).
[ -w /dev/tty1 ] && printf "\033c" > /dev/tty1 2>/dev/null
exit $CODIGO

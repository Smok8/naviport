# 🧪 Pruebas — NaviPort v0.5.0 (copia mejorada)

Fecha: 2026-12-17. **Sin credenciales reales y sin red a su servidor** en
ninguna prueba: todo con datos de mentira y `urlopen` sustituido. Nada de
esto sustituye la prueba en la RG40XX H contra su Navidrome.

## ✅ Probado

- **py_compile** de `main.py` y `smokcore.py`: OK en local (Python 3.12)
  y en el Oracle (aarch64, Python 3.10).
- **Tests unitarios** (`naviport/tests/test_naviport.py`, pygame stub,
  sin red): **7/7 OK** en local y en el Oracle. Cubren: sin config se
  crea plantilla sin credenciales con modo 600 y no conecta con
  placeholders; config http avisa (`aviso_http`) sin bloquear y fuerza
  600 sobre un 644 previo; https sin aviso; `VERSION`/título v0.5.0 sin
  resto de v0.3.0; carátula >1 MB descartada y carátula normal en cola.
  Comando: `cd naviport && python3 -m unittest discover -s tests -v`
- **Lanzador** (sandbox en /tmp): estructura **aplanada** (main.py junto
  al .sh) detectada y ejecutada, log con chequeo de dependencias
  (`mpv`/`amixer` ausentes = aviso, no muerte muda). La estructura con
  subcarpeta y el gptokeyb por PID se probaron con la misma plantilla en
  RadioPort. `bash -n` OK en local y Oracle.
- **port.json**: zip temporal en /tmp pasado por
  `~/workspace/terminal/tools/autoinstall-check.py`: **OK** (version=4,
  reqs=[]). El zip no se entregó.
- **Oracle** (`~/mise-test/apps-python-mejoradas-2026-12-17/`): py_compile
  + tests + `bash -n` + smoke de importación bajo Xvfb con SDL dummy.
  El Oracle **no tiene pygame real** (ni pip): el smoke usa stub y valida
  imports/lógica en aarch64, no el render ni el audio.
- **Imágenes**: cover (desde `icon.png`) y screenshot 640×480 verificadas
  con PIL; portada vista a ojo.
- **Plantilla**: `config.json`/`config.example.json` sin credenciales;
  `config.json` con modo 600 en la copia.

## ⏳ Pendiente (hardware / decisión de Smok)

- Arrancar en la RG40XX H con su `config.json` real: login, álbumes,
  reproducción, carátulas y aviso http visible si su URL es http.
- Confirmar que el chmod 600 aplica en su SD/firmware (FAT puede no
  soportarlo; la app no bloquea si falla).
- Confirmar rótulos físicos contra la tabla del README y decidir qué
  botón lleva Tab (favorita [F]), hoy sin mapear en el `.gptk`.
- Carátula grande real (>1 MB) descartada sin romper la lista de pistas.
- Sustituir `screenshot.png` (composición) por captura real de consola.
- Decidir si se publica (repo/release/Telegram) y con qué nombre de zip;
  de momento, sin publicar.

"""Tests de NaviPort mejorado: config 600/plantilla/aviso http y tope
de carátulas. Ejecutar: python3 -m unittest discover -s tests -v
(desde naviport/). Sin red ni servidor real: urlopen va sustituido.
"""
import io, json, os, sys, tempfile, unittest
from unittest import mock

sys.modules.setdefault("pygame", mock.MagicMock())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import smokcore
import main as navi


class FakeResp:
    def __init__(self, data, headers=None):
        self._buf = io.BytesIO(data); self.headers = headers or {}
    def read(self, n=-1): return self._buf.read(n)
    def __enter__(self): return self
    def __exit__(self, *a): return False


class TestConfig(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.cfg = os.path.join(self.td.name, "config.json")
        self._old = navi.CONFIG_PATH
        navi.CONFIG_PATH = self.cfg
        navi.aviso_http = False; navi._http_avisado_para = None

    def tearDown(self):
        navi.CONFIG_PATH = self._old
        self.td.cleanup()

    def escribir(self, data, modo=0o644):
        with open(self.cfg, "w") as f: json.dump(data, f)
        os.chmod(self.cfg, modo)

    def test_sin_config_crea_plantilla_600_sin_credenciales(self):
        self.assertIsNone(navi.cargar_config())
        self.assertTrue(os.path.exists(self.cfg))
        self.assertEqual(os.stat(self.cfg).st_mode & 0o777, 0o600)
        with open(self.cfg) as f: plantilla = json.load(f)
        self.assertEqual(plantilla["username"], "tu_usuario")
        # La plantilla sin rellenar no intenta conectar:
        self.assertIsNone(navi.cargar_config())

    def test_http_avisa_sin_bloquear_y_fuerza_600(self):
        self.escribir({"server_url": "http://192.168.1.50:4533",
                       "username": "u", "password": "p"}, modo=0o644)
        cfg = navi.cargar_config()
        self.assertIsNotNone(cfg)               # LAN http no se bloquea
        self.assertTrue(navi.aviso_http)        # ...pero avisa en pantalla/log
        self.assertEqual(os.stat(self.cfg).st_mode & 0o777, 0o600)

    def test_https_sin_aviso(self):
        self.escribir({"server_url": "https://musica.ejemplo.es",
                       "username": "u", "password": "p"})
        self.assertIsNotNone(navi.cargar_config())
        self.assertFalse(navi.aviso_http)

    def test_version_titulo(self):
        self.assertEqual(navi.VERSION, "0.5.0")
        with open(navi.__file__, encoding="utf-8") as f: fuente = f.read()
        self.assertIn('set_caption(f"NaviPort v{VERSION}")', fuente)
        self.assertNotIn("NaviPort v0.3.0", fuente)


class TestCaratulas(unittest.TestCase):
    def setUp(self):
        navi.cover_queue.clear()
        self._gen = navi.generar_url_api
        navi.generar_url_api = lambda ep, params={}: "http://lan/rest/getCoverArt.view?id=x"

    def tearDown(self):
        navi.generar_url_api = self._gen
        navi.cover_queue.clear()

    def test_caratula_mayor_1mb_descartada(self):
        grande = FakeResp(b"x" * (navi.MAX_COVER_BYTES + 1))
        with mock.patch.object(navi.urllib.request, "urlopen", return_value=grande):
            navi.worker_descarga_caratula("album1")
        self.assertEqual(navi.cover_queue, [])

    def test_caratula_normal_entra_en_cola(self):
        ok = FakeResp(b"\xff\xd8jpeg-de-mentira")
        with mock.patch.object(navi.urllib.request, "urlopen", return_value=ok):
            navi.worker_descarga_caratula("album2")
        self.assertEqual(len(navi.cover_queue), 1)
        self.assertEqual(navi.cover_queue[0][0], "album2")

    def test_limited_read_smokcore(self):
        self.assertIsNone(smokcore.limited_read(FakeResp(b"x" * 50), 10))
        self.assertEqual(smokcore.truncar("hola mundo", 7), "hola...")
        self.assertEqual(smokcore.leer_bateria(["/no/existe"]), "??")


if __name__ == "__main__":
    unittest.main()

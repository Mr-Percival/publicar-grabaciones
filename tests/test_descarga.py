"""zoom_descargar: retoma una descarga cortada y no vuelve a pedir lo que ya está completo."""
import requests

from grabaciones import nube

DATA = bytes(range(256)) * 4000   # ~1 MB
ARCHIVO = {"file_size": len(DATA), "download_url": "https://us06web.zoom.us/rec/download/abc",
           "recording_end": "2026-12-07T23:11:00Z"}


class Resp:
    def __init__(self, code, body, cortar=False):
        self.status_code, self.body, self.cortar = code, body, cortar

    def close(self):
        pass

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def iter_content(self, n):
        yield self.body[: len(self.body) // 2]
        if self.cortar:
            raise requests.ConnectionError("se cayó el internet")
        yield self.body[len(self.body) // 2:]


def _zoom_falso(monkeypatch):
    llamadas = []

    def request(metodo, url, headers=None, **kw):
        rng = (headers or {}).get("Range")
        llamadas.append(rng)
        if len(llamadas) == 1:
            return Resp(200, DATA, cortar=True)
        ini = int(rng.split("=")[1][:-1]) if rng else 0
        return Resp(206 if rng else 200, DATA[ini:])

    monkeypatch.setattr(requests, "request", request)
    return llamadas


def test_descarga_cortada_se_retoma_con_range(monkeypatch, tmp_path):
    llamadas = _zoom_falso(monkeypatch)
    nube.zoom_descargar(["tok"], ARCHIVO, tmp_path / "c")
    assert (tmp_path / "c" / "video.mp4").read_bytes() == DATA
    assert not (tmp_path / "c" / "video.mp4.part").exists()
    assert llamadas == [None, f"bytes={len(DATA) // 2}-"]


def test_part_completo_se_renombra_sin_llamar_a_zoom(monkeypatch, tmp_path):
    llamadas = _zoom_falso(monkeypatch)
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "video.mp4.part").write_bytes(DATA)
    nube.zoom_descargar(["tok"], ARCHIVO, tmp_path / "c")
    assert (tmp_path / "c" / "video.mp4").exists() and not llamadas


def test_token_vencido_se_renueva_una_vez(monkeypatch):
    codigos = iter([401, 200])
    monkeypatch.setattr(requests, "request", lambda *a, **k: Resp(next(codigos), b""))
    monkeypatch.setattr(nube, "zoom_token", lambda: "nuevo")
    token = ["viejo"]
    assert nube.zoom_pedir("GET", "https://api.zoom.us/v2/x", token).status_code == 200
    assert token == ["nuevo"]


def test_404_solo_cuenta_como_borrada_con_codigo_3301(monkeypatch):
    class R404(Resp):
        def __init__(self, codigo):
            super().__init__(404, b"")
            self.codigo = codigo

        def json(self):
            return {"code": self.codigo}

    monkeypatch.setattr(nube, "zoom_pedir", lambda *a, **k: R404(3301))
    nube.zoom_papelera(["tok"], "abc==")   # no falla
    monkeypatch.setattr(nube, "zoom_pedir", lambda *a, **k: R404(1001))
    try:
        nube.zoom_papelera(["tok"], "abc==")
        raise AssertionError("un 404 distinto de 3301 debe fallar")
    except requests.HTTPError:
        pass

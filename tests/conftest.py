"""Carga el script con tests/config_pruebas.json y prepara videos de prueba con ffmpeg (sin red)."""
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
os.environ["GRABACIONES_CONFIG"] = str(RAIZ / "tests" / "config_pruebas.json")

sys.path.insert(0, str(RAIZ))
from grabaciones import base, google_api, nube, publicar  # noqa: E402

# send2trash simulado: borra de verdad la carpeta temporal de la prueba
_fake = types.ModuleType("send2trash")
_fake.send2trash = lambda p: shutil.rmtree(p)
sys.modules["send2trash"] = _fake


def _video(destino: Path, segundos: int) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size=160x120:rate=5:duration={segundos}",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(destino)], check=True)
    return destino


@pytest.fixture(scope="session")
def videos(tmp_path_factory):
    d = tmp_path_factory.mktemp("videos")
    return {"largo": _video(d / "v11.mp4", 11 * 60), "corto": _video(d / "v3.mp4", 3 * 60)}


class GoogleFalso:
    """Drive, Classroom y Gmail en memoria."""

    def __init__(self):
        self.mats, self.files, self.correos = {}, {}, []

    def buscar(self, n):
        return [{"id": k, "md5Checksum": v[1]} for k, v in self.files.items() if v[0] == n]

    def subir(self, p, n):
        k = f"f{len(self.files)}"
        self.files[k] = (n, hashlib.md5(p.read_bytes()).hexdigest())
        return {"id": k}

    def md5_drive(self, k):
        return self.files[k][1]

    def borrar(self, k):
        self.files.pop(k)

    def tema(self):
        return "T"

    def material_por_titulo(self, t, desde=None):
        return next((x for x in self.mats.values() if x["title"] == t), None)

    def crear_material(self, t, ids):
        k = f"m{len(self.mats)}"
        self.mats[k] = {"id": k, "title": t, "state": "PUBLISHED", "topicId": "T",
                        "materials": [{"driveFile": {"driveFile": {"id": i}}} for i in ids]}
        return self.mats[k]

    def leer_material(self, k):
        return self.mats.get(k)

    def correo(self, asunto, cuerpo):
        self.correos.append(asunto)

    @property
    def subidos(self):
        return sorted(n for n, _ in self.files.values())


def utc(local: dt.datetime) -> str:
    """Hora local (UTC-5) a ISO UTC como la devuelve Zoom."""
    return (local + dt.timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def zoom(monkeypatch, tmp_path, videos):
    """Zoom y Google simulados. zoom.correr(reuniones, ahora, ...) hace las pasadas y devuelve el resultado."""
    if dt.datetime(2026, 1, 1).astimezone().utcoffset() != dt.timedelta(hours=-5):
        if os.environ.get("CI"):
            pytest.fail("CI debe correr con la zona horaria UTC-5 (tzutil)")
        pytest.skip("las pruebas asumen la zona horaria UTC-5")

    class Zoom:
        def archivo(self, fid, ini, minutos, vista="shared_screen_with_speaker_view", status="completed", corto=False):
            src = videos["corto" if corto else "largo"]
            return {"id": fid, "file_type": "MP4", "recording_type": vista, "status": status, "_src": src,
                    "recording_start": utc(ini), "recording_end": utc(ini + dt.timedelta(minutes=minutos)),
                    "file_size": src.stat().st_size, "download_url": "https://zoom.us/rec/download/x"}

        def reunion(self, uuid, ini, archivos, tema="Clase"):
            return {"uuid": uuid, "topic": tema, "start_time": utc(ini), "recording_files": archivos}

        def correr(self, reuniones, ahora, pasadas=1, token_err=False, papelera_err=0, marcar=None,
                   semilla=None, preparar=None, bajar_err=None):
            zd = tmp_path / "Zoom"
            zd.mkdir()
            monkeypatch.setattr(base, "ESTADO_RUTA", tmp_path / "estado.json")
            if semilla:
                base.ESTADO_RUTA.write_text(json.dumps(semilla), encoding="utf-8")
            if preparar:
                preparar(zd)
            g = GoogleFalso()
            r = types.SimpleNamespace(g=g, papelera=[], bajadas=[], zoom_dir=zd)
            err = {"n": papelera_err}

            def token():
                if token_err:
                    raise nube.ZoomSinPermiso("401 invalid client")
                return "tok"

            def bajar(t, f, d):
                if bajar_err:
                    raise bajar_err
                d.mkdir(parents=True, exist_ok=True)
                shutil.copy(f["_src"], d / "video.mp4")
                r.bajadas.append(f["id"])
                fin = nube.hora_local(f["recording_end"]).timestamp()
                os.utime(d / "video.mp4", (fin, fin))

            def papelera(t, u):
                if err["n"] > 0:
                    err["n"] -= 1
                    raise RuntimeError("500")
                r.papelera.append(u)

            monkeypatch.setattr(google_api, "Google", lambda c: g)
            monkeypatch.setattr(google_api, "credenciales", lambda: None)
            monkeypatch.setattr(nube, "zoom_token", token)
            monkeypatch.setattr(nube, "zoom_listar", lambda t, a: [x for x in reuniones if x["uuid"] not in r.papelera])
            monkeypatch.setattr(nube, "zoom_descargar", bajar)
            monkeypatch.setattr(nube, "zoom_papelera", papelera)
            for i in range(pasadas):
                publicar.pasada(False, ahora + dt.timedelta(minutes=10 * i), zd, marcar)
            r.estado = base.cargar_estado()
            r.titulos = [x["title"] for x in g.mats.values()]
            return r

    return Zoom()

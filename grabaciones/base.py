"""Configuración, rutas, constantes, excepciones y estado compartidos."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def cargar_config() -> tuple[dict, str | None]:
    """(config, error). Un error no se lanza al importar: main() lo registra y avisa."""
    ruta = Path(os.environ.get("GRABACIONES_CONFIG", RAIZ / "config.json"))
    try:
        return json.loads(ruta.read_text(encoding="utf-8")), None
    except (OSError, ValueError) as ex:
        return {}, f"no se pudo leer la configuración {ruta}: {ex}"


CONFIG, CONFIG_ERROR = cargar_config()


def validar_config(config: dict, con_nube: bool) -> list[str]:
    """Problemas de la configuración que impedirían una pasada; se revisan al arrancar."""
    problemas = []
    for k in ("carpeta_zoom", "carpeta_drive", "curso", "tema", "correo_avisos"):
        v = config.get(k)
        if not isinstance(v, str) or not v.strip() or "<" in v:
            problemas.append(f"{k}: falta o sigue con el valor de ejemplo")
    horario = config.get("horario_clases")
    if not isinstance(horario, list) or not horario:
        problemas.append("horario_clases: falta o está vacío")
    else:
        for i, v in enumerate(horario):
            try:
                dt.time.fromisoformat(v["desde"])
                dt.time.fromisoformat(v["hasta"])
                if not v["dias"] or not all(isinstance(d, int) and 0 <= d <= 6 for d in v["dias"]):
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                problemas.append(f"horario_clases[{i}]: necesita dias (0 = lunes ... 6 = domingo), desde y hasta (HH:MM)")
    if con_nube:
        try:
            dt.date.fromisoformat(str(config.get("nube_desde", "")))
        except ValueError:
            problemas.append("nube_desde: hace falta una fecha AAAA-MM-DD porque existe secretos/zoom.json")
    return problemas
REGISTRO = RAIZ / "registro.log"
ESTADO_RUTA = RAIZ / "estado.json"
SECRETOS = RAIZ / "secretos"
TOKEN = SECRETOS / "token.json"
CLIENTE = SECRETOS / "cliente_oauth.json"

ALCANCES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/classroom.courseworkmaterials",
    "https://www.googleapis.com/auth/classroom.topics.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]

MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
         "Septiembre", "Octubre", "Noviembre", "Diciembre"]
RE_CARPETA = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2})\.(\d{2})\.(\d{2})")

MIN_ESTABLE = dt.timedelta(minutes=2)          # H1
ESPERA_RELANZAR = dt.timedelta(minutes=30)     # H2
TMP_ABANDONADO = dt.timedelta(hours=3)         # H2: .tmp quieto 3 h aunque Zoom siga abierto
MAX_RELANZAR = 2                               # H2
DURACION_MINIMA = 10 * 60                      # H3, segundos
CORTE_SABADO = dt.time(23, 0)                  # H3
HORA_TARDE = 13                                # H3: sábado, lo que empieza desde las 13:00 es «Tarde»
MAX_FALLOS = 3                                 # H4 y H5

log = logging.getLogger("grabaciones")


class PermisoVencido(Exception):
    pass


class SinInternet(Exception):
    pass


# ---------------------------------------------------------------- estado

def cargar_estado() -> dict:
    estado = {"carpetas": {}, "clases": {}, "avisos": []}
    if ESTADO_RUTA.exists():
        leido = json.loads(ESTADO_RUTA.read_text(encoding="utf-8"))
        if not isinstance(leido, dict):
            raise ValueError("estado.json no tiene un objeto JSON")
        estado.update(leido)
    return estado


def guardar_estado(estado: dict) -> None:
    tmp = ESTADO_RUTA.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(estado, ensure_ascii=False, indent=2))
        f.flush()
        os.fsync(f.fileno())   # que un apagón no deje un estado.json vacío
    tmp.replace(ESTADO_RUTA)


SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def ejecutar(cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace", creationflags=SIN_VENTANA)
    except (subprocess.SubprocessError, OSError):
        return None


def mtime(p: Path) -> dt.datetime:
    return dt.datetime.fromtimestamp(p.stat().st_mtime)


def ahora_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")

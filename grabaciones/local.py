"""Análisis de las carpetas locales de Zoom (H1, H2)."""
from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass, field
from pathlib import Path

from .base import (
    CONFIG,
    DURACION_MINIMA,
    ESPERA_RELANZAR,
    MAX_RELANZAR,
    MIN_ESTABLE,
    RE_CARPETA,
    TMP_ABANDONADO,
    ejecutar,
    log,
    mtime,
)

# ---------------------------------------------------------------- análisis local (H1, H2)

@dataclass
class Carpeta:
    ruta: Path
    inicio: dt.datetime
    situacion: str = ""   # convirtiendo|sin_convertir|relanzar|lista|corta|corrupta|fuera_horario|vacia
    mp4: list[Path] = field(default_factory=list)
    duracion: float = 0.0
    detalle: str = ""

    @property
    def fecha(self) -> dt.date:
        return self.inicio.date()



def video_valido(ruta: Path) -> float | None:
    """Duración en segundos si el MP4 se lee entero; None si está dañado o cortado."""
    r = ejecutar(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(ruta)], 120)
    if r is None or r.returncode != 0 or r.stderr.strip():
        return None
    try:
        dur = float(r.stdout.strip())
    except ValueError:
        return None
    if dur <= 0:
        return None
    # Un MP4 cortado puede reportar la duración completa: se decodifica el final para comprobarlo.
    r = ejecutar(["ffmpeg", "-v", "error", "-sseof", "-15", "-i", str(ruta), "-f", "null", "-"], 300)
    if r is None or r.returncode != 0 or r.stderr.strip():
        return None
    return dur


def zoom_abierto() -> bool:
    r = ejecutar(["tasklist", "/FI", "IMAGENAME eq Zoom.exe", "/NH"], 30)
    return bool(r and "zoom.exe" in r.stdout.lower())


def en_horario(inicio: dt.datetime) -> bool:
    """Solo se publican grabaciones que empiezan dentro del horario de clases (config.json)."""
    for v in CONFIG["horario_clases"]:
        if inicio.weekday() in v["dias"]:
            desde = dt.time.fromisoformat(v["desde"])
            hasta = dt.time.fromisoformat(v["hasta"])
            if desde <= inicio.time() <= hasta:
                return True
    return False


def analizar(ruta: Path, ahora: dt.datetime, estado: dict) -> Carpeta | None:
    m = RE_CARPETA.match(ruta.name)
    if not m:
        return None
    c = Carpeta(ruta, dt.datetime(*map(int, m.groups())))
    archivos = [p for p in ruta.iterdir() if p.is_file()]
    tmps = [p for p in archivos if p.suffix.lower() == ".tmp"]
    zooms = [p for p in archivos if p.suffix.lower() == ".zoom"]
    mp4s = sorted(p for p in archivos if p.suffix.lower() == ".mp4")
    if not archivos:
        c.situacion, c.detalle = "vacia", "carpeta vacía"
        return c
    reciente = max(mtime(p) for p in archivos)
    reg = estado["carpetas"].get(ruta.name, {})

    if tmps:
        quieto = ahora - max(mtime(p) for p in tmps)
        atascado = quieto >= TMP_ABANDONADO or (quieto >= ESPERA_RELANZAR and not zoom_abierto())
        if not atascado:
            c.situacion, c.detalle = "convirtiendo", "Zoom está convirtiendo (hay .tmp)"
            return c
        if not zooms:   # .tmp viejo sin .zoom: lo que haya de MP4 no es confiable
            c.situacion, c.detalle = "corrupta", "la conversión quedó a medias (.tmp viejo) y no queda el .zoom original"
            return c
    duraciones = None
    if zooms and mp4s and not tmps and ahora - reciente >= MIN_ESTABLE and \
            min(mtime(p) for p in mp4s) > max(mtime(p) for p in zooms):
        # Un .zoom que sobró de una conversión que sí terminó: el MP4 es posterior y se lee entero.
        duraciones = [video_valido(p) for p in mp4s]
        if None in duraciones:
            duraciones = None
    if zooms and duraciones is None:
        intentos = reg.get("relanzados", 0)
        ultimo = dt.datetime.fromisoformat(reg["ultimo_relanzamiento"]) if reg.get("ultimo_relanzamiento") else None
        if ahora - reciente < ESPERA_RELANZAR or (ultimo and ahora - ultimo < ESPERA_RELANZAR):
            c.situacion, c.detalle = "sin_convertir", "hay .zoom sin convertir; se espera a Zoom"
        elif intentos < MAX_RELANZAR:
            c.situacion, c.detalle = "relanzar", f"conversión a medias; relanzar (intento {intentos + 1} de {MAX_RELANZAR})"
        else:
            c.situacion, c.detalle = "corrupta", f"no se pudo convertir tras {MAX_RELANZAR} intentos"
        return c
    if not mp4s:
        c.situacion, c.detalle = "vacia", "sin video ni .zoom"
        return c
    if ahora - reciente < MIN_ESTABLE:
        c.situacion, c.detalle = "convirtiendo", "un archivo cambió hace menos de 2 min"
        return c
    if duraciones is None:
        duraciones = []
        for p in mp4s:
            d = video_valido(p)
            if d is None:
                c.situacion, c.detalle = "corrupta", f"{p.name} está dañado o cortado y no queda el .zoom original"
                return c
            duraciones.append(d)
    total = sum(duraciones)
    c.mp4, c.duracion = mp4s, total
    if total < DURACION_MINIMA:
        c.situacion, c.detalle = "corta", f"dura {total / 60:.1f} min (< 10): parece prueba"
    elif not en_horario(c.inicio):
        c.situacion, c.detalle = "fuera_horario", f"empezó {c.inicio:%a %H:%M}, fuera del horario de clases"
    else:
        c.situacion, c.detalle = "lista", f"{len(mp4s)} MP4, {total / 60:.0f} min"
    return c



def relanzar(c: Carpeta, estado: dict, ahora: dt.datetime) -> None:
    reg = estado["carpetas"].setdefault(c.ruta.name, {})
    reg["relanzados"] = reg.get("relanzados", 0) + 1
    reg["ultimo_relanzamiento"] = ahora.isoformat()
    zooms = sorted(c.ruta.glob("*.zoom"))
    log.info("  relanzando conversión de %s (intento %d)", c.ruta.name, reg["relanzados"])
    if zooms:
        os.startfile(str(zooms[0]))   # lo mismo que el doble clic

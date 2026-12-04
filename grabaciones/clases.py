"""Agrupa las carpetas listas en clases y les pone título (H3)."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

from .base import CORTE_SABADO, HORA_TARDE, MESES
from .local import Carpeta

# ---------------------------------------------------------------- agrupar por clase (H3)

def titulo_clase(fecha: dt.date) -> str:
    return f"Clase {fecha.day} {MESES[fecha.month - 1]}"


def es_sabado(fecha: dt.date) -> bool:
    return fecha.weekday() == 5


@dataclass
class Clase:
    fecha: dt.date
    carpetas: list[Carpeta]
    videos: list[tuple[Path, str]] = field(default_factory=list)   # (mp4 local, nombre propuesto en Drive)
    publicar: bool = False
    motivo: str = ""

    @property
    def titulo(self) -> str:
        return titulo_clase(self.fecha)

    @property
    def clave(self) -> str:
        return self.fecha.isoformat()


def nombrar(titulo: str, piezas: list[Path], sufijo: str = "") -> list[tuple[Path, str]]:
    base = f"{titulo} {sufijo}".strip()
    if len(piezas) == 1:
        return [(piezas[0], f"{base}.mp4")]
    return [(p, f"{base} (parte {i}).mp4") for i, p in enumerate(piezas, 1)]


def agrupar(carpetas: list[Carpeta], ahora: dt.datetime, estado: dict) -> list[Clase]:
    por_fecha: dict[dt.date, list[Carpeta]] = {}
    for c in carpetas:
        por_fecha.setdefault(c.fecha, []).append(c)
    clases = []
    for fecha, grupo in sorted(por_fecha.items()):
        grupo.sort(key=lambda c: c.inicio)
        listas = [c for c in grupo if c.situacion == "lista"]
        pend = [c for c in grupo if c.situacion in ("convirtiendo", "sin_convertir", "relanzar")]
        if not listas:
            continue
        cl = Clase(fecha, listas)
        ya_publicada = bool(estado["clases"].get(cl.clave, {}).get("materiales"))
        if es_sabado(fecha):
            man = [p for c in listas if c.inicio.hour < HORA_TARDE for p in c.mp4]
            tar = [p for c in listas if c.inicio.hour >= HORA_TARDE for p in c.mp4]
            cl.videos = nombrar(cl.titulo, man, "Mañana") + nombrar(cl.titulo, tar, "Tarde")
            corte = dt.datetime.combine(fecha, CORTE_SABADO)
            if pend:
                cl.motivo = "espera: hay grabaciones de ese día convirtiéndose"
            elif ya_publicada:
                cl.publicar, cl.motivo = True, "parte nueva de un sábado ya publicado"
            elif man and tar:
                cl.publicar, cl.motivo = True, "sábado con mañana y tarde"
            elif ahora >= corte:
                cl.publicar, cl.motivo = True, "sábado con una sola parte (pasó el corte de las 23:00)"
            else:
                cl.motivo = "sábado: espera la otra parte hasta las 23:00"
        else:
            cl.videos = nombrar(cl.titulo, [p for c in listas for p in c.mp4])
            if pend:
                cl.motivo = "espera: hay grabaciones de ese día convirtiéndose"
            else:
                cl.publicar, cl.motivo = True, "clase entre semana"
        clases.append(cl)
    return clases



def titulo_extra(cl: Clase, e: dict, nombres_nuevos: list[str]) -> str:
    """Título para una parte que llega cuando la clase ya tiene publicación (H3)."""
    if es_sabado(cl.fecha) and all(" Tarde" in n for n in nombres_nuevos):
        base = f"{cl.titulo} Tarde"
    elif es_sabado(cl.fecha) and all(" Mañana" in n for n in nombres_nuevos):
        base = f"{cl.titulo} Mañana"
    elif len(nombres_nuevos) == 1:
        base = nombres_nuevos[0][:-4]          # p. ej. «Clase 18 Noviembre (parte 3)»
    else:
        base = f"{cl.titulo} (continuación)"
    usados = {x["titulo"] for x in e["materiales"].values()}
    titulo, k = base, 2
    while titulo in usados:
        titulo, k = f"{base} ({k})", k + 1
    return titulo

"""Avisos por correo, uno por clave, con aviso de Windows como respaldo (H7)."""
from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

from .base import CONFIG, SIN_VENTANA, PermisoVencido, log

if TYPE_CHECKING:
    from .google_api import Google


def avisar(g: Google | None, estado: dict, clave: str, asunto: str, cuerpo: str) -> None:
    """Un aviso por clave: no repite el mismo correo en cada pasada."""
    if clave in estado["avisos"]:
        return
    log.warning("AVISO: %s | %s", asunto, cuerpo)
    try:
        if g is None:
            raise PermisoVencido("sin conexión a Google")
        g.correo(f"{CONFIG.get('prefijo_asunto', '[Grabaciones]')} {asunto}", cuerpo)
    except Exception as e:  # el correo depende del mismo permiso: plan B, aviso de Windows
        log.error("no se pudo enviar el correo (%s); aviso en Windows", e)
        aviso_windows(asunto, cuerpo)
    estado["avisos"].append(clave)


def olvidar_aviso(estado: dict, clave: str) -> None:
    if clave in estado["avisos"]:
        estado["avisos"].remove(clave)
    if pendientes := estado.get("pendientes"):   # en el sitio: la pasada tiene una referencia a la lista
        pendientes[:] = [p for p in pendientes if p[0] != clave]


def aviso_windows(titulo: str, texto: str) -> None:
    # El texto va por variables de entorno: así ninguna comilla rompe el comando de PowerShell.
    env = dict(os.environ, AVISO_TITULO=titulo[:60], AVISO_TEXTO=texto[:250])
    ps = ("Add-Type -AssemblyName System.Windows.Forms;"
          "$n=New-Object System.Windows.Forms.NotifyIcon;$n.Icon=[System.Drawing.SystemIcons]::Warning;"
          "$n.Visible=$true;$n.ShowBalloonTip(30000,$env:AVISO_TITULO,$env:AVISO_TEXTO,'Warning');"
          "Start-Sleep 30;$n.Dispose()")
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                         env=env, creationflags=SIN_VENTANA)
    except OSError as e:
        log.error("tampoco se pudo mostrar el aviso de Windows: %s", e)

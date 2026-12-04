"""Publica en Google Classroom las grabaciones de clase de Zoom (locales y de la nube).

Uso:
  python publicar_grabaciones.py --ensayo        muestra qué haría, sin subir, publicar ni borrar
  python publicar_grabaciones.py --autorizar     abre Google para dar el permiso (una vez)
  python publicar_grabaciones.py                 una pasada real (la corre la tarea programada)
  python publicar_grabaciones.py --help         todas las opciones

Historias y criterios: docs/decisiones.md.
"""
import os
import sys
from pathlib import Path

# La tarea programada corre este archivo directamente: el paquete está a su lado.
sys.path.insert(0, str(Path(__file__).resolve().parent))

# --config se lee antes de importar el paquete, que carga la configuración al importarse.
for i, arg in enumerate(sys.argv):
    if arg == "--config" and i + 1 < len(sys.argv):
        os.environ["GRABACIONES_CONFIG"] = sys.argv[i + 1]
    elif arg.startswith("--config="):
        os.environ["GRABACIONES_CONFIG"] = arg.split("=", 1)[1]

from grabaciones.publicar import main  # noqa: E402

if __name__ == "__main__":
    main()

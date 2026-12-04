"""Pasada completa: nube, análisis local, publicación, limpieza y avisos."""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import google_api, nube
from .avisos import avisar, aviso_windows, olvidar_aviso
from .base import (
    CONFIG,
    CONFIG_ERROR,
    MAX_FALLOS,
    RAIZ,
    REGISTRO,
    TOKEN,
    PermisoVencido,
    SinInternet,
    cargar_estado,
    guardar_estado,
    log,
    validar_config,
)
from .clases import Clase, agrupar, es_sabado, titulo_clase, titulo_extra
from .google_api import es_error_de_permiso, ids_material, md5_local
from .local import analizar, relanzar

# ---------------------------------------------------------------- pasada real

def procesar_clase(g: google_api.Google, cl: Clase, estado: dict) -> None:
    e = estado["clases"].setdefault(cl.clave, {})
    e.setdefault("titulo", cl.titulo)
    e.setdefault("videos", {})
    e.setdefault("materiales", {})
    if e.get("manual") or e.get("borrado"):
        return

    # 0. ¿Ya estaba publicada a mano? Entonces no se toca nada (H5).
    if not e["materiales"]:
        m = g.material_por_titulo(cl.titulo, cl.fecha)
        nuestros = {v["drive_id"] for v in e["videos"].values()}
        if m and not (ids_material(m) & nuestros):
            e["manual"] = True
            avisar(g, estado, f"manual:{cl.clave}", f"{cl.titulo} ya estaba en Classroom",
                   f"Ya había una publicación «{cl.titulo}» en el tema de grabaciones que no hizo el script. "
                   f"No se subió, publicó ni borró nada. Videos en local:\n" +
                   "\n".join(str(p) for p, _ in cl.videos))
            return
        if m:   # la creó el script en una pasada que se cortó antes de guardar el estado
            e["materiales"][m["id"]] = {"titulo": m["title"], "ids": sorted(ids_material(m))}

    # 1. Subir lo que falte, sin repetir nombres en Drive (H4)
    usados = {v["nombre"] for v in e["videos"].values()}
    tardia = bool(e["materiales"]) and not es_sabado(cl.fecha)
    try:
        for local, propuesto in cl.videos:
            previo_e = e["videos"].get(str(local), {})
            if previo_e.get("verificado"):
                continue
            if previo_e.get("drive_id"):   # se subió, pero Drive no había dado la huella
                remoto = g.md5_drive(previo_e["drive_id"])
                if remoto is None:
                    raise RuntimeError(f"Drive aún no reporta la huella de {previo_e['nombre']}")
                if remoto == md5_local(local, estado):
                    previo_e["verificado"] = True
                    guardar_estado(estado)
                    continue
                g.borrar(previo_e["drive_id"])
                del e["videos"][str(local)]
                usados = {v["nombre"] for v in e["videos"].values()}
            if tardia:   # entre semana, la numeración sigue la de los videos ya publicados
                propuesto = f"{cl.titulo} (parte {len(usados) + 1}).mp4"
            nombre, k = propuesto, 2
            while nombre in usados:
                nombre, k = f"{propuesto[:-4]} (parte {k}).mp4", k + 1
            md5 = md5_local(local, estado)
            previo = [f for f in g.buscar(nombre) if f.get("md5Checksum") == md5]
            if previo:
                fid = previo[0]["id"]
                log.info("  ya estaba en Drive: %s", nombre)
            else:
                log.info("  subiendo %s (%.0f MB)", nombre, local.stat().st_size / 2**20)
                fid = g.subir(local, nombre)["id"]
                remoto = g.md5_drive(fid)
                if remoto is None:   # se guarda sin verificar y la próxima pasada lo revisa por id
                    e["videos"][str(local)] = {"nombre": nombre, "drive_id": fid, "verificado": False}
                    guardar_estado(estado)
                    raise RuntimeError(f"Drive aún no reporta la huella de {nombre}; se verifica en la próxima pasada")
                if remoto != md5:
                    g.borrar(fid)
                    raise RuntimeError(f"la huella de {nombre} en Drive no coincide con la local")
            e["videos"][str(local)] = {"nombre": nombre, "drive_id": fid, "verificado": True}
            usados.add(nombre)
            guardar_estado(estado)
        e["fallos_subida"] = 0
        olvidar_aviso(estado, f"fallo_subida:{cl.clave}")
    except Exception as ex:
        if es_error_de_permiso(ex):
            raise PermisoVencido(str(ex)) from ex
        e["fallos_subida"] = e.get("fallos_subida", 0) + 1
        log.error("  falló subir «%s» (%d): %s", cl.titulo, e["fallos_subida"], ex)
        if e["fallos_subida"] >= MAX_FALLOS:
            lleno = "storageQuotaExceeded" in str(ex)
            avisar(g, estado, f"fallo_subida:{cl.clave}", f"No se pudo subir {cl.titulo} a Drive",
                   ("El Drive está lleno: hay que liberar espacio.\n\n" if lleno else "") +
                   f"Falló {e['fallos_subida']} veces. Último error:\n{str(ex)[:300]}\n\n"
                   "Nada se borró en local; el script sigue reintentando.")
        guardar_estado(estado)
        return

    # 2. Publicar lo que no esté en ninguna publicación del script (H5)
    try:
        publicados = {i for x in e["materiales"].values() for i in x["ids"]}
        publicados |= set(e.get("apartados", []))
        nuevos = [(e["videos"][str(p)]["drive_id"], e["videos"][str(p)]["nombre"]) for p, _ in cl.videos
                  if e["videos"][str(p)]["drive_id"] not in publicados]
        if nuevos:
            ids = [i for i, _ in nuevos]
            titulo = cl.titulo if not e["materiales"] else titulo_extra(cl, e, [n for _, n in nuevos])
            m = g.material_por_titulo(titulo, cl.fecha)
            if m and not set(ids) <= ids_material(m):
                # Ya hay una publicación con ese título que no hizo el script: no se duplica (H5).
                # Esos videos se apartan; lo ya publicado se sigue verificando y limpiando.
                e.setdefault("apartados", []).extend(i for i in ids if i not in e.get("apartados", []))
                guardar_estado(estado)
                avisar(g, estado, f"manual:{cl.clave}:{titulo}", f"{titulo} ya estaba en Classroom",
                       f"Ya había una publicación «{titulo}» que no hizo el script, así que no se creó otra. "
                       "Estos videos quedaron en Drive y sus carpetas no se borran en local:\n" +
                       "\n".join(n for _, n in nuevos))
            else:
                mat = m or g.crear_material(titulo, ids)   # m: la creó el script en una pasada que se cortó
                e["materiales"][mat["id"]] = {"titulo": titulo, "ids": ids}
                guardar_estado(estado)
                log.info("  publicado «%s»", titulo)

        # 3. Verificar cada publicación: publicada, en el tema y con todos sus videos
        for mid, info in list(e["materiales"].items()):
            m2 = g.leer_material(mid)
            if m2 is None:
                e["borrado"] = True
                avisar(g, estado, f"borrado:{mid}", f"Se borró la publicación «{info['titulo']}»",
                       "Alguien la borró de Classroom. El script no la vuelve a crear ni borra nada en local; "
                       "si fue un error, restáurala desde la papelera de Classroom o vuelve a publicarla a mano.")
                return
            faltan = set(info["ids"]) - ids_material(m2)
            if m2.get("state") != "PUBLISHED" or m2.get("topicId") != g.tema() or faltan:
                raise RuntimeError(f"«{info['titulo']}» está en estado {m2.get('state')}, en otro tema "
                                   f"o le faltan {len(faltan)} videos")
        e["fallos"] = 0
        olvidar_aviso(estado, f"fallo:{cl.clave}")
    except PermisoVencido:
        raise
    except Exception as ex:
        if es_error_de_permiso(ex):
            raise PermisoVencido(str(ex)) from ex
        e["fallos"] = e.get("fallos", 0) + 1
        guardar_estado(estado)
        log.error("  falló publicar «%s» (%d): %s", cl.titulo, e["fallos"], ex)
        if e["fallos"] >= MAX_FALLOS:
            avisar(g, estado, f"fallo:{cl.clave}", f"No se pudo publicar {cl.titulo}",
                   f"Falló {e['fallos']} veces. Último error:\n{str(ex)[:300]}\n\nLos videos ya están en Drive y nada "
                   "se borró en local; el script sigue reintentando.")
        return

    # 4. Avisar cada publicación nueva
    for mid, info in e["materiales"].items():
        nombres = [v["nombre"] for v in e["videos"].values() if v["drive_id"] in info["ids"]]
        extra = ""
        if es_sabado(cl.fecha) and info["titulo"] == cl.titulo and len({("Tarde" in n) for n in nombres}) == 1:
            falta = "Mañana" if "Tarde" in nombres[0] else "Tarde"
            extra = (f"\n\nOjo: a las 23:00 solo había una parte. La de la {falta} no llegó; "
                     f"si aparece después, se publica aparte como «{cl.titulo} {falta}».")
        avisar(g, estado, f"ok:{mid}", f"{info['titulo']} publicada", "Videos: " + ", ".join(nombres) + extra)

    # 5. Limpiar: solo carpetas cuyos videos están todos en Drive y en una publicación verificada (H6)
    from send2trash import send2trash
    publicados = {i for x in e["materiales"].values() for i in x["ids"]}
    for c in cl.carpetas:
        listos = all(e["videos"].get(str(p), {}).get("verificado") and
                     e["videos"][str(p)]["drive_id"] in publicados for p in c.mp4)
        if listos and c.ruta.exists():
            send2trash(str(c.ruta))
            e.setdefault("limpiadas", []).append(c.ruta.name)
            log.info("  a la papelera de Windows: %s", c.ruta.name)
    guardar_estado(estado)


AVISO_LOCAL = {"corrupta": "corrupta", "corta": "corta", "fuera_horario": "fuera"}


def aviso_windows_una_vez(titulo: str, texto: str) -> None:
    """Para fallos que impiden leer estado.json o la configuración: no repetir el aviso cada 10 minutos."""
    marca = RAIZ / ".ultimo_aviso"
    clave = f"{titulo}\n{texto}"
    try:
        if marca.read_text(encoding="utf-8") == clave:
            return
    except OSError:
        pass
    aviso_windows(titulo, texto)
    try:
        marca.write_text(clave, encoding="utf-8")
    except OSError:
        pass


def pasada(ensayo: bool, ahora: dt.datetime, zoom_dir: Path, marcar: str | None = None) -> None:
    try:
        estado = cargar_estado()
    except (OSError, ValueError, TypeError) as ex:
        log.error("no se pudo leer estado.json: %s", ex)
        aviso_windows_una_vez("Grabaciones: estado.json dañado",
                              f"{ex}. No se hizo nada para no repetir publicaciones; restaura o revisa estado.json.")
        return
    g = None
    try:
        if not zoom_dir.is_dir():
            raise RuntimeError(f"no existe la carpeta de Zoom {zoom_dir}")
        # Nube de Zoom primero: lo que baje entra en esta misma pasada. Si falla, lo local sigue igual.
        token, avisos_nube = None, []
        try:
            token, avisos_nube = nube.sincronizar_nube(estado, ahora, ensayo, zoom_dir, marcar)
        except SinInternet as ex:
            log.warning("nube de Zoom sin conexión (%s); se reintenta en la próxima pasada", ex)
        except Exception as ex:
            log.exception("  error con la nube de Zoom: %s", ex)
            avisos_nube.append((f"error_nube:{ahora:%Y-%m-%d}", "Error con la nube de Zoom",
                                f"{type(ex).__name__}: {ex}\n\nLo local sigue igual; se reintenta en la próxima "
                                f"pasada. Detalle en {REGISTRO}."))
        # Los avisos de la nube se guardan hasta poder mandarlos: la nube ya marcó esas grabaciones
        # en el estado y no los vuelve a generar.
        pendientes = estado.setdefault("pendientes", [])
        for aviso in avisos_nube:
            if aviso[0] not in estado["avisos"] and all(p[0] != aviso[0] for p in pendientes):
                pendientes.append(list(aviso))
        carpetas = []
        bajadas = {a.get("carpeta") for x in estado.get("nube", {}).values() for a in x.get("archivos", {}).values()}
        for p in sorted(zoom_dir.iterdir()):
            if p.is_dir() and p.name.endswith("(nube)") and p.name not in bajadas:
                log.warning("  %s no está registrada como bajada de la nube; no se publica", p.name)
            elif p.is_dir():
                try:
                    if (c := analizar(p, ahora, estado)):
                        carpetas.append(c)
                except FileNotFoundError:   # Zoom movió un archivo mientras se revisaba
                    log.info("  %s cambió durante la revisión; se mira en la próxima pasada", p.name)
        clases = agrupar(carpetas, ahora, estado)

        resumen = "; ".join(f"{c.ruta.name[:19]}={c.situacion}" for c in carpetas) or "sin grabaciones"
        log.info("pasada%s: %s", " (ensayo)" if ensayo else "", resumen)
        print(f"\n== {zoom_dir}  ({ahora:%Y-%m-%d %H:%M})")
        for c in carpetas:
            print(f"  [{c.situacion:13}] {c.ruta.name}: {c.detalle}")
        print()
        for cl in clases:
            print(f"  {'PUBLICAR' if cl.publicar else 'esperar '} «{cl.titulo}» ({cl.motivo})")
            for p, n in cl.videos:
                print(f"      {p.parent.name}\\{p.name}  ->  Drive: {n}")
        if ensayo:
            print("\n(ensayo: no se subió, publicó ni borró nada)")
            return

        # Pasada vacía: no se conecta a Google ni gasta nada.
        hay_trabajo = any(cl.publicar for cl in clases) or any(c.situacion == "relanzar" for c in carpetas) or any(
            c.situacion in AVISO_LOCAL and f"{AVISO_LOCAL[c.situacion]}:{c.ruta.name}" not in estado["avisos"]
            for c in carpetas) or bool(pendientes) or any(
            not e.get("papelera") and nube.listo_para_papelera(e, estado) for e in estado.get("nube", {}).values())
        if not hay_trabajo:
            return

        g = google_api.Google(google_api.credenciales())
        olvidar_aviso(estado, "permiso")
        for aviso in list(pendientes):
            avisar(g, estado, *aviso)
            pendientes.remove(aviso)
        convirtiendo = any(x.situacion == "convirtiendo" for x in carpetas)
        for c in carpetas:
            if c.situacion == "relanzar" and not convirtiendo:
                relanzar(c, estado, ahora)
                convirtiendo = True   # una conversión a la vez
            elif c.situacion == "corrupta":
                avisar(g, estado, f"corrupta:{c.ruta.name}", f"{titulo_clase(c.fecha)} no se pudo convertir",
                       f"Carpeta: {c.ruta}\n{c.detalle}\nÁbrela a mano (doble clic en el .zoom). No se borró nada.")
            elif c.situacion == "corta":
                avisar(g, estado, f"corta:{c.ruta.name}", f"Grabación corta el {c.fecha}",
                       f"{c.ruta.name}: {c.detalle}. No se publicó; quedó en local.")
            elif c.situacion == "fuera_horario":
                avisar(g, estado, f"fuera:{c.ruta.name}", f"Grabación fuera del horario de clase ({c.inicio:%d/%m %H:%M})",
                       f"{c.ruta.name} ({c.duracion / 60:.0f} min) no se publicó porque empezó fuera del horario "
                       "de clases. Quedó en local. Si era una clase, publícala a mano o ajusta horario_clases en config.json.")
        guardar_estado(estado)
        if any(cl.publicar for cl in clases):
            try:   # sin el tema no se sube nada: así no se gastan GB en Drive para nada
                g.tema()
                olvidar_aviso(estado, "tema")
            except google_api.SinTema as ex:
                avisar(g, estado, "tema", "Falta el tema en Classroom",
                       f"{ex}. Créalo en Classroom con ese nombre exacto, o corrige «tema» en config.json. "
                       "Mientras tanto no se sube ni se publica nada.")
                clases = []
        for cl in clases:
            if cl.publicar:
                log.info("Clase %s", cl.titulo)
                try:
                    procesar_clase(g, cl, estado)
                except PermisoVencido:
                    raise
                except Exception as ex:
                    if es_error_de_permiso(ex):
                        raise PermisoVencido(str(ex)) from ex
                    log.exception("  error con %s: %s", cl.titulo, ex)
        for aviso in nube.papelera_nube(token, estado):   # H12: solo lo ya publicado y limpiado
            avisar(g, estado, *aviso)
    except PermisoVencido as ex:
        avisar(g, estado, "permiso", "Hay que volver a autorizar Google",
               f"{ex}\n\nCorre en una terminal:\npython \"{RAIZ / 'publicar_grabaciones.py'}\" --autorizar\n"
               "Mientras tanto no se sube ni se borra nada.")
    except SinInternet as ex:
        log.warning("sin internet (%s); se reintenta en la próxima pasada", ex)
    except Exception as ex:
        log.exception("error inesperado: %s", ex)
        avisar(g, estado, f"error:{ahora:%Y-%m-%d}", "Error inesperado en el script de grabaciones",
               f"{type(ex).__name__}: {ex}\n\nDetalle en {REGISTRO}. No se borró nada.")
    finally:
        if not ensayo:
            guardar_estado(estado)


def fecha_iso(texto: str) -> str:
    try:
        return dt.date.fromisoformat(texto).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError("usa el formato AAAA-MM-DD") from None


def main() -> None:
    ap = argparse.ArgumentParser(description="Publica en Google Classroom las grabaciones de clase de Zoom.")
    ap.add_argument("--config", metavar="RUTA", help="archivo de configuración (por defecto, config.json junto al script)")
    ap.add_argument("--ensayo", action="store_true", help="muestra qué haría, sin subir, publicar ni borrar nada")
    ap.add_argument("--autorizar", action="store_true", help="pide (o renueva) el permiso de Google en el navegador")
    ap.add_argument("--zoom-dir", help="carpeta de grabaciones de Zoom (por defecto, carpeta_zoom de config.json)")
    ap.add_argument("--ahora", help="AAAA-MM-DD HH:MM (solo para ensayos)")
    ap.add_argument("--marcar-publicada", metavar="AAAA-MM-DD", type=fecha_iso,
                    help="las grabaciones de la nube de ese día ya se publicaron a mano: no se bajan y van a la papelera de Zoom")
    a = ap.parse_args()

    if a.autorizar:
        # Sin archivo de registro: el flujo de Google escribe la URL y el código de autorización.
        logging.basicConfig(level=logging.WARNING)
        google_api.credenciales(interactivo=True)
        print("Permiso guardado en", TOKEN)
        return

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[RotatingFileHandler(REGISTRO, maxBytes=5 * 2**20, backupCount=3, encoding="utf-8")])
    problemas = validar_config(CONFIG, nube.ZOOM_SECRETO.exists()) if not CONFIG_ERROR else []
    error = CONFIG_ERROR or ("la configuración está incompleta:\n  " + "\n  ".join(problemas) if problemas else None)
    if error:
        log.error(error)
        print(error, "\n(copia config.example.json como config.json y complétalo)", file=sys.stderr)
        aviso_windows_una_vez("Grabaciones: revisar la configuración", error)
        sys.exit(2)
    if a.marcar_publicada and not nube.ZOOM_SECRETO.exists():
        print(f"--marcar-publicada solo aplica a la nube de Zoom y falta {nube.ZOOM_SECRETO}.", file=sys.stderr)
        sys.exit(2)

    # H8: una sola copia a la vez (el cerrojo se suelta al cerrar el archivo)
    import msvcrt
    with open(RAIZ / ".cerrojo", "w") as cerrojo:
        try:
            msvcrt.locking(cerrojo.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            log.info("ya hay otra pasada corriendo")
            if a.ensayo:
                print("Ya hay otra pasada corriendo; vuelve a intentarlo en unos minutos.")
            return
        ahora = dt.datetime.strptime(a.ahora, "%Y-%m-%d %H:%M") if a.ahora else dt.datetime.now()
        pasada(a.ensayo, ahora, Path(a.zoom_dir or CONFIG["carpeta_zoom"]), a.marcar_publicada)

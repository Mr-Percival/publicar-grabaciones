"""Permiso de Google y acceso a Drive, Classroom y Gmail (H4, H5, H7)."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
from email.mime.text import MIMEText
from pathlib import Path

from .base import ALCANCES, CLIENTE, CONFIG, SECRETOS, TOKEN, PermisoVencido, SinInternet, log

# ---------------------------------------------------------------- Google

def credenciales(interactivo: bool = False):
    from google.auth.exceptions import RefreshError, TransportError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    if interactivo:
        # --autorizar pide siempre un permiso nuevo: el guardado pudo revocarse o vencerse.
        if not CLIENTE.exists():
            raise SystemExit(f"Falta {CLIENTE}: descarga el cliente OAuth (app de escritorio) de Google Cloud.")
        from google_auth_oauthlib.flow import InstalledAppFlow
        flujo = InstalledAppFlow.from_client_secrets_file(str(CLIENTE), ALCANCES)
        creds = flujo.run_local_server(port=0, prompt="consent", access_type="offline")
    else:
        creds = Credentials.from_authorized_user_file(str(TOKEN), ALCANCES) if TOKEN.exists() else None
        if creds and creds.valid:
            return creds
        if not (creds and creds.refresh_token):
            raise PermisoVencido("no hay permiso de Google guardado")
        try:
            creds.refresh(Request())
        except RefreshError as e:
            raise PermisoVencido(str(e)) from e
        except TransportError as e:
            raise SinInternet(str(e)) from e
    SECRETOS.mkdir(exist_ok=True)
    TOKEN.write_text(creds.to_json(), encoding="utf-8")
    return creds


def es_error_de_permiso(ex: Exception) -> bool:
    from google.auth.exceptions import RefreshError
    return isinstance(ex, (RefreshError, PermisoVencido))


def codigo_http(ex: Exception) -> int | None:
    return getattr(getattr(ex, "resp", None), "status", None)


class SinTema(RuntimeError):
    pass


def creado_desde(m: dict, desde: dt.date | None) -> bool:
    """Una publicación de la clase de `desde` no puede ser anterior a ella (los títulos no llevan año)."""
    if desde is None or not m.get("creationTime"):
        return True
    return m["creationTime"][:10] >= (desde - dt.timedelta(days=1)).isoformat()


class Google:
    def __init__(self, creds):
        from googleapiclient.discovery import build
        self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)
        self.aula = build("classroom", "v1", credentials=creds, cache_discovery=False)
        self.gmail = build("gmail", "v1", credentials=creds, cache_discovery=False)
        self._tema = None

    # Drive (H4)
    def buscar(self, nombre: str) -> list[dict]:
        seguro = nombre.replace("\\", "\\\\").replace("'", "\\'")
        q = f"name = '{seguro}' and '{CONFIG['carpeta_drive']}' in parents and trashed = false"
        r = self.drive.files().list(q=q, fields="files(id,md5Checksum,size)",
                                    supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        return r.get("files", [])

    def subir(self, local: Path, nombre: str) -> dict:
        from googleapiclient.http import MediaFileUpload
        media = MediaFileUpload(str(local), mimetype="video/mp4", resumable=True, chunksize=64 * 1024 * 1024)
        pet = self.drive.files().create(
            body={"name": nombre, "parents": [CONFIG["carpeta_drive"]]},
            media_body=media, fields="id,md5Checksum", supportsAllDrives=True)
        resp = None
        while resp is None:
            estado, resp = pet.next_chunk(num_retries=5)
            if estado:
                log.info("  %s: %d%%", nombre, int(estado.progress() * 100))
        return resp

    def md5_drive(self, fid: str) -> str | None:
        return self.drive.files().get(fileId=fid, fields="md5Checksum", supportsAllDrives=True).execute().get("md5Checksum")

    def borrar(self, fid: str) -> None:
        self.drive.files().update(fileId=fid, body={"trashed": True}, supportsAllDrives=True).execute()

    # Classroom (H5)
    def tema(self) -> str:
        if self._tema is None:
            temas = self.aula.courses().topics().list(courseId=CONFIG["curso"]).execute().get("topic", [])
            hits = [t["topicId"] for t in temas if t["name"].strip() == CONFIG["tema"]]
            if not hits:
                raise SinTema(f"no existe el tema «{CONFIG['tema']}» en el curso")
            self._tema = hits[0]
        return self._tema

    def material_por_titulo(self, titulo: str, desde: dt.date | None = None) -> dict | None:
        """Busca solo en el tema de grabaciones (publicados y borradores), creados desde `desde`."""
        token = None
        while True:
            r = self.aula.courses().courseWorkMaterials().list(
                courseId=CONFIG["curso"], courseWorkMaterialStates=["PUBLISHED", "DRAFT"],
                pageToken=token, pageSize=100).execute()
            for m in r.get("courseWorkMaterial", []):
                if (m.get("title", "").strip() == titulo and m.get("topicId") == self.tema()
                        and creado_desde(m, desde)):
                    return m
            token = r.get("nextPageToken")
            if not token:
                return None

    def crear_material(self, titulo: str, ids: list[str]) -> dict:
        cuerpo = {"title": titulo, "topicId": self.tema(), "state": "PUBLISHED",
                  "materials": [{"driveFile": {"driveFile": {"id": i}}} for i in ids]}
        return self.aula.courses().courseWorkMaterials().create(courseId=CONFIG["curso"], body=cuerpo).execute()

    def leer_material(self, mid: str) -> dict | None:
        try:
            return self.aula.courses().courseWorkMaterials().get(courseId=CONFIG["curso"], id=mid).execute()
        except Exception as ex:
            if codigo_http(ex) == 404:
                return None
            raise

    def correo(self, asunto: str, cuerpo: str) -> None:
        msg = MIMEText(cuerpo, "plain", "utf-8")
        msg["to"] = CONFIG["correo_avisos"]
        msg["subject"] = asunto
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        self.gmail.users().messages().send(userId="me", body={"raw": raw}).execute()


def ids_material(m: dict) -> set[str]:
    return {x["driveFile"]["driveFile"]["id"] for x in m.get("materials", []) if "driveFile" in x}


def md5_local(p: Path, estado: dict) -> str:
    st = p.stat()
    clave = f"{p}|{st.st_size}|{int(st.st_mtime)}"
    cache = estado.setdefault("md5", {})
    if clave not in cache:
        h = hashlib.md5()
        with p.open("rb") as f:
            for bloque in iter(lambda: f.read(8 * 1024 * 1024), b""):
                h.update(bloque)
        cache[clave] = h.hexdigest()
    return cache[clave]

# publicar-grabaciones

[![tests](https://github.com/Mr-Percival/publicar-grabaciones/actions/workflows/tests.yml/badge.svg)](https://github.com/Mr-Percival/publicar-grabaciones/actions/workflows/tests.yml)

Publishes Zoom class recordings to Google Classroom without anyone touching a file.

If you teach online on Zoom and share recordings through Classroom, each class means waiting for Zoom to convert the recording, uploading it to Drive, attaching it to a Classroom post, naming it consistently and cleaning up the disk. This script does all of that from a Windows scheduled task that runs every 10 minutes in the hours after class. It works with your own Google and Zoom accounts; nothing runs on a server.

## What it does

```
Zoom (local recording)  ─┐
                          ├─► local folder ─► checks ─► Drive ─► Classroom post ─► email notice
Zoom cloud (API)  ───────┘                                 │
                                                           └─► after verification: local folder to the
                                                               recycle bin, cloud recording to Zoom's trash
```

- **Local recordings.** Waits until Zoom has finished converting and the files have been stable for 2 minutes, then validates the MP4 with `ffprobe` and by decoding its last 15 seconds (a truncated MP4 can still report its full length). Relaunches Zoom's conversion when it got stuck.
- **Cloud recordings.** Lists them through a Server-to-Server OAuth app and downloads one MP4 per segment from the preferred view (`vista_nube`), resuming with `Range` requests. Every segment of a meeting is staged before they move in together, so a class is never published half-downloaded. If the same class was also recorded locally and that copy is valid and about as long, the local copy wins and nothing is downloaded. A local copy that is broken or far shorter does not block the cloud one.
- **Filters.** Only recordings that start within the class schedule and last at least 10 minutes are published. Anything else (a meeting, a test call) stays where it is and produces one email. If you later widen the schedule, cloud recordings that were skipped for it are evaluated again.
- **Publishing.** Groups the day's videos into one Classroom material titled `Clase 7 Diciembre`, with `Mañana`/`Tarde` on Saturdays and `(parte 1)`, `(parte 2)` when a class was paused.
- **Cleanup only after proof.** A local folder goes to the recycle bin, and a cloud recording to Zoom's trash (recoverable for 30 days), only when every video's MD5 matches its copy in Drive and the Classroom post reads back as published. The whole folder goes, including Zoom's audio and chat files, and Zoom's trash takes the whole meeting.
- **Failure handling.** Each problem is reported by email once, not every 10 minutes. Retries are capped, an expired Zoom token is renewed mid-run, and a lock file prevents two runs from overlapping.

## Usage

The script can be run from any folder; it finds its configuration next to itself.

| Command | What it does |
|---|---|
| `python publicar_grabaciones.py` | One pass. This is what the scheduled task runs. |
| `python publicar_grabaciones.py --ensayo` | Dry run: prints what a pass would do with each local folder and cloud recording, without downloading, uploading, publishing or deleting anything. |
| `python publicar_grabaciones.py --autorizar` | Opens the Google consent screen and saves a new token, replacing any old one. Needed once, and again if the token is revoked. |
| `python publicar_grabaciones.py --config RUTA` | Uses another configuration file (same as setting `GRABACIONES_CONFIG`). |
| `python publicar_grabaciones.py --marcar-publicada 2026-12-03` | For a class you already published by hand: its cloud recording is not downloaded and goes to Zoom's trash. Only accepted if the recording looks like a class and that day already has a post. |

Sample `--ensayo` output:

```
== nube de Zoom (1 reuniones con grabación desde 2026-12-01)
  [nube] BAJAR 2026-12-07 18:00 «Clase» -> 2026-12-07 18.00.12 Clase (nube)\video.mp4 (412 MB)

== C:\Users\me\Documents\Zoom  (2026-12-07 21:10)
  [lista        ] 2026-12-06 08.02.41 Clase: 1 MP4, 238 min
  [lista        ] 2026-12-06 14.05.10 Clase: 1 MP4, 235 min
  [fuera_horario] 2026-12-07 10.30.00 Reunión: empezó Sun 10:30, fuera del horario de clases

  PUBLICAR «Clase 6 Diciembre» (sábado con mañana y tarde)
      2026-12-06 08.02.41 Clase\video1.mp4  ->  Drive: Clase 6 Diciembre Mañana.mp4
      2026-12-06 14.05.10 Clase\video2.mp4  ->  Drive: Clase 6 Diciembre Tarde.mp4

(ensayo: no se subió, publicó ni borró nada)
```

## Setup

1. Python 3.12 or later on Windows. `pip install -r requirements.txt`, and have `ffmpeg` and `ffprobe` on the PATH.
2. Copy `config.example.json` to `config.json` and fill it in (set `GRABACIONES_CONFIG` to keep it somewhere else):

   | Key | Meaning |
   |---|---|
   | `carpeta_zoom` | Folder where Zoom saves local recordings |
   | `carpeta_drive` | Id of the Drive folder the videos are uploaded to: the part of its URL after `/folders/` |
   | `curso`, `tema` | Classroom course id and the name of the topic the posts go under. Get the id from `courses.list` in the [Classroom API explorer](https://developers.google.com/classroom/reference/rest/v1/courses/list). The topic must already exist in the course; if it is missing, nothing is uploaded and you get one email. |
   | `correo_avisos` | Address that receives the notices |
   | `prefijo_asunto` | Prefix for notice subjects (default `[Grabaciones]`) |
   | `horario_clases` | Class windows: weekdays (`0` = Monday) and start/end times. Recordings starting outside them are not published. |
   | `nube_desde` | Cloud recordings before this date (`YYYY-MM-DD`) are never downloaded or trashed |
   | `vista_nube` | Preferred cloud recording views, in order |
   | `espera_nube_min` | Minutes to wait after a cloud recording ends, in case a local copy is still converting |

   Every pass checks the configuration first: values still showing the `<...>` placeholders, a malformed schedule or a missing `nube_desde` stop it with exit code 2 and a Windows notification.

3. In Google Cloud, enable the **Drive**, **Classroom** and **Gmail** APIs and create an OAuth client of type *Desktop app*. Save it as `secretos/cliente_oauth.json` (ignored by git) and run `--autorizar` once, signed in as a teacher of the course. While the OAuth app is still in *testing*, add that account as a test user. The scopes are `drive`, `classroom.courseworkmaterials`, `classroom.topics.readonly` and `gmail.send`. Full `drive` is needed because the upload goes to an existing folder; `drive.file` only reaches files the app created itself. That also means the saved token can read your whole Drive, so treat `secretos/` like a password: keep it only on this PC, readable only by your Windows user. Publish the OAuth app to *production* so the token does not expire every 7 days; Google will warn that the app is unverified, which is expected for a personal app.
4. Optional, for cloud recordings (needs a paid Zoom plan with cloud recording): create a Zoom **Server-to-Server OAuth** app with permission to list and delete cloud recordings, and save its `account_id`, `client_id` and `client_secret` in `secretos/zoom.json`. Without that file the cloud step is skipped. Note that Zoom's trash applies to the whole meeting, which is why a meeting is only trashed once every one of its files is accounted for.
5. Schedule it. `scripts/instalar_tarea.ps1` creates a Windows scheduled task that runs a pass every 10 minutes after class and at logon. Set the window with `-Desde 20:00 -Horas 5`, add `-DesdeSabado 12:00` for a Saturday morning class, and pass `-Python` (a `pythonw.exe`) or `-Config` if needed. It checks that Python is 3.12+ and has the dependencies.

## Privacy

Recordings of classes usually show students' names, faces and voices. Publish only to a course whose members are the students of that class, keep `config.json`, `estado.json`, `registro.log` and `secretos/` out of version control (the `.gitignore` already does), and follow your institution's rules on recording and data protection.

## Code

`publicar_grabaciones.py` is the entry point; the logic is in the `grabaciones` package:

| Module | Responsibility |
|---|---|
| `base` | Configuration, paths, constants, logging and the state file (`estado.json`) |
| `local` | Detecting finished local recordings and relaunching stuck conversions |
| `clases` | Grouping recordings into classes and naming them |
| `google_api` | OAuth, Drive uploads with MD5 checks, Classroom materials |
| `avisos` | Email notices (once per problem) with a Windows notification as fallback |
| `nube` | Zoom cloud: listing, resumable downloads, trash |
| `publicar` | One pass end to end and the command line |

## Tests

```
pip install -r requirements-dev.txt
ruff check .
python -m pytest -rs
```

The tests run end to end against in-memory fakes of Zoom, Drive, Classroom and Gmail, with real videos generated by `ffmpeg`, plus unit tests of the grouping, naming and validation rules. They assume a UTC-5 time zone: they skip elsewhere and fail in CI if the time zone is wrong. CI runs them on Windows on every push to `main` and on every pull request.

## Limits

- **Windows only.** It uses `msvcrt` for the lock, `tasklist` to see whether Zoom is open, and `os.startfile` to relaunch the conversion.
- **Spanish.** Titles (`Clase 7 Diciembre`), notices, logs and the code itself are in Spanish.
- **Google publishing is not covered by automated tests** beyond the fakes. It was verified by hand against a real course.

The user stories, acceptance criteria and design decisions (in Spanish) are in [`docs/decisiones.md`](docs/decisiones.md).

## License

[MIT](LICENSE)

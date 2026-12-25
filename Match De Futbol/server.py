import argparse
import base64
import binascii
import copy
import getpass
import json
import os
import re
import secrets
import threading
import traceback
import unicodedata
import zipfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.sax.saxutils import escape


ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
EMPTY_STATE = {
    "players": [],
    "matches": [],
    "historicalMatchCount": 0,
    "historicalStats": {},
    "lastUpdated": None,
}
STAT_FIELDS = ("appearances", "goals", "assists", "ownGoals", "mvp", "wins", "losses", "draws")
INITIAL_HISTORICAL_MATCH_COUNT = 8
MAX_PLAYER_PHOTO_BYTES = 2 * 1024 * 1024
MAX_JSON_REQUEST_BYTES = 3 * 1024 * 1024
EXCEL_SNAPSHOT_PATTERN = re.compile(
    r"statistiche_partite_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}-\d{6}(?:_\d+)?\.xlsx\Z"
)
PLAYER_PHOTO_FILE_PATTERN = re.compile(
    r"(?:[a-z0-9]+(?:-[a-z0-9]+)*\.jpg|[0-9a-f]{32}\.(?:jpg|png|webp))\Z"
)


def new_statistics():
    return dict.fromkeys(STAT_FIELDS, 0)


def utc_timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def historical_statistics(state):
    stored = state.get("historicalStats", {})
    return {
        str(player["id"]): {
            field: int(stored.get(str(player["id"]), {}).get(field, 0))
            for field in STAT_FIELDS
        }
        for player in state["players"]
    }


def player_statistics(state):
    statistics = historical_statistics(state)
    for match in state["matches"]:
        score_a = int(match["scoreA"])
        score_b = int(match["scoreB"])
        for entry in match["entries"]:
            stats = statistics.get(str(entry["playerId"]))
            if stats is None:
                continue
            stats["appearances"] += 1
            stats["goals"] += int(entry["goals"])
            stats["assists"] += int(entry["assists"])
            stats["ownGoals"] += int(entry["ownGoals"])
            if entry["mvp"]:
                stats["mvp"] += 1
            if score_a == score_b:
                stats["draws"] += 1
            elif (score_a > score_b and entry["team"] == "A") or (
                score_b > score_a and entry["team"] == "B"
            ):
                stats["wins"] += 1
            else:
                stats["losses"] += 1
    for stats in statistics.values():
        stats["totalScore"] = 3 * stats["wins"] + 2 * stats["mvp"] + stats["draws"]
    return statistics


def client_data(state):
    statistics = player_statistics(state)
    historical = historical_statistics(state)
    players_by_id = {str(player["id"]): player for player in state["players"]}
    booking_state = state.get("booking")
    booking = None
    if isinstance(booking_state, dict):
        reservations = []
        for index, reservation in enumerate(booking_state.get("reservations", [])):
            player = players_by_id.get(str(reservation["playerId"]))
            if player is None:
                continue
            reservations.append(
                {
                    "playerId": reservation["playerId"],
                    "playerName": "{} {}".format(player["firstName"], player["lastName"]),
                    "createdAt": reservation.get("createdAt"),
                    "status": "confirmed" if index < int(booking_state["capacity"]) else "waiting",
                    "queuePosition": (
                        None
                        if index < int(booking_state["capacity"])
                        else index - int(booking_state["capacity"]) + 1
                    ),
                }
            )
        confirmed_count = min(len(reservations), int(booking_state["capacity"]))
        booking = {
            "id": booking_state["id"],
            "date": booking_state["date"],
            "capacity": int(booking_state["capacity"]),
            "isOpen": bool(booking_state["isOpen"]),
            "reservations": reservations,
            "history": [
                {
                    "action": event.get("action"),
                    "playerName": event.get("playerName"),
                    "actor": event.get("actor"),
                    "createdAt": event.get("createdAt"),
                }
                for event in booking_state.get("history", [])
            ],
            "availableSpots": max(0, int(booking_state["capacity"]) - confirmed_count),
            "waitingCount": max(0, len(reservations) - int(booking_state["capacity"])),
        }
    players = [
        {
            "id": player["id"],
            "firstName": player["firstName"],
            "lastName": player["lastName"],
            "role": player.get("role", ""),
            "photoUrl": (
                "/api/players/{}/photo?v={}".format(
                    player["id"], player.get("photoVersion") or player["photoFile"]
                )
                if player.get("photoFile")
                else None
            ),
            "statistics": statistics[str(player["id"])],
            "historicalStatistics": historical[str(player["id"])],
        }
        for player in state["players"]
    ]
    matches = []
    for match in state["matches"]:
        entries = []
        for entry in match["entries"]:
            player = players_by_id.get(str(entry["playerId"]))
            name = (
                "{} {}".format(player["firstName"], player["lastName"])
                if player
                else "Giocatore rimosso"
            )
            entries.append(
                {
                    "playerId": entry["playerId"],
                    "playerName": name,
                    "team": entry["team"],
                    "goals": int(entry["goals"]),
                    "assists": int(entry["assists"]),
                    "ownGoals": int(entry["ownGoals"]),
                    "mvp": bool(entry["mvp"]),
                }
            )
        matches.append(
            {
                "id": match["id"],
                "date": match["date"],
                "scoreA": int(match["scoreA"]),
                "scoreB": int(match["scoreB"]),
                "entries": entries,
            }
        )
    return {
        "players": players,
        "matches": matches,
        "historicalMatchCount": int(state.get("historicalMatchCount", 0)),
        "booking": booking,
        "lastUpdated": state["lastUpdated"],
    }


def excel_column(number):
    name = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        name = chr(65 + remainder) + name
    return name


def worksheet_xml(rows):
    cells = []
    for row_index, row in enumerate(rows, 1):
        row_cells = []
        for column_index, value in enumerate(row, 1):
            reference = "{}{}".format(excel_column(column_index), row_index)
            if isinstance(value, bool):
                row_cells.append(
                    '<c r="{}" t="b"><v>{}</v></c>'.format(reference, 1 if value else 0)
                )
            elif isinstance(value, (int, float)):
                row_cells.append('<c r="{}"><v>{}</v></c>'.format(reference, value))
            else:
                text = "" if value is None else str(value)
                row_cells.append(
                    '<c r="{}" t="inlineStr"><is><t xml:space="preserve">{}</t>'
                    "</is></c>".format(reference, escape(text))
                )
        cells.append('<row r="{}">{}</row>'.format(row_index, "".join(row_cells)))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>{}</sheetData></worksheet>".format("".join(cells))
    )


def write_workbook(path, state):
    players = state["players"]
    matches = state["matches"]
    statistics = player_statistics(state)
    summary_rows = [
        [
            "Nome",
            "Cognome",
            "Ruolo",
            "Presenze",
            "Gol",
            "Assist",
            "Autogol",
            "MVP",
            "Vittorie",
            "Sconfitte",
            "Pareggi",
            "Punteggio totale",
        ]
    ]
    for player in players:
        stats = statistics[str(player["id"])]
        summary_rows.append(
            [
                player["firstName"],
                player["lastName"],
                player.get("role", ""),
                stats["appearances"],
                stats["goals"],
                stats["assists"],
                stats["ownGoals"],
                stats["mvp"],
                stats["wins"],
                stats["losses"],
                stats["draws"],
                stats["totalScore"],
            ]
        )

    match_rows = [["Data", "Risultato Squadra A", "Risultato Squadra B"]]
    if state.get("historicalMatchCount", 0):
        match_rows.append(
            [
                "Partite pregresse aggregate",
                "",
                "{} partite senza dettaglio".format(state["historicalMatchCount"]),
            ]
        )
    detail_rows = [["Data", "Giocatore", "Squadra", "Gol", "Assist", "Autogol", "MVP"]]
    players_by_id = {str(player["id"]): player for player in players}
    for match in matches:
        match_rows.append([match["date"], int(match["scoreA"]), int(match["scoreB"])])
        for entry in match["entries"]:
            player = players_by_id.get(str(entry["playerId"]))
            name = (
                "{} {}".format(player["firstName"], player["lastName"])
                if player
                else "Giocatore rimosso"
            )
            detail_rows.append(
                [
                    match["date"],
                    name,
                    "Squadra {}".format(entry["team"]),
                    int(entry["goals"]),
                    int(entry["assists"]),
                    int(entry["ownGoals"]),
                    bool(entry["mvp"]),
                ]
            )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet3.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Statistiche" sheetId="1" r:id="rId1"/>'
        '<sheet name="Partite" sheetId="2" r:id="rId2"/>'
        '<sheet name="Dettaglio" sheetId="3" r:id="rId3"/></sheets></workbook>'
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet3.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        archive.writestr("xl/worksheets/sheet1.xml", worksheet_xml(summary_rows))
        archive.writestr("xl/worksheets/sheet2.xml", worksheet_xml(match_rows))
        archive.writestr("xl/worksheets/sheet3.xml", worksheet_xml(detail_rows))


class App:
    def __init__(self, data_directory, admin_password):
        self.data_directory = Path(data_directory).resolve()
        self.data_directory.mkdir(parents=True, exist_ok=True)
        self.json_path = self.data_directory / "partite.json"
        legacy_excel_path = self.data_directory / "statistiche_partite.xlsx"
        snapshots = sorted(
            path
            for path in self.data_directory.glob("statistiche_partite_*.xlsx")
            if EXCEL_SNAPSHOT_PATTERN.fullmatch(path.name)
        )
        self.excel_path = snapshots[-1] if snapshots else legacy_excel_path
        self.admin_password = admin_password
        self.tokens = set()
        self.lock = threading.RLock()
        existing_data = self.json_path.exists()
        if existing_data:
            raw_state = self.json_path.read_text(encoding="utf-8")
            self.state = json.loads(raw_state) if raw_state.strip() else copy.deepcopy(EMPTY_STATE)
        else:
            self.state = copy.deepcopy(EMPTY_STATE)
        if not isinstance(self.state, dict):
            raise ValueError("Il file dei dati deve contenere un oggetto JSON.")
        self.state.setdefault("players", [])
        self.state.setdefault("matches", [])
        self.state.setdefault("booking", None)
        self.state.setdefault("lastUpdated", None)
        if "historicalMatchCount" not in self.state:
            self.state["historicalMatchCount"] = (
                INITIAL_HISTORICAL_MATCH_COUNT if existing_data and self.state["players"] else 0
            )
        self.state.setdefault("historicalStats", {})
        if not isinstance(self.state["players"], list) or not isinstance(self.state["matches"], list):
            raise ValueError("Il file dei dati contiene un formato non valido.")
        if not isinstance(self.state["historicalStats"], dict):
            raise ValueError("I totali pregressi nel file dei dati non sono validi.")
        if self.state["booking"] is not None:
            if (
                not isinstance(self.state["booking"], dict)
                or not isinstance(self.state["booking"].get("reservations"), list)
            ):
                raise ValueError("I dati della prenotazione nel file non sono validi.")
            self.state["booking"].setdefault("history", [])
            if not isinstance(self.state["booking"]["history"], list) or any(
                not isinstance(event, dict) for event in self.state["booking"]["history"]
            ):
                raise ValueError("Lo storico delle prenotazioni nel file non è valido.")

    def next_excel_snapshot_path(self):
        timestamp = datetime.now().astimezone().strftime("%Y-%m-%d_%H-%M-%S-%f")
        filename = "statistiche_partite_{}.xlsx".format(timestamp)
        path = self.data_directory / filename
        suffix = 1
        while path.exists():
            path = self.data_directory / "statistiche_partite_{}_{}.xlsx".format(timestamp, suffix)
            suffix += 1
        return path

    def save_state(self, candidate, update_excel=True):
        candidate["lastUpdated"] = utc_timestamp()
        json_temp = self.json_path.with_name(self.json_path.name + ".tmp")
        snapshot_path = self.next_excel_snapshot_path() if update_excel else None
        excel_temp = (
            snapshot_path.with_name(snapshot_path.name + ".tmp")
            if snapshot_path
            else None
        )
        snapshot_created = False
        json_replaced = False
        try:
            json_temp.write_text(
                json.dumps(candidate, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if excel_temp:
                write_workbook(excel_temp, candidate)
                os.rename(excel_temp, snapshot_path)
                snapshot_created = True
            os.replace(json_temp, self.json_path)
            json_replaced = True
            if snapshot_path:
                self.excel_path = snapshot_path
        except Exception:
            for path in (json_temp, excel_temp):
                if path is None:
                    continue
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
            if snapshot_created and not json_replaced:
                try:
                    snapshot_path.unlink()
                except FileNotFoundError:
                    pass
            raise


def parse_non_negative_integer(value):
    if isinstance(value, bool):
        raise ValueError("Il valore deve essere un numero intero non negativo.")
    number = int(str(value).strip())
    if number < 0:
        raise ValueError("Il valore deve essere un numero intero non negativo.")
    return number


def decode_player_photo(value):
    if not isinstance(value, str):
        raise ValueError("Scegli una foto JPG, PNG o WebP.")
    header, separator, encoded = value.partition(",")
    if not separator or header != "data:image/jpeg;base64" or len(value) > 4 * ((MAX_PLAYER_PHOTO_BYTES + 2) // 3) + 64:
        raise ValueError("La foto deve essere convertita in JPEG e non superare 2 MB.")
    try:
        photo_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("Il file della foto non è valido.") from None
    if len(photo_bytes) > MAX_PLAYER_PHOTO_BYTES:
        raise ValueError("La foto non può superare 2 MB.")
    if not photo_bytes.startswith(b"\xff\xd8\xff"):
        raise ValueError("Il contenuto del file non corrisponde al formato JPEG.")
    return photo_bytes


def player_photo_filename(app, player_id, first_name, last_name):
    def slug(value):
        normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii").lower()
        return re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")

    first = slug(first_name)
    last = slug(last_name)
    stem = "{}-{}".format(first, last) if first and last else "giocatore"
    base = stem + ".jpg"
    current_filename = next(
        (
            player.get("photoFile")
            for player in app.state["players"]
            if str(player["id"]) == player_id
        ),
        None,
    )
    owners = {
        player.get("photoFile"): str(player["id"])
        for player in app.state["players"]
        if player.get("photoFile")
    }
    directory = app.data_directory / "player_photos"
    candidates = (base, "{}-{}.jpg".format(stem, player_id[:8]), "{}-{}.jpg".format(stem, player_id))
    for filename in candidates:
        if owners.get(filename) not in (None, player_id):
            continue
        if filename != current_filename and (directory / filename).exists():
            continue
        return filename
    raise ValueError("Impossibile creare un nome univoco per la foto del giocatore.")


def store_player_photo(app, filename, photo_bytes):
    directory = app.data_directory / "player_photos"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    temporary_path = directory / (filename + "." + secrets.token_hex(8) + ".tmp")
    backup_path = None
    try:
        temporary_path.write_bytes(photo_bytes)
        if path.exists():
            backup_path = directory / (filename + "." + secrets.token_hex(8) + ".bak")
            os.replace(path, backup_path)
        os.replace(temporary_path, path)
    except Exception:
        if backup_path and backup_path.exists():
            if path.exists():
                path.unlink()
            os.replace(backup_path, path)
        if temporary_path.exists():
            temporary_path.unlink()
        raise
    return backup_path


def rollback_player_photo(app, filename, backup_path):
    path = app.data_directory / "player_photos" / filename
    if path.exists():
        path.unlink()
    if backup_path and backup_path.exists():
        os.replace(backup_path, path)


def player_photo_path(app, filename):
    if not isinstance(filename, str) or not PLAYER_PHOTO_FILE_PATTERN.fullmatch(filename):
        return None
    path = app.data_directory / "player_photos" / filename
    if not path.is_file():
        return None
    return path


def player_photo_asset(app, player_id):
    player = next(
        (item for item in app.state["players"] if str(item["id"]) == player_id),
        None,
    )
    if not player:
        return None
    filename = player.get("photoFile")
    path = player_photo_path(app, filename)
    if path is None:
        return None
    content_type = {
        ".jpg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }[path.suffix]
    return path, content_type


def player_photo_id_from_path(path):
    prefix = "/api/players/"
    suffix = "/photo"
    if not path.startswith(prefix) or not path.endswith(suffix):
        return None
    player_id = unquote(path[len(prefix):-len(suffix)])
    return player_id or None


def make_handler(app):
    class RequestHandler(BaseHTTPRequestHandler):
        def send_json(self, status, value):
            body = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def read_json(self):
            length = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def is_admin(self):
            token = self.headers.get("X-Admin-Token", "")
            return bool(token) and token in app.tokens

        def send_static(self, relative_path):
            file_path = PUBLIC / relative_path
            if not file_path.is_file():
                self.send_json(404, {"error": "Risorsa non trovata."})
                return
            content_types = {
                ".html": "text/html; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".js": "text/javascript; charset=utf-8",
                ".webmanifest": "application/manifest+json; charset=utf-8",
                ".png": "image/png",
            }
            body = file_path.read_bytes()
            self.send_response(200)
            self.send_header(
                "Content-Type", content_types.get(file_path.suffix, "application/octet-stream")
            )
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            try:
                with app.lock:
                    path = urlsplit(self.path).path
                    if path == "/api/data":
                        self.send_json(200, client_data(app.state))
                    elif player_photo_id_from_path(path) is not None:
                        self.send_player_photo(player_photo_id_from_path(path))
                    elif path == "/":
                        self.send_static("index.html")
                    elif path in (
                        "/app.js",
                        "/style.css",
                        "/manifest.webmanifest",
                        "/icon-192.png",
                        "/icon-512.png",
                    ):
                        self.send_static(path.lstrip("/"))
                    else:
                        self.send_json(404, {"error": "Risorsa non trovata."})
            except Exception as error:
                self.report_failure(error)

        def send_player_photo(self, player_id):
            asset = player_photo_asset(app, player_id)
            if asset is None:
                self.send_json(404, {"error": "Foto del giocatore non trovata."})
                return
            photo_path, content_type = asset
            body = photo_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            try:
                with app.lock:
                    path = urlsplit(self.path).path
                    photo_player_id = player_photo_id_from_path(path)
                    if path == "/api/login":
                        body = self.read_json()
                        if not isinstance(body, dict) or body.get("password") != app.admin_password:
                            self.send_json(401, {"error": "Password non corretta."})
                            return
                        token = secrets.token_hex(16)
                        app.tokens.add(token)
                        self.send_json(200, {"token": token})
                        return

                    if path in ("/api/booking", "/api/booking/reservations"):
                        if int(self.headers.get("Content-Length", "0")) > MAX_JSON_REQUEST_BYTES:
                            self.send_json(
                                413,
                                {"error": "La richiesta supera la dimensione massima consentita."},
                            )
                            return
                        body = self.read_json()
                        if not isinstance(body, dict):
                            self.send_json(400, {"error": "Richiesta non valida."})
                            return
                        if path == "/api/booking":
                            if not self.is_admin():
                                self.send_json(
                                    401, {"error": "Accesso amministratore richiesto."}
                                )
                                return
                            self.start_booking(body)
                        else:
                            self.add_booking_reservation(body, self.is_admin())
                        return

                    if path not in ("/api/players", "/api/matches", "/api/historical") and photo_player_id is None:
                        self.send_json(404, {"error": "Risorsa non trovata."})
                        return
                    if not self.is_admin():
                        self.send_json(401, {"error": "Accesso amministratore richiesto."})
                        return
                    if int(self.headers.get("Content-Length", "0")) > MAX_JSON_REQUEST_BYTES:
                        self.send_json(413, {"error": "La richiesta supera la dimensione massima consentita."})
                        return
                    body = self.read_json()
                    if not isinstance(body, dict):
                        self.send_json(400, {"error": "Richiesta non valida."})
                        return
                    if path == "/api/players":
                        self.add_player(body)
                    elif photo_player_id is not None:
                        self.save_player_photo(photo_player_id, body)
                    elif path == "/api/historical":
                        self.save_historical_totals(body)
                    else:
                        self.add_match(body)
            except Exception as error:
                self.report_failure(error)

        def do_PUT(self):
            try:
                with app.lock:
                    path = urlsplit(self.path).path
                    if path == "/api/booking":
                        if not self.is_admin():
                            self.send_json(
                                401, {"error": "Accesso amministratore richiesto."}
                            )
                            return
                        if int(self.headers.get("Content-Length", "0")) > MAX_JSON_REQUEST_BYTES:
                            self.send_json(
                                413,
                                {"error": "La richiesta supera la dimensione massima consentita."},
                            )
                            return
                        body = self.read_json()
                        if not isinstance(body, dict):
                            self.send_json(400, {"error": "Richiesta non valida."})
                            return
                        self.set_booking_status(body)
                        return

                    player_prefix = "/api/players/"
                    if path.startswith(player_prefix) and path[len(player_prefix):]:
                        if not self.is_admin():
                            self.send_json(401, {"error": "Accesso amministratore richiesto."})
                            return
                        if int(self.headers.get("Content-Length", "0")) > MAX_JSON_REQUEST_BYTES:
                            self.send_json(
                                413,
                                {"error": "La richiesta supera la dimensione massima consentita."},
                            )
                            return
                        body = self.read_json()
                        if not isinstance(body, dict):
                            self.send_json(400, {"error": "Richiesta non valida."})
                            return
                        self.update_player_role(body, unquote(path[len(player_prefix):]))
                        return

                    match_prefix = "/api/matches/"
                    if not path.startswith(match_prefix) or not path[len(match_prefix):]:
                        self.send_json(404, {"error": "Risorsa non trovata."})
                        return
                    if not self.is_admin():
                        self.send_json(401, {"error": "Accesso amministratore richiesto."})
                        return
                    body = self.read_json()
                    if not isinstance(body, dict):
                        self.send_json(400, {"error": "Richiesta non valida."})
                        return
                    self.update_match(body, unquote(path[len(match_prefix):]))
            except Exception as error:
                self.report_failure(error)

        def do_DELETE(self):
            try:
                with app.lock:
                    path = urlsplit(self.path).path
                    reservation_prefix = "/api/booking/reservations/"
                    if not path.startswith(reservation_prefix) or not path[len(reservation_prefix):]:
                        self.send_json(404, {"error": "Risorsa non trovata."})
                        return
                    player_id = unquote(path[len(reservation_prefix):])
                    reservation_token = self.headers.get("X-Reservation-Token", "")
                    self.remove_booking_reservation(
                        player_id,
                        reservation_token,
                        self.is_admin(),
                    )
            except Exception as error:
                self.report_failure(error)

        def start_booking(self, body):
            if isinstance(app.state.get("booking"), dict) and app.state["booking"].get("isOpen"):
                self.send_json(409, {"error": "Chiudi la prenotazione corrente prima di avviarne un'altra."})
                return
            try:
                parsed_date = datetime.strptime(str(body.get("date")), "%Y-%m-%d")
                if parsed_date.strftime("%Y-%m-%d") != body.get("date"):
                    raise ValueError
                capacity = parse_non_negative_integer(body.get("capacity"))
                if capacity < 1:
                    raise ValueError
            except (TypeError, ValueError):
                self.send_json(
                    400,
                    {"error": "Inserisci una data valida e un numero di posti maggiore di zero."},
                )
                return

            candidate = copy.deepcopy(app.state)
            candidate["booking"] = {
                "id": secrets.token_hex(16),
                "date": parsed_date.strftime("%Y-%m-%d"),
                "capacity": capacity,
                "isOpen": True,
                "reservations": [],
                "history": [],
            }
            app.save_state(candidate, update_excel=False)
            app.state = candidate
            self.send_json(201, client_data(app.state))

        def set_booking_status(self, body):
            is_open = body.get("isOpen")
            if not isinstance(is_open, bool):
                self.send_json(400, {"error": "Lo stato della prenotazione non è valido."})
                return
            if not isinstance(app.state.get("booking"), dict):
                self.send_json(404, {"error": "Nessuna prenotazione da aggiornare."})
                return

            candidate = copy.deepcopy(app.state)
            candidate["booking"]["isOpen"] = is_open
            app.save_state(candidate, update_excel=False)
            app.state = candidate
            self.send_json(200, client_data(app.state))

        def add_booking_reservation(self, body, is_admin=False):
            booking = app.state.get("booking")
            if not isinstance(booking, dict) or not booking.get("isOpen"):
                self.send_json(409, {"error": "Le prenotazioni non sono aperte."})
                return

            player_id = str(body.get("playerId") or "")
            player = next(
                (player for player in app.state["players"] if str(player["id"]) == player_id),
                None,
            )
            if player is None:
                self.send_json(404, {"error": "Giocatore non trovato."})
                return
            if any(
                str(item["playerId"]) == player_id
                for item in booking["reservations"]
            ):
                self.send_json(409, {"error": "Questo giocatore è già prenotato o in coda."})
                return

            reservation_token = secrets.token_hex(32)
            created_at = utc_timestamp()
            candidate = copy.deepcopy(app.state)
            candidate["booking"]["reservations"].append(
                {
                    "playerId": player_id,
                    "cancelToken": reservation_token,
                    "createdAt": created_at,
                }
            )
            candidate["booking"].setdefault("history", []).append(
                {
                    "action": "added",
                    "playerName": "{} {}".format(player["firstName"], player["lastName"]),
                    "actor": "admin" if is_admin else "player",
                    "createdAt": created_at,
                }
            )
            app.save_state(candidate, update_excel=False)
            app.state = candidate
            self.send_json(
                201,
                {
                    "data": client_data(app.state),
                    "cancelToken": reservation_token,
                },
            )

        def remove_booking_reservation(self, player_id, reservation_token, is_admin):
            booking = app.state.get("booking")
            if not isinstance(booking, dict):
                self.send_json(404, {"error": "Nessuna prenotazione attiva."})
                return
            reservation = next(
                (
                    item
                    for item in booking["reservations"]
                    if str(item["playerId"]) == player_id
                ),
                None,
            )
            if reservation is None:
                self.send_json(404, {"error": "Prenotazione non trovata."})
                return
            if not is_admin:
                stored_token = str(reservation.get("cancelToken", ""))
                if not reservation_token.isascii() or not secrets.compare_digest(
                    stored_token, reservation_token
                ):
                    self.send_json(401, {"error": "Non puoi annullare questa prenotazione."})
                    return

            candidate = copy.deepcopy(app.state)
            player = next(
                (item for item in app.state["players"] if str(item["id"]) == player_id),
                None,
            )
            candidate["booking"].setdefault("history", []).append(
                {
                    "action": "removed",
                    "playerName": (
                        "{} {}".format(player["firstName"], player["lastName"])
                        if player
                        else player_id
                    ),
                    "actor": "admin" if is_admin else "player",
                    "createdAt": utc_timestamp(),
                }
            )
            candidate["booking"]["reservations"] = [
                item
                for item in candidate["booking"]["reservations"]
                if str(item["playerId"]) != player_id
            ]
            app.save_state(candidate, update_excel=False)
            app.state = candidate
            self.send_json(200, client_data(app.state))

        def update_player_role(self, body, player_id):
            player = next(
                (item for item in app.state["players"] if str(item["id"]) == player_id),
                None,
            )
            if player is None:
                self.send_json(404, {"error": "Giocatore non trovato."})
                return
            role = body.get("role")
            if not isinstance(role, str) or len(role.strip()) > 3:
                self.send_json(400, {"error": "Il ruolo deve essere un testo di massimo 3 caratteri."})
                return

            candidate = copy.deepcopy(app.state)
            candidate_player = next(
                item for item in candidate["players"] if str(item["id"]) == player_id
            )
            candidate_player["role"] = role.strip()
            app.save_state(candidate)
            app.state = candidate
            self.send_json(200, client_data(app.state))

        def save_historical_totals(self, body):
            try:
                match_count = parse_non_negative_integer(body.get("matchCount"))
            except (TypeError, ValueError):
                self.send_json(
                    400, {"error": "Il numero di partite pregresse deve essere un intero non negativo."}
                )
                return

            submitted_players = body.get("players")
            if not isinstance(submitted_players, list):
                self.send_json(400, {"error": "I totali per giocatore non sono validi."})
                return

            known_players = {str(player["id"]) for player in app.state["players"]}
            historical = {}
            try:
                for player in submitted_players:
                    if not isinstance(player, dict):
                        raise ValueError("I totali per giocatore non sono validi.")
                    player_id = str(player.get("playerId") or "")
                    if player_id not in known_players:
                        raise ValueError("Giocatore non valido nei totali pregressi.")
                    if player_id in historical:
                        raise ValueError("Un giocatore è presente più di una volta nei totali.")
                    historical[player_id] = {
                        field: parse_non_negative_integer(player.get(field))
                        for field in STAT_FIELDS
                    }
                    stats = historical[player_id]
                    if stats["appearances"] != stats["wins"] + stats["losses"] + stats["draws"]:
                        player_name = next(
                            "{} {}".format(item["firstName"], item["lastName"])
                            for item in app.state["players"]
                            if str(item["id"]) == player_id
                        )
                        raise ValueError(
                            "Le presenze di {} devono coincidere con vittorie, sconfitte e pareggi.".format(
                                player_name
                            )
                        )
            except (TypeError, ValueError) as error:
                self.send_json(400, {"error": str(error)})
                return

            if set(historical) != known_players:
                self.send_json(
                    400, {"error": "Inserisci i totali pregressi per tutti i giocatori."}
                )
                return

            candidate = copy.deepcopy(app.state)
            candidate["historicalMatchCount"] = match_count
            candidate["historicalStats"] = historical
            app.save_state(candidate)
            app.state = candidate
            self.send_json(200, client_data(app.state))

        def add_player(self, body):
            first_name = str(body.get("firstName") or "").strip()
            last_name = str(body.get("lastName") or "").strip()
            if not first_name or not last_name:
                self.send_json(400, {"error": "Nome e cognome sono obbligatori."})
                return
            role = body.get("role", "")
            if not isinstance(role, str) or len(role.strip()) > 3:
                self.send_json(400, {"error": "Il ruolo deve essere un testo di massimo 3 caratteri."})
                return
            role = role.strip()
            photo_bytes = None
            if body.get("photo"):
                try:
                    photo_bytes = decode_player_photo(body["photo"])
                except ValueError as error:
                    self.send_json(400, {"error": str(error)})
                    return
            if any(
                player["firstName"] == first_name and player["lastName"] == last_name
                for player in app.state["players"]
            ):
                self.send_json(409, {"error": "Questo giocatore è già presente."})
                return
            candidate = copy.deepcopy(app.state)
            player = {
                "id": secrets.token_hex(16),
                "firstName": first_name,
                "lastName": last_name,
                "role": role,
            }
            photo_filename = None
            photo_backup = None
            if photo_bytes:
                photo_filename = player_photo_filename(app, player["id"], first_name, last_name)
                photo_backup = store_player_photo(app, photo_filename, photo_bytes)
                player["photoFile"] = photo_filename
                player["photoVersion"] = secrets.token_hex(8)
            candidate["players"].append(player)
            try:
                app.save_state(candidate)
            except Exception:
                if photo_filename:
                    rollback_player_photo(app, photo_filename, photo_backup)
                raise
            app.state = candidate
            if photo_backup:
                photo_backup.unlink()
            self.send_json(201, client_data(app.state))

        def save_player_photo(self, player_id, body):
            player = next(
                (item for item in app.state["players"] if str(item["id"]) == player_id),
                None,
            )
            if player is None:
                self.send_json(404, {"error": "Giocatore non trovato."})
                return
            try:
                photo_bytes = decode_player_photo(body.get("photo"))
            except ValueError as error:
                self.send_json(400, {"error": str(error)})
                return

            candidate = copy.deepcopy(app.state)
            candidate_player = next(
                item for item in candidate["players"] if str(item["id"]) == player_id
            )
            old_photo_filename = candidate_player.get("photoFile")
            photo_filename = player_photo_filename(
                app,
                player_id,
                candidate_player["firstName"],
                candidate_player["lastName"],
            )
            photo_backup = store_player_photo(app, photo_filename, photo_bytes)
            candidate_player["photoFile"] = photo_filename
            candidate_player["photoVersion"] = secrets.token_hex(8)
            try:
                app.save_state(candidate, update_excel=False)
            except Exception:
                rollback_player_photo(app, photo_filename, photo_backup)
                raise
            app.state = candidate
            if photo_backup:
                photo_backup.unlink()
            if old_photo_filename != photo_filename:
                old_photo_path = player_photo_path(app, old_photo_filename)
                if old_photo_path:
                    old_photo_path.unlink()
            self.send_json(200, client_data(app.state))

        def add_match(self, body):
            self.save_match(body)

        def update_match(self, body, match_id):
            self.save_match(body, match_id)

        def save_match(self, body, match_id=None):
            match_index = None
            if match_id is not None:
                match_index = next(
                    (
                        index for index, match in enumerate(app.state["matches"])
                        if match["id"] == match_id
                    ),
                    None,
                )
                if match_index is None:
                    self.send_json(404, {"error": "Partita non trovata."})
                    return

            date = body.get("date")
            try:
                parsed_date = datetime.strptime(str(date), "%Y-%m-%d")
                if parsed_date.strftime("%Y-%m-%d") != date:
                    raise ValueError
            except (TypeError, ValueError):
                self.send_json(400, {"error": "La data della partita non è valida."})
                return
            try:
                score_a = parse_non_negative_integer(body.get("scoreA"))
                score_b = parse_non_negative_integer(body.get("scoreB"))
            except (TypeError, ValueError):
                self.send_json(
                    400, {"error": "Inserisci un risultato valido (numeri non negativi)."}
                )
                return
            entries = body.get("entries")
            if not isinstance(entries, list) or not entries:
                self.send_json(400, {"error": "Seleziona almeno un giocatore presente."})
                return
            if sum(1 for entry in entries if isinstance(entry, dict) and entry.get("mvp")) > 1:
                self.send_json(
                    400, {"error": "È possibile assegnare un solo MVP per partita."}
                )
                return

            players_by_id = {str(player["id"]): player for player in app.state["players"]}
            seen = set()
            clean_entries = []
            try:
                for entry in entries:
                    if not isinstance(entry, dict):
                        raise ValueError("Giocatore non valido.")
                    player_id = str(entry.get("playerId") or "")
                    if player_id not in players_by_id:
                        raise ValueError("Giocatore non valido.")
                    if player_id in seen:
                        raise ValueError("Un giocatore non può essere inserito più di una volta.")
                    seen.add(player_id)
                    team = entry.get("team")
                    if team not in ("A", "B"):
                        raise ValueError("Seleziona una squadra valida per ogni giocatore.")
                    values = [
                        parse_non_negative_integer(entry.get(field))
                        for field in ("goals", "assists", "ownGoals")
                    ]
                    clean_entries.append(
                        {
                            "playerId": player_id,
                            "team": team,
                            "goals": values[0],
                            "assists": values[1],
                            "ownGoals": values[2],
                            "mvp": bool(entry.get("mvp")),
                        }
                    )
            except (TypeError, ValueError) as error:
                self.send_json(400, {"error": str(error)})
                return

            candidate = copy.deepcopy(app.state)
            match = {
                "id": match_id or secrets.token_hex(16),
                "date": parsed_date.strftime("%Y-%m-%d"),
                "scoreA": score_a,
                "scoreB": score_b,
                "entries": clean_entries,
            }
            if match_index is None:
                candidate["matches"].append(match)
            else:
                candidate["matches"][match_index] = match
            app.save_state(candidate)
            app.state = candidate
            self.send_json(200 if match_id is not None else 201, client_data(app.state))

        def report_failure(self, error):
            traceback.print_exception(type(error), error, error.__traceback__)
            try:
                self.send_json(
                    500, {"error": "Errore durante l'elaborazione della richiesta."}
                )
            except OSError:
                pass

        def log_message(self, format_string, *args):
            print("{} - {}".format(self.address_string(), format_string % args))

    return RequestHandler


def main():
    parser = argparse.ArgumentParser(description="Server locale dell'app Tabellino.")
    parser.add_argument("--listen-url", default="http://localhost:8765/")
    parser.add_argument("--data-directory", default=str(ROOT / "data"))
    args = parser.parse_args()

    password = os.environ.get("FOOTBALL_ADMIN_PASSWORD")
    if not password or not password.strip():
        password = getpass.getpass("Imposta la password amministratore: ")
    if not password or not password.strip():
        parser.error("La password amministratore non può essere vuota.")

    parsed_url = urlsplit(args.listen_url)
    if parsed_url.scheme != "http" or not parsed_url.hostname or not parsed_url.port:
        parser.error("--listen-url deve essere un URL HTTP con host e porta, ad esempio http://localhost:8765/")
    host = "" if parsed_url.hostname in ("+", "*") else parsed_url.hostname
    app = App(args.data_directory, password)
    server = ThreadingHTTPServer((host, parsed_url.port), make_handler(app))
    print("App attiva su {}".format(args.listen_url))
    print("File Excel: {}".format(app.excel_path))
    print("Premi Ctrl+C per arrestare.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nArresto del server.")
    finally:
        server.server_close()

def dispatch_request(app, method, raw_path, headers, body_bytes):
    path = urlsplit(raw_path).path
    method = method.upper()
    norm_headers = {k.lower(): v for k, v in headers.items()}

    def json_response(status, payload):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return status, [("Content-Type", "application/json; charset=utf-8")], raw

    def static_response(rel_name):
        file_path = (PUBLIC / rel_name).resolve()
        if PUBLIC.resolve() not in file_path.parents or not file_path.is_file():
            return json_response(404, {"error": "Risorsa non trovata."})
        mime_types = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".webmanifest": "application/manifest+json; charset=utf-8",
            ".png": "image/png",
        }
        ctype = mime_types.get(file_path.suffix, "application/octet-stream")
        return 200, [("Content-Type", ctype)], file_path.read_bytes()

    try:
        with app.lock:
            if method == "GET":
                photo_player_id = player_photo_id_from_path(path)
                if photo_player_id is not None:
                    asset = player_photo_asset(app, photo_player_id)
                    if asset is None:
                        return json_response(404, {"error": "Foto del giocatore non trovata."})
                    photo_path, content_type = asset
                    return 200, [("Content-Type", content_type)], photo_path.read_bytes()
                if path == "/api/data":
                    return json_response(200, client_data(app.state))
                if path == "/":
                    return static_response("index.html")
                if path in (
                    "/app.js",
                    "/style.css",
                    "/manifest.webmanifest",
                    "/icon-192.png",
                    "/icon-512.png",
                ):
                    return static_response(path.lstrip("/"))
                return json_response(404, {"error": "Risorsa non trovata."})

            if method == "POST":
                photo_player_id = player_photo_id_from_path(path)
                if path == "/api/login":
                    data = json.loads(body_bytes.decode("utf-8"))
                    if not isinstance(data, dict) or data.get("password") != app.admin_password:
                        return json_response(401, {"error": "Password non corretta."})
                    token = secrets.token_hex(16)
                    app.tokens.add(token)
                    return json_response(200, {"token": token})

                if path in ("/api/booking", "/api/booking/reservations"):
                    token = norm_headers.get("x-admin-token", "")
                    is_admin = bool(token) and token in app.tokens
                    if path == "/api/booking" and not is_admin:
                        return json_response(
                            401, {"error": "Accesso amministratore richiesto."}
                        )
                    if len(body_bytes) > MAX_JSON_REQUEST_BYTES:
                        return json_response(
                            413,
                            {"error": "La richiesta supera la dimensione massima consentita."},
                        )
                    data = json.loads(body_bytes.decode("utf-8"))
                    if not isinstance(data, dict):
                        return json_response(400, {"error": "Richiesta non valida."})
                    captured = {}
                    helper_cls = make_handler(app)
                    handler_obj = object.__new__(helper_cls)
                    handler_obj.send_json = lambda status, value: captured.update(
                        {"resp": json_response(status, value)}
                    )
                    if path == "/api/booking":
                        handler_obj.start_booking(data)
                    else:
                        handler_obj.add_booking_reservation(data, is_admin)
                    return captured.get(
                        "resp", json_response(500, {"error": "Errore imprevisto."})
                    )

                if path not in ("/api/players", "/api/matches", "/api/historical") and photo_player_id is None:
                    return json_response(404, {"error": "Risorsa non trovata."})

                token = norm_headers.get("x-admin-token", "")
                if not token or token not in app.tokens:
                    return json_response(401, {"error": "Accesso amministratore richiesto."})

                if len(body_bytes) > MAX_JSON_REQUEST_BYTES:
                    return json_response(413, {"error": "La richiesta supera la dimensione massima consentita."})
                data = json.loads(body_bytes.decode("utf-8"))
                if not isinstance(data, dict):
                    return json_response(400, {"error": "Richiesta non valida."})

                captured = {}
                helper_cls = make_handler(app)
                handler_obj = object.__new__(helper_cls)
                handler_obj.send_json = lambda status, value: captured.update(
                    {"resp": json_response(status, value)}
                )

                if path == "/api/players":
                    handler_obj.add_player(data)
                elif photo_player_id is not None:
                    handler_obj.save_player_photo(photo_player_id, data)
                elif path == "/api/historical":
                    handler_obj.save_historical_totals(data)
                elif path == "/api/matches":
                    handler_obj.add_match(data)

                return captured.get(
                    "resp", json_response(500, {"error": "Errore imprevisto."})
                )

            if method == "PUT":
                if path == "/api/booking":
                    token = norm_headers.get("x-admin-token", "")
                    if not token or token not in app.tokens:
                        return json_response(
                            401, {"error": "Accesso amministratore richiesto."}
                        )
                    if len(body_bytes) > MAX_JSON_REQUEST_BYTES:
                        return json_response(
                            413,
                            {"error": "La richiesta supera la dimensione massima consentita."},
                        )
                    data = json.loads(body_bytes.decode("utf-8"))
                    if not isinstance(data, dict):
                        return json_response(400, {"error": "Richiesta non valida."})
                    captured = {}
                    helper_cls = make_handler(app)
                    handler_obj = object.__new__(helper_cls)
                    handler_obj.send_json = lambda status, value: captured.update(
                        {"resp": json_response(status, value)}
                    )
                    handler_obj.set_booking_status(data)
                    return captured.get(
                        "resp", json_response(500, {"error": "Errore imprevisto."})
                    )

                player_prefix = "/api/players/"
                if path.startswith(player_prefix) and path[len(player_prefix):]:
                    token = norm_headers.get("x-admin-token", "")
                    if not token or token not in app.tokens:
                        return json_response(401, {"error": "Accesso amministratore richiesto."})

                    if len(body_bytes) > MAX_JSON_REQUEST_BYTES:
                        return json_response(413, {"error": "La richiesta supera la dimensione massima consentita."})
                    data = json.loads(body_bytes.decode("utf-8"))
                    if not isinstance(data, dict):
                        return json_response(400, {"error": "Richiesta non valida."})

                    captured = {}
                    helper_cls = make_handler(app)
                    handler_obj = object.__new__(helper_cls)
                    handler_obj.send_json = lambda status, value: captured.update(
                        {"resp": json_response(status, value)}
                    )
                    handler_obj.update_player_role(data, unquote(path[len(player_prefix):]))
                    return captured.get(
                        "resp", json_response(500, {"error": "Errore imprevisto."})
                    )

                match_prefix = "/api/matches/"
                if not path.startswith(match_prefix) or not path[len(match_prefix):]:
                    return json_response(404, {"error": "Risorsa non trovata."})

                token = norm_headers.get("x-admin-token", "")
                if not token or token not in app.tokens:
                    return json_response(401, {"error": "Accesso amministratore richiesto."})

                data = json.loads(body_bytes.decode("utf-8"))
                if not isinstance(data, dict):
                    return json_response(400, {"error": "Richiesta non valida."})

                captured = {}
                helper_cls = make_handler(app)
                handler_obj = object.__new__(helper_cls)
                handler_obj.send_json = lambda status, value: captured.update(
                    {"resp": json_response(status, value)}
                )

                match_id = unquote(path[len(match_prefix):])
                handler_obj.update_match(data, match_id)

                return captured.get(
                    "resp", json_response(500, {"error": "Errore imprevisto."})
                )

            if method == "DELETE":
                reservation_prefix = "/api/booking/reservations/"
                if not path.startswith(reservation_prefix) or not path[len(reservation_prefix):]:
                    return json_response(404, {"error": "Risorsa non trovata."})
                token = norm_headers.get("x-admin-token", "")
                is_admin = bool(token) and token in app.tokens
                reservation_token = norm_headers.get("x-reservation-token", "")
                captured = {}
                helper_cls = make_handler(app)
                handler_obj = object.__new__(helper_cls)
                handler_obj.send_json = lambda status, value: captured.update(
                    {"resp": json_response(status, value)}
                )
                handler_obj.remove_booking_reservation(
                    unquote(path[len(reservation_prefix):]),
                    reservation_token,
                    is_admin,
                )
                return captured.get(
                    "resp", json_response(500, {"error": "Errore imprevisto."})
                )

            return json_response(405, {"error": "Metodo non consentito."})

    except Exception as error:
        traceback.print_exception(type(error), error, error.__traceback__)
        return json_response(500, {"error": "Errore durante l'elaborazione della richiesta."})


def create_wsgi_app(data_directory, admin_password):
    app_instance = App(data_directory, admin_password)

    def application(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path_info = environ.get("PATH_INFO", "/")
        query_string = environ.get("QUERY_STRING", "")
        full_path = f"{path_info}?{query_string}" if query_string else path_info

        try:
            length = int(environ.get("CONTENT_LENGTH") or "0")
        except ValueError:
            length = 0
        body_bytes = environ["wsgi.input"].read(length) if length > 0 else b""

        headers = {}
        for key, value in environ.items():
            if key.startswith("HTTP_"):
                header_name = key[5:].replace("_", "-").lower()
                headers[header_name] = value

        status, resp_headers, body = dispatch_request(
            app_instance, method, full_path, headers, body_bytes
        )
        status_text = {
            200: "200 OK",
            201: "201 Created",
            400: "400 Bad Request",
            401: "401 Unauthorized",
            404: "404 Not Found",
            405: "405 Method Not Allowed",
            409: "409 Conflict",
            413: "413 Payload Too Large",
            500: "500 Internal Server Error",
        }.get(status, f"{status} Status")

        final_headers = list(resp_headers) + [("Content-Length", str(len(body)))]
        start_response(status_text, final_headers)
        return [body]

    return application

if __name__ == "__main__":
    main()

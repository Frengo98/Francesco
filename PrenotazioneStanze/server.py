import argparse
import copy
import getpass
import io
import json
import os
import re
import secrets
import threading
import traceback
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
DATA_DIRECTORY = ROOT / "data"
DATA_PATH = DATA_DIRECTORY / "prenotazioni.json"
ROOMS = [
    {"id": "cappella", "name": "Cappella"},
    {"id": "chiesa", "name": "Chiesa"},
    {"id": "giovanni-paolo-ii", "name": "Giovanni Paolo II"},
    {"id": "stanza-1-piano-meno-1", "name": "Stanza 1 (piano -1)"},
    {"id": "stanza-2-piano-meno-1", "name": "Stanza 2 (piano -1)"},
    {"id": "stanza-1-piano-1", "name": "Stanza 1 (piano 1)"},
    {"id": "stanza-2-piano-1", "name": "Stanza 2 (piano 1)"},
    {"id": "antisagrestia", "name": "Antisagrestia"},
    {"id": "teatro", "name": "Teatro"},
    {"id": "campo-verde", "name": "Campo verde"},
    {"id": "campo-rosso", "name": "Campo rosso"},
]
WEEKDAY_NAMES = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")
MAX_RECURRING_BOOKINGS = 52


class BookingConflict(ValueError):
    pass


class BookingApp:
    def __init__(self, manager_password, data_directory=DATA_DIRECTORY):
        self.data_directory = Path(data_directory).resolve()
        self.data_directory.mkdir(parents=True, exist_ok=True)
        self.data_path = self.data_directory / "prenotazioni.json"
        self.excel_path = self.data_directory / "prenotazioni.xlsx"
        self.manager_password = manager_password
        self.manager_tokens = set()
        self.lock = threading.RLock()
        if self.data_path.exists():
            contents = self.data_path.read_text(encoding="utf-8")
            stored = json.loads(contents) if contents.strip() else []
        else:
            stored = []
        if isinstance(stored, list):
            stored_bookings = stored
            stored_groups = []
            stored_users = []
            stored_contacts = []
        elif isinstance(stored, dict):
            stored_bookings = stored.get("bookings", [])
            stored_groups = stored.get("groups", [])
            stored_users = stored.get("users", [])
            stored_contacts = stored.get("contacts", [])
        else:
            raise ValueError("Il file delle prenotazioni contiene un formato non valido.")
        if (
            not isinstance(stored_bookings, list)
            or not all(isinstance(item, dict) for item in stored_bookings)
            or any(
                not isinstance(values, list) or not all(isinstance(item, str) for item in values)
                for values in (stored_groups, stored_users, stored_contacts)
            )
        ):
            raise ValueError("Il file delle prenotazioni contiene un formato non valido.")
        self.bookings = []
        migrated_groups, migrated_users, migrated_contacts = [], [], []
        for booking in stored_bookings:
            migrated = self.migrate_booking(booking)
            self.bookings.append(migrated)
            for value, collection in (
                (migrated["groupName"], migrated_groups),
                (migrated["userName"], migrated_users),
                (migrated["contactPerson"], migrated_contacts),
            ):
                if value and value not in collection:
                    collection.append(value)
        self.groups = list(dict.fromkeys([*stored_groups, *migrated_groups]))
        self.users = list(dict.fromkeys([*stored_users, *migrated_users]))
        self.contacts = list(dict.fromkeys([*stored_contacts, *migrated_contacts]))
        self.save()

    @staticmethod
    def migrate_booking(booking):
        if "startDate" in booking and "endDate" in booking:
            return booking
        booked_date = str(booking.get("date") or "")
        start_time = str(booking.get("startTime") or booking.get("start") or booking.get("time") or "")
        end_time = str(booking.get("endTime") or booking.get("end") or "")
        if not end_time:
            try:
                end_time = (
                    datetime.strptime(start_time, "%H:%M") + timedelta(minutes=60)
                ).strftime("%H:%M")
            except ValueError:
                end_time = start_time
        user_name = str(booking.get("userName") or booking.get("name") or "")
        group_name = str(
            booking.get("groupName") or booking.get("activity") or "Prenotazione precedente"
        )
        return {
            "id": str(booking.get("id") or secrets.token_hex(8)),
            "roomId": str(booking.get("roomId") or ""),
            "roomName": str(booking.get("roomName") or "Stanza precedente"),
            "startDate": booked_date,
            "endDate": booked_date,
            "startTime": start_time,
            "endTime": end_time,
            "userName": user_name,
            "groupName": group_name,
            "contactPerson": str(booking.get("contactPerson") or user_name),
            "eventDescription": str(booking.get("eventDescription") or ""),
            "createdAt": booking.get("createdAt"),
        }

    def save(self, bookings=None, groups=None, users=None, contacts=None):
        candidate_bookings = self.bookings if bookings is None else bookings
        candidate_groups = self.groups if groups is None else groups
        candidate_users = self.users if users is None else users
        candidate_contacts = self.contacts if contacts is None else contacts
        temporary_path = self.data_path.with_name(self.data_path.name + ".tmp")
        excel_temporary_path = self.excel_path.with_name(self.excel_path.name + ".tmp")
        try:
            temporary_path.write_text(
                json.dumps(
                    {
                        "bookings": candidate_bookings,
                        "groups": candidate_groups,
                        "users": candidate_users,
                        "contacts": candidate_contacts,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            self.write_excel(excel_temporary_path, candidate_bookings)
            temporary_path.replace(self.data_path)
            excel_temporary_path.replace(self.excel_path)
        except OSError:
            for path in (temporary_path, excel_temporary_path):
                if path.exists():
                    path.unlink()
            raise
        self.bookings = candidate_bookings
        self.groups = candidate_groups
        self.users = candidate_users
        self.contacts = candidate_contacts

    def latest_booking_created_at(self):
        latest_value = None
        latest_timestamp = None
        for booking in self.bookings:
            value = booking.get("createdAt")
            if not isinstance(value, str):
                continue
            try:
                timestamp = datetime.fromisoformat(value).timestamp()
            except (OverflowError, OSError, ValueError):
                continue
            if latest_timestamp is None or timestamp > latest_timestamp:
                latest_timestamp = timestamp
                latest_value = value
        return latest_value

    @staticmethod
    def write_excel(path, bookings):
        namespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        relationships = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        package_relationships = "http://schemas.openxmlformats.org/package/2006/relationships"
        content_types = "http://schemas.openxmlformats.org/package/2006/content-types"
        ET.register_namespace("", namespace)
        ET.register_namespace("r", relationships)

        headers = (
            "Codice", "Stanza", "Dal", "Al", "Ora inizio", "Ora fine",
            "Gruppo parrocchiale", "Descrizione evento", "Utente", "Referente", "Inserita il",
        )
        keys = (
            "id", "roomName", "startDate", "endDate", "startTime", "endTime",
            "groupName", "eventDescription", "userName", "contactPerson", "createdAt",
        )
        worksheet = ET.Element("{{{}}}worksheet".format(namespace))
        sheet_data = ET.SubElement(worksheet, "{{{}}}sheetData".format(namespace))
        rows = [headers]
        rows.extend(
            [booking.get(key, "") for key in keys]
            for booking in bookings
        )
        for row_number, values in enumerate(rows, 1):
            row = ET.SubElement(
                sheet_data, "{{{}}}row".format(namespace), {"r": str(row_number)}
            )
            for column_number, value in enumerate(values, 1):
                column = ""
                index = column_number
                while index:
                    index, remainder = divmod(index - 1, 26)
                    column = chr(65 + remainder) + column
                cell = ET.SubElement(
                    row,
                    "{{{}}}c".format(namespace),
                    {"r": "{}{}".format(column, row_number), "t": "inlineStr"},
                )
                inline_string = ET.SubElement(cell, "{{{}}}is".format(namespace))
                text = ET.SubElement(inline_string, "{{{}}}t".format(namespace))
                text.text = "".join(
                    character
                    for character in ("" if value is None else str(value))
                    if character in "\t\n\r"
                    or 0x20 <= ord(character) <= 0xD7FF
                    or 0xE000 <= ord(character) <= 0xFFFD
                    or 0x10000 <= ord(character) <= 0x10FFFF
                )

        workbook = ET.Element("{{{}}}workbook".format(namespace))
        sheets = ET.SubElement(workbook, "{{{}}}sheets".format(namespace))
        ET.SubElement(
            sheets,
            "{{{}}}sheet".format(namespace),
            {
                "name": "Prenotazioni",
                "sheetId": "1",
                "{{{}}}id".format(relationships): "rId1",
            },
        )
        package_rels = ET.Element("{{{}}}Relationships".format(package_relationships))
        ET.SubElement(
            package_rels,
            "{{{}}}Relationship".format(package_relationships),
            {
                "Id": "rId1",
                "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
                "Target": "xl/workbook.xml",
            },
        )
        workbook_rels = ET.Element("{{{}}}Relationships".format(package_relationships))
        ET.SubElement(
            workbook_rels,
            "{{{}}}Relationship".format(package_relationships),
            {
                "Id": "rId1",
                "Type": relationships + "/worksheet",
                "Target": "worksheets/sheet1.xml",
            },
        )
        types = ET.Element("{{{}}}Types".format(content_types))
        ET.SubElement(
            types,
            "{{{}}}Default".format(content_types),
            {
                "Extension": "rels",
                "ContentType": "application/vnd.openxmlformats-package.relationships+xml",
            },
        )
        ET.SubElement(
            types,
            "{{{}}}Default".format(content_types),
            {"Extension": "xml", "ContentType": "application/xml"},
        )
        ET.SubElement(
            types,
            "{{{}}}Override".format(content_types),
            {
                "PartName": "/xl/workbook.xml",
                "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
            },
        )
        ET.SubElement(
            types,
            "{{{}}}Override".format(content_types),
            {
                "PartName": "/xl/worksheets/sheet1.xml",
                "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml",
            },
        )
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "[Content_Types].xml",
                ET.tostring(types, encoding="utf-8", xml_declaration=True),
            )
            archive.writestr(
                "_rels/.rels",
                ET.tostring(package_rels, encoding="utf-8", xml_declaration=True),
            )
            archive.writestr(
                "xl/_rels/workbook.xml.rels",
                ET.tostring(workbook_rels, encoding="utf-8", xml_declaration=True),
            )
            archive.writestr(
                "xl/workbook.xml",
                ET.tostring(workbook, encoding="utf-8", xml_declaration=True),
            )
            archive.writestr(
                "xl/worksheets/sheet1.xml",
                ET.tostring(worksheet, encoding="utf-8", xml_declaration=True),
            )


def parse_date(value, allow_past=False):
    try:
        selected = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("Inserisci una data valida.")
    if selected.isoformat() != value:
        raise ValueError("Inserisci una data valida.")
    if not allow_past and selected < date.today():
        raise ValueError("Non è possibile prenotare una data passata.")
    return selected


def parse_time(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{2}:\d{2}", value):
        raise ValueError("Inserisci un orario valido.")
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        raise ValueError("Inserisci un orario valido.")


def booking_datetimes(booking):
    start = datetime.combine(
        parse_date(booking["startDate"], allow_past=True), parse_time(booking["startTime"])
    )
    end = datetime.combine(
        parse_date(booking["endDate"], allow_past=True), parse_time(booking["endTime"])
    )
    return start, end


def make_handler(app):
    class RequestHandler(BaseHTTPRequestHandler):
        def send_json(self, status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def read_json(self):
            length = int(self.headers.get("Content-Length", "0"))
            if length > 16_384:
                raise ValueError("La richiesta è troppo grande.")
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def send_static(self, filename):
            path = PUBLIC / filename
            if not path.is_file():
                self.send_json(404, {"error": "Risorsa non trovata."})
                return
            content_types = {
                ".html": "text/html; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".js": "text/javascript; charset=utf-8",
                ".png": "image/png",
                ".webmanifest": "application/manifest+json; charset=utf-8",
            }
            body = path.read_bytes()
            self.send_response(200)
            self.send_header(
                "Content-Type", content_types.get(path.suffix, "application/octet-stream")
            )
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def is_manager(self):
            token = self.headers.get("X-Manager-Token", "")
            return bool(token) and token in app.manager_tokens

        def require_manager(self):
            if not self.is_manager():
                self.send_json(401, {"error": "Accesso manager richiesto."})
                return False
            return True

        def do_GET(self):
            path = urlsplit(self.path)
            if path.path == "/":
                self.send_static("index.html")
            elif path.path in (
                "/app.js",
                "/style.css",
                "/images/church-logo.png",
                "/images/screenshot.png",
                "/manifest.webmanifest",
                "/icon-192.png",
                "/icon-512.png",
            ):
                self.send_static(path.path.lstrip("/"))
            elif path.path == "/api/config":
                self.send_json(200, {"rooms": ROOMS})
            elif path.path == "/api/groups":
                with app.lock:
                    self.send_json(200, {"groups": list(app.groups)})
            elif path.path == "/api/directory":
                with app.lock:
                    self.send_json(
                        200,
                        {
                            "groups": list(app.groups),
                            "users": list(app.users),
                            "contacts": list(app.contacts),
                        },
                    )
            elif path.path == "/api/calendar":
                self.get_public_calendar()
            elif path.path == "/api/bookings":
                if self.require_manager():
                    with app.lock:
                        bookings = sorted(
                            copy.deepcopy(app.bookings),
                            key=lambda item: (
                                item["startDate"],
                                item["startTime"],
                                item["roomName"],
                            ),
                        )
                    self.send_json(200, {"bookings": bookings})
            else:
                self.send_json(404, {"error": "Risorsa non trovata."})

        def get_public_calendar(self):
            today = date.today().isoformat()
            with app.lock:
                bookings = [
                    {
                        "id": item["id"],
                        "roomId": item["roomId"],
                        "roomName": item["roomName"],
                        "startDate": item["startDate"],
                        "endDate": item["endDate"],
                        "startTime": item["startTime"],
                        "endTime": item["endTime"],
                        "groupName": item["groupName"],
                        "eventDescription": item.get("eventDescription", ""),
                        "userName": item["userName"],
                        "contactPerson": item["contactPerson"],
                        "createdAt": item.get("createdAt"),
                    }
                    for item in app.bookings
                    if item["endDate"] >= today
                ]
                last_updated = app.latest_booking_created_at()
            bookings.sort(
                key=lambda item: (item["startDate"], item["startTime"], item["roomName"])
            )
            self.send_json(
                200,
                {
                    "bookings": bookings,
                    "lastUpdated": last_updated,
                },
            )

        def do_POST(self):
            path = urlsplit(self.path).path
            if path == "/api/login":
                self.manager_login()
                return
            if path == "/api/logout":
                if self.require_manager():
                    app.manager_tokens.discard(self.headers.get("X-Manager-Token", ""))
                    self.send_json(200, {"ok": True})
                return
            collection = {
                "/api/groups": "groups",
                "/api/users": "users",
                "/api/contacts": "contacts",
            }.get(path)
            if collection:
                if not self.require_manager():
                    return
                self.add_directory_item(collection)
                return
            if path != "/api/bookings":
                self.send_json(404, {"error": "Risorsa non trovata."})
                return
            try:
                body = self.read_json()
                booking = self.validate_booking(body)
                bookings = self.build_booking_series(body, booking)
                with app.lock:
                    for index, item in enumerate(bookings):
                        self.ensure_no_overlap(item, additional_bookings=bookings[:index])
                    app.save(bookings=[*app.bookings, *bookings])
                self.send_json(
                    201,
                    {
                        "confirmationCode": bookings[0]["id"].upper(),
                        "roomName": bookings[0]["roomName"],
                        "startDate": bookings[0]["startDate"],
                        "endDate": bookings[0]["endDate"],
                        "startTime": bookings[0]["startTime"],
                        "endTime": bookings[0]["endTime"],
                        "bookingCount": len(bookings),
                        "firstDate": bookings[0]["startDate"],
                        "lastDate": bookings[-1]["startDate"],
                    },
                )
            except BookingConflict as error:
                self.send_json(409, {"error": str(error)})
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
                self.send_json(400, {"error": str(error) or "La richiesta non è valida."})
            except OSError:
                self.send_json(500, {"error": "Non è stato possibile salvare la prenotazione."})

        def do_PUT(self):
            prefix = "/api/bookings/"
            path = urlsplit(self.path).path
            if not path.startswith(prefix) or not path[len(prefix):]:
                self.send_json(404, {"error": "Risorsa non trovata."})
                return
            booking_id = unquote(path[len(prefix):])
            try:
                with app.lock:
                    index = next(
                        (i for i, item in enumerate(app.bookings) if item["id"] == booking_id),
                        None,
                    )
                    if index is None:
                        self.send_json(404, {"error": "Prenotazione non trovata."})
                        return
                    booking = self.validate_booking(
                        self.read_json(),
                        allow_past=True,
                        existing_booking=app.bookings[index],
                    )
                    booking["id"] = booking_id
                    booking["createdAt"] = app.bookings[index].get("createdAt")
                    self.ensure_no_overlap(booking, exclude_id=booking_id)
                    candidate = copy.deepcopy(app.bookings)
                    candidate[index] = booking
                    app.save(bookings=candidate)
                self.send_json(200, booking)
            except BookingConflict as error:
                self.send_json(409, {"error": str(error)})
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
                self.send_json(400, {"error": str(error) or "La richiesta non è valida."})
            except OSError:
                self.send_json(500, {"error": "Non è stato possibile salvare la modifica."})

        def do_DELETE(self):
            path = urlsplit(self.path).path
            collection = {
                "/api/groups": "groups",
                "/api/users": "users",
                "/api/contacts": "contacts",
            }.get(path)
            if collection:
                if not self.require_manager():
                    return
                self.remove_directory_item(collection)
                return

            prefix = "/api/bookings/"
            if not path.startswith(prefix) or not path[len(prefix):]:
                self.send_json(404, {"error": "Risorsa non trovata."})
                return
            if not self.require_manager():
                return
            booking_id = unquote(path[len(prefix):])
            with app.lock:
                candidate = [
                    item for item in app.bookings if item["id"] != booking_id
                ]
                if len(candidate) == len(app.bookings):
                    self.send_json(404, {"error": "Prenotazione non trovata."})
                    return
                try:
                    app.save(bookings=candidate)
                except OSError:
                    self.send_json(
                        500, {"error": "Non è stato possibile annullare la prenotazione."}
                    )
                    return
            self.send_json(200, {"ok": True})

        def remove_directory_item(self, collection):
            labels = {
                "groups": ("il gruppo", "Il gruppo", 120),
                "users": ("l'utente", "L'utente", 100),
                "contacts": ("il referente", "Il referente", 100),
            }
            prompt_label, sentence_label, maximum = labels[collection]
            try:
                body = self.read_json()
                if not isinstance(body, dict):
                    raise ValueError("La richiesta non è valida.")
                name = self.required_text(
                    body.get("name"), "Seleziona {} da rimuovere.".format(prompt_label), maximum
                )
                with app.lock:
                    current = getattr(app, collection)
                    candidate = [
                        item for item in current if item.casefold() != name.casefold()
                    ]
                    if len(candidate) == len(current):
                        self.send_json(
                            404, {"error": "{} non è presente.".format(sentence_label)}
                        )
                        return
                    app.save(**{collection: candidate})
                    self.send_json(
                        200,
                        {
                            "groups": list(app.groups),
                            "users": list(app.users),
                            "contacts": list(app.contacts),
                        },
                    )
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
                self.send_json(400, {"error": str(error) or "La richiesta non è valida."})
            except OSError:
                self.send_json(
                    500,
                    {
                        "error": "Non è stato possibile rimuovere {}.".format(prompt_label)
                    },
                )

        def manager_login(self):
            try:
                body = self.read_json()
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
                self.send_json(400, {"error": str(error) or "La richiesta non è valida."})
                return
            if (
                not isinstance(body, dict)
                or not isinstance(body.get("password"), str)
                or not secrets.compare_digest(body["password"], app.manager_password)
            ):
                self.send_json(401, {"error": "Password manager non corretta."})
                return
            token = secrets.token_hex(24)
            app.manager_tokens.add(token)
            self.send_json(200, {"token": token})

        def add_directory_item(self, collection):
            labels = {
                "groups": ("gruppo", 120),
                "users": ("utente", 100),
                "contacts": ("referente", 100),
            }
            label, maximum = labels[collection]
            try:
                body = self.read_json()
                if not isinstance(body, dict):
                    raise ValueError("La richiesta non è valida.")
                name = self.required_text(
                    body.get("name"), "Inserisci il nome {}.".format(label), maximum
                )
                with app.lock:
                    current = getattr(app, collection)
                    if any(item.casefold() == name.casefold() for item in current):
                        self.send_json(
                            409, {"error": "Questo {} è già presente.".format(label)}
                        )
                        return
                    app.save(**{collection: [*current, name]})
                    self.send_json(
                        201,
                        {
                            "groups": list(app.groups),
                            "users": list(app.users),
                            "contacts": list(app.contacts),
                        },
                    )
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
                self.send_json(400, {"error": str(error) or "La richiesta non è valida."})
            except OSError:
                self.send_json(
                    500, {"error": "Non è stato possibile salvare il {}.".format(label)}
                )

        def validate_booking(self, body, allow_past=False, existing_booking=None):
            if not isinstance(body, dict):
                raise ValueError("La richiesta non è valida.")
            start_date = parse_date(body.get("startDate"), allow_past=allow_past).isoformat()
            end_date = parse_date(body.get("endDate"), allow_past=allow_past).isoformat()
            start_time = str(body.get("startTime") or "")
            end_time = str(body.get("endTime") or "")
            start = datetime.combine(date.fromisoformat(start_date), parse_time(start_time))
            end = datetime.combine(date.fromisoformat(end_date), parse_time(end_time))
            if end <= start:
                raise ValueError("Data e orario di fine devono essere successivi all'inizio.")
            if not allow_past and start < datetime.now().replace(second=0, microsecond=0):
                raise ValueError("Non è possibile prenotare un orario già passato.")
            room_id = str(body.get("roomId") or "")
            room = next((item for item in ROOMS if item["id"] == room_id), None)
            if room is None:
                raise ValueError("Seleziona una stanza valida.")
            user_name = self.required_text(
                body.get("userName"), "Inserisci il tuo nome utente.", 100
            )
            group_name = self.required_text(body.get("groupName"), "Seleziona il gruppo.", 120)
            contact_person = self.required_text(
                body.get("contactPerson"), "Inserisci il referente.", 100
            )
            event_description = body.get("eventDescription", "")
            if not isinstance(event_description, str):
                raise ValueError("La descrizione dell'evento non è valida.")
            event_description = event_description.strip()
            if len(event_description) > 500:
                raise ValueError("La descrizione dell'evento non può superare 500 caratteri.")
            if not any(item.casefold() == group_name.casefold() for item in app.groups) and not (
                existing_booking
                and group_name.casefold() == existing_booking["groupName"].casefold()
            ):
                raise ValueError("Seleziona un gruppo parrocchiale dall'elenco.")
            if not any(item.casefold() == user_name.casefold() for item in app.users) and not (
                existing_booking
                and user_name.casefold() == existing_booking["userName"].casefold()
            ):
                raise ValueError("Seleziona un utente dall'elenco.")
            if not any(item.casefold() == contact_person.casefold() for item in app.contacts) and not (
                existing_booking
                and contact_person.casefold() == existing_booking["contactPerson"].casefold()
            ):
                raise ValueError("Seleziona un referente dall'elenco.")
            return {
                "id": secrets.token_hex(8),
                "roomId": room_id,
                "roomName": room["name"],
                "startDate": start_date,
                "endDate": end_date,
                "startTime": start_time,
                "endTime": end_time,
                "userName": user_name,
                "groupName": group_name,
                "eventDescription": event_description,
                "contactPerson": contact_person,
                "createdAt": datetime.now().astimezone().isoformat(timespec="seconds"),
            }

        def build_booking_series(self, body, booking):
            weekday_value = body.get("repeatWeekday")
            if weekday_value in (None, ""):
                return [booking]
            if not isinstance(weekday_value, str) or not re.fullmatch(r"[0-6]", weekday_value):
                raise ValueError("Seleziona un giorno della settimana valido.")
            if not isinstance(body.get("repeatUntil"), str):
                raise ValueError("Indica la data finale della ripetizione.")

            weekday = int(weekday_value)
            last_start_date = parse_date(body["repeatUntil"])
            first_start_date = parse_date(booking["startDate"])
            first_start_date += timedelta(days=(weekday - first_start_date.weekday()) % 7)
            if first_start_date > last_start_date:
                raise ValueError("La data finale deve includere almeno una ripetizione.")

            duration = (
                date.fromisoformat(booking["endDate"])
                - date.fromisoformat(booking["startDate"])
            )
            if duration.days >= 7:
                raise ValueError(
                    "La durata di un evento ripetuto deve essere inferiore a 7 giorni."
                )
            occurrence_count = (last_start_date - first_start_date).days // 7 + 1
            if occurrence_count > MAX_RECURRING_BOOKINGS:
                raise ValueError(
                    "Puoi creare al massimo {} occorrenze alla volta.".format(
                        MAX_RECURRING_BOOKINGS
                    )
                )

            bookings = []
            for occurrence_index in range(occurrence_count):
                occurrence_start = first_start_date + timedelta(days=7 * occurrence_index)
                occurrence = dict(booking)
                occurrence["id"] = secrets.token_hex(8)
                occurrence["startDate"] = occurrence_start.isoformat()
                occurrence["endDate"] = (occurrence_start + duration).isoformat()
                bookings.append(occurrence)
            return bookings

        def ensure_no_overlap(self, candidate, exclude_id=None, additional_bookings=()):
            start, end = booking_datetimes(candidate)
            for existing in [*app.bookings, *additional_bookings]:
                if existing["id"] == exclude_id or existing["roomId"] != candidate["roomId"]:
                    continue
                existing_start, existing_end = booking_datetimes(existing)
                if start < existing_end and end > existing_start:
                    raise BookingConflict(
                        "La stanza è già prenotata in una parte di questo intervallo."
                    )

        @staticmethod
        def required_text(value, message, maximum):
            text = str(value or "").strip()
            if not text:
                raise ValueError(message)
            if len(text) > maximum:
                raise ValueError("Uno dei campi di testo supera la lunghezza massima.")
            return text

        def log_message(self, format_string, *args):
            print("{} - {}".format(self.address_string(), format_string % args))

    return RequestHandler


def main():
    parser = argparse.ArgumentParser(description="Server locale delle prenotazioni.")
    parser.add_argument("--listen-url", default="http://localhost:8766/")
    parser.add_argument("--data-directory", default=str(DATA_DIRECTORY))
    args = parser.parse_args()

    manager_password = os.environ.get("ROOMS_MANAGER_PASSWORD")
    if not manager_password or not manager_password.strip():
        manager_password = getpass.getpass("Imposta la password manager per questa sessione: ")
    if not manager_password or not manager_password.strip():
        parser.error("La password manager non può essere vuota.")

    parsed_url = urlsplit(args.listen_url)
    if parsed_url.scheme != "http" or not parsed_url.hostname or not parsed_url.port:
        parser.error("--listen-url deve essere un URL HTTP con host e porta, ad esempio http://localhost:8766/")
    host = "" if parsed_url.hostname in ("+", "*") else parsed_url.hostname
    app = BookingApp(manager_password, args.data_directory)
    server = ThreadingHTTPServer((host, parsed_url.port), make_handler(app))
    print("Prenotazione stanze disponibile su {}".format(args.listen_url))
    print("File Excel: {}".format(app.excel_path))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer arrestato.")
    finally:
        server.server_close()


def dispatch_request(app, method, raw_path, headers, body_bytes):
    response = {}
    handler_class = make_handler(app)
    handler = object.__new__(handler_class)
    handler.command = method.upper()
    handler.path = raw_path
    handler.headers = headers
    handler.rfile = io.BytesIO(body_bytes)

    def send_json(status, payload):
        response.update(
            status=status,
            headers=[
                ("Content-Type", "application/json; charset=utf-8"),
                ("Cache-Control", "no-store"),
            ],
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        )

    def send_static(filename):
        file_path = (PUBLIC / filename).resolve()
        if PUBLIC.resolve() not in file_path.parents or not file_path.is_file():
            send_json(404, {"error": "Risorsa non trovata."})
            return
        content_types = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".png": "image/png",
            ".webmanifest": "application/manifest+json; charset=utf-8",
        }
        response.update(
            status=200,
            headers=[(
                "Content-Type",
                content_types.get(file_path.suffix, "application/octet-stream"),
            )],
            body=file_path.read_bytes(),
        )

    handler.send_json = send_json
    handler.send_static = send_static
    if handler.command == "GET":
        handler.do_GET()
    elif handler.command == "POST":
        handler.do_POST()
    elif handler.command == "PUT":
        handler.do_PUT()
    elif handler.command == "DELETE":
        handler.do_DELETE()
    else:
        send_json(405, {"error": "Metodo non consentito."})

    if not response:
        send_json(500, {"error": "Errore durante l'elaborazione della richiesta."})
    return response["status"], response["headers"], response["body"]


def create_wsgi_app(data_directory, manager_password):
    if not isinstance(manager_password, str) or not manager_password.strip():
        raise ValueError("La password manager non può essere vuota.")
    app = BookingApp(manager_password, data_directory)

    def application(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path_info = environ.get("PATH_INFO", "/")
        query_string = environ.get("QUERY_STRING", "")
        raw_path = "{}?{}".format(path_info, query_string) if query_string else path_info
        try:
            content_length = int(environ.get("CONTENT_LENGTH") or "0")
        except ValueError:
            content_length = 0

        headers = {}
        for key, value in environ.items():
            if key.startswith("HTTP_"):
                name = key[5:].replace("_", "-").title()
                headers[name] = value
        headers["Content-Length"] = str(content_length)

        body_bytes = b""
        if 0 < content_length <= 16_384:
            body_bytes = environ["wsgi.input"].read(content_length)

        try:
            status, response_headers, body = dispatch_request(
                app, method, raw_path, headers, body_bytes
            )
        except Exception as error:
            traceback.print_exception(type(error), error, error.__traceback__)
            status = 500
            response_headers = [("Content-Type", "application/json; charset=utf-8")]
            body = json.dumps(
                {"error": "Errore durante l'elaborazione della richiesta."},
                ensure_ascii=False,
            ).encode("utf-8")

        status_text = {
            200: "200 OK",
            201: "201 Created",
            400: "400 Bad Request",
            401: "401 Unauthorized",
            404: "404 Not Found",
            405: "405 Method Not Allowed",
            409: "409 Conflict",
            500: "500 Internal Server Error",
        }.get(status, "{} Status".format(status))
        response_headers = list(response_headers) + [("Content-Length", str(len(body)))]
        start_response(status_text, response_headers)
        return [body]

    return application


if __name__ == "__main__":
    main()

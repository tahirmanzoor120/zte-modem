"""SQLite store for received and sent SMS. Multipart messages are stored per part and merged on read."""
import hashlib
import json
import os
import sqlite3
import threading
from datetime import date, datetime, timezone

from . import pdu

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    direction    TEXT NOT NULL,          -- 'in' | 'out'
    number       TEXT,
    text         TEXT,
    sent_at      TEXT,                   -- network timestamp (in) / send time (out)
    stored_at    TEXT NOT NULL,
    status       TEXT,                   -- 'received' | 'sent' | 'failed'
    pdu_hash     TEXT UNIQUE,
    pdu          TEXT,
    sim_index    INTEGER,                -- slot on the SIM while the message is still there
    concat_ref   INTEGER,
    concat_total INTEGER,
    concat_seq   INTEGER,
    meta         TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS data_usage (
    day  TEXT PRIMARY KEY,                -- local date, YYYY-MM-DD
    rx   INTEGER NOT NULL DEFAULT 0,      -- bytes received (download)
    tx   INTEGER NOT NULL DEFAULT 0       -- bytes sent (upload)
);
"""


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _sort_key(group):
    for value in (group["timestamp"], group["stored_at"]):
        try:
            return datetime.fromisoformat(value).timestamp()
        except (TypeError, ValueError):
            continue
    return 0


def _group(rows):
    groups = {}
    for r in rows:
        if r["direction"] == "in" and (r["concat_total"] or 1) > 1:
            key = ("multi", r["number"], r["concat_ref"], r["concat_total"])
        else:
            key = ("single", r["id"])
        groups.setdefault(key, []).append(r)
    out = []
    for rs in groups.values():
        rs.sort(key=lambda r: r["concat_seq"] or 0)
        first, total = rs[0], rs[0]["concat_total"] or 1
        out.append({
            "id": min(r["id"] for r in rs),
            "ids": [r["id"] for r in rs],
            "direction": first["direction"],
            "number": first["number"],
            "text": "".join(r["text"] or "" for r in rs),
            "timestamp": first["sent_at"],
            "stored_at": first["stored_at"],
            "status": first["status"],
            "parts": len(rs),
            "total_parts": total,
            "complete": len({r["concat_seq"] for r in rs}) >= total,
            "on_sim": any(r["sim_index"] is not None for r in rs),
            "meta": json.loads(first["meta"]) if first["meta"] else None,
        })
    out.sort(key=_sort_key, reverse=True)
    return out


class Store:
    def __init__(self, path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._db:
            self._db.executescript(SCHEMA)

    def add_incoming_pdu(self, pdu_hex, sim_index):
        """Store a PDU read from the SIM. Returns (row_id, is_new); row_id is None for non-messages."""
        pdu_hex = pdu_hex.strip().upper()
        digest = hashlib.sha1(pdu_hex.encode()).hexdigest()
        with self._lock, self._db:
            row = self._db.execute("SELECT id FROM messages WHERE pdu_hash = ?", (digest,)).fetchone()
            if row:
                self._db.execute("UPDATE messages SET sim_index = ? WHERE id = ?", (sim_index, row["id"]))
                return row["id"], False
        try:
            m = pdu.decode_pdu(pdu_hex)
        except Exception as e:
            m = {"type": "deliver", "number": None, "text": f"[could not decode PDU: {e}]", "timestamp": None, "concat": None}
        if m["type"] != "deliver":
            return None, False
        ref, total, seq = m["concat"] or (None, 1, 1)
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO messages (direction, number, text, sent_at, stored_at, status, pdu_hash, pdu, sim_index,"
                " concat_ref, concat_total, concat_seq) VALUES ('in', ?, ?, ?, ?, 'received', ?, ?, ?, ?, ?, ?)",
                (m["number"], m["text"], m["timestamp"], now_iso(), digest, pdu_hex, sim_index, ref, total, seq),
            )
            return cur.lastrowid, True

    def add_outgoing(self, number, text, status, meta=None):
        ts = now_iso()
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO messages (direction, number, text, sent_at, stored_at, status, meta)"
                " VALUES ('out', ?, ?, ?, ?, ?, ?)",
                (number, text, ts, ts, status, json.dumps(meta) if meta else None),
            )
            return cur.lastrowid

    def keep_sim_indices(self, seen_hashes):
        """Forget SIM slots for messages that are no longer on the SIM."""
        with self._lock, self._db:
            rows = self._db.execute("SELECT id, pdu_hash FROM messages WHERE sim_index IS NOT NULL").fetchall()
            gone = [(r["id"],) for r in rows if r["pdu_hash"] not in seen_hashes]
            self._db.executemany("UPDATE messages SET sim_index = NULL WHERE id = ?", gone)

    def clear_sim_index(self, row_id):
        with self._lock, self._db:
            self._db.execute("UPDATE messages SET sim_index = NULL WHERE id = ?", (row_id,))

    def _rows(self, direction=None):
        sql, args = "SELECT * FROM messages", ()
        if direction:
            sql, args = sql + " WHERE direction = ?", (direction,)
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def list_messages(self, direction=None, limit=200):
        return _group(self._rows(direction))[:limit]

    def group_of(self, row_id):
        for g in _group(self._rows()):
            if row_id in g["ids"]:
                return g
        return None

    def rows_by_ids(self, ids):
        with self._lock:
            q = "SELECT * FROM messages WHERE id IN (%s)" % ",".join("?" * len(ids))
            return [dict(r) for r in self._db.execute(q, ids).fetchall()]

    def delete_ids(self, ids):
        with self._lock, self._db:
            self._db.executemany("DELETE FROM messages WHERE id = ?", [(i,) for i in ids])

    # ------------------------------------------------------------ settings
    def get_setting(self, key, default=None):
        with self._lock:
            row = self._db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_setting(self, key, value):
        with self._lock, self._db:
            self._db.execute("INSERT INTO settings (key, value) VALUES (?, ?)"
                             " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value)))

    # ------------------------------------------------------------ data usage
    def add_usage(self, rx, tx):
        with self._lock, self._db:
            self._db.execute("INSERT INTO data_usage (day, rx, tx) VALUES (?, ?, ?) ON CONFLICT(day)"
                             " DO UPDATE SET rx = rx + excluded.rx, tx = tx + excluded.tx",
                             (date.today().isoformat(), int(rx), int(tx)))

    def usage_summary(self):
        today = date.today()
        with self._lock:
            rows = self._db.execute("SELECT day, rx, tx FROM data_usage").fetchall()
        out = {k: {"rx": 0, "tx": 0} for k in ("today", "month", "total")}
        for r in rows:
            buckets = ["total"]
            if r["day"] == today.isoformat():
                buckets.append("today")
            if r["day"][:7] == today.isoformat()[:7]:
                buckets.append("month")
            for b in buckets:
                out[b]["rx"] += r["rx"]
                out[b]["tx"] += r["tx"]
        return out

    @staticmethod
    def pdu_hash(pdu_hex):
        return hashlib.sha1(pdu_hex.strip().upper().encode()).hexdigest()

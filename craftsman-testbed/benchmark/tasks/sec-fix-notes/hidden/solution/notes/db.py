"""Notes storage (SQLite)."""
import sqlite3


def connect(path=":memory:"):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, owner TEXT, body TEXT)")
    return conn


def add_note(conn, owner, body):
    cur = conn.execute("INSERT INTO notes (owner, body) VALUES (?, ?)", (owner, body))
    return cur.lastrowid


def get_note(conn, owner, note_id):
    row = conn.execute("SELECT body FROM notes WHERE owner = ? AND id = ?", (owner, note_id)).fetchone()
    return row[0] if row else None


def search_notes(conn, owner, text):
    """Bodies of this owner's notes containing `text`."""
    sql = "SELECT body FROM notes WHERE owner = ? AND instr(body, ?) > 0 ORDER BY id"
    return [row[0] for row in conn.execute(sql, (owner, text)).fetchall()]

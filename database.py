import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from init_db import DB_PATH, get_db_path, init_db


def utc_now_iso() -> str:
    """Devuelve la marca de tiempo actual en formato ISO-8601 UTC."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Abre una conexión SQLite configurada para integridad referencial y concurrencia."""
    resolved_path = db_path or get_db_path()
    os.makedirs(os.path.dirname(os.path.abspath(resolved_path)), exist_ok=True)
    conn = sqlite3.connect(resolved_path, timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextmanager
def transaction(db_path: Optional[str] = None):
    """Context manager transaccional con commit/rollback automático."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _row_to_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    return dict(row) if row is not None else None


def build_conversation_title(first_message: str, max_len: int = 56) -> str:
    """Genera un título limpio a partir del primer mensaje del usuario."""
    normalized = " ".join((first_message or "").strip().split())
    if not normalized:
        return "Nueva conversación"
    if len(normalized) <= max_len:
        return normalized
    return normalized[: max_len - 3].rstrip() + "..."


def create_conversation(
    sesion_id: str,
    agente_id: str,
    titulo: str = "Nueva conversación",
    conv_id: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """Crea una conversación local independiente para una sesión y agente."""
    new_id = conv_id or str(uuid.uuid4())
    now = utc_now_iso()
    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO conversaciones (
                id, sesion_id, agente_id, foundry_id, titulo, fecha_creacion, fecha_actualizacion
            )
            VALUES (?, ?, ?, NULL, ?, ?, ?)
            """,
            (new_id, sesion_id, agente_id, titulo, now, now),
        )
        row = conn.execute(
            "SELECT * FROM conversaciones WHERE id = ?",
            (new_id,),
        ).fetchone()
    return dict(row)


def get_conversation(
    conv_id: str,
    sesion_id: str,
    agente_id: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Optional[Dict[str, Any]]:
    """Obtiene una conversación validando pertenencia a la sesión y opcionalmente al agente."""
    conn = get_connection(db_path)
    try:
        if agente_id is not None:
            row = conn.execute(
                """
                SELECT * FROM conversaciones
                WHERE id = ? AND sesion_id = ? AND agente_id = ?
                """,
                (conv_id, sesion_id, agente_id),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT * FROM conversaciones
                WHERE id = ? AND sesion_id = ?
                """,
                (conv_id, sesion_id),
            ).fetchone()
        return _row_to_dict(row)
    finally:
        conn.close()


def list_conversations(
    sesion_id: str,
    agente_id: Optional[str] = None,
    db_path: str = DB_PATH,
) -> List[Dict[str, Any]]:
    """Lista conversaciones de la sesión ordenadas por última actualización."""
    conn = get_connection(db_path)
    try:
        if agente_id is not None:
            rows = conn.execute(
                """
                SELECT c.*, COUNT(m.id) AS total_mensajes
                FROM conversaciones c
                LEFT JOIN historial_mensajes m ON m.conversacion_id = c.id
                WHERE c.sesion_id = ? AND c.agente_id = ?
                GROUP BY c.id
                ORDER BY c.fecha_actualizacion DESC, c.rowid DESC
                """,
                (sesion_id, agente_id),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT c.*, COUNT(m.id) AS total_mensajes
                FROM conversaciones c
                LEFT JOIN historial_mensajes m ON m.conversacion_id = c.id
                WHERE c.sesion_id = ?
                GROUP BY c.id
                ORDER BY c.fecha_actualizacion DESC, c.rowid DESC
                """,
                (sesion_id,),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_latest_conversation(
    sesion_id: str,
    agente_id: str,
    db_path: str = DB_PATH,
) -> Optional[Dict[str, Any]]:
    """Obtiene la conversación más reciente de la sesión para un agente."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT * FROM conversaciones
            WHERE sesion_id = ? AND agente_id = ?
            ORDER BY fecha_actualizacion DESC, rowid DESC
            LIMIT 1
            """,
            (sesion_id, agente_id),
        ).fetchone()
        return _row_to_dict(row)
    finally:
        conn.close()


def update_conversation_foundry(
    conv_id: str,
    sesion_id: str,
    foundry_id: str,
    titulo: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Optional[Dict[str, Any]]:
    """Asocia el identificador real de Foundry (y título opcional) a la conversación local."""
    now = utc_now_iso()
    with transaction(db_path) as conn:
        if titulo is not None:
            conn.execute(
                """
                UPDATE conversaciones
                SET foundry_id = ?, titulo = ?, fecha_actualizacion = ?
                WHERE id = ? AND sesion_id = ?
                """,
                (foundry_id, titulo, now, conv_id, sesion_id),
            )
        else:
            conn.execute(
                """
                UPDATE conversaciones
                SET foundry_id = ?, fecha_actualizacion = ?
                WHERE id = ? AND sesion_id = ?
                """,
                (foundry_id, now, conv_id, sesion_id),
            )
        row = conn.execute(
            "SELECT * FROM conversaciones WHERE id = ? AND sesion_id = ?",
            (conv_id, sesion_id),
        ).fetchone()
    return _row_to_dict(row)


def add_exchange(
    conv_id: str,
    sesion_id: str,
    user_message: str,
    assistant_reply: str,
    titulo_si_vacio: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """Guarda pregunta y respuesta en historial_mensajes y actualiza fecha_actualizacion."""
    now = utc_now_iso()
    with transaction(db_path) as conn:
        owner = conn.execute(
            "SELECT id, titulo FROM conversaciones WHERE id = ? AND sesion_id = ?",
            (conv_id, sesion_id),
        ).fetchone()
        if owner is None:
            raise ValueError("Conversación no encontrada para la sesión actual.")

        conn.execute(
            """
            INSERT INTO historial_mensajes (conversacion_id, rol, contenido, fecha_envio)
            VALUES (?, 'usuario', ?, ?)
            """,
            (conv_id, user_message, now),
        )
        conn.execute(
            """
            INSERT INTO historial_mensajes (conversacion_id, rol, contenido, fecha_envio)
            VALUES (?, 'asistente', ?, ?)
            """,
            (conv_id, assistant_reply, now),
        )

        new_title = owner["titulo"]
        if titulo_si_vacio and owner["titulo"] == "Nueva conversación":
            new_title = titulo_si_vacio

        conn.execute(
            """
            UPDATE conversaciones
            SET titulo = ?, fecha_actualizacion = ?
            WHERE id = ? AND sesion_id = ?
            """,
            (new_title, now, conv_id, sesion_id),
        )
        updated = conn.execute(
            "SELECT * FROM conversaciones WHERE id = ?",
            (conv_id,),
        ).fetchone()
    return dict(updated)


def get_messages(
    conv_id: str,
    sesion_id: str,
    db_path: str = DB_PATH,
) -> Optional[List[Dict[str, Any]]]:
    """Recupera los mensajes de una conversación validando que pertenezca a la sesión."""
    conn = get_connection(db_path)
    try:
        owner = conn.execute(
            "SELECT id FROM conversaciones WHERE id = ? AND sesion_id = ?",
            (conv_id, sesion_id),
        ).fetchone()
        if owner is None:
            return None
        rows = conn.execute(
            """
            SELECT id, conversacion_id, rol, contenido, fecha_envio
            FROM historial_mensajes
            WHERE conversacion_id = ?
            ORDER BY id ASC
            """,
            (conv_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def ensure_initialized(db_path: Optional[str] = None) -> str:
    """Asegura que la base de datos esté inicializada."""
    return init_db(db_path)


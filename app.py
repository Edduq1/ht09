import os
import secrets
import threading
from datetime import timedelta
from flask import Flask, request, jsonify, session
from dotenv import load_dotenv
from azure.identity import InteractiveBrowserCredential
from azure.ai.projects import AIProjectClient

from init_db import BASE_DIR, DATA_DIR
from database import (
    ensure_initialized,
    create_conversation,
    get_conversation,
    list_conversations,
    get_latest_conversation,
    update_conversation_foundry,
    add_exchange,
    get_messages,
    build_conversation_title,
)
from agent_tools import execute_tool_call

MAX_TOOL_ITERATIONS = 5

load_dotenv(os.path.join(BASE_DIR, ".env"))

SECRET_KEY_PATH = os.path.join(DATA_DIR, ".flask_secret")


def load_or_create_secret_key() -> str:
    """Carga una clave de firma persistente fuera de static/ o la crea una sola vez."""
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(SECRET_KEY_PATH):
        with open(SECRET_KEY_PATH, "r", encoding="utf-8") as fh:
            key = fh.read().strip()
            if key:
                return key
    key = secrets.token_hex(32)
    with open(SECRET_KEY_PATH, "w", encoding="utf-8") as fh:
        fh.write(key)
    return key


ensure_initialized()

app = Flask(__name__, static_folder=os.path.join(BASE_DIR, "static"))
app.config["SECRET_KEY"] = load_or_create_secret_key()
app.config["SESSION_COOKIE_NAME"] = "empresoft_sid"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)

credential = InteractiveBrowserCredential()

project = AIProjectClient(
    endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"],
    credential=credential,
    allow_preview=True,
)

AGENTS = {
    "agente1": os.environ["AGENT_1_NAME"],
    "agente2": os.environ["AGENT_2_NAME"],
}

_conv_locks_guard = threading.Lock()
_conv_locks = {}


def _get_conv_lock(conv_id: str) -> threading.Lock:
    with _conv_locks_guard:
        lock = _conv_locks.get(conv_id)
        if lock is None:
            lock = threading.Lock()
            _conv_locks[conv_id] = lock
        return lock


def get_or_create_session_id() -> str:
    """Obtiene o genera un identificador aleatorio de sesión sin almacenar datos sensibles."""
    sid = session.get("sid")
    if not isinstance(sid, str) or len(sid) < 16:
        sid = secrets.token_urlsafe(32)
        session["sid"] = sid
        session.permanent = True
    return sid


def serialize_conversation(conv: dict) -> dict:
    """Serializa metadatos seguros de una conversación para el frontend."""
    return {
        "id": conv["id"],
        "agente_id": conv["agente_id"],
        "titulo": conv["titulo"],
        "fecha_creacion": conv["fecha_creacion"],
        "fecha_actualizacion": conv["fecha_actualizacion"],
        "total_mensajes": conv.get("total_mensajes", 0),
        "tiene_contexto_remoto": bool(conv.get("foundry_id")),
    }


def _is_foundry_not_found_error(exc: Exception) -> bool:
    status_code = getattr(exc, "status_code", None)
    if status_code == 404:
        return True
    msg = str(exc).lower()
    return "not found" in msg or "does not exist" in msg or "no such conversation" in msg


@app.get("/")
def inicio():
    return app.send_static_file("index.html")


@app.get("/asistencia")
def asistencia():
    get_or_create_session_id()
    return app.send_static_file("chat.html")


@app.get("/api/agents")
def agentes():
    return jsonify([
        {
            "id": "agente1",
            "name": "Empresoft RH",
            "area": "Recursos Humanos",
        },
        {
            "id": "agente2",
            "name": "Empresoft Support",
            "area": "Soporte Tecnico",
        },
    ])


@app.get("/api/conversations")
def listar_conversaciones():
    sid = get_or_create_session_id()
    agent_key = request.args.get("agent")
    if agent_key is not None and agent_key not in AGENTS:
        return jsonify({"error": "Asistente no valido."}), 400

    rows = list_conversations(sid, agente_id=agent_key)
    return jsonify({
        "conversations": [serialize_conversation(r) for r in rows]
    })


@app.post("/api/conversations")
def crear_conversacion():
    sid = get_or_create_session_id()
    data = request.get_json(silent=True) or {}
    agent_key = data.get("agent")

    if not isinstance(agent_key, str) or agent_key not in AGENTS:
        return jsonify({"error": "Selecciona un asistente valido."}), 400

    conv = create_conversation(sesion_id=sid, agente_id=agent_key)
    print(f"[EMPRESOFT] Nueva conversacion local creada: id={conv['id']} agente={agent_key}")
    return jsonify({"conversation": serialize_conversation(conv)}), 201


@app.get("/api/conversations/<conv_id>")
def obtener_conversacion(conv_id: str):
    sid = get_or_create_session_id()
    conv = get_conversation(conv_id, sesion_id=sid)
    if conv is None:
        return jsonify({"error": "Conversacion no encontrada."}), 404

    messages = get_messages(conv_id, sesion_id=sid)
    if messages is None:
        return jsonify({"error": "Conversacion no encontrada."}), 404

    print(
        f"[EMPRESOFT] Historial recuperado desde SQLite: "
        f"conversacion={conv_id} agente={conv['agente_id']} mensajes={len(messages)}"
    )
    return jsonify({
        "conversation": serialize_conversation(conv),
        "messages": messages,
    })


@app.post("/api/session/end")
def finalizar_sesion():
    session.clear()
    print("[EMPRESOFT] Sesion local finalizada en el navegador.")
    return jsonify({"ok": True})


@app.post("/api/chat")
def chat():
    sid = get_or_create_session_id()
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "error": "Solicitud no valida."
        }), 400

    agent_key = data.get("agent")
    message = data.get("message")
    conv_id = data.get("conversation_id")

    if not isinstance(agent_key, str) or agent_key not in AGENTS:
        return jsonify({
            "error": "Selecciona un asistente valido."
        }), 400

    if not isinstance(message, str) or not message.strip():
        return jsonify({
            "error": "Escribe una consulta."
        }), 400

    if len(message) > 4000:
        return jsonify({
            "error": "La consulta es demasiado extensa."
        }), 400

    message_clean = message.strip()

    if conv_id is not None:
        if not isinstance(conv_id, str) or not conv_id.strip():
            return jsonify({"error": "Identificador de conversacion no valido."}), 400
        conv = get_conversation(conv_id.strip(), sesion_id=sid, agente_id=agent_key)
        if conv is None:
            return jsonify({
                "error": "La conversacion solicitada no existe o no pertenece a tu sesion."
            }), 404
    else:
        conv = get_latest_conversation(sid, agent_key)
        if conv is None:
            conv = create_conversation(sesion_id=sid, agente_id=agent_key)
            print(f"[EMPRESOFT] Conversacion local creada: id={conv['id']} agente={agent_key}")

    lock = _get_conv_lock(conv["id"])
    with lock:
        # Recargar dentro del lock para evitar condiciones de carrera en foundry_id
        conv = get_conversation(conv["id"], sesion_id=sid, agente_id=agent_key)
        if conv is None:
            return jsonify({"error": "Conversacion no disponible."}), 404

        foundry_id = conv.get("foundry_id")
        generated_title = build_conversation_title(message_clean)

        try:
            with project.get_openai_client(
                agent_name=AGENTS[agent_key]
            ) as client:
                if not foundry_id:
                    foundry_conv = client.conversations.create()
                    foundry_id = foundry_conv.id
                    title_to_save = (
                        generated_title
                        if conv["titulo"] == "Nueva conversación"
                        else None
                    )
                    conv = update_conversation_foundry(
                        conv_id=conv["id"],
                        sesion_id=sid,
                        foundry_id=foundry_id,
                        titulo=title_to_save,
                    )
                    print(
                        f"[EMPRESOFT] Conversacion vinculada a Foundry: "
                        f"local={conv['id']} foundry={foundry_id} agente={agent_key}"
                    )
                else:
                    print(
                        f"[EMPRESOFT] Reutilizando contexto Foundry: "
                        f"foundry={foundry_id} local={conv['id']} agente={agent_key}"
                    )

                response = client.responses.create(
                    conversation=foundry_id,
                    input=[
                        {
                            "role": "user",
                            "content": message_clean,
                        }
                    ],
                )

                for _iteration in range(MAX_TOOL_ITERATIONS):
                    output_items = getattr(response, "output", None) or []
                    function_calls = [
                        item for item in output_items
                        if getattr(item, "type", None) == "function_call"
                    ]
                    if not function_calls:
                        break

                    tool_outputs = []
                    for fc in function_calls:
                        fn_name = getattr(fc, "name", "")
                        fn_args = getattr(fc, "arguments", "{}")
                        call_id = getattr(fc, "call_id", "")

                        print(
                            f"[EMPRESOFT] Tool call solicitada: "
                            f"fn={fn_name} call_id={call_id} agente={agent_key}"
                        )
                        result_json = execute_tool_call(fn_name, fn_args)
                        print(
                            f"[EMPRESOFT] Tool output preparado: "
                            f"fn={fn_name} call_id={call_id} bytes={len(result_json)}"
                        )
                        tool_outputs.append({
                            "type": "function_call_output",
                            "call_id": call_id,
                            "output": result_json,
                        })

                    response = client.responses.create(
                        conversation=foundry_id,
                        input=tool_outputs,
                    )
                else:
                    remaining_calls = [
                        item for item in (getattr(response, "output", None) or [])
                        if getattr(item, "type", None) == "function_call"
                    ]
                    if remaining_calls:
                        return jsonify({
                            "error": "El asistente excedio el limite de llamadas a herramientas."
                        }), 502

                if not response.output_text:
                    return jsonify({
                        "error": "El asistente no devolvio una respuesta."
                    }), 502

                updated_conv = add_exchange(
                    conv_id=conv["id"],
                    sesion_id=sid,
                    user_message=message_clean,
                    assistant_reply=response.output_text,
                    titulo_si_vacio=generated_title,
                )
                print(
                    f"[EMPRESOFT] Interaccion guardada en SQLite: "
                    f"conversacion={conv['id']} agente={agent_key}"
                )

                return jsonify({
                    "reply": response.output_text,
                    "conversation": serialize_conversation(updated_conv),
                })

        except Exception as exc:
            if foundry_id and _is_foundry_not_found_error(exc):
                app.logger.warning(
                    "Contexto remoto de Foundry no disponible para conversacion=%s",
                    conv["id"],
                )
                return jsonify({
                    "error": (
                        "El contexto remoto de esta conversacion en Microsoft Foundry "
                        "ya no esta disponible. El historial local se conserva; "
                        "inicia una nueva conversacion para continuar."
                    ),
                    "remote_unavailable": True,
                }), 410

            app.logger.exception("Error al consultar Foundry")
            return jsonify({
                "error": (
                    "No se pudo establecer comunicacion "
                    "con el asistente. Intenta nuevamente."
                )
            }), 502


if __name__ == "__main__":
    print("=" * 60)
    print("EMPRESOFT PERU S.A.C.")
    print("CENTRO DE ASISTENCIA EMPRESARIAL")
    print("Servidor: http://127.0.0.1:5000")
    print("=" * 60)

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False,
    )

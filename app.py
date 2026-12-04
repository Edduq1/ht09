import os
import secrets
import threading
import time
from collections import deque
from datetime import timedelta
from functools import wraps
from typing import Optional
from flask import Flask, request, jsonify, session, redirect, url_for
from dotenv import load_dotenv
from werkzeug.middleware.proxy_fix import ProxyFix
from azure.identity import ClientSecretCredential, InteractiveBrowserCredential
from azure.ai.projects import AIProjectClient

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

from init_db import DATA_DIR, get_db_path
from database import (
    ensure_initialized,
    get_connection,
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


def is_production_env() -> bool:
    """Determina si la aplicacion se ejecuta en entorno de produccion (ej. Railway)."""
    env_name = (os.environ.get("APP_ENV") or os.environ.get("RAILWAY_ENVIRONMENT") or "").strip().lower()
    if env_name == "production":
        return True
    if os.environ.get("RAILWAY_PROJECT_ID") or os.environ.get("RAILWAY_SERVICE_ID"):
        return True
    return False


IS_PRODUCTION = is_production_env()
SECRET_KEY_PATH = os.path.join(DATA_DIR, ".flask_secret")


def load_or_create_secret_key() -> str:
    """Carga una clave de firma persistente dentro del volumen de datos o la crea una sola vez."""
    env_secret = (os.environ.get("FLASK_SECRET_KEY") or "").strip()
    if env_secret:
        return env_secret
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


def create_azure_credential():
    """Usa ClientSecretCredential en produccion e InteractiveBrowserCredential en local."""
    if IS_PRODUCTION:
        tenant_id = (os.environ.get("AZURE_TENANT_ID") or "").strip()
        client_id = (os.environ.get("AZURE_CLIENT_ID") or "").strip()
        client_secret = (os.environ.get("AZURE_CLIENT_SECRET") or "").strip()
        missing = [
            name
            for name, val in (
                ("AZURE_TENANT_ID", tenant_id),
                ("AZURE_CLIENT_ID", client_id),
                ("AZURE_CLIENT_SECRET", client_secret),
            )
            if not val
        ]
        if missing:
            raise RuntimeError(
                f"Faltan variables requeridas para autenticacion en produccion: {', '.join(missing)}"
            )
        return ClientSecretCredential(
            tenant_id=tenant_id,
            client_id=client_id,
            client_secret=client_secret,
        )
    return InteractiveBrowserCredential()


ensure_initialized(get_db_path())

app = Flask(__name__, static_folder=os.path.join(BASE_DIR, "static"))
if IS_PRODUCTION:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

app.config["SECRET_KEY"] = load_or_create_secret_key()
app.config["SESSION_COOKIE_NAME"] = "empresoft_sid"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = IS_PRODUCTION
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)

credential = create_azure_credential()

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

_rate_limit_guard = threading.Lock()
_rate_buckets = {}
_session_query_counts = {}


def _get_int_env(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
        return val if val > 0 else default
    except ValueError:
        return default


RATE_LIMIT_PER_MINUTE = _get_int_env("RATE_LIMIT_PER_MINUTE", 12)
RATE_LIMIT_PER_HOUR = _get_int_env("RATE_LIMIT_PER_HOUR", 60)
MAX_QUERIES_PER_SESSION = _get_int_env("MAX_QUERIES_PER_SESSION", 40)
GLOBAL_RATE_LIMIT_PER_MINUTE = _get_int_env("GLOBAL_RATE_LIMIT_PER_MINUTE", 30)
GLOBAL_RATE_LIMIT_PER_HOUR = _get_int_env("GLOBAL_RATE_LIMIT_PER_HOUR", 200)
GLOBAL_RATE_LIMIT_PER_DAY = _get_int_env("GLOBAL_RATE_LIMIT_PER_DAY", 500)
LOGIN_MAX_ATTEMPTS_15M = 10


def _get_demo_access_code() -> str:
    return (os.environ.get("DEMO_ACCESS_CODE") or "").strip()


def _is_demo_auth_enabled() -> bool:
    flag = (os.environ.get("DEMO_AUTH_ENABLED") or "").strip().lower()
    if flag in {"false", "0", "no", "off"}:
        return False
    if flag in {"true", "1", "yes", "on"}:
        return True
    return bool(_get_demo_access_code())


def _get_client_ip() -> str:
    forwarded = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    return forwarded or (request.remote_addr or "unknown")


def _consume_window_limit(bucket_key: str, max_requests: int, window_seconds: int) -> bool:
    now = time.monotonic()
    cutoff = now - window_seconds
    with _rate_limit_guard:
        dq = _rate_buckets.get(bucket_key)
        if dq is None:
            dq = deque()
            _rate_buckets[bucket_key] = dq
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= max_requests:
            return False
        dq.append(now)
        return True


def _check_chat_rate_limit(sid: str) -> Optional[str]:
    ip = _get_client_ip()
    if not _consume_window_limit(f"chat:min:sid:{sid}", RATE_LIMIT_PER_MINUTE, 60):
        return "Has alcanzado el limite de consultas por minuto. Espera un momento e intenta nuevamente."
    if not _consume_window_limit(f"chat:min:ip:{ip}", RATE_LIMIT_PER_MINUTE * 2, 60):
        return "Se detectaron demasiadas consultas desde esta conexion. Espera un minuto."
    if not _consume_window_limit(f"chat:hr:sid:{sid}", RATE_LIMIT_PER_HOUR, 3600):
        return "Has alcanzado el limite horario de consultas."
    if not _consume_window_limit("chat:global:min", GLOBAL_RATE_LIMIT_PER_MINUTE, 60):
        return "El servicio esta recibiendo muchas consultas en este momento. Intenta en un minuto."
    if not _consume_window_limit("chat:global:hr", GLOBAL_RATE_LIMIT_PER_HOUR, 3600):
        return "Se alcanzo el limite global horario de consultas. Intenta mas tarde."
    if not _consume_window_limit("chat:global:day", GLOBAL_RATE_LIMIT_PER_DAY, 86400):
        return "Se alcanzo el limite global diario de consultas de demostracion."
    with _rate_limit_guard:
        count = _session_query_counts.get(sid, 0)
        if count >= MAX_QUERIES_PER_SESSION:
            return "Has alcanzado el limite de consultas permitido para esta sesion."
        _session_query_counts[sid] = count + 1
    return None


def require_demo_auth(is_api: bool = True):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not _is_demo_auth_enabled():
                return fn(*args, **kwargs)

            demo_code = _get_demo_access_code()
            if not demo_code:
                msg = "Acceso de demostracion no configurado en el servidor."
                return (jsonify({"error": msg}), 503) if is_api else (msg, 503)

            if session.get("demo_authenticated") is True:
                return fn(*args, **kwargs)

            if is_api:
                return jsonify({
                    "error": "Se requiere codigo de acceso de demostracion.",
                    "auth_required": True,
                }), 401
            return redirect(url_for("login_page", next=request.path))

        return wrapper
    return decorator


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


@app.get("/health")
def health():
    try:
        conn = get_connection(get_db_path())
        try:
            conn.execute("SELECT 1").fetchone()
        finally:
            conn.close()
        return jsonify({"status": "ok", "database": "ok"}), 200
    except Exception:
        app.logger.exception("Error en verificacion de salud")
        return jsonify({"status": "error", "database": "unavailable"}), 503


@app.get("/login")
def login_page():
    if not _is_demo_auth_enabled() or session.get("demo_authenticated") is True:
        return redirect(url_for("asistencia"))
    return app.send_static_file("login.html")


@app.post("/api/auth/login")
def api_login():
    if not _is_demo_auth_enabled():
        return jsonify({"ok": True}), 200

    demo_code = _get_demo_access_code()
    if not demo_code:
        return jsonify({"error": "Acceso de demostracion no configurado en el servidor."}), 503

    ip = _get_client_ip()
    if not _consume_window_limit(f"login:ip:{ip}", LOGIN_MAX_ATTEMPTS_15M, 900):
        return jsonify({
            "error": "Demasiados intentos de acceso. Espera unos minutos e intenta nuevamente."
        }), 429

    data = request.get_json(silent=True) or {}
    provided = data.get("access_code")
    if not isinstance(provided, str) or not provided.strip():
        return jsonify({"error": "Ingresa el codigo de acceso."}), 400

    if not secrets.compare_digest(provided.strip(), demo_code):
        return jsonify({"error": "Codigo de acceso incorrecto."}), 401

    session["demo_authenticated"] = True
    session.permanent = True
    get_or_create_session_id()
    return jsonify({"ok": True}), 200


@app.post("/api/auth/logout")
def api_logout():
    session.clear()
    return jsonify({"ok": True}), 200


@app.get("/")
def inicio():
    return app.send_static_file("index.html")


@app.get("/asistencia")
@require_demo_auth(is_api=False)
def asistencia():
    get_or_create_session_id()
    return app.send_static_file("chat.html")


@app.get("/api/agents")
@require_demo_auth(is_api=True)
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
@require_demo_auth(is_api=True)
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
@require_demo_auth(is_api=True)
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
@require_demo_auth(is_api=True)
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
@require_demo_auth(is_api=True)
def finalizar_sesion():
    session.pop("sid", None)
    print("[EMPRESOFT] Sesion local finalizada en el navegador.")
    return jsonify({"ok": True})


@app.post("/api/chat")
@require_demo_auth(is_api=True)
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

    rate_limit_error = _check_chat_rate_limit(sid)
    if rate_limit_error:
        return jsonify({"error": rate_limit_error}), 429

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
    port = int(os.environ.get("PORT", "5000"))
    host = os.environ.get(
        "HOST",
        "0.0.0.0" if (IS_PRODUCTION or os.environ.get("PORT")) else "127.0.0.1",
    )
    print("=" * 60)
    print("EMPRESOFT PERU S.A.C.")
    print("CENTRO DE ASISTENCIA EMPRESARIAL")
    print(f"Servidor: http://{host}:{port}")
    print("=" * 60)

    app.run(
        host=host,
        port=port,
        debug=False,
    )

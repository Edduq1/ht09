import os
import sqlite3
from typing import Optional

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if load_dotenv is not None:
    load_dotenv(os.path.join(BASE_DIR, ".env"))

DEFAULT_DATA_DIR = os.path.join(BASE_DIR, "data")
DEFAULT_DB_PATH = os.path.join(DEFAULT_DATA_DIR, "empresoft.db")


def get_db_path() -> str:
    """Devuelve la ruta SQLite respetando DATABASE_PATH o el valor local por defecto."""
    env_path = (os.environ.get("DATABASE_PATH") or "").strip()
    return env_path if env_path else DEFAULT_DB_PATH


DB_PATH = get_db_path()
DATA_DIR = os.path.dirname(os.path.abspath(DB_PATH))

VALID_PRODUCT_STATES = ("Activo", "Inactivo")


def calcular_disponibilidad(estado: str, stock: int) -> str:
    """Calcula la disponibilidad de un producto a partir de su estado y stock."""
    if estado != "Activo":
        return "No disponible"
    if stock > 0:
        return "Disponible"
    return "Agotado"


def formatear_precio_pen(precio_centimos: int) -> str:
    """Formatea un monto entero en céntimos a soles peruanos (PEN) con dos decimales."""
    soles, centimos = divmod(int(precio_centimos), 100)
    return f"S/ {soles}.{centimos:02d}"


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS conversaciones (
    id TEXT PRIMARY KEY,
    sesion_id TEXT NOT NULL,
    agente_id TEXT NOT NULL CHECK (agente_id IN ('agente1', 'agente2')),
    foundry_id TEXT UNIQUE,
    titulo TEXT NOT NULL,
    fecha_creacion TEXT NOT NULL,
    fecha_actualizacion TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS historial_mensajes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversacion_id TEXT NOT NULL,
    rol TEXT NOT NULL CHECK (rol IN ('usuario', 'asistente')),
    contenido TEXT NOT NULL,
    fecha_envio TEXT NOT NULL,
    FOREIGN KEY (conversacion_id) REFERENCES conversaciones(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS incidencias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo TEXT UNIQUE NOT NULL,
    sistema TEXT NOT NULL,
    descripcion TEXT NOT NULL,
    prioridad TEXT NOT NULL CHECK (prioridad IN ('Baja', 'Media', 'Alta', 'Crítica')),
    estado TEXT NOT NULL CHECK (estado IN ('Pendiente', 'En proceso', 'Resuelto')),
    responsable TEXT NOT NULL,
    fecha_registro TEXT NOT NULL,
    fecha_actualizacion TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS productos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo TEXT UNIQUE NOT NULL,
    nombre TEXT NOT NULL,
    categoria TEXT NOT NULL,
    descripcion TEXT NOT NULL,
    marca TEXT NOT NULL,
    precio_centimos INTEGER NOT NULL CHECK (precio_centimos >= 0),
    stock INTEGER NOT NULL CHECK (stock >= 0),
    estado TEXT NOT NULL CHECK (estado IN ('Activo', 'Inactivo')),
    fecha_actualizacion TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_conversaciones_sesion_agente_fecha
    ON conversaciones (sesion_id, agente_id, fecha_actualizacion DESC);

CREATE INDEX IF NOT EXISTS idx_historial_conversacion_id
    ON historial_mensajes (conversacion_id, id ASC);

CREATE INDEX IF NOT EXISTS idx_incidencias_codigo
    ON incidencias (codigo);

CREATE INDEX IF NOT EXISTS idx_incidencias_filtros
    ON incidencias (sistema, estado, prioridad);

CREATE INDEX IF NOT EXISTS idx_productos_codigo
    ON productos (codigo);

CREATE INDEX IF NOT EXISTS idx_productos_filtros
    ON productos (categoria, estado, precio_centimos, stock);

CREATE INDEX IF NOT EXISTS idx_productos_marca
    ON productos (marca);
"""

INITIAL_INCIDENTS = [
    ("INC-001", "ERP", "Error de acceso", "Alta", "En proceso", "Técnico 01", "2026-11-10T09:15:00Z", "2026-11-24T11:30:00Z"),
    ("INC-002", "POS", "Error al registrar venta", "Alta", "Pendiente", "Técnico 02", "2026-11-11T10:20:00Z", "2026-11-24T14:10:00Z"),
    ("INC-003", "Web", "Aplicación no disponible", "Crítica", "Resuelto", "Técnico 03", "2026-11-12T08:05:00Z", "2026-11-12T16:45:00Z"),
    ("INC-004", "ERP", "Error de inventario", "Media", "Pendiente", "Técnico 01", "2026-11-13T11:40:00Z", "2026-11-23T09:00:00Z"),
    ("INC-005", "POS", "Falla de impresión", "Baja", "Resuelto", "Técnico 02", "2026-11-14T15:10:00Z", "2026-11-15T10:20:00Z"),
    ("INC-006", "Web", "Error de inicio de sesión", "Alta", "En proceso", "Técnico 03", "2026-11-15T09:30:00Z", "2026-11-25T12:00:00Z"),
    ("INC-007", "Red", "Conexión intermitente", "Alta", "Pendiente", "Técnico 01", "2026-11-16T13:15:00Z", "2026-11-24T17:20:00Z"),
    ("INC-008", "ERP", "Error en reporte de compras", "Media", "Resuelto", "Técnico 02", "2026-11-17T10:00:00Z", "2026-11-18T15:35:00Z"),
    ("INC-009", "POS", "Lector no reconocido", "Media", "En proceso", "Técnico 03", "2026-11-18T14:25:00Z", "2026-11-25T10:15:00Z"),
    ("INC-010", "Correo", "Error de envío", "Media", "Pendiente", "Técnico 01", "2026-11-19T08:50:00Z", "2026-11-24T09:40:00Z"),
    ("INC-011", "Web", "Carga lenta", "Media", "En proceso", "Técnico 02", "2026-11-20T11:10:00Z", "2026-11-25T16:05:00Z"),
    ("INC-012", "ERP", "Error de permisos", "Alta", "Resuelto", "Técnico 03", "2026-11-21T09:45:00Z", "2026-11-22T14:00:00Z"),
    ("INC-013", "POS", "Venta duplicada", "Crítica", "En proceso", "Técnico 01", "2026-11-22T12:30:00Z", "2026-11-26T09:50:00Z"),
    ("INC-014", "Red", "Pérdida de conectividad", "Crítica", "Pendiente", "Técnico 02", "2026-11-23T07:40:00Z", "2026-11-26T08:15:00Z"),
    ("INC-015", "Correo", "Problema de recepción", "Baja", "Resuelto", "Técnico 03", "2026-11-23T16:00:00Z", "2026-11-24T11:10:00Z"),
    ("INC-016", "ERP", "Reporte no disponible", "Media", "Pendiente", "Técnico 01", "2026-11-24T10:05:00Z", "2026-11-25T13:30:00Z"),
    ("INC-017", "POS", "Error de cierre de caja", "Alta", "En proceso", "Técnico 02", "2026-11-24T18:20:00Z", "2026-11-26T10:40:00Z"),
    ("INC-018", "Web", "Formulario no responde", "Media", "Resuelto", "Técnico 03", "2026-11-25T09:10:00Z", "2026-11-25T17:00:00Z"),
    ("INC-019", "Red", "Conexión lenta", "Baja", "Pendiente", "Técnico 01", "2026-11-25T15:30:00Z", "2026-11-26T09:00:00Z"),
    ("INC-020", "ERP", "Error de sincronización", "Alta", "En proceso", "Técnico 02", "2026-11-26T08:45:00Z", "2026-11-26T11:55:00Z"),
]

INITIAL_PRODUCTS = [
    ("PRD-001", "Impresora térmica 80 mm", "Equipos POS", "Impresora térmica de tickets de 80 mm con corte automático y conexión USB para puntos de venta.", "PrintCore", 35000, 12, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-002", "Lector de códigos de barras USB", "Equipos POS", "Lector láser 1D/2D con conexión USB plug-and-play y soporte de escritorio para cajas POS.", "ScanPro", 14500, 25, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-003", "Cajón de dinero metálico", "Equipos POS", "Gaveta metálica reforzada con compartimentos para billetes y monedas y apertura RJ11.", "CajaSafe", 18000, 8, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-004", "Terminal POS táctil", "Equipos POS", "Terminal punto de venta todo en uno con pantalla táctil capacitiva de 15 pulgadas.", "PuntoTech", 125000, 5, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-005", "Rollo de papel térmico", "Consumibles", "Rollo de papel térmico de 80 mm x 50 m libre de BPA para impresoras de comprobantes.", "PrintCore", 850, 100, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-006", "Monitor LED 24 pulgadas", "Computación", "Monitor LED Full HD de 24 pulgadas con panel antirreflejo y entradas HDMI y VGA.", "VisioLine", 48000, 15, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-007", "Teclado USB", "Accesorios", "Teclado alámbrico USB en español Latinoamérica con teclado numérico completo.", "TekNova", 4500, 30, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-008", "Mouse óptico", "Accesorios", "Mouse óptico USB de 1200 DPI con diseño ambidiestro para uso diario de oficina.", "TekNova", 2500, 40, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-009", "Computadora de escritorio", "Computación", "PC empresarial de escritorio con procesador multinúcleo, 8 GB de RAM y SSD de 500 GB.", "AndesPC", 185000, 6, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-010", "Laptop empresarial", "Computación", "Portátil corporativa de 14 pulgadas con 16 GB de RAM, SSD de 512 GB y batería duradera.", "AndesPC", 245000, 4, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-011", "Router inalámbrico", "Redes", "Router Wi-Fi doble banda AC1200 con cuatro antenas externas y puertos Gigabit.", "NetLinka", 21000, 18, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-012", "Switch de 8 puertos", "Redes", "Switch Ethernet no administrable de 8 puertos Gigabit con carcasa metálica.", "NetLinka", 13500, 10, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-013", "Cable de red CAT6", "Redes", "Patch cord UTP categoría 6 de 5 metros con conectores RJ45 para transmisión Gigabit.", "Cablix", 1800, 60, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-014", "Adaptador USB Wi-Fi", "Redes", "Adaptador inalámbrico USB doble banda AC600 compacto para equipos de escritorio.", "NetLinka", 6500, 20, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-015", "Disco SSD 500 GB", "Almacenamiento", "Unidad de estado sólido SATA III de 500 GB de 2.5 pulgadas de alto rendimiento.", "DataVolt", 18000, 14, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-016", "Disco SSD 1 TB", "Almacenamiento", "Unidad de estado sólido NVMe M.2 de 1 TB para estaciones de trabajo empresariales.", "DataVolt", 29000, 9, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-017", "Memoria RAM 8 GB", "Computación", "Módulo de memoria DDR4 de 8 GB a 3200 MHz para actualización de equipos de oficina.", "DataVolt", 11000, 16, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-018", "UPS 650 VA", "Protección eléctrica", "Sistema de alimentación ininterrumpida interactivo de 650 VA con regulador y 6 tomas.", "EnerGuard", 32000, 7, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-019", "Impresora de etiquetas", "Equipos POS", "Impresora térmica directa de etiquetas adhesivas y códigos de barras para inventario.", "PrintCore", 59000, 0, "Activo", "2026-12-01T09:00:00Z"),
    ("PRD-020", "Cámara web Full HD", "Accesorios", "Cámara web USB 1080p con micrófono integrado y clip universal para videollamadas.", "VisioLine", 12000, 11, "Activo", "2026-12-01T09:00:00Z"),
]


def init_db(db_path: Optional[str] = None) -> str:
    """Inicializa de forma idempotente las tablas y carga registros iniciales si las tablas están vacías."""
    resolved_path = db_path or get_db_path()
    os.makedirs(os.path.dirname(os.path.abspath(resolved_path)), exist_ok=True)
    conn = sqlite3.connect(resolved_path, timeout=15.0)
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.executescript(SCHEMA_SQL)

        existing_count = conn.execute("SELECT COUNT(*) FROM incidencias").fetchone()[0]
        if existing_count == 0:
            conn.executemany(
                """
                INSERT INTO incidencias (
                    codigo, sistema, descripcion, prioridad, estado,
                    responsable, fecha_registro, fecha_actualizacion
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                INITIAL_INCIDENTS,
            )

        existing_products_count = conn.execute("SELECT COUNT(*) FROM productos").fetchone()[0]
        if existing_products_count == 0:
            conn.executemany(
                """
                INSERT INTO productos (
                    codigo, nombre, categoria, descripcion, marca,
                    precio_centimos, stock, estado, fecha_actualizacion
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                INITIAL_PRODUCTS,
            )

        conn.commit()
    finally:
        conn.close()
    return resolved_path


if __name__ == "__main__":
    ruta = init_db()
    print(f"Base de datos SQLite inicializada correctamente en: {ruta}")

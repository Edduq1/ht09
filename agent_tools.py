import json
import os
import sqlite3
import unicodedata
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from init_db import DB_PATH, calcular_disponibilidad, formatear_precio_pen

ALLOWED_SYSTEMS = {"ERP", "POS", "Web", "Red", "Correo"}
ALLOWED_PRIORITIES = {"Baja", "Media", "Alta", "Crítica"}
ALLOWED_STATUSES = {"Pendiente", "En proceso", "Resuelto"}
ALLOWED_GROUP_FIELDS = {"estado", "prioridad", "sistema", "responsable"}
ALLOWED_READ_TABLES = {"incidencias", "productos"}

ALLOWED_PRODUCT_CATEGORIES = {
    "Equipos POS",
    "Consumibles",
    "Computación",
    "Accesorios",
    "Redes",
    "Almacenamiento",
    "Protección eléctrica",
}
ALLOWED_AVAILABILITIES = {"Disponible", "Agotado", "No disponible"}
ALLOWED_PRODUCT_GROUP_FIELDS = {"disponibilidad", "categoria", "marca", "estado"}
ALLOWED_PRODUCT_SORT_FIELDS = {
    "codigo_asc": "codigo ASC",
    "precio_asc": "precio_centimos ASC, codigo ASC",
    "precio_desc": "precio_centimos DESC, codigo ASC",
    "nombre_asc": "nombre ASC, codigo ASC",
    "stock_desc": "stock DESC, codigo ASC",
}

CATALOG_DISCLAIMER = (
    "Los precios y existencias mostrados corresponden al catálogo interno referencial "
    "para consultas académicas y no constituyen una oferta comercial oficial."
)

_SPANISH_STOPWORDS = {
    "a", "al", "con", "de", "del", "el", "en", "la", "las", "los",
    "o", "para", "por", "un", "una", "unas", "unos", "y",
}

_CATEGORY_SYNONYMS = {
    "equipos pos": "Equipos POS",
    "equipo pos": "Equipos POS",
    "pos": "Equipos POS",
    "punto de venta": "Equipos POS",
    "puntos de venta": "Equipos POS",
    "consumibles": "Consumibles",
    "consumible": "Consumibles",
    "papel termico": "Consumibles",
    "rollos": "Consumibles",
    "computacion": "Computación",
    "computadoras": "Computación",
    "computadora": "Computación",
    "pc": "Computación",
    "laptops": "Computación",
    "accesorios": "Accesorios",
    "accesorio": "Accesorios",
    "perifericos": "Accesorios",
    "redes": "Redes",
    "red": "Redes",
    "networking": "Redes",
    "wifi": "Redes",
    "wi-fi": "Redes",
    "almacenamiento": "Almacenamiento",
    "discos": "Almacenamiento",
    "ssd": "Almacenamiento",
    "proteccion electrica": "Protección eléctrica",
    "energia": "Protección eléctrica",
    "respaldo electrico": "Protección eléctrica",
    "ups": "Protección eléctrica",
}

_AVAILABILITY_SYNONYMS = {
    "disponible": "Disponible",
    "disponibles": "Disponible",
    "en stock": "Disponible",
    "con stock": "Disponible",
    "stock": "Disponible",
    "agotado": "Agotado",
    "agotados": "Agotado",
    "sin stock": "Agotado",
    "sin existencias": "Agotado",
    "no disponible": "No disponible",
    "no disponibles": "No disponible",
    "inactivo": "No disponible",
    "inactivos": "No disponible",
}

_SYSTEM_SYNONYMS = {
    "erp": "ERP",
    "sistema administrativo": "ERP",
    "inventario": "ERP",
    "compras": "ERP",
    "pos": "POS",
    "sistema de ventas": "POS",
    "punto de venta": "POS",
    "ventas": "POS",
    "caja": "POS",
    "web": "Web",
    "aplicacion web": "Web",
    "aplicaciones web": "Web",
    "portal": "Web",
    "pagina": "Web",
    "red": "Red",
    "internet": "Red",
    "conectividad": "Red",
    "conexion": "Red",
    "correo": "Correo",
    "email": "Correo",
    "mail": "Correo",
}

_STATUS_SYNONYMS = {
    "pendiente": "Pendiente",
    "pendientes": "Pendiente",
    "abierto": "Pendiente",
    "abiertos": "Pendiente",
    "sin atender": "Pendiente",
    "en proceso": "En proceso",
    "en curso": "En proceso",
    "atendiendo": "En proceso",
    "progreso": "En proceso",
    "resuelto": "Resuelto",
    "resueltos": "Resuelto",
    "resuelta": "Resuelto",
    "resueltas": "Resuelto",
    "solucionado": "Resuelto",
    "solucionados": "Resuelto",
    "solucionada": "Resuelto",
    "solucionadas": "Resuelto",
    "cerrado": "Resuelto",
    "cerrados": "Resuelto",
}

_PRIORITY_SYNONYMS = {
    "baja": "Baja",
    "bajo": "Baja",
    "media": "Media",
    "medio": "Media",
    "alta": "Alta",
    "alto": "Alta",
    "critica": "Crítica",
    "critico": "Crítica",
    "urgente": "Crítica",
}


def _strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value)
    return "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")


def _normalize_text(value: Optional[str]) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(_strip_accents(value).lower().strip().split())


def _normalize_system(value: Optional[str]) -> Optional[str]:
    norm = _normalize_text(value)
    if not norm:
        return None
    if norm in _SYSTEM_SYNONYMS:
        return _SYSTEM_SYNONYMS[norm]
    for key, canonical in _SYSTEM_SYNONYMS.items():
        if key in norm:
            return canonical
    return None


def _normalize_status(value: Optional[str]) -> Optional[str]:
    norm = _normalize_text(value)
    if not norm:
        return None
    if norm in _STATUS_SYNONYMS:
        return _STATUS_SYNONYMS[norm]
    for key, canonical in _STATUS_SYNONYMS.items():
        if key in norm:
            return canonical
    return None


def _normalize_priority(value: Optional[str]) -> Optional[str]:
    norm = _normalize_text(value)
    if not norm:
        return None
    if norm in _PRIORITY_SYNONYMS:
        return _PRIORITY_SYNONYMS[norm]
    for key, canonical in _PRIORITY_SYNONYMS.items():
        if key in norm:
            return canonical
    return None


def _sqlite_read_only_authorizer(
    action: int,
    arg1: Optional[str],
    arg2: Optional[str],
    db_name: Optional[str],
    trigger_name: Optional[str],
) -> int:
    """Autorizador estricto de solo lectura restringido a las tablas incidencias y productos."""
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        if arg1 in ALLOWED_READ_TABLES:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_DENY


def get_readonly_connection(db_path: str = DB_PATH) -> sqlite3.Connection:
    """Abre una conexión SQLite en modo solo lectura con autorizador restringido."""
    abs_path = os.path.abspath(db_path)
    if not os.path.exists(abs_path):
        raise FileNotFoundError("La base de datos local no se encuentra disponible.")
    uri = Path(abs_path).as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.create_function("norm_text", 1, _normalize_text, deterministic=True)
    conn.set_authorizer(_sqlite_read_only_authorizer)
    return conn


def _serialize_incident(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "codigo": row["codigo"],
        "sistema": row["sistema"],
        "descripcion": row["descripcion"],
        "prioridad": row["prioridad"],
        "estado": row["estado"],
        "responsable": row["responsable"],
        "fecha_registro": row["fecha_registro"],
        "fecha_actualizacion": row["fecha_actualizacion"],
    }


def consultar_incidencia(codigo: str, db_path: str = DB_PATH) -> Dict[str, Any]:
    """Consulta una incidencia específica por su código (por ejemplo INC-001)."""
    if not isinstance(codigo, str) or not codigo.strip():
        return {
            "encontrada": False,
            "mensaje": "Debes indicar un código de incidencia válido.",
        }

    codigo_limpio = codigo.strip().upper()
    conn = get_readonly_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT codigo, sistema, descripcion, prioridad, estado,
                   responsable, fecha_registro, fecha_actualizacion
            FROM incidencias
            WHERE UPPER(codigo) = ?
            """,
            (codigo_limpio,),
        ).fetchone()
        if row is None:
            return {
                "encontrada": False,
                "codigo_consultado": codigo_limpio,
                "mensaje": f"No se encontró ninguna incidencia registrada con el código {codigo_limpio}.",
            }
        return {
            "encontrada": True,
            "incidencia": _serialize_incident(row),
        }
    finally:
        conn.close()


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _extract_search_tokens(text: Optional[str]) -> List[str]:
    norm = _normalize_text(text)
    if not norm:
        return []
    tokens = [t for t in norm.split() if len(t) >= 2 and t not in _SPANISH_STOPWORDS]
    if not tokens:
        tokens = [t for t in norm.split() if len(t) >= 2]
    return tokens[:6]


def _singularize_token(token: str) -> str:
    if len(token) <= 3:
        return token
    if token.endswith("ces") and len(token) > 4:
        return token[:-3] + "z"
    if token.endswith(("ores", "ones", "ales", "edes", "iles")) and len(token) > 4:
        return token[:-2]
    if token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _normalize_category(value: Optional[str]) -> Optional[str]:
    norm = _normalize_text(value)
    if not norm:
        return None
    if norm in _CATEGORY_SYNONYMS:
        return _CATEGORY_SYNONYMS[norm]
    for cat in ALLOWED_PRODUCT_CATEGORIES:
        if _normalize_text(cat) == norm:
            return cat
    for key, canonical in _CATEGORY_SYNONYMS.items():
        if key in norm:
            return canonical
    return None


def _normalize_availability(value: Optional[str]) -> Optional[str]:
    norm = _normalize_text(value)
    if not norm:
        return None
    if norm in _AVAILABILITY_SYNONYMS:
        return _AVAILABILITY_SYNONYMS[norm]
    for avail in ALLOWED_AVAILABILITIES:
        if _normalize_text(avail) == norm:
            return avail
    return None


def _parse_price_pen_to_centimos(value: Any, field_name: str) -> Tuple[Optional[int], Optional[str]]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    if isinstance(value, bool):
        return None, f"El parámetro '{field_name}' debe ser un número válido en soles."
    try:
        raw_str = str(value).strip().replace(",", ".")
        dec = Decimal(raw_str)
    except (InvalidOperation, ValueError):
        return None, f"El parámetro '{field_name}' debe ser un monto numérico válido en soles."
    if not dec.is_finite():
        return None, f"El parámetro '{field_name}' debe ser un número finito."
    if dec < Decimal("0"):
        return None, f"El parámetro '{field_name}' no puede ser negativo."
    centimos = int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return centimos, None


def _serialize_product(row: sqlite3.Row) -> Dict[str, Any]:
    precio_centimos = int(row["precio_centimos"])
    stock = int(row["stock"])
    estado = row["estado"]
    return {
        "codigo": row["codigo"],
        "nombre": row["nombre"],
        "categoria": row["categoria"],
        "descripcion": row["descripcion"],
        "marca": row["marca"],
        "precio_centimos": precio_centimos,
        "precio_soles": formatear_precio_pen(precio_centimos),
        "moneda": "PEN",
        "stock": stock,
        "estado": estado,
        "disponibilidad": calcular_disponibilidad(estado, stock),
        "fecha_actualizacion": row["fecha_actualizacion"],
    }


def _query_products_by_tokens(
    conn: sqlite3.Connection,
    tokens: List[str],
    columns: List[str],
    limit: int = 10,
) -> List[sqlite3.Row]:
    if not tokens:
        return []
    clauses: List[str] = []
    params: List[Any] = []
    for token in tokens:
        pattern = f"%{_escape_like(token)}%"
        col_checks = " OR ".join(f"norm_text({col}) LIKE ? ESCAPE '\\'" for col in columns)
        clauses.append(f"({col_checks})")
        params.extend([pattern] * len(columns))
    sql = f"""
        SELECT codigo, nombre, categoria, descripcion, marca,
               precio_centimos, stock, estado, fecha_actualizacion
        FROM productos
        WHERE {' AND '.join(clauses)}
        ORDER BY codigo ASC
        LIMIT ?
    """
    params.append(limit)
    return conn.execute(sql, params).fetchall()


def consultar_producto(consulta: str, db_path: str = DB_PATH) -> Dict[str, Any]:
    """Consulta un producto por su código o nombre y devuelve características, precio y disponibilidad."""
    if not isinstance(consulta, str) or not consulta.strip():
        return {
            "encontrado": False,
            "mensaje": "Debes indicar el nombre o código del producto a consultar.",
        }

    consulta_limpia = consulta.strip()
    if len(consulta_limpia) > 200:
        return {
            "encontrado": False,
            "mensaje": "La consulta del producto es demasiado extensa.",
        }

    codigo_candidato = consulta_limpia.upper()
    norm_consulta = _normalize_text(consulta_limpia)
    tokens = _extract_search_tokens(consulta_limpia)
    singular_tokens = [_singularize_token(t) for t in tokens]

    conn = get_readonly_connection(db_path)
    try:
        base_select = """
            SELECT codigo, nombre, categoria, descripcion, marca,
                   precio_centimos, stock, estado, fecha_actualizacion
            FROM productos
        """
        row_exact_code = conn.execute(
            base_select + " WHERE UPPER(codigo) = ?",
            (codigo_candidato,),
        ).fetchone()
        if row_exact_code is not None:
            return {
                "encontrado": True,
                "coincidencia_unica": True,
                "requiere_aclaracion": False,
                "producto": _serialize_product(row_exact_code),
                "nota_catalogo": CATALOG_DISCLAIMER,
            }

        row_exact_name = conn.execute(
            base_select + " WHERE norm_text(nombre) = ?",
            (norm_consulta,),
        ).fetchone()
        if row_exact_name is not None:
            return {
                "encontrado": True,
                "coincidencia_unica": True,
                "requiere_aclaracion": False,
                "producto": _serialize_product(row_exact_name),
                "nota_catalogo": CATALOG_DISCLAIMER,
            }

        rows = _query_products_by_tokens(conn, tokens, ["nombre"], limit=10)
        if not rows and singular_tokens != tokens:
            rows = _query_products_by_tokens(conn, singular_tokens, ["nombre"], limit=10)
        if not rows:
            rows = _query_products_by_tokens(
                conn, tokens, ["nombre", "descripcion", "marca", "categoria"], limit=10
            )
        if not rows and singular_tokens != tokens:
            rows = _query_products_by_tokens(
                conn, singular_tokens, ["nombre", "descripcion", "marca", "categoria"], limit=10
            )

        if not rows:
            return {
                "encontrado": False,
                "consulta": consulta_limpia,
                "mensaje": f"No se encontró ningún producto que coincida con '{consulta_limpia}' en el catálogo.",
            }

        items = [_serialize_product(r) for r in rows]
        if len(items) == 1:
            return {
                "encontrado": True,
                "coincidencia_unica": True,
                "requiere_aclaracion": False,
                "producto": items[0],
                "nota_catalogo": CATALOG_DISCLAIMER,
            }

        return {
            "encontrado": True,
            "coincidencia_unica": False,
            "requiere_aclaracion": True,
            "total_coincidencias": len(items),
            "mensaje": (
                "Se encontraron varios productos coincidentes. "
                "Solicita al usuario aclarar cuál desea consultar."
            ),
            "productos": items,
            "nota_catalogo": CATALOG_DISCLAIMER,
        }
    finally:
        conn.close()


def buscar_productos(
    nombre: Optional[str] = None,
    categoria: Optional[str] = None,
    marca: Optional[str] = None,
    precio_minimo: Optional[Any] = None,
    precio_maximo: Optional[Any] = None,
    disponibilidad: Optional[str] = None,
    ordenar_por: Optional[str] = None,
    limite: Optional[int] = 20,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """Busca productos mediante filtros opcionales de nombre, categoría, marca, precios y disponibilidad."""
    for text_field_name, text_value in (
        ("nombre", nombre),
        ("categoria", categoria),
        ("marca", marca),
        ("disponibilidad", disponibilidad),
        ("ordenar_por", ordenar_por),
    ):
        if text_value is not None and not isinstance(text_value, str):
            return {"error": f"El parámetro '{text_field_name}' debe ser una cadena de texto."}

    min_centimos, err_min = _parse_price_pen_to_centimos(precio_minimo, "precio_minimo")
    if err_min:
        return {"error": err_min}

    max_centimos, err_max = _parse_price_pen_to_centimos(precio_maximo, "precio_maximo")
    if err_max:
        return {"error": err_max}

    if min_centimos is not None and max_centimos is not None and min_centimos > max_centimos:
        return {"error": "El precio mínimo no puede ser mayor que el precio máximo."}

    avail_canon: Optional[str] = None
    if isinstance(disponibilidad, str) and disponibilidad.strip():
        avail_canon = _normalize_availability(disponibilidad)
        if avail_canon is None:
            return {
                "error": (
                    "Disponibilidad no válida. Valores permitidos: "
                    "Disponible, Agotado, No disponible."
                )
            }

    order_key = "codigo_asc"
    if isinstance(ordenar_por, str) and ordenar_por.strip():
        norm_order = _normalize_text(ordenar_por).replace(" ", "_")
        if norm_order not in ALLOWED_PRODUCT_SORT_FIELDS:
            return {
                "error": (
                    "Criterio de ordenamiento no válido. Valores permitidos: "
                    "codigo_asc, precio_asc, precio_desc, nombre_asc, stock_desc."
                )
            }
        order_key = norm_order

    if limite is None:
        safe_limit = 20
    elif isinstance(limite, bool) or not isinstance(limite, int) or not (1 <= limite <= 50):
        return {"error": "El parámetro 'limite' debe ser un número entero entre 1 y 50."}
    else:
        safe_limit = limite

    base_clauses: List[str] = []
    base_params: List[Any] = []

    cat_canon: Optional[str] = None
    cat_filter_applied: Optional[str] = None
    if isinstance(categoria, str) and categoria.strip():
        cat_canon = _normalize_category(categoria)
        if cat_canon is not None:
            base_clauses.append("categoria = ?")
            base_params.append(cat_canon)
            cat_filter_applied = cat_canon
        else:
            norm_cat = _normalize_text(categoria)
            base_clauses.append("norm_text(categoria) LIKE ? ESCAPE '\\'")
            base_params.append(f"%{_escape_like(norm_cat)}%")
            cat_filter_applied = categoria.strip()

    marca_filter: Optional[str] = None
    if isinstance(marca, str) and marca.strip():
        norm_marca = _normalize_text(marca)
        base_clauses.append("norm_text(marca) LIKE ? ESCAPE '\\'")
        base_params.append(f"%{_escape_like(norm_marca)}%")
        marca_filter = marca.strip()

    if min_centimos is not None:
        base_clauses.append("precio_centimos >= ?")
        base_params.append(min_centimos)

    if max_centimos is not None:
        base_clauses.append("precio_centimos <= ?")
        base_params.append(max_centimos)

    if avail_canon == "Disponible":
        base_clauses.append("estado = 'Activo' AND stock > 0")
    elif avail_canon == "Agotado":
        base_clauses.append("estado = 'Activo' AND stock = 0")
    elif avail_canon == "No disponible":
        base_clauses.append("estado = 'Inactivo'")

    tokens = _extract_search_tokens(nombre) if isinstance(nombre, str) and nombre.strip() else []
    singular_tokens = [_singularize_token(t) for t in tokens]

    def _run_search(name_tokens: List[str]) -> List[sqlite3.Row]:
        clauses = list(base_clauses)
        params = list(base_params)
        for token in name_tokens:
            pattern = f"%{_escape_like(token)}%"
            clauses.append(
                "(norm_text(nombre) LIKE ? ESCAPE '\\' "
                "OR norm_text(descripcion) LIKE ? ESCAPE '\\' "
                "OR norm_text(categoria) LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern, pattern])

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT codigo, nombre, categoria, descripcion, marca,
                   precio_centimos, stock, estado, fecha_actualizacion
            FROM productos
            {where_sql}
            ORDER BY {ALLOWED_PRODUCT_SORT_FIELDS[order_key]}
            LIMIT ?
        """
        params.append(safe_limit)
        return conn.execute(sql, params).fetchall()

    conn = get_readonly_connection(db_path)
    try:
        rows = _run_search(tokens)
        if not rows and tokens and singular_tokens != tokens:
            rows = _run_search(singular_tokens)
        items = [_serialize_product(r) for r in rows]
        return {
            "total": len(items),
            "requiere_aclaracion": len(items) > 1,
            "filtros_aplicados": {
                "nombre": nombre.strip() if isinstance(nombre, str) and nombre.strip() else None,
                "categoria": cat_filter_applied,
                "marca": marca_filter,
                "precio_minimo_soles": formatear_precio_pen(min_centimos) if min_centimos is not None else None,
                "precio_maximo_soles": formatear_precio_pen(max_centimos) if max_centimos is not None else None,
                "disponibilidad": avail_canon,
                "ordenar_por": order_key,
            },
            "productos": items,
            "nota_catalogo": CATALOG_DISCLAIMER,
        }
    finally:
        conn.close()


def resumir_productos(agrupar_por: Optional[str] = "disponibilidad", db_path: str = DB_PATH) -> Dict[str, Any]:
    """Obtiene conteos de productos, unidades disponibles y productos agotados según criterios autorizados."""
    if agrupar_por is None:
        campo = "disponibilidad"
    elif not isinstance(agrupar_por, str):
        return {"error": "El parámetro 'agrupar_por' debe ser una cadena de texto."}
    else:
        campo = _normalize_text(agrupar_por) or "disponibilidad"

    if campo not in ALLOWED_PRODUCT_GROUP_FIELDS:
        return {
            "error": (
                "Criterio de agrupación no autorizado. "
                "Valores permitidos: disponibilidad, categoria, marca, estado."
            )
        }

    queries = {
        "disponibilidad": """
            SELECT
                CASE
                    WHEN estado != 'Activo' THEN 'No disponible'
                    WHEN stock > 0 THEN 'Disponible'
                    ELSE 'Agotado'
                END AS criterio,
                COUNT(*) AS cantidad_productos,
                COALESCE(SUM(stock), 0) AS total_unidades
            FROM productos
            GROUP BY criterio
            ORDER BY cantidad_productos DESC, criterio ASC
        """,
        "categoria": """
            SELECT
                categoria AS criterio,
                COUNT(*) AS cantidad_productos,
                COALESCE(SUM(CASE WHEN estado = 'Activo' THEN stock ELSE 0 END), 0) AS total_unidades,
                SUM(CASE WHEN estado = 'Activo' AND stock > 0 THEN 1 ELSE 0 END) AS disponibles,
                SUM(CASE WHEN estado = 'Activo' AND stock = 0 THEN 1 ELSE 0 END) AS agotados
            FROM productos
            GROUP BY categoria
            ORDER BY cantidad_productos DESC, categoria ASC
        """,
        "marca": """
            SELECT
                marca AS criterio,
                COUNT(*) AS cantidad_productos,
                COALESCE(SUM(CASE WHEN estado = 'Activo' THEN stock ELSE 0 END), 0) AS total_unidades
            FROM productos
            GROUP BY marca
            ORDER BY cantidad_productos DESC, marca ASC
        """,
        "estado": """
            SELECT
                estado AS criterio,
                COUNT(*) AS cantidad_productos,
                COALESCE(SUM(stock), 0) AS total_unidades
            FROM productos
            GROUP BY estado
            ORDER BY cantidad_productos DESC, estado ASC
        """,
    }

    conn = get_readonly_connection(db_path)
    try:
        totals_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_productos,
                SUM(CASE WHEN estado = 'Activo' AND stock > 0 THEN 1 ELSE 0 END) AS productos_disponibles,
                SUM(CASE WHEN estado = 'Activo' AND stock = 0 THEN 1 ELSE 0 END) AS productos_agotados,
                SUM(CASE WHEN estado != 'Activo' THEN 1 ELSE 0 END) AS productos_no_disponibles,
                COALESCE(SUM(stock), 0) AS total_unidades_stock,
                COALESCE(SUM(CASE WHEN estado = 'Activo' AND stock > 0 THEN stock ELSE 0 END), 0) AS unidades_disponibles
            FROM productos
            """
        ).fetchone()

        group_rows = conn.execute(queries[campo]).fetchall()
        out_of_stock_rows = conn.execute(
            """
            SELECT codigo, nombre, categoria, marca, precio_centimos, stock, estado, fecha_actualizacion
            FROM productos
            WHERE estado = 'Activo' AND stock = 0
            ORDER BY codigo ASC
            LIMIT 20
            """
        ).fetchall()

        resumen = [dict(r) for r in group_rows]
        agotados_detalle = [
            {
                "codigo": r["codigo"],
                "nombre": r["nombre"],
                "categoria": r["categoria"],
                "marca": r["marca"],
                "precio_soles": formatear_precio_pen(int(r["precio_centimos"])),
                "stock": int(r["stock"]),
                "disponibilidad": calcular_disponibilidad(r["estado"], int(r["stock"])),
            }
            for r in out_of_stock_rows
        ]

        return {
            "agrupado_por": campo,
            "total_productos": int(totals_row["total_productos"] or 0),
            "productos_disponibles": int(totals_row["productos_disponibles"] or 0),
            "productos_agotados": int(totals_row["productos_agotados"] or 0),
            "productos_no_disponibles": int(totals_row["productos_no_disponibles"] or 0),
            "total_unidades_stock": int(totals_row["total_unidades_stock"] or 0),
            "unidades_disponibles": int(totals_row["unidades_disponibles"] or 0),
            "resumen": resumen,
            "productos_agotados_detalle": agotados_detalle,
            "nota_catalogo": CATALOG_DISCLAIMER,
        }
    finally:
        conn.close()


def listar_incidencias(
    sistema: Optional[str] = None,
    prioridad: Optional[str] = None,
    estado: Optional[str] = None,
    busqueda: Optional[str] = None,
    limite: int = 20,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """Lista incidencias usando filtros opcionales o búsqueda libre en lenguaje natural."""
    clauses: List[str] = []
    params: List[Any] = []

    sys_canon = _normalize_system(sistema)
    if sistema and not sys_canon:
        # Si el usuario envió un sistema no mapeado, usarlo como búsqueda textual
        busqueda = f"{busqueda} {sistema}".strip() if busqueda else sistema
    elif sys_canon:
        clauses.append("sistema = ?")
        params.append(sys_canon)

    prio_canon = _normalize_priority(prioridad)
    if prio_canon:
        clauses.append("prioridad = ?")
        params.append(prio_canon)

    est_canon = _normalize_status(estado)
    if est_canon:
        clauses.append("estado = ?")
        params.append(est_canon)

    if isinstance(busqueda, str) and busqueda.strip():
        terms = [t for t in _normalize_text(busqueda).split() if len(t) >= 2]
        # Si la búsqueda menciona un sistema/estado conocido y no fue filtrado, ayudar con LIKE
        like_clauses: List[str] = []
        for term in terms[:5]:
            escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            like_clauses.append(
                "(LOWER(descripcion) LIKE ? ESCAPE '\\' OR LOWER(sistema) LIKE ? ESCAPE '\\' OR LOWER(codigo) LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern, pattern])
        if like_clauses:
            clauses.append("(" + " AND ".join(like_clauses) + ")")

    safe_limit = 20
    if isinstance(limite, int) and 1 <= limite <= 50:
        safe_limit = limite

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT codigo, sistema, descripcion, prioridad, estado,
               responsable, fecha_registro, fecha_actualizacion
        FROM incidencias
        {where_sql}
        ORDER BY codigo ASC
        LIMIT ?
    """
    params.append(safe_limit)

    conn = get_readonly_connection(db_path)
    try:
        rows = conn.execute(sql, params).fetchall()
        items = [_serialize_incident(r) for r in rows]
        return {
            "total": len(items),
            "requiere_aclaracion": len(items) > 1,
            "filtros_aplicados": {
                "sistema": sys_canon,
                "prioridad": prio_canon,
                "estado": est_canon,
                "busqueda": busqueda.strip() if isinstance(busqueda, str) and busqueda.strip() else None,
            },
            "incidencias": items,
        }
    finally:
        conn.close()


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _extract_search_tokens(text: Optional[str]) -> List[str]:
    norm = _normalize_text(text)
    if not norm:
        return []
    tokens = [t for t in norm.split() if len(t) >= 2 and t not in _SPANISH_STOPWORDS]
    if not tokens:
        tokens = [t for t in norm.split() if len(t) >= 2]
    return tokens[:6]


def _singularize_token(token: str) -> str:
    if len(token) <= 3:
        return token
    if token.endswith("ces") and len(token) > 4:
        return token[:-3] + "z"
    if token.endswith(("ores", "ones", "ales", "edes", "iles")) and len(token) > 4:
        return token[:-2]
    if token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _normalize_category(value: Optional[str]) -> Optional[str]:
    norm = _normalize_text(value)
    if not norm:
        return None
    if norm in _CATEGORY_SYNONYMS:
        return _CATEGORY_SYNONYMS[norm]
    for cat in ALLOWED_PRODUCT_CATEGORIES:
        if _normalize_text(cat) == norm:
            return cat
    for key, canonical in _CATEGORY_SYNONYMS.items():
        if key in norm:
            return canonical
    return None


def _normalize_availability(value: Optional[str]) -> Optional[str]:
    norm = _normalize_text(value)
    if not norm:
        return None
    if norm in _AVAILABILITY_SYNONYMS:
        return _AVAILABILITY_SYNONYMS[norm]
    for avail in ALLOWED_AVAILABILITIES:
        if _normalize_text(avail) == norm:
            return avail
    return None


def _parse_price_pen_to_centimos(value: Any, field_name: str) -> Tuple[Optional[int], Optional[str]]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    if isinstance(value, bool):
        return None, f"El parámetro '{field_name}' debe ser un número válido en soles."
    try:
        raw_str = str(value).strip().replace(",", ".")
        dec = Decimal(raw_str)
    except (InvalidOperation, ValueError):
        return None, f"El parámetro '{field_name}' debe ser un monto numérico válido en soles."
    if not dec.is_finite():
        return None, f"El parámetro '{field_name}' debe ser un número finito."
    if dec < Decimal("0"):
        return None, f"El parámetro '{field_name}' no puede ser negativo."
    centimos = int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return centimos, None


def _serialize_product(row: sqlite3.Row) -> Dict[str, Any]:
    precio_centimos = int(row["precio_centimos"])
    stock = int(row["stock"])
    estado = row["estado"]
    return {
        "codigo": row["codigo"],
        "nombre": row["nombre"],
        "categoria": row["categoria"],
        "descripcion": row["descripcion"],
        "marca": row["marca"],
        "precio_centimos": precio_centimos,
        "precio_soles": formatear_precio_pen(precio_centimos),
        "moneda": "PEN",
        "stock": stock,
        "estado": estado,
        "disponibilidad": calcular_disponibilidad(estado, stock),
        "fecha_actualizacion": row["fecha_actualizacion"],
    }


def _query_products_by_tokens(
    conn: sqlite3.Connection,
    tokens: List[str],
    columns: List[str],
    limit: int = 10,
) -> List[sqlite3.Row]:
    if not tokens:
        return []
    clauses: List[str] = []
    params: List[Any] = []
    for token in tokens:
        pattern = f"%{_escape_like(token)}%"
        col_checks = " OR ".join(f"norm_text({col}) LIKE ? ESCAPE '\\'" for col in columns)
        clauses.append(f"({col_checks})")
        params.extend([pattern] * len(columns))
    sql = f"""
        SELECT codigo, nombre, categoria, descripcion, marca,
               precio_centimos, stock, estado, fecha_actualizacion
        FROM productos
        WHERE {' AND '.join(clauses)}
        ORDER BY codigo ASC
        LIMIT ?
    """
    params.append(limit)
    return conn.execute(sql, params).fetchall()


def consultar_producto(consulta: str, db_path: str = DB_PATH) -> Dict[str, Any]:
    """Consulta un producto por su código o nombre y devuelve características, precio y disponibilidad."""
    if not isinstance(consulta, str) or not consulta.strip():
        return {
            "encontrado": False,
            "mensaje": "Debes indicar el nombre o código del producto a consultar.",
        }

    consulta_limpia = consulta.strip()
    if len(consulta_limpia) > 200:
        return {
            "encontrado": False,
            "mensaje": "La consulta del producto es demasiado extensa.",
        }

    codigo_candidato = consulta_limpia.upper()
    norm_consulta = _normalize_text(consulta_limpia)
    tokens = _extract_search_tokens(consulta_limpia)
    singular_tokens = [_singularize_token(t) for t in tokens]

    conn = get_readonly_connection(db_path)
    try:
        base_select = """
            SELECT codigo, nombre, categoria, descripcion, marca,
                   precio_centimos, stock, estado, fecha_actualizacion
            FROM productos
        """
        row_exact_code = conn.execute(
            base_select + " WHERE UPPER(codigo) = ?",
            (codigo_candidato,),
        ).fetchone()
        if row_exact_code is not None:
            return {
                "encontrado": True,
                "coincidencia_unica": True,
                "requiere_aclaracion": False,
                "producto": _serialize_product(row_exact_code),
                "nota_catalogo": CATALOG_DISCLAIMER,
            }

        row_exact_name = conn.execute(
            base_select + " WHERE norm_text(nombre) = ?",
            (norm_consulta,),
        ).fetchone()
        if row_exact_name is not None:
            return {
                "encontrado": True,
                "coincidencia_unica": True,
                "requiere_aclaracion": False,
                "producto": _serialize_product(row_exact_name),
                "nota_catalogo": CATALOG_DISCLAIMER,
            }

        rows = _query_products_by_tokens(conn, tokens, ["nombre"], limit=10)
        if not rows and singular_tokens != tokens:
            rows = _query_products_by_tokens(conn, singular_tokens, ["nombre"], limit=10)
        if not rows:
            rows = _query_products_by_tokens(
                conn, tokens, ["nombre", "descripcion", "marca", "categoria"], limit=10
            )
        if not rows and singular_tokens != tokens:
            rows = _query_products_by_tokens(
                conn, singular_tokens, ["nombre", "descripcion", "marca", "categoria"], limit=10
            )

        if not rows:
            return {
                "encontrado": False,
                "consulta": consulta_limpia,
                "mensaje": f"No se encontró ningún producto que coincida con '{consulta_limpia}' en el catálogo.",
            }

        items = [_serialize_product(r) for r in rows]
        if len(items) == 1:
            return {
                "encontrado": True,
                "coincidencia_unica": True,
                "requiere_aclaracion": False,
                "producto": items[0],
                "nota_catalogo": CATALOG_DISCLAIMER,
            }

        return {
            "encontrado": True,
            "coincidencia_unica": False,
            "requiere_aclaracion": True,
            "total_coincidencias": len(items),
            "mensaje": (
                "Se encontraron varios productos coincidentes. "
                "Solicita al usuario aclarar cuál desea consultar."
            ),
            "productos": items,
            "nota_catalogo": CATALOG_DISCLAIMER,
        }
    finally:
        conn.close()


def buscar_productos(
    nombre: Optional[str] = None,
    categoria: Optional[str] = None,
    marca: Optional[str] = None,
    precio_minimo: Optional[Any] = None,
    precio_maximo: Optional[Any] = None,
    disponibilidad: Optional[str] = None,
    ordenar_por: Optional[str] = None,
    limite: Optional[int] = 20,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """Busca productos mediante filtros opcionales de nombre, categoría, marca, precios y disponibilidad."""
    for text_field_name, text_value in (
        ("nombre", nombre),
        ("categoria", categoria),
        ("marca", marca),
        ("disponibilidad", disponibilidad),
        ("ordenar_por", ordenar_por),
    ):
        if text_value is not None and not isinstance(text_value, str):
            return {"error": f"El parámetro '{text_field_name}' debe ser una cadena de texto."}

    min_centimos, err_min = _parse_price_pen_to_centimos(precio_minimo, "precio_minimo")
    if err_min:
        return {"error": err_min}

    max_centimos, err_max = _parse_price_pen_to_centimos(precio_maximo, "precio_maximo")
    if err_max:
        return {"error": err_max}

    if min_centimos is not None and max_centimos is not None and min_centimos > max_centimos:
        return {"error": "El precio mínimo no puede ser mayor que el precio máximo."}

    avail_canon: Optional[str] = None
    if isinstance(disponibilidad, str) and disponibilidad.strip():
        avail_canon = _normalize_availability(disponibilidad)
        if avail_canon is None:
            return {
                "error": (
                    "Disponibilidad no válida. Valores permitidos: "
                    "Disponible, Agotado, No disponible."
                )
            }

    order_key = "codigo_asc"
    if isinstance(ordenar_por, str) and ordenar_por.strip():
        norm_order = _normalize_text(ordenar_por).replace(" ", "_")
        if norm_order not in ALLOWED_PRODUCT_SORT_FIELDS:
            return {
                "error": (
                    "Criterio de ordenamiento no válido. Valores permitidos: "
                    "codigo_asc, precio_asc, precio_desc, nombre_asc, stock_desc."
                )
            }
        order_key = norm_order

    if limite is None:
        safe_limit = 20
    elif isinstance(limite, bool) or not isinstance(limite, int) or not (1 <= limite <= 50):
        return {"error": "El parámetro 'limite' debe ser un número entero entre 1 y 50."}
    else:
        safe_limit = limite

    base_clauses: List[str] = []
    base_params: List[Any] = []

    cat_canon: Optional[str] = None
    cat_filter_applied: Optional[str] = None
    if isinstance(categoria, str) and categoria.strip():
        cat_canon = _normalize_category(categoria)
        if cat_canon is not None:
            base_clauses.append("categoria = ?")
            base_params.append(cat_canon)
            cat_filter_applied = cat_canon
        else:
            norm_cat = _normalize_text(categoria)
            base_clauses.append("norm_text(categoria) LIKE ? ESCAPE '\\'")
            base_params.append(f"%{_escape_like(norm_cat)}%")
            cat_filter_applied = categoria.strip()

    marca_filter: Optional[str] = None
    if isinstance(marca, str) and marca.strip():
        norm_marca = _normalize_text(marca)
        base_clauses.append("norm_text(marca) LIKE ? ESCAPE '\\'")
        base_params.append(f"%{_escape_like(norm_marca)}%")
        marca_filter = marca.strip()

    if min_centimos is not None:
        base_clauses.append("precio_centimos >= ?")
        base_params.append(min_centimos)

    if max_centimos is not None:
        base_clauses.append("precio_centimos <= ?")
        base_params.append(max_centimos)

    if avail_canon == "Disponible":
        base_clauses.append("estado = 'Activo' AND stock > 0")
    elif avail_canon == "Agotado":
        base_clauses.append("estado = 'Activo' AND stock = 0")
    elif avail_canon == "No disponible":
        base_clauses.append("estado = 'Inactivo'")

    tokens = _extract_search_tokens(nombre) if isinstance(nombre, str) and nombre.strip() else []
    singular_tokens = [_singularize_token(t) for t in tokens]

    def _run_search(name_tokens: List[str]) -> List[sqlite3.Row]:
        clauses = list(base_clauses)
        params = list(base_params)
        for token in name_tokens:
            pattern = f"%{_escape_like(token)}%"
            clauses.append(
                "(norm_text(nombre) LIKE ? ESCAPE '\\' "
                "OR norm_text(descripcion) LIKE ? ESCAPE '\\' "
                "OR norm_text(categoria) LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern, pattern])

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT codigo, nombre, categoria, descripcion, marca,
                   precio_centimos, stock, estado, fecha_actualizacion
            FROM productos
            {where_sql}
            ORDER BY {ALLOWED_PRODUCT_SORT_FIELDS[order_key]}
            LIMIT ?
        """
        params.append(safe_limit)
        return conn.execute(sql, params).fetchall()

    conn = get_readonly_connection(db_path)
    try:
        rows = _run_search(tokens)
        if not rows and tokens and singular_tokens != tokens:
            rows = _run_search(singular_tokens)
        items = [_serialize_product(r) for r in rows]
        return {
            "total": len(items),
            "requiere_aclaracion": len(items) > 1,
            "filtros_aplicados": {
                "nombre": nombre.strip() if isinstance(nombre, str) and nombre.strip() else None,
                "categoria": cat_filter_applied,
                "marca": marca_filter,
                "precio_minimo_soles": formatear_precio_pen(min_centimos) if min_centimos is not None else None,
                "precio_maximo_soles": formatear_precio_pen(max_centimos) if max_centimos is not None else None,
                "disponibilidad": avail_canon,
                "ordenar_por": order_key,
            },
            "productos": items,
            "nota_catalogo": CATALOG_DISCLAIMER,
        }
    finally:
        conn.close()


def resumir_productos(agrupar_por: Optional[str] = "disponibilidad", db_path: str = DB_PATH) -> Dict[str, Any]:
    """Obtiene conteos de productos, unidades disponibles y productos agotados según criterios autorizados."""
    if agrupar_por is None:
        campo = "disponibilidad"
    elif not isinstance(agrupar_por, str):
        return {"error": "El parámetro 'agrupar_por' debe ser una cadena de texto."}
    else:
        campo = _normalize_text(agrupar_por) or "disponibilidad"

    if campo not in ALLOWED_PRODUCT_GROUP_FIELDS:
        return {
            "error": (
                "Criterio de agrupación no autorizado. "
                "Valores permitidos: disponibilidad, categoria, marca, estado."
            )
        }

    queries = {
        "disponibilidad": """
            SELECT
                CASE
                    WHEN estado != 'Activo' THEN 'No disponible'
                    WHEN stock > 0 THEN 'Disponible'
                    ELSE 'Agotado'
                END AS criterio,
                COUNT(*) AS cantidad_productos,
                COALESCE(SUM(stock), 0) AS total_unidades
            FROM productos
            GROUP BY criterio
            ORDER BY cantidad_productos DESC, criterio ASC
        """,
        "categoria": """
            SELECT
                categoria AS criterio,
                COUNT(*) AS cantidad_productos,
                COALESCE(SUM(CASE WHEN estado = 'Activo' THEN stock ELSE 0 END), 0) AS total_unidades,
                SUM(CASE WHEN estado = 'Activo' AND stock > 0 THEN 1 ELSE 0 END) AS disponibles,
                SUM(CASE WHEN estado = 'Activo' AND stock = 0 THEN 1 ELSE 0 END) AS agotados
            FROM productos
            GROUP BY categoria
            ORDER BY cantidad_productos DESC, categoria ASC
        """,
        "marca": """
            SELECT
                marca AS criterio,
                COUNT(*) AS cantidad_productos,
                COALESCE(SUM(CASE WHEN estado = 'Activo' THEN stock ELSE 0 END), 0) AS total_unidades
            FROM productos
            GROUP BY marca
            ORDER BY cantidad_productos DESC, marca ASC
        """,
        "estado": """
            SELECT
                estado AS criterio,
                COUNT(*) AS cantidad_productos,
                COALESCE(SUM(stock), 0) AS total_unidades
            FROM productos
            GROUP BY estado
            ORDER BY cantidad_productos DESC, estado ASC
        """,
    }

    conn = get_readonly_connection(db_path)
    try:
        totals_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_productos,
                SUM(CASE WHEN estado = 'Activo' AND stock > 0 THEN 1 ELSE 0 END) AS productos_disponibles,
                SUM(CASE WHEN estado = 'Activo' AND stock = 0 THEN 1 ELSE 0 END) AS productos_agotados,
                SUM(CASE WHEN estado != 'Activo' THEN 1 ELSE 0 END) AS productos_no_disponibles,
                COALESCE(SUM(stock), 0) AS total_unidades_stock,
                COALESCE(SUM(CASE WHEN estado = 'Activo' AND stock > 0 THEN stock ELSE 0 END), 0) AS unidades_disponibles
            FROM productos
            """
        ).fetchone()

        group_rows = conn.execute(queries[campo]).fetchall()
        out_of_stock_rows = conn.execute(
            """
            SELECT codigo, nombre, categoria, marca, precio_centimos, stock, estado, fecha_actualizacion
            FROM productos
            WHERE estado = 'Activo' AND stock = 0
            ORDER BY codigo ASC
            LIMIT 20
            """
        ).fetchall()

        resumen = [dict(r) for r in group_rows]
        agotados_detalle = [
            {
                "codigo": r["codigo"],
                "nombre": r["nombre"],
                "categoria": r["categoria"],
                "marca": r["marca"],
                "precio_soles": formatear_precio_pen(int(r["precio_centimos"])),
                "stock": int(r["stock"]),
                "disponibilidad": calcular_disponibilidad(r["estado"], int(r["stock"])),
            }
            for r in out_of_stock_rows
        ]

        return {
            "agrupado_por": campo,
            "total_productos": int(totals_row["total_productos"] or 0),
            "productos_disponibles": int(totals_row["productos_disponibles"] or 0),
            "productos_agotados": int(totals_row["productos_agotados"] or 0),
            "productos_no_disponibles": int(totals_row["productos_no_disponibles"] or 0),
            "total_unidades_stock": int(totals_row["total_unidades_stock"] or 0),
            "unidades_disponibles": int(totals_row["unidades_disponibles"] or 0),
            "resumen": resumen,
            "productos_agotados_detalle": agotados_detalle,
            "nota_catalogo": CATALOG_DISCLAIMER,
        }
    finally:
        conn.close()


def resumir_incidencias(agrupar_por: str = "estado", db_path: str = DB_PATH) -> Dict[str, Any]:
    """Obtiene cantidades agrupadas de incidencias por estado, prioridad, sistema o responsable."""
    campo = _normalize_text(agrupar_por) or "estado"
    if campo not in ALLOWED_GROUP_FIELDS:
        campo = "estado"

    # Consulta fija por campo validado contra lista blanca
    queries = {
        "estado": "SELECT estado AS categoria, COUNT(*) AS cantidad FROM incidencias GROUP BY estado ORDER BY cantidad DESC",
        "prioridad": "SELECT prioridad AS categoria, COUNT(*) AS cantidad FROM incidencias GROUP BY prioridad ORDER BY cantidad DESC",
        "sistema": "SELECT sistema AS categoria, COUNT(*) AS cantidad FROM incidencias GROUP BY sistema ORDER BY cantidad DESC",
        "responsable": "SELECT responsable AS categoria, COUNT(*) AS cantidad FROM incidencias GROUP BY responsable ORDER BY cantidad DESC",
    }

    conn = get_readonly_connection(db_path)
    try:
        total = conn.execute("SELECT COUNT(*) FROM incidencias").fetchone()[0]
        rows = conn.execute(queries[campo]).fetchall()
        return {
            "agrupado_por": campo,
            "total_incidencias": total,
            "resumen": [{"categoria": r["categoria"], "cantidad": r["cantidad"]} for r in rows],
        }
    finally:
        conn.close()


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _extract_search_tokens(text: Optional[str]) -> List[str]:
    norm = _normalize_text(text)
    if not norm:
        return []
    tokens = [t for t in norm.split() if len(t) >= 2 and t not in _SPANISH_STOPWORDS]
    if not tokens:
        tokens = [t for t in norm.split() if len(t) >= 2]
    return tokens[:6]


def _singularize_token(token: str) -> str:
    if len(token) <= 3:
        return token
    if token.endswith("ces") and len(token) > 4:
        return token[:-3] + "z"
    if token.endswith(("ores", "ones", "ales", "edes", "iles")) and len(token) > 4:
        return token[:-2]
    if token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _normalize_category(value: Optional[str]) -> Optional[str]:
    norm = _normalize_text(value)
    if not norm:
        return None
    if norm in _CATEGORY_SYNONYMS:
        return _CATEGORY_SYNONYMS[norm]
    for cat in ALLOWED_PRODUCT_CATEGORIES:
        if _normalize_text(cat) == norm:
            return cat
    for key, canonical in _CATEGORY_SYNONYMS.items():
        if key in norm:
            return canonical
    return None


def _normalize_availability(value: Optional[str]) -> Optional[str]:
    norm = _normalize_text(value)
    if not norm:
        return None
    if norm in _AVAILABILITY_SYNONYMS:
        return _AVAILABILITY_SYNONYMS[norm]
    for avail in ALLOWED_AVAILABILITIES:
        if _normalize_text(avail) == norm:
            return avail
    return None


def _parse_price_pen_to_centimos(value: Any, field_name: str) -> Tuple[Optional[int], Optional[str]]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    if isinstance(value, bool):
        return None, f"El parámetro '{field_name}' debe ser un número válido en soles."
    try:
        raw_str = str(value).strip().replace(",", ".")
        dec = Decimal(raw_str)
    except (InvalidOperation, ValueError):
        return None, f"El parámetro '{field_name}' debe ser un monto numérico válido en soles."
    if not dec.is_finite():
        return None, f"El parámetro '{field_name}' debe ser un número finito."
    if dec < Decimal("0"):
        return None, f"El parámetro '{field_name}' no puede ser negativo."
    centimos = int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return centimos, None


def _serialize_product(row: sqlite3.Row) -> Dict[str, Any]:
    precio_centimos = int(row["precio_centimos"])
    stock = int(row["stock"])
    estado = row["estado"]
    return {
        "codigo": row["codigo"],
        "nombre": row["nombre"],
        "categoria": row["categoria"],
        "descripcion": row["descripcion"],
        "marca": row["marca"],
        "precio_centimos": precio_centimos,
        "precio_soles": formatear_precio_pen(precio_centimos),
        "moneda": "PEN",
        "stock": stock,
        "estado": estado,
        "disponibilidad": calcular_disponibilidad(estado, stock),
        "fecha_actualizacion": row["fecha_actualizacion"],
    }


def _query_products_by_tokens(
    conn: sqlite3.Connection,
    tokens: List[str],
    columns: List[str],
    limit: int = 10,
) -> List[sqlite3.Row]:
    if not tokens:
        return []
    clauses: List[str] = []
    params: List[Any] = []
    for token in tokens:
        pattern = f"%{_escape_like(token)}%"
        col_checks = " OR ".join(f"norm_text({col}) LIKE ? ESCAPE '\\'" for col in columns)
        clauses.append(f"({col_checks})")
        params.extend([pattern] * len(columns))
    sql = f"""
        SELECT codigo, nombre, categoria, descripcion, marca,
               precio_centimos, stock, estado, fecha_actualizacion
        FROM productos
        WHERE {' AND '.join(clauses)}
        ORDER BY codigo ASC
        LIMIT ?
    """
    params.append(limit)
    return conn.execute(sql, params).fetchall()


def consultar_producto(consulta: str, db_path: str = DB_PATH) -> Dict[str, Any]:
    """Consulta un producto por su código o nombre y devuelve características, precio y disponibilidad."""
    if not isinstance(consulta, str) or not consulta.strip():
        return {
            "encontrado": False,
            "mensaje": "Debes indicar el nombre o código del producto a consultar.",
        }

    consulta_limpia = consulta.strip()
    if len(consulta_limpia) > 200:
        return {
            "encontrado": False,
            "mensaje": "La consulta del producto es demasiado extensa.",
        }

    codigo_candidato = consulta_limpia.upper()
    norm_consulta = _normalize_text(consulta_limpia)
    tokens = _extract_search_tokens(consulta_limpia)
    singular_tokens = [_singularize_token(t) for t in tokens]

    conn = get_readonly_connection(db_path)
    try:
        base_select = """
            SELECT codigo, nombre, categoria, descripcion, marca,
                   precio_centimos, stock, estado, fecha_actualizacion
            FROM productos
        """
        row_exact_code = conn.execute(
            base_select + " WHERE UPPER(codigo) = ?",
            (codigo_candidato,),
        ).fetchone()
        if row_exact_code is not None:
            return {
                "encontrado": True,
                "coincidencia_unica": True,
                "requiere_aclaracion": False,
                "producto": _serialize_product(row_exact_code),
                "nota_catalogo": CATALOG_DISCLAIMER,
            }

        row_exact_name = conn.execute(
            base_select + " WHERE norm_text(nombre) = ?",
            (norm_consulta,),
        ).fetchone()
        if row_exact_name is not None:
            return {
                "encontrado": True,
                "coincidencia_unica": True,
                "requiere_aclaracion": False,
                "producto": _serialize_product(row_exact_name),
                "nota_catalogo": CATALOG_DISCLAIMER,
            }

        rows = _query_products_by_tokens(conn, tokens, ["nombre"], limit=10)
        if not rows and singular_tokens != tokens:
            rows = _query_products_by_tokens(conn, singular_tokens, ["nombre"], limit=10)
        if not rows:
            rows = _query_products_by_tokens(
                conn, tokens, ["nombre", "descripcion", "marca", "categoria"], limit=10
            )
        if not rows and singular_tokens != tokens:
            rows = _query_products_by_tokens(
                conn, singular_tokens, ["nombre", "descripcion", "marca", "categoria"], limit=10
            )

        if not rows:
            return {
                "encontrado": False,
                "consulta": consulta_limpia,
                "mensaje": f"No se encontró ningún producto que coincida con '{consulta_limpia}' en el catálogo.",
            }

        items = [_serialize_product(r) for r in rows]
        if len(items) == 1:
            return {
                "encontrado": True,
                "coincidencia_unica": True,
                "requiere_aclaracion": False,
                "producto": items[0],
                "nota_catalogo": CATALOG_DISCLAIMER,
            }

        return {
            "encontrado": True,
            "coincidencia_unica": False,
            "requiere_aclaracion": True,
            "total_coincidencias": len(items),
            "mensaje": (
                "Se encontraron varios productos coincidentes. "
                "Solicita al usuario aclarar cuál desea consultar."
            ),
            "productos": items,
            "nota_catalogo": CATALOG_DISCLAIMER,
        }
    finally:
        conn.close()


def buscar_productos(
    nombre: Optional[str] = None,
    categoria: Optional[str] = None,
    marca: Optional[str] = None,
    precio_minimo: Optional[Any] = None,
    precio_maximo: Optional[Any] = None,
    disponibilidad: Optional[str] = None,
    ordenar_por: Optional[str] = None,
    limite: Optional[int] = 20,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """Busca productos mediante filtros opcionales de nombre, categoría, marca, precios y disponibilidad."""
    for text_field_name, text_value in (
        ("nombre", nombre),
        ("categoria", categoria),
        ("marca", marca),
        ("disponibilidad", disponibilidad),
        ("ordenar_por", ordenar_por),
    ):
        if text_value is not None and not isinstance(text_value, str):
            return {"error": f"El parámetro '{text_field_name}' debe ser una cadena de texto."}

    min_centimos, err_min = _parse_price_pen_to_centimos(precio_minimo, "precio_minimo")
    if err_min:
        return {"error": err_min}

    max_centimos, err_max = _parse_price_pen_to_centimos(precio_maximo, "precio_maximo")
    if err_max:
        return {"error": err_max}

    if min_centimos is not None and max_centimos is not None and min_centimos > max_centimos:
        return {"error": "El precio mínimo no puede ser mayor que el precio máximo."}

    avail_canon: Optional[str] = None
    if isinstance(disponibilidad, str) and disponibilidad.strip():
        avail_canon = _normalize_availability(disponibilidad)
        if avail_canon is None:
            return {
                "error": (
                    "Disponibilidad no válida. Valores permitidos: "
                    "Disponible, Agotado, No disponible."
                )
            }

    order_key = "codigo_asc"
    if isinstance(ordenar_por, str) and ordenar_por.strip():
        norm_order = _normalize_text(ordenar_por).replace(" ", "_")
        if norm_order not in ALLOWED_PRODUCT_SORT_FIELDS:
            return {
                "error": (
                    "Criterio de ordenamiento no válido. Valores permitidos: "
                    "codigo_asc, precio_asc, precio_desc, nombre_asc, stock_desc."
                )
            }
        order_key = norm_order

    if limite is None:
        safe_limit = 20
    elif isinstance(limite, bool) or not isinstance(limite, int) or not (1 <= limite <= 50):
        return {"error": "El parámetro 'limite' debe ser un número entero entre 1 y 50."}
    else:
        safe_limit = limite

    base_clauses: List[str] = []
    base_params: List[Any] = []

    cat_canon: Optional[str] = None
    cat_filter_applied: Optional[str] = None
    if isinstance(categoria, str) and categoria.strip():
        cat_canon = _normalize_category(categoria)
        if cat_canon is not None:
            base_clauses.append("categoria = ?")
            base_params.append(cat_canon)
            cat_filter_applied = cat_canon
        else:
            norm_cat = _normalize_text(categoria)
            base_clauses.append("norm_text(categoria) LIKE ? ESCAPE '\\'")
            base_params.append(f"%{_escape_like(norm_cat)}%")
            cat_filter_applied = categoria.strip()

    marca_filter: Optional[str] = None
    if isinstance(marca, str) and marca.strip():
        norm_marca = _normalize_text(marca)
        base_clauses.append("norm_text(marca) LIKE ? ESCAPE '\\'")
        base_params.append(f"%{_escape_like(norm_marca)}%")
        marca_filter = marca.strip()

    if min_centimos is not None:
        base_clauses.append("precio_centimos >= ?")
        base_params.append(min_centimos)

    if max_centimos is not None:
        base_clauses.append("precio_centimos <= ?")
        base_params.append(max_centimos)

    if avail_canon == "Disponible":
        base_clauses.append("estado = 'Activo' AND stock > 0")
    elif avail_canon == "Agotado":
        base_clauses.append("estado = 'Activo' AND stock = 0")
    elif avail_canon == "No disponible":
        base_clauses.append("estado = 'Inactivo'")

    tokens = _extract_search_tokens(nombre) if isinstance(nombre, str) and nombre.strip() else []
    singular_tokens = [_singularize_token(t) for t in tokens]

    def _run_search(name_tokens: List[str]) -> List[sqlite3.Row]:
        clauses = list(base_clauses)
        params = list(base_params)
        for token in name_tokens:
            pattern = f"%{_escape_like(token)}%"
            clauses.append(
                "(norm_text(nombre) LIKE ? ESCAPE '\\' "
                "OR norm_text(descripcion) LIKE ? ESCAPE '\\' "
                "OR norm_text(categoria) LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern, pattern])

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT codigo, nombre, categoria, descripcion, marca,
                   precio_centimos, stock, estado, fecha_actualizacion
            FROM productos
            {where_sql}
            ORDER BY {ALLOWED_PRODUCT_SORT_FIELDS[order_key]}
            LIMIT ?
        """
        params.append(safe_limit)
        return conn.execute(sql, params).fetchall()

    conn = get_readonly_connection(db_path)
    try:
        rows = _run_search(tokens)
        if not rows and tokens and singular_tokens != tokens:
            rows = _run_search(singular_tokens)
        items = [_serialize_product(r) for r in rows]
        return {
            "total": len(items),
            "requiere_aclaracion": len(items) > 1,
            "filtros_aplicados": {
                "nombre": nombre.strip() if isinstance(nombre, str) and nombre.strip() else None,
                "categoria": cat_filter_applied,
                "marca": marca_filter,
                "precio_minimo_soles": formatear_precio_pen(min_centimos) if min_centimos is not None else None,
                "precio_maximo_soles": formatear_precio_pen(max_centimos) if max_centimos is not None else None,
                "disponibilidad": avail_canon,
                "ordenar_por": order_key,
            },
            "productos": items,
            "nota_catalogo": CATALOG_DISCLAIMER,
        }
    finally:
        conn.close()


def resumir_productos(agrupar_por: Optional[str] = "disponibilidad", db_path: str = DB_PATH) -> Dict[str, Any]:
    """Obtiene conteos de productos, unidades disponibles y productos agotados según criterios autorizados."""
    if agrupar_por is None:
        campo = "disponibilidad"
    elif not isinstance(agrupar_por, str):
        return {"error": "El parámetro 'agrupar_por' debe ser una cadena de texto."}
    else:
        campo = _normalize_text(agrupar_por) or "disponibilidad"

    if campo not in ALLOWED_PRODUCT_GROUP_FIELDS:
        return {
            "error": (
                "Criterio de agrupación no autorizado. "
                "Valores permitidos: disponibilidad, categoria, marca, estado."
            )
        }

    queries = {
        "disponibilidad": """
            SELECT
                CASE
                    WHEN estado != 'Activo' THEN 'No disponible'
                    WHEN stock > 0 THEN 'Disponible'
                    ELSE 'Agotado'
                END AS criterio,
                COUNT(*) AS cantidad_productos,
                COALESCE(SUM(stock), 0) AS total_unidades
            FROM productos
            GROUP BY criterio
            ORDER BY cantidad_productos DESC, criterio ASC
        """,
        "categoria": """
            SELECT
                categoria AS criterio,
                COUNT(*) AS cantidad_productos,
                COALESCE(SUM(CASE WHEN estado = 'Activo' THEN stock ELSE 0 END), 0) AS total_unidades,
                SUM(CASE WHEN estado = 'Activo' AND stock > 0 THEN 1 ELSE 0 END) AS disponibles,
                SUM(CASE WHEN estado = 'Activo' AND stock = 0 THEN 1 ELSE 0 END) AS agotados
            FROM productos
            GROUP BY categoria
            ORDER BY cantidad_productos DESC, categoria ASC
        """,
        "marca": """
            SELECT
                marca AS criterio,
                COUNT(*) AS cantidad_productos,
                COALESCE(SUM(CASE WHEN estado = 'Activo' THEN stock ELSE 0 END), 0) AS total_unidades
            FROM productos
            GROUP BY marca
            ORDER BY cantidad_productos DESC, marca ASC
        """,
        "estado": """
            SELECT
                estado AS criterio,
                COUNT(*) AS cantidad_productos,
                COALESCE(SUM(stock), 0) AS total_unidades
            FROM productos
            GROUP BY estado
            ORDER BY cantidad_productos DESC, estado ASC
        """,
    }

    conn = get_readonly_connection(db_path)
    try:
        totals_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_productos,
                SUM(CASE WHEN estado = 'Activo' AND stock > 0 THEN 1 ELSE 0 END) AS productos_disponibles,
                SUM(CASE WHEN estado = 'Activo' AND stock = 0 THEN 1 ELSE 0 END) AS productos_agotados,
                SUM(CASE WHEN estado != 'Activo' THEN 1 ELSE 0 END) AS productos_no_disponibles,
                COALESCE(SUM(stock), 0) AS total_unidades_stock,
                COALESCE(SUM(CASE WHEN estado = 'Activo' AND stock > 0 THEN stock ELSE 0 END), 0) AS unidades_disponibles
            FROM productos
            """
        ).fetchone()

        group_rows = conn.execute(queries[campo]).fetchall()
        out_of_stock_rows = conn.execute(
            """
            SELECT codigo, nombre, categoria, marca, precio_centimos, stock, estado, fecha_actualizacion
            FROM productos
            WHERE estado = 'Activo' AND stock = 0
            ORDER BY codigo ASC
            LIMIT 20
            """
        ).fetchall()

        resumen = [dict(r) for r in group_rows]
        agotados_detalle = [
            {
                "codigo": r["codigo"],
                "nombre": r["nombre"],
                "categoria": r["categoria"],
                "marca": r["marca"],
                "precio_soles": formatear_precio_pen(int(r["precio_centimos"])),
                "stock": int(r["stock"]),
                "disponibilidad": calcular_disponibilidad(r["estado"], int(r["stock"])),
            }
            for r in out_of_stock_rows
        ]

        return {
            "agrupado_por": campo,
            "total_productos": int(totals_row["total_productos"] or 0),
            "productos_disponibles": int(totals_row["productos_disponibles"] or 0),
            "productos_agotados": int(totals_row["productos_agotados"] or 0),
            "productos_no_disponibles": int(totals_row["productos_no_disponibles"] or 0),
            "total_unidades_stock": int(totals_row["total_unidades_stock"] or 0),
            "unidades_disponibles": int(totals_row["unidades_disponibles"] or 0),
            "resumen": resumen,
            "productos_agotados_detalle": agotados_detalle,
            "nota_catalogo": CATALOG_DISCLAIMER,
        }
    finally:
        conn.close()


TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "name": "consultar_incidencia",
        "description": (
            "Consulta una incidencia técnica específica en SQLite usando su código (por ejemplo INC-001). "
            "Úsala siempre que el usuario mencione un código concreto o pida verificar el estado actualizado de un código."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "codigo": {
                    "type": "string",
                    "description": "Código de la incidencia, por ejemplo INC-001.",
                }
            },
            "required": ["codigo"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "listar_incidencias",
        "description": (
            "Busca y lista incidencias técnicas en SQLite mediante filtros opcionales de sistema (ERP, POS, Web, Red, Correo), "
            "prioridad (Baja, Media, Alta, Crítica), estado (Pendiente, En proceso, Resuelto) o palabras clave en lenguaje natural "
            "sobre la descripción (por ejemplo: 'acceso', 'ventas', 'impresión', 'cierre de caja', 'lenta'). "
            "El usuario no necesita conocer códigos; interpreta expresiones cotidianas como 'sistema de ventas' -> POS, "
            "'aplicaciones que no funcionan' -> Web, 'incidencias solucionadas' -> Resuelto."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sistema": {
                    "type": "string",
                    "description": "Sistema afectado o término equivalente (ERP, POS, Web, Red, Correo).",
                },
                "prioridad": {
                    "type": "string",
                    "description": "Prioridad (Baja, Media, Alta, Crítica).",
                },
                "estado": {
                    "type": "string",
                    "description": "Estado actual (Pendiente, En proceso, Resuelto).",
                },
                "busqueda": {
                    "type": "string",
                    "description": "Palabras clave de búsqueda sobre la descripción del problema.",
                },
                "limite": {
                    "type": "integer",
                    "description": "Cantidad máxima de resultados a devolver (entre 1 y 50).",
                },
            },
            "additionalProperties": False,
        },
        "strict": False,
    },
    {
        "type": "function",
        "name": "resumir_incidencias",
        "description": (
            "Obtiene el conteo total y cantidades agrupadas de las incidencias registradas en SQLite "
            "por estado, prioridad, sistema o responsable."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "agrupar_por": {
                    "type": "string",
                    "enum": ["estado", "prioridad", "sistema", "responsable"],
                    "description": "Criterio de agrupación para el resumen.",
                }
            },
            "additionalProperties": False,
        },
        "strict": False,
    },
    {
        "type": "function",
        "name": "consultar_producto",
        "description": (
            "Consulta en tiempo real un producto tecnológico del catálogo SQLite por su nombre o código (ej. PRD-001, "
            "'impresora térmica', 'lector de código de barras', 'UPS'). Devuelve características, marca, precio en soles "
            "peruanos (PEN, S/ con dos decimales), stock y disponibilidad calculada (Disponible, Agotado o No disponible). "
            "Si existen varias coincidencias, solicita aclaración al usuario antes de asumir un producto. "
            "Úsala en cada consulta sobre precio o stock de un producto concreto para obtener el dato actualizado."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "consulta": {
                    "type": "string",
                    "description": "Nombre, palabras clave o código del producto a consultar (ej. 'impresora térmica' o 'PRD-001').",
                }
            },
            "required": ["consulta"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "buscar_productos",
        "description": (
            "Busca productos tecnológicos en SQLite mediante filtros opcionales: nombre o palabras clave, categoría "
            "(Equipos POS, Consumibles, Computación, Accesorios, Redes, Almacenamiento, Protección eléctrica), marca, "
            "precio mínimo y precio máximo en soles (PEN), disponibilidad (Disponible, Agotado, No disponible), "
            "ordenamiento (precio_asc, precio_desc, nombre_asc, stock_desc, codigo_asc) y límite (1 a 50). "
            "Úsala para preguntas por presupuesto, comparaciones de precios, accesorios o equipos POS, listados por categoría "
            "o productos agotados/disponibles."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nombre": {
                    "type": "string",
                    "description": "Nombre parcial o palabras clave del producto (ej. 'impresora', 'SSD', 'POS').",
                },
                "categoria": {
                    "type": "string",
                    "description": "Categoría del catálogo (Equipos POS, Consumibles, Computación, Accesorios, Redes, Almacenamiento, Protección eléctrica).",
                },
                "marca": {
                    "type": "string",
                    "description": "Marca del producto (ej. PrintCore, NetLinka, DataVolt).",
                },
                "precio_minimo": {
                    "type": "number",
                    "description": "Precio mínimo en soles peruanos (PEN), mayor o igual a 0.",
                },
                "precio_maximo": {
                    "type": "number",
                    "description": "Precio máximo en soles peruanos (PEN), mayor o igual a 0.",
                },
                "disponibilidad": {
                    "type": "string",
                    "enum": ["Disponible", "Agotado", "No disponible"],
                    "description": "Disponibilidad calculada a filtrar.",
                },
                "ordenar_por": {
                    "type": "string",
                    "enum": ["codigo_asc", "precio_asc", "precio_desc", "nombre_asc", "stock_desc"],
                    "description": "Criterio de ordenamiento para comparaciones o listados.",
                },
                "limite": {
                    "type": "integer",
                    "description": "Cantidad máxima de resultados a devolver (entre 1 y 50).",
                },
            },
            "additionalProperties": False,
        },
        "strict": False,
    },
    {
        "type": "function",
        "name": "resumir_productos",
        "description": (
            "Obtiene estadísticas actualizadas del catálogo de productos en SQLite: total de productos, "
            "productos disponibles, productos agotados (y su detalle), unidades en stock y agrupación por "
            "disponibilidad, categoría, marca o estado."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "agrupar_por": {
                    "type": "string",
                    "enum": ["disponibilidad", "categoria", "marca", "estado"],
                    "description": "Criterio autorizado de agrupación para el resumen.",
                }
            },
            "additionalProperties": False,
        },
        "strict": False,
    },
]

AUTHORIZED_TOOL_NAMES = {tool["name"] for tool in TOOL_DEFINITIONS}


def execute_tool_call(name: str, arguments_raw: Any, db_path: str = DB_PATH) -> str:
    """Valida el nombre y argumentos de la función autorizada y devuelve JSON seguro."""
    if name not in AUTHORIZED_TOOL_NAMES:
        return json.dumps(
            {"error": f"La función '{name}' no está autorizada."},
            ensure_ascii=False,
        )

    args: Dict[str, Any] = {}
    if isinstance(arguments_raw, dict):
        args = arguments_raw
    elif isinstance(arguments_raw, str) and arguments_raw.strip():
        try:
            parsed = json.loads(arguments_raw)
            if isinstance(parsed, dict):
                args = parsed
            else:
                return json.dumps(
                    {"error": "Los argumentos de la función deben ser un objeto JSON."},
                    ensure_ascii=False,
                )
        except json.JSONDecodeError:
            return json.dumps(
                {"error": "No se pudieron interpretar los argumentos JSON de la función."},
                ensure_ascii=False,
            )

    try:
        if name == "consultar_incidencia":
            result = consultar_incidencia(codigo=args.get("codigo", ""), db_path=db_path)
        elif name == "listar_incidencias":
            result = listar_incidencias(
                sistema=args.get("sistema"),
                prioridad=args.get("prioridad"),
                estado=args.get("estado"),
                busqueda=args.get("busqueda"),
                limite=args.get("limite", 20),
                db_path=db_path,
            )
        elif name == "resumir_incidencias":
            result = resumir_incidencias(
                agrupar_por=args.get("agrupar_por", "estado"),
                db_path=db_path,
            )
        elif name == "consultar_producto":
            consulta_val = args.get("consulta") or args.get("codigo") or args.get("nombre") or ""
            result = consultar_producto(consulta=consulta_val, db_path=db_path)
        elif name == "buscar_productos":
            result = buscar_productos(
                nombre=args.get("nombre"),
                categoria=args.get("categoria"),
                marca=args.get("marca"),
                precio_minimo=args.get("precio_minimo"),
                precio_maximo=args.get("precio_maximo"),
                disponibilidad=args.get("disponibilidad"),
                ordenar_por=args.get("ordenar_por"),
                limite=args.get("limite", 20),
                db_path=db_path,
            )
        elif name == "resumir_productos":
            result = resumir_productos(
                agrupar_por=args.get("agrupar_por", "disponibilidad"),
                db_path=db_path,
            )
        else:
            result = {"error": "Función no soportada."}
    except FileNotFoundError as exc:
        result = {"error": str(exc)}
    except sqlite3.Error:
        result = {"error": "Error al consultar la base de datos local."}

    return json.dumps(result, ensure_ascii=False)

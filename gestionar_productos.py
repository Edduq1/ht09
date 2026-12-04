import argparse
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

from database import get_connection, transaction, utc_now_iso
from init_db import (
    DB_PATH,
    VALID_PRODUCT_STATES,
    calcular_disponibilidad,
    formatear_precio_pen,
    init_db,
)

VALID_AVAILABILITY_FILTERS = ("Disponible", "Agotado", "No disponible")


def _parse_precio_a_centimos(precio_raw: str) -> int:
    """Valida y convierte un precio en soles (PEN) a entero en céntimos."""
    if precio_raw is None or not str(precio_raw).strip():
        raise ValueError("El precio no puede estar vacío.")
    texto = str(precio_raw).strip().replace(",", ".")
    try:
        dec = Decimal(texto)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Precio no válido: {precio_raw}. Debe ser un número en soles (ej. 399.00).") from exc
    if not dec.is_finite():
        raise ValueError("El precio debe ser un número finito.")
    if dec < Decimal("0"):
        raise ValueError("El precio no puede ser negativo.")
    if dec.as_tuple().exponent < -2:
        raise ValueError("El precio puede tener como máximo dos decimales (céntimos).")
    return int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _normalize_estado(estado_raw: str) -> Optional[str]:
    limpio = (estado_raw or "").strip().lower()
    for valid in VALID_PRODUCT_STATES:
        if valid.lower() == limpio:
            return valid
    return None


def _normalize_disponibilidad(disp_raw: str) -> Optional[str]:
    limpio = (disp_raw or "").strip().lower()
    for valid in VALID_AVAILABILITY_FILTERS:
        if valid.lower() == limpio:
            return valid
    return None


def listar_cli(
    categoria: Optional[str] = None,
    marca: Optional[str] = None,
    estado: Optional[str] = None,
    disponibilidad: Optional[str] = None,
    db_path: str = DB_PATH,
) -> int:
    """Lista los productos del catálogo en SQLite con filtros opcionales."""
    init_db(db_path)
    clauses = []
    params = []

    if categoria:
        clauses.append("LOWER(categoria) = LOWER(?)")
        params.append(categoria.strip())
    if marca:
        clauses.append("LOWER(marca) = LOWER(?)")
        params.append(marca.strip())
    if estado:
        estado_canon = _normalize_estado(estado)
        if estado_canon is None:
            print(f"Estado no válido: {estado}. Valores permitidos: {', '.join(VALID_PRODUCT_STATES)}")
            return 1
        clauses.append("estado = ?")
        params.append(estado_canon)
    if disponibilidad:
        disp_canon = _normalize_disponibilidad(disponibilidad)
        if disp_canon is None:
            print(
                f"Disponibilidad no válida: {disponibilidad}. "
                f"Valores permitidos: {', '.join(VALID_AVAILABILITY_FILTERS)}"
            )
            return 1
        if disp_canon == "Disponible":
            clauses.append("estado = 'Activo' AND stock > 0")
        elif disp_canon == "Agotado":
            clauses.append("estado = 'Activo' AND stock = 0")
        else:
            clauses.append("estado = 'Inactivo'")

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT codigo, nombre, categoria, marca, precio_centimos, stock, estado, fecha_actualizacion
        FROM productos
        {where_sql}
        ORDER BY codigo ASC
    """

    conn = get_connection(db_path)
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    if not rows:
        print("No se encontraron productos con los criterios indicados.")
        return 0

    print(
        f"{'CÓDIGO':<9} {'NOMBRE':<30} {'CATEGORÍA':<21} {'MARCA':<11} "
        f"{'PRECIO':>11} {'STOCK':>6} {'ESTADO':<9} {'DISPONIBILIDAD'}"
    )
    print("-" * 118)
    for r in rows:
        precio_str = formatear_precio_pen(r["precio_centimos"])
        disp = calcular_disponibilidad(r["estado"], r["stock"])
        print(
            f"{r['codigo']:<9} {r['nombre'][:29]:<30} {r['categoria'][:20]:<21} "
            f"{r['marca'][:10]:<11} {precio_str:>11} {r['stock']:>6} "
            f"{r['estado']:<9} {disp}"
        )
    print(f"\nTotal: {len(rows)} producto(s).")
    return 0


def consultar_cli(codigo: str, db_path: str = DB_PATH) -> int:
    """Consulta un producto específico por su código (ej. PRD-001)."""
    init_db(db_path)
    codigo_clean = codigo.strip().upper()
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT codigo, nombre, categoria, descripcion, marca,
                   precio_centimos, stock, estado, fecha_actualizacion
            FROM productos
            WHERE UPPER(codigo) = ?
            """,
            (codigo_clean,),
        ).fetchone()
    finally:
        conn.close()

    if row is None:
        print(f"No existe el producto {codigo_clean}.")
        return 1

    disp = calcular_disponibilidad(row["estado"], row["stock"])
    print(f"Código:              {row['codigo']}")
    print(f"Nombre:              {row['nombre']}")
    print(f"Categoría:           {row['categoria']}")
    print(f"Marca:               {row['marca']}")
    print(f"Descripción:         {row['descripcion']}")
    print(f"Precio (PEN):        {formatear_precio_pen(row['precio_centimos'])}")
    print(f"Stock:               {row['stock']}")
    print(f"Estado:              {row['estado']}")
    print(f"Disponibilidad:      {disp}")
    print(f"Fecha actualización: {row['fecha_actualizacion']}")
    return 0


def actualizar_cli(
    codigo: str,
    precio: Optional[str] = None,
    stock: Optional[int] = None,
    estado: Optional[str] = None,
    nombre: Optional[str] = None,
    categoria: Optional[str] = None,
    marca: Optional[str] = None,
    descripcion: Optional[str] = None,
    db_path: str = DB_PATH,
) -> int:
    """Actualiza campos validados de un producto existente y registra fecha_actualizacion."""
    init_db(db_path)
    codigo_clean = codigo.strip().upper()

    updates = []
    params = []

    if precio is not None:
        try:
            precio_centimos = _parse_precio_a_centimos(precio)
        except ValueError as exc:
            print(str(exc))
            return 1
        updates.append("precio_centimos = ?")
        params.append(precio_centimos)

    if stock is not None:
        if isinstance(stock, bool) or not isinstance(stock, int) or stock < 0:
            print("El stock debe ser un número entero mayor o igual a 0.")
            return 1
        updates.append("stock = ?")
        params.append(stock)

    if estado is not None:
        estado_canon = _normalize_estado(estado)
        if estado_canon is None:
            print(f"Estado no válido: {estado}. Valores permitidos: {', '.join(VALID_PRODUCT_STATES)}")
            return 1
        updates.append("estado = ?")
        params.append(estado_canon)

    if nombre is not None:
        if not nombre.strip():
            print("El nombre no puede estar vacío.")
            return 1
        updates.append("nombre = ?")
        params.append(nombre.strip())

    if categoria is not None:
        if not categoria.strip():
            print("La categoría no puede estar vacía.")
            return 1
        updates.append("categoria = ?")
        params.append(categoria.strip())

    if marca is not None:
        if not marca.strip():
            print("La marca no puede estar vacía.")
            return 1
        updates.append("marca = ?")
        params.append(marca.strip())

    if descripcion is not None:
        if not descripcion.strip():
            print("La descripción no puede estar vacía.")
            return 1
        updates.append("descripcion = ?")
        params.append(descripcion.strip())

    if not updates:
        print(
            "Debes indicar al menos un campo a actualizar "
            "(--precio, --stock, --estado, --nombre, --categoria, --marca o --descripcion)."
        )
        return 1

    now = utc_now_iso()
    updates.append("fecha_actualizacion = ?")
    params.append(now)
    params.append(codigo_clean)

    with transaction(db_path) as conn:
        existing = conn.execute(
            "SELECT codigo FROM productos WHERE UPPER(codigo) = ?",
            (codigo_clean,),
        ).fetchone()
        if existing is None:
            print(f"No existe el producto {codigo_clean}.")
            return 1

        conn.execute(
            f"UPDATE productos SET {', '.join(updates)} WHERE UPPER(codigo) = ?",
            params,
        )
        updated = conn.execute(
            """
            SELECT codigo, nombre, precio_centimos, stock, estado, fecha_actualizacion
            FROM productos
            WHERE UPPER(codigo) = ?
            """,
            (codigo_clean,),
        ).fetchone()

    disp = calcular_disponibilidad(updated["estado"], updated["stock"])
    print(
        f"Producto {updated['codigo']} ({updated['nombre']}) actualizado: "
        f"precio={formatear_precio_pen(updated['precio_centimos'])}, "
        f"stock={updated['stock']}, estado={updated['estado']}, "
        f"disponibilidad={disp}, fecha_actualizacion={updated['fecha_actualizacion']}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Administración local del catálogo de productos en SQLite (EMPRESOFT PERU S.A.C.)."
    )
    sub = parser.add_subparsers(dest="comando", required=True)

    p_listar = sub.add_parser("listar", help="Lista los productos registrados.")
    p_listar.add_argument("--categoria", help="Filtrar por categoría exacta.")
    p_listar.add_argument("--marca", help="Filtrar por marca exacta.")
    p_listar.add_argument("--estado", help="Filtrar por estado (Activo, Inactivo).")
    p_listar.add_argument(
        "--disponibilidad",
        help="Filtrar por disponibilidad calculada (Disponible, Agotado, No disponible).",
    )

    p_consultar = sub.add_parser("consultar", help="Consulta un producto por su código.")
    p_consultar.add_argument("codigo", help="Código del producto (ej. PRD-001).")

    p_actualizar = sub.add_parser("actualizar", help="Actualiza un producto existente.")
    p_actualizar.add_argument("codigo", help="Código del producto (ej. PRD-001).")
    p_actualizar.add_argument("--precio", help="Nuevo precio en soles PEN (ej. 399.00).")
    p_actualizar.add_argument("--stock", type=int, help="Nuevo stock entero (>= 0).")
    p_actualizar.add_argument("--estado", choices=VALID_PRODUCT_STATES, help="Nuevo estado (Activo o Inactivo).")
    p_actualizar.add_argument("--nombre", help="Nuevo nombre del producto.")
    p_actualizar.add_argument("--categoria", help="Nueva categoría del producto.")
    p_actualizar.add_argument("--marca", help="Nueva marca del producto.")
    p_actualizar.add_argument("--descripcion", help="Nueva descripción del producto.")

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.comando == "listar":
        return listar_cli(
            categoria=args.categoria,
            marca=args.marca,
            estado=args.estado,
            disponibilidad=args.disponibilidad,
        )
    if args.comando == "consultar":
        return consultar_cli(codigo=args.codigo)
    if args.comando == "actualizar":
        return actualizar_cli(
            codigo=args.codigo,
            precio=args.precio,
            stock=args.stock,
            estado=args.estado,
            nombre=args.nombre,
            categoria=args.categoria,
            marca=args.marca,
            descripcion=args.descripcion,
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())


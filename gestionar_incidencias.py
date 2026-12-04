import argparse
import sys
from typing import Optional

from database import get_connection, transaction, utc_now_iso
from init_db import DB_PATH, init_db

VALID_STATES = ("Pendiente", "En proceso", "Resuelto")
VALID_PRIORITIES = ("Baja", "Media", "Alta", "Crítica")


def listar_cli(
    sistema: Optional[str] = None,
    estado: Optional[str] = None,
    prioridad: Optional[str] = None,
    db_path: str = DB_PATH,
) -> int:
    init_db(db_path)
    clauses = []
    params = []

    if sistema:
        clauses.append("LOWER(sistema) = LOWER(?)")
        params.append(sistema.strip())
    if estado:
        clauses.append("LOWER(estado) = LOWER(?)")
        params.append(estado.strip())
    if prioridad:
        clauses.append("LOWER(prioridad) = LOWER(?)")
        params.append(prioridad.strip())

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT codigo, sistema, prioridad, estado, responsable, descripcion, fecha_actualizacion
        FROM incidencias
        {where_sql}
        ORDER BY codigo ASC
    """

    conn = get_connection(db_path)
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    if not rows:
        print("No se encontraron incidencias con los criterios indicados.")
        return 0

    print(f"{'CÓDIGO':<9} {'SISTEMA':<8} {'PRIORIDAD':<9} {'ESTADO':<12} {'RESPONSABLE':<12} DESCRIPCIÓN")
    print("-" * 88)
    for r in rows:
        print(
            f"{r['codigo']:<9} {r['sistema']:<8} {r['prioridad']:<9} "
            f"{r['estado']:<12} {r['responsable']:<12} {r['descripcion']}"
        )
    print(f"\nTotal: {len(rows)} incidencia(s).")
    return 0


def consultar_cli(codigo: str, db_path: str = DB_PATH) -> int:
    init_db(db_path)
    codigo_clean = codigo.strip().upper()
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT codigo, sistema, descripcion, prioridad, estado,
                   responsable, fecha_registro, fecha_actualizacion
            FROM incidencias
            WHERE UPPER(codigo) = ?
            """,
            (codigo_clean,),
        ).fetchone()
    finally:
        conn.close()

    if row is None:
        print(f"No existe la incidencia {codigo_clean}.")
        return 1

    print(f"Código:              {row['codigo']}")
    print(f"Sistema:             {row['sistema']}")
    print(f"Descripción:         {row['descripcion']}")
    print(f"Prioridad:           {row['prioridad']}")
    print(f"Estado:              {row['estado']}")
    print(f"Responsable:         {row['responsable']}")
    print(f"Fecha registro:      {row['fecha_registro']}")
    print(f"Fecha actualización: {row['fecha_actualizacion']}")
    return 0


def actualizar_cli(
    codigo: str,
    estado: Optional[str] = None,
    prioridad: Optional[str] = None,
    responsable: Optional[str] = None,
    descripcion: Optional[str] = None,
    db_path: str = DB_PATH,
) -> int:
    init_db(db_path)
    codigo_clean = codigo.strip().upper()

    updates = []
    params = []

    if estado is not None:
        if estado not in VALID_STATES:
            print(f"Estado no válido: {estado}. Valores permitidos: {', '.join(VALID_STATES)}")
            return 1
        updates.append("estado = ?")
        params.append(estado)

    if prioridad is not None:
        if prioridad not in VALID_PRIORITIES:
            print(f"Prioridad no válida: {prioridad}. Valores permitidos: {', '.join(VALID_PRIORITIES)}")
            return 1
        updates.append("prioridad = ?")
        params.append(prioridad)

    if responsable is not None:
        if not responsable.strip():
            print("El responsable no puede estar vacío.")
            return 1
        updates.append("responsable = ?")
        params.append(responsable.strip())

    if descripcion is not None:
        if not descripcion.strip():
            print("La descripción no puede estar vacía.")
            return 1
        updates.append("descripcion = ?")
        params.append(descripcion.strip())

    if not updates:
        print("Debes indicar al menos un campo a actualizar (--estado, --prioridad, --responsable o --descripcion).")
        return 1

    now = utc_now_iso()
    updates.append("fecha_actualizacion = ?")
    params.append(now)
    params.append(codigo_clean)

    with transaction(db_path) as conn:
        existing = conn.execute(
            "SELECT codigo, estado, prioridad, responsable FROM incidencias WHERE UPPER(codigo) = ?",
            (codigo_clean,),
        ).fetchone()
        if existing is None:
            print(f"No existe la incidencia {codigo_clean}.")
            return 1

        conn.execute(
            f"UPDATE incidencias SET {', '.join(updates)} WHERE UPPER(codigo) = ?",
            params,
        )
        updated = conn.execute(
            "SELECT codigo, sistema, prioridad, estado, responsable, fecha_actualizacion FROM incidencias WHERE UPPER(codigo) = ?",
            (codigo_clean,),
        ).fetchone()

    print(
        f"Incidencia {updated['codigo']} actualizada: "
        f"estado={updated['estado']}, prioridad={updated['prioridad']}, "
        f"responsable={updated['responsable']}, fecha_actualizacion={updated['fecha_actualizacion']}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Administración local de incidencias técnicas en SQLite (EMPRESOFT PERU S.A.C.)."
    )
    sub = parser.add_subparsers(dest="comando", required=True)

    p_listar = sub.add_parser("listar", help="Lista las incidencias registradas.")
    p_listar.add_argument("--sistema", help="Filtrar por sistema (ERP, POS, Web, Red, Correo).")
    p_listar.add_argument("--estado", help="Filtrar por estado (Pendiente, En proceso, Resuelto).")
    p_listar.add_argument("--prioridad", help="Filtrar por prioridad (Baja, Media, Alta, Crítica).")

    p_consultar = sub.add_parser("consultar", help="Consulta una incidencia por su código.")
    p_consultar.add_argument("codigo", help="Código de la incidencia (ej. INC-001).")

    p_actualizar = sub.add_parser("actualizar", help="Actualiza una incidencia existente.")
    p_actualizar.add_argument("codigo", help="Código de la incidencia (ej. INC-001).")
    p_actualizar.add_argument("--estado", choices=VALID_STATES, help="Nuevo estado.")
    p_actualizar.add_argument("--prioridad", choices=VALID_PRIORITIES, help="Nueva prioridad.")
    p_actualizar.add_argument("--responsable", help="Nuevo responsable.")
    p_actualizar.add_argument("--descripcion", help="Nueva descripción.")

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.comando == "listar":
        return listar_cli(sistema=args.sistema, estado=args.estado, prioridad=args.prioridad)
    if args.comando == "consultar":
        return consultar_cli(codigo=args.codigo)
    if args.comando == "actualizar":
        return actualizar_cli(
            codigo=args.codigo,
            estado=args.estado,
            prioridad=args.prioridad,
            responsable=args.responsable,
            descripcion=args.descripcion,
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())

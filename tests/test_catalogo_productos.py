import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import agent_tools
import app as flask_app_module
import configurar_herramientas
import database
import gestionar_productos
import init_db


class _FakeTool:
    def __init__(self, tool_type, name=None, server_label=None):
        self.type = tool_type
        self.name = name
        self.server_label = server_label


class _FakeDefinition:
    def __init__(self, data):
        self._data = data
        self.kind = data.get("kind")
        self.model = data.get("model")
        self.instructions = data.get("instructions")
        self.tools = data.get("tools", [])

    def as_dict(self):
        return dict(self._data)


class CatalogoProductosTests(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test_empresoft.db")
        init_db.init_db(self.db_path)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_01_cuatro_tablas_y_esquema_productos(self):
        conn = sqlite3.connect(self.db_path)
        try:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            self.assertTrue(
                {"conversaciones", "historial_mensajes", "incidencias", "productos"}.issubset(tables)
            )

            cols = [
                r[1]
                for r in conn.execute("PRAGMA table_info(productos)").fetchall()
            ]
            self.assertEqual(
                cols,
                [
                    "id",
                    "codigo",
                    "nombre",
                    "categoria",
                    "descripcion",
                    "marca",
                    "precio_centimos",
                    "stock",
                    "estado",
                    "fecha_actualizacion",
                ],
            )
            self.assertNotIn("disponibilidad", cols)

            # Verificar restricciones CHECK en precio, stock y estado
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO productos (
                        codigo, nombre, categoria, descripcion, marca,
                        precio_centimos, stock, estado, fecha_actualizacion
                    ) VALUES ('PRD-ERR1', 'X', 'Redes', 'X', 'M', -1, 1, 'Activo', '2026-12-01T00:00:00Z')
                    """
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO productos (
                        codigo, nombre, categoria, descripcion, marca,
                        precio_centimos, stock, estado, fecha_actualizacion
                    ) VALUES ('PRD-ERR2', 'X', 'Redes', 'X', 'M', 100, -5, 'Activo', '2026-12-01T00:00:00Z')
                    """
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO productos (
                        codigo, nombre, categoria, descripcion, marca,
                        precio_centimos, stock, estado, fecha_actualizacion
                    ) VALUES ('PRD-ERR3', 'X', 'Redes', 'X', 'M', 100, 1, 'Descontinuado', '2026-12-01T00:00:00Z')
                    """
                )
        finally:
            conn.close()

    def test_02_veinte_productos_e_idempotencia_init_db(self):
        conn = sqlite3.connect(self.db_path)
        try:
            count_prod = conn.execute("SELECT COUNT(*) FROM productos").fetchone()[0]
            count_inc = conn.execute("SELECT COUNT(*) FROM incidencias").fetchone()[0]
            self.assertEqual(count_prod, 20)
            self.assertEqual(count_inc, 20)
        finally:
            conn.close()

        # Modificar un precio y stock, re-ejecutar init_db y confirmar que NO se restauran ni duplican
        rc = gestionar_productos.actualizar_cli(
            "PRD-001", precio="410.50", stock=99, db_path=self.db_path
        )
        self.assertEqual(rc, 0)
        init_db.init_db(self.db_path)

        res = agent_tools.consultar_producto("PRD-001", db_path=self.db_path)
        self.assertTrue(res["encontrado"])
        self.assertEqual(res["producto"]["precio_centimos"], 41050)
        self.assertEqual(res["producto"]["precio_soles"], "S/ 410.50")
        self.assertEqual(res["producto"]["stock"], 99)

        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM productos").fetchone()[0], 20)
        finally:
            conn.close()

    def test_03_conservacion_conversaciones_e_historial_en_bd_temporal(self):
        conv = database.create_conversation(
            sesion_id="sesion-prueba-1234567890",
            agente_id="agente2",
            titulo="Consulta inicial",
            db_path=self.db_path,
        )
        database.add_exchange(
            conv_id=conv["id"],
            sesion_id="sesion-prueba-1234567890",
            user_message="¿Cuál es el precio de la impresora térmica?",
            assistant_reply="Cuesta S/ 350.00.",
            db_path=self.db_path,
        )
        init_db.init_db(self.db_path)
        msgs = database.get_messages(
            conv_id=conv["id"],
            sesion_id="sesion-prueba-1234567890",
            db_path=self.db_path,
        )
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["contenido"], "¿Cuál es el precio de la impresora térmica?")

    def test_04_consultar_producto_exacto_natural_ambiguo_e_inexistente(self):
        # Por código en minúsculas
        by_code = agent_tools.consultar_producto("prd-001", db_path=self.db_path)
        self.assertTrue(by_code["encontrado"])
        self.assertTrue(by_code["coincidencia_unica"])
        self.assertEqual(by_code["producto"]["nombre"], "Impresora térmica 80 mm")
        self.assertEqual(by_code["producto"]["precio_soles"], "S/ 350.00")
        self.assertEqual(by_code["producto"]["disponibilidad"], "Disponible")

        # Por nombre natural sin tildes
        by_name = agent_tools.consultar_producto("impresora termica", db_path=self.db_path)
        self.assertTrue(by_name["encontrado"])
        self.assertTrue(by_name["coincidencia_unica"])
        self.assertEqual(by_name["producto"]["codigo"], "PRD-001")

        # Ambiguo ("impresora" coincide con PRD-001 y PRD-019) -> debe pedir aclaración
        ambig = agent_tools.consultar_producto("impresora", db_path=self.db_path)
        self.assertTrue(ambig["encontrado"])
        self.assertFalse(ambig["coincidencia_unica"])
        self.assertTrue(ambig["requiere_aclaracion"])
        codigos = {p["codigo"] for p in ambig["productos"]}
        self.assertEqual(codigos, {"PRD-001", "PRD-019"})

        # Producto agotado (PRD-019)
        agotado = agent_tools.consultar_producto("impresora de etiquetas", db_path=self.db_path)
        self.assertTrue(agotado["encontrado"])
        self.assertEqual(agotado["producto"]["codigo"], "PRD-019")
        self.assertEqual(agotado["producto"]["stock"], 0)
        self.assertEqual(agotado["producto"]["disponibilidad"], "Agotado")

        # Producto inexistente
        missing = agent_tools.consultar_producto("proyector 4k", db_path=self.db_path)
        self.assertFalse(missing["encontrado"])
        missing_code = agent_tools.consultar_producto("PRD-999", db_path=self.db_path)
        self.assertFalse(missing_code["encontrado"])

    def test_05_buscar_productos_categoria_presupuesto_agotados_y_validaciones(self):
        # Por categoría (sinónimo y acento)
        redes = agent_tools.buscar_productos(categoria="redes", db_path=self.db_path)
        self.assertEqual(redes["total"], 4)
        self.assertEqual(
            {p["codigo"] for p in redes["productos"]},
            {"PRD-011", "PRD-012", "PRD-013", "PRD-014"},
        )

        # Equipos POS
        pos = agent_tools.buscar_productos(categoria="Equipos POS", db_path=self.db_path)
        self.assertEqual(pos["total"], 5)

        # Por presupuesto máximo <= 50 soles, ordenados por precio
        baratos = agent_tools.buscar_productos(
            precio_maximo=50,
            ordenar_por="precio_asc",
            db_path=self.db_path,
        )
        self.assertEqual(
            [p["codigo"] for p in baratos["productos"]],
            ["PRD-005", "PRD-013", "PRD-008", "PRD-007"],
        )

        # Rango de presupuesto
        rango = agent_tools.buscar_productos(
            precio_minimo=100,
            precio_maximo=150,
            ordenar_por="precio_asc",
            db_path=self.db_path,
        )
        self.assertEqual(
            [p["codigo"] for p in rango["productos"]],
            ["PRD-017", "PRD-020", "PRD-012", "PRD-002"],
        )

        # Productos agotados
        agotados = agent_tools.buscar_productos(disponibilidad="Agotado", db_path=self.db_path)
        self.assertEqual(agotados["total"], 1)
        self.assertEqual(agotados["productos"][0]["codigo"], "PRD-019")

        # Validaciones de argumentos inválidos
        self.assertIn("error", agent_tools.buscar_productos(precio_minimo=-10, db_path=self.db_path))
        self.assertIn(
            "error",
            agent_tools.buscar_productos(precio_minimo=200, precio_maximo=100, db_path=self.db_path),
        )
        self.assertIn(
            "error",
            agent_tools.buscar_productos(disponibilidad="Desconocido", db_path=self.db_path),
        )
        self.assertIn(
            "error",
            agent_tools.buscar_productos(limite=999, db_path=self.db_path),
        )

    def test_06_resumir_productos_y_criterios_autorizados(self):
        res = agent_tools.resumir_productos(agrupar_por="disponibilidad", db_path=self.db_path)
        self.assertEqual(res["total_productos"], 20)
        self.assertEqual(res["productos_disponibles"], 19)
        self.assertEqual(res["productos_agotados"], 1)
        self.assertEqual(res["productos_no_disponibles"], 0)
        self.assertEqual(res["productos_agotados_detalle"][0]["codigo"], "PRD-019")

        res_cat = agent_tools.resumir_productos(agrupar_por="categoria", db_path=self.db_path)
        self.assertEqual(res_cat["agrupado_por"], "categoria")
        self.assertTrue(len(res_cat["resumen"]) >= 6)

        err = agent_tools.resumir_productos(agrupar_por="precio_centimos", db_path=self.db_path)
        self.assertIn("error", err)

    def test_07_restricciones_solo_lectura_y_tablas_prohibidas(self):
        conn = agent_tools.get_readonly_connection(self.db_path)
        try:
            # Permitido leer incidencias y productos
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM productos").fetchone()[0], 20)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM incidencias").fetchone()[0], 20)

            # Prohibido leer conversaciones e historial_mensajes
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("SELECT COUNT(*) FROM conversaciones").fetchall()
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("SELECT COUNT(*) FROM historial_mensajes").fetchall()

            # Prohibido cualquier escritura o DDL
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("UPDATE productos SET stock = 0 WHERE codigo = 'PRD-001'")
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute(
                    "INSERT INTO productos (codigo, nombre, categoria, descripcion, marca, precio_centimos, stock, estado, fecha_actualizacion) "
                    "VALUES ('PRD-X', 'X', 'X', 'X', 'X', 1, 1, 'Activo', '2026-12-01T00:00:00Z')"
                )
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("DELETE FROM productos WHERE codigo = 'PRD-001'")
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("DROP TABLE productos")
        finally:
            conn.close()

        # Función no autorizada en execute_tool_call
        blocked = json.loads(agent_tools.execute_tool_call("ejecutar_sql", {"sql": "SELECT 1"}, db_path=self.db_path))
        self.assertIn("error", blocked)

    def test_08_herramientas_anteriores_incidencias_conservadas(self):
        inc = json.loads(
            agent_tools.execute_tool_call("consultar_incidencia", {"codigo": "INC-001"}, db_path=self.db_path)
        )
        self.assertTrue(inc["encontrada"])
        self.assertEqual(inc["incidencia"]["sistema"], "ERP")

        lst = json.loads(
            agent_tools.execute_tool_call(
                "listar_incidencias", {"sistema": "POS", "estado": "Pendiente"}, db_path=self.db_path
            )
        )
        self.assertEqual(lst["total"], 1)
        self.assertEqual(lst["incidencias"][0]["codigo"], "INC-002")

        summary = json.loads(
            agent_tools.execute_tool_call("resumir_incidencias", {"agrupar_por": "estado"}, db_path=self.db_path)
        )
        self.assertEqual(summary["total_incidencias"], 20)

    def test_09_cli_gestionar_productos_y_demostraciones_en_tiempo_real(self):
        # Demo 1: Consultar impresora térmica -> actualizar precio desde CLI -> volver a consultar
        antes_imp = json.loads(
            agent_tools.execute_tool_call(
                "consultar_producto", {"consulta": "Impresora térmica 80 mm"}, db_path=self.db_path
            )
        )
        self.assertEqual(antes_imp["producto"]["precio_soles"], "S/ 350.00")
        fecha_antes = antes_imp["producto"]["fecha_actualizacion"]

        rc1 = gestionar_productos.actualizar_cli("PRD-001", precio="399.00", db_path=self.db_path)
        self.assertEqual(rc1, 0)

        despues_imp = json.loads(
            agent_tools.execute_tool_call(
                "consultar_producto", {"consulta": "Impresora térmica 80 mm"}, db_path=self.db_path
            )
        )
        self.assertEqual(despues_imp["producto"]["precio_soles"], "S/ 399.00")
        self.assertNotEqual(despues_imp["producto"]["fecha_actualizacion"], fecha_antes)

        # Actualizar stock de PRD-001
        rc2 = gestionar_productos.actualizar_cli("PRD-001", stock=20, db_path=self.db_path)
        self.assertEqual(rc2, 0)
        despues_stock = agent_tools.consultar_producto("PRD-001", db_path=self.db_path)
        self.assertEqual(despues_stock["producto"]["stock"], 20)

        # Demo 2: Producto agotado (PRD-019) recibe nuevas unidades y pasa a Disponible
        antes_etiq = json.loads(
            agent_tools.execute_tool_call(
                "consultar_producto", {"consulta": "Impresora de etiquetas"}, db_path=self.db_path
            )
        )
        self.assertEqual(antes_etiq["producto"]["stock"], 0)
        self.assertEqual(antes_etiq["producto"]["disponibilidad"], "Agotado")

        rc3 = gestionar_productos.actualizar_cli("PRD-019", stock=10, db_path=self.db_path)
        self.assertEqual(rc3, 0)

        despues_etiq = json.loads(
            agent_tools.execute_tool_call(
                "consultar_producto", {"consulta": "Impresora de etiquetas"}, db_path=self.db_path
            )
        )
        self.assertEqual(despues_etiq["producto"]["stock"], 10)
        self.assertEqual(despues_etiq["producto"]["disponibilidad"], "Disponible")

        # Estado Inactivo -> No disponible aunque tenga stock > 0
        rc4 = gestionar_productos.actualizar_cli("PRD-019", estado="Inactivo", db_path=self.db_path)
        self.assertEqual(rc4, 0)
        inactivo = agent_tools.consultar_producto("PRD-019", db_path=self.db_path)
        self.assertEqual(inactivo["producto"]["disponibilidad"], "No disponible")

        # Validaciones CLI
        self.assertEqual(gestionar_productos.actualizar_cli("PRD-001", precio="-5", db_path=self.db_path), 1)
        self.assertEqual(gestionar_productos.actualizar_cli("PRD-001", precio="10.999", db_path=self.db_path), 1)
        self.assertEqual(gestionar_productos.actualizar_cli("PRD-001", stock=-1, db_path=self.db_path), 1)
        self.assertEqual(gestionar_productos.actualizar_cli("PRD-001", estado="Otro", db_path=self.db_path), 1)
        self.assertEqual(gestionar_productos.actualizar_cli("PRD-999", stock=5, db_path=self.db_path), 1)
        self.assertEqual(gestionar_productos.consultar_cli("PRD-999", db_path=self.db_path), 1)

    def test_10_configurar_herramientas_conserva_propiedades(self):
        fake_def = _FakeDefinition(
            {
                "kind": "prompt",
                "model": "gpt-4o",
                "instructions": "Eres Empresoft Support. Atiende incidencias de sistemas.",
                "tools": [
                    {"type": "file_search", "vector_store_ids": ["vs_123"]},
                    {"type": "mcp", "server_label": "empresoft_toolbox"},
                    {"type": "function", "name": "consultar_incidencia"},
                ],
            }
        )
        updated = configurar_herramientas.build_updated_definition(fake_def, ampliar_instrucciones=True)
        self.assertEqual(updated["model"], "gpt-4o")
        self.assertIn("Eres Empresoft Support. Atiende incidencias de sistemas.", updated["instructions"])
        self.assertIn(configurar_herramientas.PRODUCT_CATALOG_INSTRUCTIONS_MARKER, updated["instructions"])

        tool_types = [t["type"] for t in updated["tools"]]
        self.assertIn("file_search", tool_types)
        self.assertIn("mcp", tool_types)

        fn_names = [t["name"] for t in updated["tools"] if t.get("type") == "function"]
        self.assertEqual(
            sorted(fn_names),
            [
                "buscar_productos",
                "consultar_incidencia",
                "consultar_producto",
                "listar_incidencias",
                "resumir_incidencias",
                "resumir_productos",
            ],
        )

        # Idempotencia de build_updated_definition (no duplica bloque de instrucciones ni funciones)
        updated_twice = configurar_herramientas.build_updated_definition(
            _FakeDefinition(updated), ampliar_instrucciones=True
        )
        self.assertEqual(
            updated_twice["instructions"].count(configurar_herramientas.PRODUCT_CATALOG_INSTRUCTIONS_MARKER),
            1,
        )
        self.assertEqual(len(updated_twice["tools"]), len(updated["tools"]))

    def test_11_rutas_flask_basicas(self):
        client = flask_app_module.app.test_client()
        with client.get("/") as resp_home:
            self.assertEqual(resp_home.status_code, 200)
        with client.get("/asistencia") as resp_chat:
            self.assertEqual(resp_chat.status_code, 200)

        with client.get("/api/agents") as agents_resp:
            self.assertEqual(agents_resp.status_code, 200)
            agents_data = agents_resp.get_json()
            self.assertEqual(len(agents_data), 2)

        with client.get("/api/conversations?agent=agente2") as convs_resp:
            self.assertEqual(convs_resp.status_code, 200)
            self.assertEqual(convs_resp.get_json()["conversations"], [])

        with client.post("/api/chat", json={"agent": "agente2", "message": "   "}) as bad_chat:
            self.assertEqual(bad_chat.status_code, 400)


if __name__ == "__main__":
    unittest.main()

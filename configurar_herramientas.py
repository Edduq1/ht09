import argparse
import copy
import json
import os
import sys
from typing import Any, Dict, List, Optional

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import FunctionTool, PromptAgentDefinition
from azure.identity import InteractiveBrowserCredential
from dotenv import load_dotenv

from agent_tools import AUTHORIZED_TOOL_NAMES, TOOL_DEFINITIONS
from init_db import BASE_DIR

load_dotenv(os.path.join(BASE_DIR, ".env"))

PRODUCT_CATALOG_INSTRUCTIONS_MARKER = "[CAPACIDAD_CATALOGO_PRODUCTOS]"
PRODUCT_CATALOG_INSTRUCTIONS_ADDENDUM = (
    "\n\n"
    f"{PRODUCT_CATALOG_INSTRUCTIONS_MARKER}\n"
    "Además de la atención de soporte técnico e incidencias, estás autorizado a responder consultas "
    "sobre el catálogo interno de productos tecnológicos de EMPRESOFT PERU S.A.C. utilizando "
    "únicamente las funciones de solo lectura `consultar_producto`, `buscar_productos` y `resumir_productos`:\n"
    "- Consulta siempre la herramienta correspondiente en cada pregunta sobre precios, stock, categorías, "
    "equipos POS, comparaciones, presupuestos o productos agotados, sin inventar productos, precios ni existencias.\n"
    "- Muestra todos los precios en soles peruanos (PEN, S/ con dos decimales) y refleja la disponibilidad "
    "calculada (Disponible, Agotado o No disponible).\n"
    "- Si `consultar_producto` o `buscar_productos` devuelve varias coincidencias para un término ambiguo, "
    "pide aclaración al usuario indicando las opciones encontradas.\n"
    "- Conserva el contexto de los productos mencionados en la conversación, pero vuelve a invocar la herramienta "
    "si el usuario pide verificar el precio o stock actualizado.\n"
    "- Aclara cuando corresponda que los precios y existencias mostrados son referenciales para consultas "
    "académicas y no constituyen una oferta comercial oficial."
)


def _serialize_tool_summary(tool: Any) -> Dict[str, Any]:
    data = dict(tool) if hasattr(tool, "items") else {"raw": str(tool)}
    return {
        "type": data.get("type"),
        "name": data.get("name") or data.get("server_label"),
    }


def _merge_instructions(current_instructions: Optional[str], ampliar_instrucciones: bool) -> str:
    base_text = current_instructions or ""
    if not ampliar_instrucciones:
        return base_text
    if PRODUCT_CATALOG_INSTRUCTIONS_MARKER in base_text:
        return base_text
    if not base_text.strip():
        return PRODUCT_CATALOG_INSTRUCTIONS_ADDENDUM.strip()
    return base_text.rstrip() + PRODUCT_CATALOG_INSTRUCTIONS_ADDENDUM


def build_updated_definition(
    current_definition: Any,
    ampliar_instrucciones: bool = True,
) -> Dict[str, Any]:
    """
    Construye una nueva definición conservando íntegramente todas las propiedades
    existentes del agente (modelo, instrucciones originales, File Search, Toolbox, parámetros)
    e incorporando las FunctionTools autorizadas sin duplicarlas.
    """
    if hasattr(current_definition, "as_dict"):
        base_def = copy.deepcopy(current_definition.as_dict())
    elif hasattr(current_definition, "items"):
        base_def = copy.deepcopy(dict(current_definition))
    else:
        raise TypeError("La definición actual del agente no es serializable como diccionario.")

    kind = base_def.get("kind")
    if kind != "prompt" and not isinstance(current_definition, PromptAgentDefinition):
        raise ValueError(
            f"El tipo de agente '{kind}' no corresponde a PromptAgentDefinition; "
            "no es compatible con FunctionTool directo."
        )

    base_def["instructions"] = _merge_instructions(
        base_def.get("instructions"),
        ampliar_instrucciones=ampliar_instrucciones,
    )

    existing_tools: List[Any] = list(base_def.get("tools") or [])
    preserved_tools = [
        t
        for t in existing_tools
        if not (
            (t.get("type") == "function" if isinstance(t, dict) else getattr(t, "type", None) == "function")
            and (t.get("name") if isinstance(t, dict) else getattr(t, "name", None)) in AUTHORIZED_TOOL_NAMES
        )
    ]

    new_function_tools = [
        dict(
            FunctionTool(
                name=t["name"],
                description=t["description"],
                parameters=t["parameters"],
                strict=t.get("strict", False),
            )
        )
        for t in TOOL_DEFINITIONS
    ]

    base_def["tools"] = preserved_tools + new_function_tools
    return base_def


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspecciona y configura Function Calling en Empresoft-Soporte conservando su definición."
    )
    parser.add_argument(
        "--aplicar",
        action="store_true",
        help="Solicita confirmación y crea la nueva versión del agente en Microsoft Foundry.",
    )
    parser.add_argument(
        "--si",
        action="store_true",
        help="Confirma automáticamente la aplicación cuando se usa --aplicar.",
    )
    parser.add_argument(
        "--sin-ampliar-instrucciones",
        action="store_true",
        help="Conserva exactamente el texto actual de instructions sin añadir el bloque del catálogo.",
    )
    parser.add_argument(
        "--auth-timeout",
        type=int,
        default=None,
        help="Tiempo máximo en segundos para completar la autenticación interactiva en el navegador.",
    )
    args = parser.parse_args(argv)

    endpoint = os.environ["FOUNDRY_PROJECT_ENDPOINT"]
    agent_name = os.environ["AGENT_2_NAME"]

    cred_kwargs: Dict[str, Any] = {}
    if args.auth_timeout is not None and args.auth_timeout > 0:
        cred_kwargs["timeout"] = args.auth_timeout

    credential = InteractiveBrowserCredential(**cred_kwargs)
    project = AIProjectClient(
        endpoint=endpoint,
        credential=credential,
        allow_preview=True,
    )

    print(f"[EMPRESOFT] Inspeccionando agente remoto: {agent_name}")
    agent = project.agents.get(agent_name=agent_name)
    latest = agent.versions.latest
    current_def = latest.definition

    print(f"Nombre del agente: {agent.name}")
    print(f"Versión actual:    {latest.version}")
    print(f"Tipo (kind):       {getattr(current_def, 'kind', 'desconocido')}")
    print(f"Modelo:            {getattr(current_def, 'model', 'desconocido')}")

    current_instructions = getattr(current_def, "instructions", "") or ""
    print(f"Longitud instrucciones actuales: {len(current_instructions)} caracteres")
    print("\n--- INSTRUCCIONES ACTUALES ---")
    print(current_instructions)
    print("--- FIN INSTRUCCIONES ACTUALES ---")

    current_tools = list(getattr(current_def, "tools", None) or [])
    print("\nHerramientas actuales:")
    if not current_tools:
        print("  - (ninguna)")
    else:
        for t in current_tools:
            print(f"  - {_serialize_tool_summary(t)}")

    ampliar = not args.sin_ampliar_instrucciones
    try:
        proposed_def = build_updated_definition(current_def, ampliar_instrucciones=ampliar)
    except Exception as exc:
        print(f"\n[IMPEDIMENTO] No es posible agregar FunctionTool directamente: {exc}")
        return 1

    print("\nConfiguración propuesta para la nueva versión (conservando propiedades existentes):")
    summary = {
        "agent_name": agent_name,
        "version_base": latest.version,
        "kind": proposed_def.get("kind"),
        "model": proposed_def.get("model"),
        "ampliar_instrucciones": ampliar,
        "instructions_length_before": len(current_instructions),
        "instructions_length_after": len(proposed_def.get("instructions") or ""),
        "tools": [_serialize_tool_summary(t) for t in proposed_def.get("tools", [])],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))

    if ampliar and PRODUCT_CATALOG_INSTRUCTIONS_MARKER not in current_instructions:
        print("\n--- BLOQUE ADICIONAL PROPUESTO PARA INSTRUCCIONES ---")
        print(PRODUCT_CATALOG_INSTRUCTIONS_ADDENDUM.strip())
        print("--- FIN BLOQUE ADICIONAL ---")

    if not args.aplicar:
        print("\nModo solo inspección. Ningún cambio fue aplicado en Microsoft Foundry.")
        print("Para aplicar esta nueva versión tras revisar y autorizar el resumen, ejecuta:")
        print("  .venv\\Scripts\\python.exe configurar_herramientas.py --aplicar")
        return 0

    if not args.si:
        confirm = input("\n¿Confirmas crear una nueva versión de Empresoft-Soporte con estas herramientas? (s/N): ").strip().lower()
        if confirm not in ("s", "si", "sí"):
            print("Operación cancelada por el usuario.")
            return 0

    created_version = project.agents.create_version(
        agent_name=agent_name,
        definition=PromptAgentDefinition(**proposed_def),
    )
    print(
        f"\n[EMPRESOFT] Nueva versión creada correctamente en Foundry: "
        f"agente={agent_name} version={created_version.version}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

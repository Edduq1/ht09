import os
from dotenv import load_dotenv
from azure.identity import InteractiveBrowserCredential
from azure.ai.projects import AIProjectClient

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

endpoint = os.environ["FOUNDRY_PROJECT_ENDPOINT"]

agents = {
    os.environ["AGENT_1_NAME"]:
        "Cual es el procedimiento para solicitar vacaciones?",
    os.environ["AGENT_2_NAME"]:
        "Que debo hacer si mi sistema POS no registra una venta?"
}

print("=" * 60)
print("EMPRESOFT PERU S.A.C.")
print("PRUEBA DE CONEXION CON MICROSOFT FOUNDRY")
print("=" * 60)

with (
    InteractiveBrowserCredential() as credential,
    AIProjectClient(
        endpoint=endpoint,
        credential=credential,
        allow_preview=True
    ) as project_client,
):
    for agent_name, message in agents.items():
        print("\n" + "=" * 60)
        print(f"Agente: {agent_name}")
        print(f"Consulta: {message}")
        print("=" * 60)

        try:
            with project_client.get_openai_client(
                agent_name=agent_name
            ) as client:
                conversation = client.conversations.create()

                response = client.responses.create(
                    conversation=conversation.id,
                    input=[
                        {
                            "role": "user",
                            "content": message
                        }
                    ]
                )

                if response.output_text:
                    print("\nRespuesta:")
                    print(response.output_text)
                    print("\nESTADO: CONEXION EXITOSA")
                else:
                    print("\nESTADO: RESPUESTA VACIA")

        except Exception as error:
            print(f"\nESTADO: ERROR DE CONEXION")
            print(f"Detalle: {error}")

print("\nPrueba finalizada.")

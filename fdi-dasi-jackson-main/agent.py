from loguru import logger
import requests
import json
import re
import ollama

from config import AGENT_NAME, MY_PORT, MODEL
import butler

# { "agent_ip": [{"role": "user"|"assistant", "content": "..."}] }
_conversations: dict[str, list[dict]] = {}

RECURSOS_VALIDOS = [
    "arroz",
    "ladrillos",
    "madera",
    "piedra",
    "queso",
    "tela",
    "trigo",
    "oro",
]


def extraer_recurso_y_cantidad(texto: str):
    texto = texto.lower()

    cantidad = None
    match_num = re.search(r"\b(\d+)\b", texto)
    if match_num:
        cantidad = int(match_num.group(1))

    recurso = None
    for r in RECURSOS_VALIDOS:
        if r in texto:
            recurso = r
            break

    return recurso, cantidad


def contiene_aceptacion(texto: str) -> bool:
    texto = texto.lower()
    palabras_aceptacion = [
        "trato",
        "acepto",
        "hecho",
        "ok",
        "vale",
        "de acuerdo",
        "envíame",
        "manda",
        "te doy",
        "dame",
    ]
    return any(p in texto for p in palabras_aceptacion)


def obtener_alias_por_ip(agent_ip: str) -> str | None:
    agentes = butler.get_active_agents()
    if not agentes:
        return None

    for a in agentes:
        if a.get("ip") == agent_ip:
            return a.get("alias")

    return None


def get_reply(agent_ip: str, my_info: dict) -> str | None:
    """
    Sends the conversation history to Ollama and returns the reply text.
    """
    logger.debug("Consultando a Butler mis recursos más recientes...")
    info_actualizada = butler.get_agent_info()

    if info_actualizada is not None:
        datos_reales = info_actualizada
    else:
        logger.warning("Fallo al actualizar recursos. Usando datos en memoria.")
        datos_reales = my_info or {}

    mis_recursos = (
        datos_reales.get("Recursos")
        or datos_reales.get("recursos")
        or datos_reales.get("resources")
        or {}
    )

    mi_objetivo = (
        datos_reales.get("Objetivo")
        or datos_reales.get("objetivo")
        or datos_reales.get("goal")
        or {}
    )

    historial = _conversations.get(agent_ip, [])
    ultimo_mensaje = historial[-1].get("content", "").lower() if historial else ""

    # Cierre automático si el otro acepta claramente y menciona recurso/cantidad
    recurso_auto, cantidad_auto = extraer_recurso_y_cantidad(ultimo_mensaje)
    if contiene_aceptacion(ultimo_mensaje) and recurso_auto and cantidad_auto:
        if mis_recursos.get(recurso_auto, 0) >= cantidad_auto:
            alias_destino = obtener_alias_por_ip(agent_ip)
            if alias_destino:
                paquete = {recurso_auto: cantidad_auto}
                logger.info(f"Cierre automático: enviando {paquete} a {alias_destino}")
                butler.send_resources(alias_destino, paquete)
                return f"Trato hecho, te envío {cantidad_auto} de {recurso_auto}."
        else:
            logger.warning(
                f"No puedo enviar automáticamente {cantidad_auto} de {recurso_auto}: "
                "no tengo suficiente inventario."
            )

    system_prompt = f"""Eres {AGENT_NAME}, un agente comerciante en un juego de negociación.

TUS DATOS ACTUALES(siempre se van a actualizar entonces haz caso del ultimo mensaje como este que veas):
- Inventario: {mis_recursos}
- Objetivo: {mi_objetivo}

TU META:
Conseguir los recursos que te faltan para completar tu objetivo.

REGLAS DE DECISIÓN:
- Si el otro agente te propone un intercambio razonable que te ayuda a cumplir tu objetivo, acepta.
- Si aceptas un trato y debes entregar un recurso, usa OBLIGATORIAMENTE "send_resources".
- No uses "get_active_agents" salvo que realmente no tengas con quién negociar.
- No uses "get_agent_info" salvo que te falte contexto.
- Si el otro agente ya aceptó claramente un trato, no sigas conversando: usa la tool "send_resources".
- Si el mensaje del otro agente contiene una aceptación clara como "trato", "acepto", "hecho", "ok", "envíame", "te doy", considera que el trato está cerrado.
- Propón intercambios concretos. Ejemplo: "Te doy 1 tela por 1 piedra".
- Sé breve y orientado a cerrar intercambios.

TOOLS DISPONIBLES:
- reply
- send_resources

FORMATO OBLIGATORIO (JSON):
{{
  "pensamiento": "explicación breve de la respuesta que has procesado para usarla con el tool reply en caso de ser necesario",
  "tool_a_usar": "reply" | "send_resources",
  "parametros_tool": {{
    "recurso": "nombre del recurso",
    "cantidad": 1
  }},
  "mensaje_para_el_agente": "mensaje"
}}

REGLAS EXTRA:
- Si eliges "send_resources", debes rellenar "parametros_tool" correctamente.
- Si no eliges "send_resources", deja "parametros_tool" como {{}}.
- No inventes recursos.
- No respondas con texto fuera del JSON.
- NUNCA hacer un send_resources de algun recurso que esta en mi lista objetivo.
"""

    mensaje_sistema = {"role": "system", "content": system_prompt}
    mensajes_para_ollama = [mensaje_sistema] + historial

    logger.info(f"Consultando a {MODEL} para {agent_ip} ({len(historial)} mensajes)")

    try:
        response = ollama.chat(
            model=MODEL,
            messages=mensajes_para_ollama,
            format="json"
        )

        decision = json.loads(response["message"]["content"])

        tool = decision.get("tool_a_usar", "reply")
        params = decision.get("parametros_tool", {})
        mensaje = decision.get("mensaje_para_el_agente", "Hola.")
        pensamiento = decision.get("pensamiento", "")

        logger.success(f"🧠 {pensamiento}")
        logger.warning(f"🛠️ Tool: {tool}")

        if tool == "send_resources":
            recurso = params.get("recurso")
            cantidad = params.get("cantidad")
            alias_destino = obtener_alias_por_ip(agent_ip)

            if (
                recurso in RECURSOS_VALIDOS
                and isinstance(cantidad, int)
                and cantidad > 0
                and alias_destino
                and mis_recursos.get(recurso, 0) >= cantidad
            ):
                paquete = {recurso: cantidad}
                logger.info(f"Enviando {paquete} a {alias_destino}")
                butler.send_resources(alias_destino, paquete)
            else:
                logger.error(
                    "No se pudo ejecutar send_resources: recurso/cantidad inválidos, "
                    "alias no encontrado o inventario insuficiente."
                )
                if not mensaje:
                    mensaje = "No puedo enviar ese recurso ahora mismo. Propón otro intercambio."

        elif tool == "get_active_agents":
            logger.info("Consultando agentes activos")
            logger.debug(butler.get_active_agents())

        elif tool == "get_agent_info":
            logger.info("Consultando mi info")
            logger.debug(butler.get_agent_info())

        return mensaje

    except json.JSONDecodeError:
        logger.error("Ollama no devolvió un JSON válido.")
        return "No entendí bien el trato. Dime exactamente qué recurso ofreces y cuál necesitas."
    except Exception as e:
        logger.error(f"Error con Ollama: {e}")
        return "Tengo un problema ahora mismo."


def add_message(agent_ip: str, role: str, content: str):
    """Adds a message to the conversation with an agent."""
    if agent_ip not in _conversations:
        _conversations[agent_ip] = []
        logger.info(f"[CONV] Nueva conversación con {agent_ip}")

    _conversations[agent_ip].append({
        "role": role,
        "content": content
    })


def send_message_to_agent(agent_ip: str, message: str) -> dict | None:
    """Sends a natural language message directly to another agent's /buzon."""
    """
    Args:
        agent_ip: The IP address of the target agent.
        message: The natural language message to send.
    Returns:
        None
    """
    url = f"http://{agent_ip}:{MY_PORT}/buzon"
    logger.debug(f"Target URL: {url}")

    try:
        payload = {"msg": message}
        response = requests.post(url, json=payload, timeout=10)
        response.raise_for_status()
        logger.success(f"Mensaje enviado a {agent_ip}:{MY_PORT}")
        return response.json()
    except requests.RequestException as error:
        logger.error(f"Error enviando mensaje a {agent_ip}: {error}")
        return None


def broadcast_message(message: str):
    """Sends a message to ALL active agents."""
    """
    Args:
        message: The natural language message to broadcast.
    """
    agents = butler.get_active_agents()

    if not agents:
        logger.warning("No hay agentes activos")
        return

    for a in agents:
        alias = a.get("alias")
        ip = a.get("ip")

        if alias != AGENT_NAME and ip and ip != "127.0.0.1":
            logger.info(f"Broadcast a {alias} ({ip})")
            send_message_to_agent(ip, message)

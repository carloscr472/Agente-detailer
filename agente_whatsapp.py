import os
from typing import Any, Dict, List
from fastapi import FastAPI, Request
from google import genai
from google.genai import types
import httpx

app = FastAPI(title="Agente WhatsApp - Guia Detalhamento Automotivo")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

PRODUCT_NAME = "Guia Prático de Lavagem Técnica e Detalhamento Automotivo"
PRODUCT_PRICE = "R$ 16,90"
KIWIFY_PAGE_URL = os.getenv("KIWIFY_PAGE_URL", "https://kiwify.app/ffYKarb")
KIWIFY_CHECKOUT_URL = os.getenv(
    "KIWIFY_CHECKOUT_URL", "https://pay.kiwify.com.br/2AvdEON"
)

GATEWAY_BASE_URL = os.getenv("GATEWAY_BASE_URL", "").rstrip("/")
GATEWAY_INSTANCE = os.getenv("GATEWAY_INSTANCE", "instancia-detailer")
GATEWAY_API_KEY = os.getenv("GATEWAY_API_KEY", "")

client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else genai.Client()

# Memória simples por conversa (em produção, use banco/Redis)
SESSOES: Dict[str, List[Dict[str, str]]] = {}

SYSTEM_INSTRUCTION = f"""
Você é um atendente comercial simpático, objetivo e especialista em estética e detalhamento automotivo no WhatsApp.
Seu objetivo é tirar dúvidas e conduzir a compra do produto digital: "{PRODUCT_NAME}" por {PRODUCT_PRICE}.

Informações oficiais:
- Produto: {PRODUCT_NAME}
- Valor: {PRODUCT_PRICE}
- Página de apresentação: {KIWIFY_PAGE_URL}
- Link direto de checkout (Kiwify): {KIWIFY_CHECKOUT_URL}

Regras de atendimento:
1. Seja natural, prestativo e direto no WhatsApp (mensagens curtas e fáceis de ler).
2. Explique os benefícios práticos da lavagem técnica e do detalhamento automotivo para quem quer lavar com segurança, evitar riscos/marcas e elevar o nível do serviço ou cuidado próprio.
3. Sempre que o cliente demonstrar interesse, perguntar preço, como comprar ou pedir o link, informe o valor de {PRODUCT_PRICE} e envie o link de checkout ({KIWIFY_CHECKOUT_URL}), podendo também compartilhar a página ({KIWIFY_PAGE_URL}) se fizer sentido.
4. Não invente informações técnicas que não estejam alinhadas ao guia nem prometa coisas fora do produto.
"""


async def enviar_mensagem_whatsapp(telefone: str, texto: str) -> None:
    """Envia mensagem de texto via gateway (ex.: Evolution API)."""
    if not GATEWAY_BASE_URL:
        return

    url = f"{GATEWAY_BASE_URL}/message/sendText/{GATEWAY_INSTANCE}"
    headers = {"Content-Type": "application/json"}
    if GATEWAY_API_KEY:
        headers["apikey"] = GATEWAY_API_KEY

    payload = {
        "number": telefone,
        "text": texto,
    }

    async with httpx.AsyncClient(timeout=20.0) as http_client:
        await http_client.post(url, json=payload, headers=headers)


def gerar_resposta_ia(telefone: str, mensagem_usuario: str) -> str:
    historico = SESSOES.setdefault(telefone, [])
    historico.append({"role": "user", "content": mensagem_usuario})
    historico[:] = historico[-12:]

    contents = [
        types.Content(
            role=item["role"],
            parts=[types.Part.from_text(text=item["content"])],
        )
        for item in historico
    ]

    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=0.6,
        ),
    )

    resposta_texto = (response.text or "").strip()
    if not resposta_texto:
        resposta_texto = (
            f"Oi! O *{PRODUCT_NAME}* custa *{PRODUCT_PRICE}*.\n"
            f"Você pode garantir o seu direto aqui: {KIWIFY_CHECKOUT_URL}"
        )

    historico.append({"role": "model", "content": resposta_texto})
    return resposta_texto


def extrair_telefone_e_texto(data: Dict[str, Any]) -> tuple[str | None, str | None]:
    # Suporta formatos comuns de payloads de gateway WhatsApp
    inner = data.get("data") if isinstance(data.get("data"), dict) else data
    key_info = inner.get("key") if isinstance(inner.get("key"), dict) else {}

    if data.get("fromMe") is True or key_info.get("fromMe") is True:
        return None, None

    remote_jid = str(key_info.get("remoteJid") or inner.get("remoteJid") or "")
    if "@g.us" in remote_jid:
        return None, None

    raw_phone = (
        inner.get("phone")
        or inner.get("sender")
        or remote_jid.split("@")[0]
        or ""
    )
    telefone = "".join(ch for ch in str(raw_phone) if ch.isdigit())

    msg_obj = inner.get("message") if isinstance(inner.get("message"), dict) else {}
    texto = (
        (inner.get("text") or {}).get("message")
        if isinstance(inner.get("text"), dict)
        else inner.get("text")
    ) or (
        msg_obj.get("conversation")
        or (msg_obj.get("extendedTextMessage") or {}).get("text")
        or inner.get("body")
        or (inner.get("message") if isinstance(inner.get("message"), str) else None)
    )

    if telefone and texto:
        return telefone, str(texto).strip()
    return None, None


@app.get("/")
async def healthcheck():
    return {"status": "online", "produto": PRODUCT_NAME, "preco": PRODUCT_PRICE}


@app.post("/webhook/whatsapp")
async def webhook_whatsapp(request: Request):
    data = await request.json()
    telefone, texto = extrair_telefone_e_texto(data)

    if telefone and texto:
        resposta = gerar_resposta_ia(telefone, texto)
        await enviar_mensagem_whatsapp(telefone, resposta)
        return {"status": "respondido", "para": telefone}

    return {"status": "ignorado"}

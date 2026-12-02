"""Bot no WhatsApp via Evolution API (Baileys).

Fluxo:
  Evolution API  --webhook MESSAGES_UPSERT-->  este arquivo (FastAPI /webhook)
  este arquivo  -- POST /message/sendText -->  Evolution API  -->  WhatsApp

Uma instância Evolution por salão; o webhook traz o nome da instância e
o bot escolhe o salão + chave Gemini correspondentes.

Rodar:
  uvicorn bot_whatsapp:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import partial

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Request, Response

load_dotenv()

import random  # noqa: E402

from barbearia import (  # noqa: E402
    configurar_log,
    contas,
    db,
    humanizar,  # noqa: E402
    tenancy,
)
from barbearia import evolution as evo  # noqa: E402
from barbearia.atendente import Atendente, _eh_dono, telefone_dono  # noqa: E402
from barbearia.evolution import ErroEnvio  # noqa: E402
from barbearia.humanizar import tempo_digitando  # noqa: E402
from barbearia.ia import ErroIA, Gemini  # noqa: E402

configurar_log()
log = logging.getLogger("whatsapp")
db.criar_tabelas()
# fallback legado: se o .env tiver SALAO_ID, ainda define no boot
try:
    tenancy.usar_salao_do_ambiente()
except Exception:  # noqa: BLE001
    tenancy.definir_salao(1)

_vistos: OrderedDict[str, None] = OrderedDict()
_VISTOS_MAX = 2000
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="wa")

_FROME_MARCACAO = re.compile(
    r"\b(marcar|marca|agendar|agenda|hor[aá]rio|reserva|reservar|"
    r"quem\s+(est[aá]|e|é)|quem\s+[eé]\s+|o\s+que\s+tem)\b",
    re.IGNORECASE,
)
_FROME_CURTO = re.compile(
    r"^(sim|pode|fechou|blz|beleza|ok|isso|uhum|não|nao|depois|"
    r"corte|barba|corte\s*\+\s*barba|"
    r"\d{1,2}([:.h]\d{0,2})?\s*(h|hrs?)?)$",
    re.IGNORECASE,
)


def _fromme_marcacao_dono(texto: str, destino: str) -> bool:
    t = (texto or "").strip()
    if not t:
        return False
    if _FROME_MARCACAO.search(t):
        return True
    hist, _, _ = db.carregar_conversa(destino)
    return bool(hist and _FROME_CURTO.match(t))


def _lembrar(mid: str) -> bool:
    if not mid:
        return False
    if mid in _vistos:
        return True
    _vistos[mid] = None
    while len(_vistos) > _VISTOS_MAX:
        _vistos.popitem(last=False)
    return False


def _atendente(salao_id: int, instance: str) -> Atendente:
    key = contas.gemini_api_key(salao_id)
    if not key:
        raise ErroIA(
            f"Salão {salao_id} sem chave Gemini. Cadastre em Salão / Admin.",
        )
    enviar = partial(evo.enviar_texto, instance=instance)
    return Atendente(Gemini(api_key=key), enviar=enviar)


def processar(numero: str, texto: str, salao_id: int, instance: str) -> None:
    token = tenancy.definir_salao(salao_id)
    try:
        log.info("Processando %s (salão %s / %s)…", numero, salao_id, instance)
        time.sleep(0.15)  # agrupa rajada curta sem atrasar a resposta
        bot = _atendente(salao_id, instance)
        digitando = partial(evo.digitando, delay_ms=350, instance=instance)
        try:
            baloes = bot.responder(numero, texto)
        except Exception:  # noqa: BLE001
            log.exception("Falha na resposta para %s — fallback humano", numero)
            baloes = [random.choice(humanizar.SEM_IA)]
        if not baloes:
            log.warning("Sem resposta para %s (pausado, sem-chat, limite ou vazio)", numero)
            return
        for i, balao in enumerate(baloes):
            digitando(numero)
            # Resposta rápida: digitar enxuto, teto baixo
            time.sleep(min(1.1, max(0.12, tempo_digitando(balao) * 0.28)))
            try:
                evo.enviar_texto(numero, balao, instance=instance)
            except ErroEnvio:
                log.exception("Envio falhou para %s — religando e tentando de novo", numero)
                try:
                    if evo.estado_conexao(instance) != "open":
                        evo.conectar(instance)
                        time.sleep(2)
                    evo.enviar_texto(numero, balao, instance=instance)
                except Exception:  # noqa: BLE001
                    log.exception("Reenvio impossível para %s", numero)
                    raise
            log.info("Enviado para %s (%s/%s): %s", numero, i + 1, len(baloes), balao[:60])
    except Exception:  # noqa: BLE001
        log.exception("Falha ao processar mensagem de %s (salão %s)", numero, salao_id)
        try:
            evo.enviar_texto(numero, random.choice(humanizar.SEM_IA), instance=instance)
        except Exception:  # noqa: BLE001
            log.exception("Nem o fallback saiu para %s", numero)
    finally:
        tenancy.limpar_salao(token)


def loop_programadas() -> None:
    """Lembretes + retomada de conversas paradas (a cada ~60s)."""
    while True:
        try:
            for salao in contas.listar_saloes(apenas_ativos=True):
                sid = int(salao["id"])
                key = contas.gemini_api_key(sid)
                if not key:
                    continue
                instance = contas.instance_evolution(sid)
                token = tenancy.definir_salao(sid)
                try:
                    n = _atendente(sid, instance).enviar_programadas()
                    if n:
                        log.info("Programadas salão %s: %s mensagem(ns)", sid, n)
                except Exception:  # noqa: BLE001
                    log.exception("Erro programadas salão %s", sid)
                finally:
                    tenancy.limpar_salao(token)
        except Exception:  # noqa: BLE001
            log.exception("Erro ao enviar mensagens programadas")
        time.sleep(60)


def _evento_nome(payload: dict) -> str:
    ev = payload.get("event") or payload.get("Event") or ""
    return str(ev).replace(".", "_").upper()


def _payload_mensagem(payload: dict) -> dict | None:
    data = payload.get("data") or payload
    if isinstance(data, list):
        data = data[0] if data else None
    if not isinstance(data, dict):
        return None
    if "key" not in data and isinstance(data.get("messages"), list) and data["messages"]:
        data = data["messages"][0]
    return data if isinstance(data, dict) else None


def tratar_mensagem(payload: dict) -> None:
    try:
        ev = _evento_nome(payload)
        if ev and ev not in ("MESSAGES_UPSERT", "MESSAGESUPSERT"):
            return

        instance = evo.instancia_do_payload(payload) or evo.INSTANCE
        salao_id = contas.salao_da_instance(instance)
        if not salao_id:
            log.warning("Webhook de instância desconhecida: %s", instance)
            return

        data = _payload_mensagem(payload)
        if not data:
            return

        key = data.get("key") or {}
        from_me = bool(key.get("fromMe"))

        remote = key.get("remoteJid") or data.get("remoteJid") or ""
        numero = evo.extrair_telefone(str(remote))
        if not numero:
            alt = key.get("remoteJidAlt") or data.get("remoteJidAlt") or ""
            numero = evo.extrair_telefone(str(alt))

        mid = key.get("id") or data.get("id") or ""
        if _lembrar(str(mid)):
            return

        message = data.get("message") or {}
        if isinstance(message, dict) and "message" in message and len(message) <= 3:
            message = message.get("message") or message

        tipo = data.get("messageType") or data.get("type")
        texto = evo.extrair_texto_mensagem(message if isinstance(message, dict) else None, tipo)
        if not texto:
            return

        token = tenancy.definir_salao(salao_id)
        try:
            if from_me:
                destino = telefone_dono() or numero
                if not destino:
                    log.warning("fromMe ignorado: TELEFONE_DONO cadastrado vazio (salão %s)", salao_id)
                    return
                if not texto.startswith("#") and not _fromme_marcacao_dono(texto, destino):
                    return
                log.info("fromMe → dono %s (salão %s): %s", destino, salao_id, texto[:80])
                _pool.submit(processar, destino, texto, salao_id, instance)
                return

            if not numero:
                log.debug("Ignorada (sem telefone): %s", remote)
                return

            log.info("Mensagem de %s (salão %s): %s", numero, salao_id, texto[:80])
            if texto.startswith("#") and not _eh_dono(numero):
                log.warning(
                    "Comando # de %s ignorado (dono cadastrado=%s)",
                    numero, telefone_dono() or "(vazio)",
                )
            _pool.submit(processar, numero, texto, salao_id, instance)
        finally:
            tenancy.limpar_salao(token)
    except Exception:  # noqa: BLE001
        log.exception("Falha no webhook")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log.info("Boot Evolution multi-salão: URL=%s", evo.URL)
    try:
        for salao in contas.listar_saloes(apenas_ativos=True):
            sid = int(salao["id"])
            instance = contas.instance_evolution(sid)
            try:
                evo.garantir_instancia(instance)
                st = evo.estado_conexao(instance)
                log.info("Salão %s instance=%s estado=%s", sid, instance, st)
                if st != "open":
                    evo.conectar(instance)
            except Exception:  # noqa: BLE001
                log.exception("Falha ao preparar instância do salão %s (%s)", sid, instance)
    except Exception:  # noqa: BLE001
        log.exception("Falha geral ao preparar Evolution")
    # Retoma na hora conversas que ficaram no meio (sem esperar o 1º ciclo)
    try:
        for salao in contas.listar_saloes(apenas_ativos=True):
            sid = int(salao["id"])
            if not contas.gemini_api_key(sid):
                continue
            instance = contas.instance_evolution(sid)
            token = tenancy.definir_salao(sid)
            try:
                n = _atendente(sid, instance).enviar_programadas()
                if n:
                    log.info("Boot: %s retomada(s) no salão %s", n, sid)
            except Exception:  # noqa: BLE001
                log.exception("Boot programadas salão %s", sid)
            finally:
                tenancy.limpar_salao(token)
    except Exception:  # noqa: BLE001
        log.exception("Boot: falha ao retomar conversas")
    threading.Thread(target=loop_programadas, daemon=True).start()
    yield
    _pool.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="Agendbarber — Evolution webhook", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.get("/health")
def health():
    saloes = []
    for s in contas.listar_saloes(apenas_ativos=True):
        inst = contas.instance_evolution(int(s["id"]))
        saloes.append({
            "salao_id": s["id"],
            "instance": inst,
            "estado": evo.estado_conexao(inst),
            "tem_gemini": bool(contas.gemini_api_key(int(s["id"]))),
        })
    return {"ok": True, "saloes": saloes}


@app.post("/webhook")
async def webhook(request: Request, tarefas: BackgroundTasks):
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        return Response(status_code=400)
    tarefas.add_task(tratar_mensagem, payload)
    return {"received": True}


def main():
    import uvicorn

    uvicorn.run("bot_whatsapp:app", host="0.0.0.0", port=8000, log_level="info")


if __name__ == "__main__":
    main()

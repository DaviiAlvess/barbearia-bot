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
import os
import re
import secrets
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
    operacao,  # noqa: E402
    tenancy,
)
from barbearia import evolution as evo  # noqa: E402
from barbearia.atendente import Atendente, _eh_dono, telefone_dono  # noqa: E402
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
_pool = ThreadPoolExecutor(max_workers=32, thread_name_prefix="wa")
# Cliente costuma mandar em rajada ("oi" / "quero marcar" / "sábado 15h").
# Junta o que chegar nesse intervalo e responde UMA vez, com tudo em mente.
AGRUPAR_SEG = float(os.getenv("AGRUPAR_MENSAGENS_SEG", "2.5"))
_rajadas: dict[tuple[int, str], list[str]] = {}
_trava_rajadas = threading.Lock()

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


def _mesmo_numero(a: str, b: str) -> bool:
    try:
        return db.normalizar_telefone_br(a) == db.normalizar_telefone_br(b)
    except ValueError:
        return db.normalizar_telefone(a) == db.normalizar_telefone(b)


def _fromme_marcacao_dono(texto: str, destino: str, numero: str = "") -> bool:
    """Só comandos explícitos de marcação (# ou frases tipo 'marca fulano…').

    Respostas curtas (sim/14h/corte) no chat do *cliente* não vão para o
    thread do dono — só pausam a IA nesse número.
    """
    t = (texto or "").strip()
    if not t:
        return False
    if t.startswith("#"):
        return True
    # Frase solta num chat de CLIENTE ("seu horário tá confirmado") é conversa
    # normal do dono — só vira comando se for no chat do próprio dono.
    if not (numero and destino and _mesmo_numero(numero, destino)):
        return False
    return bool(_FROME_MARCACAO.search(t))


def _lembrar(mid: str, instance: str = "") -> bool:
    if not mid:
        return False
    chave = f"{(instance or '').strip().lower()}:{mid}" if instance else mid
    if chave in _vistos:
        return True
    _vistos[chave] = None
    while len(_vistos) > _VISTOS_MAX:
        _vistos.popitem(last=False)
    return False


def _webhook_autorizado(request: Request) -> bool:
    """Exige apikey/token. Sem segredo configurado → recusa (fail-closed)."""
    esperado = (evo.WEBHOOK_SECRET or "").strip()
    if not esperado:
        log.error(
            "Webhook recusado: defina EVOLUTION_WEBHOOK_SECRET ou EVOLUTION_API_KEY"
        )
        return False
    q = (request.query_params.get("apikey") or request.query_params.get("token") or "").strip()
    h = (
        request.headers.get("apikey")
        or request.headers.get("x-api-key")
        or request.headers.get("x-webhook-token")
        or ""
    ).strip()
    got = q or h
    return bool(got) and secrets.compare_digest(got, esperado)


def _enviar_salao(salao_id: int, instance: str):
    def enviar(numero: str, texto: str) -> bool:
        return operacao.enviar_ou_enfileirar(
            numero, texto, instance=instance, salao_id=salao_id,
        )

    return enviar


class _SemIA:
    """Salão sem chave Gemini: o Atendente cai no modo reserva, que ainda
    consulta a agenda real e marca horário (em vez de responder 'repete?')."""

    def __init__(self, salao_id: int):
        self.salao_id = salao_id

    def gerar(self, *_a, **_k):
        raise ErroIA(f"Salão {self.salao_id} sem chave Gemini.")


def _atendente(salao_id: int, instance: str) -> Atendente:
    key = contas.gemini_api_key(salao_id)
    if not key:
        log.warning("Salão %s sem chave Gemini — atendendo no modo reserva", salao_id)
        return Atendente(_SemIA(salao_id), enviar=_enviar_salao(salao_id, instance))
    return Atendente(Gemini(api_key=key), enviar=_enviar_salao(salao_id, instance))


def _atendente_programadas(salao_id: int, instance: str) -> Atendente:
    """Lembretes/retenção/clube não precisam de Gemini — só de WhatsApp."""
    return _atendente(salao_id, instance)


ATRASO_AVISAR_MIN = 10        # a partir daqui o bot pede desculpa pela demora
ATRASO_DESCARTAR_HORAS = 24   # mais velha que isso: não responde sozinho, vai para "Conversas paradas"


def _ts_mensagem(data: dict) -> float | None:
    """Hora em que o cliente mandou (a Evolution entrega o que chegou durante uma queda)."""
    bruto = data.get("messageTimestamp")
    if isinstance(bruto, dict):
        bruto = bruto.get("low") or bruto.get("_serialized")
    try:
        v = float(bruto)
    except (TypeError, ValueError):
        return None
    if v > 1e12:  # milissegundos
        v /= 1000.0
    return v if v > 1e9 else None


def agrupar_e_processar(numero: str, texto: str, salao_id: int, instance: str,
                        rid: int | None = None, ts: float | None = None) -> None:
    """Primeira mensagem da rajada espera AGRUPAR_SEG; as seguintes só entram no balde."""
    chave = (int(salao_id), numero)
    with _trava_rajadas:
        if chave in _rajadas:
            _rajadas[chave].append((texto, rid, ts))
            return
        _rajadas[chave] = [(texto, rid, ts)]
    if AGRUPAR_SEG > 0:
        time.sleep(AGRUPAR_SEG)
    with _trava_rajadas:
        itens = _rajadas.pop(chave, [(texto, rid, ts)])
    ids = [i[1] for i in itens if i[1]]
    antigas = [i[2] for i in itens if i[2]]
    processar(numero, "\n".join(i[0] for i in itens if i[0]), salao_id, instance,
              ids=ids, ts_primeira=min(antigas) if antigas else None)


def processar(numero: str, texto: str, salao_id: int, instance: str,
              ids: list[int] | None = None, ts_primeira: float | None = None) -> None:
    token = tenancy.definir_salao(salao_id)
    try:
        atraso_min = 0
        if ts_primeira:
            atraso = time.time() - ts_primeira
            if atraso > ATRASO_DESCARTAR_HORAS * 3600:
                # Passou de um dia: responder agora seria estranho. Fica em "Conversas paradas" para o dono chamar.
                db.marcar_recebidas(ids or [], "antiga")
                log.info("Mensagem de %s com %.0f h — não respondo sozinho", numero, atraso / 3600)
                return
            atraso_min = int(atraso // 60) if atraso >= ATRASO_AVISAR_MIN * 60 else 0
        log.info("Processando %s (salão %s / %s)…", numero, salao_id, instance)
        # Vincula a conversa ao aparelho do QR atual — se trocar o chip,
        # follow-up/fila do número antigo não saem pelo novo.
        try:
            wa = db.normalizar_telefone(evo.numero_conectado(instance) or "")
            if wa:
                db.marcar_wa_conversa(numero, wa)
                db.salvar_wa_conectado(wa)
        except Exception:  # noqa: BLE001
            log.debug("Não gravou wa_numero da conversa %s", numero, exc_info=True)
        bot = _atendente(salao_id, instance)
        digitando = partial(evo.digitando, delay_ms=350, instance=instance)
        try:
            baloes = bot.responder(numero, texto, atraso_min=atraso_min)
        except Exception:  # noqa: BLE001
            log.exception("Falha na resposta para %s — fallback humano", numero)
            baloes = [random.choice(humanizar.SEM_IA)]
        # Decidido o que responder: a caixa de entrada pode dar a mensagem como atendida
        # (se o envio falhar, a fila de reenvio guarda; se o bot cair antes disso, ela volta no boot).
        db.marcar_recebidas(ids or [], "respondida")
        if not baloes:
            log.warning("Sem resposta para %s (pausado, sem-chat, limite ou vazio)", numero)
            return
        for i, balao in enumerate(baloes):
            digitando(numero)
            # Resposta rápida: digitar enxuto, teto baixo
            time.sleep(min(1.1, max(0.12, tempo_digitando(balao) * 0.28)))
            ok = operacao.enviar_ou_enfileirar(
                numero, balao, instance=instance, salao_id=salao_id,
            )
            if ok:
                log.info("Enviado para %s (%s/%s): %s", numero, i + 1, len(baloes), balao[:60])
            else:
                log.warning(
                    "Não saiu agora para %s (%s/%s) — na fila de reenvio: %s",
                    numero, i + 1, len(baloes), balao[:60],
                )
    except Exception:  # noqa: BLE001
        log.exception("Falha ao processar mensagem de %s (salão %s)", numero, salao_id)
        try:
            operacao.enviar_ou_enfileirar(
                numero, random.choice(humanizar.SEM_IA),
                instance=instance, salao_id=salao_id,
            )
        except Exception:  # noqa: BLE001
            log.exception("Nem o fallback saiu para %s", numero)
    finally:
        tenancy.limpar_salao(token)


def loop_operacao() -> None:
    """Watchdog: religa WhatsApp e drena fila de envio (~20s)."""
    while True:
        try:
            for salao in contas.listar_saloes(apenas_ativos=True):
                try:
                    info = operacao.ciclo_salao(salao)
                    if info.get("enviados") or (info.get("estado") != "open" and info.get("pendentes")):
                        log.info(
                            "Operação salão %s: estado=%s enviados=%s pendentes=%s",
                            info.get("salao_id"), info.get("estado"),
                            info.get("enviados"), info.get("pendentes"),
                        )
                except Exception:  # noqa: BLE001
                    log.exception("Erro operação salão %s", salao.get("id"))
        except Exception:  # noqa: BLE001
            log.exception("Erro no loop de operação")
        time.sleep(20)


def loop_programadas() -> None:
    """Lembretes + retomada de conversas paradas (a cada ~60s)."""
    while True:
        try:
            for salao in contas.listar_saloes(apenas_ativos=True):
                sid = int(salao["id"])
                instance = contas.instance_evolution(sid)
                token = tenancy.definir_salao(sid)
                try:
                    n = _atendente_programadas(sid, instance).enviar_programadas()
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


def _instance_do_webhook(payload: dict) -> str | None:
    """Resolve a instância do payload. Sem nome claro, não inventa salão.

    Em instalação de um salão só, ainda aceita o fallback EVOLUTION_INSTANCE
    (legado). Com 2+ salões ativos, evento sem instância é descartado — senão
    tudo caía no salão 1 (barbearia) e misturava tenants.
    """
    instance = evo.instancia_do_payload(payload)
    if instance:
        return instance
    ativos = contas.listar_saloes(apenas_ativos=True)
    if len(ativos) == 1:
        return (evo.INSTANCE or "").strip() or None
    return None


def tratar_mensagem(payload: dict) -> None:
    try:
        ev = _evento_nome(payload)
        instance = _instance_do_webhook(payload)
        if not instance:
            log.warning("Webhook sem instância reconhecível — ignorado (ev=%s)", ev or "?")
            return
        salao_id = contas.salao_da_instance(instance)

        # Sessão oscilou. Dono falando no celular gera muitos flaps: NÃO chamar
        # connect/reiniciar_qr nem webhook/set em loop — isso derruba a sessão e
        # o bot para de responder clientes enquanto o dono conversa com outra pessoa.
        # Quem religa em queda é o watchdog (espera crescente). Aqui só registra,
        # garante webhook com throttle e, no open, drena a fila.
        if ev in ("CONNECTION_UPDATE", "CONNECTIONUPDATE", "CONNECTION_UPDATE"):
            if not salao_id:
                return
            dados = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            estado_wh = str(
                dados.get("state") or dados.get("status") or payload.get("state") or "",
            ).lower()
            motivo_wh = str(dados.get("statusReason") or "")
            log.warning(
                "CONNECTION_UPDATE salão %s instance=%s state=%s reason=%s",
                salao_id, instance, estado_wh or "?", motivo_wh or "-",
            )
            if estado_wh:
                texto_motivo = {
                    "401": "WhatsApp desvinculou o aparelho (precisa de QR novo)",
                    "440": "WhatsApp aberto em outro lugar (conflito)",
                    "428": "conexão fechada pelo WhatsApp",
                    "515": "reinício pedido pelo WhatsApp",
                }.get(motivo_wh, motivo_wh)
                try:
                    db.registrar_wa_evento(int(salao_id), estado_wh, texto_motivo, "webhook")
                except Exception:  # noqa: BLE001
                    log.exception("registrar_wa_evento salão %s", salao_id)
            # Regrava webhook só se sumiu (com throttle). Storm de /set causa 500 na Evolution.
            try:
                evo.garantir_webhook(instance)
            except Exception:  # noqa: BLE001
                log.exception("garantir_webhook após CONNECTION_UPDATE %s", instance)
            if estado_wh and estado_wh != "open":
                # Watchdog religa com espera. Connect imediato no flap piora a queda.
                return
            st = estado_wh
            if not st:
                try:
                    st = evo.estado_conexao(instance)
                except Exception:  # noqa: BLE001
                    st = "unknown"
            if st != "open":
                log.info(
                    "CONNECTION_UPDATE salão %s ainda %s — sem connect forçado (protege sessão)",
                    salao_id, st or "?",
                )
                return
            token = tenancy.definir_salao(int(salao_id))
            try:
                from barbearia import autonomia
                autonomia.garantir_disparos_seguros()
            except Exception:  # noqa: BLE001
                log.exception("garantir_disparos_seguros no CONNECTION_UPDATE salão %s", salao_id)
            finally:
                tenancy.limpar_salao(token)
            evo.limpar_connecting(instance)
            try:
                sync = operacao.sincronizar_wa_conectado(instance, salao_id=int(salao_id))
                if sync.get("trocou"):
                    log.warning(
                        "QR/salão %s mudou de número (%s descartada(s))",
                        salao_id, sync.get("descartados"),
                    )
            except Exception:  # noqa: BLE001
                log.exception("sincronizar_wa_conectado salão %s", salao_id)
            try:
                n = operacao.drenar_fila(int(salao_id), instance)
                log.info(
                    "Pós-conexão salão %s: estado=open enviados=%s pendentes=%s",
                    salao_id, n, db.contar_fila_envio(int(salao_id)),
                )
            except Exception:  # noqa: BLE001
                log.exception("Falha ao drenar fila pós-open salão %s", salao_id)
            return

        if ev and ev not in ("MESSAGES_UPSERT", "MESSAGESUPSERT"):
            return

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
        if _lembrar(str(mid), instance):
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
                # Eco do sendText da API — não pausa nem trata como dono
                if numero and evo.eh_eco_envio(numero, texto):
                    log.debug("fromMe eco ignorado (%s): %s", numero, texto[:60])
                    return
                # Conversa particular (Sem chat): dono falando com amiga/família.
                # Não pausa ninguém e não entra no pipeline — não pode afetar clientes.
                if numero and db.eh_sem_bot(numero):
                    log.debug("fromMe particular ignorado (%s)", numero)
                    return
                # Dono respondeu no chat do cliente → pausa a IA SÓ nesse número
                if numero and not _eh_dono(numero):
                    try:
                        from barbearia import autonomia
                        mins = int(autonomia.ia().get("pausa_ao_responder_min") or 0)
                    except Exception:  # noqa: BLE001
                        mins = 0
                    if mins > 0:
                        db.pausar_bot(numero, time.time() + mins * 60)
                        log.info(
                            "fromMe: pausa IA %s min em %s (salão %s)",
                            mins, numero, salao_id,
                        )
                destino = telefone_dono() or numero
                if not destino:
                    log.warning("fromMe ignorado: TELEFONE_DONO cadastrado vazio (salão %s)", salao_id)
                    return
                if not texto.startswith("#") and not _fromme_marcacao_dono(texto, destino, numero):
                    return
                log.info("fromMe → dono %s (salão %s): %s", destino, salao_id, texto[:80])
                _pool.submit(processar, destino, texto, salao_id, instance)
                return

            if not numero:
                # LID sem remoteJidAlt / telefone — precisa aparecer no log
                log.warning(
                    "Mensagem ignorada sem telefone (salão %s instance=%s remote=%s alt=%s)",
                    salao_id, instance, remote,
                    key.get("remoteJidAlt") or data.get("remoteJidAlt") or "",
                )
                return

            log.info("Mensagem de %s (salão %s): %s", numero, salao_id, texto[:80])
            db.lembrar_nome_whats(numero, data.get("pushName"))
            if texto.startswith("#") and not _eh_dono(numero):
                log.warning(
                    "Comando # de %s ignorado (dono cadastrado=%s)",
                    numero, telefone_dono() or "(vazio)",
                )
            if texto.startswith("#"):
                _pool.submit(processar, numero, texto, salao_id, instance)
            else:
                ts_msg = _ts_mensagem(data)
                rid = db.registrar_recebida(numero, texto, str(mid or ""), ts_msg)
                if rid == 0:
                    return  # a Evolution reentregou algo que já recebemos
                _pool.submit(agrupar_e_processar, numero, texto, salao_id, instance, rid, ts_msg)
        finally:
            tenancy.limpar_salao(token)
    except Exception:  # noqa: BLE001
        log.exception("Falha no webhook")


def _reprocessar_pendentes(salao_id: int, instance: str) -> int:
    """No boot: responde o que o cliente mandou e ficou sem resposta (reinício, deploy, queda)."""
    db.expirar_recebidas_antigas(ATRASO_DESCARTAR_HORAS * 3600)
    por_cliente: dict[str, list[dict]] = {}
    for m in db.recebidas_pendentes(ATRASO_DESCARTAR_HORAS * 3600):
        por_cliente.setdefault(m["telefone"], []).append(m)
    for telefone, msgs in por_cliente.items():
        texto = "\n".join(m["texto"] for m in msgs)
        ids = [int(m["id"]) for m in msgs]
        ts = min(float(m["ts_msg"]) for m in msgs)
        log.info("Boot: reprocessando %s mensagem(ns) sem resposta de %s (salão %s)", len(msgs), telefone, salao_id)
        _pool.submit(processar, telefone, texto, salao_id, instance, ids, ts)
    return len(por_cliente)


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
                # connecting = QR já ativo; sessão pareada em close volta sozinha (a Evolution
                # reabre as sessões no boot). connect só para instância que nunca pareou.
                if st not in ("open", "connecting") and not evo.numero_conectado(instance):
                    evo.conectar(instance)
            except Exception:  # noqa: BLE001
                log.exception("Falha ao preparar instância do salão %s (%s)", sid, instance)
    except Exception:  # noqa: BLE001
        log.exception("Falha geral ao preparar Evolution")
    # Religar + drenar fila + retomar conversas no boot
    try:
        from barbearia import autonomia
        for salao in contas.listar_saloes(apenas_ativos=True):
            sid = int(salao["id"])
            token = tenancy.definir_salao(sid)
            try:
                if autonomia.garantir_disparos_seguros():
                    log.info(
                        "Salão %s: disparos frios desligados (lembrete/pós/follow-up/espera)",
                        sid,
                    )
            except Exception:  # noqa: BLE001
                log.exception("garantir_disparos_seguros salão %s", sid)
            finally:
                tenancy.limpar_salao(token)
            try:
                info = operacao.ciclo_salao(salao)
                log.info("Boot operação salão %s: %s", salao.get("id"), info)
            except Exception:  # noqa: BLE001
                log.exception("Boot operação salão %s", salao.get("id"))
            instance = contas.instance_evolution(sid)
            token = tenancy.definir_salao(sid)
            try:
                _reprocessar_pendentes(sid, instance)
                n = _atendente_programadas(sid, instance).enviar_programadas()
                if n:
                    log.info("Boot: %s retomada(s) no salão %s", n, sid)
            except Exception:  # noqa: BLE001
                log.exception("Boot programadas salão %s", sid)
            finally:
                tenancy.limpar_salao(token)
    except Exception:  # noqa: BLE001
        log.exception("Boot: falha ao retomar conversas/fila")
    threading.Thread(target=loop_operacao, daemon=True, name="wa-operacao").start()
    threading.Thread(target=loop_programadas, daemon=True, name="wa-programadas").start()
    yield
    _pool.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="Agendbarber — Evolution webhook", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.get("/health")
def health():
    """Resposta mínima — sem listar salões/instances (evita enumeração)."""
    n = 0
    problemas = 0
    for s in contas.listar_saloes(apenas_ativos=True):
        n += 1
        sid = int(s["id"])
        inst = contas.instance_evolution(sid)
        estado = evo.estado_conexao(inst)
        pend = db.contar_fila_envio(sid)
        if estado != "open" or pend > 20:
            problemas += 1
    return {
        "ok": problemas == 0,
        "saloes_ativos": n,
        "com_alerta": problemas,
        "webhook_protegido": bool((evo.WEBHOOK_SECRET or "").strip()),
    }


@app.post("/webhook")
async def webhook(request: Request, tarefas: BackgroundTasks):
    if not _webhook_autorizado(request):
        return Response(status_code=401)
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

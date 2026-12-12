"""Operação: mantém WhatsApp no ar e drena a fila de envio (outbox).

Evita o padrão “IA respondeu / histórico gravou / cliente não recebeu”
quando a Evolution oscila (Connection Closed / connecting).
"""
from __future__ import annotations

import contextlib
import logging
import threading
import time
from typing import Any

from barbearia import db
from barbearia import evolution as evo
from barbearia.evolution import ErroEnvio

log = logging.getLogger("operacao")


def _estado_instavel(st: str) -> bool:
    """Sessão ainda não serve para sendText (fila deve esperar)."""
    return (st or "").lower() in {
        "connecting", "close", "closed", "refused", "pairing",
    }


def _erro_conexao(exc: BaseException) -> bool:
    baixo = str(exc).lower()
    return any(
        x in baixo
        for x in ("connection", "1006", "not connected", "connecting", "closed")
    ) or "close" in baixo


# Espera entre tentativas de religar uma sessão que caiu (segundos). Religar demais derruba a
# sessão: o WhatsApp vê dois sockets com as mesmas chaves e desconecta um (conflito 440).
_ESPERA_RELIGAR = (45, 120, 300, 900, 1800)
_religar: dict[str, dict[str, float]] = {}
_ultimo_estado: dict[str, str] = {}
_trava_religar = threading.Lock()


def _salao_da_instance(instance: str) -> int | None:
    try:
        from barbearia import contas
        sid = contas.salao_da_instance(instance)
        return int(sid) if sid else None
    except Exception:  # noqa: BLE001
        return None


def _registrar_transicao(instance: str, st: str) -> None:
    """Guarda no histórico só quando o estado muda (para a tela mostrar quando e por que caiu)."""
    st = (st or "").lower()
    if not st or _ultimo_estado.get(instance) == st:
        return
    anterior = _ultimo_estado.get(instance)
    _ultimo_estado[instance] = st
    if anterior is None and st == "open":
        return  # boot normal, nada a contar
    sid = _salao_da_instance(instance)
    if sid:
        db.registrar_wa_evento(sid, st, "watchdog")


def _pareado(instance: str) -> bool:
    """A sessão já foi pareada alguma vez (tem número)? Então só precisa religar, não de QR novo."""
    try:
        return bool(evo.numero_conectado(instance) or db.wa_conectado_salvo())
    except Exception:  # noqa: BLE001
        return False


def _pode_religar(instance: str) -> bool:
    with _trava_religar:
        info = _religar.setdefault(instance, {"tent": 0.0, "prox": 0.0})
        return time.time() >= info["prox"]


def _religar_sessao(instance: str, st: str) -> None:
    """UM restart do socket (sem logout, sem apagar nada), com espera crescente entre tentativas."""
    with _trava_religar:
        info = _religar.setdefault(instance, {"tent": 0.0, "prox": 0.0})
        agora = time.time()
        if agora < info["prox"]:
            return
        info["tent"] += 1
        n = int(info["tent"])
        info["prox"] = agora + _ESPERA_RELIGAR[min(n - 1, len(_ESPERA_RELIGAR) - 1)]
    log.warning("WhatsApp %s em %s — reiniciando só a conexão (tentativa %s, sem logout)", instance, st, n)
    sid = _salao_da_instance(instance)
    if sid:
        db.registrar_wa_evento(sid, "religando", f"tentativa {n}", st)
        if n == 3:
            db.registrar_wa_evento(sid, "alerta", "não voltou sozinho", "olhe a tela WhatsApp")
    try:
        evo.reiniciar_conexao(instance)
        time.sleep(1.5)
    except Exception:  # noqa: BLE001
        log.exception("reiniciar_conexao %s", instance)


def garantir_conexao(instance: str) -> str:
    """Devolve o estado atual e, se a sessão caiu, tenta religar COM CUIDADO.

    Regras (aprendidas com as quedas): nunca faz logout nem apaga a instância sozinho — isso
    desvincula o aparelho e exige QR novo. Sessão já pareada que oscila volta sozinha: no máximo
    um restart do socket, com espera crescente (45 s, 2 min, 5 min, 15 min, 30 min). QR novo
    só quando o dono pede ou quando o WhatsApp avisa que desconectou de verdade (401).
    """
    st = evo.estado_conexao(instance)
    _registrar_transicao(instance, st)
    baixo = (st or "").lower()
    if baixo == "open":
        evo.limpar_connecting(instance)
        _religar.pop(instance, None)
        # Sessão open sem webhook = bot surdo (mensagens não chegam). Recadastra sozinho.
        with contextlib.suppress(Exception):
            evo.garantir_webhook(instance)
        return st
    if baixo == "unknown":  # Evolution fora do ar: religar a sessão não adianta
        log.warning("Evolution não respondeu para %s", instance)
        return st
    if baixo == "connecting":
        evo.marcar_connecting(instance)
        if _pareado(instance):
            # já pareada = está reconectando sozinha; só intervém se demorar demais
            if evo.connecting_travado(instance, limite_seg=180):
                _religar_sessao(instance, st)
            else:
                log.info("WhatsApp %s reconectando — aguarda", instance)
            return st
        b64, _idade = evo.obter_qr_base64(instance)  # nunca pareada: mantém o QR atualizado
        log.info("WhatsApp %s aguardando pareamento%s", instance, " (QR pronto)" if b64 else "")
        return st
    if baixo == "missing":
        try:
            evo.garantir_instancia(instance)
        except Exception:  # noqa: BLE001
            log.exception("garantir_instancia %s", instance)
            return evo.estado_conexao(instance)
        st = evo.estado_conexao(instance)
        if (st or "").lower() == "connecting":
            evo.marcar_connecting(instance)
            with contextlib.suppress(Exception):
                evo.obter_qr_base64(instance, forcar=True)
        return st
    # close / closed / refused…
    if _pareado(instance):
        _religar_sessao(instance, st)
    elif _pode_religar(instance):
        with _trava_religar:
            _religar[instance] = {"tent": _religar.get(instance, {}).get("tent", 0.0) + 1,
                                  "prox": time.time() + 60}
        try:
            evo.obter_qr_base64(instance, forcar=True)  # nunca pareada: precisa de um QR para o dono escanear
        except Exception:  # noqa: BLE001
            log.exception("connect %s", instance)
    return evo.estado_conexao(instance)


def _wa_atual(instance: str) -> str:
    try:
        return db.normalizar_telefone(evo.numero_conectado(instance) or "")
    except Exception:  # noqa: BLE001
        return ""


def sincronizar_wa_conectado(instance: str, salao_id: int | None = None) -> dict[str, Any]:
    """Se o QR mudou de número, descarta fila do aparelho antigo e grava o atual."""
    from barbearia import tenancy
    sid = int(salao_id if salao_id is not None else tenancy.salao_id())
    tok = tenancy.definir_salao(sid)
    try:
        atual = _wa_atual(instance)
        if not atual:
            return {"wa": "", "trocou": False, "descartados": 0}
        anterior = db.wa_conectado_salvo()
        descartados = 0
        trocou = bool(anterior and anterior != atual)
        if trocou:
            descartados = db.descartar_fila_envio_outro_wa(atual, salao_id=sid)
            log.warning(
                "WhatsApp salão %s trocou de %s → %s; descartadas %s msg(s) do aparelho antigo",
                sid, anterior, atual, descartados,
            )
        db.salvar_wa_conectado(atual)
        # limpa residual com wa_numero diferente (mesmo sem histórico salvo)
        descartados += db.descartar_fila_envio_outro_wa(atual, salao_id=sid)
        return {"wa": atual, "trocou": trocou, "descartados": descartados}
    finally:
        tenancy.limpar_salao(tok)


def enviar_ou_enfileirar(
    telefone: str,
    texto: str,
    *,
    instance: str,
    salao_id: int,
) -> bool:
    """Tenta enviar agora; se falhar, coloca na fila e retorna False."""
    if db.telefone_ficticio(telefone):
        log.info("Cliente sem WhatsApp (%s): mensagem não enviada", telefone)
        return True
    # Em flap (connecting/close): enfileira na hora — evita 3 retries + connect()
    # que piora a oscilação e atrasa a outbox.
    wa = _wa_atual(instance) or db.wa_conectado_salvo()
    try:
        st = evo.estado_conexao(instance)
    except Exception:  # noqa: BLE001
        st = "unknown"
    if _estado_instavel(st):
        db.enfileirar_envio(
            telefone, texto, instance=instance, wa_numero=wa,
            erro=f"estado={st}", salao_id=salao_id, delay_seg=4.0,
        )
        log.warning(
            "Mensagem para %s enfileirada (salao %s): WhatsApp %s",
            telefone, salao_id, st,
        )
        return False
    try:
        evo.enviar_texto(telefone, texto, instance=instance)
        return True
    except ErroEnvio as exc:
        db.enfileirar_envio(
            telefone, texto, instance=instance, wa_numero=wa,
            erro=str(exc), salao_id=salao_id,
        )
        log.warning("Mensagem para %s enfileirada (salao %s): %s", telefone, salao_id, str(exc)[:120])
        return False


def drenar_fila(salao_id: int, instance: str) -> int:
    """Reenvia pendências do salão. Retorna quantas saíram."""
    st = garantir_conexao(instance)
    if st != "open":
        log.warning("Fila salão %s: WhatsApp ainda %s — adia", salao_id, st)
        return 0
    sincronizar_wa_conectado(instance, salao_id=salao_id)
    wa_agora = _wa_atual(instance) or db.wa_conectado_salvo()
    enviados = 0
    for item in db.pendentes_envio(salao_id=salao_id):
        inst = (item.get("instance") or instance or "").strip() or instance
        wa_item = db.normalizar_telefone(item.get("wa_numero") or "")
        # Mensagem da fila de outro QR: não manda pelo aparelho novo
        if wa_item and wa_agora and wa_item != wa_agora:
            db.descartar_envio(int(item["id"]), "descartado_wa_trocado")
            log.info(
                "Fila id=%s ignorada: era do WA %s, agora %s",
                item.get("id"), wa_item, wa_agora,
            )
            continue
        try:
            evo.enviar_texto(item["telefone"], item["texto"], instance=inst)
            db.marcar_envio_ok(int(item["id"]))
            # contexto para a próxima fala do cliente
            try:
                from barbearia import tenancy
                tok = tenancy.definir_salao(salao_id)
                try:
                    db.guardar_aviso(item["telefone"], item["texto"])
                finally:
                    tenancy.limpar_salao(tok)
            except Exception:  # noqa: BLE001
                log.debug("aviso pós-fila falhou", exc_info=True)
            enviados += 1
            time.sleep(0.35)
        except ErroEnvio as exc:
            # Oscilação: adia sem queimar tentativa (senão a outbox morre em 12 flaps).
            if _erro_conexao(exc):
                db.adiar_envio(int(item["id"]), str(exc), delay_seg=8.0)
                break  # o próximo ciclo do watchdog cuida da conexão (um dono só)
            db.marcar_envio_falha(int(item["id"]), str(exc))
        except Exception as exc:  # noqa: BLE001
            db.marcar_envio_falha(int(item["id"]), str(exc))
            log.exception("Falha inesperada na fila id=%s", item.get("id"))
    return enviados


def ciclo_salao(salao: dict[str, Any]) -> dict[str, int | str]:
    """Um tic operacional por salão: conexão + fila."""
    sid = int(salao["id"])
    from barbearia import contas
    instance = contas.instance_evolution(sid)
    st = garantir_conexao(instance)
    n = drenar_fila(sid, instance) if st == "open" else 0
    pend = db.contar_fila_envio(sid)
    return {"salao_id": sid, "estado": st, "enviados": n, "pendentes": pend}

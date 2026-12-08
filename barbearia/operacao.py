"""Operação: mantém WhatsApp no ar e drena a fila de envio (outbox).

Evita o padrão “IA respondeu / histórico gravou / cliente não recebeu”
quando a Evolution oscila (Connection Closed / connecting).
"""
from __future__ import annotations

import contextlib
import logging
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


def garantir_conexao(instance: str) -> str:
    """Garante estado open quando possível. Retorna o estado atual.

    Em ``connecting`` recente: mantém o QR (não invalida). Se ficou preso
    (>~8 min) sem abrir, reinicia a sessão — senão o bot para de mandar msg.
    """
    st = evo.estado_conexao(instance)
    if st == "open":
        evo.limpar_connecting(instance)
        return st
    if (st or "").lower() == "connecting":
        evo.marcar_connecting(instance)
        b64, _idade = evo.obter_qr_base64(instance)
        if not b64:
            # Sem QR no volume compartilhado: um connect para o painel enxergar
            try:
                b64, _ = evo.obter_qr_base64(instance, forcar=True)
            except Exception:  # noqa: BLE001
                log.exception("connect QR %s", instance)
        if evo.connecting_travado(instance):
            log.warning("WhatsApp %s preso em connecting — reiniciando sessão/QR", instance)
            try:
                evo.reiniciar_qr(instance)
                time.sleep(1.5)
            except Exception:  # noqa: BLE001
                log.exception("reiniciar_qr %s", instance)
            return evo.estado_conexao(instance)
        log.info(
            "WhatsApp %s connecting%s — aguarda pareamento",
            instance, " com QR" if b64 else "",
        )
        return st
    if st == "missing":
        try:
            evo.garantir_instancia(instance)
        except Exception:  # noqa: BLE001
            log.exception("garantir_instancia %s", instance)
            return evo.estado_conexao(instance)
        st = evo.estado_conexao(instance)
        if st == "open" or (st or "").lower() == "connecting":
            if (st or "").lower() == "connecting":
                evo.marcar_connecting(instance)
                with contextlib.suppress(Exception):
                    evo.obter_qr_base64(instance, forcar=True)
            return st
    log.warning("WhatsApp %s em %s — tentando connect", instance, st)
    try:
        evo.obter_qr_base64(instance, forcar=True)
        time.sleep(1.5)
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
                garantir_conexao(inst)
                break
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

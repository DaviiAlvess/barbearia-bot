"""Google Agenda via OAuth (conta do dono), cota gratuita.

Fonte da verdade = agenda do app (SQLite). O Google só espelha.

Escopos mínimos (não pedimos calendar completo):
- calendar.events → criar/editar/apagar eventos na agenda primary
- openid + email → mostrar qual conta conectou

Cota free do Calendar API (projeto Google Cloud) costuma ser ~1M queries/dia
e milhares/minuto — uma barbearia usa dezenas. Ainda assim:
- reutiliza access_token até expirar
- não reenvia PUT se o evento não mudou (fingerprint)
- sincronização em lote com pausa + backoff em 429/403 rate limit
- falha no Google NÃO desfaz o horário no app
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import requests

import config
from barbearia import db, tenancy

log = logging.getLogger("google_calendar")

# Escopos mínimos — suficientes e gratuitos no OAuth do Cloud Console.
SCOPES = (
    "https://www.googleapis.com/auth/calendar.events "
    "openid "
    "email"
)
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/calendar/v3"
USERINFO = "https://www.googleapis.com/oauth2/v2/userinfo"

# Pacing da sync em lote (fica longe do rate limit).
_PAUSA_ENTRE_EVENTOS = 0.12
_MAX_BACKOFF = 8.0


def configurado() -> bool:
    return bool((os.getenv("GOOGLE_CLIENT_ID") or "").strip()
                and (os.getenv("GOOGLE_CLIENT_SECRET") or "").strip())


def redirect_uri() -> str:
    return (os.getenv("GOOGLE_REDIRECT_URI")
            or "https://barbergestao.universalizeautomacao.com.br/integracoes/google/callback").strip()


def _client() -> tuple[str, str]:
    return (os.getenv("GOOGLE_CLIENT_ID") or "").strip(), (os.getenv("GOOGLE_CLIENT_SECRET") or "").strip()


def status_conexao() -> dict[str, Any]:
    email = db.obter_config("google_email")
    ultimo = db.obter_config("google_ultimo_sync")
    return {
        "configurado": configurado(),
        "conectado": bool(db.obter_config("google_refresh_token")),
        "email": email or "",
        "escopos": SCOPES.strip(),
        "ultimo_sync": ultimo or "",
        "cota": (
            "Plano gratuito do Google Cloud: Calendar API ~1M consultas/dia. "
            "O app só espelha eventos e evita chamadas repetidas."
        ),
    }


def url_autorizacao(state: str) -> str:
    client_id, _ = _client()
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": SCOPES,
        "access_type": "offline",
        "prompt": "consent",  # garante refresh_token na 1ª vez
        "state": state,
    }
    return f"{AUTH_URL}?{urlencode(params)}"


def trocar_code_por_tokens(code: str) -> dict[str, Any]:
    client_id, client_secret = _client()
    r = requests.post(
        TOKEN_URL,
        data={
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri(),
            "grant_type": "authorization_code",
        },
        timeout=20,
    )
    r.raise_for_status()
    return r.json()


def salvar_conexao(tokens: dict[str, Any], email: str = "") -> None:
    refresh = tokens.get("refresh_token")
    if not refresh:
        # Google só manda refresh_token na 1ª autorização com prompt=consent
        antigo = db.obter_config("google_refresh_token")
        if not antigo:
            raise ValueError(
                "Google não devolveu refresh_token. Desconecte o app em "
                "https://myaccount.google.com/permissions e tente de novo."
            )
        refresh = antigo
    db.salvar_config("google_refresh_token", refresh)
    if tokens.get("access_token"):
        db.salvar_config("google_access_token", tokens["access_token"])
        exp = int(tokens.get("expires_in") or 3600)
        db.salvar_config("google_access_expira", str(int(datetime.now().timestamp()) + exp - 60))
    if email:
        db.salvar_config("google_email", email[:120])


def desconectar() -> None:
    """Revoga o token no Google (best-effort) e apaga do salão."""
    refresh = db.obter_config("google_refresh_token")
    access = db.obter_config("google_access_token")
    token = refresh or access
    if token:
        try:
            requests.post(REVOKE_URL, data={"token": token}, timeout=10)
        except Exception as exc:  # noqa: BLE001
            log.warning("Falha ao revogar token Google: %s", exc)
    for chave in (
        "google_refresh_token", "google_access_token", "google_access_expira",
        "google_email", "google_ultimo_sync",
    ):
        with db.conexao() as con:
            con.execute(
                "DELETE FROM configuracoes WHERE salao_id = ? AND chave = ?",
                (db._sid(), chave),
            )


def _access_token() -> str | None:
    refresh = db.obter_config("google_refresh_token")
    if not refresh:
        return None
    agora = int(datetime.now().timestamp())
    token = db.obter_config("google_access_token")
    expira = int(db.obter_config("google_access_expira") or "0")
    if token and expira > agora:
        return token
    client_id, client_secret = _client()
    r = requests.post(
        TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh,
            "grant_type": "refresh_token",
        },
        timeout=20,
    )
    if r.status_code >= 400:
        log.warning("Falha ao renovar token Google: %s", r.text[:200])
        return None
    data = r.json()
    access = data.get("access_token")
    if not access:
        return None
    exp = int(data.get("expires_in") or 3600)
    db.salvar_config("google_access_token", access)
    db.salvar_config("google_access_expira", str(agora + exp - 60))
    return access


def email_da_conta(access_token: str) -> str:
    r = requests.get(
        USERINFO,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )
    if r.status_code >= 400:
        return ""
    return (r.json().get("email") or "").strip()


def url_abrir_google() -> str:
    """Agenda completa no site do Google (nova aba)."""
    return "https://calendar.google.com/calendar/r"


def url_embed_calendario(email: str | None = None) -> str | None:
    """Iframe oficial do Google Agenda (semana) para a conta conectada."""
    mail = (email or db.obter_config("google_email") or "").strip()
    if not mail:
        return None
    params = urlencode({
        "src": mail,
        "ctz": config.FUSO_HORARIO,
        "mode": "WEEK",
        "showTitle": "0",
        "showPrint": "0",
        "showTabs": "1",
        "showCalendars": "0",
        "hl": "pt_BR",
    })
    return f"https://calendar.google.com/calendar/embed?{params}"


def listar_eventos(dias: int = 14, *, limite: int = 40) -> list[dict[str, Any]]:
    """Lê eventos da agenda primary (visão no painel após conectar)."""
    token = _access_token()
    if not token:
        return []
    agora = datetime.now()
    time_min = agora.isoformat(timespec="seconds")
    # Google exige offset ou Z; usamos Z em UTC aproximado via local→ISO sem tz
    # Preferimos RFC3339 com timezone do salão via "Z" só se UTC; melhor com offset local.
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(config.FUSO_HORARIO)
        agora_tz = datetime.now(tz)
        time_min = agora_tz.isoformat(timespec="seconds")
        time_max = (agora_tz + timedelta(days=max(1, min(int(dias), 60)))).isoformat(
            timespec="seconds",
        )
    except Exception:  # noqa: BLE001
        time_max = (agora + timedelta(days=max(1, min(int(dias), 60)))).isoformat(
            timespec="seconds",
        ) + "Z"
        time_min = time_min + "Z"
    params = {
        "timeMin": time_min,
        "timeMax": time_max,
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": str(max(1, min(int(limite), 100))),
    }
    r = requests.get(
        f"{API}/calendars/primary/events",
        headers={"Authorization": f"Bearer {token}"},
        params=params,
        timeout=20,
    )
    if r.status_code >= 400:
        log.warning("Listar eventos Google falhou: %s %s", r.status_code, r.text[:200])
        return []
    saida: list[dict[str, Any]] = []
    for item in r.json().get("items") or []:
        start = item.get("start") or {}
        end = item.get("end") or {}
        saida.append({
            "id": item.get("id") or "",
            "titulo": (item.get("summary") or "(sem título)").strip(),
            "inicio": start.get("dateTime") or start.get("date") or "",
            "fim": end.get("dateTime") or end.get("date") or "",
            "dia_inteiro": "date" in start and "dateTime" not in start,
            "html_link": item.get("htmlLink") or "",
            "local": (item.get("location") or "").strip(),
        })
    return saida


def _fingerprint(ag: dict[str, Any]) -> str:
    bruto = "|".join([
        str(ag.get("inicio") or ""),
        str(ag.get("fim") or ""),
        str(ag.get("servico") or ""),
        str(ag.get("barbeiro") or ""),
        str(ag.get("nome_cliente") or ""),
        str(ag.get("telefone") or ""),
        str(db.endereco() or ""),
    ])
    return hashlib.sha256(bruto.encode("utf-8")).hexdigest()[:20]


def _fp_chave(agendamento_id: int) -> str:
    return f"google_fp_{int(agendamento_id)}"


def _evento_body(ag: dict[str, Any]) -> dict[str, Any]:
    tz = config.FUSO_HORARIO
    ini = datetime.strptime(ag["inicio"], "%Y-%m-%d %H:%M")
    fim = datetime.strptime(ag["fim"], "%Y-%m-%d %H:%M")
    titulo = f"{ag.get('servico') or 'Atendimento'} · {ag.get('barbeiro') or ''}".strip(" ·")
    desc = (
        f"Cliente: {ag.get('nome_cliente') or '—'}\n"
        f"Telefone: {ag.get('telefone') or '—'}\n"
        f"Agendbarber #{ag.get('id')}"
    )
    return {
        "summary": titulo,
        "description": desc,
        "location": db.endereco() or "",
        "start": {"dateTime": ini.isoformat(timespec="seconds"), "timeZone": tz},
        "end": {"dateTime": fim.isoformat(timespec="seconds"), "timeZone": tz},
        "extendedProperties": {
            "private": {
                "agendbarber_id": str(ag.get("id")),
                "salao_id": str(db._sid()),
            }
        },
    }


def _guardar_event_id(agendamento_id: int, event_id: str | None) -> None:
    with db.conexao() as con:
        con.execute(
            "UPDATE agendamentos SET google_event_id = ? WHERE salao_id = ? AND id = ?",
            (event_id, db._sid(), agendamento_id),
        )


def _request_com_backoff(
    method: str,
    url: str,
    *,
    headers: dict,
    data: str | None = None,
    tentativas: int = 4,
) -> requests.Response:
    """Chamada HTTP com backoff em 429 / rateLimitExceeded (cota)."""
    espera = 0.5
    ultimo: requests.Response | None = None
    for i in range(max(1, tentativas)):
        ultimo = requests.request(
            method, url, headers=headers, data=data, timeout=20,
        )
        if ultimo.status_code != 429 and not (
            ultimo.status_code == 403 and "rateLimit" in (ultimo.text or "")
        ):
            return ultimo
        log.warning(
            "Google cota/rate limit (%s) — espera %.1fs (tentativa %s)",
            ultimo.status_code, espera, i + 1,
        )
        time.sleep(espera)
        espera = min(espera * 2, _MAX_BACKOFF)
    assert ultimo is not None
    return ultimo


def sincronizar_agendamento(
    agendamento_id: int,
    *,
    tentativas: int = 2,
    forcar: bool = False,
) -> str | None:
    """Cria ou atualiza o evento no Google. Devolve o event_id ou None.

    O agendamento já está salvo no app; esta função só espelha. Falha aqui
    não desfaz a marcação — o dono pode sincronizar de novo no painel.
    """
    if not configurado() or not db.obter_config("google_refresh_token"):
        return None
    with db.conexao() as con:
        row = con.execute(
            "SELECT * FROM agendamentos WHERE salao_id = ? AND id = ?",
            (db._sid(), agendamento_id),
        ).fetchone()
    if not row or row["status"] != "confirmado":
        return None
    ag = dict(row)
    fp = _fingerprint(ag)
    event_id = ag.get("google_event_id")
    if not forcar and event_id and db.obter_config(_fp_chave(agendamento_id)) == fp:
        # Nada mudou — economiza cota
        return event_id

    body = _evento_body(ag)
    ultimo_erro: Exception | None = None
    for tentativa in range(max(1, tentativas)):
        token = _access_token()
        if not token:
            return None
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        try:
            if event_id:
                r = _request_com_backoff(
                    "PUT",
                    f"{API}/calendars/primary/events/{event_id}",
                    headers=headers,
                    data=json.dumps(body),
                )
                if r.status_code == 404:
                    event_id = None
                    ag["google_event_id"] = None
                else:
                    r.raise_for_status()
                    db.salvar_config(_fp_chave(agendamento_id), fp)
                    db.salvar_config(
                        "google_ultimo_sync",
                        datetime.now().isoformat(timespec="seconds"),
                    )
                    return event_id
            r = _request_com_backoff(
                "POST",
                f"{API}/calendars/primary/events",
                headers=headers,
                data=json.dumps(body),
            )
            r.raise_for_status()
            novo = r.json().get("id")
            if novo:
                _guardar_event_id(agendamento_id, novo)
                db.salvar_config(_fp_chave(agendamento_id), fp)
                db.salvar_config(
                    "google_ultimo_sync",
                    datetime.now().isoformat(timespec="seconds"),
                )
            return novo
        except Exception as exc:  # noqa: BLE001
            ultimo_erro = exc
            log.warning(
                "Google Agenda sync falhou (#%s, tentativa %s): %s",
                agendamento_id, tentativa + 1, exc,
            )
    if ultimo_erro:
        log.warning("Google Agenda sync desistiu (#%s): %s", agendamento_id, ultimo_erro)
    return None


def remover_agendamento(agendamento_id: int) -> None:
    if not configurado() or not db.obter_config("google_refresh_token"):
        return
    with db.conexao() as con:
        row = con.execute(
            "SELECT google_event_id FROM agendamentos WHERE salao_id = ? AND id = ?",
            (db._sid(), agendamento_id),
        ).fetchone()
    event_id = row["google_event_id"] if row else None
    if not event_id:
        with db.conexao() as con:
            con.execute(
                "DELETE FROM configuracoes WHERE salao_id = ? AND chave = ?",
                (db._sid(), _fp_chave(agendamento_id)),
            )
        return
    token = _access_token()
    if not token:
        return
    try:
        r = _request_com_backoff(
            "DELETE",
            f"{API}/calendars/primary/events/{event_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        if r.status_code not in (204, 404, 410):
            r.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        log.warning("Google Agenda delete falhou (#%s): %s", agendamento_id, exc)
    finally:
        _guardar_event_id(agendamento_id, None)
        with db.conexao() as con:
            con.execute(
                "DELETE FROM configuracoes WHERE salao_id = ? AND chave = ?",
                (db._sid(), _fp_chave(agendamento_id)),
            )


def sincronizar_proximos(dias: int = 60, *, forcar: bool = False) -> dict[str, int]:
    """Empurra próximos N dias confirmados para o Google (botão manual).

    Com forcar=False, pula os que já estão iguais (economiza cota).
    """
    from barbearia import agenda
    inicio = agenda.agora().date()
    fim = inicio + timedelta(days=max(1, min(int(dias), 90)))
    with db.conexao() as con:
        rows = con.execute(
            """SELECT id FROM agendamentos
               WHERE salao_id = ? AND status = 'confirmado'
                 AND inicio >= ? AND inicio < ?
               ORDER BY inicio""",
            (tenancy.salao_id(), inicio.isoformat() + " 00:00", fim.isoformat() + " 23:59"),
        ).fetchall()
    ok = falha = 0
    for r in rows:
        if sincronizar_agendamento(r["id"], forcar=forcar):
            ok += 1
        else:
            falha += 1
        time.sleep(_PAUSA_ENTRE_EVENTOS)
    db.salvar_config(
        "google_ultimo_sync",
        datetime.now().isoformat(timespec="seconds"),
    )
    return {"ok": ok, "falha": falha, "total": len(rows)}

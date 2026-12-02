"""Integração Google Agenda via OAuth (o dono faz login na conta dele).

Fluxo: painel → Conectar Google → autoriza → refresh_token por salão.
Novos agendamentos/cancelamentos são espelhados na agenda primary.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import requests

import config
from barbearia import db, tenancy

log = logging.getLogger("google_calendar")

SCOPES = (
    "https://www.googleapis.com/auth/calendar.events "
    "https://www.googleapis.com/auth/userinfo.email"
)
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/calendar/v3"


def configurado() -> bool:
    return bool((os.getenv("GOOGLE_CLIENT_ID") or "").strip()
                and (os.getenv("GOOGLE_CLIENT_SECRET") or "").strip())


def redirect_uri() -> str:
    return (os.getenv("GOOGLE_REDIRECT_URI")
            or "https://barbearia.condoorganize.com/integracoes/google/callback").strip()


def _client() -> tuple[str, str]:
    return (os.getenv("GOOGLE_CLIENT_ID") or "").strip(), (os.getenv("GOOGLE_CLIENT_SECRET") or "").strip()


def status_conexao() -> dict[str, Any]:
    email = db.obter_config("google_email")
    return {
        "configurado": configurado(),
        "conectado": bool(db.obter_config("google_refresh_token")),
        "email": email or "",
    }


def url_autorizacao(state: str) -> str:
    client_id, _ = _client()
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": SCOPES,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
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
    for chave in ("google_refresh_token", "google_access_token", "google_access_expira", "google_email"):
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
        "https://www.googleapis.com/oauth2/v2/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )
    if r.status_code >= 400:
        return ""
    return (r.json().get("email") or "").strip()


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
    }


def _guardar_event_id(agendamento_id: int, event_id: str | None) -> None:
    with db.conexao() as con:
        con.execute(
            "UPDATE agendamentos SET google_event_id = ? WHERE salao_id = ? AND id = ?",
            (event_id, db._sid(), agendamento_id),
        )


def sincronizar_agendamento(agendamento_id: int, *, tentativas: int = 2) -> str | None:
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
    body = _evento_body(ag)
    ultimo_erro: Exception | None = None
    for tentativa in range(max(1, tentativas)):
        token = _access_token()
        if not token:
            return None
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        event_id = ag.get("google_event_id")
        try:
            if event_id:
                r = requests.put(
                    f"{API}/calendars/primary/events/{event_id}",
                    headers=headers,
                    data=json.dumps(body),
                    timeout=20,
                )
                if r.status_code == 404:
                    ag["google_event_id"] = None
                    event_id = None
                else:
                    r.raise_for_status()
                    return event_id
            r = requests.post(
                f"{API}/calendars/primary/events",
                headers=headers,
                data=json.dumps(body),
                timeout=20,
            )
            r.raise_for_status()
            novo = r.json().get("id")
            if novo:
                _guardar_event_id(agendamento_id, novo)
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
        return
    token = _access_token()
    if not token:
        return
    try:
        r = requests.delete(
            f"{API}/calendars/primary/events/{event_id}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=20,
        )
        if r.status_code not in (204, 404, 410):
            r.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        log.warning("Google Agenda delete falhou (#%s): %s", agendamento_id, exc)
    finally:
        _guardar_event_id(agendamento_id, None)


def sincronizar_proximos(dias: int = 60) -> dict[str, int]:
    """Empurra próximos N dias confirmados para o Google (botão manual)."""
    from barbearia import agenda
    inicio = agenda.agora().date()
    fim = inicio + timedelta(days=dias)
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
        if sincronizar_agendamento(r["id"]):
            ok += 1
        else:
            falha += 1
    return {"ok": ok, "falha": falha}

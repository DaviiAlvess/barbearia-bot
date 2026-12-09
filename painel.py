"""Painel web Agendbarber multi-salão: dono (agenda, salão, QR do WhatsApp) + admin global.

Rodar:  uvicorn painel:app --port 8080
Abrir:  http://localhost:8080
Dono:   usuário "dono" (ou criado no admin) + PAINEL_SENHA do .env
Admin:  ADMIN_USER / ADMIN_SENHA · cria salões e donos em /admin
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import sqlite3
import time
from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles

load_dotenv()

import config  # noqa: E402
from barbearia import (  # noqa: E402
    agenda,
    autonomia,  # noqa: E402
    contas,
    db,
    tenancy,
)
from barbearia import cep as cep_mod  # noqa: E402
from barbearia import evolution as evo  # noqa: E402
from barbearia import google_calendar as gcal  # noqa: E402

app = FastAPI(title=f"{config.NOME_APP} · Painel", docs_url=None, redoc_url=None)
db.criar_tabelas()


@app.exception_handler(HTTPException)
async def _http_exception_html(request: Request, exc: HTTPException):
    """403/404 do painel em HTML (não JSON cru) quando o cliente espera página."""
    accept = (request.headers.get("accept") or "").lower()
    if "application/json" in accept and "text/html" not in accept:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    if exc.status_code == 403:
        user = _usuario_req.get()
        corpo = (
            '<div class=card><p class=erro>Sem permissão para esta ação.</p>'
            f'<p class=vazio>{e(str(exc.detail or ""))}</p>'
            '<p><a class=text-link href=/>Voltar à Agenda</a></p></div>'
        )
        # Sem contexto de salão (ex.: dono em /admin) a nav não pode chamar clube().
        resp = pagina(
            "Sem permissão", corpo,
            logado=bool(user),
            admin=(user or {}).get("papel") == "admin",
        )
        resp.status_code = 403
        return resp
    if exc.status_code == 404:
        corpo = (
            '<div class=card><p class=erro>Página não encontrada.</p>'
            '<p><a class=text-link href=/>Agenda</a></p></div>'
        )
        resp = pagina("Não encontrado", corpo, logado=False)
        resp.status_code = 404
        return resp
    resp = pagina(
        "Erro",
        f'<div class=card><p class=erro>{e(str(exc.detail or "Erro"))}</p>'
        '<p><a class=text-link href=/>Voltar</a></p></div>',
        logado=False,
    )
    resp.status_code = exc.status_code
    return resp

_STATIC_DIR = Path(__file__).resolve().parent / "static"
if _STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

COOKIE_SESSAO = "painel_sessao"
COOKIE_CSRF = "painel_csrf"
COOKIE_TESTE_TOM = "painel_teste_tom"
SESSAO_DIAS = 7
TESTE_TOM_MAX_AGE = 2 * 3600  # 2h · preview no painel, não conversa real
_caminho_req: ContextVar[str] = ContextVar("caminho_req", default="/")
_usuario_req: ContextVar[dict[str, Any] | None] = ContextVar("usuario_req", default=None)
_csrf_req: ContextVar[str] = ContextVar("csrf_req", default="")

# POST sem sessão / callbacks externos · não exigem CSRF
_CSRF_ISENTO_PREFIXOS = ("/static", "/calendario/")
_CSRF_ISENTO_EXATOS = {
    "/login",
    "/cadastro",
    "/integracoes/google/callback",
    "/webhook",
}


class PrecisaLogin(Exception):
    """Redireciona para /login (em vez de JSON do HTTP Basic)."""


e = html.escape  # nunca colocar texto do cliente no HTML sem escapar


def _mascarar_tel(tel: str) -> str:
    """Esconde dígitos do meio · barbeiro vê agenda alheia sem o WhatsApp completo."""
    d = "".join(c for c in (tel or "") if c.isdigit())
    if len(d) < 8:
        return "••••"
    return f"{d[:4]}••••{d[-2:]}"


# Layout: azul-marinho royal + cinza (Gestor).
ESTILO = """
:root{
  --navy:#0b1f4a;--navy-deep:#071536;--navy-mid:#16336e;--navy-soft:#e7ecf5;
  --ink:#1a2332;--muted:#6b7280;--paper:#eef1f5;--line:#d5dbe6;--white:#fff;
  --danger:#9b2c2c;--warn:#8a4b18;--warn-soft:#f7eee4;--ok:#2f6b45;
  --radius:14px;
  font-family:"Avenir Next","Segoe UI",Helvetica,sans-serif;color:var(--ink);
  background:var(--paper)
}
*{box-sizing:border-box}
html{max-width:100%;overflow-x:clip}
body{margin:0;min-height:100vh;max-width:100%;overflow-x:clip;color:var(--ink);background:
  radial-gradient(1200px 480px at 10% -10%,#d9e0ec 0%,transparent 55%),
  radial-gradient(900px 420px at 100% 0%,#cfd7e6 0%,transparent 50%),
  var(--paper)}
a{color:inherit;text-decoration:none}
button,input,select,textarea{font:inherit}
button{cursor:pointer;border:0;background:var(--navy);color:#fff;border-radius:12px;
  padding:11px 16px;font-size:14px;font-weight:650}
button:hover{background:var(--navy-mid)}
button:disabled{opacity:.55;cursor:wait}
button.perigo{background:var(--danger);padding:8px 12px;font-size:.85rem}
button.perigo:hover{background:#7f2222}
button.largo,.primary{width:100%}
button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible,
textarea:focus-visible{outline:3px solid #7f92b8;outline-offset:2px}
input,select,textarea{min-width:0;width:100%;color:var(--ink);background:var(--white);
  border:1px solid var(--line);border-radius:8px;padding:11px 12px;margin:6px 0 12px}
textarea{min-height:84px;resize:vertical}
label{display:block;font-size:12px;font-weight:650;color:var(--muted);margin-top:4px}
h1,h2,h3,p{margin:0}
h1,h2,h3{font-family:Georgia,"Iowan Old Style",serif;letter-spacing:-.02em}
.shell{width:100%;max-width:960px;margin:0 auto;padding:18px 16px calc(88px + env(safe-area-inset-bottom,0px));
  overflow-x:clip}
.topline{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:16px;
  position:sticky;top:0;z-index:40;margin-inline:-12px;padding:8px 12px;border-radius:0 0 14px 14px;
  background:rgba(238,241,245,.97)}
.top-actions{display:flex;align-items:center;gap:10px;flex-shrink:0}
.brand{display:flex;align-items:center;gap:10px;min-width:0;text-decoration:none;color:inherit}
.brand-mark{display:inline-grid;place-items:center;width:44px;height:44px;
  border-radius:12px;background:transparent;overflow:hidden;flex-shrink:0}
.brand-mark img{width:100%;height:100%;object-fit:contain;display:block}
.brand-name{font:700 22px/1.1 Georgia,"Iowan Old Style",serif;letter-spacing:-.04em;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding-right:3px}
.brand-name span{color:var(--muted);font-weight:500;font-size:14px}
.brand-txt{min-width:0;display:grid;gap:2px}
.brand-sub{font-size:11px;font-weight:650;letter-spacing:.06em;text-transform:uppercase;
  color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.brand-mark.salao{border-radius:50%;background:#fff;border:1px solid var(--line)}
.brand-mark.salao img{object-fit:cover}
.brand-mark.inicial{font:700 20px Georgia,serif;color:var(--navy);background:var(--navy-soft)}
.owner-chip{display:inline-flex;align-items:center;justify-content:center;width:34px;height:34px;
  border-radius:50%;background:#dde3ee;color:var(--navy);font-size:13px;font-weight:700;
  border:1px solid var(--line);overflow:hidden;flex-shrink:0}
.owner-chip.has-logo{padding:0;background:#fff}
.owner-chip.has-logo img{width:100%;height:100%;object-fit:cover;display:block}
.logo-preview{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin:8px 0 14px}
.logo-preview .owner-chip{width:56px;height:56px;font-size:20px}
.logo-preview input[type=file]{max-width:100%;border:1px dashed var(--line);background:#f8fafc;
  padding:10px;font-size:14px;color:var(--muted)}
input[type=file]::file-selector-button{margin-right:10px;border:0;border-radius:8px;padding:8px 12px;
  background:var(--navy);color:#fff;font-weight:650;cursor:pointer}
button.btn-leve{white-space:nowrap}
.nav-bar{display:flex}
.nav-toggle{display:inline-flex;align-items:center;justify-content:center;gap:8px;
  min-height:44px;padding:10px 14px;border-radius:12px;border:1px solid var(--navy);
  background:var(--navy);color:#fff;font-weight:700;font-size:14px}
.nav-toggle:hover{background:var(--navy-mid)}
.nav-toggle .bars{display:inline-grid;gap:4px}
.nav-toggle .bars i{display:block;width:16px;height:2px;background:#fff;border-radius:2px}
.nav-bottom{position:fixed;left:0;right:0;bottom:0;z-index:40;display:flex;gap:6px;
  justify-content:center;max-width:960px;margin:0 auto;padding:8px 12px
    calc(8px + env(safe-area-inset-bottom,0px));
  background:rgba(238,241,245,.98);border-top:1px solid var(--line);
  box-shadow:0 -8px 24px #0b1f4a12;-webkit-backdrop-filter:blur(10px);backdrop-filter:blur(10px)}
.nav-bottom a{flex:1 1 0;display:inline-flex;align-items:center;justify-content:center;
  min-height:48px;padding:10px 8px;border-radius:12px;border:1px solid var(--line);
  background:var(--white);color:var(--muted);font-size:13px;font-weight:650;
  text-align:center;line-height:1.15;-webkit-tap-highlight-color:transparent}
.nav-bottom a:hover{background:#e4e8ef;color:var(--ink)}
.nav-bottom a.ativo{background:var(--navy);color:#fff;border-color:var(--navy)}
/* drawer fora do nav-bar: fixed no viewport (não herda sticky/filter) */
.nav-backdrop{display:none;position:fixed;inset:0;z-index:1000;border:0;padding:0;
  border-radius:0;background:rgba(7,21,54,.45);cursor:pointer}
.nav-drawer{display:none;position:fixed;z-index:1001;top:0;right:0;bottom:0;
  width:min(90vw,340px);margin:0;padding:calc(18px + env(safe-area-inset-top,0px)) 14px
    calc(20px + env(safe-area-inset-bottom,0px));
  overflow-y:auto;overscroll-behavior:contain;background:var(--white);
  border-left:1px solid var(--line);box-shadow:-16px 0 40px #0b1f4a33;
  flex-direction:column;gap:4px}
.nav-drawer .nav-grupo{display:block;margin:12px 4px 6px;font-size:10px;font-weight:700;
  letter-spacing:.14em;color:var(--muted);text-transform:uppercase}
.nav-drawer .nav-grupo:first-child{margin-top:4px}
.nav-drawer a{display:flex;align-items:center;gap:8px;padding:14px 16px;min-height:48px;
  border-radius:12px;color:var(--ink);font-size:15px;font-weight:600;
  background:transparent;border:1px solid transparent;-webkit-tap-highlight-color:transparent}
.nav-drawer a:hover{background:#e4e8ef}
.nav-drawer a.ativo{background:var(--navy);color:#fff;border-color:var(--navy)}
.nav-drawer a.sair{margin-top:10px;border-color:var(--line);justify-content:center;color:var(--muted)}
body.nav-aberta{overflow:hidden;touch-action:none}
body.nav-aberta .nav-backdrop{display:block}
body.nav-aberta .nav-drawer{display:flex;animation:nav-in .22s ease-out}
.install-tip{display:none;margin:0 0 14px;padding:12px 14px;border-radius:12px;
  border:1px solid var(--line);background:var(--white);font-size:13px;line-height:1.45;color:var(--muted)}
.install-tip[hidden]{display:none !important}
.install-tip strong{color:var(--ink)}
.install-tip button{margin-top:8px}
.card,.panel{background:var(--white);border:1px solid var(--line);border-radius:var(--radius);
  padding:18px;margin-bottom:14px;max-width:100%;min-width:0}
.card h2,.card h3,.panel h2,.panel h3{font-size:17px;margin-bottom:10px;color:var(--ink)}
.card > .vazio{margin:0 0 12px}
.page-head{margin-bottom:16px}
.page-head .eyebrow{display:block;font-size:10px;font-weight:700;letter-spacing:.16em;
  color:var(--muted);margin-bottom:8px}
.page-head h1{font-size:clamp(26px,5vw,34px);font-weight:650;margin-bottom:6px}
.page-head p{color:var(--muted);font-size:14px;line-height:1.5}
.period{display:grid;grid-template-columns:44px 1fr 44px;gap:8px;align-items:center;
  margin:14px 0 8px}
.period a{display:grid;place-items:center;height:44px;border-radius:12px;background:var(--white);
  border:1px solid var(--line);color:var(--ink);font-size:18px}
.period a:hover{background:var(--navy-soft)}
.period-label{display:flex;align-items:center;justify-content:center;gap:10px;min-height:44px;
  background:var(--white);border:1px solid var(--line);border-radius:12px;padding:8px 12px;
  font-weight:650;font-size:14px}
.period-label input[type=date]{width:auto;border:0;padding:0;margin:0;background:transparent;
  font-weight:650}
.period-actions{display:flex;justify-content:center;margin-bottom:12px}
.metrics{display:grid;grid-template-columns:1.4fr 1fr 1fr;gap:12px;margin-bottom:16px}
.metric{position:relative;overflow:hidden;background:var(--white);border:1px solid var(--line);
  border-radius:var(--radius);padding:18px;min-height:132px}
.metric .label{display:flex;justify-content:space-between;align-items:center;
  font-size:13px;color:var(--muted);margin-bottom:18px}
.metric strong{display:block;
  font:650 clamp(24px,5vw,32px)/1.1 Georgia,"Iowan Old Style",serif;letter-spacing:-.03em}
.metric p{margin-top:10px;font-size:12px;color:var(--muted);line-height:1.45}
.metric.hero{background:linear-gradient(145deg,var(--navy) 0%,var(--navy-deep) 72%);
  color:#fff;border-color:var(--navy)}
.metric.hero .label,.metric.hero p{color:#c5d0e6}
.metric.hero strong{color:#fff}
.hero-ring{position:absolute;right:-40px;bottom:-56px;width:120px;height:120px;border-radius:50%;
  border:1px solid #4a619055;box-shadow:0 0 0 16px #4a619018,0 0 0 32px #4a619010;
  pointer-events:none}
.chip{width:26px;height:26px;border-radius:50%;display:grid;place-items:center;
  font-size:12px;font-weight:700;background:var(--navy-soft);color:var(--navy)}
.toolbar{display:flex;flex-wrap:wrap;align-items:center;gap:8px 10px;margin-bottom:12px;min-width:0}
.toolbar a{color:var(--navy-mid);font-size:1.2rem;padding:4px 8px;font-weight:650}
.toolbar b{font-size:clamp(.92rem,3.6vw,1rem);min-width:0;flex:1 1 auto}
.toolbar form{display:flex;gap:8px;align-items:center;margin:0;min-width:0;flex:1 1 160px}
.toolbar input[type=date]{width:auto;min-width:0;flex:1 1 auto;margin:0;padding:8px 10px}
.semana{display:flex;gap:6px;overflow-x:auto;-webkit-overflow-scrolling:touch;
  width:100%;max-width:100%;padding:4px 2px 12px;margin:0 0 4px;scrollbar-width:none;
  overscroll-behavior-x:contain}
.semana::-webkit-scrollbar{display:none}
.semana a{flex:0 0 auto;min-width:3.6rem;text-align:center;color:var(--ink);
  border:1px solid var(--line);border-radius:12px;padding:8px 6px;background:var(--white);
  font-size:.78rem;font-weight:600;line-height:1.25}
.semana a:hover{background:var(--navy-soft)}
.semana a.hoje{border-color:var(--navy-mid);box-shadow:inset 0 0 0 1px #c5d0e6}
.semana a.ativo{background:var(--navy);color:#fff;border-color:var(--navy)}
.semana a .n{display:block;font-size:1.05rem;font-weight:700;margin-top:2px}
.semana a .vazio-dia{color:var(--muted);font-weight:500}
.semana a.ativo .vazio-dia{color:#c5d0e6}
.semana a.fechado{background:#f3f4f7;color:var(--muted);border-style:dashed}
.semana a.fechado .vazio-dia{font-size:.68rem}
.wa-link{color:var(--navy-mid);text-decoration:underline;text-underline-offset:2px}
.metric .chip{display:none}
.wa-status{display:flex;gap:14px;align-items:flex-start}
.wa-status h2{margin:0 0 4px}
.wa-ponto{flex:0 0 14px;height:14px;border-radius:50%;margin-top:6px;background:var(--muted)}
.wa-on .wa-ponto{background:#2e9e5b;box-shadow:0 0 0 5px #2e9e5b26}
.wa-off .wa-ponto{background:var(--danger);box-shadow:0 0 0 5px #a3333326}
.wa-espera .wa-ponto{background:#d39b2a;box-shadow:0 0 0 5px #d39b2a26}
.wa-numero{font:650 22px/1.2 Georgia,serif;margin:2px 0 6px}
.passos-num{padding-left:20px;line-height:1.7;margin:8px 0 4px}
.wa-qr h2{margin-bottom:4px}
details.detalhes-tec{margin-top:12px;font-size:12px;color:var(--muted)}
details.detalhes-tec summary{cursor:pointer}
a.botao-link{display:inline-block;padding:10px 16px;border-radius:12px;background:var(--navy);
  color:#fff;font-weight:650}
.auto-sec > h2{display:flex;align-items:center;gap:8px;flex-wrap:wrap;cursor:pointer;margin:0}
.auto-sec > h2::after{content:"▾";margin-left:auto;color:var(--muted);font-size:14px}
.auto-sec.fechada > h2::after{content:"▸"}
.auto-sec > h2 + *{margin-top:12px}
.auto-sec.fechada > :not(h2){display:none !important}
.sec-estado{font:600 11px/1 "Avenir Next","Segoe UI",sans-serif;letter-spacing:.04em;padding:5px 8px;
  border-radius:999px;background:#e9edf3;color:var(--muted)}
.sec-estado.on{background:#e2f3e8;color:#1f6b3a}
.pers-preview{margin:14px 0;padding:14px;border-radius:14px;background:#e9edf3;display:grid;gap:8px}
.pers-preview small{font-size:11px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}
.pers-amostra{display:grid;gap:6px}
.pers-amostra[hidden],.pers-criador[hidden]{display:none}
.bolha{justify-self:start;max-width:min(100%,460px);background:#fff;border:1px solid var(--line);
  border-radius:14px 14px 14px 4px;padding:9px 12px;font-size:14px;line-height:1.4;color:var(--ink)}
.pers-criador{border:1px dashed var(--navy-mid);border-radius:14px;padding:14px;margin:6px 0 14px;
  background:#f8fafc}
.pers-criador h3{margin:0 0 4px;font-size:16px}
details.ajuste-fino{margin-top:12px;border-top:1px solid var(--line);padding-top:10px}
details.ajuste-fino summary{cursor:pointer;font-weight:650;color:var(--navy-mid);font-size:14px}
.pendencias{margin:8px 0 0;padding-left:18px;line-height:1.9}
.resp-grupo summary{cursor:pointer;font-size:16px;list-style:none;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.resp-grupo summary::-webkit-details-marker{display:none}
.resp-grupo summary::before{content:"▸";color:var(--muted)}
.resp-grupo[open] summary::before{content:"▾"}
.resp-item{padding:10px 0;border-top:1px solid var(--line);margin-top:8px}
.resp-item>summary{cursor:pointer;list-style:none}
.resp-item>summary::-webkit-details-marker{display:none}
.resp-item>summary::before{content:"▸ ";color:var(--muted)}
.resp-item[open]>summary::before{content:"▾ "}
.resp-busca input{margin:0 0 6px}
.resp-topo{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.resp-topo h3{font-size:16px;margin:0}
.resp-item textarea{font-size:14px;line-height:1.45;margin:0}
.resp-campos{font-size:12px;color:var(--muted);margin:0;line-height:1.8}
.resp-campos code,.page-head code,.card code{background:#e9edf3;border-radius:6px;padding:1px 5px;font-size:12px}
.resp-exemplo{background:#e7f6ec;border:1px solid #cbe9d5;border-radius:12px 12px 12px 4px;
  padding:10px 12px;font-size:14px;white-space:pre-line;color:#123}
.resp-exemplo small{display:block;font-size:11px;color:#4c7a5d;margin-bottom:4px;font-weight:650}
.resp-acoes{display:flex;gap:8px;flex-wrap:wrap}
button.btn-leve{background:var(--white);color:var(--navy);border:1px solid var(--line)}
.alm-grade{display:grid;gap:8px}
.alm-dia{display:grid;grid-template-columns:110px minmax(140px,190px) 1fr;gap:8px;align-items:center;
  padding:10px 12px;border:1px solid var(--line);border-radius:12px;background:#f8fafc}
.alm-dia b small{font-weight:500;color:var(--muted)}
.alm-dia select,.alm-dia input{margin:0}
.alm-horas{display:flex;align-items:center;gap:6px}
.alm-horas span{font-size:12px;color:var(--muted)}
.alm-dia[data-modo=sem] .alm-horas,.alm-dia[data-modo=herda] .alm-horas{visibility:hidden}
.alm-fechado{opacity:.6}
button.alm-copiar{background:var(--white);color:var(--navy);border:1px solid var(--line)}
button.alm-copiar:hover{background:#e4e8ef}
@media(max-width:560px){
  .alm-dia{grid-template-columns:1fr 1fr}
  .alm-dia b{grid-column:1 / -1}
  .alm-horas{grid-column:1 / -1}
  .alm-dia[data-modo=sem] .alm-horas,.alm-dia[data-modo=herda] .alm-horas{display:none}
}
.fat-abas{display:flex;gap:6px;margin:0 0 14px;overflow-x:auto}
.fat-abas a{flex:1 0 auto;text-align:center;padding:10px 14px;border-radius:12px;
  border:1px solid var(--line);background:var(--white);font-weight:650;font-size:14px;color:var(--muted)}
.fat-abas a.ativo{background:var(--navy);color:#fff;border-color:var(--navy)}
.fat-grafico{display:flex;align-items:flex-end;gap:3px;height:150px;padding-top:6px;overflow-x:auto}
.fat-barra{flex:1 0 14px;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;
  height:100%;gap:4px}
.fat-barra span{display:block;width:100%;min-height:2px;border-radius:4px 4px 0 0;background:var(--navy)}
.fat-barra span.zero{background:var(--line)}
.fat-barra small{font-size:10px;color:var(--muted)}
.fat-lista{list-style:none;margin:0;padding:0;display:grid;gap:12px}
.fat-linha{display:flex;justify-content:space-between;gap:10px;font-size:15px}
.fat-sub{font-size:12px;color:var(--muted);margin:2px 0 6px}
.fat-prog{height:6px;border-radius:6px;background:#e4e8ef;overflow:hidden}
.fat-prog i{display:block;height:100%;background:var(--navy-mid)}
/* Serviços no celular: cada linha vira um cartão (tabela cortava o tempo) */
@media(max-width:560px){
  .servicos-tabela table,.servicos-tabela tbody,.servicos-tabela tr,.servicos-tabela td{display:block;width:100%}
  .table-wrap.servicos-tabela > table{min-width:0}
  .servicos-tabela td[data-label]::before{content:attr(data-label);display:block;font-size:12px;
    font-weight:650;color:var(--muted);margin-bottom:4px}
  .servicos-tabela tr:first-child{display:none}
  .servicos-tabela tr{display:grid;grid-template-columns:1fr 1fr auto;gap:4px 8px;padding:10px 0;align-items:end;
    border-bottom:1px solid var(--line)}
  .servicos-tabela td{padding:0;border:0}
  .servicos-tabela td:first-child{grid-column:1 / -1}
  .servicos-tabela td:last-child button{padding:11px 12px}
  .servicos-tabela td .vazio{display:none !important}
  .servicos-tabela td input{margin:0}
  .estoque-tabela table,.estoque-tabela tbody,.estoque-tabela tr,.estoque-tabela td{display:block;width:100%}
  .estoque-tabela > table{min-width:0}
  .estoque-tabela tr:first-child{display:none}
  .estoque-tabela tr{border:1px solid var(--line);border-radius:12px;padding:12px;margin-bottom:10px;
    display:grid;grid-template-columns:1fr 1fr;gap:6px 10px}
  .estoque-tabela tr.estoque-baixo{border-color:#c0392b}
  .estoque-tabela td{padding:0;border:0}
  .estoque-tabela td[data-label]::before{content:attr(data-label);display:block;font-size:12px;
    font-weight:650;color:var(--muted);margin-bottom:4px}
  .estoque-tabela td:first-child,.estoque-tabela td.est-acoes{grid-column:1 / -1}
  .estoque-tabela td input{margin:0}
}
.table-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch;max-width:100%}
table{width:100%;border-collapse:collapse}
.table-wrap > table{min-width:480px}
th,td{padding:12px 10px;border-bottom:1px solid var(--line);text-align:left;
  vertical-align:top;font-size:13px}
th{color:var(--muted);font-size:12px;font-weight:650}
td small{color:var(--muted)}
/* Equipe: cards no celular · tabela de 4 colunas esmagava Nome/Especialidade. */
.equipe-lista{display:grid;gap:12px;margin:0}
.equipe-card{display:grid;gap:10px;padding:14px;border:1px solid var(--line);
  border-radius:12px;background:#f8fafc;min-width:0}
.equipe-card label.campo{display:grid;gap:6px;margin:0;min-width:0;
  text-transform:none;letter-spacing:0;font-size:12px;font-weight:650;color:var(--muted)}
.equipe-card label.campo input{margin:0;width:100%;min-width:0}
.equipe-folgas{display:grid;gap:8px;min-width:0}
.equipe-folgas > span{font-size:12px;font-weight:650;color:var(--muted)}
.equipe-folgas-dias{display:flex;flex-wrap:wrap;gap:8px 10px}
.equipe-folgas-dias label{display:inline-flex;align-items:center;gap:6px;margin:0;
  text-transform:none;letter-spacing:0;font-size:13px;font-weight:500;color:var(--ink);
  white-space:nowrap}
.equipe-folgas-dias input{width:auto;min-width:0;margin:0}
.equipe-card .equipe-acoes{display:flex;flex-wrap:wrap;gap:8px;justify-content:flex-end}
.equipe-card{grid-template-columns:1fr 1fr;gap:8px 10px;padding:12px}
.equipe-card .equipe-folgas{grid-column:1 / 2}
.equipe-card .equipe-acoes{grid-column:2 / 3;align-self:end}
.equipe-folgas-dias{gap:4px 8px;font-size:13px}
@media(max-width:560px){.equipe-card .equipe-folgas,
.equipe-card .equipe-acoes{grid-column:1 / -1}.equipe-card .equipe-acoes{justify-content:flex-start}}
.agenda-dia{list-style:none;margin:0;padding:0;display:grid;gap:10px}
.agenda-dia > li{display:grid;gap:10px;padding:12px;border:1px solid var(--line);
  border-radius:12px;background:#f8fafc;min-width:0}
.agenda-dia .agenda-topo{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;
  gap:6px 12px}
.agenda-dia .hora{font-size:1.05rem;font-weight:700;color:var(--navy);font-variant-numeric:tabular-nums}
.agenda-dia .barbeiro{font-size:13px;font-weight:650;color:var(--muted)}
.agenda-dia .servico{font-size:15px;font-weight:650;color:var(--ink);word-break:break-word}
.agenda-dia .cliente{display:block;margin-top:2px;font-size:14px;color:var(--ink);word-break:break-word}
.agenda-dia .cliente small{display:block;margin-top:2px;color:var(--muted);font-size:12px}
.agenda-dia .agenda-rodape{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;
  gap:10px;margin-top:2px}
.agenda-dia .preco{font-size:14px;font-weight:700;color:var(--ink)}
.agenda-dia form{margin:0}
.agenda-dia button.perigo{min-height:40px;padding:8px 14px}
.agenda-acoes-card{display:flex;flex-wrap:wrap;gap:6px;justify-content:flex-end}
.agenda-acoes-card button{padding:8px 12px;font-size:13px;min-height:40px}
.agenda-acoes-card form{display:inline;margin:0}
.mais-acoes{position:relative}
.mais-acoes summary{list-style:none;display:grid;place-items:center;width:44px;height:40px;
  border:1px solid var(--line);border-radius:12px;background:var(--white);cursor:pointer;
  font-size:20px;font-weight:700;color:var(--navy);line-height:1}
.mais-acoes summary::-webkit-details-marker{display:none}
.mais-acoes[open] summary{background:var(--navy);color:#fff;border-color:var(--navy)}
.mais-acoes-lista{position:absolute;right:0;top:calc(100% + 6px);z-index:30;display:grid;gap:4px;
  min-width:220px;padding:8px;background:var(--white);border:1px solid var(--line);
  border-radius:12px;box-shadow:0 12px 32px #0b1f4a26}
.mais-acoes-lista button{width:100%;text-align:left;background:transparent;color:var(--ink);
  border-radius:8px;padding:12px;font-size:14px;font-weight:600}
.mais-acoes-lista button:hover{background:#e4e8ef}
.mais-acoes-lista button.perigo{color:var(--danger);background:transparent}
.edicao-ag{margin-top:10px;border-top:1px dashed var(--line);padding-top:10px}
.edicao-ag>summary{cursor:pointer;font-weight:650;color:var(--navy-mid);list-style:none}
.edicao-ag>summary::-webkit-details-marker{display:none}
.edicao-ag>summary::before{content:"✎ "}
.mais-acoes-lista button.perigo:hover{background:#f8e8e8}
.selo{display:inline-block;font-size:10px;font-weight:700;letter-spacing:.04em;
  text-transform:uppercase;padding:2px 7px;border-radius:999px;margin-right:4px;
  vertical-align:middle}
.selo-pendente{background:#f7eee4;color:var(--warn)}
.selo-clube{background:var(--navy-soft);color:var(--navy)}
.selo-atraso{background:#f8e8e8;color:var(--danger)}
.selo-falta{background:#eee;color:var(--muted)}
.selo-ok{background:#e3f4e6;color:#1f6b33}
.metrics{display:grid;grid-template-columns:1.35fr 1fr 1fr;gap:8px;margin-bottom:12px}
.metrics .metric{min-height:0;padding:12px 14px}
.metrics .metric .label{margin-bottom:6px;font-size:12px}
.metrics .metric strong{font-size:clamp(17px,4.6vw,26px)}
.metrics .metric p{margin-top:4px;font-size:11px}
.hero-ring{display:none}
details.colapso{padding:0}
details.colapso>summary{cursor:pointer;list-style:none;padding:14px 18px;font:650 16px Georgia,serif;
display:flex;justify-content:space-between;align-items:center}
details.colapso>summary::-webkit-details-marker{display:none}
details.colapso>summary::after{content:"＋";color:var(--muted);font-family:sans-serif}
details.colapso[open]>summary::after{content:"−"}
details.colapso>:not(summary){margin-left:18px;margin-right:18px}
details.colapso>:last-child{margin-bottom:18px}
.resgate{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 16px;
border-radius:12px;margin:10px 0;border:2px solid}
.resgate-on{background:#e3f4e6;border-color:#2e8b47;color:#1f6b33}
.resgate-off{background:#fdecea;border-color:#c0392b;color:#8a2a1f}
a.resgate-chip{border-width:1px}
a.modo-simples{background:#fff7e0;border-color:#c9a227;color:#7a5b00}
.resgate-info{display:flex;flex-direction:column;gap:2px}
.resgate-estado{font-weight:800;font-size:1.05rem}
.resgate-botao{min-height:48px;min-width:110px;font-weight:700}
a.resgate-chip{display:block;padding:7px 12px;border-radius:999px;margin:0 0 10px;font-weight:650;font-size:13px;
text-decoration:none;border:2px solid}
.camp-abas{display:flex;gap:6px;overflow-x:auto;padding:4px 0 12px;scrollbar-width:none}
.camp-abas a{flex:0 0 auto;padding:8px 14px;border-radius:999px;border:1px solid var(--line);background:var(--white);
font-size:13px;font-weight:650}
.camp-abas a.ativo{background:var(--navy);color:#fff;border-color:var(--navy)}
.slot-prof{margin:8px 0}.slots{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
a.slot,span.slot{padding:8px 12px;border-radius:10px;border:1px solid var(--navy);color:var(--navy);
font-weight:700;font-size:14px;background:var(--white)}
a.slot:hover{background:var(--navy);color:#fff}
.dia-fechado{padding:12px 18px}
.atend-dias{display:grid;gap:8px;margin:8px 0 12px}
.qtd-rapida{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:6px}
.qtd-rapida form{display:inline-flex;gap:4px;margin:0}
.qtd-rapida button{padding:8px 12px;font-size:14px}
.qtd-rapida .repor-form input{width:5.5rem;margin:0;padding:8px 10px}
.presenca-lote{margin:0 0 10px}
.codigo-grande{font:800 34px/1.1 ui-monospace,Menlo,monospace;letter-spacing:4px;text-align:center;margin:10px 0}
.diag-lista{list-style:none;padding:0;margin:8px 0;display:grid;gap:8px}
.diag-lista li{background:var(--surface,#fff);padding:10px 12px;border-radius:10px;line-height:1.35}
.alerta-acoes{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.alerta-acoes form{margin:0}
.presenca-card{border-left:4px solid var(--accent,#c9a227)}
.presenca-lista,.sinal-lista{list-style:none;margin:10px 0 0;padding:0}
.presenca-lista li,.sinal-lista li{display:flex;gap:10px;justify-content:space-between;align-items:center;
  flex-wrap:wrap;padding:10px 0;border-top:1px solid var(--line,#eee)}
.presenca-lista small,.sinal-lista small{display:block;color:var(--muted)}
.presenca-botoes{display:flex;gap:6px;flex-wrap:wrap}
.sinal-lista li.novo{background:#fff8e1}
.sinal-lista .trecho{margin-top:4px;font-size:.92em;word-break:break-word}
.total{font-size:1.05rem;font-weight:700;margin:4px 0 12px}
.toggle-row{display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;margin:8px 0 12px}
.toggle-row label{display:inline-flex;align-items:center;gap:8px;margin:0;font-size:14px;
  font-weight:650;color:var(--ink)}
.toggle-row input[type=radio],.toggle-row input[type=checkbox]{width:auto;margin:0}
.status-strip{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 16px}
.status-pill{display:inline-flex;align-items:center;gap:6px;padding:7px 12px;border-radius:999px;
  border:1px solid var(--line);background:var(--white);font-size:12px;font-weight:650;color:var(--muted)}
.status-pill.on{border-color:#b9c7de;background:var(--navy-soft);color:var(--navy)}
.status-pill .dot{width:7px;height:7px;border-radius:50%;background:var(--muted)}
.status-pill.on .dot{background:var(--ok)}
.choice-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:8px 0 14px}
.choice-card{position:relative;display:block;margin:0;padding:14px 12px;border:1px solid var(--line);
  border-radius:12px;background:#f8fafc;cursor:pointer;min-height:100%;transition:border-color .15s,background .15s}
.choice-card:hover{border-color:#b9c7de;background:var(--white)}
.choice-card:has(input:checked){border-color:var(--navy);background:var(--navy-soft);
  box-shadow:inset 0 0 0 1px var(--navy)}
.choice-card input{position:absolute;opacity:0;pointer-events:none}
.choice-card strong{display:block;font-size:14px;font-weight:700;color:var(--ink);margin-bottom:4px}
.choice-card span{display:block;font-size:12px;line-height:1.4;color:var(--muted);font-weight:500}
.chip-row{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0 12px}
.chip-row label{display:inline-flex;align-items:center;gap:6px;margin:0;padding:8px 12px;
  border:1px solid var(--line);border-radius:999px;background:var(--white);font-size:13px;
  font-weight:650;color:var(--ink);cursor:pointer}
.chip-row label:has(input:checked){border-color:var(--navy);background:var(--navy);color:#fff}
.chip-row input{width:auto;margin:0;accent-color:var(--navy)}
.auto-sec{scroll-margin-top:16px}
.auto-sec h2{display:flex;align-items:baseline;justify-content:space-between;gap:10px;flex-wrap:wrap}
.auto-sec h2 .tag{font-family:inherit;font-size:11px;font-weight:700;letter-spacing:.06em;
  text-transform:uppercase;color:var(--muted)}
.tom-sugestoes{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 12px}
.tom-sugestoes button{margin:0;padding:8px 12px;font-size:12px;min-height:36px;
  background:var(--white);color:var(--ink);border:1px solid var(--line);font-weight:650}
.tom-sugestoes button:hover{border-color:var(--navy-mid);background:var(--navy-soft)}
.tom-chat{display:grid;gap:10px;margin:14px 0 0;padding:12px;border:1px solid var(--line);
  border-radius:12px;background:#f8fafc;min-width:0;max-height:min(52vh,420px);overflow:auto}
.tom-balao{max-width:min(100%,420px);padding:10px 12px;border-radius:14px;font-size:14px;
  line-height:1.45;word-break:break-word}
.tom-balao.cliente{justify-self:start;background:var(--white);border:1px solid var(--line);
  color:var(--ink);border-bottom-left-radius:4px}
.tom-balao.bot{justify-self:end;background:var(--navy);color:#fff;border-bottom-right-radius:4px}
.tom-meta{margin:8px 0 0;font-size:12px;color:var(--muted)}
.tom-acoes{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px}
.tom-acoes .tom-reiniciar,.tom-chat-foot .tom-reiniciar{margin:0;padding:8px 12px;font-size:12px;
  min-height:36px;background:var(--white);color:var(--ink);border:1px solid var(--line);
  font-weight:650}
.tom-acoes .tom-reiniciar:hover,.tom-chat-foot .tom-reiniciar:hover{border-color:var(--danger);
  color:var(--danger)}
.tom-chat-foot{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;
  gap:8px;margin-top:8px}
.hora-dia{display:grid;grid-template-columns:minmax(72px,1fr) auto auto auto auto;
  gap:8px;align-items:center;padding:8px 0;border-bottom:1px solid var(--line)}
.hora-dia:last-child{border-bottom:0}
.hora-dia .dia-nome{font-weight:650;font-size:13px}
.hora-dia .chk-fechado{display:inline-flex;align-items:center;gap:6px;font-size:12px;
  color:var(--muted);white-space:nowrap}
.hora-dia input[type=time]{width:auto;min-width:7.5rem;margin:0}
.hora-dia .ate{font-size:12px;color:var(--muted)}
@media (max-width:560px){
  .hora-dia{grid-template-columns:1fr 1fr;gap:6px 8px}
  .hora-dia .dia-nome{grid-column:1 / -1}
  .hora-dia .chk-fechado{grid-column:1 / -1}
}
.sticky-save{display:flex;justify-content:flex-end;gap:10px;padding:6px 0 4px}
.sticky-save button{min-width:min(100%,220px)}
.vazio{color:var(--muted);font-size:14px}.ok{color:var(--ok);font-weight:700}
.aviso{color:var(--warn)}.erro{color:var(--danger);font-weight:600}
tr.estoque-baixo td{background:#f8e8e8}
.qr{display:block;margin:18px auto;max-width:300px;width:100%;background:var(--white);
  border:1px solid var(--line);border-radius:12px;padding:10px}
.gcal-frame-wrap{border:1px solid var(--line);border-radius:var(--radius);overflow:hidden;
  background:var(--white);margin:0 0 14px;min-height:420px}
.gcal-frame{display:block;width:100%;height:min(70vh,560px);border:0;background:#fff}
.gcal-mobile-hint{display:none;margin:0 0 14px;padding:14px 16px;border:1px solid var(--line);
  border-radius:var(--radius);background:var(--white)}
.gcal-mobile-hint p{margin:0 0 10px;font-size:14px;line-height:1.45;color:var(--ink)}
.gcal-mobile-hint .vazio{margin:0}
.gcal-semana{display:grid;gap:10px;margin:0 0 14px}
.gcal-dia{border:1px solid var(--line);border-radius:12px;background:var(--white);
  padding:12px 14px;min-width:0}
.gcal-dia .dia-titulo{display:block;font-size:13px;font-weight:700;color:var(--navy);
  margin-bottom:8px}
.gcal-dia ul{list-style:none;margin:0;padding:0;display:grid;gap:8px}
.gcal-dia li{display:grid;gap:2px;min-width:0}
.gcal-dia .hora{font-size:12px;font-weight:650;color:var(--navy-mid)}
.gcal-dia .titulo{font-size:14px;font-weight:650;color:var(--ink);word-break:break-word}
.gcal-dia .vazio{margin:0;font-size:13px}
.reg-lista{list-style:none;margin:0;padding:0;display:grid;gap:10px}
.reg-lista li{display:grid;gap:4px;padding:12px;border:1px solid var(--line);
  border-radius:12px;background:#f8fafc;min-width:0}
.reg-lista .topo{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;
  gap:6px 10px}
.reg-lista .quando{font-size:12px;font-weight:650;color:var(--navy-mid)}
.reg-selo{display:inline-block;font-size:11px;font-weight:700;letter-spacing:.03em;
  text-transform:uppercase;padding:4px 8px;border-radius:999px;border:1px solid var(--line)}
.reg-selo.atendido{background:#e8f5ee;border-color:#b7dcc8;color:#1f6b3a}
.reg-selo.falta{background:#f8e8e8;border-color:#e2b6b6;color:#8a2f2f}
.reg-selo.cancelou{background:#f3f0ea;border-color:#ddd3c3;color:#6b5b3e}
.reg-lista .titulo{font-size:15px;font-weight:650;color:var(--ink);word-break:break-word}
.reg-lista .meta{font-size:13px;color:var(--muted);word-break:break-word}
.gcal-lista{list-style:none;margin:0;padding:0}
.gcal-lista li{padding:12px 0;border-bottom:1px solid var(--line)}
.gcal-lista li:last-child{border-bottom:0}
.gcal-lista .quando{display:block;font-size:12px;font-weight:650;color:var(--navy-mid);
  margin-bottom:4px}
.gcal-lista .titulo{font-size:15px;font-weight:650;color:var(--ink)}
.gcal-lista .local{display:block;font-size:12px;color:var(--muted);margin-top:2px}
.gcal-acoes{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:12px 0 0}
details.setup-google{margin-bottom:14px;border:1px solid var(--line);border-radius:var(--radius);
  background:var(--white);padding:12px 16px}
details.setup-google summary{cursor:pointer;font-weight:650;color:var(--ink);font-size:14px}
details.setup-google[open] summary{margin-bottom:10px}
.passos{line-height:1.65;padding-left:1.2rem;color:var(--ink)}
.text-link{color:var(--navy-mid);font-weight:650;font-size:13px}
.text-link:hover{text-decoration:underline}
/* Campos lado a lado só em tela larga; no celular empilha (senão Data/Hora tortos). */
.form-row{display:grid;grid-template-columns:1fr;gap:12px;align-items:start;min-width:0}
.form-row > *{min-width:0;margin:0;display:grid;gap:6px}
.form-row label{margin:0}
.form-row input,.form-row select,.form-row textarea{width:100%;margin:0;min-width:0}
.form-row button{width:100%;margin:0}
.stack-form{display:grid;gap:14px;min-width:0}
.stack-form > .vazio,.stack-form > .ok,.stack-form > .erro,.stack-form > .aviso{margin:0}
.alert-panel{background:var(--warn-soft);border-color:#ead3bb;color:var(--warn)}
@media(min-width:640px){
  .form-row{grid-template-columns:1fr 1fr}
  .form-row button{width:auto;justify-self:start}
}
@media(max-width:760px){
  .period-label{flex-wrap:wrap;text-align:center}
  /* Safari/iOS bloqueia cookie do Google no iframe · some o quadro e manda abrir no app. */
  .gcal-frame-wrap{display:none}
  .gcal-mobile-hint{display:block}
}
@media(max-width:560px){
  .shell{padding-left:12px;padding-right:12px}
  .card,.panel{padding:14px 12px}
  .toolbar form{flex:1 1 100%}
  .nav-bottom{gap:4px;padding-left:8px;padding-right:8px}
  .nav-bottom a{font-size:12px;padding:10px 4px}
  .gcal-desktop-note{display:none}
}
/* Auth (login) */
body.login-body{margin:0;min-height:100vh;background:#071536;color:#fff}
body.login-body .shell,body.login-body .topline,body.login-body .nav-bar,
body.login-body .nav-bottom,body.login-body .owner-chip{display:none !important}
/* Páginas públicas (privacidade/termos): NÃO herdam texto branco do login */
body.legal-body{margin:0;min-height:100vh;background:var(--paper);color:var(--ink)}
body.legal-body .legal-shell{max-width:760px;margin:0 auto;padding:28px 16px 56px}
body.legal-body .card{color:var(--ink)}
body.legal-body .card p,body.legal-body .card li{margin:0 0 12px;font-size:15px;line-height:1.6}
body.legal-body .card h3{margin:22px 0 8px;font-size:17px;color:var(--navy)}
body.legal-body .card ul{margin:0 0 12px;padding-left:1.2rem}
.auth-stage{min-height:100vh;min-height:100dvh;display:grid;grid-template-columns:1.05fr 1fr}
.auth-hero{position:relative;overflow:hidden;padding:clamp(28px,5vw,56px);
  display:flex;flex-direction:column;justify-content:space-between;gap:28px;
  background:
    radial-gradient(900px 520px at 0% 0%,#1a3a7a 0%,transparent 55%),
    radial-gradient(700px 420px at 100% 100%,#0e2a5c 0%,transparent 50%),
    linear-gradient(160deg,#071536 0%,#0b1f4a 48%,#12284f 100%);
  color:#f3f6fb}
.auth-hero::before{content:"";position:absolute;inset:0;pointer-events:none;opacity:.35;
  background:
    repeating-linear-gradient(-18deg,transparent 0 14px,rgba(255,255,255,.03) 14px 15px)}
.auth-hero > *{position:relative;z-index:1}
.auth-kicker{font-size:11px;font-weight:700;letter-spacing:.2em;text-transform:uppercase;
  color:#9db0d0}
.auth-brand{margin:22px 0 18px;max-width:min(460px,100%);position:relative}
.auth-brand::before{content:"";position:absolute;left:8%;right:8%;top:18%;bottom:8%;
  background:radial-gradient(ellipse at center,rgba(120,160,220,.22),transparent 68%);
  pointer-events:none;z-index:0}
.auth-logo{position:relative;z-index:1;display:block;width:min(460px,100%);height:auto;
  background:transparent;padding:0}
.auth-tag{font-size:clamp(15px,2vw,18px);line-height:1.45;color:#c5d0e6;max-width:28ch}
.auth-foot{font-size:13px;color:#8fa3c4;line-height:1.45;max-width:32ch}
.auth-panel{background:#eef1f5;color:var(--ink);display:flex;align-items:center;
  justify-content:center;padding:clamp(20px,4vw,48px);
  background-image:
    radial-gradient(700px 380px at 100% 0%,#d5deec 0%,transparent 55%),
    linear-gradient(180deg,#eef1f5,#e8ebf0)}
.auth-form{width:100%;max-width:420px}
.auth-form .eyebrow{display:block;font-size:10px;font-weight:700;letter-spacing:.16em;
  color:var(--muted);margin-bottom:10px}
.auth-form h1{font-size:clamp(28px,4vw,36px);margin-bottom:8px;color:var(--navy);
  font-family:Georgia,"Iowan Old Style",serif;letter-spacing:-.03em}
.auth-form .lead{color:var(--muted);font-size:14px;line-height:1.5;margin-bottom:20px}
.auth-form .hint{margin:16px 0 0;font-size:.85rem;color:var(--muted);line-height:1.45}
.auth-form .hint a,.auth-switch a{color:var(--navy-mid);font-weight:700}
.auth-form .hint a:hover,.auth-switch a:hover{text-decoration:underline}
.auth-switch{margin-top:18px;padding-top:16px;border-top:1px solid var(--line);
  font-size:14px;color:var(--muted);line-height:1.45}
.auth-alert{margin:0 0 14px;padding:12px 14px;border-radius:12px;font-size:14px;line-height:1.4}
.auth-alert.erro{background:#f8e8e8;color:var(--danger);border:1px solid #e7c8c8}
.auth-alert.ok{background:#e7f3eb;color:var(--ok);border:1px solid #c5dfd0}
.field{display:grid;gap:6px;margin-bottom:12px}
.field label{margin:0;font-size:12px;font-weight:650;color:var(--muted)}
.field input{margin:0}
.field-row{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.pass-wrap{position:relative}
.pass-wrap input{padding-right:84px;width:100%;box-sizing:border-box}
.pass-toggle{position:absolute;right:6px;top:50%;transform:translateY(-50%);
  background:transparent;color:var(--navy-mid);border:0;padding:8px 10px;font-size:12px;
  font-weight:700;min-height:auto;border-radius:8px;cursor:pointer}
.pass-toggle:hover{background:#e4e8ef;color:var(--ink)}
.form-row .pass-wrap{margin:0}
.auth-actions{display:grid;gap:10px;margin-top:8px}
.auth-actions .ghost{background:transparent;color:var(--navy);border:1px solid var(--line)}
.auth-actions .ghost:hover{background:#e4e8ef}
@media(max-width:860px){
  .auth-stage{grid-template-columns:1fr}
  .auth-hero{min-height:34vh;padding:24px 20px 28px;justify-content:flex-end}
  .auth-brand{margin:12px 0 10px}
  .auth-logo{width:min(300px,88vw)}
  .auth-foot{display:none}
  .auth-panel{padding:24px 18px calc(28px + env(safe-area-inset-bottom,0px))}
  .field-row{grid-template-columns:1fr}
}
@media(prefers-reduced-motion:no-preference){
  .auth-brand{animation:auth-rise .7s ease-out both}
  .auth-tag{animation:auth-rise .7s .08s ease-out both}
  .auth-form{animation:auth-rise .55s .12s ease-out both}
}
@keyframes auth-rise{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}
@media(max-width:760px){
  .brand-name span{display:none}
  .brand-name{font-size:17px;white-space:normal;display:-webkit-box;-webkit-line-clamp:2;
    -webkit-box-orient:vertical;line-height:1.15}
  .card,.panel{padding:14px}
  td,th{padding:8px 6px;font-size:.9rem}
  .shell{padding:12px 12px calc(96px + env(safe-area-inset-bottom,0px))}
  .topline{margin:0 -12px 14px;padding:8px 12px;border-bottom:1px solid var(--line)}
  input,select,textarea,button{font-size:16px}
  .nav-bottom{padding-left:max(12px,env(safe-area-inset-left,0px));
    padding-right:max(12px,env(safe-area-inset-right,0px))}
  .nav-bottom a{font-size:11px;padding:10px 2px}
  .install-tip{display:block}
}
@keyframes nav-in{from{transform:translateX(12px);opacity:.6}to{transform:none;opacity:1}}
@supports(padding:max(0px)){
  body{padding-left:env(safe-area-inset-left,0px);padding-right:env(safe-area-inset-right,0px)}
}
"""


def _brl(valor) -> str:
    return db.brl(valor)


def _me(txt) -> str:
    """Texto-guia da automação como vai sair (segue a personalidade se não foi mexido)."""
    return autonomia.modelo_efetivo(txt or "")


def _js(txt) -> str:
    """Texto seguro dentro de onclick="...": nome com apóstrofo não quebra o botão."""
    import json as _json
    return e(_json.dumps(str(txt or ""), ensure_ascii=False))


def _tel_bonito(tel: str) -> str:
    """5575999990000 → (75) 99999-0000. Número fora do padrão fica como veio."""
    d = re.sub(r"\D", "", tel or "")
    if d.startswith("55") and len(d) in (12, 13):
        d = d[2:]
    if len(d) == 11:
        return f"({d[:2]}) {d[2:7]}-{d[7:]}"
    if len(d) == 10:
        return f"({d[:2]}) {d[2:6]}-{d[6:]}"
    return tel or ""


class IrParaAdmin(Exception):
    """Admin abriu uma página de dono: manda para /admin."""


def _caminho_segredo_painel() -> Path:
    """Arquivo ao lado do SQLite · HMAC sem reutilizar senha do .env."""
    banco = (db.CAMINHO_BANCO or "barbearia.db").strip() or "barbearia.db"
    if banco == ":memory:":
        return Path(".painel_secret")
    return Path(banco).expanduser().resolve().parent / ".painel_secret"


def _segredo_persistido() -> str:
    """Gera/lê segredo local se PAINEL_SECRET não estiver no ambiente."""
    caminho = _caminho_segredo_painel()
    try:
        if caminho.is_file():
            lido = caminho.read_text(encoding="utf-8").strip()
            if len(lido) >= 24:
                return lido
        caminho.parent.mkdir(parents=True, exist_ok=True)
        novo = secrets.token_urlsafe(48)
        caminho.write_text(novo + "\n", encoding="utf-8")
        with contextlib.suppress(OSError):
            caminho.chmod(0o600)
        return novo
    except OSError:
        # Último recurso efêmero (processo): melhor que assinar com a senha do login.
        return secrets.token_urlsafe(48)


def _segredo() -> bytes:
    # Nunca HMAC com PAINEL_SENHA: dump do DB + senha do .env forjava cookie
    # de qualquer usuário (dono/barbeiro/admin) sem saber a senha dele.
    dedicado = (os.getenv("PAINEL_SECRET") or "").strip()
    if len(dedicado) < 16:
        dedicado = _segredo_persistido()
    return hashlib.sha256(f"barbearia-painel|{dedicado}".encode()).digest()


def _assinar(dados: str) -> str:
    return hmac.new(_segredo(), dados.encode(), hashlib.sha256).hexdigest()


def _fp_senha(senha_hash: str | None) -> str:
    """Curto fingerprint do hash · troca de senha invalida o cookie."""
    bruto = (senha_hash or "").strip()
    if not bruto:
        return ""
    return hashlib.sha256(bruto.encode()).hexdigest()[:16]


def _token_sessao(user: dict[str, Any]) -> str:
    sid = user.get("salao_id")
    fp = _fp_senha(user.get("senha_hash") or contas.senha_hash_de(user["username"]))
    dados = (
        f"{user['username']}|{user['papel']}|{'' if sid is None else int(sid)}"
        f"|{int(time.time())}|{fp}"
    )
    return f"{dados}.{_assinar(dados)}"


def _usuario_da_sessao(token: str | None) -> dict[str, Any] | None:
    """Valida assinatura e validade do cookie e confere o usuário no banco (ativo, papel, salão)."""
    if not token or "." not in token:
        return None
    dados, sig = token.rsplit(".", 1)
    if not secrets.compare_digest(sig, _assinar(dados)):
        return None
    partes = dados.rsplit("|", 4)
    if len(partes) != 5:
        return None
    username, papel, sid_txt, ts, fp = partes
    try:
        if int(time.time()) - int(ts) >= SESSAO_DIAS * 86400:
            return None
        sid = int(sid_txt) if sid_txt else None
    except ValueError:
        return None
    atual = contas.obter_usuario(username)
    if not atual or not atual["ativo"] or atual["papel"] != papel or atual["salao_id"] != sid:
        return None
    if not secrets.compare_digest(fp, _fp_senha(contas.senha_hash_de(username))):
        return None
    return {"username": username, "papel": papel, "salao_id": sid}


def _sessao(request: Request) -> dict[str, Any]:
    if not (os.getenv("PAINEL_SENHA") or os.getenv("ADMIN_SENHA")):
        raise HTTPException(503, "Defina PAINEL_SENHA (e ADMIN_SENHA para o admin) no .env.")
    user = _usuario_da_sessao(request.cookies.get(COOKIE_SESSAO))
    if not user:
        raise PrecisaLogin()
    return user


# async: o salão definido aqui precisa valer para a rota (sync roda numa cópia deste contexto)
async def autenticar(request: Request) -> dict[str, Any]:
    """Painel do salão: dono ou barbeiro. Admin vai para /admin."""
    user = _sessao(request)
    if user["papel"] not in ("dono", "barbeiro"):
        raise IrParaAdmin()
    if not user["salao_id"]:
        raise HTTPException(403, "Conta sem salão vinculado.")
    tenancy.definir_salao(int(user["salao_id"]))
    atual = contas.obter_usuario(user["username"]) or {}
    user["barbeiro_nome"] = atual.get("barbeiro_nome")
    _usuario_req.set(user)
    return user


def _exigir_dono(user: dict[str, Any]) -> None:
    if user.get("papel") != "dono":
        raise HTTPException(403, "Só o dono do salão pode fazer isso.")


def _barbeiro_fixo(user: dict[str, Any]) -> str | None:
    """Nome do profissional ligado à conta; None se for dono."""
    if user.get("papel") != "barbeiro":
        return None
    fixo = (user.get("barbeiro_nome") or "").strip()
    if not fixo:
        raise HTTPException(403, "Conta de barbeiro sem profissional ligado.")
    return fixo


def _agendamento_permitido(user: dict[str, Any], ag_id: int) -> dict[str, Any] | None:
    """Dono: qualquer do salão. Barbeiro: só os do próprio nome."""
    ag = agenda.obter_agendamento(ag_id)
    if not ag:
        return None
    fixo = _barbeiro_fixo(user)
    if fixo and (ag.get("barbeiro") or "").strip() != fixo:
        raise HTTPException(403, "Só o dono ou o próprio profissional pode alterar este horário.")
    return ag


async def autenticar_dono(request: Request) -> dict[str, Any]:
    user = await autenticar(request)
    _exigir_dono(user)
    return user


async def autenticar_admin(request: Request) -> dict[str, Any]:
    user = _sessao(request)
    if user["papel"] != "admin":
        raise HTTPException(403, "Só o admin pode acessar esta área.")
    tenancy.definir_salao(None)
    return user


async def autenticar_dono_ou_admin(request: Request) -> dict[str, Any]:
    """Rotas úteis nos dois painéis (ex.: consulta de CEP)."""
    user = _sessao(request)
    if user["papel"] == "admin":
        tenancy.definir_salao(None)
        return user
    return await autenticar_dono(request)


def _csrf_isento(path: str) -> bool:
    if path in _CSRF_ISENTO_EXATOS:
        return True
    return any(path.startswith(p) for p in _CSRF_ISENTO_PREFIXOS)


def _csrf_token_request(request: Request) -> str:
    atual = (request.cookies.get(COOKIE_CSRF) or "").strip()
    return atual if len(atual) >= 16 else secrets.token_urlsafe(32)


def _csrf_origem_ok(request: Request) -> bool:
    """Mesmo host em Origin/Referer (defesa extra além do token)."""
    host = (request.headers.get("host") or "").split(",")[0].strip().lower()
    if not host:
        return False
    for hdr in ("origin", "referer"):
        bruto = (request.headers.get(hdr) or "").strip()
        if not bruto:
            continue
        try:
            from urllib.parse import urlparse
            netloc = urlparse(bruto).netloc.lower()
        except Exception:  # noqa: BLE001
            return False
        return netloc == host
    return True  # TestClient / clientes sem Origin: cai no token


def _gravar_csrf_cookie(resp: Response, request: Request, token: str) -> None:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http")
    proto = proto.split(",")[0].strip()
    resp.set_cookie(
        COOKIE_CSRF, token,
        httponly=True, samesite="lax", secure=(proto == "https"),
        max_age=SESSAO_DIAS * 86400, path="/",
    )


def _form_urlencoded_get(body: bytes, chave: str) -> str:
    """Lê um campo de application/x-www-form-urlencoded sem consumir o Request."""
    from urllib.parse import parse_qs
    try:
        vals = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    except Exception:  # noqa: BLE001
        return ""
    achados = vals.get(chave) or []
    return (achados[0] if achados else "").strip()


@app.middleware("http")
async def _guardar_caminho(request: Request, call_next):
    token_path = _caminho_req.set(request.url.path)
    csrf = _csrf_token_request(request)
    token_csrf = _csrf_req.set(csrf)
    try:
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and not _csrf_isento(request.url.path):
            if not _csrf_origem_ok(request):
                resp = pagina(
                    "Bloqueado",
                    '<div class=card><p class=erro>Requisição bloqueada (origem).</p>'
                    '<p><a class=text-link href=/>Voltar à Agenda</a></p></div>',
                    logado=False,
                )
                resp.status_code = 403
                _gravar_csrf_cookie(resp, request, csrf)
                return resp
            # Lê o body uma vez e devolve o mesmo bytes ao FastAPI (Form(...) quebra
            # se o middleware só chama request.form() sem repor o receive).
            try:
                tamanho = int(request.headers.get("content-length") or 0)
            except ValueError:
                tamanho = 0
            if tamanho > 6 * 1024 * 1024:  # logo tem teto de 2 MB; nada legítimo passa disso
                return Response("Envio grande demais.", status_code=413)
            body = await request.body()
            enviado = (request.headers.get("x-csrf-token") or "").strip()
            if not enviado:
                ctype = (request.headers.get("content-type") or "").lower()
                if "application/x-www-form-urlencoded" in ctype:
                    enviado = _form_urlencoded_get(body, "csrf_token")
                elif "multipart/form-data" in ctype:
                    # fallback raro: formulários do painel são urlencoded
                    form = await request.form()
                    enviado = (form.get("csrf_token") or "").strip()
            cookie = (request.cookies.get(COOKIE_CSRF) or "").strip()
            if not cookie or not enviado or not secrets.compare_digest(cookie, enviado):
                resp = pagina(
                    "Sessão",
                    '<div class=card><p class=erro>Sessão expirou ou formulário inválido. '
                    'Atualize a página e tente de novo.</p>'
                    '<p><a class=text-link href=/>Atualizar Agenda</a> · '
                    '<a class=text-link href=/login>Entrar de novo</a></p></div>',
                    logado=False,
                )
                resp.status_code = 403
                _gravar_csrf_cookie(resp, request, csrf)
                return resp

            async def receive():
                return {"type": "http.request", "body": body, "more_body": False}

            request = Request(request.scope, receive)
        resp = await call_next(request)
        if isinstance(resp, Response):
            # renova / define o cookie CSRF (mesmo valor da página)
            _gravar_csrf_cookie(resp, request, csrf)
        return resp
    finally:
        _caminho_req.reset(token_path)
        _csrf_req.reset(token_csrf)


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    caminho = _STATIC_DIR / "sw.js"
    if not caminho.is_file():
        raise HTTPException(404, "Service worker não encontrado.")
    return FileResponse(
        caminho,
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
    )


@app.exception_handler(PrecisaLogin)
def precisa_login(request: Request, _exc: PrecisaLogin):
    nxt = request.url.path
    if request.url.query:
        nxt = f"{nxt}?{request.url.query}"
    return RedirectResponse(f"/login?next={quote(nxt, safe='/')}", status_code=303)


@app.exception_handler(IrParaAdmin)
def ir_para_admin(_request: Request, _exc: IrParaAdmin):
    return RedirectResponse("/admin", status_code=303)


@app.exception_handler(agenda.ErroAgenda)
def erro_agenda(_request, exc: agenda.ErroAgenda):
    return pagina("Erro", f"<div class=card><p>⚠️ {e(str(exc))}</p><a href=/>Voltar</a></div>")


def _sinalizacoes_novas() -> int:
    try:
        if tenancy.salao_id(obrigatorio=False) is None:
            return 0
        return db.contar_sinalizacoes_novas()
    except Exception:  # noqa: BLE001
        return 0


def _link_nav(href: str, rotulo: str, caminho: str, *, sair: bool = False) -> str:
    classes = []
    if sair:
        classes.append("sair")
    ativo = caminho == href or (href != "/" and caminho.startswith(href + "/"))
    if ativo:
        classes.append("ativo")
    cls = f' class="{" ".join(classes)}"' if classes else ""
    aria = ' aria-current="page"' if ativo else ""
    return f'<a href="{href}"{cls}{aria}>{e(rotulo)}</a>'


def _montar_nav(*, admin: bool, caminho: str, papel: str = "dono") -> tuple[str, str, str]:
    if admin:
        atalhos = [
            _link_nav("/admin", "Salões", caminho),
            _link_nav("/admin/usuarios", "Usuários", caminho),
        ]
        menu = [
            '<span class="nav-grupo">Admin</span>',
            _link_nav("/admin", "Salões", caminho),
            _link_nav("/admin/usuarios", "Usuários", caminho),
            _link_nav("/sair", "Sair", caminho, sair=True),
        ]
        label = "Administração"
    elif papel == "barbeiro":
        atalhos = [
            _link_nav("/", "Agenda", caminho),
            _link_nav("/bloqueios", "Folgas", caminho),
            _link_nav("/sair", "Sair", caminho, sair=True),
        ]
        menu = [
            '<span class="nav-grupo">Meu dia</span>',
            _link_nav("/", "Agenda", caminho),
            _link_nav("/bloqueios", "Folgas e ausências", caminho),
            _link_nav("/sair", "Sair", caminho, sair=True),
        ]
        label = "Menu do barbeiro"
    else:
        # Barra de baixo: atalhos do dia a dia (legível no PWA / executável)
        atalhos = [
            _link_nav("/", "Agenda", caminho),
            _link_nav("/estoque", "Estoque", caminho),
            _link_nav("/whatsapp", "WhatsApp", caminho),
            _link_nav("/salao", "Perfil", caminho),
        ]
        menu = [
            '<span class="nav-grupo">Dia a dia</span>',
            _link_nav("/", "Agenda", caminho),
            _link_nav("/bloqueios", "Folgas e ausências", caminho),
            _link_nav("/registro", "Registro", caminho),
            _link_nav("/avaliacoes", "Avaliações", caminho),
            '<span class="nav-grupo">Casa</span>',
            _link_nav("/profissionais", "Barbeiros", caminho),
            _link_nav("/servicos", "Serviços", caminho),
            _link_nav("/estoque", "Estoque", caminho),
            _link_nav("/faturamento", "Faturamento", caminho),
            _link_nav("/despesas", "Despesas", caminho),
            '<span class="nav-grupo">Conexões</span>',
            _link_nav("/integracoes", "Agenda Google", caminho),
            _link_nav("/whatsapp", "WhatsApp", caminho),
            _link_nav("/sem-chat", "Sem chat", caminho),
            '<span class="nav-grupo">Autonomia</span>',
            _link_nav("/configuracoes", "Automações", caminho),
            _link_nav("/respostas", "Respostas prontas", caminho),
            _link_nav(
                "/sinalizadas",
                "Alertas do bot" + (f" ({_n_sinal})" if (_n_sinal := _sinalizacoes_novas()) else ""),
                caminho,
            ),
            _link_nav(
                "/resgate",
                "Resgate de clientes" + (f" ({_n_par})" if (_n_par := len(_paradas_lista())) else "")
                + (" · ligado" if _resgate_ligado() else " · desligado"),
                caminho,
            ),
            _link_nav(
                "/campanhas", "Campanhas" + (" · ligado" if _campanhas_ligado() else " · desligado"), caminho,
            ),
            _link_nav("/clientes-sumidos", "Clientes sumidos", caminho),
            _link_nav("/diagnostico", "Por que o bot não respondeu?", caminho),
            *(
                [_link_nav("/clube", "Clube", caminho)]
                if (
                    tenancy.salao_id(obrigatorio=False) is not None
                    and autonomia.clube().get("ativo")
                ) else []
            ),
            '<span class="nav-grupo">Conta</span>',
            _link_nav("/salao", "Perfil", caminho),
            _link_nav("/sair", "Sair", caminho, sair=True),
        ]
        label = "Menu do salão"
    barra = """
<div class="nav-bar">
  <button type="button" class="nav-toggle" id="nav-toggle" aria-expanded="false"
    aria-controls="nav-principal">
    <span class="bars" aria-hidden="true"><i></i><i></i><i></i></span>
    Menu
  </button>
</div>"""
    baixo = (
        f'<nav class="nav-bottom" aria-label="Atalhos">{"".join(atalhos)}</nav>'
    )
    portal = f"""
<button type="button" class="nav-backdrop" id="nav-backdrop" aria-label="Fechar menu" hidden></button>
<nav class="nav-drawer" id="nav-principal" aria-label="{label}" hidden>
  {"".join(menu)}
</nav>"""
    return barra, baixo, portal


def pagina(titulo: str, corpo: str, *, refresh: int | None = None, logado: bool = True,
           admin: bool = False, publico: bool = False, salao_publico: str | None = None) -> HTMLResponse:
    meta = f'<meta http-equiv="refresh" content="{refresh}">' if refresh else ""
    caminho = _caminho_req.get()
    user = _usuario_req.get()
    papel = (user or {}).get("papel") or ("admin" if admin else "dono")
    if logado and not publico:
        nav_barra, nav_baixo, nav_portal = _montar_nav(
            admin=admin, caminho=caminho, papel=papel,
        )
    else:
        nav_barra = nav_baixo = nav_portal = ""
    tip = ""
    if logado and not admin and not publico and papel == "dono":
        tip = """<div class="install-tip" id="install-tip" hidden>
<strong>Instalar no celular.</strong>
No iPhone: Compartilhar → Adicionar à Tela de Início.
No Android: menu ⋮ → Instalar app / Adicionar à tela inicial.
<button type="button" id="install-btn" hidden>Instalar Agendbarber</button>
</div>"""
    logo_url = None
    inicial_salao = ""
    sub = config.NOME_APP
    if salao_publico:
        salao = salao_publico
        sub = "Agenda online"
        chip = (salao or "S")[:1].upper()
        logo_url = db.url_logo_salao()
        inicial_salao = chip
    elif admin:
        salao = "Administração"
        chip = "A"
    elif logado and not publico and tenancy.salao_id(obrigatorio=False) is not None:
        salao = db.nome_salao()
        logo_url = db.url_logo_salao()
        if papel == "barbeiro":
            nome_b = (user or {}).get("barbeiro_nome") or "Barbeiro"
            chip = nome_b[:1].upper()
            sub = f"{nome_b} · {config.NOME_APP}"
        else:
            chip = (salao or "D")[:1].upper()
        inicial_salao = (salao or "S")[:1].upper()
    else:
        salao = "Painel do salão"
        chip = "·"
    # Cabeçalho com a cara do salão: logo + nome dele; o Agendbarber fica discreto embaixo
    marca = (
        f'<span class="brand-mark salao"><img src="{e(logo_url)}" width="44" height="44" '
        f'alt="Logo {e(salao)}"></span>'
        if logo_url else
        f'<span class="brand-mark salao inicial" aria-hidden="true">{e(inicial_salao)}</span>'
        if inicial_salao else
        '<span class="brand-mark" aria-hidden="true">'
        '<img src="/static/logo-agendbarber.png" width="40" height="40" alt=""></span>'
    )
    chip_html = f'<div class="owner-chip" aria-label="Conta">{e(chip)}</div>'
    if publico:
        body_cls = "legal-body"
    elif not logado:
        body_cls = "login-body"
    else:
        body_cls = ""
    script = """
<script>
(function(){
  var body=document.body, toggle=document.getElementById('nav-toggle'),
      drawer=document.getElementById('nav-principal'),
      back=document.getElementById('nav-backdrop'), tip=document.getElementById('install-tip'),
      btn=document.getElementById('install-btn'), deferred=null;
  function fechar(){
    body.classList.remove('nav-aberta');
    if(toggle) toggle.setAttribute('aria-expanded','false');
    if(drawer){ drawer.hidden=true; }
    if(back){ back.hidden=true; }
  }
  function abrir(){
    body.classList.add('nav-aberta');
    if(toggle) toggle.setAttribute('aria-expanded','true');
    if(drawer){ drawer.hidden=false; }
    if(back){ back.hidden=false; }
  }
  if(toggle){toggle.addEventListener('click',function(){
    if(body.classList.contains('nav-aberta')) fechar(); else abrir();
  });}
  if(back) back.addEventListener('click', fechar);
  document.addEventListener('click', function(ev){
    document.querySelectorAll('details.mais-acoes[open]').forEach(function(dt){
      if(!dt.contains(ev.target)) dt.removeAttribute('open');
    });
  });
  document.addEventListener('keydown', function(ev){ if(ev.key==='Escape') fechar(); });
  document.querySelectorAll('[data-pass-toggle]').forEach(function(btn){
    btn.addEventListener('click', function(){
      var id=btn.getAttribute('data-pass-toggle');
      var input=document.getElementById(id);
      if(!input) return;
      var show=input.type==='password';
      input.type=show?'text':'password';
      btn.textContent=show?'Ocultar':'Mostrar';
      btn.setAttribute('aria-pressed', show?'true':'false');
    });
  });
  if('serviceWorker' in navigator){
    navigator.serviceWorker.register('/sw.js',{scope:'/'}).catch(function(){});
  }
  window.addEventListener('beforeinstallprompt', function(ev){
    ev.preventDefault(); deferred=ev;
    if(tip) tip.hidden=false;
    if(btn){ btn.hidden=false; btn.onclick=function(){
      deferred.prompt(); deferred.userChoice.finally(function(){ deferred=null; btn.hidden=true; });
    };}
  });
  var ua=navigator.userAgent||'';
  var ios=/iPad|iPhone|iPod/.test(ua) || (navigator.platform==='MacIntel' && navigator.maxTouchPoints>1);
  var standalone=window.matchMedia('(display-mode: standalone)').matches || navigator.standalone;
  if(tip && !standalone && (ios || /Android/i.test(ua))) tip.hidden=false;
  if(standalone && tip) tip.hidden=true;
  var csrfMeta=document.querySelector('meta[name="csrf-token"]');
  var csrfTok=csrfMeta ? csrfMeta.getAttribute('content') : '';
  function injetarCsrf(form){
    if(!form || !csrfTok) return;
    if((form.getAttribute('method')||'get').toLowerCase()!=='post') return;
    if(form.querySelector('input[name="csrf_token"]')) return;
    var i=document.createElement('input');
    i.type='hidden'; i.name='csrf_token'; i.value=csrfTok;
    form.appendChild(i);
  }
  function modoHorarios(){
    var m = document.querySelector('input[name=modo_horarios]:checked');
    var manual = m && m.value === 'manual';
    var bi = document.getElementById('bloco-intervalo'), bm = document.getElementById('bloco-manual');
    if(bi) bi.style.display = manual ? 'none' : '';
    if(bm) bm.style.display = manual ? '' : 'none';
  }
  document.querySelectorAll('input[name=modo_horarios]').forEach(function(r){
    r.addEventListener('change', modoHorarios); });
  modoHorarios();
  var taMan = document.getElementById('horarios_manuais');
  if(taMan){ taMan.addEventListener('input', function(){
    var achados = {}, re = /(^|[^0-9])([01]?[0-9]|2[0-3])\\s*(?:[:hH.]\\s*([0-5][0-9]))?(?![0-9])/g, x;
    while((x = re.exec(taMan.value))){ var h=('0'+x[2]).slice(-2), mi=x[3]||'00'; achados[h+':'+mi]=1; }
    var lista = Object.keys(achados).sort();
    var p = document.getElementById('prev-manual');
    if(p) p.textContent = lista.length ? (lista.length + ' horário(s): ' + lista.join(', ')) :
      'Quadro em branco: escreva os horários e salve.';
  }); }
  var selIv = document.getElementById('intervalo_agenda');
  if(selIv){ selIv.addEventListener('change', function(){
    var m = parseInt(selIv.value, 10), t = 8*60, out = [];
    for(var k=0;k<5;k++){ var h=Math.floor(t/60), mi=t%60;
      out.push((h<10?'0':'')+h+':'+(mi<10?'0':'')+mi); t+=m; }
    var p = document.getElementById('prev-intervalo');
    if(p) p.firstChild && (p.childNodes[0].nodeValue = 'Ex.: ' + out.join(', ') + '… ');
  }); }
  document.addEventListener('click', function(ev){
    var b = ev.target.closest && ev.target.closest('.abrir-edicao');
    if(!b) return;
    var d = document.getElementById(b.getAttribute('data-alvo'));
    if(d){ d.open = true; d.scrollIntoView({behavior:'smooth', block:'center'});
      var box = d.closest('.mais-acoes'); if(box) box.open = false; }
  });
  document.querySelectorAll('form').forEach(injetarCsrf);
  document.addEventListener('submit', function(ev){
    if(ev.target && ev.target.tagName==='FORM') injetarCsrf(ev.target);
  }, true);
})();
</script>"""
    csrf_meta = ""
    csrf_val = _csrf_req.get()
    if csrf_val:
        csrf_meta = f'<meta name="csrf-token" content="{e(csrf_val)}">'
    head = f"""<!doctype html><html lang="pt-br"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">{meta}
{csrf_meta}
<meta name="theme-color" content="#0b1f4a">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="{e(config.NOME_APP)}">
<meta name="mobile-web-app-capable" content="yes">
<meta name="application-name" content="{e(config.NOME_APP)}">
<meta name="msapplication-TileColor" content="#0b1f4a">
<meta name="msapplication-TileImage" content="/static/icons/icon-192-maskable.png">
<meta property="og:title" content="{e(config.NOME_APP)}">
<meta property="og:description" content="Painel do salão: agenda, estoque e WhatsApp">
<meta property="og:image" content="/static/capa-agendbarber.png">
<meta property="og:type" content="website">
<link rel="manifest" href="/static/manifest.webmanifest">
<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png">
<link rel="icon" href="/static/favicon.ico" sizes="any">
<link rel="icon" type="image/png" sizes="32x32" href="/static/icons/favicon-32.png">
<link rel="icon" type="image/png" sizes="192x192" href="/static/icons/icon-192.png">
<link rel="icon" type="image/png" sizes="512x512" href="/static/icons/icon-512.png">
<title>{e(titulo)} · {e(config.NOME_APP)}</title>
<style>{ESTILO}</style></head>"""
    if not logado or publico:
        if publico:
            corpo = f'<div class="legal-shell">{corpo}</div>'
        return HTMLResponse(f"""{head}<body class="{body_cls}">
{corpo}
{script}
</body></html>""")
    return HTMLResponse(f"""{head}<body class="{body_cls}">
<div class="shell">
  <header class="topline">
    <a class="brand" href="{'/admin' if admin else '/'}" aria-label="Voltar ao início">
      {marca}
      <div class="brand-txt"><div class="brand-name">{e(salao)}</div>
        <div class="brand-sub">{e(sub)}</div></div>
    </a>
    <div class="top-actions">
      {chip_html}
      {nav_barra}
    </div>
  </header>
  {tip}
  <main>{corpo}</main>
</div>
{nav_baixo}
{nav_portal}
{script}
</body></html>""")


def _status_whatsapp(instance: str | None = None) -> dict:
    try:
        return evo.status_para_painel(instance or contas.instance_evolution())
    except Exception as exc:  # noqa: BLE001
        return {"conectado": False, "temQr": False, "erro": str(exc)}


def _auth_shell(*, kicker: str, titulo_form: str, lead: str, form_html: str,
                switch_html: str, tag: str | None = None) -> str:
    tag = tag or "Agenda, WhatsApp e equipe do salão no mesmo painel."
    return f"""
<section class="auth-stage" aria-label="{e(config.NOME_APP)}">
  <div class="auth-hero">
    <div>
      <p class="auth-kicker">{e(kicker)}</p>
      <h1 class="auth-brand">
        <img class="auth-logo" src="/static/logo-agendbarber-claro.png"
          width="880" height="382" alt="{e(config.NOME_APP)}">
      </h1>
      <p class="auth-tag">{e(tag)}</p>
    </div>
    <p class="auth-foot">WhatsApp, agenda e Google Agenda no mesmo lugar.</p>
  </div>
  <div class="auth-panel">
    <div class="auth-form">
      <span class="eyebrow">{e(kicker)}</span>
      <h1>{e(titulo_form)}</h1>
      <p class="lead">{e(lead)}</p>
      {form_html}
      {switch_html}
    </div>
  </div>
</section>"""


def _corpo_login(next: str, erro: str = "", username: str = "") -> str:
    alerta = f'<div class="auth-alert erro" role="alert">{e(erro)}</div>' if erro else ""
    form = f"""
{alerta}
<form class="stack-form" method=post action=/login novalidate>
  <input type=hidden name=next value="{e(next)}">
  <div class="field">
    <label for=username>Usuário</label>
    <input id=username name=username value="{e(username)}" placeholder="usuário do salão"
      maxlength=40 autocomplete=username autocapitalize=none spellcheck=false autofocus>
    <p class="hint" style="margin:6px 0 0">Maiúscula ou minúscula no usuário dá no mesmo
      (<code>Dono</code> = <code>dono</code>).</p>
  </div>
  <div class="field">
    <label for=senha>Senha</label>
    <div class="pass-wrap">
      <input id=senha type=password name=senha required autocomplete=current-password
        placeholder="senha" minlength=1>
      <button type=button class="pass-toggle" data-pass-toggle="senha"
        aria-pressed="false">Mostrar</button>
    </div>
  </div>
  <div class="auth-actions">
    <button class="largo primary" type=submit>Entrar</button>
  </div>
</form>"""
    switch = """
<p class="hint">Dono e barbeiro entram com o usuário do salão.
Administração: usuário <b>admin</b>.</p>"""
    return _auth_shell(
        kicker="Acesso",
        titulo_form="Entrar",
        lead="Usuário e senha do salão para abrir agenda, estoque e WhatsApp.",
        form_html=form,
        switch_html=switch,
        tag="Entre com o usuário do seu salão.",
    )


def _verificar_login(username: str, senha: str) -> dict[str, Any] | None:
    username = (username or "").strip().lower()
    user = contas.autenticar(username, senha)
    if user:
        return user
    # Bootstrap: cria dono se ainda não existe e a senha bate com PAINEL_SENHA.
    # Se o hash no banco já foi trocado no admin, o .env NÃO volta a abrir a conta.
    esperada = os.getenv("PAINEL_SENHA") or ""
    if username == "dono" and esperada and secrets.compare_digest(senha, esperada):
        if contas.obter_usuario("dono"):
            return None
        contas.garantir_plataforma()
        return contas.autenticar("dono", senha)
    return None


def _pagina_legal(titulo: str, corpo: str) -> HTMLResponse:
    """Páginas públicas (privacidade/termos) · exigidas pelo Google OAuth em produção."""
    return pagina(titulo, f"""
    <section class="page-head">
      <span class="eyebrow">{e(config.NOME_APP)}</span>
      <h1>{e(titulo)}</h1>
    </section>
    <div class="card" style="line-height:1.55">{corpo}
      <p style="margin-top:18px"><a class="text-link" href="/login">Entrar no painel</a>
      · <a class="text-link" href="/privacidade">Privacidade</a>
      · <a class="text-link" href="/termos">Termos</a></p>
    </div>""", logado=False, publico=True)


@app.get("/privacidade")
def privacidade():
    """Política pública · texto para OAuth Google / LGPD (empresa: CondoOrganize)."""
    return _pagina_legal("Política de Privacidade", """
    <p>Esta Política de Privacidade descreve como o <b>AgendBarber</b> coleta, utiliza,
    armazena e protege os dados pessoais dos usuários, em conformidade com a Lei Geral
    de Proteção de Dados Pessoais (Lei nº 13.709/2018), com última atualização em
    dezembro de 2026.</p>
    <p>Para viabilizar o atendimento e o agendamento de horários, o AgendBarber coleta
    apenas os dados estritamente necessários, incluindo o nome informado pelo usuário,
    o número de telefone utilizado no WhatsApp, os detalhes do agendamento (serviços
    selecionados, profissional escolhido, datas, horários e histórico de marcações ou
    cancelamentos), bem como as mensagens enviadas durante o fluxo de atendimento.
    Se o dono do salão conectar o Google Agenda, também tratamos o e-mail da conta
    Google autorizada e os eventos espelhados na agenda (criar, alterar e cancelar).</p>
    <p>Essas informações são utilizadas exclusivamente para registrar, confirmar,
    alterar e cancelar agendamentos, enviar notificações e lembretes automáticos,
    permitir que a barbearia gerencie sua agenda e identifique o cliente no atendimento,
    e aprimorar o funcionamento técnico do assistente virtual.</p>
    <p>O AgendBarber <b>não vende nem comercializa</b> dados pessoais, realizando o
    compartilhamento apenas quando estritamente necessário para a operação do serviço,
    o que inclui a barbearia escolhida pelo cliente, os provedores de tecnologia
    responsáveis por hospedagem, banco de dados e APIs de mensageria (como WhatsApp
    e a Meta), o Google (somente se o dono autorizar o espelhamento da agenda), ou
    autoridades competentes mediante obrigação legal ou ordem judicial.</p>
    <p>Os dados coletados são armazenados em servidores com medidas técnicas e
    administrativas voltadas à proteção contra acessos não autorizados, perda,
    alteração ou vazamento, sendo mantidos somente pelo tempo necessário para cumprir
    as finalidades descritas ou exigências legais.</p>
    <p>Em conformidade com a LGPD, o titular dos dados pode solicitar a qualquer momento
    a confirmação da existência de tratamento, o acesso, a correção de dados incompletos
    ou desatualizados, a exclusão ou anonimização de suas informações pessoais (salvo
    nos casos de guarda obrigatória por lei), e a revogação do consentimento para
    recebimento de mensagens.</p>
    <p>Para exercer esses direitos, tirar dúvidas ou solicitar a exclusão dos dados,
    o usuário pode entrar em contato com o responsável pelo tratamento,
    <b>CondoOrganize</b>, por meio do e-mail
    <a class="text-link" href="mailto:contato@condoorganize.com">contato@condoorganize.com</a>,
    ou pelo WhatsApp do salão informado no atendimento.</p>
    <p class="vazio">Atualizado em dezembro de 2026 · CondoOrganize · AgendBarber</p>
    """)


@app.get("/termos")
def termos():
    """Termos públicos · texto para OAuth Google (empresa: CondoOrganize)."""
    return _pagina_legal("Termos de Uso", """
    <p>Estes Termos de Uso regulam a utilização do <b>AgendBarber</b>, um assistente
    virtual voltado para o agendamento automatizado de serviços de barbearia, com
    última atualização em dezembro de 2026. Ao iniciar uma conversa ou realizar um
    agendamento por meio da plataforma, o usuário concorda integralmente com todas
    as condições descritas neste documento.</p>
    <p>O AgendBarber atua exclusivamente como intermediador tecnológico para facilitar
    a marcação, remarcação, cancelamento e o envio de lembretes de horários entre
    clientes e barbearias cadastradas, sendo a execução do serviço presencial de
    responsabilidade exclusiva da barbearia escolhida.</p>
    <p>Ao utilizar o assistente virtual, o usuário compromete-se a fornecer informações
    verdadeiras e atualizadas, como nome e telefone; a não utilizar o sistema para
    envio de spam, mensagens ofensivas, conteúdos ilícitos ou tentativas de explorar
    falhas técnicas; além de respeitar os horários agendados e comunicar eventuais
    cancelamentos com antecedência conforme as regras do estabelecimento.</p>
    <p>As políticas de tolerância para atrasos, cancelamentos de última hora ou
    cobranças por não comparecimento são definidas individualmente por cada barbearia
    e informadas durante o atendimento quando aplicável.</p>
    <p>O AgendBarber busca manter o funcionamento contínuo do serviço, mas não garante
    disponibilidade ininterrupta, podendo ocorrer instabilidades temporárias por
    manutenções técnicas ou falhas em plataformas de terceiros, como WhatsApp, Meta,
    Google ou provedores de internet, não havendo responsabilidade por danos decorrentes
    de indisponibilidade momentânea ou por falhas na prestação do serviço presencial.</p>
    <p>A conexão opcional com o Google Agenda segue os escopos autorizados pelo dono
    do salão; a agenda do AgendBarber permanece a fonte da verdade do estabelecimento.</p>
    <p>Todos os direitos sobre o software, marca, fluxos de conversação, textos e
    tecnologias utilizadas pertencem exclusivamente à <b>CondoOrganize</b>, sendo
    proibida a cópia, engenharia reversa ou reprodução sem autorização prévia.</p>
    <p>Estes Termos de Uso podem ser atualizados a qualquer momento para refletir
    melhorias no serviço ou exigências legais, implicando o uso contínuo na aceitação
    das novas condições.</p>
    <p>Fica eleito o foro da comarca de <b>Feira de Santana/BA</b> para dirimir quaisquer
    controvérsias oriundas destes Termos, com renúncia a qualquer outro, por mais
    privilegiado que seja.</p>
    <p>Contato: <a class="text-link" href="mailto:contato@condoorganize.com">contato@condoorganize.com</a>
    · <a class="text-link" href="https://condoorganize.com" target=_blank rel=noopener>condoorganize.com</a></p>
    <p class="vazio">Atualizado em dezembro de 2026 · CondoOrganize · AgendBarber</p>
    """)


@app.get("/login")
def login_form(next: str = "/", username: str = ""):
    return pagina(
        "Entrar",
        _corpo_login(next, username=(username or "").strip()),
        logado=False,
    )


@app.post("/login")
def login_post(request: Request, senha: str = Form(...), next: str = Form("/"),
               username: str = Form("")):
    username = ((username or "").strip() or "dono").lower()
    user = _verificar_login(username, senha)
    if not user:
        corpo = _corpo_login(next, "Senha incorreta ou usuário inexistente.", username)
        return pagina("Entrar", corpo, logado=False)
    destino = next if next.startswith("/") and not next.startswith("//") else "/"
    if user["papel"] == "admin" and not destino.startswith("/admin"):
        destino = "/admin"
    elif user["papel"] in ("dono", "barbeiro") and destino.startswith("/admin"):
        destino = "/"
    resp = RedirectResponse(destino, status_code=303)
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    resp.set_cookie(
        COOKIE_SESSAO, _token_sessao(user),
        httponly=True, samesite="lax", secure=(proto == "https"),
        max_age=SESSAO_DIAS * 86400,
    )
    return resp


@app.get("/cadastro")
@app.post("/cadastro")
def cadastro_desativado():
    """Cadastro público desligado · só o admin cria salão/dono."""
    return RedirectResponse("/login", status_code=303)


@app.get("/sair")
def sair():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(COOKIE_SESSAO)
    return resp


def _card_presenca(user: dict[str, Any], d) -> str:
    """'Como foi o atendimento?': horários que já passaram sem ninguém confirmar se o cliente veio."""
    try:
        fixo = _barbeiro_fixo(user)
        itens = agenda.pendentes_de_presenca(barbeiro=fixo)
    except HTTPException:
        return ""
    if not itens:
        return ""
    linhas = []
    for i in itens:
        quando = str(i["inicio"])
        dia = f"{quando[8:10]}/{quando[5:7]}"
        def _b(resultado: str, rotulo: str, cls: str = "", i=i) -> str:
            c = f' class="{cls}"' if cls else ""
            return (
                f'<form method=post action=/agenda/presenca style="display:inline">'
                f'<input type=hidden name=id value={i["id"]}>'
                f'<input type=hidden name=resultado value={resultado}>'
                f'<input type=hidden name=data value={d.isoformat()}>'
                f'<button{c} type=submit>{rotulo}</button></form>'
            )
        linhas.append(
            "<li>"
            f'<div><b>{e(i["nome_cliente"] or "Cliente")}</b> · {e(i["servico"])}'
            f'<small> {dia} às {quando[11:16]} · {e(i["barbeiro"])}</small></div>'
            f'<div class="presenca-botoes">{_b("veio", "Atendeu")}'
            f'{_b("faltou", "Faltou", "btn-leve")}{_b("nao_atendido", "Não atendido", "btn-leve")}</div>'
            "</li>"
        )
    em_lote = ""
    if len(itens) >= 2:
        em_lote = (
            '<form method=post action=/agenda/presenca-lote class=presenca-lote '
            f'onsubmit="return confirm(\'Marcar os {len(itens)} como atendidos?\')">'
            f'<input type=hidden name=data value="{d.isoformat()}">'
            f'<button class="btn-leve" type=submit>Marcar todos os {len(itens)} como atendeu</button></form>'
        )
    return f"""
    <div class="card presenca-card">
      <h3>Como foi o atendimento?</h3>
      <p class=vazio>Confirme o que aconteceu · assim o faturamento e as faltas ficam certos.
      Quando o cliente avalia pelo WhatsApp, eu marco “Atendeu” sozinho.</p>
      {em_lote}
      <ul class="presenca-lista">{"".join(linhas)}</ul>
    </div>"""


def _card_pendencias() -> str:
    """Checklist do salão: o que falta pro bot atender direito (some quando está tudo ok)."""
    pend = contas.pendencias()
    if db.nome_salao() in ("Meu Salão", ""):
        pend.insert(0, {"texto": "Defina o nome do salão", "link": "/salao", "bloqueia": False})
    if not pend:
        return ""
    bloqueia = any(p["bloqueia"] for p in pend)
    itens = "".join(
        f'<li><a class="text-link" href="{p["link"]}">{e(p["texto"])}</a>'
        f'{" <b class=erro>· obrigatório</b>" if p["bloqueia"] else ""}</li>'
        for p in pend
    )
    titulo = ("O bot ainda não marca horário · falta:" if bloqueia
              else "Quase pronto. Para o bot atender melhor:")
    return (f'<details class="card colapso {"alert-panel" if bloqueia else ""}"{" open" if bloqueia else ""}>'
            f'<summary>{titulo}</summary><ul class="pendencias">{itens}</ul></details>')


@app.get("/")
def ver_agenda(data: str | None = None, ok: str | None = None, erro: str | None = None,
               user: dict[str, Any] = Depends(autenticar)):
    hoje = agenda.agora().date()
    d = agenda.ler_data(data) if data else hoje
    itens = agenda.agenda_do_dia(d)
    # barbeiro vê a agenda toda do salão, mas métricas/ações só no próprio nome
    nome_fix = (user.get("barbeiro_nome") or "").strip()
    base_metricas = (
        [i for i in itens if (i.get("barbeiro") or "").strip() == nome_fix]
        if user.get("papel") == "barbeiro" and nome_fix else itens
    )
    confirmados = [i for i in base_metricas if i.get("status") == "confirmado"]
    total = sum(i["preco"] or 0 for i in confirmados)
    media = (total / len(confirmados)) if confirmados else 0.0
    n_agenda = len(base_metricas)
    pos_modo = (autonomia.pos().get("modo") or "automatico")
    agora_agenda = agenda.agora()
    # Lista em cartões (mobile-first) + ações manuais de autonomia.
    def _card_ag(i: dict) -> str:
        tel = i.get("telefone") or ""
        faltas = db.faltas_cliente(tel) if tel else 0
        membro = db.membro_clube_por_telefone(tel) if autonomia.clube().get("ativo") and tel else None
        selos = []
        if i.get("status") == "pendente":
            selos.append('<span class="selo selo-pendente">Pendente</span>')
        if membro:
            atr = (membro.get("status_pagamento") or "") == "atrasado"
            selos.append(
                '<span class="selo selo-clube">Clube</span>'
                + ('<span class="selo selo-atraso">Atrasado</span>' if atr else "")
            )
        if faltas:
            selos.append(f'<span class="selo selo-falta">{faltas} falta(s)</span>')
        if i.get("presenca") == "veio":
            selos.append('<span class="selo selo-ok">Veio ✓</span>')
        if (i.get("origem") or "") == "campanha":
            selos.append('<span class="selo selo-clube">Campanha</span>')
        selos_html = (" ".join(selos) + " ") if selos else ""
        # barbeiro vê a agenda toda, mas só age nos próprios horários
        pode_agir = (
            user.get("papel") != "barbeiro"
            or (i.get("barbeiro") or "").strip() == (nome_fix or "").strip()
        )
        acoes = ""
        if pode_agir:
            aprovar = ""
            if i.get("status") == "pendente":
                aprovar = (
                    f'<form method=post action=/agenda/confirmar style="display:inline">'
                    f'<input type=hidden name=id value={i["id"]}>'
                    f'<input type=hidden name=data value={d.isoformat()}>'
                    f'<button type=submit>Aprovar</button></form>'
                )
            avaliar = ""
            try:
                fim = datetime.strptime(str(i.get("fim") or ""), "%Y-%m-%d %H:%M")
            except ValueError:
                fim = None
            if (
                i.get("status") == "confirmado"
                and not int(i.get("pedido_avaliacao") or 0)
                and fim
                and fim <= agora_agenda
                and pos_modo != "off"
            ):
                avaliar = (
                    f'<form method=post action=/agenda/avaliacao style="display:inline">'
                    f'<input type=hidden name=id value={i["id"]}>'
                    f'<input type=hidden name=data value={d.isoformat()}>'
                    f'<button type=submit>Pedir avaliação</button></form>'
                )
            def _f(acao: str, rotulo: str, extra: str = "", cls: str = "", confirma: str = "") -> str:
                conf = f" onsubmit=\"return confirm('{confirma}')\"" if confirma else ""
                c = f" class={cls}" if cls else ""
                return (
                    f'<form method=post action={acao}{conf}>'
                    f'<input type=hidden name=id value={i["id"]}>'
                    f'<input type=hidden name=data value={d.isoformat()}>{extra}'
                    f'<button{c} type=submit>{rotulo}</button></form>'
                )
            eh_hoje = d == hoje
            principais = [aprovar] if aprovar else []
            if avaliar:
                principais.append(avaliar)
            elif eh_hoje:
                principais.append(_f("/agenda/chamar-proximo", "Chamar próximo"))
            else:
                principais.append(_f("/agenda/lembrete", "Lembrete"))
            menu = []
            if not (not avaliar and not eh_hoje):
                menu.append(_f("/agenda/lembrete", "Mandar lembrete"))
            if avaliar or not eh_hoje:
                menu.append(_f("/agenda/chamar-proximo", "Chamar próximo"))
            menu.append(_f("/agenda/avisar-atraso", "Avisar atraso (+15 min)",
                           '<input type=hidden name=atraso_min value=15>'))
            menu.append(_f("/agenda/falta", "Marcar falta", '<input type=hidden name=avisar value=1>',
                           "perigo", "Marcar falta deste cliente?"))
            menu.append(_f("/cancelar", "Cancelar horário", "", "perigo", "Cancelar este horário?"))
            menu.append(
                '<button type=button class=abrir-edicao '
                f'data-alvo="edit-{i["id"]}">Editar nome/horário</button>'
            )
            acoes = (
                "".join(principais)
                + '<details class="mais-acoes"><summary aria-label="Mais ações">⋯</summary>'
                + '<div class="mais-acoes-lista">' + "".join(menu) + "</div></details>"
            )
        form_edicao = ""
        if pode_agir:
            op_serv_e = "".join(
                f'<option{" selected" if s2 == i["servico"] else ""}>{e(s2)}</option>'
                for s2 in db.listar_servicos()
            )
            if user.get("papel") == "barbeiro":
                campo_barb_e = f'<input type=hidden name=barbeiro value="{e(nome_fix)}">'
            else:
                op_barb_e = "".join(
                    f'<option{" selected" if b2 == (i.get("barbeiro") or "") else ""}>{e(b2)}</option>'
                    for b2 in db.listar_barbeiros()
                )
                campo_barb_e = f'<label>Profissional<select name=barbeiro>{op_barb_e}</select></label>'
            form_edicao = (
                f'<details class="edicao-ag" id="edit-{i["id"]}"><summary>Editar</summary>'
                f'<form method=post action=/agenda/editar class=stack-form>'
                f'<input type=hidden name=id value={i["id"]}>'
                f'<input type=hidden name=data_volta value="{d.isoformat()}">'
                f'<label>Nome do cliente<input name=nome_cliente maxlength=80 required '
                f'value="{e(i.get("nome_cliente") or "")}"></label>'
                f'<div class=form-row>'
                f'<label>Dia<input type=date name=nova_data value="{e(str(i["inicio"])[:10])}"></label>'
                f'<label>Hora<input name=nova_hora value="{e(str(i["inicio"])[11:16])}" '
                f'pattern="[0-2]?\\d:[0-5]\\d" placeholder="14:00"></label>'
                f'</div>'
                f'<label>Serviço<select name=servico>{op_serv_e}</select></label>'
                f'{campo_barb_e}'
                f'<button type=submit>Salvar alterações</button></form></details>'
            )
        return (
            "<li>"
            f'<div class="agenda-topo"><span class="hora">{e(str(i["inicio"])[11:16])}</span>'
            f'<span class="barbeiro">{e(i["barbeiro"])}</span></div>'
            f'<div><div class="servico">{selos_html}{e(i["servico"])}</div>'
            f'<span class="cliente">{e(i["nome_cliente"] or "·")}'
            + (
                f'<small><a class="wa-link" href="https://wa.me/{e(re.sub(r"[^0-9]", "", tel))}" '
                f'target="_blank" rel="noopener">{e(_tel_bonito(tel))}</a></small>'
                if pode_agir and len(re.sub(r"[^0-9]", "", tel)) >= 10
                and not db.telefone_ficticio(tel)
                else '<small>sem WhatsApp</small>' if db.telefone_ficticio(tel)
                else f'<small>{e(tel if pode_agir else _mascarar_tel(tel))}</small>'
            )
            + '</span></div>'
            f'<div class="agenda-rodape"><span class="preco">{_brl(i["preco"])}</span>'
            f'<div class="agenda-acoes-card">{acoes}</div></div>{form_edicao}</li>'
        )

    linhas = "".join(_card_ag(i) for i in itens)
    anterior, proximo = d - timedelta(days=1), d + timedelta(days=1)
    # Faixa da semana: 3 dias antes … 10 dias depois do dia aberto (fácil pular)
    inicio_faixa = d - timedelta(days=3)
    faixa = agenda.resumo_dias(inicio=inicio_faixa, dias=14)
    chips = []
    for r in faixa:
        classes = []
        if r["data"] == d:
            classes.append("ativo")
        if r["data"] == hoje:
            classes.append("hoje")
        fechado_dia = not agenda.expediente(r["data"])
        if fechado_dia:
            classes.append("fechado")
        cls = f' class="{" ".join(classes)}"' if classes else ""
        qtd = (
            f'<span class=n>{r["quantidade"]}</span>'
            if r["quantidade"]
            else ('<span class="n vazio-dia">fech.</span>' if fechado_dia
                  else '<span class="n vazio-dia">·</span>')
        )
        chips.append(
            f'<a href="/?data={r["iso"]}"{cls}>'
            f'{r["dia_semana"][:3]}<br>{r["dd_mm"]}{qtd}</a>'
        )
    semana_html = '<div class=semana role=navigation aria-label="Outros dias">' + "".join(chips) + "</div>"
    msg = ""
    if ok == "marcado":
        msg = '<p class="ok">Horário marcado.</p>'
    if erro:
        msg = f'<p class="erro">{e(erro)}</p>'

    op_serv = "".join(f"<option>{e(n)}</option>" for n in db.listar_servicos())
    if user.get("papel") == "barbeiro" and nome_fix:
        op_barb = f'<option selected>{e(nome_fix)}</option>'
        campo_barb = (
            f'<div><label>Barbeiro</label><select name=barbeiro>{op_barb}</select></div>'
        )
    else:
        op_barb = "".join(f"<option>{e(b)}</option>" for b in db.listar_barbeiros())
        campo_barb = (
            f'<div><label>Barbeiro</label><select name=barbeiro required>{op_barb}</select></div>'
        )
    form_marcar = f"""
    <details class="card colapso"{" open" if msg else ""}>
    <summary>Marcar horário no painel</summary>
    {msg}
    <form method=post action=/agendar class=stack-form>
      <input type=hidden name=voltar_data value="{d.isoformat()}">
      <div class=form-row>
        <div><label>Data</label><input type=date name=data value="{d.isoformat()}" required></div>
        <div><label>Hora</label><input name=hora id=marcar-hora required placeholder="14:00"
          list=marcar-livres pattern="[0-2]?\\d:[0-5]\\d" autocomplete=off>
          <datalist id=marcar-livres></datalist>
          <small class=vazio id=marcar-livres-info></small></div>
      </div>
      <div class=form-row>
        <div><label>Serviço</label><select name=servico required>{op_serv}</select></div>
        {campo_barb}
      </div>
      <div class=form-row>
        <div><label>Cliente</label><input name=nome_cliente required maxlength=80 placeholder="Nome"></div>
        <div><label>WhatsApp <span style="font-weight:500">(opcional)</span></label>
         <input name=telefone maxlength=20 inputmode=tel placeholder="(75) 99999-0000"></div>
      </div>
      <button type=submit>Marcar</button>
    </form>
    <script>
    (function(){{
      var f=document.querySelector('form[action="/agendar"]'); if(!f) return;
      var dl=document.getElementById('marcar-livres'), info=document.getElementById('marcar-livres-info');
      function atualizar(){{
        var q=new URLSearchParams({{data:f.data.value, servico:f.servico.value,
          barbeiro:(f.barbeiro&&f.barbeiro.value)||''}});
        fetch('/api/horarios-livres?'+q,{{credentials:'same-origin'}}).then(function(r){{return r.json();}})
        .then(function(j){{
          dl.innerHTML=(j.horarios||[]).map(function(h){{return '<option value="'+h+'">';}}).join('');
          info.textContent=j.texto||'';
        }}).catch(function(){{ info.textContent=''; }});
      }}
      ['data','servico','barbeiro'].forEach(function(n){{ if(f[n]) f[n].addEventListener('change',atualizar); }});
      atualizar();
    }})();
    </script>
    </details>"""

    ir_hoje = (
        f'<div class="period-actions">'
        f'<a class="text-link" href="/?data={hoje.isoformat()}">Ir para o dia atual</a></div>'
        if d != hoje else ""
    )
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">VISÃO DO DIA</span>
      <h1>Agenda da casa</h1>
      <p>Confira atendimentos, valores e gerencie horários no dia.</p>
    </section>
    <div class="period">
      <a href="/?data={anterior.isoformat()}" aria-label="Dia anterior">‹</a>
      <form class="period-label" method="get" action="/">
        <span>{e(agenda.DIAS_SEMANA[d.weekday()])}</span>
        <input type="date" name="data" value="{d.isoformat()}"
          onchange="this.form.submit()" aria-label="Escolher data">
      </form>
      <a href="/?data={proximo.isoformat()}" aria-label="Próximo dia">›</a>
    </div>
    {ir_hoje}
    <section class="metrics" aria-label="Resumo do dia">
      <article class="metric hero">
        <div class="label"><span>{"Meu resultado" if user.get("papel") == "barbeiro" else "Resultado"}</span></div>
        <strong>{_brl(total)}</strong>
        <p>{len(confirmados)} confirmado(s)</p>
      </article>
      <article class="metric">
        <div class="label"><span>Agenda</span></div>
        <strong>{n_agenda}</strong>
        <p>horários</p>
      </article>
      <article class="metric">
        <div class="label"><span>Ticket médio</span></div>
        <strong>{_brl(media)}</strong>
        <p>por confirmado</p>
      </article>
    </section>
    {semana_html}
    <div class="card panel" id="lista">
      <h2>Movimentação do dia</h2>
      <p class=vazio style="margin:-4px 0 10px"><a class="text-link" href="/bloqueios?data={d.isoformat()}">
      Tirar um horário deste dia (dentista, almoço, ausência…)</a></p>
      {"<ul class=agenda-dia>" + linhas + "</ul>" if itens else
       "<p class=vazio>Nenhum horário neste dia. Toque em outro dia acima ou marque abaixo.</p>"}
    </div>
    {form_marcar}"""
    itens_troca = [
        i for i in itens
        if user.get("papel") != "barbeiro"
        or (i.get("barbeiro") or "").strip() == (nome_fix or "").strip()
    ]
    if user.get("papel") != "barbeiro" and len(itens_troca) >= 2:
        ops = "".join(
            f'<option value="{i["id"]}">{e(str(i["inicio"])[11:16])} · '
            f'{e(i.get("nome_cliente") or i["telefone"])}</option>'
            for i in itens_troca
        )
        ops_b = "".join(
            f'<option value="{i["id"]}"{" selected" if k == 1 else ""}>'
            f'{e(str(i["inicio"])[11:16])} · {e(i.get("nome_cliente") or i["telefone"])}</option>'
            for k, i in enumerate(itens_troca)
        )
        corpo += f"""
        <details class="card colapso">
          <summary>Trocar dois horários</summary>
          <form method=post action=/agenda/trocar class=stack-form>
            <input type=hidden name=data value="{d.isoformat()}">
            <div class=form-row>
              <div><label>Cliente A</label><select name=id_a required>{ops}</select></div>
              <div><label>Cliente B</label><select name=id_b required>{ops_b}</select></div>
            </div>
            <label class=toggle-row><input type=checkbox name=avisar value=1 checked>
              Avisar os dois no WhatsApp</label>
            <button type=submit>Trocar horários</button>
          </form>
        </details>"""
    espera = agenda.lista_espera_do_dia(d)
    if espera:
        lis = "".join(
            f"<li>{e(x.get('telefone'))} · {e(x.get('servico') or '')}"
            f"{(' · ' + e(x['barbeiro'])) if x.get('barbeiro') else ''}</li>"
            for x in espera
        )
        corpo += f"""
        <div class=card>
          <h3>Lista de espera</h3>
          <ul class=gcal-lista>{lis}</ul>
          <p class=vazio>Se ligado em Automações, ao abrir vaga (cancelamento ou falta) o bot avisa.
          Você também pode chamar pelo WhatsApp.</p>
        </div>"""
    corpo = _card_presenca(user, d) + corpo
    if user.get("papel") == "dono":
        corpo = (_aviso_whatsapp_fora() + _faixa_atendimento_agenda() + _faixa_resgate_agenda()
                 + _faixa_modo_simples() + _card_pendencias() + corpo)
    else:
        corpo = _aviso_whatsapp_fora(dono=False) + corpo
    return pagina("Agenda", corpo)


@app.get("/api/horarios-livres")
def api_horarios_livres(data: str = "", servico: str = "", barbeiro: str = "",
                        user: dict[str, Any] = Depends(autenticar)):
    """Livres reais para o formulário Marcar horário (mesma regra do bot)."""
    try:
        if user.get("papel") == "barbeiro":
            barbeiro = (user.get("barbeiro_nome") or "").strip() or barbeiro
        r = agenda.horarios_livres(data, servico, barbeiro or None)
    except agenda.ErroAgenda as exc:
        return {"horarios": [], "texto": str(exc)}
    if r.get("fechado") or "livres_por_barbeiro" not in r:
        return {"horarios": [], "texto": r.get("mensagem") or "Sem horário nesse dia."}
    horas = sorted({h for hs in r["livres_por_barbeiro"].values() for h in hs})
    if not horas:
        return {"horarios": [], "texto": "Dia lotado para esse serviço."}
    return {"horarios": horas, "texto": f"{len(horas)} horário(s) livre(s): {', '.join(horas[:8])}"
            + ("…" if len(horas) > 8 else "")}


@app.post("/agendar")
def marcar_no_painel(
    data: str = Form(...),
    hora: str = Form(...),
    servico: str = Form(...),
    barbeiro: str = Form(...),
    nome_cliente: str = Form(...),
    telefone: str = Form(""),
    voltar_data: str = Form(""),
    user: dict[str, Any] = Depends(autenticar),
):
    voltar = (voltar_data or data or "").strip()
    try:
        if user.get("papel") == "barbeiro":
            fixo = (user.get("barbeiro_nome") or "").strip()
            if not fixo:
                raise agenda.ErroAgenda("Sua conta de barbeiro não está ligada a um profissional.")
            barbeiro = fixo
        tel = db.normalizar_telefone_br(telefone) if db.normalizar_telefone(telefone) else ""
        if not tel:
            # Cliente de balcão sem WhatsApp: marca sem lembrete
            tel = db.telefone_ficticio_novo()
        elif len(tel) < 10:
            raise agenda.ErroAgenda(
                "WhatsApp incompleto: use DDD + número (ou deixe em branco se não tiver)."
            )
        agenda.agendar(
            tel,
            (nome_cliente or "").strip()[:80],
            data,
            (hora or "").strip(),
            servico,
            barbeiro,
        )
    except agenda.ErroAgenda as exc:
        return RedirectResponse(
            f"/?data={quote(voltar)}&erro=" + quote(str(exc)), status_code=303,
        )
    return RedirectResponse(f"/?data={quote(voltar)}&ok=marcado", status_code=303)


@app.post("/cancelar")
def cancelar(
    id: int = Form(...), data: str = Form(...),
    user: dict[str, Any] = Depends(autenticar),
):
    ag = _agendamento_permitido(user, id)
    if ag:
        r = agenda.cancelar(ag["telefone"], id)
        # Paridade com o cancelamento pelo WhatsApp: avisa lista de espera.
        try:
            from barbearia import ferramentas
            c = r.get("cancelado") or {}
            data_iso = (c.get("inicio") or "")[:10]
            barbeiro = c.get("barbeiro")
            if data_iso and barbeiro:
                ferramentas.avisar_lista_espera(data_iso, barbeiro, _enviar_whats_cliente)
        except Exception:  # noqa: BLE001
            logging.getLogger("painel").exception(
                "Falha ao avisar lista de espera após cancelar #%s", id,
            )
    return RedirectResponse(f"/?data={data}", status_code=303)


def _enviar_whats_cliente(telefone: str, texto: str) -> None:
    from barbearia import operacao
    sid = int(tenancy.salao_id())
    instance = contas.instance_evolution(sid)
    operacao.enviar_ou_enfileirar(telefone, texto, instance=instance, salao_id=sid)


@app.post("/agenda/confirmar")
def agenda_confirmar(
    id: int = Form(...), data: str = Form(...),
    user: dict[str, Any] = Depends(autenticar),
):
    _agendamento_permitido(user, id)
    try:
        agenda.confirmar_pendente(id)
    except agenda.ErroAgenda as exc:
        return RedirectResponse(f"/?data={quote(data)}&erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse(f"/?data={quote(data)}&ok=marcado", status_code=303)


@app.post("/agenda/avaliacao")
def agenda_avaliacao_manual(
    id: int = Form(...), data: str = Form(...),
    user: dict[str, Any] = Depends(autenticar),
):
    _agendamento_permitido(user, id)
    if (autonomia.pos().get("modo") or "automatico") == "off":
        return RedirectResponse(
            f"/?data={quote(data)}&erro=" + quote("Pós-atendimento está desligado nas Automações."),
            status_code=303,
        )
    ag = agenda.obter_para_avaliacao(id)
    if not ag:
        return RedirectResponse(
            f"/?data={quote(data)}&erro=" + quote("Horário não encontrado."),
            status_code=303,
        )
    if int(ag.get("pedido_avaliacao") or 0):
        return RedirectResponse(
            f"/?data={quote(data)}&erro=" + quote("Avaliação já foi pedida neste horário."),
            status_code=303,
        )
    try:
        fim = datetime.strptime(str(ag.get("fim") or ""), "%Y-%m-%d %H:%M")
    except ValueError:
        fim = None
    if not fim or fim > agenda.agora():
        return RedirectResponse(
            f"/?data={quote(data)}&erro=" + quote("Só dá para pedir avaliação depois do horário."),
            status_code=303,
        )
    if db.eh_sem_bot(ag.get("telefone") or "") or not db.aceita_mensagens(ag.get("telefone") or ""):
        return RedirectResponse(
            f"/?data={quote(data)}&erro=" + quote("Cliente não recebe mensagens do bot."),
            status_code=303,
        )
    nome = (ag.get("nome_cliente") or "").split(" ")[0] or "cliente"
    txt = autonomia.montar_aviso(
        estilo=ag.get("estilo_pos") or autonomia.pos().get("estilo") or "ia",
        modelo=ag.get("modelo_pos") or "",
        tarefa="Pedir avaliação do atendimento (nota 1 a 5) e, se houver, link do Google.",
        nome=nome,
        link_google=ag.get("link_google") or "",
        barbeiro=ag.get("barbeiro") or "",
        servico=ag.get("servico") or "",
    )
    if not (txt or "").strip():
        extra = f"\n{ag['link_google']}" if ag.get("link_google") else ""
        txt = (
            f"Oi, {nome}! Obrigado pela visita. De 1 a 5, que nota você dá pro "
            f"atendimento do {ag.get('barbeiro')}?{extra}"
        )
    _enviar_whats_cliente(ag["telefone"], txt.strip())
    agenda.marcar_pedido_avaliacao(id)
    return RedirectResponse(f"/?data={quote(data)}&ok=" + quote("Avaliação pedida."), status_code=303)


@app.post("/agenda/lembrete")
def agenda_lembrete_manual(
    id: int = Form(...), data: str = Form(...),
    user: dict[str, Any] = Depends(autenticar),
):
    ag = _agendamento_permitido(user, id)
    if not ag or ag.get("status") not in ("confirmado", "pendente"):
        return RedirectResponse(f"/?data={quote(data)}&erro=" + quote("Horário não encontrado."), status_code=303)
    ini = datetime.strptime(ag["inicio"], "%Y-%m-%d %H:%M")
    cfg = autonomia.lembrete()
    nome = (ag.get("nome_cliente") or "").split(" ")[0] or "cliente"
    txt = autonomia.montar_aviso(
        estilo=cfg.get("estilo") or "ia",
        modelo=cfg.get("modelo") or "",
        tarefa="Lembrete de horário marcado.",
        nome=nome,
        servico=ag.get("servico") or "",
        barbeiro=ag.get("barbeiro") or "",
        hora=ini.strftime("%H:%M"),
        data=ini.strftime("%d/%m"),
        dia_semana=agenda.DIAS_SEMANA[ini.weekday()],
    )
    if not (txt or "").strip():
        # Modelo vazio + texto fixo não pode mandar balão em branco.
        saud = f", {nome}" if nome and nome != "cliente" else ""
        txt = (
            f"Oi{saud}! Seu horário com o {ag.get('barbeiro')} é "
            f"{agenda.DIAS_SEMANA[ini.weekday()]} {ini.strftime('%d/%m')} às "
            f"{ini.strftime('%H:%M')}. Te espero!"
        )
    extras = []
    if cfg.get("incluir_endereco") and db.endereco():
        extras.append(f"📍 {db.endereco()}")
    if (cfg.get("maps_url") or "").strip():
        extras.append((cfg.get("maps_url") or "").strip())
    if extras:
        txt = txt.rstrip() + "\n" + "\n".join(extras)
    _enviar_whats_cliente(ag["telefone"], txt.strip())
    agenda.marcar_lembrete_enviado(id)
    return RedirectResponse(f"/?data={quote(data)}&ok=marcado", status_code=303)


@app.post("/agenda/chamar-proximo")
def agenda_chamar_proximo(
    id: int = Form(...), data: str = Form(...),
    user: dict[str, Any] = Depends(autenticar),
):
    _agendamento_permitido(user, id)
    nxt = agenda.proximo_do_dia(id)
    if not nxt:
        return RedirectResponse(
            f"/?data={quote(data)}&erro=" + quote("Não há próximo cliente neste barbeiro."),
            status_code=303,
        )
    cfg = autonomia.fila()
    ini = datetime.strptime(nxt["inicio"], "%Y-%m-%d %H:%M")
    nome = (nxt.get("nome_cliente") or "").split(" ")[0] or "cliente"
    txt = autonomia.montar_aviso(
        estilo=cfg.get("estilo") or "ia",
        modelo=cfg.get("modelo_proximo") or "",
        tarefa="Avisar que o horário liberou mais cedo e pode vir agora.",
        nome=nome,
        servico=nxt.get("servico") or "",
        barbeiro=nxt.get("barbeiro") or "",
        hora=ini.strftime("%H:%M"),
    )
    if not (txt or "").strip():
        txt = (
            f"Fala {nome}, liberei aqui mais cedo! Se quiser já pode encostar "
            f"pro seu {nxt.get('servico') or 'horário'} com {nxt.get('barbeiro')}."
        )
    _enviar_whats_cliente(nxt["telefone"], txt.strip())
    return RedirectResponse(f"/?data={quote(data)}&ok=marcado", status_code=303)


@app.post("/agenda/avisar-atraso")
def agenda_avisar_atraso(
    id: int = Form(...), data: str = Form(...), atraso_min: int = Form(15),
    user: dict[str, Any] = Depends(autenticar),
):
    _agendamento_permitido(user, id)
    nxt = agenda.proximo_do_dia(id)
    if not nxt:
        return RedirectResponse(
            f"/?data={quote(data)}&erro=" + quote("Não há próximo para avisar."),
            status_code=303,
        )
    cfg = autonomia.fila()
    nome = (nxt.get("nome_cliente") or "").split(" ")[0] or "cliente"
    mins = str(int(atraso_min) or 15)
    txt = autonomia.montar_aviso(
        estilo=cfg.get("estilo") or "ia",
        modelo=cfg.get("modelo_atraso") or "",
        tarefa="Avisar atraso no horário com educação.",
        nome=nome,
        barbeiro=nxt.get("barbeiro") or "",
        atraso_min=mins,
        servico=nxt.get("servico") or "",
    )
    if not (txt or "").strip():
        txt = (
            f"Fala {nome}, deu uma enrolada aqui. Seu horário com "
            f"{nxt.get('barbeiro')} deve rodar uns {mins} min. Qualquer coisa te aviso."
        )
    _enviar_whats_cliente(nxt["telefone"], txt.strip())
    return RedirectResponse(f"/?data={quote(data)}&ok=marcado", status_code=303)


@app.post("/agenda/presenca")
def agenda_presenca(
    id: int = Form(...), resultado: str = Form(...), data: str = Form(""),
    user: dict[str, Any] = Depends(autenticar),
):
    _agendamento_permitido(user, id)  # barbeiro só mexe nos próprios horários
    destino = f"/?data={quote(data)}" if data else "/"
    try:
        agenda.marcar_presenca(id, resultado, origem="barbeiro" if user.get("papel") == "barbeiro" else "dono")
    except agenda.ErroAgenda as exc:
        sep = "&" if "?" in destino else "?"
        return RedirectResponse(f"{destino}{sep}erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse(destino, status_code=303)


@app.post("/agenda/editar")
def agenda_editar(
    id: int = Form(...), nome_cliente: str = Form(""), nova_data: str = Form(""),
    nova_hora: str = Form(""), servico: str = Form(""), barbeiro: str = Form(""),
    data_volta: str = Form(""), user: dict[str, Any] = Depends(autenticar),
):
    ag = _agendamento_permitido(user, id)  # barbeiro só mexe nos próprios horários
    destino = f"/?data={quote(data_volta)}" if data_volta else "/"
    if ag is None:
        return RedirectResponse(destino + ("&" if "?" in destino else "?") + "erro="
                                + quote("Horário não encontrado."), status_code=303)
    # barbeiro não pode passar o horário para outro profissional
    if user.get("papel") == "barbeiro":
        barbeiro = (user.get("barbeiro_nome") or "").strip()
    try:
        agenda.editar_agendamento(
            id, nome_cliente=nome_cliente, data=nova_data or None, hora=nova_hora or None,
            servico=servico or None, barbeiro=barbeiro or None,
        )
    except agenda.ErroAgenda as exc:
        sep = "&" if "?" in destino else "?"
        return RedirectResponse(f"{destino}{sep}erro=" + quote(str(exc).split(" Consulte ")[0]),
                                status_code=303)
    sep = "&" if "?" in destino else "?"
    return RedirectResponse(f"{destino}{sep}ok=marcado", status_code=303)


@app.post("/agenda/presenca-lote")
def agenda_presenca_lote(data: str = Form(""), user: dict[str, Any] = Depends(autenticar)):
    """Marca 'atendeu' em todos os pendentes que o usuário pode ver (barbeiro: só os dele)."""
    origem = "barbeiro" if user.get("papel") == "barbeiro" else "dono"
    for i in agenda.pendentes_de_presenca(barbeiro=_barbeiro_fixo(user)):
        try:
            agenda.marcar_presenca(int(i["id"]), "veio", origem=origem)
        except agenda.ErroAgenda:
            continue
    return RedirectResponse(f"/?data={quote(data)}" if data else "/", status_code=303)


def _utc_para_local(txt: str) -> str:
    """'2026-12-10 16:14:03' (UTC do SQLite) → '10/12 13:14' no fuso do salão."""
    try:
        dt = datetime.strptime(str(txt)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return dt.astimezone(agenda.TZ).strftime("%d/%m %H:%M")
    except (ValueError, AttributeError):
        return str(txt)[:16]


@app.get("/sinalizadas", dependencies=[Depends(autenticar_dono)])
def ver_sinalizadas():
    itens = db.listar_sinalizacoes()
    novas = sum(1 for i in itens if not i["visto"])
    if itens:
        def _acoes_alerta(i: dict) -> str:
            tel = i.get("telefone") or ""
            if not tel or i.get("motivo") not in ("Conversa pessoal", "Insistiu em assunto fora da barbearia",
                                                  "Recado"):
                return ""
            if db.eh_sem_bot(tel):
                return '<span class="selo">Sem chat</span>'
            return (
                '<div class="alerta-acoes">'
                '<form method=post action=/sem-chat/adicionar>'
                f'<input type=hidden name=telefone value="{e(tel)}">'
                '<input type=hidden name=voltar value="/sinalizadas">'
                '<button class="btn-leve" type=submit>Nunca responder este número</button></form>'
                '<form method=post action=/sinalizadas/religar>'
                f'<input type=hidden name=telefone value="{e(tel)}">'
                '<button class="btn-leve" type=submit>Bot volta a responder</button></form>'
                '</div>'
            )

        linhas = "".join(
            f'<li class="{"" if i["visto"] else "novo"}"><div><b>{e(i["motivo"])}</b>'
            f'<small> {e(_utc_para_local(i["criado_em"]))} · '
            f'{e(_tel_bonito(i["telefone"]) if i["telefone"] else "·")}</small>'
            f'<div class="trecho">{e(i["trecho"])}</div>{_acoes_alerta(i)}</div></li>'
            for i in itens
        )
        miolo = f"<ul class=sinal-lista>{linhas}</ul>"
    else:
        miolo = "<p class=vazio>Nada sinalizado. Quando o bot barrar ou corrigir algo, aparece aqui.</p>"
    botao = (
        '<form method=post action=/sinalizadas/vistas><button class="btn-leve" type=submit>'
        f"Marcar {novas} como vistas</button></form>" if novas else ""
    )
    return pagina("Alertas do bot", f"""
    <div class=card>
      <h3>Alertas do bot</h3>
      <p class=vazio>O que o filtro do bot barrou ou corrigiu: tentativa de mudar as regras, assunto fora
      da barbearia, preço ou horário que não existe. Nenhum cliente recebeu a resposta errada.
      Em conversa pessoal o bot ficou quieto e te avisou: escolha se ele nunca mais responde esse número.</p>
      {botao}{miolo}
    </div>""")


def _resgate_ligado() -> bool:
    try:
        return autonomia.followup_automatico()
    except Exception:  # noqa: BLE001
        return False


_PARADAS_CACHE: dict[int, tuple[float, list[dict]]] = {}
_PARADAS_TTL = 20.0  # o menu aparece em toda página; varrer conversas a cada clique pesa


def _paradas_lista(usar_cache: bool = True) -> list[dict]:
    try:
        sid = tenancy.salao_id(obrigatorio=False)
        if sid is None:
            return []
        agora = time.time()
        em_cache = _PARADAS_CACHE.get(sid)
        if usar_cache and em_cache and agora - em_cache[0] < _PARADAS_TTL:
            return em_cache[1]
        from barbearia import atendente
        lista = atendente.listar_conversas_paradas()
        _PARADAS_CACHE[sid] = (agora, lista)
        if len(_PARADAS_CACHE) > 500:
            _PARADAS_CACHE.clear()
        return lista
    except Exception:  # noqa: BLE001
        logging.getLogger("painel").exception("Falha ao listar conversas paradas")
        return []


def _interruptor(titulo: str, ligado: bool, *, explica_on: str, explica_off: str, acao: str,
                 voltar: str, campo: str = "modo", on: str = "automatico", off: str = "off") -> str:
    """Interruptor grande, com o estado escrito por extenso (LIGADO / DESLIGADO)."""
    novo = off if ligado else on
    estado = "LIGADO" if ligado else "DESLIGADO"
    classe = "resgate-on" if ligado else "resgate-off"
    return (
        f'<form method=post action="{acao}" class="resgate {classe}">'
        f'<input type=hidden name="{campo}" value="{novo}"><input type=hidden name=voltar value="{e(voltar)}">'
        f'<div class=resgate-info><span class=resgate-estado>{e(titulo)}: {estado}</span>'
        f'<small>{e(explica_on if ligado else explica_off)}</small></div>'
        f'<button type=submit class=resgate-botao>{"Desligar" if ligado else "Ligar"}</button></form>'
    )


def _interruptor_resgate(destino: str = "/resgate") -> str:
    return _interruptor(
        "Resgate automático", _resgate_ligado(),
        explica_on="O bot chama sozinho quem parou de responder no meio do atendimento.",
        explica_off="O bot NÃO chama ninguém sozinho. Quem parar de responder fica esperando você.",
        acao="/resgate/resgate", voltar=destino,
    )


def _faixa_modo_simples() -> str:
    """Selo na Agenda quando o salão não tem chave Gemini (bot responde só com respostas prontas)."""
    try:
        if contas.gemini_api_key(int(tenancy.salao_id())):
            return ""
    except Exception:  # noqa: BLE001
        return ""
    return ('<a class="resgate-chip modo-simples" href="/salao">Modo simples: sem chave Gemini o bot usa só '
            'respostas prontas · colar chave</a>')


def _faixa_atendimento_agenda() -> str:
    """Aviso visível na Agenda quando o bot está pausado ou fora do horário de atendimento."""
    try:
        if tenancy.salao_id(obrigatorio=False) is None:
            return ""
        ativo, motivo = autonomia.bot_ativo_agora()
        ia_auto = autonomia.ia_automatica()
    except Exception:  # noqa: BLE001
        return ""
    if not ia_auto:
        return ('<a class="resgate-chip resgate-off" href="/configuracoes#ia-conversa">IA em modo manual: o bot não está '
                'respondendo ninguém. Tocar para ligar</a>')
    if ativo:
        return ""
    return (f'<a class="resgate-chip resgate-off" href="/configuracoes#atendimento-bot">'
            f'Bot em silêncio · {e(motivo)}. As mensagens ficam no WhatsApp. Tocar para mudar</a>')


def _faixa_resgate_agenda() -> str:
    """Aparece na Agenda do dono: estado do resgate sempre visível; avisa quando está desligado e há paradas."""
    paradas = _paradas_lista()
    n = len(paradas)
    if _resgate_ligado():
        extra = f" · {n} conversa(s) parada(s) agora" if n else ""
        return (f'<a class="resgate-chip resgate-on" href="/resgate">Resgate automático LIGADO'
                f'{e(extra)}</a>')
    aviso = (f" · {n} cliente(s) parou(aram) no meio do atendimento" if n else "")
    return (f'<a class="resgate-chip resgate-off" href="/resgate">Resgate automático DESLIGADO'
            f'{e(aviso)} · ligar</a>')


@app.get("/resgate", dependencies=[Depends(autenticar_dono)])
def ver_conversas_paradas(ok: str = ""):
    paradas = _paradas_lista()
    if paradas:
        linhas = ""
        for c in paradas:
            quem = c["nome"] or _tel_bonito(c["telefone"])
            linhas += (
                f'<li><div><b>{e(quem)}</b><small> {e(_tel_bonito(c["telefone"]))} · parado há '
                f'{c["silencio_min"]} min · {e(c["motivo"])}</small>'
                f'<div class="trecho">Cliente: {e(c["cliente_disse"] or "·")}</div>'
                f'<div class="trecho">Bot: {e(c["bot_disse"] or "·")}</div></div>'
                f'<form method=post action=/resgate/chamar>'
                f'<input type=hidden name=telefone value="{e(c["telefone"])}">'
                f'<button class="btn-leve" type=submit>Chamar agora</button></form></li>'
            )
        miolo = f"<ul class=sinal-lista>{linhas}</ul>"
    else:
        miolo = "<p class=vazio>Nenhuma conversa parada agora. Tudo respondido.</p>"
    msg = f'<p class="ok">{e(ok)}</p>' if ok else ""
    return pagina("Conversas paradas", f"""
    <div class=card>
      <h3>Conversas paradas</h3>
      {msg}{_interruptor_resgate()}
      <p class=vazio>Clientes que começaram a conversar e sumiram, ou que mandaram mensagem e ficaram sem
      resposta (por exemplo numa queda do WhatsApp). Com o resgate ligado o bot chama sozinho, no máximo 3 por
      vez e nunca durante uma queda de conexão. Quem já tem horário marcado não é cobrado.</p>
      {miolo}
    </div>""")


@app.post("/resgate/resgate", dependencies=[Depends(autenticar_dono)])
def conversas_paradas_resgate(modo: str = Form("off"), voltar: str = Form("/resgate")):
    autonomia.salvar_followup({"modo": "automatico" if modo == "automatico" else "off"})
    destino = voltar if voltar in ("/resgate", "/") else "/resgate"
    return RedirectResponse(destino, status_code=303)


@app.post("/resgate/chamar", dependencies=[Depends(autenticar_dono)])
def conversas_paradas_chamar(telefone: str = Form(...)):
    from barbearia import atendente
    if telefone not in {c["telefone"] for c in _paradas_lista(usar_cache=False)}:
        return RedirectResponse("/resgate?ok=" + quote("Essa conversa já não está parada."), status_code=303)
    _enviar_whats_cliente(telefone, atendente.texto_retomada(telefone))
    db.marcar_followup(telefone, time.time())
    return RedirectResponse("/resgate?ok=" + quote("Mensagem enviada."), status_code=303)


@app.get("/diagnostico", dependencies=[Depends(autenticar_dono)])
def ver_diagnostico(telefone: str = "", ok: str = ""):
    from barbearia import diagnostico as dg
    cores = {"erro": "#c0392b", "aviso": "#c9a227", "ok": "#2e8b47"}
    icones = {"erro": "⛔", "aviso": "⚠️", "ok": "✅"}

    def _lista(itens):
        return "<ul class=diag-lista>" + "".join(
            f'<li style="border-left:4px solid {cores[n]}">{icones[n]} {e(t)}</li>' for n, t in itens
        ) + "</ul>"

    estados = {"pendente": "sem resposta ainda", "respondida": "respondida", "antiga": "antiga, não respondida"}

    def _msgs(ms):
        if not ms:
            return '<p class=vazio>Nenhuma mensagem registrada.</p>'
        return "<ul class=sinal-lista>" + "".join(
            f'<li><div><b>{e(_tel_bonito(m["telefone"]))}</b> <small>{e(_quando_ts(m.get("ts_msg") or 0))} · '
            f'{e(estados.get(m.get("estado") or "", m.get("estado") or ""))}</small>'
            f'<div class=trecho>{e((m.get("texto") or "")[:140])}</div></div></li>'
            for m in ms
        ) + "</ul>"

    bloco_num = ""
    if telefone.strip():
        tel = db.normalizar_telefone_br(telefone) or db.normalizar_telefone(telefone) or telefone.strip()
        bloco_num = f"""
        <div class=card><h3>Número {e(_tel_bonito(tel))}</h3>
          {_lista(dg.motivos_numero(tel))}
          <form method=post action=/diagnostico/liberar>
            <input type=hidden name=telefone value="{e(tel)}">
            <button type=submit>Liberar o bot para este número</button></form>
          <h3 style="margin-top:14px">Últimas mensagens dele</h3>
          {_msgs(db.ultimas_recebidas(8, tel))}
        </div>"""
    msg = f'<p class="ok">{e(ok)}</p>' if ok else ""
    return pagina("Por que o bot não respondeu?", f"""
    <section class="page-head"><span class="eyebrow">DIAGNÓSTICO</span>
      <h1>Por que o bot não respondeu?</h1>
      <p>Mostra o que está deixando o bot em silêncio agora. Digite o número do cliente para ver o caso dele.</p>
    </section>{msg}
    <div class=card><h3>Situação geral</h3>{_lista(dg.status_geral())}</div>
    <div class=card>
      <form method=get action=/diagnostico class=stack-form>
        <label for=dtel>Número do cliente (com DDD)</label>
        <input id=dtel name=telefone inputmode=tel value="{e(telefone)}" placeholder="(75) 99123-4567">
        <button type=submit>Ver por que não respondeu</button>
      </form>
    </div>
    {bloco_num}
    <div class=card><h3>Últimas mensagens que chegaram ao bot</h3>
      <p class=vazio>Se o cliente mandou e não aparece aqui, o bot nem recebeu: é a conexão do WhatsApp.</p>
      {_msgs(db.ultimas_recebidas(15))}
    </div>""")


def _quando_ts(ts) -> str:
    try:
        return datetime.fromtimestamp(float(ts), agenda.TZ).strftime("%d/%m %H:%M")
    except (TypeError, ValueError, OSError):
        return ""


@app.post("/diagnostico/liberar", dependencies=[Depends(autenticar_dono)])
def diagnostico_liberar(telefone: str = Form(...)):
    from barbearia import diagnostico as dg
    dg.liberar_numero(telefone)
    return RedirectResponse(f"/diagnostico?telefone={quote(telefone)}&ok=" + quote("Bot liberado para esse número."),
                            status_code=303)


@app.post("/sinalizadas/religar", dependencies=[Depends(autenticar_dono)])
def sinalizadas_religar(telefone: str = Form(...)):
    db.pausar_bot(telefone, 0)
    return RedirectResponse("/sinalizadas", status_code=303)


@app.post("/sinalizadas/vistas", dependencies=[Depends(autenticar_dono)])
def sinalizadas_vistas():
    db.marcar_sinalizacoes_vistas()
    return RedirectResponse("/sinalizadas", status_code=303)


@app.post("/agenda/falta")
def agenda_falta(
    id: int = Form(...), data: str = Form(...), avisar: str = Form("0"),
    user: dict[str, Any] = Depends(autenticar),
):
    ag_antes = _agendamento_permitido(user, id)
    try:
        r = agenda.marcar_falta(id)
    except agenda.ErroAgenda as exc:
        return RedirectResponse(f"/?data={quote(data)}&erro=" + quote(str(exc)), status_code=303)
    if avisar in ("1", "on", "true", "sim"):
        cfg = autonomia.falta()
        txt = autonomia.montar_aviso(
            estilo=cfg.get("estilo") or "ia",
            modelo=cfg.get("modelo") or "",
            tarefa="Avisar falta no horário e oferecer remarcar.",
            nome=(r.get("nome") or "").split(" ")[0] or "cliente",
            servico=r.get("servico") or "",
            barbeiro=r.get("barbeiro") or "",
        )
        if (txt or "").strip():
            _enviar_whats_cliente(r["telefone"], txt.strip())
    # Falta libera o horário · mesma paridade do cancelamento com a lista de espera.
    try:
        from barbearia import ferramentas
        data_iso = ((ag_antes or {}).get("inicio") or "")[:10] or data
        barbeiro = r.get("barbeiro") or (ag_antes or {}).get("barbeiro")
        if data_iso and barbeiro:
            ferramentas.avisar_lista_espera(data_iso, barbeiro, _enviar_whats_cliente)
    except Exception:  # noqa: BLE001
        logging.getLogger("painel").exception(
            "Falha ao avisar lista de espera após falta #%s", id,
        )
    return RedirectResponse(f"/?data={quote(data)}", status_code=303)


@app.post("/agenda/trocar")
def agenda_trocar(
    id_a: int = Form(...), id_b: int = Form(...), data: str = Form(...),
    avisar: str = Form("0"),
    user: dict[str, Any] = Depends(autenticar),
):
    _exigir_dono(user)
    _agendamento_permitido(user, id_a)
    _agendamento_permitido(user, id_b)
    try:
        agenda.trocar_horarios(id_a, id_b)
    except agenda.ErroAgenda as exc:
        return RedirectResponse(f"/?data={quote(data)}&erro=" + quote(str(exc)), status_code=303)
    if avisar in ("1", "on", "true", "sim"):
        for aid in (id_a, id_b):
            ag = agenda.obter_agendamento(aid)
            if not ag:
                continue
            ini = datetime.strptime(ag["inicio"], "%Y-%m-%d %H:%M")
            txt = (
                f"Fala {(ag.get('nome_cliente') or '').split(' ')[0] or 'cliente'}! "
                f"Seu horário foi ajustado para {agenda.DIAS_SEMANA[ini.weekday()]} "
                f"{ini.strftime('%d/%m')} às {ini.strftime('%H:%M')} "
                f"com {ag.get('barbeiro')}."
            )
            _enviar_whats_cliente(ag["telefone"], txt)
    return RedirectResponse(f"/?data={quote(data)}&ok=marcado", status_code=303)


def _html_almoco_bloco(prefix: str, bloco: dict | None) -> str:
    ini = e((bloco or {}).get("inicio") or "12:00")
    fim = e((bloco or {}).get("fim") or "13:00")
    return (
        f'<div><label>Início</label><input type=time name="{prefix}_inicio" value="{ini}"></div>'
        f'<div><label>Fim</label><input type=time name="{prefix}_fim" value="{fim}"></div>'
    )


def _btn_remover_bloqueio(r: dict) -> str:
    return (
        f"<form method=post action=/desbloquear style='margin:0'>"
        f"<input type=hidden name=bloqueio_id value={int(r['id'])}>"
        f"<input type=hidden name=data value={e(r['data'])}>"
        f"<input type=hidden name=barbeiro value=\"{e(r['barbeiro'] or '')}\">"
        f"<input type=hidden name=hora_inicio value=\"{e(r.get('hora_inicio') or '')}\">"
        f"<input type=hidden name=hora_fim value=\"{e(r.get('hora_fim') or '')}\">"
        f"<button type=submit class=perigo>Tirar</button></form>"
    )


def _linhas_almoco_por_dia(
    por_dia: dict,
    *,
    action_tirar: str,
    extra_hidden: str = "",
) -> str:
    """Tabela do que está personalizado por dia + botão Tirar."""
    linhas = ""
    for i, nome_dia in enumerate(agenda.DIAS_SEMANA):
        if str(i) not in (por_dia or {}):
            continue
        bloco = por_dia.get(str(i))
        txt = "sem almoço" if bloco is None else f"{bloco['inicio']}·{bloco['fim']}"
        linhas += (
            f"<tr><td>{e(nome_dia)}</td><td>{e(txt)}</td>"
            f"<td><form method=post action={action_tirar} style='margin:0'>"
            f"{extra_hidden}"
            f"<input type=hidden name=weekday value={i}>"
            f"<button type=submit class=perigo>Tirar</button></form></td></tr>"
        )
    if not linhas:
        return "<p class=vazio>Nenhum dia personalizado. Vale o almoço fixo.</p>"
    return (
        "<table><tr><th>Dia</th><th>Almoço</th><th></th></tr>"
        + linhas + "</table>"
    )


@app.get("/bloqueios")
def ver_bloqueios(
    user: dict[str, Any] = Depends(autenticar),
    ok: str | None = None,
    erro: str | None = None,
    almoco_de: str | None = None,
    data: str | None = None,
):
    rows = agenda.listar_bloqueios_futuros()
    nome_fix = (user.get("barbeiro_nome") or "").strip()
    so_eu = user.get("papel") == "barbeiro" and bool(nome_fix)
    equipe = db.listar_barbeiros()
    if so_eu:
        rows = [r for r in rows if (r["barbeiro"] or "") == nome_fix]
        quem = (
            f'<div><label>Quem</label><select name=barbeiro>'
            f'<option selected value="{e(nome_fix)}">{e(nome_fix)}</option></select></div>'
        )
        titulo = "Bloquear ou liberar horário"
        ajuda = (
            "Pode ser <b>dia inteiro</b> (folga) ou <b>só um pedaço</b> "
            "(fora da barbearia). Depois dá para tirar na lista abaixo."
        )
    else:
        opcoes = "".join(f"<option>{e(b)}</option>" for b in equipe)
        quem = (
            f'<div><label>Quem</label><select name=barbeiro>'
            f'<option value="">Barbearia toda</option>{opcoes}</select></div>'
        )
        titulo = "Bloquear ou liberar horário"
        ajuda = (
            "Escolha <b>dia inteiro</b> (fecha / folga) ou <b>só um horário</b> "
            "(ninguém marca naquele pedaço). Na lista, use <b>Tirar</b> para liberar de novo."
        )

    def _faixa(r) -> str:
        hi, hf = (r.get("hora_inicio") or ""), (r.get("hora_fim") or "")
        if hi and hf:
            return f"{hi}·{hf}"
        return "dia inteiro"

    linhas = "".join(
        f"<tr><td>{e(r['data'])}</td><td>{e(r['barbeiro'] or 'Barbearia toda')}</td>"
        f"<td>{e(_faixa(r))}</td><td>{e(r['motivo'] or '')}</td>"
        f"<td>{_btn_remover_bloqueio(r)}</td></tr>"
        for r in rows
    )
    aviso = ""
    if ok:
        aviso = f"<p class=ok>{e(ok)}</p>"
    if erro:
        aviso = f"<p class=erro>{e(erro)}</p>"

    card_almoco = _card_almoco_grade(equipe, so_eu=so_eu, nome_fix=nome_fix, alvo=almoco_de)
    _data_prefill = ""
    if data:
        try:
            _d0 = agenda.ler_data(data)
            if _d0 >= agenda.agora().date():
                _data_prefill = _d0.isoformat()
        except Exception:  # noqa: BLE001
            _data_prefill = ""

    corpo = f"""{aviso}
    <section class="page-head">
      <span class="eyebrow">DIA A DIA</span>
      <h1>Folgas e bloqueios</h1>
      <p>Feche um dia, dê folga a um barbeiro ou segure um horário. O bot respeita na hora.</p>
    </section>
    <div class=card><h3>{titulo}</h3>
    <p class=vazio>{ajuda}</p>
    <form method=post action=/bloquear class=form-row>
    <div><label>Data</label><input type=date name=data required
      min="{agenda.agora().date().isoformat()}" value="{e(_data_prefill)}"></div>
    {quem}
    <div><label>Tipo</label>
      <select name=tipo id=tipo-bloqueio>
        <option value=dia>Dia inteiro (folga / fechado)</option>
        <option value=faixa>Só um horário (ausência)</option>
      </select>
    </div>
    <div><label>Início</label><input type=time name=hora_inicio id=hora-inicio></div>
    <div><label>Fim</label><input type=time name=hora_fim id=hora-fim></div>
    <div><label>Motivo</label><input name=motivo placeholder="Folga, dentista, fora…"></div>
    <button type=submit>Colocar bloqueio</button></form>
    <p class=vazio>Em “só um horário”, preencha início e fim. Ex.: dentista das 13:00 às 16:00 ·
    a manhã e o resto da tarde seguem livres.</p>
    <script>
    (function(){{
      var t=document.getElementById('tipo-bloqueio'); if(!t) return;
      var ini=document.getElementById('hora-inicio'), fim=document.getElementById('hora-fim');
      function sync(){{
        var faixa=t.value==='faixa';
        [ini,fim].forEach(function(x){{ x.closest('div').style.display=faixa?'':'none'; x.required=faixa; }});
      }}
      t.addEventListener('change',sync); sync();
    }})();
    </script>
    </div>
    {card_almoco}
    <div class=card><h3>O que está bloqueado (pode tirar)</h3>
    {"<table><tr><th>Data</th><th>Quem</th><th>Horário</th><th>Motivo</th><th></th></tr>"
    + linhas + "</table>" if rows else "<p class=vazio>Nada bloqueado à frente.</p>"}
    </div>"""
    return pagina("Folgas e feriados", corpo)


def _grade_almoco_atual(alvo: str, equipe: dict) -> dict[int, tuple[str, dict | None]]:
    """Por dia: ('com', bloco) | ('sem', None) | ('herda', bloco do salão)."""
    sal = db.almoco_salao()

    def do_salao(wd: int) -> dict | None:
        if sal.get("modo") == "por_dia" and str(wd) in (sal.get("por_dia") or {}):
            return (sal.get("por_dia") or {}).get(str(wd))
        return sal.get("fixo")

    out: dict[int, tuple[str, dict | None]] = {}
    for wd in range(7):
        if not alvo:
            b = do_salao(wd)
            out[wd] = ("com", b) if b else ("sem", None)
            continue
        info = equipe.get(alvo) or {}
        por = info.get("almoco_por_dia") or {}
        if str(wd) in por:
            b = por[str(wd)]
            out[wd] = ("com", b) if b else ("sem", None)
        elif info.get("almoco"):
            out[wd] = ("com", info["almoco"])
        else:
            out[wd] = ("herda", do_salao(wd))
    return out


def _card_almoco_grade(equipe: dict, *, so_eu: bool, nome_fix: str, alvo: str | None) -> str:
    alvo = nome_fix if so_eu else (alvo if alvo in equipe else "")
    grade = _grade_almoco_atual(alvo, equipe)
    try:
        func = autonomia.horarios_funcionamento()
    except Exception:  # noqa: BLE001
        func = {}
    linhas = ""
    for wd in range(7):
        modo, bloco = grade[wd]
        ini = (bloco or {}).get("inicio") or "12:00"
        fim = (bloco or {}).get("fim") or "13:00"
        aberto = func.get(wd) if func else True
        opcoes = [("com", "Tem almoço"), ("sem", "Sem pausa")]
        if alvo:
            if modo != "herda":
                rot_sal = "Igual ao salão"
            elif bloco:
                rot_sal = f"Igual ao salão ({ini}·{fim})"
            else:
                rot_sal = "Igual ao salão (sem pausa)"
            opcoes.append(("herda", rot_sal))
        ops = "".join(
            f'<option value={v}{" selected" if v == modo else ""}>{e(t)}</option>' for v, t in opcoes
        )
        linhas += f"""
        <div class="alm-dia{' alm-fechado' if not aberto else ''}" data-modo="{modo}">
          <b>{e(agenda.DIAS_SEMANA[wd].capitalize())}{'' if aberto else ' <small>(fechado)</small>'}</b>
          <select name=modo_{wd} aria-label="Almoço de {e(agenda.DIAS_SEMANA[wd])}">{ops}</select>
          <span class=alm-horas><input type=time name=ini_{wd} value="{e(ini)}" aria-label="Início">
          <span>até</span><input type=time name=fim_{wd} value="{e(fim)}" aria-label="Fim"></span>
        </div>"""
    if so_eu:
        seletor = f'<input type=hidden name=alvo value="{e(nome_fix)}">'
        titulo = "Meu almoço"
    else:
        ops_alvo = '<option value="">Salão (vale para todos)</option>' + "".join(
            f'<option value="{e(b)}"{" selected" if b == alvo else ""}>{e(b)}</option>'
            for b in equipe
        )
        seletor = (
            '<div><label>De quem</label><select name=alvo id=alm-alvo '
            'onchange="location.href=\'/bloqueios?almoco_de=\'+encodeURIComponent(this.value)'
            '+\'#almoco\'">' + ops_alvo + "</select></div>"
        )
        titulo = "Almoço"
    ajuda = (
        "Escolha por dia. <b>Sem pausa</b> = dá para marcar do abre ao fecha."
        if not alvo else
        f"<b>Igual ao salão</b> segue o almoço da casa. Mude só os dias em que {e(alvo)} é diferente."
    )
    return f"""
    <div class=card id=almoco><h3>{titulo}</h3>
    <p class=vazio>{ajuda} Horário de funcionamento fica em
    <a class=text-link href="/configuracoes#funcionamento">Automações</a>.</p>
    <form method=post action=/bloqueios/almoco-grade class=stack-form id=form-almoco>
      {seletor}
      <div class=alm-grade>{linhas}</div>
      <button type=button class=alm-copiar id=alm-copiar>Usar o horário de terça em todos os dias</button>
      <button type=submit>Salvar almoço</button>
    </form>
    <script>
    (function(){{
      var f=document.getElementById('form-almoco'); if(!f) return;
      function sync(){{
        f.querySelectorAll('.alm-dia').forEach(function(l){{
          var m=l.querySelector('select').value; l.dataset.modo=m;
        }});
      }}
      f.addEventListener('change',sync); sync();
      document.getElementById('alm-copiar').addEventListener('click',function(){{
        var ini=f['ini_1'].value, fim=f['fim_1'].value;
        for(var i=0;i<7;i++){{
          f['ini_'+i].value=ini; f['fim_'+i].value=fim;
          if(!f.querySelectorAll('.alm-dia')[i].classList.contains('alm-fechado')) f['modo_'+i].value='com';
        }}
        sync();
      }});
    }})();
    </script>
    </div>"""


@app.post("/bloqueios/almoco-grade")
async def salvar_almoco_grade(request: Request, user: dict[str, Any] = Depends(autenticar)):
    form = await request.form()
    alvo = str(form.get("alvo") or "").strip()
    if user.get("papel") == "barbeiro":
        fixo = (user.get("barbeiro_nome") or "").strip()
        if not fixo or alvo.lower() != fixo.lower():
            raise HTTPException(403, "Só o próprio almoço.")
        alvo = fixo
    volta = "/bloqueios" + (f"?almoco_de={quote(alvo)}" if alvo else "") + "#almoco"
    sep = "&" if "?" in volta.split("#")[0] else "?"
    base, _, ancora = volta.partition("#")
    por_dia: dict[str, dict | None] = {}
    try:
        for wd in range(7):
            modo = str(form.get(f"modo_{wd}") or "sem")
            if modo == "herda" and alvo:
                continue
            if modo == "com":
                ini, fim = str(form.get(f"ini_{wd}") or ""), str(form.get(f"fim_{wd}") or "")
                if not ini or not fim or ini >= fim:
                    raise ValueError(
                        f"{agenda.DIAS_SEMANA[wd].capitalize()}: o fim do almoço precisa ser depois do início."
                    )
                por_dia[str(wd)] = {"inicio": ini, "fim": fim}
            else:
                por_dia[str(wd)] = None
        if alvo:
            db.salvar_almoco_barbeiro(alvo, almoco=None, almoco_por_dia=por_dia)
        else:
            blocos = list(por_dia.values())
            if all(b == blocos[0] for b in blocos):
                db.salvar_almoco_salao(modo="fixo", fixo=blocos[0], por_dia={})
            else:
                db.salvar_almoco_salao(modo="por_dia", fixo=None, por_dia=por_dia)
    except ValueError as exc:
        return RedirectResponse(f"{base}{sep}erro={quote(str(exc))}#{ancora}", status_code=303)
    quem = alvo or "do salão"
    return RedirectResponse(f"{base}{sep}ok={quote('Almoço ' + quem + ' salvo.')}#{ancora}",
                            status_code=303)


@app.post("/bloquear")
def bloquear(
    data: str = Form(...),
    barbeiro: str = Form(""),
    motivo: str = Form(""),
    tipo: str = Form("dia"),
    hora_inicio: str = Form(""),
    hora_fim: str = Form(""),
    user: dict[str, Any] = Depends(autenticar),
):
    if user.get("papel") == "barbeiro":
        fixo = (user.get("barbeiro_nome") or "").strip()
        if not fixo:
            raise HTTPException(403, "Conta de barbeiro sem profissional ligado.")
        barbeiro = fixo
    hi = hora_inicio or None
    hf = hora_fim or None
    if (tipo or "dia") != "faixa":
        hi, hf = None, None
    elif not hi or not hf:
        return RedirectResponse(
            "/bloqueios?erro=" + quote("Para bloquear só um horário, informe início e fim."),
            status_code=303,
        )
    try:
        afetados = agenda.bloquear(
            data, barbeiro or None, motivo or None,
            hora_inicio=hi, hora_fim=hf,
        )
    except agenda.ErroAgenda as exc:
        return RedirectResponse(
            "/bloqueios?erro=" + quote(str(exc)), status_code=303,
        )
    if not afetados:
        return RedirectResponse("/bloqueios?ok=" + quote("Bloqueio colocado."), status_code=303)
    lista = "".join(f"<li>{e(a['inicio'])} - {e(a['barbeiro'])} - {e(a['nome_cliente'] or '')} "
                    f"({e(a['telefone'])})</li>" for a in afetados)
    return pagina("Atenção", f"<div class=card><h3>Bloqueado, mas já tinha gente marcada</h3>"
                             f"<p>Fale com esses clientes para remarcar:</p><ul>{lista}</ul>"
                             f"<a href=/bloqueios>Voltar</a></div>")


@app.post("/desbloquear")
def desbloquear(
    data: str = Form(""),
    barbeiro: str = Form(""),
    hora_inicio: str = Form(""),
    hora_fim: str = Form(""),
    bloqueio_id: str = Form(""),
    user: dict[str, Any] = Depends(autenticar),
):
    if user.get("papel") == "barbeiro":
        fixo = (user.get("barbeiro_nome") or "").strip()
        if not fixo:
            raise HTTPException(403, "Conta de barbeiro sem profissional ligado.")
        if bloqueio_id.strip().isdigit():
            rows = agenda.listar_bloqueios_futuros()
            alvo = next((r for r in rows if int(r["id"]) == int(bloqueio_id)), None)
            if not alvo or (alvo.get("barbeiro") or "") != fixo:
                raise HTTPException(403, "Você só remove o próprio bloqueio.")
        elif (barbeiro or "").strip() != fixo:
            raise HTTPException(403, "Você só remove a própria folga.")
        barbeiro = fixo
    bid = int(bloqueio_id) if bloqueio_id.strip().isdigit() else None
    n = agenda.desbloquear(
        data or None, barbeiro or None,
        hora_inicio=hora_inicio or None, hora_fim=hora_fim or None,
        bloqueio_id=bid,
    )
    if not n:
        return RedirectResponse(
            "/bloqueios?erro=" + quote("Não achei esse bloqueio."),
            status_code=303,
        )
    return RedirectResponse("/bloqueios?ok=" + quote("Bloqueio tirado."), status_code=303)


@app.post("/bloqueios/almoco-salao")
def salvar_almoco_salao_rota(
    acao: str = Form("salvar_fixo"),
    fixo_inicio: str = Form(""),
    fixo_fim: str = Form(""),
    user: dict[str, Any] = Depends(autenticar_dono),
):
    del user
    atual = db.almoco_salao()
    por = atual.get("por_dia") or {}
    if acao == "limpar_fixo":
        db.salvar_almoco_salao(modo="fixo", fixo=None, por_dia=por)
        return RedirectResponse(
            "/bloqueios?ok=" + quote("Sem almoço: agenda contínua do abre ao fecha."),
            status_code=303,
        )
    if acao == "usar_fixo":
        db.salvar_almoco_salao(modo="fixo", fixo=atual.get("fixo"), por_dia=por)
        return RedirectResponse("/bloqueios?ok=" + quote("Modo fixo ativado."), status_code=303)
    # salvar_fixo
    db.salvar_almoco_salao(
        modo="fixo",
        fixo={"inicio": fixo_inicio, "fim": fixo_fim} if fixo_inicio and fixo_fim else None,
        por_dia=por,
    )
    return RedirectResponse("/bloqueios?ok=" + quote("Almoço fixo salvo."), status_code=303)


@app.post("/bloqueios/almoco-salao-dia")
def salvar_almoco_salao_dia(
    weekday: int = Form(...),
    inicio: str = Form(""),
    fim: str = Form(""),
    acao: str = Form("definir"),
    user: dict[str, Any] = Depends(autenticar_dono),
):
    del user
    atual = db.almoco_salao()
    por = dict(atual.get("por_dia") or {})
    chave = str(int(weekday))
    if acao == "sem_almoco":
        por[chave] = None
    else:
        por[chave] = {"inicio": inicio, "fim": fim}
    db.salvar_almoco_salao(modo="por_dia", fixo=atual.get("fixo"), por_dia=por)
    return RedirectResponse("/bloqueios?ok=" + quote("Almoço do dia colocado."), status_code=303)


@app.post("/bloqueios/almoco-salao-dia-tirar")
def tirar_almoco_salao_dia(
    weekday: int = Form(...),
    user: dict[str, Any] = Depends(autenticar_dono),
):
    del user
    atual = db.almoco_salao()
    por = dict(atual.get("por_dia") or {})
    por.pop(str(int(weekday)), None)
    modo = "por_dia" if por else "fixo"
    db.salvar_almoco_salao(modo=modo, fixo=atual.get("fixo"), por_dia=por)
    return RedirectResponse("/bloqueios?ok=" + quote("Personalização do dia tirada."), status_code=303)


@app.post("/bloqueios/almoco-barbeiro")
def salvar_almoco_barbeiro_rota(
    barbeiro: str = Form(...),
    acao: str = Form("salvar_fixo"),
    fixo_inicio: str = Form(""),
    fixo_fim: str = Form(""),
    user: dict[str, Any] = Depends(autenticar),
):
    if user.get("papel") == "barbeiro":
        fixo = (user.get("barbeiro_nome") or "").strip()
        if not fixo or fixo.lower() != (barbeiro or "").strip().lower():
            raise HTTPException(403, "Só o próprio almoço.")
        barbeiro = fixo
    try:
        if acao == "herdar":
            db.salvar_almoco_barbeiro(barbeiro, limpar=True)
            msg = "Almoço personalizado tirado (herda o salão)."
        else:
            db.salvar_almoco_barbeiro(
                barbeiro,
                almoco={"inicio": fixo_inicio, "fim": fixo_fim},
            )
            msg = "Almoço fixo do profissional salvo."
    except ValueError as exc:
        return RedirectResponse("/bloqueios?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/bloqueios?ok=" + quote(msg), status_code=303)


@app.post("/bloqueios/almoco-barbeiro-dia")
def salvar_almoco_barbeiro_dia(
    barbeiro: str = Form(...),
    weekday: int = Form(...),
    inicio: str = Form(""),
    fim: str = Form(""),
    acao: str = Form("definir"),
    user: dict[str, Any] = Depends(autenticar),
):
    if user.get("papel") == "barbeiro":
        fixo = (user.get("barbeiro_nome") or "").strip()
        if not fixo or fixo.lower() != (barbeiro or "").strip().lower():
            raise HTTPException(403, "Só o próprio almoço.")
        barbeiro = fixo
    equipe = db.listar_barbeiros()
    chave = next((k for k in equipe if k.lower() == barbeiro.lower()), None)
    if not chave:
        return RedirectResponse("/bloqueios?erro=" + quote("Profissional não encontrado."), status_code=303)
    por = dict(equipe[chave].get("almoco_por_dia") or {})
    k = str(int(weekday))
    if acao == "sem_almoco":
        por[k] = None
    else:
        por[k] = {"inicio": inicio, "fim": fim}
    try:
        db.salvar_almoco_barbeiro(chave, almoco_por_dia=por)
    except ValueError as exc:
        return RedirectResponse("/bloqueios?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/bloqueios?ok=" + quote("Almoço do dia colocado."), status_code=303)


@app.post("/bloqueios/almoco-barbeiro-dia-tirar")
def tirar_almoco_barbeiro_dia(
    barbeiro: str = Form(...),
    weekday: int = Form(...),
    user: dict[str, Any] = Depends(autenticar),
):
    if user.get("papel") == "barbeiro":
        fixo = (user.get("barbeiro_nome") or "").strip()
        if not fixo or fixo.lower() != (barbeiro or "").strip().lower():
            raise HTTPException(403, "Só o próprio almoço.")
        barbeiro = fixo
    equipe = db.listar_barbeiros()
    chave = next((k for k in equipe if k.lower() == barbeiro.lower()), None)
    if not chave:
        return RedirectResponse("/bloqueios?erro=" + quote("Profissional não encontrado."), status_code=303)
    por = dict(equipe[chave].get("almoco_por_dia") or {})
    por.pop(str(int(weekday)), None)
    try:
        db.salvar_almoco_barbeiro(chave, almoco_por_dia=por)
    except ValueError as exc:
        return RedirectResponse("/bloqueios?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/bloqueios?ok=" + quote("Personalização do dia tirada."), status_code=303)


def _html_endereco_com_cep(
    *,
    partes: dict[str, str] | None = None,
    endereco_atual: str = "",
    required: bool = True,
    prefixo_id: str = "",
) -> str:
    """Bloco de endereço: CEP preenche rua/bairro/cidade/UF (API de CEP)."""
    p = partes or {}
    pid = prefixo_id
    req = " required" if required else ""
    return f"""
      <h3 style="margin:14px 0 8px">Endereço</h3>
      <p class=vazio>Digite o <b>CEP</b> · a API preenche rua, bairro, cidade e UF.
      Depois é só o número.</p>
      <label for={pid}cep>CEP</label>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <input id={pid}cep name=cep maxlength=9 inputmode=numeric
         value="{e(p.get('cep') or '')}" placeholder="00000-000"
         style="flex:1;min-width:140px" autocomplete=postal-code>
        <button type=button id={pid}cep_buscar class="btn-leve">Buscar CEP</button>
      </div>
      <p class=vazio id={pid}cep_status style="margin-top:6px">Aguardando CEP…</p>
      <details class="ajuste-fino"><summary>Rua, número, bairro e cidade</summary>
      <div class=form-row>
        <div>
          <label for={pid}logradouro>Rua / logradouro</label>
          <input id={pid}logradouro name=logradouro maxlength=120
           value="{e(p.get('logradouro') or '')}" placeholder="Preenchido pelo CEP">
        </div>
        <div>
          <label for={pid}numero>Número</label>
          <input id={pid}numero name=numero maxlength=20
           value="{e(p.get('numero') or '')}" placeholder="123">
        </div>
      </div>
      <div class=form-row>
        <div>
          <label for={pid}complemento>Complemento</label>
          <input id={pid}complemento name=complemento maxlength=60
           value="{e(p.get('complemento') or '')}" placeholder="Sala, loja…">
        </div>
        <div>
          <label for={pid}bairro>Bairro</label>
          <input id={pid}bairro name=bairro maxlength=80
           value="{e(p.get('bairro') or '')}" placeholder="Preenchido pelo CEP">
        </div>
      </div>
      <div class=form-row>
        <div>
          <label for={pid}cidade>Cidade</label>
          <input id={pid}cidade name=cidade maxlength=80
           value="{e(p.get('cidade') or '')}" placeholder="Preenchido pelo CEP">
        </div>
        <div>
          <label for={pid}uf>UF</label>
          <input id={pid}uf name=uf maxlength=2
           value="{e(p.get('uf') or '')}" placeholder="BA" style="text-transform:uppercase">
        </div>
      </div>
      </details>
      <label for={pid}endereco>Endereço completo
        <span class=vazio>(montado automático · pode ajustar)</span></label>
      <input id={pid}endereco name=endereco maxlength=200{req}
       value="{e(endereco_atual)}"
       placeholder="Rua Exemplo, 123 - Centro - Feira de Santana/BA">
      <script>
      (function () {{
        var p = {json.dumps(pid)};
        function el(n) {{ return document.getElementById(p + n); }}
        function soDigitos(v) {{ return String(v || "").replace(/\\D/g, "").slice(0, 8); }}
        function mascaraCep(v) {{
          var d = soDigitos(v);
          return d.length > 5 ? d.slice(0, 5) + "-" + d.slice(5) : d;
        }}
        function montar() {{
          var rua = (el("logradouro").value || "").trim();
          var num = (el("numero").value || "").trim();
          var comp = (el("complemento").value || "").trim();
          var bai = (el("bairro").value || "").trim();
          var cid = (el("cidade").value || "").trim();
          var uf = (el("uf").value || "").trim().toUpperCase();
          var esq = rua;
          if (num) esq = esq ? (esq + ", " + num) : num;
          if (comp) esq = esq ? (esq + " (" + comp + ")") : comp;
          var dirParts = [];
          if (bai) dirParts.push(bai);
          if (cid && uf) dirParts.push(cid + "/" + uf);
          else if (cid) dirParts.push(cid);
          else if (uf) dirParts.push(uf);
          var dir = dirParts.join(" - ");
          var full = esq && dir ? (esq + " - " + dir) : (esq || dir);
          el("endereco").value = full.slice(0, 200);
        }}
        ["logradouro","numero","complemento","bairro","cidade","uf"].forEach(function (n) {{
          el(n).addEventListener("input", montar);
        }});
        var cepInput = el("cep");
        var status = el("cep_status");
        cepInput.addEventListener("input", function () {{
          cepInput.value = mascaraCep(cepInput.value);
          if (soDigitos(cepInput.value).length === 8) buscar();
        }});
        function buscar() {{
          var d = soDigitos(cepInput.value);
          if (d.length !== 8) {{
            status.textContent = "CEP precisa ter 8 dígitos.";
            return;
          }}
          status.textContent = "Buscando CEP…";
          fetch("/api/cep/" + d, {{ credentials: "same-origin" }})
            .then(function (r) {{ return r.json(); }})
            .then(function (j) {{
              if (!j || !j.ok) {{
                status.textContent = (j && j.erro) || "CEP não encontrado.";
                return;
              }}
              el("logradouro").value = j.logradouro || "";
              el("bairro").value = j.bairro || "";
              el("cidade").value = j.cidade || "";
              el("uf").value = j.uf || "";
              cepInput.value = j.cep || mascaraCep(d);
              montar();
              status.textContent = "Endereço preenchido. Confira o número.";
              el("numero").focus();
            }})
            .catch(function () {{
              status.textContent = "Falha ao consultar o CEP. Tente de novo.";
            }});
        }}
        el("cep_buscar").addEventListener("click", function (ev) {{
          ev.preventDefault();
          buscar();
        }});
      }})();
      </script>
    """


@app.get("/api/cep/{cep}", dependencies=[Depends(autenticar_dono_ou_admin)])
def api_cep(cep: str):
    """API de CEP do painel (ViaCEP / BrasilAPI / ApiCEP) · preenche o endereço."""
    return JSONResponse(cep_mod.buscar_cep(cep))


@app.get("/api/whatsapp/numero", dependencies=[Depends(autenticar_dono)])
def api_whatsapp_numero():
    """Número do aparelho conectado na Evolution (para preencher o dono)."""
    try:
        instance = contas.instance_evolution(int(tenancy.salao_id()))
        bruto = evo.numero_conectado(instance) or ""
        if not bruto:
            return JSONResponse({
                "ok": False,
                "erro": "Nenhum aparelho conectado. Escaneie o QR em WhatsApp.",
            })
        try:
            numero = db.normalizar_telefone_br(bruto)
        except ValueError:
            numero = db.normalizar_telefone(bruto)
        return JSONResponse({"ok": True, "numero": numero, "bruto": bruto})
    except Exception:  # noqa: BLE001
        return JSONResponse({
            "ok": False,
            "erro": "Não li o número do WhatsApp agora. Tente de novo.",
        })


@app.get("/logo-salao", dependencies=[Depends(autenticar)])
def servir_logo_salao():
    """Logo do salão logado (dono ou barbeiro) · usada no chip do topo."""
    path = db.caminho_logo()
    if not path:
        raise HTTPException(404, "Salão sem logo.")
    ext = (Path(path).suffix or "").lower().lstrip(".")
    media = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "gif": "image/gif",
    }.get(ext, "application/octet-stream")
    return FileResponse(
        path,
        media_type=media,
        headers={"Cache-Control": "private, max-age=3600"},
    )


@app.get("/salao", dependencies=[Depends(autenticar_dono)])
def ver_salao(ok: str | None = None, erro: str | None = None):
    """Perfil do dono: dados do salão + chave Gemini deste perfil."""
    nome = db.nome_salao()
    end = db.endereco()
    partes = db.endereco_partes()
    tel_dono = db.telefone_dono_cadastrado()
    sid = int(tenancy.salao_id())
    gemini = contas.gemini_api_key(sid)
    gemini_mask = contas.mascarar_chave(gemini)
    instance = contas.instance_evolution(sid)
    logo_url = db.url_logo_salao()
    msg = ""
    if ok == "1":
        msg = '<p class="ok">Perfil salvo.</p>'
    if erro:
        msg = f'<p class="erro">{e(erro)}</p>'
    gemini_atual = (
        e(gemini_mask) if gemini_mask
        else ("usando padrão do servidor" if sid == 1 else "não cadastrada")
    )
    bloco_end = _html_endereco_com_cep(partes=partes, endereco_atual=end, required=True)
    wa_num = ""
    try:
        wa_num = evo.numero_conectado(instance) or ""
    except Exception:  # noqa: BLE001
        wa_num = ""
    wa_hint = (
        f'Aparelho conectado: <b>{e(wa_num)}</b> · use o botão para copiar.'
        if wa_num else
        'Conecte o WhatsApp em <a class=text-link href="/whatsapp">WhatsApp</a> '
        'para puxar o número do aparelho.'
    )
    if logo_url:
        preview = (
            f'<div class="owner-chip has-logo" id="logo-previa" aria-hidden="true">'
            f'<img src="{e(logo_url)}" alt="" width="56" height="56"></div>'
            '<label style="display:inline-flex;align-items:center;gap:8px;margin:0;font-weight:500">'
            '<input type=checkbox name=remover_logo value=1 style="width:auto;margin:0"> '
            "Remover logo atual</label>"
        )
    else:
        inicial = (nome[:1] or "S").upper()
        preview = (
            f'<div class="owner-chip" id="logo-previa" aria-hidden="true">{e(inicial)}</div>'
            '<span class=vazio style="margin:0" id="logo-previa-txt">Ainda sem logo.</span>'
        )
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">CONTA</span>
      <h1>Perfil</h1>
      <p>Dados do seu salão e a chave Gemini deste perfil.</p>
    </section>
    <div class=card>
    <h2>Seu salão</h2>
    <p class=vazio>Nome, logo e endereço aparecem no painel, nas conversas e nos lembretes.
    O WhatsApp do dono recebe #agenda e alertas.</p>
    {msg}
    <form method=post action=/salao enctype="multipart/form-data">
      <label for=nome>Nome do salão</label>
      <input id=nome name=nome maxlength=80 required value="{e(nome)}"
       placeholder="Ex.: Barbearia Navalha de Ouro">
      <label for=logo>Logo do salão</label>
      <p class=vazio>Aparece no topo do painel, ao lado do nome do salão. Prefira uma imagem
      quadrada. PNG, JPG, WEBP ou GIF · até 2&nbsp;MB.</p>
      <div class="logo-preview">{preview}</div>
      <input id=logo name=logo type=file accept="image/png,image/jpeg,image/webp,image/gif,.png,.jpg,.jpeg,.webp,.gif">
      <p class="erro" id="logo-erro" hidden></p>
      <script>
      (function(){{
        var inp=document.getElementById('logo'), prev=document.getElementById('logo-previa'),
            err=document.getElementById('logo-erro'), txt=document.getElementById('logo-previa-txt');
        if(!inp||!prev) return;
        inp.addEventListener('change',function(){{
          var f=inp.files&&inp.files[0]; err.hidden=true; if(!f) return;
          if(f.size>2*1024*1024){{ err.textContent='Imagem maior que 2 MB. Escolha uma menor.';
            err.hidden=false; inp.value=''; return; }}
          var r=new FileReader();
          r.onload=function(){{
            prev.classList.add('has-logo');
            prev.innerHTML='<img src="'+r.result+'" alt="" width="56" height="56">';
            if(txt) txt.textContent='Prévia · toque em Salvar perfil para usar.';
          }};
          r.readAsDataURL(f);
        }});
      }})();
      </script>
      {bloco_end}
      <label for=telefone_dono>WhatsApp do dono (cadastrado)</label>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <input id=telefone_dono name=telefone_dono maxlength=20 required
         value="{e(tel_dono)}" inputmode=numeric
         placeholder="75981829675 ou só o celular"
         style="flex:1;min-width:180px">
        <button type=button id=btn_wa_conectado class="btn-leve">Usar WhatsApp conectado</button>
      </div>
      <p class=vazio id=tel_dono_status style="margin-top:6px">
        Pode faltar o 55, o DDD ou o 9 · a gente completa na hora de salvar.
        {wa_hint}
      </p>
      <script>
      (function () {{
        var input = document.getElementById("telefone_dono");
        var status = document.getElementById("tel_dono_status");
        var btn = document.getElementById("btn_wa_conectado");
        if (!btn) return;
        btn.addEventListener("click", function (ev) {{
          ev.preventDefault();
          status.textContent = "Buscando número do aparelho…";
          fetch("/api/whatsapp/numero", {{ credentials: "same-origin" }})
            .then(function (r) {{ return r.json(); }})
            .then(function (j) {{
              if (!j || !j.ok || !j.numero) {{
                status.textContent = (j && j.erro) || "WhatsApp não está conectado.";
                return;
              }}
              input.value = j.numero;
              status.textContent = "Número do aparelho preenchido: " + j.numero +
                ". Confira e salve.";
            }})
            .catch(function () {{
              status.textContent = "Falha ao ler o WhatsApp conectado.";
            }});
        }});
      }})();
      </script>
      <hr style="border:0;border-top:1px solid var(--line);margin:18px 0">
      <h3>Chave Gemini</h3>
      <p class=vazio>Cole aqui a chave deste perfil
      (<a class=text-link href="https://aistudio.google.com/apikey" target=_blank rel=noopener>Google AI Studio</a>).
      Cada salão usa a sua. Atual: <b>{gemini_atual}</b></p>
      <label for=gemini>Chave Gemini</label>
      <input id=gemini name=gemini_api_key maxlength=200 autocomplete=off
       placeholder="AIza… (deixe em branco para não alterar)">
      <input type=hidden name=manter_gemini value="1">
      <p class=vazio>WhatsApp deste perfil: instância <code>{e(instance)}</code>
      · conecte em <a class=text-link href="/whatsapp">WhatsApp</a>.</p>
      <button type=submit>Salvar perfil</button>
    </form>
    </div>
    <p class=vazio style="text-align:center">O jeito do bot, lembretes e o resto ficam em
    <a class=text-link href="/configuracoes">Automações</a>.</p>"""
    return pagina("Perfil", corpo)


@app.post("/salao", dependencies=[Depends(autenticar_dono)])
async def salvar_salao(
    nome: str = Form(...),
    endereco: str = Form(...),
    telefone_dono: str = Form(...),
    cep: str = Form(""),
    logradouro: str = Form(""),
    numero: str = Form(""),
    complemento: str = Form(""),
    bairro: str = Form(""),
    cidade: str = Form(""),
    uf: str = Form(""),
    gemini_api_key: str = Form(""),
    manter_gemini: str = Form(""),
    remover_logo: str = Form(""),
    logo: UploadFile | None = File(None),
):
    nome = (nome or "").strip()[:80]
    if not nome:
        return RedirectResponse("/salao?erro=" + quote("Informe o nome do salão."), status_code=303)
    partes = {
        "cep": cep,
        "logradouro": logradouro,
        "numero": numero,
        "complemento": complemento,
        "bairro": bairro,
        "cidade": cidade,
        "uf": uf,
    }
    # Se o completo veio vazio mas o CEP montou partes, monta na hora.
    end = (endereco or "").strip()
    if not end and (logradouro or cidade):
        end = cep_mod.montar_endereco(
            logradouro=logradouro,
            numero=numero,
            complemento=complemento,
            bairro=bairro,
            cidade=cidade,
            uf=uf,
        )
    # Valida a logo antes de gravar o resto (evita perfil salvo com upload inválido).
    logo_bytes: bytes | None = None
    logo_ctype: str | None = None
    nome_arquivo = (logo.filename or "").strip() if logo is not None else ""
    if nome_arquivo:
        logo_bytes = await logo.read()
        logo_ctype = logo.content_type
        try:
            db.detectar_ext_logo(logo_bytes, logo_ctype)
        except ValueError as exc:
            return RedirectResponse("/salao?erro=" + quote(str(exc)), status_code=303)
    try:
        db.salvar_config("nome_salao", nome)
        db.salvar_endereco(end, partes=partes)
        ddd_dica = None
        try:
            inst = contas.instance_evolution(int(tenancy.salao_id()))
            ddd_dica = evo.numero_conectado(inst) or None
        except Exception:  # noqa: BLE001
            ddd_dica = None
        # Se o campo veio vazio e há aparelho conectado, usa o do QR.
        tel = (telefone_dono or "").strip()
        if not tel and ddd_dica:
            tel = ddd_dica
        db.salvar_telefone_dono(tel, ddd_dica=ddd_dica)
        # só grava Gemini se o campo veio preenchido (em branco = não altera)
        chave = (gemini_api_key or "").strip()
        if chave:
            contas.salvar_gemini_api_key(int(tenancy.salao_id()), chave)
        elif manter_gemini == "0":
            contas.salvar_gemini_api_key(int(tenancy.salao_id()), "")
        if logo_bytes is not None:
            db.salvar_logo(logo_bytes, logo_ctype)
        elif (remover_logo or "").strip() in ("1", "on", "true", "sim"):
            db.remover_logo()
    except ValueError as exc:
        return RedirectResponse("/salao?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/salao?ok=1", status_code=303)


def _radio(nome: str, valor: str, atual: str, rotulo: str) -> str:
    chk = " checked" if atual == valor else ""
    return (
        f'<label><input type=radio name="{e(nome)}" value="{e(valor)}"{chk}> '
        f"{e(rotulo)}</label>"
    )


def _choice(nome: str, valor: str, atual: str, titulo: str, dica: str) -> str:
    chk = " checked" if atual == valor else ""
    return (
        f'<label class="choice-card"><input type=radio name="{e(nome)}" value="{e(valor)}"{chk}>'
        f"<strong>{e(titulo)}</strong><span>{e(dica)}</span></label>"
    )


def _chip(nome: str, valor: str, atual: str, rotulo: str) -> str:
    chk = " checked" if str(atual) == str(valor) else ""
    return (
        f'<label><input type=radio name="{e(nome)}" value="{e(valor)}"{chk}> '
        f"{e(rotulo)}</label>"
    )


def _amostras_personalidade(ia: dict) -> str:
    """Balões de exemplo para cada personalidade · o dono vê o jeito antes de escolher."""
    from barbearia import frases
    nome_ia = (ia.get("nome_assistente") or "").strip() or config.NOME_ATENDENTE
    base = {**frases.EXEMPLO, "salao": db.nome_salao(), "ia": nome_ia, "s": ", João",
            "periodo": "Boa tarde", "periodo_min": "boa tarde"}
    blocos = ""
    for chave_p, meta in autonomia.PERSONALIDADES.items():
        if chave_p == "custom":
            form = str(ia.get("formalidade") or "equilibrado")
            estilo = "profissional" if form == "respeitoso" else "parceiro"
            cfg = {"emoji": bool(ia.get("usar_emoji")), "formalidade": form}
        else:
            estilo = chave_p
            cfg = {"emoji": bool(meta.get("usar_emoji")), "formalidade": meta.get("formalidade")}
        baloes = ""
        for chave in ("saudacao", "oferta_horarios", "marcado"):
            modelo = frases.padrao_do_estilo(chave, estilo)[0]
            if chave_p == "custom" and chave == "saudacao" and (ia.get("apresentacao") or "").strip():
                modelo = ia["apresentacao"].strip()
            try:
                txt = frases.ajustar_ao_estilo(modelo.format_map(frases._Seguro(base)), cfg)
            except (ValueError, KeyError, IndexError):
                txt = modelo
            baloes += f'<div class="bolha">{e(txt)}</div>'
        blocos += f'<div class="pers-amostra" data-pers="{chave_p}" hidden>{baloes}</div>'
    return blocos


def _estado(ligado: bool, sim: str, nao: str) -> str:
    return f'<span class="sec-estado{" on" if ligado else ""}">{e(sim if ligado else nao)}</span>'


def _pill(ligado: bool, texto: str) -> str:
    cls = "status-pill on" if ligado else "status-pill"
    return f'<span class="{cls}"><span class=dot aria-hidden=true></span>{e(texto)}</span>'


def _fmt_minutos(n: int) -> str:
    """Ex.: 30 → '30 min (meia hora)'; 120 → '120 min (2 h)'."""
    try:
        n = int(n)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return "desligado"
    if n == 30:
        return f"{n} min (meia hora)"
    if n == 60:
        return f"{n} min (1 hora)"
    if n % 60 == 0:
        h = n // 60
        return f"{n} min ({h} h)" if h != 1 else f"{n} min (1 hora)"
    if n > 60:
        h, m = divmod(n, 60)
        return f"{n} min ({h} h {m} min)"
    return f"{n} min"


def _decodificar_hist_teste_tom(dados: str) -> list | None:
    """Cookie em base64 (UTF-8) ou JSON ASCII legado."""
    try:
        bruto = base64.urlsafe_b64decode(dados.encode("ascii")).decode("utf-8")
        payload = json.loads(bruto)
    except (TypeError, ValueError, json.JSONDecodeError, UnicodeError):
        try:
            payload = json.loads(dados)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
    return payload if isinstance(payload, list) else None


def _ler_hist_teste_tom(request: Request) -> list[dict[str, str]]:
    """Histórico do preview no cookie assinado (só UI · não grava no DB)."""
    raw = (request.cookies.get(COOKIE_TESTE_TOM) or "").strip()
    if not raw or "." not in raw:
        return []
    dados, sig = raw.rsplit(".", 1)
    if not secrets.compare_digest(sig, _assinar(dados)):
        return []
    payload = _decodificar_hist_teste_tom(dados)
    if payload is None:
        return []
    return autonomia._normalizar_turnos_preview(payload)


def _cookie_hist_teste_tom(turnos: list[dict[str, str]]) -> str:
    """Base64 ASCII · cookie HTTP não aceita acento (latin-1)."""
    # Cabe em cookie de browser (~4 KB); corta turnos antigos se passar.
    atual = list(turnos)
    while True:
        dados_json = json.dumps(atual, ensure_ascii=False, separators=(",", ":"))
        b64 = base64.urlsafe_b64encode(dados_json.encode("utf-8")).decode("ascii")
        token = f"{b64}.{_assinar(b64)}"
        if len(token) <= 3500 or len(atual) <= 2:
            return token
        # Remove o par mais antigo (cliente+bot).
        atual = atual[2:] if len(atual) > 2 else atual[-2:]


def _set_cookie_teste_tom(resp: Response, request: Request, turnos: list[dict[str, str]] | None):
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http")
    proto = proto.split(",")[0].strip()
    if turnos:
        resp.set_cookie(
            COOKIE_TESTE_TOM, _cookie_hist_teste_tom(turnos),
            httponly=True, samesite="lax", secure=(proto == "https"),
            max_age=TESTE_TOM_MAX_AGE,
        )
    else:
        resp.delete_cookie(COOKIE_TESTE_TOM)


def _bloco_teste_tom(
    *,
    turnos: list[dict[str, str]] | None = None,
    erro: str = "",
    tom: str = "",
    personalidade: str = "",
) -> str:
    """Card fora do form principal · testa o tom salvo com a Gemini (multi-turno)."""
    sugestoes = [
        ("Quanto custa o corte?", "quanto custa o corte?"),
        ("Tem horário amanhã?", "tem horário amanhã de manhã?"),
        ("Onde fica?", "qual o endereço da barbearia?"),
        ("Fora do assunto", "quem ganhou o BBB ontem?"),
    ]
    chips = "".join(
        f'<button type=submit name=teste_pergunta value="{e(val)}">{e(rot)}</button>'
        for rot, val in sugestoes
    )
    turnos = turnos or []
    baloes = "".join(
        f'<div class="tom-balao {"cliente" if t.get("r") == "c" else "bot"}">'
        f'{e(t.get("t") or "")}</div>'
        for t in turnos
    )
    btn_reiniciar = (
        '<button type=submit name=acao value=limpar class=tom-reiniciar>'
        'Reiniciar conversa</button>'
    )
    chat = ""
    if baloes:
        n_pares = sum(1 for t in turnos if t.get("r") == "c")
        chat = f"""
        <div class="tom-chat" id="tom-chat-scroll" aria-live="polite">{baloes}</div>
        <div class="tom-chat-foot">
          <p class="tom-meta" style="margin:0">{n_pares} mensagem(ns) · Personalidade:
          <b>{e(personalidade or "·")}</b>
          · Tom: <b>{e(tom or "·")}</b>
          · Continua como no WhatsApp (só assuntos da barbearia).</p>
          <form method=post action=/configuracoes/teste-tom>{btn_reiniciar}</form>
        </div>
        <script>
        (function(){{var el=document.getElementById('tom-chat-scroll');
          if(el) el.scrollTop=el.scrollHeight;}})();
        </script>
        """
    elif erro:
        chat = f'<p class="erro" style="margin-top:12px">{e(erro)}</p>'
    reiniciar_ao_lado = btn_reiniciar if turnos else ""
    rotulo_btn = "Continuar conversa" if turnos else "Ver como a IA responde"
    return f"""
    <div class="card auto-sec" id="teste-tom">
      <h2>Testar tom <span class=tag>preview</span></h2>
      <p class=vazio>Ajuste personalidade/tom acima, <b>salve</b>, e converse aqui como
      se fosse o cliente · dá para mandar várias mensagens seguidas e ver o tom
      mudando ao longo da conversa (e se a IA só fala de barbearia).
      Horários usam o <b>tempo de cada serviço</b> em
      <a class=text-link href="/servicos">Serviços</a>.</p>
      <form method=post action=/configuracoes/teste-tom class=stack-form>
        <div class="tom-sugestoes" aria-label="Sugestões">{chips}</div>
        <label>Mensagem do cliente (teste)</label>
        <textarea name=teste_pergunta maxlength=500 rows=3
          placeholder="Ex.: quanto tá o degradê? Tem horário sábado?"></textarea>
        <div class="tom-acoes">
          <button type=submit>{rotulo_btn}</button>
          {reiniciar_ao_lado}
        </div>
      </form>
      {chat}
    </div>
    """


@app.get("/configuracoes", dependencies=[Depends(autenticar_dono)])
def ver_configuracoes(
    request: Request,
    ok: str | None = None,
    erro: str | None = None,
    teste_erro: str | None = None,
    teste_tom: str | None = None,
    teste_pers: str | None = None,
):
    ia = autonomia.ia()
    lem = autonomia.lembrete()
    fila = autonomia.fila()
    ret = autonomia.retencao()
    pos = autonomia.pos()
    fal = autonomia.falta()
    clube = autonomia.clube()
    fu = autonomia.followup()
    atend = autonomia.atendimento()
    msg = f'<p class="ok">{e(ok)}</p>' if ok else ""
    if erro:
        msg = f'<p class="erro">{e(erro)}</p>'
    bloco_teste = _bloco_teste_tom(
        turnos=_ler_hist_teste_tom(request),
        erro=teste_erro or "",
        tom=teste_tom or (ia.get("tom") or ""),
        personalidade=teste_pers or (ia.get("personalidade") or ""),
    )
    dias_h = ""
    for i, nome in enumerate(agenda.DIAS_SEMANA):
        custom = ia.get("horarios") or {}
        if str(i) in custom:
            bruto = custom.get(str(i))
            if not bruto or str(bruto).lower() in ("fechado", "null", "none", "-"):
                fechado, abre, fecha = True, "09:00", "19:00"
            else:
                fechado = False
                partes = str(bruto).split("-", 1)
                abre = (partes[0].strip()[:5] if partes else "09:00") or "09:00"
                fecha = (partes[1].strip()[:5] if len(partes) > 1 else "19:00") or "19:00"
        else:
            faixa = config.HORARIO_FUNCIONAMENTO.get(i)
            if faixa:
                fechado, abre, fecha = False, faixa[0], faixa[1]
            else:
                fechado, abre, fecha = True, "09:00", "19:00"
        chk = " checked" if fechado else ""
        dias_h += (
            f'<div class="hora-dia">'
            f'<span class="dia-nome">{e(nome)}</span>'
            f'<label class="chk-fechado"><input type=checkbox name="fechado_{i}" value=1{chk}>'
            f' Fechado</label>'
            f'<input type=time name="abre_{i}" value="{e(abre)}" aria-label="Abre {e(nome)}">'
            f'<span class="ate">até</span>'
            f'<input type=time name="fecha_{i}" value="{e(fecha)}" aria-label="Fecha {e(nome)}">'
            f'</div>'
        )
    pausa_min = int(ia.get("pausa_ao_responder_min") or 30)
    lem_min = int(lem.get("antecedencia_min") or 120)
    pos_min = int(pos.get("minutos_apos") or 30)
    pers_atual = str(ia.get("personalidade") or "parceiro")
    if pers_atual not in autonomia.PERSONALIDADES:
        pers_atual = "custom"
    cards_pers = "".join(
        _choice("ia_personalidade", chave, pers_atual, meta["rotulo"], meta["dica"])
        for chave, meta in autonomia.PERSONALIDADES.items()
    )
    form_atual = str(ia.get("formalidade") or "leve")
    tam_atual = str(ia.get("tamanho_resposta") or "curta")
    emoji_on = "1" if ia.get("usar_emoji") else "0"
    presets_json = json.dumps(
        {
            k: {
                "formalidade": v.get("formalidade"),
                "usar_emoji": bool(v.get("usar_emoji")),
                "tamanho_resposta": v.get("tamanho_resposta"),
                "tom": v.get("tom") or "",
            }
            for k, v in autonomia.PERSONALIDADES.items()
        },
        ensure_ascii=False,
    )
    # --- intervalo da agenda (08:00, 08:30, 09:00…) ---
    _iv = agenda.intervalo_min()
    op_intervalo = "".join(
        f'<option value="{m}"{" selected" if m == _iv else ""}>de {m} em {m} minutos</option>'
        for m in agenda.INTERVALOS_PERMITIDOS
    )
    modo_h = agenda.modo_horarios()
    _man = agenda.horarios_manuais()
    manuais_txt = ", ".join(_man)
    prev_manual = (f"{len(_man)} horário(s): " + agenda.lista_por_periodo(_man)) if _man else \
        "Quadro em branco: escreva os horários e salve."
    _base_prev = datetime(2000, 1, 1, 8, 0)
    prev_intervalo = ", ".join((_base_prev + timedelta(minutes=_iv * k)).strftime("%H:%M") for k in range(5))

    # --- "Quando o bot atende": pausa + horário por dia ---
    _ativo_now, _motivo_now = autonomia.bot_ativo_agora()
    estado_atend = _estado(_ativo_now, "Atendendo", "Em silêncio")
    pausado_val = e((atend.get("pausado_ate") or "").strip())
    usar_horario_chk = "checked" if atend.get("usar_horario") else ""
    _pausa_dt = autonomia.pausado_ate_dt()
    aviso_pausa = (
        f'<p class=vazio>Pausado até <b>{e(_pausa_dt.strftime("%d/%m às %H:%M"))}</b>. '
        'Apague o campo e salve para voltar a atender agora.</p>'
        if _pausa_dt and _ativo_now is False and "pausado" in _motivo_now else
        (f'<p class=vazio>Pausa marcada para {e(_pausa_dt.strftime("%d/%m às %H:%M"))}.</p>'
         if _pausa_dt else "")
    )
    _por_dia_atend = atend.get("por_dia") or {}
    _linhas_atend = ""
    for _i, _nome_d in enumerate(agenda.DIAS_SEMANA):
        _faixa = _por_dia_atend.get(str(_i))
        _liga = _faixa is None or (str(_faixa).strip() != "")
        _ab, _fe = "09:00", "19:00"
        if _faixa and "-" in str(_faixa):
            _p = str(_faixa).split("-", 1)
            _ab = (_p[0].strip()[:5] or "09:00")
            _fe = (_p[1].strip()[:5] or "19:00")
        _chk = " checked" if _liga else ""
        _linhas_atend += (
            f'<div class="hora-dia"><span class="dia-nome">{e(_nome_d)}</span>'
            f'<label class="chk-fechado"><input type=checkbox name="at_dia_{_i}" value=1{_chk}> Atende</label>'
            f'<input type=time name="at_abre_{_i}" value="{_ab}" aria-label="Abre {e(_nome_d)}">'
            f'<input type=time name="at_fecha_{_i}" value="{_fe}" aria-label="Fecha {e(_nome_d)}"></div>'
        )
    dias_atend = _linhas_atend

    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">AUTONOMIA</span>
      <h1>Automações</h1>
      <p>Escolha o jeito do bot e o que ele faz sozinho. Toque em cada seção para abrir.</p>
    </section>
    {msg}
    <form method=post action=/configuracoes class=stack-form>
      <div class="card auto-sec" id="personalidade">
        <h2>Personalidade do bot</h2>
        <p class=vazio>Escolha um estilo pronto ou crie o seu em <b>Personalizado</b>.</p>
        <div class=choice-grid>{cards_pers}</div>
        <div class="pers-preview" aria-live="polite">
          <small>Como o bot vai falar com o cliente</small>
          {_amostras_personalidade(ia)}
        </div>
        <div id="pers-criador" class="pers-criador">
          <h3>Monte a personalidade do seu bot</h3>
          <p class=vazio>Escreva do seu jeito. Vale na conversa com IA e nas respostas prontas.</p>
          <label>Como é o jeito da casa?</label>
          <textarea name=ia_tom maxlength=500 rows=2
            placeholder="Ex.: brincalhão, chama todo mundo de chefe, sempre volta pro horário"
            >{e(ia.get("tom") or "")}</textarea>
          <label>Como ele cumprimenta no primeiro “oi”</label>
          <input name=ia_apresentacao maxlength=200 value="{e(ia.get('apresentacao') or '')}"
            placeholder="Ex.: Fala, chefe! Aqui é o Zé da {{salao}}. Bora dar aquele tapa no visual?">
          <p class=vazio>Pode usar <code>{{s}}</code> (vira “, João”), <code>{{periodo}}</code>
          (Bom dia…), <code>{{salao}}</code> e <code>{{ia}}</code>.</p>
          <div class=form-row>
            <div><label>Expressões da casa</label>
              <input name=ia_palavras_usar maxlength=200 value="{e(ia.get('palavras_usar') or '')}"
                placeholder="chefe, tapa no visual, na régua"></div>
            <div><label>Nunca dizer</label>
              <input name=ia_palavras_evitar maxlength=200 value="{e(ia.get('palavras_evitar') or '')}"
                placeholder="mano, querido, amor"></div>
          </div>
          <label>Exemplos de como você fala (um por linha)</label>
          <textarea name=ia_exemplos maxlength=1200 rows=4
            placeholder="Fala, chefe! Sábado tá voando, garante logo o teu.&#10;Fechado! Te espero às 15h."
            >{e(ia.get("exemplos_frases") or "")}</textarea>
        </div>
        <label>Nome do assistente (opcional)</label>
        <input name=ia_nome_assistente maxlength=40
          value="{e(ia.get('nome_assistente') or '')}"
          placeholder="Ex.: Rafa, João, Atendimento da casa">
        <details class="ajuste-fino">
        <summary>Ajuste fino: formalidade, tamanho e emoji</summary>
        <label>Formalidade</label>
        <div class=chip-row>
          {_chip("ia_formalidade", "leve", form_atual, "Leve")}
          {_chip("ia_formalidade", "equilibrado", form_atual, "Equilibrado")}
          {_chip("ia_formalidade", "respeitoso", form_atual, "Respeitoso")}
        </div>
        <label>Tamanho das respostas</label>
        <div class=chip-row>
          {_chip("ia_tamanho", "curta", tam_atual, "Curtas")}
          {_chip("ia_tamanho", "media", tam_atual, "Médias")}
          {_chip("ia_tamanho", "completa", tam_atual, "Completas")}
        </div>
        <label>Emoji</label>
        <div class=chip-row>
          {_chip("ia_emoji", "1", emoji_on, "Pode usar")}
          {_chip("ia_emoji", "0", emoji_on, "Sem emoji")}
        </div>
        </details>
      </div>
      <div class="card auto-sec" id="ia-conversa">
        <h2>IA no WhatsApp {_estado(ia.get("modo") != "manual", "Respondendo", "Pausada")}</h2>
        <p class=vazio>Liga ou pausa o atendimento automático e ensina o que o bot precisa saber.</p>
        <div class=choice-grid>
          {_choice("ia_modo", "automatico", ia.get("modo") or "automatico",
                   "IA ligada", "Responde o cliente sozinha no WhatsApp.")}
          {_choice("ia_modo", "manual", ia.get("modo") or "automatico",
                   "IA pausada", "Você atende; a IA fica quieta.")}
        </div>
        <div class=choice-grid>
          {_choice("ia_confirmacao", "automatica", ia.get("confirmacao") or "automatica",
                   "Confirma sozinha", "Horário fica confirmado na hora.")}
          {_choice("ia_confirmacao", "manual", ia.get("confirmacao") or "automatica",
                   "Eu aprovo", "Fica pendente até você liberar na Agenda.")}
        </div>
        <label>Base de conhecimento (fatos do salão)</label>
        <textarea name=ia_conhecimento maxlength=4000
          placeholder="Ex.: estacionamento, Pix, kids…">{e(ia.get("conhecimento") or "")}</textarea>
        <label>Instruções extras (como se comportar)</label>
        <textarea name=ia_extras maxlength=2000
          placeholder="Ex.: não inventa promoção">{e(ia.get("instrucoes_extras") or "")}</textarea>
        <label>Se eu responder o cliente no WhatsApp, a IA fica quieta por quantos minutos?</label>
        <input name=ia_pausa_min type=number min=0 max=240 step=5
          value="{pausa_min}" aria-describedby="ajuda-pausa">
        <p class=vazio id=ajuda-pausa>Agora: <b>{e(_fmt_minutos(pausa_min))}</b>.
        Ex.: 30 = meia hora · 60 = 1 hora · 0 = a IA continua respondendo junto com você.</p>
        <label class=toggle-row style="margin-top:12px"><input type=checkbox name=ia_calar_pessoal value=1
          {"checked" if ia.get("calar_pessoal", True) else ""}>
          Conversa pessoal: o bot oferece deixar recado e passa pra mim</label>
        <p class=vazio>Quando alguém escreve sobre assunto seu (escola, família, trabalho) ou insiste em assunto
        fora da barbearia, o bot pergunta uma vez se a pessoa quer deixar recado. O recado chega no seu
        WhatsApp com nome e número dela, e o bot fica quieto nesse número por 12h. Os textos ficam em
        Respostas prontas (Assunto pessoal, Recado anotado).</p>
      </div>
      <div class="card auto-sec" id="funcionamento">
        <h2>Horário de funcionamento</h2>
        <p class=vazio>Escolha de que horas até que horas o salão abre em cada dia.
        O bot só oferece vagas dentro disso. Almoço geral (pausa no meio) fica em
        <a class=text-link href="/bloqueios">Folgas</a> · se não cadastrar almoço,
        a lista vai <b>do abre ao fecha</b>, sem buraco.</p>
        {dias_h}
        <h3 style="margin-top:16px">Horários que o bot oferece</h3>
        <div class=choice-grid>
          {_choice("modo_horarios", "intervalo", modo_h, "Intervalo fixo", "De X em X minutos, do abre ao fecha.")}
          {_choice("modo_horarios", "manual", modo_h, "Horários manuais", "Você escreve cada horário.")}
        </div>
        <div id=bloco-intervalo>
          <label for=intervalo_agenda>De quanto em quanto tempo?</label>
          <select id=intervalo_agenda name=intervalo_agenda>{op_intervalo}</select>
          <p class=vazio id=prev-intervalo>Ex.: {e(prev_intervalo)}… </p>
        </div>
        <div id=bloco-manual>
          <label for=horarios_manuais>Seus horários (separe por vírgula, espaço ou linha)</label>
          <textarea id=horarios_manuais name=horarios_manuais rows=4
            placeholder="08:00, 08:30, 09:00, 09:30, 10:15, 11:00, 14:00, 15:30">{e(manuais_txt)}</textarea>
          <p class=vazio id=prev-manual>{e(prev_manual)}</p>
        </div>
        <p class=vazio>O bot mostra ao cliente <b>todos</b> os horários livres, separados em manhã, tarde e
        noite. Só aparecem os que cabem no horário de funcionamento do dia e no tempo do serviço, e que
        ninguém marcou.</p>
      </div>
      <div class="card auto-sec" id="lembretes">
        <h2>Lembretes {_estado(lem.get("modo") == "automatico", "Automático", "Manual")}</h2>
        <p class=vazio>Padrão: desligado (só na Agenda). A IA continua respondendo quem manda mensagem.</p>
        <div class=choice-grid>
          {_choice("lem_modo", "manual", lem.get("modo") or "manual",
                   "Só na Agenda", "Você dispara quando quiser.")}
          {_choice("lem_modo", "automatico", lem.get("modo") or "manual",
                   "Manda sozinho", "Avisa o cliente antes do horário.")}
        </div>
        <label>Avisar o cliente com quantos minutos de antecedência?</label>
        <input name=lem_min type=number min=5 max=1440 step=5
          value="{lem_min}" aria-describedby="ajuda-lem">
        <p class=vazio id=ajuda-lem>Agora: <b>{e(_fmt_minutos(lem_min))}</b> antes do horário.
        Ex.: 120 = 2 horas antes · 60 = 1 hora antes.</p>
        <div class=chip-row>
          {_chip("lem_estilo", "ia", lem.get("estilo") or "ia", "IA humaniza")}
          {_chip("lem_estilo", "fixo", lem.get("estilo") or "ia", "Texto fixo")}
        </div>
        <label>Texto / guia do lembrete</label>
        <textarea name=lem_modelo maxlength=800
          placeholder="Use {{nome}}, {{servico}}, {{barbeiro}}, {{hora}}">{e(_me(lem.get("modelo")))}</textarea>
        <p class=vazio>Em <b>texto fixo</b>, manda isso. Em <b>IA</b>, usa como guia e reescreve natural.</p>
        <label>Link do Google Maps (opcional)</label>
        <input name=lem_maps maxlength=300 value="{e(lem.get('maps_url') or '')}">
        <label class=toggle-row><input type=checkbox name=lem_end value=1
          {"checked" if lem.get("incluir_endereco") else ""}> Incluir endereço</label>
      </div>
      <div class="card auto-sec" id="fila">
        <h2>Fila: próximo e atraso {_estado(bool(fila.get("avisar_espera")), "Avisa espera", "Manual")}</h2>
        <label class=toggle-row><input type=checkbox name=fila_espera value=1
          {"checked" if fila.get("avisar_espera") else ""}>
          Avisar lista de espera sozinho (padrão: desligado)</label>
        <p class=vazio>Se desligado, ninguém da fila recebe Zap automático em cancelamento/falta.</p>
        <div class=chip-row>
          {_chip("fila_estilo", "ia", fila.get("estilo") or "ia", "IA humaniza")}
          {_chip("fila_estilo", "fixo", fila.get("estilo") or "ia", "Texto fixo")}
        </div>
        <label>Texto / guia “chamar próximo”</label>
        <textarea name=fila_proximo maxlength=500
          placeholder="Use {{nome}}, {{servico}}, {{barbeiro}}">{e(_me(fila.get("modelo_proximo")))}</textarea>
        <label>Texto / guia “avisar atraso”</label>
        <textarea name=fila_atraso maxlength=500
          placeholder="Use {{nome}}, {{barbeiro}}, {{atraso_min}}">{e(_me(fila.get("modelo_atraso")))}</textarea>
        <p class=vazio><code>{{atraso_min}}</code> vira o número (ex.: 15) quando você avisa pela Agenda.</p>
      </div>
      <div class="card auto-sec" id="retencao">
        <h2>Clientes sumidos {_estado(ret.get("modo") == "automatico", "Automático",
                                      "Desligado" if ret.get("modo") == "off" else "Manual")}</h2>
        <div class=choice-grid>
          {_choice("ret_modo", "off", ret.get("modo") or "manual",
                   "Desligado", "Não mexe em clientes sumidos.")}
          {_choice("ret_modo", "manual", ret.get("modo") or "manual",
                   "Só manual", "Você escolhe quem convidar.")}
          {_choice("ret_modo", "automatico", ret.get("modo") or "manual",
                   "Automático", "Convida quem sumiu sozinho.")}
        </div>
        <label>Quantos dias sem corte para considerar sumido?</label>
        <input name=ret_dias type=number min=7 max=180 value="{int(ret.get('dias_sem_corte') or 20)}">
        <p class=vazio>Ex.: 20 = cliente que não corta há 20 dias ou mais.</p>
        <div class=chip-row>
          {_chip("ret_estilo", "ia", ret.get("estilo") or "ia", "IA humaniza")}
          {_chip("ret_estilo", "fixo", ret.get("estilo") or "ia", "Texto fixo")}
        </div>
        <label>Texto / guia do convite</label>
        <textarea name=ret_modelo maxlength=500 placeholder="Use {{nome}}, {{salao}}">{e(_me(ret.get("modelo")))}</textarea>
      </div>
      <div class="card auto-sec" id="faltas-pos">
        <h2>Faltas e pós atendimento {_estado(pos.get("modo") == "automatico", "Pede avaliação",
                                              "Manual" if pos.get("modo") == "manual" else "Desligado")}</h2>
        <label>Após quantas faltas passar a exigir sua aprovação no próximo horário?</label>
        <input name=fal_n type=number min=0 max=20 value="{int(fal.get('exigir_confirmacao_apos') or 2)}">
        <p class=vazio>Ex.: 2 = depois de 2 faltas o próximo horário precisa da sua ok.
        0 = não usa esse critério.</p>
        <div class=chip-row>
          {_chip("fal_estilo", "ia", fal.get("estilo") or "ia", "Falta: IA")}
          {_chip("fal_estilo", "fixo", fal.get("estilo") or "ia", "Falta: texto fixo")}
        </div>
        <label>Texto / guia da mensagem de falta</label>
        <textarea name=fal_modelo maxlength=500 placeholder="Use {{nome}}">{e(_me(fal.get("modelo")))}</textarea>
        <div class=choice-grid>
          {_choice("pos_modo", "off", pos.get("modo") or "off",
                   "Pós off", "Não pede avaliação.")}
          {_choice("pos_modo", "manual", pos.get("modo") or "off",
                   "Pós manual", "Você dispara com “Pedir avaliação” na Agenda.")}
          {_choice("pos_modo", "automatico", pos.get("modo") or "off",
                   "Pós automático", "Pede nota / Google sozinho.")}
        </div>
        <h3>Procurar conversas paradas</h3>
        <p class=vazio>Vem <b>desativado</b>. Com isso off, a IA só fala se a pessoa mandar
        mensagem. Se você ativar, o bot procura quem ficou no meio do papo e manda um toque
        (só no mesmo número do QR conectado).</p>
        <div class=choice-grid>
          {_choice("fu_modo", "off", fu.get("modo") or "off",
                   "Desativado (padrão)", "Não procura conversa parada sozinho.")}
          {_choice("fu_modo", "automatico", fu.get("modo") or "off",
                   "Ativado", "Procura e retoma conversa parada.")}
        </div>
        <label>Quantos minutos depois do horário pedir avaliação / Google?</label>
        <input name=pos_min type=number min=5 max=1440 step=5
          value="{pos_min}" aria-describedby="ajuda-pos">
        <p class=vazio id=ajuda-pos>Agora: <b>{e(_fmt_minutos(pos_min))}</b> depois do fim do corte.
        Ex.: 30 = meia hora depois · 60 = 1 hora depois.</p>
        <div class=chip-row>
          {_chip("pos_estilo", "ia", pos.get("estilo") or "ia", "Pós: IA")}
          {_chip("pos_estilo", "fixo", pos.get("estilo") or "ia", "Pós: texto fixo")}
        </div>
        <label>Link Google (avaliações)</label>
        <input name=pos_link maxlength=300 value="{e(pos.get('link_google') or '')}">
        <label>Texto / guia pós-atendimento</label>
        <textarea name=pos_modelo maxlength=500
          placeholder="Use {{nome}}, {{barbeiro}}, {{link_google}}">{e(_me(pos.get("modelo")))}</textarea>
      </div>
      <div class="card auto-sec" id="clube">
        <h2>Clube de assinatura {_estado(bool(clube.get("ativo")), "Ativo", "Desligado")}</h2>
        <label class=toggle-row><input type=checkbox name=clube_ativo value=1
          {"checked" if clube.get("ativo") else ""}> Ativar Clube (padrão: desligado)</label>
        <div class=choice-grid>
          {_choice("clube_cob", "manual", clube.get("cobranca_modo") or "manual",
                   "Cobrança manual", "Você manda o Pix quando quiser.")}
          {_choice("clube_cob", "automatico", clube.get("cobranca_modo") or "manual",
                   "Cobrança automática", "Avisa antes do vencimento sozinho.")}
        </div>
        <div class=chip-row>
          {_chip("clube_estilo", "ia", clube.get("estilo") or "ia", "IA humaniza")}
          {_chip("clube_estilo", "fixo", clube.get("estilo") or "ia", "Texto fixo")}
        </div>
        <label>Avisar quantos dias antes do vencimento?</label>
        <input name=clube_dias type=number min=0 max=14
          value="{int(clube.get('dias_antes_cobranca') or 2)}">
        <p class=vazio>Ex.: 2 = manda o Pix 2 dias antes de vencer a mensalidade.</p>
        <label>Chave Pix</label>
        <input name=clube_pix maxlength=200 value="{e(clube.get('pix') or '')}">
        <label>Texto / guia da cobrança</label>
        <textarea name=clube_modelo maxlength=500
          placeholder="Use {{nome}}, {{plano}}, {{valor}}, {{pix}}">{e(_me(clube.get("modelo_cobranca")))}</textarea>
        <p class=vazio>Com o Clube ligado, aparece o menu <a class=text-link href="/clube">Clube</a>.</p>
      </div>
      <div class=sticky-save>
        <button type=submit>Salvar automações</button>
      </div>
    </form>

    <div class="card" id="atendimento-bot">
      <h2>Quando o bot atende {estado_atend}</h2>
      <p class=vazio>Por padrão o bot responde a qualquer hora. Aqui você pode pausar até uma data
      (feriado/férias) e definir um horário de atendimento por dia. Fora disso ele fica em silêncio ·
      as mensagens continuam no seu WhatsApp para você ver depois.</p>
      <form method=post action=/configuracoes/atendimento class=stack-form>
        <label>Pausar o atendimento até (deixe em branco para não pausar)</label>
        <input type="datetime-local" name="pausado_ate" value="{pausado_val}">
        {aviso_pausa}
        <label class=toggle-row style="margin-top:12px"><input type=checkbox name=usar_horario value=1
          {usar_horario_chk}> Usar horário de atendimento por dia</label>
        <p class=vazio>Se desligado, o bot atende o dia todo (quando não estiver pausado).</p>
        <div class="atend-dias">{dias_atend}</div>
        <button type=submit>Salvar atendimento</button>
      </form>
    </div>
    {bloco_teste}
    <script>
    (function () {{
      var presets = {presets_json};
      function marcar(nome, valor) {{
        var el = document.querySelector('input[name="' + nome + '"][value="' + valor + '"]');
        if (el) el.checked = true;
      }}
      // Seções recolhidas: só a Personalidade abre de cara (página ficava com 11 telas)
      document.querySelectorAll('.auto-sec').forEach(function (sec) {{
        var h = sec.querySelector('h2'); if (!h) return;
        h.setAttribute('role', 'button'); h.tabIndex = 0;
        if (sec.id !== 'personalidade' && location.hash !== '#' + sec.id) sec.classList.add('fechada');
        function alternar() {{ sec.classList.toggle('fechada'); }}
        h.addEventListener('click', alternar);
        h.addEventListener('keydown', function (ev) {{
          if (ev.key === 'Enter' || ev.key === ' ') {{ ev.preventDefault(); alternar(); }}
        }});
      }});
      var criador = document.getElementById('pers-criador');
      function mostrar() {{
        var sel = document.querySelector('input[name="ia_personalidade"]:checked');
        var v = sel ? sel.value : 'parceiro';
        document.querySelectorAll('.pers-amostra').forEach(function (b) {{
          b.hidden = b.dataset.pers !== v;
        }});
        if (criador) criador.hidden = v !== 'custom';
      }}
      mostrar();
      document.querySelectorAll('input[name="ia_personalidade"]').forEach(function (radio) {{
        radio.addEventListener('change', mostrar);
        radio.addEventListener('change', function () {{
          var p = presets[radio.value];
          if (!p) return;
          marcar('ia_formalidade', p.formalidade || 'leve');
          marcar('ia_tamanho', p.tamanho_resposta || 'curta');
          marcar('ia_emoji', p.usar_emoji ? '1' : '0');
          var tom = document.querySelector('textarea[name="ia_tom"]');
          if (tom && radio.value !== 'custom' && p.tom) tom.value = p.tom;
        }});
      }});
    }})();
    </script>
    """
    return pagina("Automações", corpo)


@app.post("/configuracoes/atendimento", dependencies=[Depends(autenticar_dono)])
async def salvar_atendimento_bot(request: Request):
    form = await request.form()
    por_dia = {}
    for i in range(7):
        if form.get(f"at_dia_{i}") in ("1", "on", "true"):
            ab = (form.get(f"at_abre_{i}") or "").strip()[:5]
            fe = (form.get(f"at_fecha_{i}") or "").strip()[:5]
            por_dia[str(i)] = f"{ab}-{fe}" if ab and fe and ab < fe else ""
        else:
            por_dia[str(i)] = ""  # dia desligado
    pausado = (form.get("pausado_ate") or "").strip().replace(" ", "T")[:16]
    autonomia.salvar_atendimento({
        "pausado_ate": pausado,
        "usar_horario": form.get("usar_horario") in ("1", "on", "true"),
        "por_dia": por_dia,
    })
    return RedirectResponse("/configuracoes?ok=1#atendimento-bot", status_code=303)


@app.post("/configuracoes", dependencies=[Depends(autenticar_dono)])
async def salvar_configuracoes(request: Request):
    form = await request.form()
    if form.get("intervalo_agenda"):
        with contextlib.suppress(ValueError, agenda.ErroAgenda):
            agenda.salvar_intervalo(int(form.get("intervalo_agenda")))
    if form.get("modo_horarios"):
        agenda.salvar_modo_horarios(str(form.get("modo_horarios")), str(form.get("horarios_manuais") or ""))
    from barbearia import frases
    apres = (form.get("ia_apresentacao") or "").strip()
    erros_apres = frases.validar("saudacao", [apres]) if apres else []
    if erros_apres:
        return RedirectResponse(
            "/configuracoes?erro=" + quote("Cumprimento: " + " ".join(erros_apres)) + "#personalidade",
            status_code=303)
    horarios = {}
    for i in range(7):
        if form.get(f"fechado_{i}"):
            horarios[str(i)] = None
            continue
        # Compat: ainda aceita hora_0="09:00-19:00" se vier de cliente antigo
        legado = (form.get(f"hora_{i}") or "").strip()
        if legado:
            horarios[str(i)] = (
                None if legado.lower() in ("fechado", "null", "none", "-") else legado
            )
            continue
        abre = (form.get(f"abre_{i}") or "").strip()[:5]
        fecha = (form.get(f"fecha_{i}") or "").strip()[:5]
        if abre and fecha:
            horarios[str(i)] = f"{abre}-{fecha}"
        else:
            horarios[str(i)] = None
    autonomia.salvar_ia({
        "modo": form.get("ia_modo") or "automatico",
        "confirmacao": form.get("ia_confirmacao") or "automatica",
        "personalidade": form.get("ia_personalidade") or "parceiro",
        "formalidade": form.get("ia_formalidade") or "leve",
        "usar_emoji": (form.get("ia_emoji") or "1") in ("1", "on", "true", "True"),
        "tamanho_resposta": form.get("ia_tamanho") or "curta",
        "nome_assistente": form.get("ia_nome_assistente") or "",
        "tom": form.get("ia_tom") or "",
        "apresentacao": (form.get("ia_apresentacao") or "").strip()[:200],
        "palavras_usar": (form.get("ia_palavras_usar") or "").strip()[:200],
        "palavras_evitar": (form.get("ia_palavras_evitar") or "").strip()[:200],
        "exemplos_frases": (form.get("ia_exemplos") or "").strip()[:1200],
        "conhecimento": form.get("ia_conhecimento") or "",
        "instrucoes_extras": form.get("ia_extras") or "",
        "pausa_ao_responder_min": form.get("ia_pausa_min") or 30,
        "calar_pessoal": form.get("ia_calar_pessoal") in ("1", "on"),
        "horarios": horarios,
    })
    autonomia.salvar_lembrete({
        "modo": form.get("lem_modo") or "manual",
        "estilo": form.get("lem_estilo") or "ia",
        "antecedencia_min": form.get("lem_min") or 120,
        "modelo": autonomia.modelo_para_salvar(form.get("lem_modelo")),
        "maps_url": form.get("lem_maps") or "",
        "incluir_endereco": form.get("lem_end") in ("1", "on"),
    })
    autonomia.salvar_fila({
        "estilo": form.get("fila_estilo") or "ia",
        "avisar_espera": form.get("fila_espera") in ("1", "on"),
        "modelo_proximo": autonomia.modelo_para_salvar(form.get("fila_proximo")),
        "modelo_atraso": autonomia.modelo_para_salvar(form.get("fila_atraso")),
    })
    autonomia.salvar_followup({
        "modo": form.get("fu_modo") or "off",
    })
    autonomia.salvar_retencao({
        "modo": form.get("ret_modo") or "manual",
        "estilo": form.get("ret_estilo") or "ia",
        "dias_sem_corte": form.get("ret_dias") or 20,
        "modelo": autonomia.modelo_para_salvar(form.get("ret_modelo")),
    })
    autonomia.salvar_falta({
        "estilo": form.get("fal_estilo") or "ia",
        "exigir_confirmacao_apos": form.get("fal_n") or 2,
        "modelo": autonomia.modelo_para_salvar(form.get("fal_modelo")),
    })
    autonomia.salvar_pos({
        "modo": form.get("pos_modo") or "off",
        "estilo": form.get("pos_estilo") or "ia",
        "minutos_apos": form.get("pos_min") or 30,
        "link_google": form.get("pos_link") or "",
        "modelo": autonomia.modelo_para_salvar(form.get("pos_modelo")),
    })
    autonomia.salvar_clube({
        "ativo": form.get("clube_ativo") in ("1", "on"),
        "cobranca_modo": form.get("clube_cob") or "manual",
        "estilo": form.get("clube_estilo") or "ia",
        "dias_antes_cobranca": form.get("clube_dias") or 2,
        "pix": form.get("clube_pix") or "",
        "modelo_cobranca": autonomia.modelo_para_salvar(form.get("clube_modelo")),
    })
    return RedirectResponse("/configuracoes?ok=" + quote("Automações salvas."), status_code=303)


@app.post("/configuracoes/teste-tom", dependencies=[Depends(autenticar_dono)])
async def post_teste_tom(request: Request):
    """Preview multi-turno: dono conversa como cliente e vê o tom salvo."""
    form = await request.form()
    if (form.get("acao") or "").strip() == "limpar":
        resp = RedirectResponse("/configuracoes#teste-tom", status_code=303)
        _set_cookie_teste_tom(resp, request, None)
        return resp
    pergunta = (form.get("teste_pergunta") or "").strip()
    hist = _ler_hist_teste_tom(request)
    resultado = autonomia.preview_resposta_cliente(pergunta, historico=hist)
    if resultado.get("ok"):
        qs = (
            "teste_tom=" + quote(resultado.get("tom") or "")
            + "&teste_pers=" + quote(resultado.get("personalidade") or "")
        )
        resp = RedirectResponse(f"/configuracoes?{qs}#teste-tom", status_code=303)
        _set_cookie_teste_tom(resp, request, resultado.get("turnos") or [])
        return resp
    qs = "teste_erro=" + quote(resultado.get("erro") or "Não deu para testar.")
    resp = RedirectResponse(f"/configuracoes?{qs}#teste-tom", status_code=303)
    return resp


@app.get("/respostas", dependencies=[Depends(autenticar_dono)])
def ver_respostas(ok: str | None = None, erro: str | None = None, aberto: str | None = None):
    from barbearia import frases
    msg = ""
    if ok:
        msg = f'<p class="ok">{e(ok)}</p>'
    if erro:
        msg = f'<p class="erro">{e(erro)}</p>'
    estilo_cfg = frases.config_estilo()
    rot_estilo = frases.ROTULOS_ESTILO.get(estilo_cfg["estilo"], estilo_cfg["estilo"])
    grupos_html = ""
    for grupo in frases.GRUPOS:
        itens = [(k, v) for k, v in frases.PADRAO.items() if v["grupo"] == grupo]
        cards = ""
        n_pers = 0
        for chave, meta in itens:
            versoes = frases.versoes(chave)
            pers = frases.personalizada(chave)
            n_pers += pers
            campos = " ".join(
                f'<code>{{{e(c)}}}</code>' for c in meta["campos"]
            )
            exemplo = frases.exemplo(versoes[0]) if versoes else ""
            if exemplo and not pers:
                exemplo = frases.ajustar_ao_estilo(exemplo, estilo_cfg)
            texto_area = "\n\n".join(versoes)
            busca = e((meta["titulo"] + " " + meta["quando"] + " " + " ".join(versoes)).lower())
            restaurar = (
                f'<button type=submit form="rest-{chave}" class="btn-leve" '
                f"onclick=\"return confirm('Voltar ao texto padrão?')\">Voltar ao padrão</button>"
                f'<form id="rest-{chave}" method=post action=/respostas/restaurar>'
                f'<input type=hidden name=chave value="{chave}"></form>'
                if pers else ""
            )
            cards += f"""
            <details class="resp-item" id="{chave}" data-busca="{busca}">
              <summary class="resp-topo"><h3>{e(meta['titulo'])}</h3>
                {'<span class="selo selo-clube">Sua versão</span>' if pers else ''}</summary>
              <p class="vazio">{e(meta['quando'])} · {len(versoes)} versão(ões) · o bot sorteia
                uma e não repete a última pro mesmo cliente.</p>
              <form method=post action=/respostas/salvar class=stack-form>
                <input type=hidden name=chave value="{chave}">
                <textarea name=textos rows="{min(12, 2 + len(versoes) * 2)}"
                  aria-label="Versões de {e(meta['titulo'])}">{e(texto_area)}</textarea>
                <p class="resp-campos">Campos: {campos}</p>
                <div class="resp-exemplo"><small>Como o cliente vê (exemplo)</small>{e(exemplo)}</div>
                <div class="resp-acoes"><button type=submit>Salvar</button>{restaurar}</div>
              </form>
            </details>"""
        abre = " open" if aberto == grupo or (erro and aberto == grupo) else ""
        selo = f' <span class="selo selo-clube">{n_pers} sua(s)</span>' if n_pers else ""
        grupos_html += (
            f'<details class="card resp-grupo"{abre}><summary><b>{e(grupo)}</b>{selo}'
            f'<span class="vazio"> · {len(itens)} situações</span></summary>{cards}</details>'
        )
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">AUTONOMIA</span>
      <h1>Respostas prontas</h1>
      <p>O que o bot manda quando a IA não responde (sem chave, sem cota ou fora do ar).
      Mesmo sem IA ele consulta a agenda, marca, remarca e cancela · aqui você escolhe as palavras.</p>
    </section>
    {msg}
    <div class="card resp-estilo"><p>Personalidade ativa: <b>{e(rot_estilo)}</b>
    {"· sem emoji" if not estilo_cfg["emoji"] else "· com emoji"}
    {"· linguagem formal" if estilo_cfg["formalidade"] == "respeitoso" else ""}.
    As respostas padrão abaixo já seguem esse jeito. Trocou a personalidade em
    <a class=text-link href="/configuracoes">Automações</a>? Elas mudam junto ·
    só as que você reescreveu ficam do seu jeito.</p></div>
    <div class="card"><p class="vazio">Cada versão fica separada por uma <b>linha em branco</b>.
    Escreva do jeito que você fala com o cliente. Os campos entre chaves, como
    <code>{{s}}</code> e <code>{{hora}}</code>, são preenchidos sozinhos: <code>{{s}}</code> vira
    “, João” (ou nada, se o bot ainda não sabe o nome) · use colado, ex.: <code>Fechado{{s}}!</code></p></div>
    <div class="card resp-busca">
      <input type=search id=resp-busca placeholder="Buscar situação ou palavra (ex.: preço, cancelar, desculpa)"
        aria-label="Buscar respostas" autocomplete=off>
      <small class=vazio id=resp-contador></small>
    </div>
    {grupos_html}
    <script>
    (function(){{
      var q=document.getElementById('resp-busca'), c=document.getElementById('resp-contador');
      var itens=[].slice.call(document.querySelectorAll('.resp-item'));
      var grupos=[].slice.call(document.querySelectorAll('.resp-grupo'));
      function filtrar(){{
        var t=(q.value||'').trim().toLowerCase(), n=0;
        itens.forEach(function(i){{
          var ok=!t||(i.getAttribute('data-busca')||'').indexOf(t)>=0;
          i.hidden=!ok; if(ok) n++;
        }});
        grupos.forEach(function(g){{
          var tem=g.querySelector('.resp-item:not([hidden])'); g.hidden=!tem;
          if(t&&tem) g.open=true;
        }});
        c.textContent=t?(n+' situação(ões) encontrada(s)'):(itens.length+' situações no total');
      }}
      q.addEventListener('input',filtrar); filtrar();
      if(location.hash){{ var a=document.querySelector(location.hash); if(a&&a.tagName==='DETAILS') a.open=true; }}
    }})();
    </script>"""
    return pagina("Respostas prontas", corpo)


@app.post("/respostas/salvar", dependencies=[Depends(autenticar_dono)])
def salvar_respostas(chave: str = Form(...), textos: str = Form("")):
    from barbearia import frases
    meta = frases.PADRAO.get(chave)
    if not meta:
        return RedirectResponse("/respostas?erro=" + quote("Situação desconhecida."), status_code=303)
    grupo = quote(meta["grupo"])
    versoes = frases.separar_versoes(textos)
    erros = frases.validar(chave, versoes)
    if erros:
        return RedirectResponse(
            f"/respostas?aberto={grupo}&erro=" + quote(f"{meta['titulo']}: " + " ".join(erros))
            + f"#{chave}", status_code=303)
    padrao = [v.strip() for v in frases.padrao_do_estilo(chave)]
    frases.salvar(chave, None if versoes == padrao else versoes)
    aviso = "voltou ao padrão" if not versoes else "salva"
    return RedirectResponse(
        f"/respostas?aberto={grupo}&ok=" + quote(f"{meta['titulo']}: {aviso}.") + f"#{chave}",
        status_code=303)


@app.post("/respostas/restaurar", dependencies=[Depends(autenticar_dono)])
def restaurar_respostas(chave: str = Form(...)):
    from barbearia import frases
    meta = frases.PADRAO.get(chave) or {}
    frases.salvar(chave, None)
    return RedirectResponse(
        f"/respostas?aberto={quote(meta.get('grupo') or '')}&ok="
        + quote(f"{meta.get('titulo', 'Resposta')}: voltou ao padrão.") + f"#{chave}",
        status_code=303)


@app.get("/clientes-sumidos", dependencies=[Depends(autenticar_dono)])
def ver_clientes_sumidos(ok: str | None = None):
    cfg = autonomia.retencao()
    dias = int(cfg.get("dias_sem_corte") or 20)
    lista = agenda.clientes_sumidos(dias)
    log_convite = autonomia.convite_resgate_log()
    hoje = agenda.agora().date()
    msg = f'<p class="ok">{e(ok)}</p>' if ok else ""

    def _dias_desde(iso: str) -> int:
        try:
            return (hoje - datetime.strptime(iso[:10], "%Y-%m-%d").date()).days
        except ValueError:
            return 0

    # só dá para convidar quem tem WhatsApp de verdade e não é "sem bot"
    def _contatavel(tel: str) -> bool:
        return bool(tel) and not db.telefone_ficticio(tel) and not db.eh_sem_bot(tel)

    total = len(lista)
    contataveis = [c for c in lista if _contatavel(c["telefone"])]
    a_convidar = [c for c in contataveis if log_convite.get(c["telefone"], "") != hoje.isoformat()]
    valor_parado = sum(float(c.get("ticket") or 0) for c in lista)

    tiles = f"""
    <section class="metrics" aria-label="Resumo">
      <article class="metric hero"><div class="label"><span>Sumidos</span></div>
        <strong>{total}</strong><p>sem corte há +{dias} dias</p></article>
      <article class="metric"><div class="label"><span>Dá para chamar</span></div>
        <strong>{len(a_convidar)}</strong><p>com WhatsApp, ainda não hoje</p></article>
      <article class="metric"><div class="label"><span>Valor parado</span></div>
        <strong>{_brl(valor_parado)}</strong><p>ticket médio somado</p></article>
    </section>"""

    linhas = ""
    for c in lista:
        tel = c["telefone"]
        nome = c.get("nome") or _tel_bonito(tel)
        d = _dias_desde(c.get("ultimo") or "")
        convidado_hoje = log_convite.get(tel, "") == hoje.isoformat()
        if not _contatavel(tel):
            acao = '<span class="vazio">sem WhatsApp</span>'
        elif convidado_hoje:
            acao = '<span class="selo selo-ok">convidado hoje</span>'
        else:
            acao = (
                '<form method=post action=/clientes-sumidos/convidar style="display:inline">'
                f'<input type=hidden name=telefone value="{e(tel)}">'
                '<button class="btn-leve" type=submit>Convidar</button></form>'
            )
        linhas += (
            '<li><div>'
            f'<b>{e(nome)}</b> <small>há {d} dias · {_brl(c.get("ticket") or 0)}</small>'
            f'<div class="trecho">{e(_tel_bonito(tel))}</div></div>{acao}</li>'
        )
    lista_html = (f'<ul class="sinal-lista">{linhas}</ul>'
                  if lista else '<p class="vazio">Ninguém sumido neste critério. 👏</p>')

    convidar_todos = ""
    if a_convidar:
        convidar_todos = (
            '<form method=post action=/clientes-sumidos/convidar-todos '
            f'onsubmit="return confirm(\'Convidar {len(a_convidar)} cliente(s) agora?\')">'
            f'<button type=submit>Convidar todos ({len(a_convidar)})</button></form>'
            '<p class="vazio">Sai aos poucos pela fila do WhatsApp. Quem já foi convidado hoje não '
            'recebe de novo.</p>'
        )

    return pagina("Clientes sumidos", f"""
    <section class="page-head">
      <span class="eyebrow">RETENÇÃO</span>
      <h1>Clientes sumidos</h1>
      <p>Sem corte há mais de {dias} dias e sem horário marcado. Ajuste o prazo em
      <a class=text-link href="/configuracoes">Automações</a>.</p>
    </section>
    {msg}
    {tiles}
    <div class=card>{convidar_todos}{lista_html}</div>
    """)


@app.post("/clientes-sumidos/convidar", dependencies=[Depends(autenticar_dono)])
def convidar_cliente_sumido(telefone: str = Form(...)):
    cfg = autonomia.retencao()
    cli = db.obter_cliente(telefone) or {}
    txt = autonomia.montar_aviso(
        estilo=cfg.get("estilo") or "ia",
        modelo=cfg.get("modelo") or "",
        tarefa="Convidar cliente sumido a voltar e marcar horário.",
        nome=(cli.get("nome") or "").split(" ")[0] or "cliente",
    )
    if (txt or "").strip():
        _enviar_whats_cliente(telefone, txt.strip())
        autonomia.registrar_convite_resgate(telefone)
    return RedirectResponse(
        "/clientes-sumidos?ok=" + quote("Convite enviado."), status_code=303,
    )


@app.post("/clientes-sumidos/convidar-todos", dependencies=[Depends(autenticar_dono)])
def convidar_todos_sumidos():
    cfg = autonomia.retencao()
    dias = int(cfg.get("dias_sem_corte") or 20)
    log_convite = autonomia.convite_resgate_log()
    hoje = agenda.agora().date().isoformat()
    enviados = 0
    for c in agenda.clientes_sumidos(dias):
        tel = c["telefone"]
        if db.telefone_ficticio(tel) or db.eh_sem_bot(tel):
            continue
        if log_convite.get(tel, "") == hoje:
            continue
        cli = db.obter_cliente(tel) or {}
        txt = autonomia.montar_aviso(
            estilo=cfg.get("estilo") or "ia", modelo=cfg.get("modelo") or "",
            tarefa="Convidar cliente sumido a voltar e marcar horário.",
            nome=(cli.get("nome") or "").split(" ")[0] or "cliente",
        )
        if not (txt or "").strip():
            continue
        _enviar_whats_cliente(tel, txt.strip())
        autonomia.registrar_convite_resgate(tel)
        enviados += 1
    return RedirectResponse(
        "/clientes-sumidos?ok=" + quote(f"{enviados} convite(s) na fila."), status_code=303,
    )


@app.get("/clube", dependencies=[Depends(autenticar_dono)])
def ver_clube(ok: str | None = None, erro: str | None = None):
    if not autonomia.clube().get("ativo"):
        return RedirectResponse(
            "/configuracoes?erro=" + quote("Ative o Clube em Automações primeiro."),
            status_code=303,
        )
    msg = f'<p class="ok">{e(ok)}</p>' if ok else ""
    if erro:
        msg = f'<p class="erro">{e(erro)}</p>'
    planos = db.listar_clube_planos(so_ativos=False)
    membros = db.listar_clube_membros()
    cfg = autonomia.clube()
    pl_html = "".join(
        f"<li><b>{e(p['nome'])}</b> · {_brl(p['valor_mensal'])}/mês "
        f"(dia {int(p['dia_cobranca'])}) "
        f"<small>{e(p.get('beneficios') or '')}</small></li>"
        for p in planos
    ) or '<p class="vazio">Nenhum plano ainda.</p>'
    op_planos = "".join(
        f'<option value="{p["id"]}">{e(p["nome"])}</option>' for p in planos if p.get("ativo")
    )
    mb_html = "".join(
        "<li>"
        f'<span class="titulo">{e(m.get("nome") or m["telefone"])}</span> · '
        f'{e(m.get("plano_nome") or "")} · {_brl(m["valor"])} · '
        f'vence {e(m.get("proximo_vencimento") or "")} · '
        f'<b>{e(m.get("status_pagamento") or "")}</b> '
        f'<form method=post action=/clube/pagar style="display:inline">'
        f'<input type=hidden name=membro_id value="{m["id"]}">'
        f'<button type=submit>Marcar pago</button></form> '
        f'<form method=post action=/clube/cobrar style="display:inline">'
        f'<input type=hidden name=membro_id value="{m["id"]}">'
        f'<button type=submit>Cobrar no WhatsApp</button></form></li>'
        for m in membros
    ) or '<p class="vazio">Nenhum membro.</p>'
    return pagina("Clube", f"""
    <section class="page-head">
      <span class="eyebrow">ASSINATURA</span>
      <h1>Clube</h1>
      <p>Planos e membros. Pix: <code>{e(cfg.get("pix") or "(não cadastrado)")}</code></p>
    </section>
    {msg}
    <div class=card>
      <h2>Planos</h2>
      <ul class=gcal-lista>{pl_html}</ul>
      <form method=post action=/clube/plano class=stack-form>
        <div class=form-row>
          <div><label>Nome</label><input name=nome required maxlength=80></div>
          <div><label>Valor mensal</label><input name=valor required inputmode=decimal></div>
        </div>
        <div class=form-row>
          <div><label>Dia cobrança</label><input name=dia type=number min=1 max=28 value=10></div>
          <div><label>Benefícios</label><input name=beneficios maxlength=500></div>
        </div>
        <button type=submit>Criar plano</button>
      </form>
    </div>
    <div class=card>
      <h2>Membros</h2>
      <ul class=gcal-lista>{mb_html}</ul>
      <form method=post action=/clube/membro class=stack-form>
        <div class=form-row>
          <div><label>WhatsApp</label><input name=telefone required maxlength=20></div>
          <div><label>Nome</label><input name=nome maxlength=80></div>
        </div>
        <div class=form-row>
          <div><label>Plano</label><select name=plano_id required>{op_planos}</select></div>
          <div><label>Valor (opcional)</label><input name=valor inputmode=decimal
            placeholder="usa o do plano"></div>
        </div>
        <button type=submit>Adicionar membro</button>
      </form>
    </div>
    """)


@app.post("/clube/plano", dependencies=[Depends(autenticar_dono)])
def clube_criar_plano(
    nome: str = Form(...), valor: str = Form(...), dia: int = Form(10),
    beneficios: str = Form(""),
):
    if not autonomia.clube().get("ativo"):
        return RedirectResponse("/configuracoes", status_code=303)
    try:
        db.salvar_clube_plano(
            nome=nome, valor_mensal=float(str(valor).replace(",", ".")),
            beneficios=beneficios, dia_cobranca=dia,
        )
    except (ValueError, TypeError) as exc:
        return RedirectResponse("/clube?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/clube?ok=" + quote("Plano salvo."), status_code=303)


@app.post("/clube/membro", dependencies=[Depends(autenticar_dono)])
def clube_add_membro(
    telefone: str = Form(...), nome: str = Form(""), plano_id: int = Form(...),
    valor: str = Form(""),
):
    if not autonomia.clube().get("ativo"):
        return RedirectResponse("/configuracoes", status_code=303)
    tel = db.normalizar_telefone(telefone) or telefone.strip()
    planos = {p["id"]: p for p in db.listar_clube_planos()}
    plano = planos.get(int(plano_id))
    if not plano:
        return RedirectResponse("/clube?erro=" + quote("Plano inválido."), status_code=303)
    try:
        v = float(str(valor).replace(",", ".")) if (valor or "").strip() else float(plano["valor_mensal"])
    except ValueError:
        return RedirectResponse("/clube?erro=" + quote("Valor inválido."), status_code=303)
    hoje = agenda.agora().date()
    dia = int(plano["dia_cobranca"])
    prox = hoje.replace(day=min(dia, 28))
    if prox <= hoje:
        mes = hoje.month + 1
        ano = hoje.year + (1 if mes > 12 else 0)
        mes = 1 if mes > 12 else mes
        prox = hoje.replace(year=ano, month=mes, day=min(dia, 28))
    with db.conexao() as con:
        con.execute(
            """INSERT INTO clube_membros
               (salao_id, telefone, nome, plano_id, valor, dia_cobranca, inicio,
                proximo_vencimento, status_pagamento)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'em_dia')""",
            (
                db._sid(), tel, (nome or "").strip()[:80], int(plano_id), v,
                dia, hoje.isoformat(), prox.isoformat(),
            ),
        )
    db.salvar_cliente(tel, nome=(nome or "").strip()[:80] or None)
    return RedirectResponse("/clube?ok=" + quote("Membro adicionado."), status_code=303)


@app.post("/clube/pagar", dependencies=[Depends(autenticar_dono)])
def clube_pagar(membro_id: int = Form(...)):
    with db.conexao() as con:
        m = con.execute(
            "SELECT * FROM clube_membros WHERE salao_id = ? AND id = ?",
            (db._sid(), membro_id),
        ).fetchone()
        if not m:
            return RedirectResponse("/clube?erro=" + quote("Membro não encontrado."), status_code=303)
        hoje = agenda.agora().date()
        con.execute(
            """INSERT INTO clube_pagamentos
               (salao_id, membro_id, competencia, valor, pago_em)
               VALUES (?, ?, ?, ?, ?)""",
            (db._sid(), membro_id, hoje.isoformat()[:7], m["valor"], hoje.isoformat()),
        )
        dia = int(m["dia_cobranca"])
        mes = hoje.month + 1
        ano = hoje.year + (1 if mes > 12 else 0)
        mes = 1 if mes > 12 else mes
        prox = hoje.replace(year=ano, month=mes, day=min(dia, 28))
        con.execute(
            """UPDATE clube_membros
               SET status_pagamento = 'em_dia', proximo_vencimento = ?
               WHERE salao_id = ? AND id = ?""",
            (prox.isoformat(), db._sid(), membro_id),
        )
    return RedirectResponse("/clube?ok=" + quote("Pagamento registrado."), status_code=303)


@app.post("/clube/cobrar", dependencies=[Depends(autenticar_dono)])
def clube_cobrar(membro_id: int = Form(...)):
    cfg = autonomia.clube()
    with db.conexao() as con:
        m = con.execute(
            """SELECT m.*, p.nome AS plano_nome FROM clube_membros m
               JOIN clube_planos p ON p.id = m.plano_id
               WHERE m.salao_id = ? AND m.id = ?""",
            (db._sid(), membro_id),
        ).fetchone()
    if not m:
        return RedirectResponse("/clube?erro=" + quote("Membro não encontrado."), status_code=303)
    txt = autonomia.montar_aviso(
        estilo=cfg.get("estilo") or "ia",
        modelo=cfg.get("modelo_cobranca") or "",
        tarefa="Cobrar mensalidade do clube com Pix, educado e curto.",
        nome=(m["nome"] or "").split(" ")[0] or "cliente",
        plano=m["plano_nome"],
        valor=f"{float(m['valor']):.2f}",
        pix=cfg.get("pix") or "",
    )
    _enviar_whats_cliente(m["telefone"], txt)
    with db.conexao() as con:
        con.execute(
            "UPDATE clube_membros SET ultima_cobranca_em = ? WHERE salao_id = ? AND id = ?",
            (agenda.agora().date().isoformat(), db._sid(), membro_id),
        )
    return RedirectResponse("/clube?ok=" + quote("Cobrança enviada."), status_code=303)


@app.get("/sem-chat", dependencies=[Depends(autenticar_dono)])
def ver_sem_chat(ok: str | None = None, erro: str | None = None):
    """Números particulares: o bot não responde (amiga, família, etc.)."""
    msg = ""
    if ok == "add":
        msg = '<p class="ok">Número adicionado. O bot não vai mais responder essa conversa.</p>'
    elif ok == "rm":
        msg = '<p class="ok">Número removido. O bot volta a atender se a pessoa mandar mensagem.</p>'
    elif ok:
        msg = '<p class="ok">Salvo.</p>'
    if erro:
        msg = f'<p class="erro">{e(erro)}</p>'
    itens = db.listar_sem_bot()
    linhas = ""
    forms_rm = ""
    for i, item in enumerate(itens):
        fid = f"rm{i}"
        nome = e(item.get("nome") or "·")
        tel = e(item["telefone"])
        forms_rm += (
            f'<form id="{fid}" method=post action=/sem-chat/remover style="display:none">'
            f'<input type=hidden name=telefone value="{tel}"></form>'
        )
        linhas += (
            f"<tr><td>{tel}</td><td>{nome}</td>"
            f'<td><button class=perigo type=submit form="{fid}">Tirar</button></td></tr>'
        )
    tabela = (
        f"{forms_rm}<table><tr><th>Telefone</th><th>Quem</th><th></th></tr>{linhas}</table>"
        if itens else
        '<p class="vazio">Nenhum número ainda. Adicione amigos, família ou quem você '
        "quer atender na mão · o bot fica quieto.</p>"
    )
    corpo = f"""<div class=card>
    <h2>Sem chat (particular)</h2>
    <p class=vazio>Números nesta lista <b>não recebem resposta do bot</b>.
    Use para conversar com amiga, amigo, família etc. sem o atendimento automático entrar.
    Também dá pelo WhatsApp do dono: <code>#semchat 75999990000 Maria</code></p>
    {msg}
    {tabela}
    </div>
    <div class=card>
    <h3>Adicionar número</h3>
    <form method=post action=/sem-chat/adicionar class=form-row>
      <div><label>Telefone (com DDD)</label>
      <input name=telefone required placeholder="75999990000" inputmode=numeric></div>
      <div><label>Nome (opcional)</label>
      <input name=nome maxlength=60 placeholder="Ex.: Maria"></div>
      <div style="align-self:end"><button type=submit>Adicionar</button></div>
    </form>
    </div>"""
    return pagina("Sem chat", corpo)


@app.post("/sem-chat/adicionar", dependencies=[Depends(autenticar_dono)])
def adicionar_sem_chat(telefone: str = Form(...), nome: str = Form(""), voltar: str = Form("")):
    try:
        db.adicionar_sem_bot(telefone, nome)
    except ValueError as exc:
        return RedirectResponse("/sem-chat?erro=" + quote(str(exc)), status_code=303)
    if voltar == "/sinalizadas":
        return RedirectResponse("/sinalizadas", status_code=303)
    return RedirectResponse("/sem-chat?ok=add", status_code=303)


@app.post("/sem-chat/remover", dependencies=[Depends(autenticar_dono)])
def remover_sem_chat(telefone: str = Form(...)):
    if not db.remover_sem_bot(telefone):
        return RedirectResponse(
            "/sem-chat?erro=" + quote("Número não encontrado."), status_code=303,
        )
    return RedirectResponse("/sem-chat?ok=rm", status_code=303)


DIAS_FOLGA = [
    (0, "Seg"), (1, "Ter"), (2, "Qua"), (3, "Qui"),
    (4, "Sex"), (5, "Sáb"), (6, "Dom"),
]


@app.get("/profissionais")
def ver_profissionais(ok: str | None = None, erro: str | None = None,
                      user: dict[str, Any] = Depends(autenticar)):
    _exigir_dono(user)
    equipe = list(db.listar_barbeiros().items())
    sid = int(user["salao_id"])
    msg = ""
    if ok == "1":
        msg = '<p class="ok">Equipe salva. O WhatsApp já usa esses profissionais.</p>'
    elif ok == "add":
        msg = '<p class="ok">Profissional adicionado.</p>'
    elif ok == "rm":
        msg = '<p class="ok">Profissional removido.</p>'
    elif ok == "acesso":
        msg = '<p class="ok">Acesso do barbeiro criado. Ele já pode entrar no painel e marcar.</p>'
    elif ok == "senha":
        msg = '<p class="ok">Senha do barbeiro atualizada.</p>'
    if erro:
        msg = f'<p class="erro">{e(erro)}</p>'

    forms_rm = ""
    cards = ""
    for i, (n, info) in enumerate(equipe):
        fid = f"rm-{i}"
        folgas = set(info.get("folgas") or [])
        checks = "".join(
            f'<label><input type=checkbox name="folga_{i}" value="{d}" form="equipe"'
            f'{" checked" if d in folgas else ""}> {rot}</label>'
            for d, rot in DIAS_FOLGA
        )
        forms_rm += (
            f'<form id="{fid}" method=post action=/profissionais/remover style="display:none">'
            f'<input type=hidden name=nome value="{e(n)}"></form>'
        )
        cards += (
            f'<article class="equipe-card">'
            f'<label class="campo">Nome'
            f'<input name="nome" form="equipe" value="{e(n)}" required maxlength=60>'
            f'<input type=hidden name="nome_antigo" form="equipe" value="{e(n)}"></label>'
            f'<label class="campo">Especialidade'
            f'<input name="especialidade" form="equipe" value="{e(info.get("especialidade") or "")}" '
            f'maxlength=80 placeholder="Ex.: degradê e navalhado"></label>'
            f'<div class="equipe-folgas"><span>Folgas</span>'
            f'<div class="equipe-folgas-dias">{checks}</div></div>'
            f'<div class="equipe-acoes"><button class=perigo type=submit form="{fid}" '
            f"onclick=\"return confirm('Remover ' + {_js(n)} + ' da equipe?')\">Remover {e(n)}</button></div>"
            f"</article>"
        )

    if equipe:
        tabela = (
            f'{forms_rm}<form id="equipe" method=post action=/profissionais></form>'
            f'<div class="equipe-lista">{cards}</div>'
            f'<p style="margin-top:14px"><button type=submit form="equipe">Salvar alterações</button></p>'
        )
    else:
        tabela = '<p class=aviso>Nenhum profissional cadastrado. Adicione o primeiro abaixo.</p>'

    acessos = []
    for n, _info in equipe:
        acc = contas.acesso_barbeiro(sid, n)
        if acc:
            uid = "senha-" + "".join(c if c.isalnum() else "-" for c in str(acc["username"]))
            acessos.append(
                f"<tr><td>{e(n)}</td><td><code>{e(acc['username'])}</code></td>"
                f'<td><form method=post action=/profissionais/acesso/senha class=form-row style="margin:0">'
                f'<input type=hidden name=username value="{e(acc["username"])}">'
                f'<div class="pass-wrap" style="min-width:160px;flex:1">'
                f'<input id="{e(uid)}" name=senha type=password required minlength=4 '
                f'placeholder="nova senha" autocomplete=new-password style="margin:0">'
                f'<button type=button class="pass-toggle" data-pass-toggle="{e(uid)}" '
                f'aria-pressed="false">Mostrar</button></div>'
                f'<button type=submit>Trocar senha</button></form></td></tr>'
            )
        else:
            acessos.append(
                f"<tr><td>{e(n)}</td><td colspan=2><span class=vazio>sem acesso</span></td></tr>"
            )
    op_prof = "".join(
        f'<option value="{e(n)}">{e(n)}</option>'
        for n, _ in equipe
        if not contas.acesso_barbeiro(sid, n)
    )
    bloco_acesso = ""
    if equipe:
        disabled = "disabled" if not op_prof else ""
        opcoes = op_prof or '<option value="">Todos já têm acesso</option>'
        form_novo = (
            f"""<form method=post action=/profissionais/acesso class=form-row>
      <div><label>Profissional</label><select name=barbeiro_nome required>{opcoes}</select></div>
      <div><label>Usuário</label><input name=username required minlength=3 maxlength=40
       placeholder="rafael" autocapitalize=none spellcheck=false></div>
      <div><label for=senha-novo-acesso>Senha</label>
        <div class="pass-wrap">
          <input id=senha-novo-acesso name=senha type=password required minlength=4
           placeholder="mín. 4" autocomplete=new-password>
          <button type=button class="pass-toggle" data-pass-toggle="senha-novo-acesso"
            aria-pressed="false">Mostrar</button>
        </div>
      </div>
      <button type=submit {disabled}>Criar acesso</button>
    </form>"""
        )
        bloco_acesso = f"""
    <div class=card>
    <h3>Acesso ao painel (barbeiro)</h3>
    <p class=vazio>Com o login, o barbeiro marca horário na Agenda no próprio nome.</p>
    <div class="table-wrap"><table>
    <tr><th>Profissional</th><th>Usuário</th><th>Senha</th></tr>
    {"".join(acessos)}</table></div>
    {form_novo}
    </div>"""

    corpo = f"""<div class=card>
    <h2>Profissionais</h2>
    <p class=vazio>Adicione ou remova quem atende. O bot usa esta lista no WhatsApp.
    Folgas: dias da semana em que a pessoa não trabalha.</p>
    {msg}
    {tabela}
    </div>
    <details class="card colapso">
    <summary>Adicionar profissional</summary>
    <form method=post action=/profissionais/adicionar class=form-row>
      <div><label>Nome</label><input name=nome maxlength=60 required placeholder="Ex.: Rafael"></div>
      <div><label>Especialidade</label><input name=especialidade maxlength=80
       placeholder="Ex.: degradê e navalhado"></div>
      <button type=submit>Adicionar</button>
    </form>
    </details>
    {bloco_acesso}"""
    return pagina("Profissionais", corpo)


@app.post("/profissionais")
async def salvar_profissionais_painel(request: Request, user: dict[str, Any] = Depends(autenticar)):
    _exigir_dono(user)
    form = await request.form()
    nomes = form.getlist("nome")
    antigos = form.getlist("nome_antigo")
    especialidades = form.getlist("especialidade")
    folgas_antes = {n: set(i.get("folgas") or []) for n, i in db.listar_barbeiros().items()}
    itens: list[dict] = []
    for i, nome in enumerate(nomes):
        nome = (nome or "").strip()
        if not nome:
            continue
        esp = especialidades[i] if i < len(especialidades) else ""
        vals = form.getlist(f"folga_{i}")
        folgas = []
        for v in vals:
            with contextlib.suppress(ValueError):
                folgas.append(int(v))
        antigo_i = (antigos[i] if i < len(antigos) else "").strip()
        itens.append({"nome": nome[:60], "especialidade": (esp or "").strip()[:80], "folgas": folgas,
                      "nome_antigo": antigo_i})
    novos = [i["nome"] for i in itens]
    if len({n.lower() for n in novos}) != len(novos):
        return RedirectResponse(
            "/profissionais?erro=" + quote("Dois profissionais com o mesmo nome."), status_code=303)
    try:
        db.salvar_barbeiros(itens)
    except ValueError as exc:
        return RedirectResponse("/profissionais?erro=" + quote(str(exc)), status_code=303)
    avisos = []
    for i, item in enumerate(itens):
        antigo = (antigos[i] if i < len(antigos) else "").strip()
        if antigo and antigo != item["nome"]:
            db.renomear_barbeiro(antigo, item["nome"])
        nova_folga = set(item["folgas"]) - folgas_antes.get(antigo or item["nome"], set())
        if nova_folga:
            presos = db.futuros_com(barbeiro=item["nome"], weekdays=nova_folga)
            if presos:
                lista = ", ".join(
                    f'{p["inicio"][8:10]}/{p["inicio"][5:7]} {p["inicio"][11:]} {p["nome_cliente"]}'
                    for p in presos[:5]
                )
                avisos.append(
                    f'{item["nome"]} ficou de folga em dia com horário marcado: {lista}'
                    + ("…" if len(presos) > 5 else "") + ". Remarque com esses clientes."
                )
    if avisos:
        return RedirectResponse("/profissionais?erro=" + quote(" ".join(avisos)), status_code=303)
    return RedirectResponse("/profissionais?ok=1", status_code=303)


@app.post("/profissionais/adicionar")
def adicionar_profissional(nome: str = Form(...), especialidade: str = Form(""),
                           user: dict[str, Any] = Depends(autenticar)):
    _exigir_dono(user)
    try:
        db.adicionar_barbeiro(nome, especialidade)
    except ValueError as exc:
        return RedirectResponse("/profissionais?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/profissionais?ok=add", status_code=303)


@app.post("/profissionais/remover")
def remover_profissional(nome: str = Form(...), user: dict[str, Any] = Depends(autenticar)):
    _exigir_dono(user)
    presos = db.futuros_com(barbeiro=(nome or "").strip())
    if presos:
        return RedirectResponse("/profissionais?erro=" + quote(
            f"{nome} ainda tem {len(presos)} horário(s) marcado(s) (o próximo em "
            f"{presos[0]['inicio'][8:10]}/{presos[0]['inicio'][5:7]}). Remarque ou cancele "
            "antes de remover · ou marque as folgas dele."), status_code=303)
    try:
        if not db.remover_barbeiro(nome):
            return RedirectResponse(
                "/profissionais?erro=" + quote("Profissional não encontrado."),
                status_code=303,
            )
    except ValueError as exc:
        return RedirectResponse("/profissionais?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/profissionais?ok=rm", status_code=303)


@app.post("/profissionais/acesso")
def criar_acesso_barbeiro(
    barbeiro_nome: str = Form(...),
    username: str = Form(...),
    senha: str = Form(...),
    user: dict[str, Any] = Depends(autenticar),
):
    _exigir_dono(user)
    try:
        contas.criar_barbeiro(username, senha, int(user["salao_id"]), barbeiro_nome)
    except ValueError as exc:
        return RedirectResponse("/profissionais?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/profissionais?ok=acesso", status_code=303)


@app.post("/profissionais/acesso/senha")
def senha_acesso_barbeiro(
    username: str = Form(...),
    senha: str = Form(...),
    user: dict[str, Any] = Depends(autenticar),
):
    _exigir_dono(user)
    alvo = contas.obter_usuario(username)
    if not alvo or alvo.get("papel") != "barbeiro" or int(alvo.get("salao_id") or 0) != int(user["salao_id"]):
        return RedirectResponse(
            "/profissionais?erro=" + quote("Acesso de barbeiro não encontrado."),
            status_code=303,
        )
    try:
        contas.alterar_senha(username, senha)
    except ValueError as exc:
        return RedirectResponse("/profissionais?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/profissionais?ok=senha", status_code=303)


@app.get("/servicos", dependencies=[Depends(autenticar_dono)])
def ver_servicos(ok: str | None = None, erro: str | None = None):
    """Serviços: preço + tempo (min) · a agenda usa essa duração."""
    tabela = list(db.listar_servicos().items())
    msg = ""
    if ok == "1":
        msg = (
            '<p class="ok">Salvo. WhatsApp e agenda já usam esses preços e '
            'tempos de serviço.</p>'
        )
    elif ok == "add":
        msg = '<p class="ok">Serviço adicionado · duração já vale na agenda.</p>'
    elif ok == "rm":
        msg = '<p class="ok">Serviço removido da tabela.</p>'
    if erro:
        msg = f'<p class="erro">{e(erro)}</p>'

    forms_rm = ""
    linhas = ""
    for i, (n, (p, m)) in enumerate(tabela):
        fid = f"rm-svc-{i}"
        forms_rm += (
            f'<form id="{fid}" method=post action=/servicos/remover style="display:none">'
            f'<input type=hidden name=nome value="{e(n)}"></form>'
        )
        linhas += (
            f'<tr><td><input name="nome" form="valores" value="{e(n)}" required maxlength=80>'
            f'<input type=hidden name="nome_antigo" form="valores" value="{e(n)}"></td>'
            f'<td data-label="Preço (R$)"><input name="preco" form="valores" type="number" step="0.01" min="0" '
            f'value="{p:.2f}" required></td>'
            f'<td data-label="Tempo (min)"><input name="minutos" form="valores" type="number" step="5" min="5" max="480" '
            f'value="{m}" required aria-label="Tempo em minutos de {e(n)}">'
            f'<span class="vazio" style="display:block;margin-top:4px;font-size:12px">'
            f'{int(m)} min</span></td>'
            f'<td><button class=perigo type=submit form="{fid}" '
            f"onclick=\"return confirm('Remover ' + {_js(n)} + '?')\" aria-label=\"Remover {e(n)}\">✕</button></td></tr>"
        )

    if tabela:
        lista = (
            f'{forms_rm}<form id="valores" method=post action=/servicos></form>'
            f'<div class="table-wrap servicos-tabela"><table>'
            f'<tr><th>Serviço</th><th>Preço (R$)</th>'
            f'<th>Tempo (min)</th><th></th></tr>'
            f'{linhas}</table></div>'
            f'<p class=vazio style="margin-top:10px">O <b>tempo</b> é a base da agenda: '
            f'Corte 30&nbsp;min e Corte+Barba 50&nbsp;min liberam horários diferentes. '
            f'O WhatsApp e o teste de tom usam o que você salvar aqui.</p>'
            f'<p style="margin-top:14px"><button type=submit form="valores">'
            f'Salvar preços e tempos</button></p>'
        )
    else:
        lista = '<p class=aviso>Nenhum serviço na tabela. Adicione o primeiro abaixo.</p>'

    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">CASA</span>
      <h1>Serviços</h1>
      <p>Preço e <b>tempo de cada serviço</b> · a agenda só oferece horário em que
      essa duração cabe. Estoque de produtos fica em outra tela.</p>
    </section>
    <div class=card>
    <h2>Lista do salão</h2>
    <p class=vazio>Ajuste o tempo (ex.: 30, 40, 60 min), salve, e a IA passa a marcar
    com base nisso. Use <b>Adicionar</b> ou <b>Remover</b> quando precisar.</p>
    {msg}
    {lista}
    </div>
    <details class="card colapso">
    <summary>Adicionar serviço</summary>
    <form method=post action=/servicos/adicionar class=form-row>
      <div><label>Nome</label><input name=nome maxlength=80 required placeholder="Ex.: Corte kids"></div>
      <div><label>Preço (R$)</label><input name=preco type=number step=0.01 min=0 required placeholder="35,00"></div>
      <div><label>Tempo (min)</label><input name=minutos type=number step=5 min=5 max=480 required value=30
        placeholder="30"></div>
      <button type=submit>Adicionar</button>
    </form>
    <p class=vazio style="margin-top:8px">Dica: serviço mais longo = menos encaixes no dia.</p>
    </details>"""
    return pagina("Serviços", corpo)


@app.post("/servicos", dependencies=[Depends(autenticar_dono)])
async def salvar_servicos_painel(request: Request):
    form = await request.form()
    nomes = form.getlist("nome")
    antigos = form.getlist("nome_antigo")
    precos = form.getlist("preco")
    minutos = form.getlist("minutos")
    itens: list[dict] = []
    for nome, preco, mins in zip(nomes, precos, minutos, strict=False):
        nome = (nome or "").strip()
        if not nome:
            continue
        try:
            itens.append({
                "nome": nome[:80],
                "preco": float(str(preco).replace(",", ".")),
                "minutos": int(float(str(mins))),
            })
        except (TypeError, ValueError):
            return RedirectResponse(
                "/servicos?erro=" + quote("Preço ou duração inválidos."),
                status_code=303,
            )
    if len({i["nome"].lower() for i in itens}) != len(itens):
        return RedirectResponse("/servicos?erro=" + quote("Dois serviços com o mesmo nome."),
                                status_code=303)
    try:
        db.salvar_servicos(itens)
    except ValueError as exc:
        return RedirectResponse(
            "/servicos?erro=" + quote(str(exc)),
            status_code=303,
        )
    for i, item in enumerate(itens):
        antigo = (antigos[i] if i < len(antigos) else "").strip()
        if antigo and antigo != item["nome"]:
            db.renomear_servico(antigo, item["nome"])
    return RedirectResponse("/servicos?ok=1", status_code=303)


@app.post("/servicos/adicionar", dependencies=[Depends(autenticar_dono)])
def adicionar_servico_painel(
    nome: str = Form(...),
    preco: float = Form(...),
    minutos: int = Form(...),
):
    try:
        db.adicionar_servico(nome, preco, minutos)
    except ValueError as exc:
        return RedirectResponse("/servicos?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/servicos?ok=add", status_code=303)


@app.post("/servicos/remover", dependencies=[Depends(autenticar_dono)])
def remover_servico_painel(nome: str = Form(...)):
    presos = db.futuros_com(servico=(nome or "").strip())
    if presos:
        return RedirectResponse("/servicos?erro=" + quote(
            f"{nome} ainda tem {len(presos)} horário(s) marcado(s). Remova depois que passarem "
            "(ou remarque esses clientes em outro serviço)."), status_code=303)
    try:
        if not db.remover_servico(nome):
            return RedirectResponse(
                "/servicos?erro=" + quote("Serviço não encontrado."),
                status_code=303,
            )
    except ValueError as exc:
        return RedirectResponse("/servicos?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/servicos?ok=rm", status_code=303)


# ---------- estoque (itens físicos) ----------
@app.get("/estoque", dependencies=[Depends(autenticar_dono)])
def ver_estoque(ok: str | None = None, erro: str | None = None):
    itens = db.listar_estoque()
    baixos = {i["id"] for i in db.estoque_baixo()}
    msg = ""
    if ok == "1":
        msg = '<p class="ok">Estoque atualizado.</p>'
    elif ok == "add":
        msg = '<p class="ok">Item adicionado ao estoque.</p>'
    elif ok == "rm":
        msg = '<p class="ok">Item removido do estoque.</p>'
    if erro:
        msg = f'<p class="erro">{e(erro)}</p>'

    linhas = ""
    for i in itens:
        baixo = i["id"] in baixos
        zerado = float(i["quantidade"] or 0) <= 0
        aviso = ' class="estoque-baixo"' if baixo else ""
        selo = (' <span class="selo selo-falta">zerado</span>' if zerado
                else ' <span class="selo selo-atraso">baixo</span>' if baixo else "")
        linhas += (
            f'<tr{aviso}>'
            f'<td data-label="Item"><input name="nome" form="est-{i["id"]}" value="{e(i["nome"])}" '
            f'required maxlength=80>{selo}</td>'
            f'<td data-label="Qtd"><input name="quantidade" form="est-{i["id"]}" type="number" step="0.01" min="0" '
            f'value="{float(i["quantidade"]):g}" required>'
            f'<div class="qtd-rapida">'
            f'<form method=post action=/estoque/ajustar><input type=hidden name=id value="{i["id"]}">'
            f'<input type=hidden name=delta value="-1"><button type=submit class="btn-leve" '
            f'aria-label="Tirar 1 de {e(i["nome"])}">−1</button></form>'
            f'<form method=post action=/estoque/ajustar><input type=hidden name=id value="{i["id"]}">'
            f'<input type=hidden name=delta value="1"><button type=submit class="btn-leve" '
            f'aria-label="Somar 1 em {e(i["nome"])}">+1</button></form>'
            f'<form method=post action=/estoque/ajustar class="repor-form">'
            f'<input type=hidden name=id value="{i["id"]}">'
            f'<input name=delta type=number step="0.01" inputmode=decimal placeholder="repor" '
            f'aria-label="Quanto chegou de {e(i["nome"])}">'
            f'<button type=submit class="btn-leve">Repor</button></form>'
            f'</div></td>'
            f'<td data-label="Unidade"><input name="unidade" form="est-{i["id"]}" value="{e(i["unidade"] or "un")}" '
            f'maxlength=20></td>'
            f'<td data-label="Mínimo"><input name="minimo" form="est-{i["id"]}" type="number" step="0.01" min="0" '
            f'value="{float(i["minimo"] or 0):g}"></td>'
            f'<td data-label="Obs."><input name="observacao" form="est-{i["id"]}" '
            f'value="{e(i["observacao"] or "")}" maxlength=200 '
            f'placeholder="marca, cor..."></td>'
            f'<td class="est-acoes">'
            f'<form id="est-{i["id"]}" method=post action=/estoque/salvar style="display:inline">'
            f'<input type=hidden name=id value="{i["id"]}">'
            f'<button type=submit>Salvar</button></form> '
            f'<form method=post action=/estoque/apagar style="display:inline" '
            f"onsubmit=\"return confirm('Remover ' + {_js(i['nome'])} + ' do estoque?')\">"
            f'<input type=hidden name=id value="{i["id"]}">'
            f'<button class=perigo type=submit>Remover</button></form>'
            f'</td></tr>'
        )

    if itens:
        lista = (
            f'<div class="table-wrap estoque-tabela"><table>'
            f'<tr><th>Item</th><th>Qtd</th><th>Unidade</th><th>Mínimo</th>'
            f'<th>Obs.</th><th></th></tr>{linhas}</table></div>'
        )
    else:
        lista = '<p class=aviso>Estoque vazio. Cadastre o primeiro produto abaixo.</p>'

    n_total = len(itens)
    n_baixo = len(baixos)
    n_zerado = sum(1 for i in itens if float(i["quantidade"] or 0) <= 0)
    tiles = f"""
    <section class="metrics" aria-label="Resumo do estoque">
      <article class="metric hero"><div class="label"><span>Itens</span></div>
        <strong>{n_total}</strong><p>produtos cadastrados</p></article>
      <article class="metric"><div class="label"><span>Repor</span></div>
        <strong>{n_baixo}</strong><p>no mínimo ou abaixo</p></article>
      <article class="metric"><div class="label"><span>Zerados</span></div>
        <strong>{n_zerado}</strong><p>sem nenhuma unidade</p></article>
    </section>"""

    alerta = ""
    if baixos:
        nomes = ", ".join(e(i["nome"]) for i in itens if i["id"] in baixos)
        alerta = f'<p class="erro">Precisa repor: {nomes}</p>'

    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">ITENS DA CASA</span>
      <h1>Estoque</h1>
      <p>Produtos e insumos da barbearia · pomada, lâmina, shampoo, etc.</p>
    </section>
    {tiles}
    <div class=card>
    <h2>Itens em estoque</h2>
    {msg}{alerta}
    {lista}
    </div>
    <details class="card colapso">
    <summary>Adicionar item</summary>
    <form method=post action=/estoque/adicionar class=form-row>
      <div><label>Nome</label>
        <input name=nome maxlength=80 required placeholder="Ex.: Pomada matte"></div>
      <div><label>Quantidade</label>
        <input name=quantidade type=number step=0.01 min=0 required value=0></div>
      <div><label>Unidade</label>
        <input name=unidade maxlength=20 value="un" placeholder="un, ml, cx"></div>
      <div><label>Mínimo</label>
        <input name=minimo type=number step=0.01 min=0 value=0
          title="Avisa quando a quantidade chegar nesse valor"></div>
      <div><label>Obs.</label>
        <input name=observacao maxlength=200 placeholder="marca, cor..."></div>
      <button type=submit>Adicionar</button>
    </form>
    </details>"""
    return pagina("Estoque", corpo)


@app.post("/estoque/adicionar", dependencies=[Depends(autenticar_dono)])
def adicionar_estoque_painel(
    nome: str = Form(...),
    quantidade: float = Form(0),
    unidade: str = Form("un"),
    minimo: float = Form(0),
    observacao: str = Form(""),
):
    try:
        db.adicionar_estoque(nome, quantidade, unidade, minimo, observacao)
    except ValueError as exc:
        return RedirectResponse("/estoque?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/estoque?ok=add", status_code=303)


@app.post("/estoque/ajustar", dependencies=[Depends(autenticar_dono)])
def ajustar_estoque_painel(id: int = Form(...), delta: str = Form("0")):
    try:
        d = float(str(delta).replace(",", "."))
    except (TypeError, ValueError):
        return RedirectResponse("/estoque?erro=" + quote("Valor inválido."), status_code=303)
    if d == 0:
        return RedirectResponse("/estoque", status_code=303)
    try:
        db.ajustar_estoque(id, d)
    except ValueError as exc:
        return RedirectResponse("/estoque?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/estoque?ok=1", status_code=303)


@app.post("/estoque/salvar", dependencies=[Depends(autenticar_dono)])
def salvar_estoque_painel(
    id: int = Form(...),
    nome: str = Form(...),
    quantidade: float = Form(...),
    unidade: str = Form("un"),
    minimo: float = Form(0),
    observacao: str = Form(""),
):
    try:
        db.atualizar_estoque(
            id,
            nome=nome,
            quantidade=quantidade,
            unidade=unidade,
            minimo=minimo,
            observacao=observacao,
        )
    except ValueError as exc:
        return RedirectResponse("/estoque?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/estoque?ok=1", status_code=303)


@app.post("/estoque/apagar", dependencies=[Depends(autenticar_dono)])
def apagar_estoque_painel(id: int = Form(...)):
    if not db.apagar_estoque(id):
        return RedirectResponse(
            "/estoque?erro=" + quote("Item não encontrado."),
            status_code=303,
        )
    return RedirectResponse("/estoque?ok=rm", status_code=303)


@app.get("/avaliacoes", dependencies=[Depends(autenticar_dono)])
def ver_avaliacoes():
    r = agenda.resumo_avaliacoes()
    barbeiros = "".join(
        f"<tr><td>{e(b['barbeiro'])}</td><td>{b['media']}</td><td>{b['total']}</td></tr>"
        for b in r["por_barbeiro"]
    )
    comentarios = "".join(
        f"<tr><td>{c['nota']}</td><td>{e(c['barbeiro'])}</td>"
        f"<td>{e(c['comentario'])}</td><td>{e(c['nome_cliente'] or '')}</td></tr>"
        for c in r["comentarios"]
    )
    total_av = sum(b["total"] for b in r["por_barbeiro"])
    if r["por_barbeiro"]:
        media_geral = (
            f"{sum(b['media'] * b['total'] for b in r['por_barbeiro']) / max(1, total_av):.1f}"
        )
    else:
        media_geral = "·"
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">QUALIDADE</span>
      <h1>Avaliações</h1>
      <p>Acompanhe a média dos últimos 30 dias e os comentários dos clientes.</p>
    </section>
    <section class="metrics" aria-label="Resumo das avaliações">
      <article class="metric hero">
        <div class="label"><span>Média geral</span></div>
        <strong>{media_geral}</strong>
        <p>nota média ponderada no período</p>
        <span class="hero-ring" aria-hidden="true"></span>
      </article>
      <article class="metric">
        <div class="label"><span>Avaliações</span><span class="chip" aria-hidden="true">·</span></div>
        <strong>{total_av}</strong>
        <p>nos últimos 30 dias</p>
      </article>
      <article class="metric">
        <div class="label"><span>Comentários</span><span class="chip" aria-hidden="true">·</span></div>
        <strong>{len(r["comentarios"])}</strong>
        <p>com texto registrado</p>
      </article>
    </section>
    <div class="card panel">
      <h2>Por barbeiro</h2>
      {"<div class=table-wrap><table><thead><tr><th>Barbeiro</th><th>Média</th>"
       "<th>Avaliações</th></tr></thead><tbody>" + barbeiros +
       "</tbody></table></div>" if barbeiros else "<p class=vazio>Sem avaliações nos últimos 30 dias.</p>"}
    </div>
    <div class="card panel">
      <h2>Comentários</h2>
      {"<div class=table-wrap><table><thead><tr><th>Nota</th><th>Barbeiro</th>"
       "<th>Comentário</th><th>Cliente</th></tr></thead><tbody>" + comentarios +
       "</tbody></table></div>" if comentarios else "<p class=vazio>Nenhum comentário recente.</p>"}
    </div>"""
    return pagina("Avaliações", corpo)


def _instance_whatsapp_atual() -> str:
    return contas.instance_evolution(int(tenancy.salao_id()))


def _hora_evento(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d/%m %H:%M")


def _card_historico_wa() -> str:
    """Quando e por que o WhatsApp caiu · para o dono não precisar adivinhar (nem apertar botão)."""
    try:
        itens = db.ultimos_wa_eventos(6)
    except Exception:  # noqa: BLE001
        return ""
    if not itens:
        return ""
    rot = {"open": "Conectou", "close": "Caiu", "connecting": "Reconectando", "religando": "Tentando religar",
           "alerta": "Não voltou sozinho"}
    linhas = "".join(
        f"<li><b>{e(rot.get(i['estado'], i['estado']))}</b>"
        f"<small> {e(_hora_evento(i['ts']))}"
        f"{(' · ' + e(i['motivo'])) if i['motivo'] and i['motivo'] != 'watchdog' else ''}</small></li>"
        for i in itens
    )
    return (
        '<div class="card"><h3>Últimas conexões</h3>'
        f'<ul class="sinal-lista">{linhas}</ul></div>'
    )


def _aviso_whatsapp_fora(dono: bool = True) -> str:
    """Faixa na Agenda se o WhatsApp está fora há mais de 5 minutos."""
    try:
        if tenancy.salao_id(obrigatorio=False) is None:
            return ""
        desde = db.wa_fora_desde()
    except Exception:  # noqa: BLE001
        return ""
    if not desde or time.time() - desde < 300:
        return ""
    if not dono:
        return (
            '<div class="card" style="border-left:4px solid #c0392b"><h3>WhatsApp fora do ar</h3>'
            '<p>As mensagens dos clientes ficam guardadas e o bot responde quando a conexão voltar. '
            'Avise o dono do salão se demorar.</p></div>'
        )
    return (
        '<div class="card" style="border-left:4px solid #c0392b"><h3>WhatsApp fora do ar</h3>'
        f'<p>Desde {e(_hora_evento(desde))}. O bot tenta religar sozinho; as mensagens ficam na fila '
        'e saem quando voltar. <a class="text-link" href="/whatsapp">Ver conexão</a></p></div>'
    )


def _card_codigo_pareamento(codigo: str = "", erro: str = "") -> str:
    """Conectar sem QR: o WhatsApp do celular aceita um código de 8 letras."""
    num = db.wa_conectado_salvo() or (contas.obter_salao(int(tenancy.salao_id())) or {}).get("telefone") or ""
    if codigo:
        return f"""<div class="card codigo-par"><h3>Seu código</h3>
          <p class="codigo-grande">{e(codigo[:4])}-{e(codigo[4:])}</p>
          <ol class="passos-num">
            <li>No WhatsApp do salão, toque em <b>⋮</b> ou <b>Configurações</b> → <b>Aparelhos conectados</b></li>
            <li>Toque em <b>Conectar um aparelho</b> → <b>Conectar com número de telefone</b></li>
            <li>Digite o código acima. Ele vale por poucos minutos.</li>
          </ol>
          <p><a class="text-link" href="/whatsapp">Já digitei, ver se conectou</a></p></div>"""
    aviso = f'<p class=erro>{e(erro)}</p>' if erro else ""
    return f"""<details class="detalhes-tec" open><summary>Só tem este celular? Conectar com código, sem QR</summary>
      {aviso}<form method=post action=/whatsapp/codigo class=stack-form>
        <label for=wa-num>Número do WhatsApp do salão (com DDD)</label>
        <input id=wa-num name=numero inputmode=tel value="{e(_tel_bonito(num) if num else "")}"
          placeholder="(75) 99999-0000" required>
        <button type=submit>Gerar código</button>
      </form></details>"""


@app.post("/whatsapp/codigo", dependencies=[Depends(autenticar_dono)])
def whatsapp_codigo(numero: str = Form(...)):
    tel = db.normalizar_telefone_br(numero) or ""
    if len(tel) < 12:
        return RedirectResponse("/whatsapp?codigo_erro=" + quote("Número incompleto: use DDD + número."),
                                status_code=303)
    try:
        cod = evo.codigo_pareamento(tel, _instance_whatsapp_atual())
    except Exception:  # noqa: BLE001
        logging.getLogger("painel").exception("Falha ao pedir código de pareamento")
        cod = ""
    if not cod:
        return RedirectResponse("/whatsapp?codigo_erro=" + quote(
            "Não consegui gerar o código agora. Toque em Gerar QR novo e tente de novo."), status_code=303)
    return RedirectResponse(f"/whatsapp?codigo={quote(cod)}", status_code=303)


@app.get("/whatsapp", dependencies=[Depends(autenticar_dono)])
def ver_whatsapp(ok: str | None = None, codigo: str = "", codigo_erro: str = ""):
    """Status + QR do WhatsApp deste salão (instância Evolution própria)."""
    instance = _instance_whatsapp_atual()
    st = _status_whatsapp(instance)
    gemini_ok = bool(contas.gemini_api_key(int(tenancy.salao_id())))
    topo = """<section class="page-head"><span class="eyebrow">CONEXÕES</span><h1>WhatsApp</h1>
      <p>O número que o bot usa para atender seus clientes.</p></section>"""
    aviso_gemini = "" if gemini_ok else (
        '<div class="card"><p class="vazio">Sem chave Gemini o bot atende no <b>modo simples</b> '
        '(respostas prontas, mas marca e cancela normalmente). Para o bot responder com IA, cole a chave no '
        '<a class="text-link" href="/salao">Perfil</a>.</p></div>'
    )
    tecnico = (
        f'<details class="detalhes-tec"><summary>Detalhes técnicos</summary>'
        f'<p>Instância: <code>{e(instance)}</code> · estado: '
        f'<code>{e(st.get("estado") or "·")}</code></p>'
        + (f'<p>{e(st["erro"])}</p>' if st.get("erro") else "")
        + "</details>"
    )

    if st.get("erro") and not st.get("conectado") and not st.get("temQr"):
        corpo = f"""{topo}
        <div class="card wa-status wa-off">
          <span class="wa-ponto"></span>
          <div><h2>WhatsApp fora do ar agora</h2>
          <p class=vazio>O serviço que conecta o WhatsApp não respondeu. Esta página tenta de novo
          sozinha. Se passar de alguns minutos, reinicie o servidor ou chame o suporte.</p>
          <p><a class="botao-link" href="/whatsapp">Tentar agora</a></p>
          {tecnico}</div>
        </div>{aviso_gemini}"""
        return pagina("WhatsApp", corpo, refresh=8)

    if st.get("conectado"):
        num = st.get("numero") or evo.numero_conectado(instance) or ""
        num_txt = e(_tel_bonito(num)) if num else "número ainda não identificado"
        dono = db.telefone_dono_cadastrado()
        dono_txt = e(_tel_bonito(dono)) if dono else "não cadastrado"
        corpo = f"""{topo}
        <div class="card wa-status wa-on">
          <span class="wa-ponto"></span>
          <div><h2>Conectado</h2>
          <p class="wa-numero">{num_txt}</p>
          <p class=vazio>O bot está atendendo por este número. Não precisa escanear QR de novo.</p></div>
        </div>
        <div class="card">
          <h3>WhatsApp do dono</h3>
          <p>Recebe alertas e os comandos <code>#agenda</code>: <b>{dono_txt}</b> ·
          <a class=text-link href="/salao">alterar</a></p>
        </div>
        {aviso_gemini}
        <div class="card">
          <h3>Trocar de celular</h3>
          <p class=vazio>Desconecte para ligar outro número. O bot para de responder até escanear o QR novo.</p>
          <form method=post action=/whatsapp/desconectar
           onsubmit="return confirm('Desconectar este celular? O bot para de receber mensagens até escanear um QR novo.')">
            <button type=submit class=perigo>Desconectar celular</button>
          </form>
          {tecnico}
        </div>{_card_historico_wa()}"""
        return pagina("WhatsApp", corpo, refresh=30)

    aviso_ok = ""
    if ok == "desconectado":
        aviso_ok = '<p class="ok">Celular desconectado. Escaneie o QR abaixo para conectar de novo.</p>'

    if st.get("temQr"):
        ts = int(time.time())
        corpo = f"""{topo}{aviso_ok}
        <div class="card wa-qr">
          <h2>Escaneie o QR para conectar</h2>
          <ol class="passos-num">
            <li>Abra o WhatsApp no celular do salão</li>
            <li>Toque em <b>⋮</b> ou <b>Configurações</b> → <b>Aparelhos conectados</b></li>
            <li>Toque em <b>Conectar um aparelho</b> e aponte para o QR abaixo</li>
          </ol>
          <img class=qr src="/whatsapp/qr.png?t={ts}" alt="QR Code do WhatsApp"
           width="280" height="280" style="image-rendering:pixelated">
          <p class=vazio style="text-align:center">O QR muda a cada ~20 segundos e a página
          atualiza sozinha. Não deu? Gere outro:</p>
          <form method=post action=/whatsapp/reiniciar style="text-align:center">
            <button type=submit class="btn-leve">Gerar QR novo</button>
          </form>
          {_card_codigo_pareamento(codigo, codigo_erro)}
          {tecnico}
        </div>{aviso_gemini}"""
        return pagina("WhatsApp", corpo, refresh=None if codigo else 8)

    estado = (st.get("estado") or "").lower()
    num_pareado = st.get("numero") or ""
    if not num_pareado and estado in ("connecting", "close", "closed"):
        try:
            num_pareado = evo.numero_conectado(instance) or db.wa_conectado_salvo() or ""
        except Exception:  # noqa: BLE001
            num_pareado = ""
    pareado = bool(st.get("pareado") or num_pareado)
    if pareado and not st.get("temQr"):
        num = num_pareado
        desde = db.wa_fora_desde()
        quando = f" desde {e(_hora_evento(desde))}" if desde else ""
        corpo = f"""{topo}{aviso_ok}
        <div class="card wa-status wa-espera">
          <span class="wa-ponto"></span>
          <div><h2>Reconectando{quando}</h2>
          <p class="wa-numero">{e(_tel_bonito(num)) if num else ""}</p>
          <p class=vazio>O WhatsApp oscilou e o bot está religando sozinho. <b>Não precisa fazer nada
          nem escanear QR</b>. As mensagens ficam guardadas e saem quando voltar. Esta página atualiza sozinha.</p>
          <form method=post action=/whatsapp/reconectar>
            <button type=submit class="btn-leve">Tentar religar agora</button>
          </form>
          <details class="detalhes-tec"><summary>Ainda não voltou depois de muito tempo?</summary>
            <p class=vazio>Só se o WhatsApp tiver desvinculado o aparelho (aparece “aparelho desconectado”
            no celular). Isso apaga a sessão e exige escanear um QR novo.</p>
            <form method=post action=/whatsapp/reiniciar
             onsubmit="return confirm('Isso desconecta o celular e exige escanear um QR novo. Continuar?')">
              <button type=submit class=perigo>Gerar QR novo (desconecta)</button>
            </form>
          </details>
          {tecnico}</div>
        </div>{_card_historico_wa()}{aviso_gemini}"""
        return pagina("WhatsApp", corpo, refresh=10)
    if estado == "connecting":
        aviso_qr = ("O WhatsApp está quase pronto, mas o QR não apareceu. "
                    "Toque em <b>Gerar QR novo</b> e escaneie em seguida.")
        refresh = 8
    else:
        aviso_qr = "Preparando o QR para conectar… leva alguns segundos."
        refresh = 5
    corpo = f"""{topo}{aviso_ok}
    <div class="card wa-status wa-espera">
      <span class="wa-ponto"></span>
      <div><h2>Conectando</h2>
      <p class=vazio>{aviso_qr}</p>
      <form method=post action=/whatsapp/reiniciar>
        <button type=submit class="btn-leve">Gerar QR novo</button>
      </form>
      {_card_codigo_pareamento(codigo, codigo_erro)}
      {tecnico}</div>
    </div>{aviso_gemini}"""
    return pagina("WhatsApp", corpo, refresh=None if codigo else refresh)


@app.get("/whatsapp/qr.png", dependencies=[Depends(autenticar_dono)])
def whatsapp_qr_png():
    png = evo.qr_png_bytes(_instance_whatsapp_atual())
    if not png:
        raise HTTPException(404, "Sem QR no momento")
    return Response(
        content=png, media_type="image/png",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
    )


@app.post("/whatsapp/reconectar", dependencies=[Depends(autenticar_dono)])
def whatsapp_reconectar():
    """Reinicia só o socket (sem logout): a sessão pareada continua válida."""
    with contextlib.suppress(Exception):
        evo.reiniciar_conexao(_instance_whatsapp_atual())
    return RedirectResponse("/whatsapp", status_code=303)


@app.post("/whatsapp/reiniciar", dependencies=[Depends(autenticar_dono)])
def whatsapp_reiniciar():
    with contextlib.suppress(Exception):
        evo.reiniciar_qr(_instance_whatsapp_atual())
    return RedirectResponse("/whatsapp", status_code=303)


@app.post("/whatsapp/desconectar", dependencies=[Depends(autenticar_dono)])
def whatsapp_desconectar():
    """Desconecta o celular do QR (logout Evolution) e libera para escanear de novo.

    Precisa popular o cache do QR: so conectar deixa a sessao em connecting
    sem base64 no painel; com o guard de obter_qr_base64, a pagina ficaria
    em "Aguardando o QR" ate forcar de novo.
    """
    instance = _instance_whatsapp_atual()
    with contextlib.suppress(Exception):
        evo.logout(instance)
    with contextlib.suppress(Exception):
        # forcar=True: connect + grava cache mesmo se Evolution ja estiver connecting
        evo.obter_qr_base64(instance, forcar=True)
    return RedirectResponse("/whatsapp?ok=desconectado", status_code=303)


# ---------- despesas ----------
@app.get("/despesas", dependencies=[Depends(autenticar_dono)])
def ver_despesas():
    mes = agenda.agora().strftime("%Y-%m")
    total_mes = db.total_despesas_mes(mes)
    rows = db.listar_despesas()
    no_mes = sum(1 for r in rows if str(r["data"]).startswith(mes))
    linhas = "".join(
        f"<tr><td>{e(r['data'])}</td><td>{e(r['descricao'])}</td>"
        f"<td>{e(r['categoria'] or '·')}</td><td>{_brl(r['valor'])}</td>"
        f"<td><form method=post action=/despesas/apagar "
        f"onsubmit=\"return confirm('Apagar esta despesa?')\">"
        f"<input type=hidden name=id value={r['id']}>"
        f"<button class=perigo type=submit>Apagar</button></form></td></tr>"
        for r in rows
    )
    tabela = (
        "<div class=table-wrap><table><thead><tr>"
        "<th>Data</th><th>Descrição</th><th>Categoria</th><th>Valor</th><th></th>"
        f"</tr></thead><tbody>{linhas}</tbody></table></div>"
        if linhas else '<p class="vazio">Nenhuma despesa registrada.</p>'
    )
    return pagina("Despesas", f"""
    <section class="page-head">
      <span class="eyebrow">CAIXA</span>
      <h1>Despesas</h1>
      <p>Saídas da casa no mês, junto da agenda.</p>
    </section>
    <div class="card">
      <h2>Mês {e(mes)}</h2>
      <p class="total">Total: {_brl(total_mes)} · {no_mes} lançamento(s)</p>
    </div>
    <div class="card">
      <h2>Nova despesa</h2>
      <form method=post action=/despesas/adicionar>
        <div class="form-row">
          <label>Data<input type=date name=data required
            value="{agenda.agora().date().isoformat()}"></label>
          <label>Valor (R$)<input name=valor type=number min=0.01 step=0.01 required></label>
          <label>Categoria<input name=categoria maxlength=60 placeholder="produtos, aluguel"></label>
        </div>
        <label>Descrição<input name=descricao required maxlength=200 placeholder="O que foi pago"></label>
        <button class=largo type=submit>+ Registrar</button>
      </form>
    </div>
    <div class="card"><h2>Lançamentos</h2>{tabela}</div>""")


_MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
          "setembro", "outubro", "novembro", "dezembro"]


def _periodo_faturamento(periodo: str):
    hoje = agenda.agora().date()
    if periodo == "semana":
        ini = hoje - timedelta(days=hoje.weekday())
        return ini, ini + timedelta(days=6), "Esta semana"
    if periodo == "mes-passado":
        fim = hoje.replace(day=1) - timedelta(days=1)
        return fim.replace(day=1), fim, f"{_MESES[fim.month - 1].capitalize()} de {fim.year}"
    ini = hoje.replace(day=1)
    prox = (ini + timedelta(days=32)).replace(day=1)
    return ini, prox - timedelta(days=1), f"{_MESES[ini.month - 1].capitalize()} de {ini.year}"


@app.get("/faturamento", dependencies=[Depends(autenticar_dono)])
def ver_faturamento(periodo: str = "mes"):
    if periodo not in ("semana", "mes", "mes-passado"):
        periodo = "mes"
    ini, fim, rotulo = _periodo_faturamento(periodo)
    f = agenda.faturamento(ini, fim)
    despesas = db.total_despesas_periodo(ini.isoformat(), fim.isoformat())
    lucro = f["realizado"] - despesas
    abas = "".join(
        f'<a href="/faturamento?periodo={k}" class="{"ativo" if k == periodo else ""}">{t}</a>'
        for k, t in (("semana", "Semana"), ("mes", "Este mês"), ("mes-passado", "Mês passado"))
    )
    maior = max(f["por_dia"].values() or [0]) or 1
    barras = "".join(
        f'<div class="fat-barra" title="{e(d[8:10])}/{e(d[5:7])}: {_brl(v)}">'
        f'<span style="height:{max(2, round(v / maior * 100))}%"'
        f'{" class=zero" if not v else ""}></span>'
        f'<small>{int(d[8:10])}</small></div>'
        for d, v in f["por_dia"].items()
    )

    def _tabela(mapa: dict, titulo: str) -> str:
        if not mapa:
            return ""
        total = f["realizado"] or 1
        linhas = "".join(
            f'<li><div class="fat-linha"><b>{e(n)}</b><span>{_brl(v["total"])}</span></div>'
            f'<div class="fat-sub">{v["qtd"]} atendimento(s) · '
            f'{round(v["total"] / total * 100)}%</div>'
            f'<div class="fat-prog"><i style="width:{round(v["total"] / total * 100)}%"></i></div></li>'
            for n, v in mapa.items()
        )
        return f'<div class="card"><h2>{titulo}</h2><ul class="fat-lista">{linhas}</ul></div>'

    vazio = (
        '<div class="card"><p class="vazio">Nenhum atendimento realizado nesse período ainda.</p></div>'
        if not f["qtd_realizado"] else ""
    )
    perdas = ""
    if f["faltas"] or f["cancelados"]:
        partes = []
        if f["faltas"]:
            partes.append(f'{f["faltas"]} falta(s) · {_brl(f["perdido_faltas"])} que não entraram')
        if f["cancelados"]:
            partes.append(f'{f["cancelados"]} cancelamento(s)')
        perdas = (
            f'<div class="card alert-panel"><p>{" · ".join(partes)}.'
            f' Em <a href="/configuracoes"><b>Automações</b></a> dá para exigir confirmação '
            f'de quem falta muito.</p></div>'
        )
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">CAIXA</span>
      <h1>Faturamento</h1>
      <p>{e(rotulo)} · {ini.strftime('%d/%m')} a {fim.strftime('%d/%m')}.
      Conta só atendimento confirmado que já aconteceu.</p>
    </section>
    <nav class="fat-abas" aria-label="Período">{abas}</nav>
    <section class="metrics" aria-label="Resumo">
      <article class="metric hero">
        <div class="label"><span>Faturado</span></div>
        <strong>{_brl(f["realizado"])}</strong>
        <p>{f["qtd_realizado"]} atendimento(s) · ticket médio {_brl(f["ticket_medio"])}</p>
        <span class="hero-ring" aria-hidden="true"></span>
      </article>
      <article class="metric">
        <div class="label"><span>Ainda vai entrar</span></div>
        <strong>{_brl(f["previsto"])}</strong>
        <p>{f["qtd_previsto"]} horário(s) marcado(s) no período</p>
      </article>
      <article class="metric">
        <div class="label"><span>Sobra (faturado − despesas)</span></div>
        <strong class="{'erro' if lucro < 0 else ''}">{_brl(lucro)}</strong>
        <p>Despesas: {_brl(despesas)} · <a class="text-link" href="/despesas">lançar</a></p>
      </article>
    </section>
    {vazio}
    <div class="card"><h2>Por dia</h2><div class="fat-grafico">{barras}</div></div>
    {perdas}
    {_tabela(f["por_barbeiro"], "Por barbeiro")}
    {_tabela(f["por_servico"], "Por serviço")}"""
    return pagina("Faturamento", corpo)


@app.post("/despesas/adicionar", dependencies=[Depends(autenticar_dono)])
def adicionar_despesa(
    data: str = Form(...),
    descricao: str = Form(...),
    valor: float = Form(...),
    categoria: str = Form(""),
):
    try:
        agenda.ler_data(data)
        db.adicionar_despesa(data, descricao, valor, categoria)
    except (agenda.ErroAgenda, ValueError) as err:
        return pagina(
            "Despesas",
            f'<div class="card alert-panel"><p class="erro">{e(str(err))}</p>'
            f'<p><a class="text-link" href="/despesas">Voltar</a></p></div>',
        )
    return RedirectResponse("/despesas", status_code=303)


@app.post("/despesas/apagar", dependencies=[Depends(autenticar_dono)])
def apagar_despesa(id: int = Form(...)):
    db.apagar_despesa(id)
    return RedirectResponse("/despesas", status_code=303)


# ---------- Google Agenda / ICS ----------
def _segredo_calendario() -> str | None:
    token = (os.getenv("CALENDARIO_TOKEN") or "").strip()
    return token or None


def _token_calendario_salao(salao_id: int) -> str | None:
    """Token por salão (HMAC do id com CALENDARIO_TOKEN) · evita IDOR no feed ICS."""
    segredo = _segredo_calendario()
    if not segredo:
        return None
    dig = hmac.new(
        segredo.encode("utf-8"),
        f"salao:{int(salao_id)}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return dig[:32]


def _ics_escape(txt: str) -> str:
    return (
        (txt or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def _montar_ics(eventos: list[dict], nome_cal: str) -> str:
    agora = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    linhas = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Agendbarber//Painel//PT",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_escape(nome_cal)}",
    ]
    for ev in eventos:
        linhas.extend([
            "BEGIN:VEVENT",
            f"UID:{ev['uid']}",
            f"DTSTAMP:{agora}",
            f"DTSTART:{ev['inicio']}",
            f"DTEND:{ev['fim']}",
            f"SUMMARY:{_ics_escape(ev['titulo'])}",
            f"DESCRIPTION:{_ics_escape(ev['descricao'])}",
            "END:VEVENT",
        ])
    linhas.append("END:VCALENDAR")
    return "\r\n".join(linhas) + "\r\n"


def _eventos_agenda(dias: int = 60, barbeiro: str | None = None) -> list[dict]:
    inicio = agenda.agora().date()
    fim = inicio + timedelta(days=dias)
    sql = """SELECT id, barbeiro, servico, nome_cliente, telefone, inicio, fim
               FROM agendamentos
               WHERE salao_id = ? AND status = 'confirmado' AND inicio >= ? AND inicio < ?"""
    args: list[Any] = [
        tenancy.salao_id(), inicio.isoformat() + " 00:00", fim.isoformat() + " 23:59",
    ]
    nome = (barbeiro or "").strip()
    if nome:
        sql += " AND barbeiro = ?"
        args.append(nome)
    sql += " ORDER BY inicio"
    with db.conexao() as con:
        rows = con.execute(sql, args).fetchall()
    eventos = []
    for r in rows:
        ini = datetime.strptime(r["inicio"], "%Y-%m-%d %H:%M")
        fim_ev = datetime.strptime(r["fim"], "%Y-%m-%d %H:%M")
        eventos.append({
            "uid": f"agendamento-{r['id']}@agendbarber",
            "inicio": ini.strftime("%Y%m%dT%H%M%S"),
            "fim": fim_ev.strftime("%Y%m%dT%H%M%S"),
            "titulo": f"{r['servico']} · {r['barbeiro']}",
            "descricao": f"Cliente: {r['nome_cliente'] or '·'}\\nTelefone: {r['telefone']}",
        })
    return eventos


def _state_google(salao_id: int) -> str:
    dados = f"gcal|{int(salao_id)}|{int(time.time())}"
    return f"{dados}.{_assinar(dados)}"


def _ler_state_google(state: str | None) -> int | None:
    if not state or "." not in state:
        return None
    dados, sig = state.rsplit(".", 1)
    if not secrets.compare_digest(sig, _assinar(dados)):
        return None
    try:
        prefix, sid, ts = dados.split("|", 2)
        if prefix != "gcal":
            return None
        if int(time.time()) - int(ts) > 600:
            return None
        return int(sid)
    except ValueError:
        return None


def _fmt_quando_google(inicio: str, fim: str, *, dia_inteiro: bool) -> str:
    """Texto curto para lista de eventos (America/Bahia)."""
    if not inicio:
        return "·"
    try:
        if dia_inteiro or "T" not in inicio:
            d = datetime.strptime(inicio[:10], "%Y-%m-%d")
            return d.strftime("%d/%m/%Y") + " · dia inteiro"
        ini = datetime.fromisoformat(inicio.replace("Z", "+00:00"))
        fim_dt = datetime.fromisoformat(fim.replace("Z", "+00:00")) if fim else None
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(config.FUSO_HORARIO)
            ini = ini.astimezone(tz)
            if fim_dt:
                fim_dt = fim_dt.astimezone(tz)
        except Exception:  # noqa: BLE001
            pass
        base = ini.strftime("%d/%m/%Y · %H:%M")
        if fim_dt:
            base += "·" + fim_dt.strftime("%H:%M")
        return base
    except ValueError:
        return inicio[:16]


def _bloco_semana_google(eventos: list[dict]) -> str:
    """Agenda local (7 dias) a partir da API · funciona no celular sem iframe."""
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(config.FUSO_HORARIO)
    hoje = datetime.now(tz).date()
    por_dia: dict[str, list[dict]] = {
        (hoje + timedelta(days=i)).isoformat(): [] for i in range(7)
    }
    for ev in eventos:
        inicio = ev.get("inicio") or ""
        try:
            if ev.get("dia_inteiro") or "T" not in inicio:
                chave = inicio[:10]
            else:
                ini = datetime.fromisoformat(inicio.replace("Z", "+00:00")).astimezone(tz)
                chave = ini.date().isoformat()
        except ValueError:
            continue
        if chave in por_dia:
            por_dia[chave].append(ev)

    dias_html = []
    nomes = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
    for i in range(7):
        d = hoje + timedelta(days=i)
        chave = d.isoformat()
        rotulo = f"{nomes[d.weekday()]} {d.strftime('%d/%m')}"
        if i == 0:
            rotulo = f"Hoje · {d.strftime('%d/%m')}"
        itens = por_dia[chave]
        if itens:
            lis = []
            for ev in itens:
                quando = _fmt_quando_google(
                    ev["inicio"], ev["fim"], dia_inteiro=bool(ev.get("dia_inteiro")),
                )
                # só hora se for o mesmo dia
                hora = quando.split(" · ")[-1] if " · " in quando else quando
                link = ""
                if ev.get("html_link"):
                    link = (
                        f' <a class="text-link" href="{e(ev["html_link"])}" '
                        f'target=_blank rel=noopener>abrir</a>'
                    )
                lis.append(
                    f'<li><span class="hora">{e(hora)}</span>'
                    f'<span class="titulo">{e(ev.get("titulo") or "Evento")}{link}</span></li>'
                )
            corpo = "<ul>" + "".join(lis) + "</ul>"
        else:
            corpo = '<p class="vazio">Livre</p>'
        dias_html.append(
            f'<div class="gcal-dia"><span class="dia-titulo">{e(rotulo)}</span>{corpo}</div>'
        )
    return '<div class="gcal-semana">' + "".join(dias_html) + "</div>"


def _bloco_registro_salao(itens: list[dict]) -> str:
    if not itens:
        return (
            '<p class="vazio">Ainda não há atendimentos, faltas ou cancelamentos '
            "nos últimos 45 dias.</p>"
        )
    lis = []
    for it in itens:
        try:
            ini = datetime.strptime(it["inicio"], "%Y-%m-%d %H:%M")
            quando = ini.strftime("%d/%m/%Y · %H:%M")
        except (TypeError, ValueError):
            quando = str(it.get("inicio") or "·")
        cliente = (it.get("nome_cliente") or it.get("telefone") or "Cliente").strip()
        fone = f' · {e(it["telefone"])}' if it.get("telefone") else ""
        preco = ""
        if it.get("preco") is not None:
            try:
                preco = f' · {_brl(it["preco"])}'
            except (TypeError, ValueError):
                preco = ""
        lis.append(
            "<li>"
            f'<div class="topo"><span class="quando">{e(quando)}</span>'
            f'<span class="reg-selo {e(it["classe"])}">{e(it["rotulo"])}</span></div>'
            f'<span class="titulo">{e(it.get("servico") or "Serviço")} · {e(cliente)}</span>'
            f'<span class="meta">{e(it.get("barbeiro") or "·")}{fone}{preco}</span>'
            "</li>"
        )
    return '<ul class="reg-lista">' + "".join(lis) + "</ul>"


@app.get("/registro", dependencies=[Depends(autenticar_dono)])
def ver_registro():
    """Atendidos, faltas e cancelamentos · o histórico do salão."""
    itens = agenda.historico_recente(45, limite=100)
    atendidos = sum(1 for i in itens if i["classe"] == "atendido")
    faltas = sum(1 for i in itens if i["classe"] == "falta")
    cancelou = sum(1 for i in itens if i["classe"] == "cancelou")
    return pagina("Registro", f"""
    <section class="page-head">
      <span class="eyebrow">HISTÓRICO</span>
      <h1>Registro</h1>
      <p>O que já passou: cortes feitos, faltas e cancelamentos (45 dias).</p>
    </section>
    <div class="status-strip">
      <span class="status-pill on"><span class="dot"></span>Atendidos {atendidos}</span>
      <span class="status-pill"><span class="dot"></span>Faltas {faltas}</span>
      <span class="status-pill"><span class="dot"></span>Cancelou {cancelou}</span>
    </div>
    <div class="card">
      <h2>Últimos registros</h2>
      {_bloco_registro_salao(itens)}
    </div>
    <div class="card">
      <h2>Agenda Google</h2>
      <p class="vazio">A visão semanal do Google fica em
      <a class="text-link" href="/integracoes">Agenda Google</a>.</p>
    </div>
    """)


@app.get("/integracoes", dependencies=[Depends(autenticar_dono)])
def ver_integracoes(ok: str | None = None, erro: str | None = None, detalhe: str | None = None):
    st = gcal.status_conexao()
    msg = ""
    if ok == "conectado":
        msg = '<p class="ok">Google Agenda conectada'
        if st["email"]:
            msg += f' ({e(st["email"])})'
        msg += ".</p>"
    elif ok == "sync":
        msg = f'<p class="ok">{e(detalhe or "Sincronização concluída.")}</p>'
    elif ok == "desconectado":
        msg = '<p class="ok">Conta Google desconectada deste salão.</p>'
    if erro:
        msg = f'<p class="erro">{e(erro)}</p>'

    ultimo = e(st.get("ultimo_sync") or "")
    base_pub = (
        os.getenv("PAINEL_URL_PUBLICA")
        or "https://barbergestao.universalizeautomacao.com.br"
    ).rstrip("/")

    sid = tenancy.salao_id()
    token = _token_calendario_salao(int(sid)) if sid else None
    if token:
        url = f"{base_pub}/calendario/{sid}/{quote(token)}.ics"
        bloco_ics = f'<code class="code" style="display:block;word-break:break-all">{e(url)}</code>'
        dica_ics = (
            "Só-leitura e só deste salão: cole no Google Agenda → Outros agendas → Por URL "
            "(não precisa de login OAuth). O link muda se trocar CALENDARIO_TOKEN no .env."
        )
    else:
        bloco_ics = (
            '<p class="aviso">Defina <b>CALENDARIO_TOKEN</b> no .env para o feed ICS.</p>'
        )
        dica_ics = "Sem token o feed público não fica disponível."

    setup_cloud = f"""
    <details class="setup-google">
      <summary>Links do Google Cloud (produção)</summary>
      <p class="vazio">Na tela “Domínio do app”, cole:</p>
      <ul>
        <li>Página inicial: <code class="code">{e(base_pub)}</code></li>
        <li>Privacidade: <code class="code">{e(base_pub)}/privacidade</code></li>
        <li>Termos: <code class="code">{e(base_pub)}/termos</code></li>
      </ul>
      <p class="vazio">Domínio autorizado: <b>universalizeautomacao.com.br</b>
      (e o host do painel). Depois: Publicar app → Em produção.</p>
    </details>
    """

    # ··· Já conectado: calendário em destaque ···
    if st["configurado"] and st["conectado"]:
        embed = gcal.url_embed_calendario(st.get("email") or "")
        eventos = gcal.listar_eventos(14)
        semana = _bloco_semana_google(eventos)
        registro = _bloco_registro_salao(agenda.historico_recente(45, limite=40))
        if embed:
            abrir = e(gcal.url_abrir_google())
            bloco_frame = f"""
            <div class="card">
              <h2>Agenda Google (7 dias)</h2>
              <p class="vazio">Lida direto da sua conta · no celular o quadro do Google
              (iframe) costuma falhar por cookies; esta visão local fica no lugar.</p>
              {semana}
              <div class="gcal-acoes">
                <a class="text-link" href="{abrir}" target=_blank rel=noopener
                  style="display:inline-flex;padding:11px 16px;background:var(--navy);color:#fff;
                  border-radius:12px;font-weight:650;text-decoration:none">Abrir no Google Agenda</a>
              </div>
            </div>
            <div class="gcal-frame-wrap">
              <iframe class="gcal-frame" title="Google Agenda"
                src="{e(embed)}" loading="lazy"
                referrerpolicy="no-referrer-when-downgrade"></iframe>
            </div>
            <p class="vazio gcal-desktop-note">No computador, se o quadro pedir login do Google,
            entre no mesmo Gmail nesta aba ou use Abrir no Google Agenda.</p>
            <details class="setup-google gcal-mobile-hint" open>
              <summary>Tentar quadro embutido do Google</summary>
              <p class="vazio">No Safari/Chrome mobile o Google bloqueia cookies de terceiros.
              Se aparecer erro de conta, ignore e use a agenda de 7 dias acima.</p>
              <div class="gcal-frame-wrap"
                style="display:block !important;min-height:320px;margin-top:10px">
                <iframe class="gcal-frame" title="Google Agenda (tentativa)"
                  src="{e(embed)}" loading="lazy"
                  referrerpolicy="no-referrer-when-downgrade"
                  style="height:min(55vh,420px)"></iframe>
              </div>
            </details>
            """
        else:
            bloco_frame = f"""
            <div class="card">
              <h2>Agenda Google (7 dias)</h2>
              <p class="aviso">Sem e-mail da conta para o quadro embutido · mostrando a
              leitura pela API.</p>
              {semana}
            </div>
            """

        if eventos:
            itens = []
            for ev in eventos:
                link = ""
                if ev.get("html_link"):
                    link = (
                        f' <a class="text-link" href="{e(ev["html_link"])}" '
                        f'target=_blank rel=noopener>abrir</a>'
                    )
                local = f'<span class="local">{e(ev["local"])}</span>' if ev.get("local") else ""
                quando = _fmt_quando_google(
                    ev["inicio"], ev["fim"], dia_inteiro=bool(ev.get("dia_inteiro")),
                )
                itens.append(
                    "<li>"
                    f'<span class="quando">{e(quando)}</span>'
                    f'<span class="titulo">{e(ev["titulo"])}</span>{link}{local}'
                    "</li>"
                )
            bloco_lista = "<ul class=gcal-lista>" + "".join(itens) + "</ul>"
        else:
            bloco_lista = (
                '<p class="vazio">Nenhum evento nos próximos 14 dias nesta conta Google '
                '(ou a leitura falhou). Marque horários na <a class="text-link" href="/">Agenda</a> '
                "e use <b>Sincronizar</b>.</p>"
            )

        return pagina("Agenda Google", f"""
        <section class="page-head">
          <span class="eyebrow">GOOGLE AGENDA</span>
          <h1>Calendário</h1>
          <p>Conta <b>{e(st["email"] or "Google")}</b> · o app espelha os horários aqui.</p>
        </section>
        {msg}
        <div class="card">
          <h2>Conta conectada</h2>
          <p class="ok">Conectado{(' como <b>' + e(st['email']) + '</b>') if st.get('email') else ''}.</p>
          <p class="vazio">Horários novos do bot e do painel vão para esta conta. Desconectar
          para de espelhar; o que já está no Google permanece lá.</p>
          {"<p class=vazio>Última sync: <b>" + ultimo + "</b></p>" if ultimo else ""}
          <div class="gcal-acoes">
            <a class="text-link" href="{e(gcal.url_abrir_google())}" target=_blank rel=noopener
              style="display:inline-flex;padding:11px 16px;background:var(--navy);color:#fff;
              border-radius:12px;font-weight:650;text-decoration:none">Abrir no Google Agenda</a>
            <form method=post action=/integracoes/google/sincronizar style="display:inline;margin:0">
              <button type=submit>Sincronizar 60 dias</button>
            </form>
          </div>
          <form method=post action=/integracoes/google/desconectar style="margin:16px 0 4px"
            onsubmit="return confirm('Desconectar o Google Agenda deste salão? Novos horários deixam de ir para o Google.')">
            <button type=submit class=perigo>Desconectar Google Agenda</button>
          </form>
        </div>
        {bloco_frame}
        <div class="card">
          <h2>Próximos eventos</h2>
          {bloco_lista}
        </div>
        <div class="card">
          <h2>Registro do salão</h2>
          <p class="vazio">Atendidos, faltas e cancelamentos (45 dias). Lista completa em
          <a class="text-link" href="/registro">Registro</a>.</p>
          {registro}
        </div>
        <div class="card">
          <h2>Agenda neste app</h2>
          <p class="vazio">Marque e remova horários em <a class="text-link" href="/">Agenda</a>.
          O Google só copia o que já está confirmado aqui.</p>
        </div>
        {setup_cloud}
        <details class="setup-google">
          <summary>Feed ICS (alternativa)</summary>
          <p class="vazio">{dica_ics}</p>
          {bloco_ics}
          <p style="margin-top:14px"><a class="text-link" href="/calendario/baixar.ics">Baixar .ics</a></p>
        </details>
        """)

    if not st["configurado"]:
        bloco_oauth = (
            '<p class="aviso">OAuth ainda não está no servidor. No .env: '
            '<b>GOOGLE_CLIENT_ID</b>, <b>GOOGLE_CLIENT_SECRET</b> e '
            '<b>GOOGLE_REDIRECT_URI</b>.</p>'
            '<p class="vazio">No Google Cloud (plano gratuito): ative '
            '<b>Google Calendar API</b>, crie OAuth “Aplicativo da Web” e coloque o '
            'redirect exatamente igual ao do .env. Em testes, adicione seu e-mail como '
            'usuário de teste na tela de consentimento.</p>'
        )
    else:
        bloco_oauth = """
        <p class="vazio">Faça login na <b>sua</b> conta Google. Depois da conexão, esta tela
        mostra o calendário e a lista de eventos.</p>
        <p class="vazio">Permissões: só eventos da agenda + e-mail da conta.</p>
        <p class="aviso" style="margin-top:10px">Se aparecer <b>Erro 403: access_denied</b>:
        o app OAuth está em <b>teste</b>. No
        <a class="text-link" href="https://console.cloud.google.com/apis/credentials/consent"
          target=_blank rel=noopener>Cloud Console → Tela de consentimento</a>
        publique <b>Em produção</b>, ou adicione seu Gmail em Usuários de teste.</p>
        <p style="margin-top:12px"><a class="text-link" href="/integracoes/google/conectar"
          style="display:inline-flex;padding:11px 16px;background:var(--navy);color:#fff;
          border-radius:12px;font-weight:650">Conectar Google Agenda</a></p>
        """

    return pagina("Agenda Google", f"""
    <section class="page-head">
      <span class="eyebrow">INTEGRAÇÕES</span>
      <h1>Google Agenda</h1>
      <p>Conecte sua conta para ver o calendário aqui e espelhar os horários do salão.</p>
    </section>
    {msg}
    <div class="card">
      <h2>Conectar</h2>
      {bloco_oauth}
    </div>
    {setup_cloud}
    <div class="card">
      <h2>Feed ICS (alternativa sem OAuth)</h2>
      <p class="vazio">{dica_ics}</p>
      {bloco_ics}
      <p style="margin-top:14px"><a class="text-link" href="/calendario/baixar.ics">Baixar arquivo .ics agora</a></p>
    </div>""")


@app.get("/integracoes/google/conectar", dependencies=[Depends(autenticar_dono)])
def google_conectar():
    if not gcal.configurado():
        return RedirectResponse(
            "/integracoes?erro=" + quote("Google OAuth não configurado no servidor."),
            status_code=303,
        )
    sid = int(tenancy.salao_id())
    return RedirectResponse(gcal.url_autorizacao(_state_google(sid)), status_code=303)


@app.get("/integracoes/google/callback")
def google_callback(request: Request, code: str | None = None, state: str | None = None,
                    error: str | None = None):
    if error:
        if error == "access_denied":
            msg = (
                "Google bloqueou (app em fase de testes). No Cloud Console → "
                "Tela de consentimento OAuth → Usuários de teste, adicione o "
                "mesmo Gmail que você usa para conectar. Depois tente de novo."
            )
        else:
            msg = f"Google recusou: {error}"
        return RedirectResponse(
            "/integracoes?erro=" + quote(msg),
            status_code=303,
        )
    # precisa estar logado como dono do salão do state
    user = _usuario_da_sessao(request.cookies.get(COOKIE_SESSAO))
    if not user or user.get("papel") != "dono" or not user.get("salao_id"):
        raise PrecisaLogin()
    sid_state = _ler_state_google(state)
    if sid_state is None or int(user["salao_id"]) != sid_state:
        return RedirectResponse(
            "/integracoes?erro=" + quote("Sessão Google inválida ou expirada. Tente de novo."),
            status_code=303,
        )
    if not code:
        return RedirectResponse(
            "/integracoes?erro=" + quote("Código Google ausente."),
            status_code=303,
        )
    tenancy.definir_salao(sid_state)
    try:
        tokens = gcal.trocar_code_por_tokens(code)
        email = ""
        if tokens.get("access_token"):
            email = gcal.email_da_conta(tokens["access_token"])
        gcal.salvar_conexao(tokens, email)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(
            "/integracoes?erro=" + quote(str(exc)[:180]),
            status_code=303,
        )
    return RedirectResponse("/integracoes?ok=conectado", status_code=303)


@app.post("/integracoes/google/desconectar", dependencies=[Depends(autenticar_dono)])
def google_desconectar():
    gcal.desconectar()
    return RedirectResponse("/integracoes?ok=desconectado", status_code=303)


@app.post("/integracoes/google/sincronizar", dependencies=[Depends(autenticar_dono)])
def google_sincronizar():
    if not gcal.status_conexao()["conectado"]:
        return RedirectResponse(
            "/integracoes?erro=" + quote("Conecte o Google Agenda primeiro."),
            status_code=303,
        )
    res = gcal.sincronizar_proximos(60)
    detalhe = f"Sincronizados: {res['ok']}. Falhas: {res['falha']}."
    return RedirectResponse(
        "/integracoes?ok=sync&detalhe=" + quote(detalhe),
        status_code=303,
    )


@app.get("/calendario/baixar.ics")
def baixar_ics(user: dict[str, Any] = Depends(autenticar)):
    # Barbeiro só baixa a própria agenda (sem telefone/cliente dos colegas).
    fixo = _barbeiro_fixo(user)
    nome_cal = f"{db.nome_salao()} · agenda"
    if fixo:
        nome_cal = f"{db.nome_salao()} · {fixo}"
    ics = _montar_ics(_eventos_agenda(barbeiro=fixo), nome_cal)
    return PlainTextResponse(
        ics,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="agenda-barbearia.ics"'},
    )



# ---------- campanhas: lista de Natal, Ano Novo, feriado… ----------
def _base_publica(request: Request) -> str:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    return f"{proto}://{host}" if host else ""


def _campanhas_ligado() -> bool:
    try:
        return autonomia.campanhas().get("ativo", False) is True
    except Exception:  # noqa: BLE001
        return False


@app.get("/campanhas", dependencies=[Depends(autenticar_dono)])
def ver_campanhas(request: Request, ok: str = "", erro: str = ""):
    from barbearia import campanhas as camp
    ligado = _campanhas_ligado()
    msg = f'<p class="ok">{e(ok)}</p>' if ok else (f'<p class="erro">{e(erro)}</p>' if erro else "")
    chave = _interruptor(
        "Campanhas", ligado,
        explica_on="Você pode criar links de horários e enviar para os clientes.",
        explica_off="Nada é enviado e nenhum link funciona enquanto estiver desligado.",
        acao="/campanhas/ligar", voltar="/campanhas", campo="ativo", on="1", off="0",
    )
    topo = f"""<section class="page-head"><span class="eyebrow">AUTONOMIA</span><h1>Campanhas</h1>
      <p>Natal, Ano Novo, feriado ou qualquer aviso: você gera um link com os horários livres de cada
      profissional. O cliente escolhe o horário e marca sozinho, sem precisar conversar com o bot, e
      você pode mandar o link para quem quiser. Os horários são sempre os reais da agenda.</p></section>{msg}
    <div class=card>{chave}
      <p class=vazio style="margin-top:10px">Já marcados pelos links: <b>{db.contar_marcacoes_campanha()}</b>.
      Aparecem na sua Agenda com o selo <span class="selo selo-clube">Campanha</span>.</p></div>"""
    if not ligado:
        return pagina("Campanhas", topo)
    base = _base_publica(request)
    hoje = agenda.agora().date()
    opcoes_tipo = "".join(f'<option value="{k}">{e(v["rotulo"])}</option>' for k, v in camp.PRESETS.items())
    padroes = "".join(
        f'<li><b>{e(v["rotulo"])}:</b> {e(v["mensagem"])}</li>' for v in camp.PRESETS.values()
    )
    criar = f"""
    <details class="card colapso" {"open" if not db.listar_campanhas() else ""}>
      <summary>Nova campanha</summary>
      <form method=post action=/campanhas/criar class=stack-form>
        <div class=form-row>
          <div><label>Tipo</label><select name=tipo>{opcoes_tipo}</select></div>
          <div><label>Nome (só você vê)</label><input name=titulo maxlength=60 placeholder="Ex.: Natal 2026"></div>
        </div>
        <div class=form-row>
          <div><label>Horários a partir de</label><input type=date name=data_ini value="{hoje.isoformat()}" required></div>
          <div><label>até</label>
            <input type=date name=data_fim value="{(hoje + timedelta(days=13)).isoformat()}" required></div>
        </div>
        <details class="ajuste-fino"><summary>Horário especial (feriado)</summary>
          <p class=vazio>Deixe em branco para usar o horário normal do salão. Preencha só se nesse dia
          você abre num horário diferente (ex.: feriado das 09:00 às 14:00). Vale para todos os dias do link.</p>
          <div class=form-row>
            <div><label>Abre às</label><input type=time name=hora_ini></div>
            <div><label>Fecha às</label><input type=time name=hora_fim></div>
          </div>
        </details>
        <label>Mensagem (deixe em branco para usar o texto padrão do tipo)</label>
        <textarea name=mensagem maxlength=600 placeholder="Oi {{nome}}! … {{link}}"></textarea>
        <p class=vazio>Use <code>{{nome}}</code>, <code>{{salao}}</code> e <code>{{link}}</code>.</p>
        <details class="ajuste-fino"><summary>Ver textos padrão</summary><ul>{padroes}</ul></details>
        <button type=submit>Gerar link</button>
      </form>
    </details>"""
    campanhas_lista = db.listar_campanhas(10)
    contagens = camp.contagens_publico(campanhas_lista)
    cards = ""
    for c in campanhas_lista:
        url = f"{base}/c/{c['token']}"
        ativa = bool(c["ativa"])
        janela_txt = (f' · abre {e(c["hora_ini"])}·{e(c["hora_fim"])}'
                      if (c.get("hora_ini") and c.get("hora_fim")) else "")
        cont_c = contagens.get(int(c["id"]), {})
        opcoes_pub = "".join(
            f'<option value="{k}">{e(v)} ({cont_c.get(k, 0)} a enviar)</option>'
            for k, v in camp.PUBLICOS.items()
        )
        enviar = (
            f'<form method=post action=/campanhas/enviar class=stack-form '
            f'onsubmit="return confirm(\'Enviar esta campanha para os clientes escolhidos?\')">'
            f'<input type=hidden name=id value="{c["id"]}">'
            f'<label>Enviar para</label><select name=publico>{opcoes_pub}</select>'
            f'<button type=submit>Enviar agora (espaçado)</button></form>'
            f'<p class=vazio>As mensagens saem aos poucos, uma a cada ~15 s, no máximo {camp.MAX_POR_ENVIO} '
            f'por clique. Quem já recebeu esta campanha não recebe de novo.</p>'
            if ativa else '<p class=vazio>Reative o link para poder enviar.</p>'
        )
        cards += f"""
        <div class=card>
          <h3>{e(c["titulo"])}
            <span class="selo {"selo-ok" if ativa else ""}">{"Link ativo" if ativa else "Pausada"}</span></h3>
          <small class=vazio>{e(c["data_ini"])} a {e(c["data_fim"])}{janela_txt} ·
            {int(c["total_enviados"])} enviado(s)</small>
          <input readonly value="{e(url)}" onclick="this.select()" aria-label="Link da campanha">
          <div class=resp-acoes>
            <button type=button class="btn-leve" data-url="{e(url)}"
              onclick="navigator.clipboard&&navigator.clipboard.writeText(this.dataset.url);
                this.textContent='Copiado!'">Copiar link</button>
            <a class="text-link" href="/c/{e(c["token"])}" target=_blank rel=noopener>Ver como o cliente vê</a>
          </div>
          {enviar}
          <div class=resp-acoes>
            <form method=post action=/campanhas/pausar style="display:inline">
              <input type=hidden name=id value="{c["id"]}"><input type=hidden name=ativa value="{0 if ativa else 1}">
              <button class="btn-leve" type=submit>{"Pausar link" if ativa else "Reativar link"}</button></form>
            <form method=post action=/campanhas/apagar style="display:inline"
              onsubmit="return confirm('Apagar esta campanha e o link?')">
              <input type=hidden name=id value="{c["id"]}"><button class=perigo type=submit>Apagar</button></form>
          </div>
        </div>"""
    return pagina("Campanhas", topo + criar + (cards or '<p class=vazio>Nenhuma campanha ainda.</p>'))


@app.post("/campanhas/ligar", dependencies=[Depends(autenticar_dono)])
def campanhas_ligar(ativo: str = Form("0")):
    autonomia.salvar_campanhas(ativo == "1")
    return RedirectResponse("/campanhas", status_code=303)


@app.post("/campanhas/criar", dependencies=[Depends(autenticar_dono)])
def campanhas_criar(tipo: str = Form("outro"), titulo: str = Form(""), data_ini: str = Form(...),
                    data_fim: str = Form(...), mensagem: str = Form(""),
                    hora_ini: str = Form(""), hora_fim: str = Form("")):
    from datetime import date as _date

    from barbearia import campanhas as camp
    if not _campanhas_ligado():
        return RedirectResponse("/campanhas", status_code=303)
    try:
        ini, fim = _date.fromisoformat(data_ini), _date.fromisoformat(data_fim)
    except ValueError:
        return RedirectResponse("/campanhas?erro=" + quote("Datas inválidas."), status_code=303)
    if fim < ini:
        return RedirectResponse("/campanhas?erro=" + quote("A data final vem antes da inicial."), status_code=303)
    hi, hf = (hora_ini or "").strip()[:5], (hora_fim or "").strip()[:5]
    if (hi or hf) and not (_hhmm_ok(hi) and _hhmm_ok(hf) and hi < hf):
        return RedirectResponse("/campanhas?erro=" + quote(
            "Horário especial inválido: use HH:MM e abre antes de fecha."), status_code=303)
    tipo = tipo if tipo in camp.PRESETS else "outro"
    titulo = (titulo or "").strip()[:60] or camp.PRESETS[tipo]["titulo"]
    texto = (mensagem or "").strip()[:600] or camp.texto_padrao(tipo)
    db.criar_campanha(tipo, titulo, texto, ini.isoformat(), fim.isoformat(), hi, hf)
    return RedirectResponse("/campanhas?ok=" + quote("Link gerado."), status_code=303)


def _hhmm_ok(v: str) -> bool:
    import re as _re
    return bool(_re.fullmatch(r"[0-2]\d:[0-5]\d", v or "")) and v[:2] <= "23"


@app.post("/campanhas/pausar", dependencies=[Depends(autenticar_dono)])
def campanhas_pausar(id: int = Form(...), ativa: str = Form("0")):
    db.definir_campanha_ativa(id, ativa == "1")
    return RedirectResponse("/campanhas", status_code=303)


@app.post("/campanhas/apagar", dependencies=[Depends(autenticar_dono)])
def campanhas_apagar(id: int = Form(...)):
    db.apagar_campanha(id)
    return RedirectResponse("/campanhas?ok=" + quote("Campanha apagada."), status_code=303)


@app.post("/campanhas/enviar", dependencies=[Depends(autenticar_dono)])
def campanhas_enviar(request: Request, id: int = Form(...), publico: str = Form("todos")):
    from barbearia import campanhas as camp
    c = db.obter_campanha(id)
    if not c or not _campanhas_ligado() or not c["ativa"]:
        return RedirectResponse("/campanhas?erro=" + quote("Campanha indisponível."), status_code=303)
    if db.wa_fora_desde():
        return RedirectResponse(
            "/campanhas?erro=" + quote("O WhatsApp está fora do ar. Espere reconectar para enviar."), status_code=303)
    if publico not in camp.PUBLICOS:
        publico = "todos"
    sid = int(tenancy.salao_id())
    r = camp.enviar(c, publico, f"{_base_publica(request)}/c/{c['token']}",
                    instance=contas.instance_evolution(sid), salao_id=sid)
    texto = f"{r['enfileirados']} mensagem(ns) na fila de envio."
    if r["restantes"]:
        texto += f" Faltam {r['restantes']}: clique de novo mais tarde para mandar o resto."
    return RedirectResponse("/campanhas?ok=" + quote(texto), status_code=303)


@app.get("/c/{token}")
def pagina_campanha(token: str, servico: str = ""):
    """Página pública do link: horários livres reais por profissional; cada um abre o WhatsApp do salão."""
    from barbearia import campanhas as camp
    c = db.campanha_por_token(token)
    sal = contas.obter_salao(int(c["salao_id"])) if c else None
    if not c or not c["ativa"] or not sal or not sal.get("ativo"):
        return pagina("Link indisponível", '<div class=card><h3>Link indisponível</h3>'
                      '<p class=vazio>Este link não está mais ativo. Fale com o salão pelo WhatsApp.</p></div>',
                      logado=False, publico=True)
    tok = tenancy.definir_salao(int(c["salao_id"]))
    try:
        if not camp.ligado():
            return pagina("Link indisponível", '<div class=card><h3>Link indisponível</h3>'
                          '<p class=vazio>Este link não está mais ativo.</p></div>', logado=False, publico=True)
        servs = list(agenda.servicos().keys())
        if not servs:
            return pagina("Link indisponível", '<div class=card><p class=vazio>Sem serviços cadastrados.</p></div>',
                          logado=False, publico=True)
        servico = servico if servico in servs else servs[0]
        numero = "".join(ch for ch in (db.wa_conectado_salvo() or "") if ch.isdigit())
        preco, mins = agenda.servicos()[servico]
        jan = camp.janela_campanha(c)
        nota_horario = f" Atendimento das {jan[0]} às {jan[1]}." if jan else ""
        abas = "".join(
            f'<a class="{"ativo" if sv == servico else ""}" href="/c/{e(token)}?servico={quote(sv)}">{e(sv)}</a>'
            for sv in servs
        )
        dias_html = ""
        primeiro_aberto = True
        for g in camp.grade(c, servico):
            rotulo = f'{g["dia_semana"]}, {g["data"].strftime("%d/%m")}'
            if g["fechado"] or not g["barbeiros"]:
                motivo = "Fechado" if g["fechado"] else "Sem horário livre"
                dias_html += (f'<div class="card dia-fechado"><b>{e(rotulo)}</b> '
                              f'<span class=vazio>· {motivo}</span></div>')
                continue
            linhas = ""
            total = 0
            for nome, horas in g["barbeiros"].items():
                chips = ""
                for h in horas:
                    qs = urlencode({"servico": servico, "data": g["data"].isoformat(), "hora": h,
                                    "barbeiro": nome})
                    chips += f'<a class="slot" href="/c/{e(token)}/marcar?{qs}">{h}</a>'
                total += len(horas)
                linhas += f'<div class="slot-prof"><b>{e(nome)}</b><div class="slots">{chips}</div></div>'
            aberto = " open" if primeiro_aberto else ""
            primeiro_aberto = False
            dias_html += (f'<details class="card colapso"{aberto}><summary>{e(rotulo)} '
                          f'<small class=vazio>{total} horários</small></summary>{linhas}</details>')
        if not dias_html:
            dias_html = '<div class=card><p class=vazio>Sem datas disponíveis neste período.</p></div>'
        aviso = "Toque no horário que você quer e confirme com seu nome e WhatsApp. É rápido."
        corpo = f"""
        <section class="page-head"><span class="eyebrow">{e(c["titulo"]).upper()}</span>
          <h1>Horários livres</h1>
          <p>{e(servico)} · {int(mins)} min · R$ {preco:.2f}.{e(nota_horario)} {aviso}</p></section>
        <nav class="camp-abas" aria-label="Serviço">{abas}</nav>
        {dias_html}
        {('<p class=vazio style="text-align:center">Prefere falar com a gente? '
          f'<a class="text-link" href="https://wa.me/{numero}">Chamar no WhatsApp</a></p>') if numero else ""}"""
        return pagina(f"{sal['nome']} · horários", corpo, logado=False, publico=True, salao_publico=sal["nome"])
    finally:
        tenancy.limpar_salao(tok)


_MARCACAO_PUBLICA: dict[str, list[float]] = {}
_MARCACAO_MAX_IP_HORA = 6
_MARCACAO_MAX_FUTUROS = 2   # por WhatsApp; evita uma pessoa segurar a agenda toda


def _ip_cliente(request: Request) -> str:
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "?")


def _limite_marcacao(ip: str) -> bool:
    """True se pode tentar; mantém só a última hora de tentativas por IP (memória do processo)."""
    agora_ = time.time()
    lista = [t for t in _MARCACAO_PUBLICA.get(ip, []) if agora_ - t < 3600]
    if len(lista) >= _MARCACAO_MAX_IP_HORA:
        _MARCACAO_PUBLICA[ip] = lista
        return False
    lista.append(agora_)
    _MARCACAO_PUBLICA[ip] = lista
    if len(_MARCACAO_PUBLICA) > 5000:  # não cresce sem limite
        for k in list(_MARCACAO_PUBLICA)[:2500]:
            _MARCACAO_PUBLICA.pop(k, None)
    return True


def _campanha_publica_ativa(token: str):
    """(campanha, salão) se o link está valendo; senão (None, None). Já posiciona o salão no contexto."""
    from barbearia import campanhas as camp
    c = db.campanha_por_token(token)
    sal = contas.obter_salao(int(c["salao_id"])) if c else None
    if not c or not c["ativa"] or not sal or not sal.get("ativo"):
        return None, None, None
    tok = tenancy.definir_salao(int(c["salao_id"]))
    if not camp.ligado():
        tenancy.limpar_salao(tok)
        return None, None, None
    return c, sal, tok


def _pagina_link_indisponivel():
    return pagina("Link indisponível", '<div class=card><h3>Link indisponível</h3>'
                  '<p class=vazio>Este link não está mais ativo. Fale com o salão pelo WhatsApp.</p></div>',
                  logado=False, publico=True)


def _slot_publico_valido(c: dict, data: str, hora: str, servico: str, barbeiro: str) -> str:
    """'' se o horário existe agora para o barbeiro, dentro do período da campanha; senão o motivo."""
    from barbearia import campanhas as camp
    try:
        d = date.fromisoformat(data)
    except ValueError:
        return "Data inválida."
    if d not in camp.dias_da_pagina(c):
        return "Essa data não faz parte deste link."
    try:
        livres = agenda.horarios_livres(
            d.isoformat(), servico, janela=camp.janela_campanha(c),
            limite_dias=camp.CAMPANHA_MAX_DIAS,
        ).get("livres_por_barbeiro") or {}
    except agenda.ErroAgenda as exc:
        return str(exc)
    if hora not in (livres.get(barbeiro) or []):
        return "Esse horário acabou de ser ocupado. Escolha outro abaixo."
    return ""


@app.get("/c/{token}/marcar")
def marcar_publico_form(token: str, servico: str = "", data: str = "", hora: str = "", barbeiro: str = "",
                        erro: str = ""):
    c, sal, tok = _campanha_publica_ativa(token)
    if not c:
        return _pagina_link_indisponivel()
    try:
        motivo = _slot_publico_valido(c, data, hora, servico, barbeiro)
        voltar = f'<p><a class="text-link" href="/c/{e(token)}?servico={quote(servico)}">← Ver outros horários</a></p>'
        if motivo:
            return pagina("Horário indisponível", f'<div class=card><h3>Horário indisponível</h3>'
                          f'<p class=vazio>{e(motivo)}</p>{voltar}</div>', logado=False, publico=True,
                          salao_publico=sal["nome"])
        preco, mins = agenda.servicos()[servico]
        dia = f'{agenda.DIAS_SEMANA[date.fromisoformat(data).weekday()]}, {date.fromisoformat(data).strftime("%d/%m")}'
        aviso = f'<p class=erro>{e(erro)}</p>' if erro else ""
        manual = "" if autonomia.confirmacao_automatica() else (
            '<p class=vazio>Este salão confirma cada horário manualmente: você recebe a resposta no WhatsApp.</p>')
        corpo = f"""
        <section class="page-head"><span class="eyebrow">{e(c["titulo"]).upper()}</span>
          <h1>Confirmar horário</h1></section>
        <div class=card>
          <h3>{e(servico)} com {e(barbeiro)}</h3>
          <p>{e(dia)} às <b>{e(hora)}</b> · {int(mins)} min · R$ {preco:.2f}</p>
          {aviso}{manual}
          <form method=post action="/c/{e(token)}/marcar" class=stack-form>
            <input type=hidden name=servico value="{e(servico)}">
            <input type=hidden name=data value="{e(data)}">
            <input type=hidden name=hora value="{e(hora)}">
            <input type=hidden name=barbeiro value="{e(barbeiro)}">
            <div style="position:absolute;left:-9999px" aria-hidden=true>
              <label>Deixe em branco<input name=site tabindex=-1 autocomplete=off></label></div>
            <label for=pn>Seu nome</label>
            <input id=pn name=nome required minlength=2 maxlength=60 autocomplete=name>
            <label for=pt>Seu WhatsApp (com DDD)</label>
            <input id=pt name=telefone required inputmode=tel maxlength=20 autocomplete=tel
              placeholder="(75) 99999-0000">
            <button type=submit class=largo>Confirmar meu horário</button>
          </form>
          <small class=vazio>Usamos seu número só para confirmar e lembrar deste horário.</small>
        </div>{voltar}"""
        return pagina(f"{sal['nome']} · confirmar", corpo, logado=False, publico=True,
                      salao_publico=sal["nome"])
    finally:
        tenancy.limpar_salao(tok)


@app.post("/c/{token}/marcar")
def marcar_publico(request: Request, token: str, servico: str = Form(""), data: str = Form(""),
                   hora: str = Form(""), barbeiro: str = Form(""), nome: str = Form(""),
                   telefone: str = Form(""), site: str = Form("")):
    c, sal, tok = _campanha_publica_ativa(token)
    if not c:
        return _pagina_link_indisponivel()
    try:
        base_qs = urlencode({"servico": servico, "data": data, "hora": hora, "barbeiro": barbeiro})

        def volta(msg: str):
            return RedirectResponse(f"/c/{token}/marcar?{base_qs}&erro={quote(msg)}", status_code=303)

        if site.strip():  # robô preencheu o campo escondido: finge sucesso, não grava nada
            return RedirectResponse(f"/c/{token}", status_code=303)
        if not _limite_marcacao(_ip_cliente(request)):
            return volta("Muitas tentativas seguidas. Tente de novo mais tarde ou chame o salão no WhatsApp.")
        nome = " ".join((nome or "").split())[:60]
        if len(nome) < 2 or not any(ch.isalpha() for ch in nome):
            return volta("Digite seu nome.")
        tel = db.normalizar_telefone_br(telefone) if db.normalizar_telefone(telefone) else ""
        if not tel or len(tel) < 12:
            return volta("WhatsApp incompleto: use DDD + número.")
        if len(agenda.agendamentos_futuros(tel)) >= _MARCACAO_MAX_FUTUROS:
            return volta("Você já tem horários marcados. Para marcar mais, chame o salão no WhatsApp.")
        motivo = _slot_publico_valido(c, data, hora, servico, barbeiro)
        if motivo:
            return volta(motivo)
        from barbearia import campanhas as camp
        try:
            r = agenda.agendar(tel, nome, data, hora, servico, barbeiro,
                               janela=camp.janela_campanha(c), limite_dias=camp.CAMPANHA_MAX_DIAS,
                               origem="campanha")
        except agenda.ErroAgenda as exc:
            return volta(str(exc).split(" Consulte ver_horarios_livres")[0])
        db.salvar_cliente(tel, nome=nome)
        pendente = bool(r.get("aguarda_aprovacao"))
        dia = f'{r["dia_semana"]}, {date.fromisoformat(r["data"]).strftime("%d/%m")}'
        try:
            if pendente:
                txt = (f"Oi, {nome.split(' ')[0]}! Recebemos seu pedido: {servico} com {r['barbeiro']} em {dia} "
                       f"às {r['hora']}. Assim que o salão confirmar, avisamos por aqui.")
            else:
                txt = (f"Oi, {nome.split(' ')[0]}! Seu horário está confirmado: {servico} com {r['barbeiro']} "
                       f"em {dia} às {r['hora']} na {db.nome_salao()}. Se precisar remarcar ou cancelar, é só responder.")
            _enviar_whats_cliente(tel, txt)
        except Exception:  # noqa: BLE001
            logging.getLogger("painel").exception("Falha ao confirmar marcação pública por WhatsApp")
        titulo = "Pedido recebido!" if pendente else "Horário confirmado!"
        extra = ("O salão vai confirmar e avisar você no WhatsApp." if pendente
                 else "Mandamos a confirmação no seu WhatsApp.")
        corpo = f"""
        <div class=card><h3>{titulo}</h3>
          <p><b>{e(servico)}</b> com {e(r["barbeiro"])}<br>{e(dia)} às <b>{e(r["hora"])}</b>
          · R$ {r["preco"]:.2f}</p>
          <p class=vazio>{extra}</p>
          <p><a class="text-link" href="/c/{e(token)}">Ver outros horários</a></p></div>"""
        return pagina(f"{sal['nome']} · {titulo}", corpo, logado=False, publico=True, salao_publico=sal["nome"])
    finally:
        tenancy.limpar_salao(tok)


@app.get("/calendario/{salao_id}/{token}.ics")
def feed_ics(salao_id: int, token: str):
    esperado = _token_calendario_salao(salao_id)
    if not esperado or not secrets.compare_digest((token or "").strip(), esperado):
        raise HTTPException(404, "Calendário não encontrado")
    salao = contas.obter_salao(salao_id)
    if not salao or not salao.get("ativo"):
        raise HTTPException(404, "Calendário não encontrado")
    tok = tenancy.definir_salao(salao_id)
    try:
        ics = _montar_ics(_eventos_agenda(), f"{salao['nome']} · agenda")
    finally:
        tenancy.limpar_salao(tok)
    return PlainTextResponse(ics, media_type="text/calendar; charset=utf-8")


# ---------- admin global: salões e donos ----------
def _msg_admin(ok: str | None, erro: str | None, textos: dict[str, str]) -> str:
    if erro:
        return f'<p class="erro">{e(erro)}</p>'
    if ok and ok in textos:
        return f'<p class="ok">{e(textos[ok])}</p>'
    return ""


@app.get("/admin")
def admin_saloes(ok: str | None = None, erro: str | None = None,
                 _user: dict[str, Any] = Depends(autenticar_admin)):
    msg = _msg_admin(ok, erro, {
        "criado": "Salão criado. Se já veio com dono, ele já pode entrar no login.",
        "desativado": "Salão desativado (e os donos dele).",
    })
    cards = ""
    forms = ""
    for s in contas.listar_saloes(apenas_ativos=False):
        sid = int(s["id"])
        resumo = contas.resumo_salao(sid)
        inst = contas.instance_evolution(sid)
        gem = contas.mascarar_chave(contas.gemini_api_key(sid)) or (
            "usa a do servidor (.env)" if sid == 1 else "ainda sem chave · o dono cola no Perfil"
        )
        status_txt = '<span class="ok">ativo</span>' if s["ativo"] else '<span class="vazio">inativo</span>'
        donos_ativos = [d for d in contas.listar_donos_do_salao(sid) if d["ativo"]]
        acessos = ""
        if donos_ativos:
            for d in donos_ativos:
                u = d["username"]
                acessos += (
                    f'<li style="margin:8px 0;display:flex;flex-wrap:wrap;gap:8px;align-items:center">'
                    f'<code>{e(u)}</code>'
                    f'<a class="text-link" href="/admin/usuarios/{quote(u)}">'
                    f'Trocar usuário / senha</a></li>'
                )
            acessos = f'<ul style="list-style:none;padding:0;margin:8px 0 0">{acessos}</ul>'
        else:
            acessos = (
                '<p class="vazio" style="margin:8px 0 0">Nenhum login ainda. '
                '<a class="text-link" href="/admin/usuarios">Criar dono</a></p>'
            )
        desativar = ""
        if s["ativo"] and sid != 1:
            fid = f"des-{sid}"
            forms += (
                f'<form id="{fid}" method=post action=/admin/saloes/desativar style="display:none">'
                f'<input type=hidden name=salao_id value="{sid}"></form>'
            )
            desativar = (
                f'<button class=perigo type=submit form="{fid}" '
                f"onclick=\"return confirm('Desativar ' + {_js(resumo['nome'])} + '?')\">Desativar salão</button>"
            )
        pend = contas.pendencias(sid) if s["ativo"] else []
        pend_html = ""
        if pend:
            pend_html = (
                '<p class="{}" style="margin:8px 0 0">{}: {}</p>'.format(
                    "erro" if any(p["bloqueia"] for p in pend) else "aviso",
                    "Bot parado" if any(p["bloqueia"] for p in pend) else "Falta",
                    e("; ".join(p["texto"] for p in pend)),
                )
            )
        cards += f"""
        <div class=card style="margin-top:12px">
          <div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;align-items:baseline">
            <h3 style="margin:0">#{sid} {e(resumo['nome'])}</h3>
            {status_txt}
          </div>
          <p class=vazio style="margin:6px 0 0">Identificador <code>{e(s['slug'])}</code> ·
            {resumo['agendamentos_futuros']} na agenda ·
            {resumo['barbeiros']} profissionais · {resumo['servicos']} serviços</p>
          <p style="margin:10px 0 0"><b>Acesso ao painel</b></p>
          {acessos}
          <p class=vazio style="margin:12px 0 0">WhatsApp: <code>{e(inst)}</code><br>
            Gemini: {e(gem)}</p>
          {pend_html}
          {f'<p style="margin-top:12px">{desativar}</p>' if desativar else ''}
        </div>"""
    n_ativos = len(contas.listar_saloes(apenas_ativos=True))
    limite = contas.limite_saloes()
    capacidade = (
        f'<div class="card {"alert-panel" if n_ativos >= limite else ""}">'
        f'<p><b>{n_ativos} de {limite}</b> salões ativos nesta VPS. Cada salão é um WhatsApp '
        f'conectado na Evolution (~50·80 MB de memória cada). Para passar de {limite}, aumente '
        f'<code>LIMITE_SALOES</code> no .env e o <code>mem_limit</code> da Evolution no '
        f'docker-compose (confira com <code>docker stats</code>).</p></div>'
    )
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">ADMIN</span>
      <h1>Salões</h1>
      <p>Cada salão tem agenda, WhatsApp e login próprios.
      Use <b>Trocar usuário / senha</b> no card do salão.</p>
    </section>
    {msg}
    {capacidade}
    {forms}
    {cards or '<div class=card><p class=vazio>Nenhum salão ainda.</p></div>'}
    <div class=card>
    <h2>Novo salão</h2>
    <form method=post action=/admin/saloes/criar class=stack-form>
      <div class=form-row>
        <div><label>Identificador</label><input name=slug required maxlength=40
         placeholder="navalha-centro" pattern="[a-z0-9]+(-[a-z0-9]+)*" autocapitalize=none></div>
        <div><label>Nome</label><input name=nome required maxlength=80 placeholder="Barbearia Centro"></div>
      </div>
      {_html_endereco_com_cep(required=False, prefixo_id="admin_")}
      <div class=form-row>
        <div><label>WhatsApp do dono</label><input name=telefone_dono maxlength=20
         inputmode=numeric placeholder="5575999990000"></div>
      </div>
      <h3>Login do dono (opcional, mas recomendado)</h3>
      <p class=vazio>Já cria o acesso. Maiúscula/minúscula no usuário dá no mesmo.</p>
      <div class=form-row>
        <div><label>Usuário</label><input name=dono_username maxlength=40 minlength=3
         placeholder="ex: centro" autocapitalize=none spellcheck=false></div>
        <div><label>Senha</label><input name=dono_senha type=password minlength=4
         placeholder="mín. 4" autocomplete=new-password></div>
      </div>
      <button type=submit>Criar salão</button>
    </form>
    <p class=vazio>Nascem a instância WhatsApp e, se você preencheu, o login.
    O dono conecta o QR e cola a chave Gemini no <b>Perfil</b>.</p>
    </div>"""
    return pagina("Salões", corpo, admin=True)


@app.post("/admin/saloes/criar", dependencies=[Depends(autenticar_admin)])
def admin_criar_salao(
    slug: str = Form(...),
    nome: str = Form(...),
    endereco: str = Form(""),
    telefone_dono: str = Form(""),
    cep: str = Form(""),
    logradouro: str = Form(""),
    numero: str = Form(""),
    complemento: str = Form(""),
    bairro: str = Form(""),
    cidade: str = Form(""),
    uf: str = Form(""),
    dono_username: str = Form(""),
    dono_senha: str = Form(""),
):
    end = (endereco or "").strip()
    if not end and (logradouro or cidade):
        end = cep_mod.montar_endereco(
            logradouro=logradouro,
            numero=numero,
            complemento=complemento,
            bairro=bairro,
            cidade=cidade,
            uf=uf,
        )
    try:
        sid = contas.criar_salao(slug, nome, end, telefone_dono)
        if end:
            # grava partes no salão novo (contexto de tenancy)
            tenancy.definir_salao(int(sid))
            try:
                db.salvar_endereco(end, partes={
                    "cep": cep,
                    "logradouro": logradouro,
                    "numero": numero,
                    "complemento": complemento,
                    "bairro": bairro,
                    "cidade": cidade,
                    "uf": uf,
                })
            finally:
                tenancy.definir_salao(None)
        user = (dono_username or "").strip()
        senha = (dono_senha or "").strip()
        if user or senha:
            if not user or not senha:
                raise ValueError("Para criar o login, preencha usuário e senha juntos.")
            contas.criar_dono(user, senha, sid)
    except (ValueError, sqlite3.IntegrityError) as exc:
        erro = "Esse identificador já existe." if isinstance(exc, sqlite3.IntegrityError) else str(exc)
        return RedirectResponse("/admin?erro=" + quote(erro), status_code=303)
    return RedirectResponse("/admin?ok=criado", status_code=303)


@app.post("/admin/saloes/desativar", dependencies=[Depends(autenticar_admin)])
def admin_desativar_salao(salao_id: int = Form(...)):
    try:
        contas.desativar_salao(salao_id)
    except ValueError as exc:
        return RedirectResponse("/admin?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/admin?ok=desativado", status_code=303)


@app.get("/admin/usuarios")
def admin_usuarios(ok: str | None = None, erro: str | None = None,
                   user: dict[str, Any] = Depends(autenticar_admin)):
    msg = _msg_admin(ok, erro, {
        "criado": "Dono criado. Ele entra com esse usuário e senha.",
        "desativado": "Usuário desativado.",
        "senha": "Senha atualizada.",
        "renomeado": "Usuário renomeado.",
        "salvo": "Acesso atualizado.",
    })
    opcoes = "".join(
        f'<option value="{s["id"]}">#{s["id"]} {e(s["nome"])}</option>'
        for s in contas.listar_saloes(apenas_ativos=True)
    )
    linhas = ""
    forms = ""
    for i, u in enumerate(contas.listar_usuarios()):
        acao = f'<a class="text-link" href="/admin/usuarios/{quote(u["username"])}">Trocar acesso</a>'
        if u["ativo"] and u["papel"] != "admin" and u["username"] != user["username"]:
            fid = f"desu-{i}"
            forms += (
                f'<form id="{fid}" method=post action=/admin/usuarios/desativar style="display:none">'
                f'<input type=hidden name=username value="{e(u["username"])}"></form>'
            )
            acao += (
                f' · <button class=perigo type=submit form="{fid}" '
                f"onclick=\"return confirm('Desativar ' + {_js(u['username'])} + '?')\">Desativar</button>"
            )
        status_txt = '<span class="ok">ativo</span>' if u["ativo"] else '<span class="vazio">inativo</span>'
        salao_txt = f"#{u['salao_id']} {u['salao_nome']}" if u["salao_id"] else "·"
        linhas += (
            f"<tr><td>{e(u['username'])}</td><td>{e(u['papel'])}</td>"
            f"<td>{e(salao_txt)}</td><td>{status_txt}</td><td>{acao}</td></tr>"
        )
    corpo = f"""<div class=card>
    <h2>Usuários</h2>
    <p class=vazio>Troque usuário e senha quando quiser. Pode ser curto e fácil de lembrar.</p>
    {msg}
    {forms}
    <table><tr><th>Usuário</th><th>Papel</th><th>Salão</th><th>Status</th><th></th></tr>{linhas}</table>
    </div>
    <div class=card>
    <h3>Novo dono</h3>
    <form method=post action=/admin/usuarios/criar class=form-row>
      <div><label>Usuário</label><input name=username required maxlength=40 minlength=3
       placeholder="davi" autocapitalize=none spellcheck=false></div>
      <div><label>Senha</label><input name=senha type=password required minlength=4
       placeholder="mín. 4" autocomplete=new-password></div>
      <div><label>Salão</label><select name=salao_id required>{opcoes}</select></div>
      <button type=submit>Criar dono</button>
    </form>
    </div>"""
    return pagina("Usuários", corpo, admin=True)


@app.get("/admin/usuarios/{username}")
def admin_editar_usuario(username: str, ok: str | None = None, erro: str | None = None,
                         _user: dict[str, Any] = Depends(autenticar_admin)):
    alvo = contas.obter_usuario(username)
    if not alvo:
        raise HTTPException(404, "Usuário não encontrado")
    msg = _msg_admin(ok, erro, {
        "senha": "Senha atualizada.",
        "renomeado": "Usuário renomeado.",
        "salvo": "Acesso atualizado.",
    })
    salao_txt = f"#{alvo['salao_id']}" if alvo.get("salao_id") else "admin global"
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">ADMIN</span>
      <h1>Trocar usuário / senha</h1>
      <p>Conta <b>{e(alvo['username'])}</b> · {e(alvo['papel'])} · salão {e(salao_txt)}.
      Maiúscula/minúscula no usuário dá no mesmo.</p>
    </section>
    <div class=card>
    {msg}
    <form method=post action="/admin/usuarios/{quote(alvo['username'])}/salvar" class=stack-form>
      <div class="field">
        <label for=novo_username>Usuário de login</label>
        <input id=novo_username name=novo_username required minlength=3 maxlength=40
         value="{e(alvo['username'])}" autocapitalize=none spellcheck=false
         placeholder="ex: davi">
      </div>
      <div class="field">
        <label for=senha>Nova senha</label>
        <div class="pass-wrap">
          <input id=senha name=senha type=password minlength=4 autocomplete=new-password
           placeholder="deixe em branco para manter a atual">
          <button type=button class="pass-toggle" data-pass-toggle="senha"
            aria-pressed="false">Mostrar</button>
        </div>
        <p class=vazio>A senha diferencia maiúscula e minúscula.</p>
      </div>
      <div class="auth-actions">
        <button class="largo primary" type=submit>Salvar acesso</button>
      </div>
    </form>
    <p style="margin-top:14px">
      <a class="text-link" href="/admin">← Salões</a> ·
      <a class="text-link" href="/admin/usuarios">Usuários</a>
    </p>
    </div>"""
    return pagina("Acesso", corpo, admin=True)


@app.post("/admin/usuarios/{username}/salvar", dependencies=[Depends(autenticar_admin)])
def admin_salvar_acesso(username: str, novo_username: str = Form(...), senha: str = Form("")):
    try:
        novo = contas.atualizar_acesso(username, novo_username, senha)
    except ValueError as exc:
        return RedirectResponse(
            f"/admin/usuarios/{quote(username)}?erro=" + quote(str(exc)), status_code=303,
        )
    return RedirectResponse(f"/admin/usuarios/{quote(novo)}?ok=salvo", status_code=303)


@app.post("/admin/usuarios/{username}/senha", dependencies=[Depends(autenticar_admin)])
def admin_trocar_senha(username: str, senha: str = Form(...)):
    try:
        contas.alterar_senha(username, senha)
    except ValueError as exc:
        return RedirectResponse(
            f"/admin/usuarios/{quote(username)}?erro=" + quote(str(exc)), status_code=303,
        )
    return RedirectResponse(f"/admin/usuarios/{quote(username)}?ok=senha", status_code=303)


@app.post("/admin/usuarios/{username}/renomear", dependencies=[Depends(autenticar_admin)])
def admin_renomear_usuario(username: str, novo_username: str = Form(...)):
    try:
        novo = contas.renomear_usuario(username, novo_username)
    except ValueError as exc:
        return RedirectResponse(
            f"/admin/usuarios/{quote(username)}?erro=" + quote(str(exc)), status_code=303,
        )
    return RedirectResponse(f"/admin/usuarios/{quote(novo)}?ok=renomeado", status_code=303)


@app.post("/admin/usuarios/criar", dependencies=[Depends(autenticar_admin)])
def admin_criar_dono(username: str = Form(...), senha: str = Form(...), salao_id: int = Form(...)):
    try:
        contas.criar_dono(username, senha, salao_id)
    except ValueError as exc:
        return RedirectResponse("/admin/usuarios?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/admin/usuarios?ok=criado", status_code=303)


@app.post("/admin/usuarios/desativar", dependencies=[Depends(autenticar_admin)])
def admin_desativar_usuario(username: str = Form(...)):
    try:
        contas.desativar_usuario(username)
    except ValueError as exc:
        return RedirectResponse("/admin/usuarios?erro=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/admin/usuarios?ok=desativado", status_code=303)

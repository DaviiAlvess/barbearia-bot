"""Painel web multi-salão: dono por salão + admin global.

Rodar:  uvicorn painel:app --port 8080
Dono:   usuário criado no admin (ex.: dono) + PAINEL_SENHA
Admin:  ADMIN_USER / ADMIN_SENHA (ou PAINEL_SENHA) — gerencia salões
"""
from __future__ import annotations

import html
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

load_dotenv()

import config  # noqa: E402
from barbearia import agenda, catalogo, contas, db, tenancy  # noqa: E402

app = FastAPI(title=f"Painel - {config.NOME_BARBEARIA}", docs_url=None, redoc_url=None)
seguranca = HTTPBasic()
db.criar_tabelas()

DIAS_FOLGA = list(enumerate(agenda.DIAS_SEMANA))
e = html.escape  # nunca colocar texto do cliente no HTML sem escapar

ICO_GRADE = (
    '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" '
    'd="M2 2h5v5H2zm7 0h5v5H9zM2 9h5v5H2zm7 0h5v5H9z"/></svg>'
)
ICO_BLOCO = (
    '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" '
    'd="M3 2h10v2H3zm0 4h10v8H3zm2 2v4h6V8z"/></svg>'
)
ICO_ESTRELA = (
    '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" '
    'd="M8 1.5 9.8 5.2l4.1.6-3 2.9.7 4.1L8 11.2 4.4 13l.7-4.1-3-2.9 4.1-.6z"/></svg>'
)
ICO_PESSOA = (
    '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" '
    'd="M8 8a3 3 0 1 0 0-6 3 3 0 0 0 0 6zm0 1.5c-3 0-5.5 1.4-5.5 3.2V14h11v-1.3'
    'c0-1.8-2.5-3.2-5.5-3.2z"/></svg>'
)
ICO_TAG = (
    '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" '
    'd="M2 2h6l6 6-6 6H2V2zm3.5 5a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3z"/></svg>'
)
ICO_CARTAO = (
    '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" '
    'd="M1 3h14v10H1V3zm1 2v2h12V5H2zm0 4v3h12V9H2z"/></svg>'
)
ICO_CAL = (
    '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" '
    'd="M4 1v2H2v12h12V3h-2V1h-1.5v2h-5V1H4zm8 4H4v8h8V5z"/></svg>'
)


def autenticar(cred: HTTPBasicCredentials = Depends(seguranca)) -> dict[str, Any]:
    if not (os.getenv("PAINEL_SENHA") or os.getenv("ADMIN_SENHA")):
        raise HTTPException(503, "Defina PAINEL_SENHA (e opcionalmente ADMIN_SENHA) no .env.")
    user = contas.autenticar(cred.username, cred.password)
    if not user:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Usuário ou senha incorretos",
            headers={"WWW-Authenticate": "Basic"},
        )
    if user["papel"] == "dono":
        if not user.get("salao_id"):
            raise HTTPException(403, "Dono sem salão vinculado.")
        tenancy.definir_salao(int(user["salao_id"]))
    else:
        tenancy.limpar_salao()
    return user


def exigir_dono(user: dict[str, Any] = Depends(autenticar)) -> dict[str, Any]:
    if user["papel"] != "dono":
        raise HTTPException(status.HTTP_303_SEE_OTHER, headers={"Location": "/admin"})
    return user


def exigir_admin(user: dict[str, Any] = Depends(autenticar)) -> dict[str, Any]:
    if user["papel"] != "admin":
        raise HTTPException(403, "Só o admin pode acessar esta área.")
    return user


def _nome_marca(user: dict[str, Any] | None = None) -> str:
    if user and user.get("salao_id"):
        salao = contas.obter_salao(int(user["salao_id"]))
        if salao:
            return salao["nome"]
    return config.NOME_BARBEARIA


@app.exception_handler(agenda.ErroAgenda)
def erro_agenda(_request, exc: agenda.ErroAgenda):
    return pagina(
        "Erro",
        f"""<section class="panel alert-panel"><h2>Não foi possível concluir</h2>
        <p>{e(str(exc))}</p><p><a class="text-link" href="/">Voltar para a agenda</a></p></section>""",
        ativa="agenda",
    )


ESTILO = """
:root{
  --navy:#0b1f4a;--navy-deep:#071536;--navy-mid:#16336e;--navy-soft:#e7ecf5;
  --ink:#1a2332;--muted:#6b7280;--paper:#eef1f5;--line:#d5dbe6;--white:#fff;
  --danger:#9b2c2c;--warn:#8a4b18;--warn-soft:#f7eee4;
  --radius:14px;
  font-family:"Avenir Next","Segoe UI",Helvetica,sans-serif;color:var(--ink);
  background:var(--paper)
}
*{box-sizing:border-box}body{margin:0;min-height:100vh;background:
  radial-gradient(1200px 480px at 10% -10%,#d9e0ec 0%,transparent 55%),
  radial-gradient(900px 420px at 100% 0%,#cfd7e6 0%,transparent 50%),
  var(--paper)}
a{color:inherit;text-decoration:none}button,input,select,textarea{font:inherit}
button{cursor:pointer;border:0}button:disabled{opacity:.55;cursor:wait}
button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible,
textarea:focus-visible{outline:3px solid #7f92b8;outline-offset:2px}
input,select,textarea{min-width:0;width:100%;color:var(--ink);background:var(--white);
  border:1px solid var(--line);border-radius:8px;padding:11px 12px}
textarea{min-height:84px;resize:vertical}
h1,h2,h3,p{margin:0}h1,h2,h3{font-family:Georgia,"Iowan Old Style",serif;letter-spacing:-.02em}
.shell{max-width:960px;margin:0 auto;padding:18px 16px 40px}
.topline{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:14px}
.brand{display:flex;align-items:center;gap:10px;min-width:0}
.brand-mark{display:inline-grid;place-items:center;width:34px;height:34px;
  border-radius:11px 11px 11px 4px;background:var(--navy);color:#fff;
  font:700 26px/1 Georgia,serif;padding-bottom:3px;flex-shrink:0}
.brand-name{font:700 22px/1.1 Georgia,"Iowan Old Style",serif;letter-spacing:-.04em;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.brand-name span{color:var(--muted);font-weight:500}
.owner-chip{display:inline-flex;align-items:center;justify-content:center;width:34px;height:34px;
  border-radius:50%;background:#dde3ee;color:var(--navy);font-size:13px;font-weight:700;
  border:1px solid var(--line)}
.nav{display:flex;gap:6px;overflow-x:auto;padding:0 2px 8px;margin:0 -2px 18px;
  scrollbar-width:thin;-webkit-overflow-scrolling:touch;scroll-padding-inline:12px}
.nav-item{flex:0 0 auto;display:inline-flex;align-items:center;gap:8px;padding:10px 14px;
  border-radius:999px;color:var(--muted);font-size:13px;font-weight:600;
  background:transparent;border:1px solid transparent}
.nav-item:hover{background:#e4e8ef;color:var(--ink)}
.nav-item.active{background:#e1e6ef;color:var(--ink);border-color:#cfd6e3}
.nav-item svg{width:14px;height:14px;opacity:.8}
.nav-item .nav-short{display:none}
.page-head{margin-bottom:16px}
.page-head .eyebrow{display:block;font-size:10px;font-weight:700;letter-spacing:.16em;
  color:var(--muted);margin-bottom:8px}
.page-head h1{font-size:clamp(26px,5vw,34px);font-weight:650;color:var(--ink);margin-bottom:6px}
.page-head p{color:var(--muted);font-size:14px;line-height:1.5}
.primary,.secondary,.perigo{display:inline-flex;align-items:center;justify-content:center;gap:8px;
  min-height:44px;padding:11px 16px;border-radius:12px;font-size:14px;font-weight:650}
.primary{background:var(--navy);color:#fff;width:100%}
.primary:hover{background:var(--navy-mid)}
.secondary{background:var(--white);color:var(--ink);border:1px solid var(--line)}
.secondary:hover{background:var(--navy-soft)}
.perigo{background:var(--danger);color:#fff}
.perigo:hover{background:#7f2222}
.text-link{color:var(--navy-mid);font-weight:650;font-size:13px}
.text-link:hover{text-decoration:underline}
.period{display:grid;grid-template-columns:44px 1fr 44px;gap:8px;align-items:center;
  margin:14px 0 8px}
.period a{display:grid;place-items:center;height:44px;border-radius:12px;background:var(--white);
  border:1px solid var(--line);color:var(--ink);font-size:18px}
.period a:hover{background:var(--navy-soft)}
.period-label{display:flex;align-items:center;justify-content:center;gap:10px;min-height:44px;
  background:var(--white);border:1px solid var(--line);border-radius:12px;padding:8px 12px;
  font-weight:650;font-size:14px}
.period-label input[type=date]{width:auto;border:0;padding:0;background:transparent;font-weight:650}
.period-actions{display:flex;justify-content:center;margin-bottom:16px}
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
.panel{background:var(--white);border:1px solid var(--line);border-radius:var(--radius);
  padding:18px;margin-bottom:14px}
.panel h2,.panel h3{font-size:17px;margin-bottom:14px}
.panel .muted{color:var(--muted);font-size:13px;line-height:1.5;margin-bottom:14px}
.stack-form{display:grid;gap:12px}
.form-row{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.form-row-2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.form-row label,.form-row-2 label,.stack-form > label{display:grid;gap:6px;font-size:12px;
  font-weight:650;color:var(--muted)}
.check-grid{display:flex;flex-wrap:wrap;gap:8px}
.check-grid label{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;
  color:var(--ink);background:var(--navy-soft);padding:8px 10px;border-radius:999px}
.check-grid input{width:auto}
.table-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch}
table{width:100%;border-collapse:collapse;min-width:520px}
th,td{padding:12px 10px;border-bottom:1px solid var(--line);text-align:left;
  vertical-align:top;font-size:13px}
th{color:var(--muted);font-size:12px;font-weight:650}
td small{color:var(--muted)}
.vazio{color:var(--muted);font-size:14px;padding:8px 0}
.alert-panel{background:var(--warn-soft);border-color:#ead3bb;color:var(--warn)}
.alert-panel h2{color:var(--ink)}
.alert-panel a{color:var(--navy-mid)}
.list-plain{margin:0;padding-left:18px;line-height:1.7}
.code{font-family:ui-monospace,Consolas,monospace;font-size:12px;background:#e8edf6;
  padding:10px 12px;border-radius:8px;overflow-wrap:anywhere;display:block}
@media(max-width:760px){
  .metrics{grid-template-columns:1fr}
  .form-row,.form-row-2{grid-template-columns:1fr}
  .period-label{flex-wrap:wrap;text-align:center}
  .brand-name span{display:none}
  .nav-item .nav-full{display:none}.nav-item .nav-short{display:inline}
  .nav{mask-image:linear-gradient(90deg,#000 85%,transparent)}
}
"""


def _nav(ativa: str) -> str:
    itens = (
        ("agenda", "/", "Agenda", "Agenda", ICO_GRADE),
        ("bloqueios", "/bloqueios", "Folgas e feriados", "Folgas", ICO_BLOCO),
        ("avaliacoes", "/avaliacoes", "Avaliações", "Notas", ICO_ESTRELA),
        ("barbeiros", "/barbeiros", "Barbeiros", "Equipe", ICO_PESSOA),
        ("itens", "/itens", "Itens / serviços", "Itens", ICO_TAG),
        ("despesas", "/despesas", "Despesas", "Caixa", ICO_CARTAO),
        ("integracoes", "/integracoes", "Agenda externa", "Calendário", ICO_CAL),
    )
    return "".join(
        f'<a class="nav-item{" active" if chave == ativa else ""}" href="{href}" title="{rotulo}">'
        f'{icone}<span class="nav-full">{rotulo}</span>'
        f'<span class="nav-short">{curto}</span></a>'
        for chave, href, rotulo, curto, icone in itens
    )


def pagina(titulo: str, corpo: str, *, ativa: str = "agenda",
           user: dict[str, Any] | None = None, admin: bool = False) -> HTMLResponse:
    nome = _nome_marca(user)
    marca = (nome[:1] or "B").lower()
    chip = "A" if admin or (user and user.get("papel") == "admin") else "D"
    nav = _nav_admin(ativa) if admin else _nav(ativa)
    return HTMLResponse(f"""<!doctype html>
<html lang="pt-br"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#0b1f4a">
<title>{e(titulo)} · {e(nome)}</title>
<style>{ESTILO}</style>
</head><body>
<div class="shell">
  <header class="topline">
    <div class="brand">
      <span class="brand-mark" aria-hidden="true">{e(marca)}</span>
      <div class="brand-name">{e(nome)} <span>· {"admin" if admin else "painel"}</span></div>
    </div>
    <div class="owner-chip" title="{e(user["username"] if user else chip)}" aria-label="Conta">{e(chip)}</div>
  </header>
  <nav class="nav" aria-label="Seções do painel">{nav}</nav>
  <main>{corpo}</main>
</div>
</body></html>""")


def _nav_admin(ativa: str) -> str:
    itens = (
        ("admin", "/admin", "Saloes", "Saloes", ICO_GRADE),
        ("usuarios", "/admin/usuarios", "Usuarios", "Users", ICO_PESSOA),
    )
    return "".join(
        f'<a class="nav-item{" active" if chave == ativa else ""}" href="{href}" title="{rotulo}">'
        f'{icone}<span class="nav-full">{rotulo}</span>'
        f'<span class="nav-short">{curto}</span></a>'
        for chave, href, rotulo, curto, icone in itens
    )


def _tabela(cabecalhos: list[str], corpo_html: str, vazio: str) -> str:
    if not corpo_html:
        return f'<p class="vazio">{e(vazio)}</p>'
    th = "".join(f"<th>{e(h)}</th>" for h in cabecalhos)
    return (
        f'<div class="table-wrap"><table><thead><tr>{th}</tr></thead>'
        f"<tbody>{corpo_html}</tbody></table></div>"
    )


def _token_calendario() -> str | None:
    token = (os.getenv("CALENDARIO_TOKEN") or "").strip()
    return token or None


# ---------- Agenda (funções anteriores) ----------
@app.get("/", dependencies=[Depends(exigir_dono)])
def ver_agenda(data: str | None = None):
    d = agenda.ler_data(data) if data else agenda.agora().date()
    itens = agenda.agenda_do_dia(d)
    total = sum(i["preco"] or 0 for i in itens)
    media = (total / len(itens)) if itens else 0
    hoje = agenda.agora().date()
    linhas = "".join(
        f"<tr><td>{e(i['inicio'][11:])}</td><td>{e(i['barbeiro'])}</td><td>{e(i['servico'])}</td>"
        f"<td>{e(i['nome_cliente'] or '')}<br><small>{e(i['telefone'])}</small></td>"
        f"<td>R$ {i['preco'] or 0:.2f}</td><td><form method=post action=/cancelar "
        f"onsubmit=\"return confirm('Cancelar este horário?')\">"
        f"<input type=hidden name=id value={i['id']}>"
        f"<input type=hidden name=data value={d.isoformat()}>"
        f"<button class=perigo type=submit>Cancelar</button></form></td></tr>"
        for i in itens
    )
    anterior, proximo = d - timedelta(days=1), d + timedelta(days=1)
    ir_hoje = (
        f'<div class="period-actions">'
        f'<a class="text-link" href="/?data={hoje.isoformat()}">Ir para o dia atual</a></div>'
        if d != hoje else ""
    )
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">VISÃO DO DIA</span>
      <h1>Agenda da casa</h1>
      <p>Confira atendimentos, valores e cancele horários quando precisar.</p>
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
        <div class="label"><span>Resultado do dia</span></div>
        <strong>R$ {total:.2f}</strong>
        <p>{len(itens)} atendimento(s) confirmado(s)</p>
        <span class="hero-ring" aria-hidden="true"></span>
      </article>
      <article class="metric">
        <div class="label"><span>Atendimentos</span><span class="chip" aria-hidden="true">·</span></div>
        <strong>{len(itens)}</strong>
        <p>horários na agenda</p>
      </article>
      <article class="metric">
        <div class="label"><span>Ticket médio</span><span class="chip" aria-hidden="true">·</span></div>
        <strong>R$ {media:.2f}</strong>
        <p>média por atendimento</p>
      </article>
    </section>
    <section class="panel" id="lista">
      <h2>Movimentação do dia</h2>
      {_tabela(
          ["Hora", "Barbeiro", "Serviço", "Cliente", "Valor", ""],
          linhas,
          "Nenhum horário marcado neste dia.",
      )}
    </section>"""
    return pagina("Agenda", corpo, ativa="agenda")


@app.post("/cancelar", dependencies=[Depends(exigir_dono)])
def cancelar(id: int = Form(...), data: str = Form(...)):
    with db.conexao() as con:
        row = con.execute(
            "SELECT telefone FROM agendamentos WHERE salao_id = ? AND id = ?",
            (tenancy.salao_id(), id),
        ).fetchone()
    if row:
        agenda.cancelar(row["telefone"], id)
    return RedirectResponse(f"/?data={data}", status_code=303)


# ---------- Folgas e feriados ----------
@app.get("/bloqueios", dependencies=[Depends(exigir_dono)])
def ver_bloqueios():
    with db.conexao() as con:
        rows = con.execute(
            "SELECT * FROM bloqueios WHERE salao_id = ? AND data >= ? ORDER BY data",
            (tenancy.salao_id(), agenda.agora().date().isoformat()),
        ).fetchall()
    linhas = "".join(
        f"<tr><td>{e(r['data'])}</td><td>{e(r['barbeiro'] or 'Barbearia toda')}</td>"
        f"<td>{e(r['motivo'] or '')}</td><td><form method=post action=/desbloquear>"
        f"<input type=hidden name=data value={e(r['data'])}>"
        f"<input type=hidden name=barbeiro value=\"{e(r['barbeiro'] or '')}\">"
        f"<button class=secondary type=submit>Remover</button></form></td></tr>"
        for r in rows
    )
    opcoes = "".join(f"<option>{e(b)}</option>" for b in catalogo.barbeiros())
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">OPERAÇÃO</span>
      <h1>Folgas e feriados</h1>
      <p>Feche a casa ou liberte um barbeiro em um dia específico.</p>
    </section>
    <section class="panel">
      <h2>Fechar dia ou dar folga</h2>
      <p class="muted">Bloqueios futuros impedem novos agendamentos nesse dia.</p>
      <form class="stack-form" method="post" action="/bloquear">
        <div class="form-row">
          <label>Data<input type="date" name="data" required></label>
          <label>Escopo<select name="barbeiro"><option value="">Barbearia toda</option>
            {opcoes}</select></label>
          <label>Motivo<input name="motivo" placeholder="Opcional" maxlength="120"></label>
        </div>
        <button class="primary" type="submit">+ Registrar bloqueio</button>
      </form>
    </section>
    <section class="panel">
      <h2>Próximos bloqueios</h2>
      {_tabela(["Data", "Escopo", "Motivo", ""], linhas, "Nenhum bloqueio futuro.")}
    </section>"""
    return pagina("Folgas e feriados", corpo, ativa="bloqueios")


@app.post("/bloquear", dependencies=[Depends(exigir_dono)])
def bloquear(data: str = Form(...), barbeiro: str = Form(""), motivo: str = Form("")):
    afetados = agenda.bloquear(data, barbeiro or None, motivo or None)
    if not afetados:
        return RedirectResponse("/bloqueios", status_code=303)
    lista = "".join(
        f"<li>{e(a['inicio'])} — {e(a['barbeiro'])} — "
        f"{e(a['nome_cliente'] or '')} ({e(a['telefone'])})</li>"
        for a in afetados
    )
    return pagina(
        "Atenção",
        f"""<section class="panel alert-panel">
          <h2>Bloqueado, mas já tinha gente marcada</h2>
          <p>Fale com esses clientes para remarcar:</p>
          <ul class="list-plain">{lista}</ul>
          <p><a class="text-link" href="/bloqueios">Voltar para folgas</a></p>
        </section>""",
        ativa="bloqueios",
    )


@app.post("/desbloquear", dependencies=[Depends(exigir_dono)])
def desbloquear(data: str = Form(...), barbeiro: str = Form("")):
    agenda.desbloquear(data, barbeiro or None)
    return RedirectResponse("/bloqueios", status_code=303)


# ---------- Avaliações ----------
@app.get("/avaliacoes", dependencies=[Depends(exigir_dono)])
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
        media_geral = "—"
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
    <section class="panel">
      <h2>Por barbeiro</h2>
      {_tabela(["Barbeiro", "Média", "Avaliações"], barbeiros, "Sem avaliações nos últimos 30 dias.")}
    </section>
    <section class="panel">
      <h2>Comentários</h2>
      {_tabela(
          ["Nota", "Barbeiro", "Comentário", "Cliente"],
          comentarios,
          "Nenhum comentário recente.",
      )}
    </section>"""
    return pagina("Avaliações", corpo, ativa="avaliacoes")


# ---------- Cadastro de barbeiros ----------
@app.get("/barbeiros", dependencies=[Depends(exigir_dono)])
def ver_barbeiros():
    equipe = catalogo.barbeiros(apenas_ativos=False)
    linhas = ""
    for nome, info in equipe.items():
        if not info.get("ativo", True):
            continue
        folgas = ", ".join(agenda.DIAS_SEMANA[d] for d in info.get("folgas", [])) or "—"
        checks = "".join(
            f'<label><input type="checkbox" name="folga_{i}" value="{i}" form="edit-{e(nome)}"'
            f'{" checked" if i in info.get("folgas", []) else ""}> {e(dia)}</label>'
            for i, dia in DIAS_FOLGA
        )
        linhas += f"""
        <tr>
          <td>
            <form id="edit-{e(nome)}" method="post" action="/barbeiros/salvar" class="stack-form">
              <input type="hidden" name="nome_original" value="{e(nome)}">
              <label>Nome<input name="nome" value="{e(nome)}" required maxlength="60"></label>
              <label>Especialidade
                <input name="especialidade" value="{e(info.get('especialidade') or '')}" maxlength="120">
              </label>
              <div><span class="muted">Folgas semanais</span><div class="check-grid">{checks}</div></div>
              <button class="secondary" type="submit">Salvar</button>
            </form>
          </td>
          <td>{e(folgas)}</td>
          <td>
            <form method="post" action="/barbeiros/remover"
              onsubmit="return confirm('Desativar {e(nome)}?')">
              <input type="hidden" name="nome" value="{e(nome)}">
              <button class="perigo" type="submit">Desativar</button>
            </form>
          </td>
        </tr>"""
    checks_novo = "".join(
        f'<label><input type="checkbox" name="folga_{i}" value="{i}"> {e(dia)}</label>'
        for i, dia in DIAS_FOLGA
    )
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">EQUIPE</span>
      <h1>Cadastro de barbeiros</h1>
      <p>Quem aparece na agenda do bot e no WhatsApp. Desativar não apaga histórico.</p>
    </section>
    <section class="panel">
      <h2>Novo barbeiro</h2>
      <form class="stack-form" method="post" action="/barbeiros/salvar">
        <div class="form-row-2">
          <label>Nome<input name="nome" required maxlength="60" placeholder="Ex.: Marcos"></label>
          <label>Especialidade
            <input name="especialidade" maxlength="120" placeholder="Ex.: degradê e barba">
          </label>
        </div>
        <div><span class="muted">Folgas semanais fixas</span>
          <div class="check-grid">{checks_novo}</div></div>
        <button class="primary" type="submit">+ Cadastrar barbeiro</button>
      </form>
    </section>
    <section class="panel">
      <h2>Equipe ativa</h2>
      {_tabela(["Cadastro", "Folgas", ""], linhas, "Nenhum barbeiro ativo.")}
    </section>"""
    return pagina("Barbeiros", corpo, ativa="barbeiros")


def _folgas_do_form(form) -> list[int]:
    return [i for i, _ in DIAS_FOLGA if form.get(f"folga_{i}") is not None]


@app.post("/barbeiros/salvar", dependencies=[Depends(exigir_dono)])
async def salvar_barbeiro(request: Request):
    form = await request.form()
    nome = str(form.get("nome") or "")
    original = str(form.get("nome_original") or "").strip()
    especialidade = str(form.get("especialidade") or "")
    try:
        if original and original != nome.strip():
            catalogo.remover_barbeiro(original)
        catalogo.salvar_barbeiro(nome, especialidade, _folgas_do_form(form), ativo=True)
    except ValueError as err:
        return pagina(
            "Barbeiros",
            f'<section class="panel alert-panel"><h2>{e(str(err))}</h2>'
            f'<p><a class="text-link" href="/barbeiros">Voltar</a></p></section>',
            ativa="barbeiros",
        )
    return RedirectResponse("/barbeiros", status_code=303)


@app.post("/barbeiros/remover", dependencies=[Depends(exigir_dono)])
def remover_barbeiro(nome: str = Form(...)):
    catalogo.remover_barbeiro(nome)
    return RedirectResponse("/barbeiros", status_code=303)


# ---------- Cadastro de itens / serviços ----------
@app.get("/itens", dependencies=[Depends(exigir_dono)])
def ver_itens():
    itens = catalogo.servicos(apenas_ativos=True)
    linhas = ""
    for nome, (preco, minutos) in itens.items():
        linhas += f"""
        <tr>
          <td>
            <form method="post" action="/itens/salvar" class="stack-form">
              <input type="hidden" name="nome_original" value="{e(nome)}">
              <label>Nome<input name="nome" value="{e(nome)}" required maxlength="80"></label>
              <div class="form-row-2">
                <label>Preço (R$)
                  <input name="preco" type="number" min="0" step="0.01" value="{preco:.2f}" required>
                </label>
                <label>Duração (min)
                  <input name="duracao_min" type="number" min="5" step="5" value="{minutos}" required>
                </label>
              </div>
              <button class="secondary" type="submit">Salvar</button>
            </form>
          </td>
          <td>R$ {preco:.2f}<br><small>{minutos} min</small></td>
          <td>
            <form method="post" action="/itens/remover"
              onsubmit="return confirm('Desativar {e(nome)}?')">
              <input type="hidden" name="nome" value="{e(nome)}">
              <button class="perigo" type="submit">Desativar</button>
            </form>
          </td>
        </tr>"""
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">CATÁLOGO</span>
      <h1>Cadastro de itens</h1>
      <p>Serviços oferecidos no WhatsApp e na agenda, com preço e duração.</p>
    </section>
    <section class="panel">
      <h2>Novo item</h2>
      <form class="stack-form" method="post" action="/itens/salvar">
        <label>Nome<input name="nome" required maxlength="80" placeholder="Ex.: Corte infantil"></label>
        <div class="form-row-2">
          <label>Preço (R$)
            <input name="preco" type="number" min="0" step="0.01" required placeholder="35.00">
          </label>
          <label>Duração (min)
            <input name="duracao_min" type="number" min="5" step="5" required value="30">
          </label>
        </div>
        <button class="primary" type="submit">+ Cadastrar item</button>
      </form>
    </section>
    <section class="panel">
      <h2>Itens ativos</h2>
      {_tabela(["Cadastro", "Resumo", ""], linhas, "Nenhum item ativo.")}
    </section>"""
    return pagina("Itens", corpo, ativa="itens")


@app.post("/itens/salvar", dependencies=[Depends(exigir_dono)])
def salvar_item(
    nome: str = Form(...),
    preco: float = Form(...),
    duracao_min: int = Form(...),
    nome_original: str = Form(""),
):
    try:
        if nome_original.strip() and nome_original.strip() != nome.strip():
            catalogo.remover_servico(nome_original.strip())
        catalogo.salvar_servico(nome, preco, duracao_min, ativo=True)
    except ValueError as err:
        return pagina(
            "Itens",
            f'<section class="panel alert-panel"><h2>{e(str(err))}</h2>'
            f'<p><a class="text-link" href="/itens">Voltar</a></p></section>',
            ativa="itens",
        )
    return RedirectResponse("/itens", status_code=303)


@app.post("/itens/remover", dependencies=[Depends(exigir_dono)])
def remover_item(nome: str = Form(...)):
    catalogo.remover_servico(nome)
    return RedirectResponse("/itens", status_code=303)


# ---------- Despesas ----------
@app.get("/despesas", dependencies=[Depends(exigir_dono)])
def ver_despesas():
    mes = agenda.agora().strftime("%Y-%m")
    total_mes = catalogo.total_despesas_mes(mes)
    rows = catalogo.listar_despesas()
    linhas = "".join(
        f"<tr><td>{e(r['data'])}</td><td>{e(r['descricao'])}</td>"
        f"<td>{e(r['categoria'] or '—')}</td><td>R$ {r['valor']:.2f}</td>"
        f"<td><form method=post action=/despesas/apagar "
        f"onsubmit=\"return confirm('Apagar esta despesa?')\">"
        f"<input type=hidden name=id value={r['id']}>"
        f"<button class=perigo type=submit>Apagar</button></form></td></tr>"
        for r in rows
    )
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">CAIXA</span>
      <h1>Despesas</h1>
      <p>Registre saídas da casa para acompanhar o mês junto da agenda.</p>
    </section>
    <section class="metrics">
      <article class="metric hero">
        <div class="label"><span>Despesas do mês</span></div>
        <strong>R$ {total_mes:.2f}</strong>
        <p>{mes}</p>
        <span class="hero-ring" aria-hidden="true"></span>
      </article>
      <article class="metric">
        <div class="label"><span>Lançamentos</span><span class="chip" aria-hidden="true">·</span></div>
        <strong>{len(rows)}</strong>
        <p>registros recentes</p>
      </article>
      <article class="metric">
        <div class="label"><span>Média</span><span class="chip" aria-hidden="true">·</span></div>
        <strong>R$ {(total_mes / max(1, sum(1 for r in rows if r['data'].startswith(mes)))):.2f}</strong>
        <p>por lançamento no mês</p>
      </article>
    </section>
    <section class="panel">
      <h2>Nova despesa</h2>
      <form class="stack-form" method="post" action="/despesas/adicionar">
        <div class="form-row">
          <label>Data<input type="date" name="data" required
            value="{agenda.agora().date().isoformat()}"></label>
          <label>Valor (R$)
            <input name="valor" type="number" min="0.01" step="0.01" required placeholder="50.00">
          </label>
          <label>Categoria
            <input name="categoria" maxlength="60" placeholder="Ex.: produtos, aluguel">
          </label>
        </div>
        <label>Descrição
          <input name="descricao" required maxlength="200" placeholder="O que foi pago">
        </label>
        <button class="primary" type="submit">+ Registrar despesa</button>
      </form>
    </section>
    <section class="panel">
      <h2>Lançamentos</h2>
      {_tabela(
          ["Data", "Descrição", "Categoria", "Valor", ""],
          linhas,
          "Nenhuma despesa registrada.",
      )}
    </section>"""
    return pagina("Despesas", corpo, ativa="despesas")


@app.post("/despesas/adicionar", dependencies=[Depends(exigir_dono)])
def adicionar_despesa(
    data: str = Form(...),
    descricao: str = Form(...),
    valor: float = Form(...),
    categoria: str = Form(""),
):
    try:
        agenda.ler_data(data)
        catalogo.adicionar_despesa(data, descricao, valor, categoria)
    except (agenda.ErroAgenda, ValueError) as err:
        return pagina(
            "Despesas",
            f'<section class="panel alert-panel"><h2>{e(str(err))}</h2>'
            f'<p><a class="text-link" href="/despesas">Voltar</a></p></section>',
            ativa="despesas",
        )
    return RedirectResponse("/despesas", status_code=303)


@app.post("/despesas/apagar", dependencies=[Depends(exigir_dono)])
def apagar_despesa(id: int = Form(...)):
    catalogo.apagar_despesa(id)
    return RedirectResponse("/despesas", status_code=303)


# ---------- Integração Google Calendar / apps de agenda ----------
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
        "PRODID:-//Barbearia Bot//Painel//PT",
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


def _eventos_agenda(dias: int = 60) -> list[dict]:
    inicio = agenda.agora().date()
    fim = inicio + timedelta(days=dias)
    with db.conexao() as con:
        rows = con.execute(
            """SELECT id, barbeiro, servico, nome_cliente, telefone, inicio, fim
               FROM agendamentos
               WHERE salao_id = ? AND status = 'confirmado' AND inicio >= ? AND inicio < ?
               ORDER BY inicio""",
            (tenancy.salao_id(), inicio.isoformat() + " 00:00", fim.isoformat() + " 23:59"),
        ).fetchall()
    eventos = []
    for r in rows:
        ini = datetime.strptime(r["inicio"], "%Y-%m-%d %H:%M")
        fim_ev = datetime.strptime(r["fim"], "%Y-%m-%d %H:%M")
        titulo = f"{r['servico']} · {r['barbeiro']}"
        desc = f"Cliente: {r['nome_cliente'] or '—'}\\nTelefone: {r['telefone']}"
        eventos.append({
            "uid": f"agendamento-{r['id']}@barbearia-bot",
            "inicio": ini.strftime("%Y%m%dT%H%M%S"),
            "fim": fim_ev.strftime("%Y%m%dT%H%M%S"),
            "titulo": titulo,
            "descricao": desc,
        })
    return eventos


@app.get("/integracoes", dependencies=[Depends(exigir_dono)])
def ver_integracoes(request: Request):
    token = _token_calendario()
    base = str(request.base_url).rstrip("/")
    if token:
        sid = tenancy.salao_id()
        url = f"{base}/calendario/{sid}/{quote(token)}.ics"
        bloco_url = f'<code class="code">{e(url)}</code>'
        dica = (
            "No Google Agenda: Configurações → Adicionar agenda → "
            "Por URL → cole o link acima. No Apple Calendar / Outlook, "
            "use a mesma URL (assinatura ICS)."
        )
    else:
        bloco_url = (
            '<p class="muted">Defina <strong>CALENDARIO_TOKEN</strong> no .env '
            "(uma senha longa) e reinicie o painel para gerar o link.</p>"
        )
        dica = "Sem token, o feed público não fica disponível (de propósito)."
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">INTEGRAÇÕES</span>
      <h1>Agenda externa</h1>
      <p>Leve os horários confirmados para o Google Agenda ou outro app via ICS.</p>
    </section>
    <section class="panel">
      <h2>Feed ICS (Google / Apple / Outlook)</h2>
      <p class="muted">{dica}</p>
      {bloco_url}
      <p class="muted" style="margin-top:12px">
        O feed mostra os próximos 60 dias de atendimentos confirmados.
        Quem tiver o link consegue ler a agenda — trate o token como senha.
      </p>
      <p><a class="secondary" href="/calendario/baixar.ics">Baixar arquivo .ics agora</a></p>
    </section>
    <section class="panel">
      <h2>O que já funciona aqui</h2>
      <ul class="list-plain">
        <li>Agenda do dia, cancelar horário, folgas/feriados e avaliações</li>
        <li>Cadastro de barbeiros e de itens/serviços (usados pelo bot)</li>
        <li>Despesas do mês</li>
        <li>Exportação ICS para apps de calendário</li>
      </ul>
    </section>"""
    return pagina("Agenda externa", corpo, ativa="integracoes")


@app.get("/calendario/baixar.ics")
def baixar_ics(user: dict[str, Any] = Depends(exigir_dono)):
    nome = _nome_marca(user)
    ics = _montar_ics(_eventos_agenda(), f"{nome} — agenda")
    return PlainTextResponse(
        ics,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="agenda-barbearia.ics"'},
    )


@app.get("/calendario/{salao_id}/{token}.ics")
def feed_ics(salao_id: int, token: str):
    esperado = _token_calendario()
    if not esperado or not secrets.compare_digest(token, esperado):
        raise HTTPException(404, "Calendário não encontrado")
    salao = contas.obter_salao(salao_id)
    if not salao or not salao.get("ativo"):
        raise HTTPException(404, "Calendário não encontrado")
    tok = tenancy.definir_salao(salao_id)
    try:
        ics = _montar_ics(_eventos_agenda(), f"{salao['nome']} — agenda")
    finally:
        tenancy.limpar_salao(tok)
    return PlainTextResponse(ics, media_type="text/calendar; charset=utf-8")


# ---------- Admin global (seu perfil) ----------
@app.get("/admin")
def admin_home(user: dict[str, Any] = Depends(exigir_admin)):
    saloes = contas.listar_saloes(apenas_ativos=False)
    linhas = ""
    for s in saloes:
        resumo = contas.resumo_salao(s["id"]) if s["ativo"] else {
            "agendamentos_futuros": 0, "barbeiros": 0, "servicos": 0,
        }
        status_txt = "ativo" if s["ativo"] else "inativo"
        acao = ""
        if s["ativo"] and s["id"] != 1:
            acao = (
                f'<form method="post" action="/admin/saloes/desativar" '
                f'onsubmit="return confirm(\'Desativar {e(s["nome"])}?\')">'
                f'<input type="hidden" name="salao_id" value="{s["id"]}">'
                f'<button class="perigo" type="submit">Desativar</button></form>'
            )
        linhas += (
            f"<tr><td>{s['id']}</td><td>{e(s['slug'])}</td><td>{e(s['nome'])}</td>"
            f"<td>{status_txt}</td>"
            f"<td>{resumo['agendamentos_futuros']} agenda · "
            f"{resumo['barbeiros']} barbeiros · {resumo['servicos']} itens</td>"
            f"<td>{acao}</td></tr>"
        )
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">ADMIN</span>
      <h1>Saloes</h1>
      <p>Monitore, crie e desative salões. Cada um tem dados e dono separados.
         Não altera outros projetos na VPS (ex.: CondoOrganize).</p>
    </section>
    <section class="panel">
      <h2>Novo salão</h2>
      <form class="stack-form" method="post" action="/admin/saloes/criar">
        <div class="form-row">
          <label>Slug<input name="slug" required maxlength="40"
            placeholder="ex.: navalha-centro" pattern="[a-z0-9]+(-[a-z0-9]+)*"></label>
          <label>Nome<input name="nome" required maxlength="80"
            placeholder="Barbearia Centro"></label>
          <label>WhatsApp do dono
            <input name="telefone_dono" maxlength="20" placeholder="5575..."></label>
        </div>
        <label>Endereço<input name="endereco" maxlength="200"></label>
        <button class="primary" type="submit">+ Criar salão</button>
      </form>
    </section>
    <section class="panel">
      <h2>Lista</h2>
      {_tabela(
          ["ID", "Slug", "Nome", "Status", "Resumo", ""],
          linhas,
          "Nenhum salão.",
      )}
    </section>"""
    return pagina("Admin", corpo, ativa="admin", user=user, admin=True)


@app.post("/admin/saloes/criar")
def admin_criar_salao(
    slug: str = Form(...),
    nome: str = Form(...),
    endereco: str = Form(""),
    telefone_dono: str = Form(""),
    user: dict[str, Any] = Depends(exigir_admin),
):
    try:
        contas.criar_salao(slug, nome, endereco, telefone_dono)
    except ValueError as err:
        return pagina(
            "Admin",
            f'<section class="panel alert-panel"><h2>{e(str(err))}</h2>'
            f'<p><a class="text-link" href="/admin">Voltar</a></p></section>',
            ativa="admin", user=user, admin=True,
        )
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/saloes/desativar")
def admin_desativar_salao(
    salao_id: int = Form(...),
    _user: dict[str, Any] = Depends(exigir_admin),
):
    try:
        contas.desativar_salao(salao_id)
    except ValueError as err:
        raise HTTPException(400, str(err)) from err
    return RedirectResponse("/admin", status_code=303)


@app.get("/admin/usuarios")
def admin_usuarios(user: dict[str, Any] = Depends(exigir_admin)):
    usuarios = contas.listar_usuarios()
    saloes = contas.listar_saloes(apenas_ativos=True)
    opcoes = "".join(
        f'<option value="{s["id"]}">{e(s["nome"])} (#{s["id"]})</option>' for s in saloes
    )
    linhas = "".join(
        f"<tr><td>{e(u['username'])}</td><td>{e(u['papel'])}</td>"
        f"<td>{e(u['salao_nome'] or '—')}</td>"
        f"<td>{'ativo' if u['ativo'] else 'inativo'}</td></tr>"
        for u in usuarios
    )
    corpo = f"""
    <section class="page-head">
      <span class="eyebrow">ADMIN</span>
      <h1>Usuarios</h1>
      <p>Crie um dono por salão. O admin (você) monitora todos.</p>
    </section>
    <section class="panel">
      <h2>Novo dono</h2>
      <form class="stack-form" method="post" action="/admin/usuarios/criar">
        <div class="form-row">
          <label>Usuario<input name="username" required maxlength="40"
            placeholder="dono-centro"></label>
          <label>Senha<input name="senha" type="password" required minlength="6"></label>
          <label>Salao<select name="salao_id" required>{opcoes}</select></label>
        </div>
        <button class="primary" type="submit">+ Criar dono</button>
      </form>
    </section>
    <section class="panel">
      <h2>Contas</h2>
      {_tabela(["Usuario", "Papel", "Salao", "Status"], linhas, "Nenhum usuario.")}
    </section>"""
    return pagina("Usuarios", corpo, ativa="usuarios", user=user, admin=True)


@app.post("/admin/usuarios/criar")
def admin_criar_dono(
    username: str = Form(...),
    senha: str = Form(...),
    salao_id: int = Form(...),
    user: dict[str, Any] = Depends(exigir_admin),
):
    try:
        contas.criar_dono(username, senha, salao_id)
    except ValueError as err:
        return pagina(
            "Usuarios",
            f'<section class="panel alert-panel"><h2>{e(str(err))}</h2>'
            f'<p><a class="text-link" href="/admin/usuarios">Voltar</a></p></section>',
            ativa="usuarios", user=user, admin=True,
        )
    return RedirectResponse("/admin/usuarios", status_code=303)

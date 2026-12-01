"""Painel web do dono: agenda do dia, cancelar, fechar dia/folga e avaliações.

Rodar:  uvicorn painel:app --port 8080
Abrir:  http://localhost:8080  (usuário: dono, senha: PAINEL_SENHA do .env)
"""
from __future__ import annotations

import html
import os
import secrets
from datetime import timedelta

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Form, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

load_dotenv()

import config  # noqa: E402
from barbearia import agenda, db  # noqa: E402

app = FastAPI(title=f"Painel - {config.NOME_BARBEARIA}", docs_url=None, redoc_url=None)
seguranca = HTTPBasic()
db.criar_tabelas()

MARCA = (config.NOME_BARBEARIA[:1] or "B").lower()


def autenticar(cred: HTTPBasicCredentials = Depends(seguranca)) -> None:
    senha = os.getenv("PAINEL_SENHA")
    if not senha:
        raise HTTPException(503, "Defina PAINEL_SENHA no .env para usar o painel.")
    ok = secrets.compare_digest(cred.username, "dono") and secrets.compare_digest(cred.password, senha)
    if not ok:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Usuário ou senha incorretos",
                            headers={"WWW-Authenticate": "Basic"})


@app.exception_handler(agenda.ErroAgenda)
def erro_agenda(_request, exc: agenda.ErroAgenda):
    return pagina(
        "Erro",
        f"""<section class="panel alert-panel"><h2>Não foi possível concluir</h2>
        <p>{e(str(exc))}</p><p><a class="text-link" href="/">Voltar para a agenda</a></p></section>""",
        ativa="agenda",
    )


e = html.escape  # nunca colocar texto do cliente no HTML sem escapar

# Identidade visual: layout no espírito do Gestor, paleta cinza + azul-marinho royal.
ESTILO = """
:root{
  --navy:#0b1f4a;--navy-deep:#071536;--navy-mid:#16336e;--navy-soft:#e7ecf5;
  --ink:#1a2332;--muted:#6b7280;--paper:#eef1f5;--line:#d5dbe6;--white:#fff;
  --danger:#9b2c2c;--danger-soft:#f8e8e8;--warn:#8a4b18;--warn-soft:#f7eee4;
  --radius:14px;--radius-sm:10px;
  font-family:"Avenir Next","Segoe UI",Helvetica,sans-serif;color:var(--ink);background:var(--paper)
}
*{box-sizing:border-box}body{margin:0;min-height:100vh;background:
  radial-gradient(1200px 480px at 10% -10%,#d9e0ec 0%,transparent 55%),
  radial-gradient(900px 420px at 100% 0%,#cfd7e6 0%,transparent 50%),
  var(--paper)}
a{color:inherit;text-decoration:none}button,input,select{font:inherit}
button{cursor:pointer;border:0}button:disabled{opacity:.55;cursor:wait}
button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible{
  outline:3px solid #7f92b8;outline-offset:2px}
input,select{min-width:0;width:100%;color:var(--ink);background:var(--white);
  border:1px solid var(--line);border-radius:8px;padding:11px 12px}
h1,h2,h3,p{margin:0}h1,h2,h3{font-family:Georgia,"Iowan Old Style",serif;letter-spacing:-.02em}
.shell{max-width:920px;margin:0 auto;padding:18px 16px 40px}
.topline{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:14px}
.brand{display:flex;align-items:center;gap:10px;min-width:0}
.brand-mark{display:inline-grid;place-items:center;width:34px;height:34px;border-radius:11px 11px 11px 4px;
  background:var(--navy);color:#fff;font:700 26px/1 Georgia,serif;padding-bottom:3px;flex-shrink:0}
.brand-name{font:700 22px/1.1 Georgia,"Iowan Old Style",serif;letter-spacing:-.04em;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis}
.brand-name span{color:var(--muted);font-weight:500}
.owner-chip{display:inline-flex;align-items:center;justify-content:center;width:34px;height:34px;
  border-radius:50%;background:#dde3ee;color:var(--navy);font-size:13px;font-weight:700;border:1px solid var(--line)}
.nav{display:flex;gap:6px;overflow-x:auto;padding:0 2px 8px;margin:0 -2px 18px;scrollbar-width:thin;
  -webkit-overflow-scrolling:touch;scroll-padding-inline:12px}
.nav-item{flex:0 0 auto;display:inline-flex;align-items:center;gap:8px;padding:10px 14px;border-radius:999px;
  color:var(--muted);font-size:13px;font-weight:600;background:transparent;border:1px solid transparent}
.nav-item:hover{background:#e4e8ef;color:var(--ink)}
.nav-item.active{background:#e1e6ef;color:var(--ink);border-color:#cfd6e3}
.nav-item svg{width:14px;height:14px;opacity:.8}
.nav-item .nav-short{display:none}
.page-head{margin-bottom:16px}
.page-head .eyebrow{display:block;font-size:10px;font-weight:700;letter-spacing:.16em;color:var(--muted);margin-bottom:8px}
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
.period{display:grid;grid-template-columns:44px 1fr 44px;gap:8px;align-items:center;margin:14px 0 8px}
.period a,.period .jump{display:grid;place-items:center;height:44px;border-radius:12px;background:var(--white);
  border:1px solid var(--line);color:var(--ink);font-size:18px}
.period a:hover,.period .jump:hover{background:var(--navy-soft)}
.period-label{display:flex;align-items:center;justify-content:center;gap:10px;min-height:44px;
  background:var(--white);border:1px solid var(--line);border-radius:12px;padding:8px 12px;font-weight:650;font-size:14px}
.period-label input[type=date]{width:auto;border:0;padding:0;background:transparent;font-weight:650}
.period-actions{display:flex;justify-content:center;margin-bottom:16px}
.metrics{display:grid;grid-template-columns:1.4fr 1fr 1fr;gap:12px;margin-bottom:16px}
.metric{position:relative;overflow:hidden;background:var(--white);border:1px solid var(--line);
  border-radius:var(--radius);padding:18px;min-height:132px}
.metric .label{display:flex;justify-content:space-between;align-items:center;font-size:13px;color:var(--muted);margin-bottom:18px}
.metric strong{display:block;font:650 clamp(24px,5vw,32px)/1.1 Georgia,"Iowan Old Style",serif;letter-spacing:-.03em}
.metric p{margin-top:10px;font-size:12px;color:var(--muted);line-height:1.45}
.metric.hero{background:linear-gradient(145deg,var(--navy) 0%,var(--navy-deep) 72%);color:#fff;border-color:var(--navy)}
.metric.hero .label,.metric.hero p{color:#c5d0e6}
.metric.hero strong{color:#fff}
.hero-ring{position:absolute;right:-40px;bottom:-56px;width:120px;height:120px;border-radius:50%;
  border:1px solid #4a619055;box-shadow:0 0 0 16px #4a619018,0 0 0 32px #4a619010;pointer-events:none}
.chip{width:26px;height:26px;border-radius:50%;display:grid;place-items:center;font-size:12px;font-weight:700}
.chip.in{background:var(--navy-soft);color:var(--navy)}
.chip.out{background:#dfe5f0;color:var(--navy-mid)}
.panel{background:var(--white);border:1px solid var(--line);border-radius:var(--radius);padding:18px;margin-bottom:14px}
.panel h2,.panel h3{font-size:17px;margin-bottom:14px}
.panel .muted{color:var(--muted);font-size:13px;line-height:1.5;margin-bottom:14px}
.stack-form{display:grid;gap:12px}
.form-row{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.form-row label{display:grid;gap:6px;font-size:12px;font-weight:650;color:var(--muted)}
.table-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch}
table{width:100%;border-collapse:collapse;min-width:560px}
th,td{padding:12px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top;font-size:13px}
th{color:var(--muted);font-size:12px;font-weight:650}
td small{color:var(--muted)}
.vazio{color:var(--muted);font-size:14px;padding:8px 0}
.alert-panel{background:var(--warn-soft);border-color:#ead3bb;color:var(--warn)}
.alert-panel h2{color:var(--ink)}
.alert-panel a{color:var(--navy-mid)}
.list-plain{margin:0;padding-left:18px;line-height:1.7}
@media(max-width:760px){
  .metrics{grid-template-columns:1fr}.form-row{grid-template-columns:1fr}
  .period-label{flex-wrap:wrap;text-align:center}
  .brand-name span{display:none}
  .nav-item .nav-full{display:none}.nav-item .nav-short{display:inline}
  .nav{mask-image:linear-gradient(90deg,#000 85%,transparent)}
}
"""


def _nav(ativa: str) -> str:
    itens = (
        ("agenda", "/", "Agenda", "Agenda",
         '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M2 2h5v5H2zm7 0h5v5H9zM2 9h5v5H2zm7 0h5v5H9z"/></svg>'),
        ("bloqueios", "/bloqueios", "Folgas e feriados", "Folgas",
         '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M3 2h10v2H3zm0 4h10v8H3zm2 2v4h6V8z"/></svg>'),
        ("avaliacoes", "/avaliacoes", "Avaliações", "Avaliações",
         '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M8 1.5l1.8 3.7 4.1.6-3 2.9.7 4.1L8 11.2 4.4 13l.7-4.1-3-2.9 4.1-.6z"/></svg>'),
    )
    return "".join(
        f'<a class="nav-item{" active" if chave == ativa else ""}" href="{href}" title="{rotulo}">'
        f'{icone}<span class="nav-full">{rotulo}</span><span class="nav-short">{curto}</span></a>'
        for chave, href, rotulo, curto, icone in itens
    )


def pagina(titulo: str, corpo: str, *, ativa: str = "agenda") -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html>
<html lang="pt-br"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#0b1f4a">
<title>{e(titulo)} · {e(config.NOME_BARBEARIA)}</title>
<style>{ESTILO}</style>
</head><body>
<div class="shell">
  <header class="topline">
    <div class="brand">
      <span class="brand-mark" aria-hidden="true">{e(MARCA)}</span>
      <div class="brand-name">{e(config.NOME_BARBEARIA)} <span>· painel</span></div>
    </div>
    <div class="owner-chip" title="Dono" aria-label="Conta do dono">D</div>
  </header>
  <nav class="nav" aria-label="Seções do painel">{_nav(ativa)}</nav>
  <main>{corpo}</main>
</div>
</body></html>""")


@app.get("/", dependencies=[Depends(autenticar)])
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
        f"onsubmit=\"return confirm('Cancelar este horário?')\"><input type=hidden name=id value={i['id']}>"
        f"<input type=hidden name=data value={d.isoformat()}><button class=perigo type=submit>Cancelar</button>"
        f"</form></td></tr>" for i in itens)
    anterior, proximo = d - timedelta(days=1), d + timedelta(days=1)
    ir_hoje = (
        f'<div class="period-actions"><a class="text-link" href="/?data={hoje.isoformat()}">Ir para o dia atual</a></div>'
        if d != hoje else ""
    )
    tabela = (
        "<div class=\"table-wrap\"><table><thead><tr>"
        "<th>Hora</th><th>Barbeiro</th><th>Serviço</th><th>Cliente</th><th>Valor</th><th></th>"
        f"</tr></thead><tbody>{linhas}</tbody></table></div>"
        if itens else '<p class="vazio">Nenhum horário marcado neste dia.</p>'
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
        <input type="date" name="data" value="{d.isoformat()}" onchange="this.form.submit()" aria-label="Escolher data">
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
        <div class="label"><span>Atendimentos</span><span class="chip in" aria-hidden="true">·</span></div>
        <strong>{len(itens)}</strong>
        <p>horários na agenda</p>
      </article>
      <article class="metric">
        <div class="label"><span>Ticket médio</span><span class="chip out" aria-hidden="true">·</span></div>
        <strong>R$ {media:.2f}</strong>
        <p>média por atendimento</p>
      </article>
    </section>
    <section class="panel" id="lista">
      <h2>Movimentação do dia</h2>
      {tabela}
    </section>"""
    return pagina("Agenda", corpo, ativa="agenda")


@app.post("/cancelar", dependencies=[Depends(autenticar)])
def cancelar(id: int = Form(...), data: str = Form(...)):
    with db.conexao() as con:
        row = con.execute("SELECT telefone FROM agendamentos WHERE id = ?", (id,)).fetchone()
    if row:
        agenda.cancelar(row["telefone"], id)
    return RedirectResponse(f"/?data={data}", status_code=303)


@app.get("/bloqueios", dependencies=[Depends(autenticar)])
def ver_bloqueios():
    with db.conexao() as con:
        rows = con.execute("SELECT * FROM bloqueios WHERE data >= ? ORDER BY data",
                           (agenda.agora().date().isoformat(),)).fetchall()
    linhas = "".join(
        f"<tr><td>{e(r['data'])}</td><td>{e(r['barbeiro'] or 'Barbearia toda')}</td>"
        f"<td>{e(r['motivo'] or '')}</td><td><form method=post action=/desbloquear>"
        f"<input type=hidden name=data value={e(r['data'])}>"
        f"<input type=hidden name=barbeiro value=\"{e(r['barbeiro'] or '')}\">"
        f"<button class=secondary type=submit>Remover</button></form></td></tr>" for r in rows)
    opcoes = "".join(f"<option>{e(b)}</option>" for b in config.BARBEIROS)
    tabela = (
        f'<div class="table-wrap"><table><thead><tr><th>Data</th><th>Escopo</th><th>Motivo</th><th></th></tr></thead>'
        f"<tbody>{linhas}</tbody></table></div>"
        if rows else '<p class="vazio">Nenhum bloqueio futuro.</p>'
    )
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
          <label>Escopo<select name="barbeiro"><option value="">Barbearia toda</option>{opcoes}</select></label>
          <label>Motivo<input name="motivo" placeholder="Opcional" maxlength="120"></label>
        </div>
        <button class="primary" type="submit">+ Registrar bloqueio</button>
      </form>
    </section>
    <section class="panel">
      <h2>Próximos bloqueios</h2>
      {tabela}
    </section>"""
    return pagina("Folgas e feriados", corpo, ativa="bloqueios")


@app.post("/bloquear", dependencies=[Depends(autenticar)])
def bloquear(data: str = Form(...), barbeiro: str = Form(""), motivo: str = Form("")):
    afetados = agenda.bloquear(data, barbeiro or None, motivo or None)
    if not afetados:
        return RedirectResponse("/bloqueios", status_code=303)
    lista = "".join(
        f"<li>{e(a['inicio'])} — {e(a['barbeiro'])} — {e(a['nome_cliente'] or '')} ({e(a['telefone'])})</li>"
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


@app.post("/desbloquear", dependencies=[Depends(autenticar)])
def desbloquear(data: str = Form(...), barbeiro: str = Form("")):
    agenda.desbloquear(data, barbeiro or None)
    return RedirectResponse("/bloqueios", status_code=303)


@app.get("/avaliacoes", dependencies=[Depends(autenticar)])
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
    media_geral = (
        f"{sum(b['media'] * b['total'] for b in r['por_barbeiro']) / max(1, sum(b['total'] for b in r['por_barbeiro'])):.1f}"
        if r["por_barbeiro"] else "—"
    )
    total_av = sum(b["total"] for b in r["por_barbeiro"])
    tabela_b = (
        f'<div class="table-wrap"><table><thead><tr><th>Barbeiro</th><th>Média</th><th>Avaliações</th></tr></thead>'
        f"<tbody>{barbeiros}</tbody></table></div>"
        if barbeiros else '<p class="vazio">Sem avaliações nos últimos 30 dias.</p>'
    )
    tabela_c = (
        f'<div class="table-wrap"><table><thead><tr><th>Nota</th><th>Barbeiro</th><th>Comentário</th><th>Cliente</th></tr></thead>'
        f"<tbody>{comentarios}</tbody></table></div>"
        if comentarios else '<p class="vazio">Nenhum comentário recente.</p>'
    )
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
        <div class="label"><span>Avaliações</span><span class="chip in" aria-hidden="true">·</span></div>
        <strong>{total_av}</strong>
        <p>nos últimos 30 dias</p>
      </article>
      <article class="metric">
        <div class="label"><span>Comentários</span><span class="chip out" aria-hidden="true">·</span></div>
        <strong>{len(r["comentarios"])}</strong>
        <p>com texto registrado</p>
      </article>
    </section>
    <section class="panel">
      <h2>Por barbeiro</h2>
      {tabela_b}
    </section>
    <section class="panel">
      <h2>Comentários</h2>
      {tabela_c}
    </section>"""
    return pagina("Avaliações", corpo, ativa="avaliacoes")

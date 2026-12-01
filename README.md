# 💈 Barbearia Bot

Atendente de barbearia no WhatsApp com IA (Google Gemini), feito a partir do **Bella Bot**
(branch `belinhafuncional` de github.com/davialvs908/ChatBot-bellabot). O atendimento é mais
humano, educado e completo.

![testes](https://github.com/DaviiAlvess/barbearia-bot/actions/workflows/testes.yml/badge.svg)

## Como é a conversa

```
Cliente: fala, tem horário sábado de tarde com o Rafael?
Léo:     Boa noite! Tenho sim 😊 Sábado com o Rafael tem 14:00, 14:30 e 15:30.
Léo:     Qual fica melhor pra você?
Cliente: 14h, corte e barba. Meu nome é Marcos
Léo:     Fechado, Marcos: corte + barba no sábado (21/11) às 14:00 com o Rafael, R$ 55,00. Posso confirmar?
Cliente: pode
Léo:     Prontinho, tá marcado! Obrigado pela preferência 🙏
Léo:     Fica na Rua Exemplo, 123 - Centro. Até sábado!
```

## O que mudou em relação ao Bella Bot

| Bella Bot | Barbearia Bot |
|---|---|
| Menu numerado e fluxo engessado | Conversa livre: o cliente escreve do jeito dele |
| A IA não via a agenda (podia inventar) | A IA **consulta a agenda por ferramentas** e nunca inventa horário ou preço |
| Horários sem data e sem duração | Agenda por **data, barbeiro e duração**, com almoço, folgas, feriados e dias fechados |
| Textões | Mensagens curtas em balões, com "digitando..." e visto azul |
| Esquecia tudo | Lembra da conversa e **reconhece quem volta** (nome, barbeiro preferido, estilo) |
| Chave da API escrita no código | Chave só no `.env`, que nunca vai para o GitHub |
| Servidor do WhatsApp fora do repositório | Servidor Node incluído (mesmo protocolo da Belinha) |

## Funções

**Para o cliente**
- Agendar com data em linguagem natural ("amanhã", "sábado", "semana que vem")
- Remarcar e cancelar pelo chat
- Lista de espera: se o dia está lotado e alguém cancela, ele recebe uma mensagem na hora
- Cartão fidelidade: a cada 10 atendimentos ganha um corte (configurável)
- Lembretes na véspera e 2h antes, com o endereço
- Pedido de avaliação (nota de 1 a 5) depois do atendimento
- Sugestão de estilo e de barbeiro
- Pode pedir para **não receber mais mensagens** ou **apagar os dados** (LGPD)
- Áudio e foto: o bot pede com educação para escrever

**Para o dono**
- Alerta no WhatsApp quando um cliente pede atendimento humano ou dá nota baixa
- Comandos pelo WhatsApp do `TELEFONE_DONO`:

| Comando | O que faz |
|---|---|
| `#agenda` / `#agenda amanha` / `#agenda 25/12` | Agenda do dia com o total em R$ |
| `#cancelar 12` | Cancela o agendamento #12 e avisa a lista de espera |
| `#fechar 25/12 Natal` | Fecha a barbearia no dia (e mostra quem já estava marcado) |
| `#folga 28/11 Rafael` | Folga de um barbeiro |
| `#abrir 25/12` | Desfaz o bloqueio |
| `#avaliacoes` | Média de cada barbeiro e últimos comentários |
| `#aviso 5575... texto` | Manda uma mensagem para um cliente |
| `#pausar 5575...` / `#bot 5575...` | Você assume a conversa / religa o bot |

- **Painel web** (`painel.py`): agenda, barbeiros, itens, despesas, ICS e avaliações. Protegido por senha.
- **Multi-salão**: cada salão tem dados isolados; o admin cria salões/donos em `/admin`.

## Boas maneiras do atendente

O atendente "Léo" segue regras de etiqueta (veja `barbearia/persona.py`):
- É educado ("por favor", "obrigado") e trata o cliente pelo nome, sem apelidos como "mano" ou "querido".
- Não insiste quando o cliente diz que vai pensar e não comenta aparência, peso, idade ou vida pessoal.
- Pede desculpas quando algo dá errado e, se o cliente estiver irritado, chama um humano.
- Só pede o nome, nunca CPF, endereço ou e-mail.
- Não diz que é humano. Se perguntarem, diz com honestidade que é o atendimento automático.
- Não manda lembretes nem avaliações entre 21h e 8h e respeita quem pediu para parar.

## Como rodar

### 1. Configurar
```bash
pip install -r requirements.txt
cp .env.example .env      # GEMINI_API_KEY, TELEFONE_DONO, PAINEL_SENHA, ADMIN_SENHA, SALAO_ID
```
Edite **`config.py`** com nome, endereço, barbeiros, serviços, preços e horários
(vira a semente do salão 1 e de cada salão novo).

### 2. Testar no terminal
```bash
python terminal.py
```
Comandos: `/telefone 5575...` (simula outro cliente), `/dono`, `/lembretes`, `/sair`.

### 3. WhatsApp pelo QR code (mesmo esquema da Belinha)
Precisa de Node.js 18+.
```bash
cd servidor-whatsapp && npm install && npm start   # escaneie o QR: WhatsApp > Aparelhos conectados
python bot_whatsapp.py                              # em outro terminal
```
O protocolo é o mesmo da branch `belinhafuncional` (evento `novaMensagem` e `POST /enviarMensagem`
em `localhost:3000`, sessão `8113`). Conexão por QR code não é oficial: use com moderação.

### 4. Painel (dono + admin)
```bash
uvicorn painel:app --port 8080
```
- Dono do salão 1: usuário `dono` / senha `PAINEL_SENHA`
- Admin (todos os salões): `ADMIN_USER` / `ADMIN_SENHA` → http://localhost:8080/admin
- Feed ICS: `/calendario/{salao_id}/{CALENDARIO_TOKEN}.ics`

### Multi-salão (2 barbearias)
1. Entre como admin e crie o 2º salão + um usuário `dono` ligado a ele.
2. Cada processo de bot WhatsApp atende **um** `SALAO_ID` (no `.env`).
3. Para o 2º número WhatsApp: outro `ID_SESSAO` (e, se precisar, outro serviço no Compose) com `SALAO_ID=2`.
4. O painel é o mesmo; cada dono só vê o próprio salão.

### Tudo de uma vez com Docker
```bash
docker compose up -d
docker compose logs -f whatsapp   # na primeira vez, para escanear o QR code
```

### Deploy na VPS (só barbearia-bot — não mexe no CondoOrganize)
```bash
# 1) clone/atualize SÓ este repo numa pasta própria (ex.: /opt/barbearia-bot)
git pull
cp -n .env.example .env   # preencha chaves, PAINEL_SENHA, ADMIN_SENHA, SALAO_ID=1
# 2) suba o stack deste projeto (nome Compose: barbearia-bot)
docker compose up -d --build
docker compose logs -f whatsapp   # QR do salão 1
# 3) Nginx: site NOVO com server_name da barbearia (deploy/nginx-painel.conf)
#    NÃO edite o server block / certificado / upstream do CondoOrganize.
sudo cp deploy/nginx-painel.conf /etc/nginx/sites-available/barbearia
sudo ln -sf /etc/nginx/sites-available/barbearia /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
# 4) backup diário do SQLite deste bot
#    cron: 0 3 * * * /opt/barbearia-bot/deploy/backup.sh
```
O Compose usa portas/volumes próprios e `mem_limit`. O painel escuta só em `127.0.0.1:PAINEL_PORTA`.
**Não reinicie, redeploy nem altere pastas/banco/Nginx do CondoOrganize** para publicar este bot.

### Opção: API oficial da Meta
Mais estável, mas exige um app na Meta e um servidor com HTTPS. Preencha `WHATSAPP_TOKEN`,
`WHATSAPP_PHONE_NUMBER_ID` e `WHATSAPP_VERIFY_TOKEN`, rode `uvicorn whatsapp:app --port 8000`
e cadastre `https://SEU_ENDERECO/webhook` no painel da Meta (campo **messages**).

## Desenvolvimento

```bash
pip install -r requirements-dev.txt
pytest -q        # testes sem internet (a IA é simulada)
ruff check .     # padrão de código
```
O GitHub Actions roda os testes e o lint a cada push.

## Estrutura

```
config.py                dados da barbearia (edite aqui)
terminal.py              chat no terminal
bot_whatsapp.py          bot no WhatsApp pelo QR code (SALAO_ID)
servidor-whatsapp/       servidor Node (whatsapp-web.js) que lê o QR code
whatsapp.py              opção com a API oficial da Meta
painel.py                painel do dono + /admin multi-salão
barbearia/
  atendente.py           conversa, IA, ferramentas, comandos do dono, lembretes
  persona.py             personalidade e boas maneiras do atendente
  ferramentas.py         o que a IA pode fazer (agendar, remarcar, avaliar...)
  agenda.py              horários, conflitos, bloqueios, lista de espera, avaliações
  catalogo.py            barbeiros/serviços/despesas por salão
  contas.py              salões + usuários (admin/dono)
  tenancy.py             contexto SALAO_ID
  ia.py                  cliente do Gemini com function calling
  humanizar.py           balões, tempo de digitação, respostas de emergência
  db.py                  SQLite multi-tenant com migração automática
deploy/                  Nginx e backup (isolados de outros apps na VPS)
tests/test_bot.py        testes
```

## Privacidade (LGPD)

- Guardamos só o necessário: telefone, nome, preferências de corte e histórico de agendamentos.
- O cliente pode pedir pelo chat para não receber mensagens ou para apagar os dados.
- Nunca suba o `.env` ou o arquivo `.db` para o GitHub (o `.gitignore` já bloqueia).

## Licença

MIT. Veja `LICENSE`.

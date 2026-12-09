# Isolar o bot na mesma VPS (usuário próprio + Docker rootless)

Mesma máquina que o Condo Organize, mas **apartamento separado**: usuário Linux
sem sudo, Docker rootless (sem grupo `docker` do sistema), pasta e backups
próprios, painel só por túnel SSH (não mexe no Nginx do outro projeto).

## O que fica separado

| Recurso | Barbearia Bot | Condo Organize |
|---|---|---|
| Usuário Linux | `barbearia` (sem sudo) | o usuário dele |
| Docker | rootless só do `barbearia` | Docker dele (rootful ou outro) |
| Código | `~/barbearia-bot` | pasta dele |
| Banco | volume Docker + SQLite próprios | banco dele |
| Rede | bridge interna do compose | rede dele |
| Memória | teto ~1,7 GB (`mem_limit`) | independente |
| Painel web | `127.0.0.1:8080` via túnel SSH | Nginx dele intacto |

O que **não** separa: se a VPS inteira cair, os dois param. Isolamento total = outra VPS.

## Passo a passo (Ubuntu)

### 1. Como root — criar usuário e Docker rootless

```bash
# clone temporário só para pegar o script (ou baixe o arquivo)
git clone https://github.com/DaviiAlvess/barbearia-bot.git /tmp/barbearia-bot
sudo bash /tmp/barbearia-bot/deploy/setup-rootless.sh
```

Isso cria o usuário `barbearia`, delega cgroups (para o `mem_limit` funcionar),
liga `loginctl enable-linger` (containers sobrevivem ao logout) e instala o
Docker **rootless** só na conta dele.

### 2. Como `barbearia` — instalar o bot

```bash
sudo -iu barbearia
git clone https://github.com/DaviiAlvess/barbearia-bot.git ~/barbearia-bot
bash ~/barbearia-bot/deploy/instalar-bot.sh
```

Na primeira vez o script copia `.env.example` → `.env` e pede para editar:

```bash
nano ~/barbearia-bot/.env
# GEMINI_API_KEY, TELEFONE_DONO, PAINEL_SENHA
bash ~/barbearia-bot/deploy/instalar-bot.sh
```

### 3. Conectar o WhatsApp (QR)

No `.env`, defina uma `EVOLUTION_API_KEY` longa (e a mesma chave que a
Evolution usa). Depois abra o painel → **WhatsApp** e escaneie o QR.

```bash
cd ~/barbearia-bot
docker compose logs -f evolution   # opcional, se quiser ver o boot da API
```

No celular: WhatsApp → Aparelhos conectados → escanear o QR da página `/whatsapp`.

### 4. Abrir o painel na web

**Opção A — domínio próprio do barbeiro (recomendado na VPS do Condo)**  
No Caddy, o site do bot usa um host só dele apontando para `127.0.0.1:8090`.
O CondoOrganize continua em `condoorganize.com` / `*.condoorganize.com` (`:8080`).

- https://barbergestao.universalizeautomacao.com.br — painel do bot  
- https://barbergestao.universalizeautomacao.com.br/whatsapp — QR Code  
- https://barbearia.condoorganize.com — redireciona para o domínio do barbeiro  
- https://condoorganize.com — Condo intacto  

**Opção B — túnel SSH** (sem domínio):

```bash
ssh -L 8090:127.0.0.1:8090 root@IP_DA_VPS
```

Abra http://localhost:8090 — usuário `dono`, senha `PAINEL_SENHA`.

Nunca reaproveite o virtual host genérico do Condo sem o `handle` separado.

## Comandos úteis (usuário `barbearia`)

```bash
cd ~/barbearia-bot
docker compose ps
docker compose logs -f bot
docker compose restart bot painel   # NÃO reinicie a evolution à toa: derruba todas as sessões do WhatsApp
git pull && docker compose up -d --build bot painel   # atualizar sem mexer na Evolution
# NUNCA use `docker compose down -v` (apaga as sessões do WhatsApp e exige QR de todos os salões)
~/barbearia-bot/deploy/backup.sh                      # backup manual
```

## Por que rootless ajuda se alguém invadir o bot

- O processo Docker **não é root** na máquina.
- O usuário `barbearia` não tem `sudo` e não está no grupo `docker` do sistema.
- Mesmo com escape de container, o invasor fica no namespace/arquivos do
  `barbearia` — não lê o código nem o banco do Condo Organize (desde que as
  permissões das pastas do outro projeto sejam `750`/`640` para o dono dele).

## Se algo falhar

| Sintoma | O que checar |
|---|---|
| `Cannot connect to the Docker daemon` | `systemctl --user status docker` e `echo $DOCKER_HOST` |
| `mem_limit` ignorado | `/etc/systemd/system/user@.service.d/delegate.conf` + `daemon-reload` |
| Evolution / QR não sobe | `docker compose logs evolution` e confira `EVOLUTION_API_KEY` no `.env` |
| Painel inacessível de fora | esperado — use o túnel SSH |
| Containers param ao sair do SSH | `loginctl show-user barbearia \| grep Linger` deve ser `yes` |
| `rootlesskit: permission denied` (AppArmor) | o `setup-rootless.sh` já cria o perfil; se falhou no meio, rode de novo ou veja o hint do instalador |
| Porta 8080 já usada (ex. Condo) | use `PAINEL_PORTA=8090` no `.env` |

## Limite de envio no Caddy (recomendado)

O painel já recusa envios acima de 6 MB, mas vale barrar antes no Caddy. No bloco do site
(`barbergestao.universalizeautomacao.com.br`) do seu Caddyfile:

```
barbergestao.universalizeautomacao.com.br {
    request_body {
        max_size 6MB
    }
    reverse_proxy localhost:8090
}
```

Depois: `sudo systemctl reload caddy` (ou `docker exec <caddy> caddy reload --config /etc/caddy/Caddyfile`).

## WhatsApp caindo? Como investigar

```bash
docker compose logs --since 72h evolution | grep -iE 'close|logged|conflict|440|401|405|428|515|stream errored' | tail -100
docker inspect -f '{{.Name}} OOMKilled={{.State.OOMKilled}} Restarts={{.RestartCount}}' $(docker compose ps -q)
docker stats --no-stream
```
- `OOMKilled=true` ou muitos Restarts na evolution → falta memória: suba `EVOLUTION_MEM_LIMIT` (ex.: `2g`) e `EVOLUTION_HEAP_MB` (ex.: `1536`) no `.env`.
- `conflict` / `440` → o mesmo número está aberto em outro lugar (WhatsApp Web, outro aparelho ou outro salão com o mesmo celular).
- `401` / `loggedOut` → o WhatsApp desvinculou o aparelho: só aí é preciso escanear o QR de novo.
- Na tela **WhatsApp** do painel há o histórico de quedas e o motivo.

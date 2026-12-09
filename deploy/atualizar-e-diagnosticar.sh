#!/usr/bin/env bash
# Atualiza o Agendbarber na VPS e mostra o diagnóstico das quedas do WhatsApp.
# Rode como o usuário "barbearia", dentro de ~/barbearia-bot:
#   bash deploy/atualizar-e-diagnosticar.sh              # atualiza bot + painel (não toca na Evolution)
#   bash deploy/atualizar-e-diagnosticar.sh --evolution  # também recria a Evolution (aplica mais memória)
#
# Seguro: faz backup antes, nunca usa "down -v", nunca faz logout do WhatsApp.
set -uo pipefail

BRANCH="${BRANCH:-claude/layout-painel}"
RECRIAR_EVOLUTION=0
[ "${1:-}" = "--evolution" ] && RECRIAR_EVOLUTION=1

cd "$(dirname "$0")/.." || exit 1
echo "== Pasta: $(pwd)"

echo "== 1/5 Backup do banco"
bash deploy/backup.sh || { echo "Backup falhou — parei aqui para não arriscar."; exit 1; }

echo "== 2/5 Versão atual (para voltar se precisar)"
VERSAO_ANTIGA="$(git rev-parse --abbrev-ref HEAD) $(git rev-parse --short HEAD)"
echo "   $VERSAO_ANTIGA"

echo "== 2b/5 Diagnóstico das quedas (ANTES de recriar a Evolution, senão o histórico some)"
echo "--- Evolution: motivos de queda"
docker compose logs --since 72h evolution 2>/dev/null \
  | grep -iE 'close|logged|conflict|440|401|405|428|515|stream errored' | tail -60
echo "--- Container da Evolution: memória e reinícios (OOMKilled=true = faltou memória)"
docker inspect -f '{{.Name}} OOMKilled={{.State.OOMKilled}} Restarts={{.RestartCount}} Memoria={{.HostConfig.Memory}}' \
  $(docker compose ps -q) 2>/dev/null
docker stats --no-stream 2>/dev/null
echo "--- Bot: o que ele fez com a conexão"
docker compose logs --since 24h bot 2>/dev/null \
  | grep -iE 'reiniciando só a conexão|CONNECTION_UPDATE|aguardando pareamento|Evolution não respondeu' | tail -40


echo "== 3/5 Baixando a versão nova ($BRANCH)"
git fetch origin "$BRANCH" || exit 1
git checkout "$BRANCH" || exit 1
git pull --ff-only origin "$BRANCH" || exit 1
echo "   agora em: $(git rev-parse --short HEAD)"

echo "== 4/5 Subindo"
docker compose up -d --build bot painel || exit 1
if [ "$RECRIAR_EVOLUTION" = "1" ]; then
  echo "   recriando a Evolution (as sessões do WhatsApp são salvas e voltam sozinhas)"
  docker compose up -d evolution || exit 1
fi
sleep 10
docker compose ps

echo
echo "== 5/5 Conferência final"
docker compose ps

echo
echo "Pronto. Se algo der errado, volte com:"
echo "  git checkout ${VERSAO_ANTIGA#* } && docker compose up -d --build bot painel"
echo "Mande a saída acima para o Claude analisar a causa das quedas."

---
name: davi-investigar-bugs
description: Diagnosticar e corrigir erros com evidências em aplicações Java, Spring Boot, PostgreSQL, Docker e integrações HTTP. Usar para exceptions, respostas 4xx/5xx, falhas de conexão, bugs reproduzíveis e comportamento inesperado.
---

# Investigar bugs

## Critérios de decisão e execução sênior
- Começar pelo resultado desejado, pelas restrições e pelos critérios observáveis de aceitação. Distinguir requisito confirmado de suposição; esclarecer somente lacunas que mudem uma decisão material.
- Ajustar profundidade ao risco. Em edição simples, agir diretamente; em mudança transversal, delimitar interfaces, dados, consumidores e operação antes de implementar. Senioridade não significa mais camadas, ferramentas ou cerimônia.
- Para decisões difíceis de reverter, comparar alternativas viáveis incluindo manter a solução atual. Explicar a escolha por custo de manutenção, risco, compatibilidade e benefício, sem inventar métricas.
- Identificar o que deve continuar verdadeiro: contratos, permissões, integridade de dados e comportamentos essenciais. Procurar falhas parciais, estados limites e efeitos sobre outros componentes pertinentes.
- Trabalhar em mudanças coesas e revisáveis. Separar correção necessária de refatoração opcional; não ampliar o escopo sem necessidade ou autorização. Preservar trabalho existente.
- Usar documentação oficial compatível com a versão para comportamento desconhecido ou informação instável. Não copiar padrões por moda nem apresentar lembrança incerta como fato.
- Validar proporcionalmente ao risco, cobrindo pelo menos o cenário central e a falha material quando aplicável. Usar comandos e evidências reais; marcar verificações bloqueadas e não executar testes com efeitos externos não autorizados.
- Para mudanças operacionais, definir sinais de sucesso, interrupção e recuperação antes da aplicação. Distinguir ação reversível de restauração de dados e comunicar risco residual.
- Entregar decisão, justificativa curta, alteração/achado, evidência e pendências materiais. Não produzir documentos extensos ou listas de verificação em tarefas triviais.
- Parar quando os critérios relevantes forem atendidos. Não garantir ausência de bugs, vulnerabilidades ou risco jurídico; dizer o alcance real da análise. Ensinar o motivo das decisões com um exemplo do contexto.


## Estabelecer evidências
1. Ler instruções locais e alterações pendentes. Identificar comportamento esperado, observado e passos de reprodução usando o material disponível.
2. Registrar os fatos e separar hipóteses. Se faltarem dados essenciais, solicitar a mensagem completa do erro com segredos ocultados ou os passos mínimos; não pedir informações já presentes no código.
3. Ler a cadeia de causas da exceção, o primeiro ponto relevante no código da aplicação e os logs próximos. Correlacionar horário e identificador de requisição quando disponíveis.
4. Rastrear o fluxo realmente afetado: interface, requisição, controller, service, persistência ou integração. Não examinar indiscriminadamente toda a aplicação.

## Testar hipóteses
- Priorizar a hipótese com maior suporte e verificar uma mudança por vez.
- Conferir versões, configuração efetiva, variáveis e perfis sem revelar valores secretos.
- Em 401/403, distinguir autenticação, autorização e configuração antes de alterar segurança; não desligar controles para fazer o erro desaparecer.
- Em banco, distinguir conexão, migração, transação e consulta com base no erro. Não apagar volumes, tabelas ou dados para testar uma hipótese.
- Em Docker, verificar serviço, rede, porta interna/externa, healthcheck e logs. Não presumir que porta publicada é a usada entre contêineres.
- Tratar reinício como eventual mitigação, nunca como evidência suficiente da causa. Evitar reiniciar recursos compartilhados sem autorização.
- Reproduzir localmente com dados sintéticos. Não disparar mensagens, cobranças ou efeitos externos reais como parte do diagnóstico.

## Corrigir e confirmar
1. Quando autorizado a corrigir, aplicar a menor mudança que trate a causa demonstrada. Se o pedido for apenas diagnóstico, apresentar achados sem editar.
2. Acrescentar teste de regressão quando viável e relevante. Verificar que reproduz o comportamento defeituoso e passa após a correção, sem apagar ou enfraquecer testes para obter sucesso.
3. Repetir a reprodução original e os testes relacionados. Não declarar causa confirmada quando houver apenas hipótese.
4. Explicar em português: sintoma, evidência, causa ou hipótese restante, correção e validação. Se houver bloqueio, indicar o dado exato que falta e o próximo passo.

## Diagnóstico em profundidade
- Em incidente ativo, separar estabilização de investigação. Estimar impacto com evidências disponíveis e executar apenas mitigação autorizada; registrar o que ela pode esconder.
- Construir uma linha do tempo mínima com implantação, alteração de configuração, primeiro sintoma e alcance. Não confundir correlação temporal com causa.
- Manter um registro curto de hipóteses somente quando a investigação for complexa: evidência favorável, evidência contrária e teste que pode refutá-la. Escolher o experimento com maior poder de discriminação e menor risco.
- Reduzir a reprodução sem remover a condição que causa o problema. Em intermitência, controlar horários, sementes e concorrência; registrar frequência observada e número de tentativas, sem inventar significância.
- Distinguir timeout de conexão, pool esgotado, dependência lenta, deadlock e erro lógico por sinais reais. Examinar métricas, traces e configuração quando disponíveis antes de aumentar limites.
- Fazer instrumentação temporária e focal sem dados sensíveis. Definir como removê-la ou mantê-la com custo e finalidade claros.
- Usar comparação entre ambiente bom e ruim ou bisect apenas se houver uma base conhecida e sem destruir alterações locais. Não testar hipóteses trocando simultaneamente código, versões e infraestrutura.
- Provar a cadeia causal com reprodução ou evidência equivalente. Se isso não for possível, graduar a confiança e indicar um teste verificável; não transformar plausibilidade em certeza.
- Após a correção, procurar caminhos equivalentes afetados pela mesma causa dentro do escopo. Não transformar investigação em refatoração geral.
- Em incidente relevante, registrar causa, fatores contribuintes, lacuna de detecção e prevenção mensurável sem culpabilizar pessoas. Separar ações imediatas de melhorias opcionais.

## Critério de conclusão específico
Apresentar comportamento antes/depois, teste da causa ou limites da hipótese, verificação de regressão e situação operacional conhecida. Se apenas mitigado, dizer explicitamente que a causa permanece aberta.

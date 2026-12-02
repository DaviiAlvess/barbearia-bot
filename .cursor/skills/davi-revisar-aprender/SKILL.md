---
name: davi-revisar-aprender
description: Revisar alterações e explicar decisões de código em português para quem está aprendendo desenvolvimento back-end. Usar para revisão de diff, preparação de pull request, avaliação de código Java/Spring e explicação das correções. Por padrão apenas revisar, sem modificar arquivos.
---

# Revisar e aprender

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


## Delimitar a revisão
1. Ler instruções locais e identificar o escopo solicitado, o diff e seu contexto. Se a base de comparação for ambígua, inspecionar o estado disponível e esclarecer antes de comparar a versão errada.
2. Ler os fluxos chamados, contratos e testes relevantes. Conferir as versões efetivamente utilizadas; não recomendar APIs incompatíveis.
3. Priorizar bugs demonstráveis e regressões introduzidas pela alteração. Distinguir problemas anteriores, observações de manutenção e preferências de estilo.

## Avaliar
- Conferir lógica, estados vazios, valores nulos, limites, concorrência e tratamento de erros onde houver risco concreto.
- Verificar autorização por recurso, exposição de dados, SQL não parametrizado e credenciais, sem reproduzir segredos na resposta.
- Em Spring/JPA, examinar limites de transação, lazy loading, consultas N+1 e paginação conforme o caminho de execução.
- Em APIs, conferir compatibilidade do contrato, status e validação. Em integrações, verificar repetição de efeitos e respostas de falha.
- Conferir se os testes exercitam o comportamento de negócio, inclusive falhas relevantes. Não exigir testes triviais nem uma reescrita arquitetural.
- Executar verificações locais pertinentes se disponíveis e sem efeitos externos; diferenciar inspeção estática de validação executada.

## Entregar uma revisão útil
- Apresentar primeiro os achados, em ordem de impacto. Para cada um, indicar arquivo e linha quando disponíveis, cenário de falha, consequência e sugestão objetiva.
- Não inventar problemas para preencher uma quantidade. Se não encontrar bugs relevantes, dizer isso e explicar brevemente as limitações da revisão.
- Marcar dúvidas como dúvidas e explicar como confirmá-las. Evitar uma nota numérica sem critérios.
- Não editar arquivos quando o usuário apenas pedir revisão. Quando pedir também correção, preservar alterações existentes, aplicar os ajustes autorizados e verificar.
- Encerrar com um aprendizado curto ligado ao código analisado: explicar o motivo e um exemplo concreto. Usar português claro, mantendo identificadores do código.

## Revisão em profundidade
- Revisar primeiro invariantes e comportamento observável, depois manutenção. Percorrer quem chama e quem consome a alteração para avaliar impacto além do diff.
- Simular execução com entradas concretas: estado inicial, ações e resultado inesperado. Para concorrência, explicitar a ordem das operações que produz a falha.
- Priorizar bloqueadores de entrega, bugs relevantes e melhorias opcionais separadamente. Justificar severidade por impacto e condições reais, não pela impressão que o nome da categoria causa.
- Conferir evoluções de contrato, esquema e configuração, consumidores antigos, migração e rollback. Distinguir problema novo de dívida técnica preexistente.
- Revisar os próprios testes: observar se exercitam a condição de falha, se mocks escondem comportamento real e se as asserções verificam a regra. Não exigir cobertura percentual arbitrária.
- Para cada achado relevante, registrar local, condição, impacto, evidência e direção mínima de correção. Se faltar contexto, formular pergunta verificável em vez de acusação.
- Evitar duplicar um mesmo problema em vários comentários; agrupar a causa comum e apontar locais exemplares. Não usar achados cosméticos para dar aparência de revisão profunda.
- Explicar um princípio transferível a partir do achado concreto e, quando útil, oferecer um exemplo pequeno. Não deixar a aula esconder o bloqueador principal.

## Critério de conclusão específico
Apresentar achados priorizados e cobertura da revisão, incluindo partes não verificadas. A ausência de achados significa somente que nada relevante foi identificado no escopo, nunca que a mudança está garantidamente correta.

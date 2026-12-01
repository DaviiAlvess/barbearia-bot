---
name: davi-java-spring
description: Implementar funcionalidades em Java e Spring Boot respeitando a arquitetura existente. Usar ao criar ou alterar APIs REST, controllers, services, persistência JPA, PostgreSQL e integrações em projetos Java. Não usar para simples revisão ou diagnóstico sem pedido de implementação.
---

# Desenvolvimento Java e Spring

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


## Conhecer o projeto
1. Ler as instruções locais, o estado das alterações e os arquivos relevantes à tarefa. Preservar trabalho existente.
2. Identificar as versões reais de Java e Spring, Maven ou Gradle, módulos, perfis e testes pelo projeto. Não assumir versões nem atualizar dependências por iniciativa própria.
3. Localizar uma funcionalidade semelhante e seguir suas convenções de pacotes, DTOs, injeção, validação e tratamento de erros. Não impor uma arquitetura nova.
4. Resumir o comportamento esperado. Perguntar apenas se uma decisão de negócio ausente impedir implementação correta; resolver escolhas rotineiras seguindo o código.

## Implementar
- Fazer a menor alteração coerente com o pedido, mantendo contratos existentes salvo mudança solicitada.
- Separar responsabilidades conforme os padrões locais. Evitar lógica de negócio nos controllers e exposição acidental de campos internos nas respostas.
- Validar entradas e verificar autorização por recurso e usuário quando aplicável. Não tratar apenas autenticação como autorização.
- Usar transações em unidades de negócio que precisam de atomicidade; observar carregamento lazy, consultas N+1 e paginação sem otimizar por suposição.
- Utilizar o mecanismo de migrações já adotado. Não sugerir recriar o banco ou usar ddl-auto=create/update como migração de produção.
- Em integrações externas, verificar timeout, tratamento de falhas e idempotência quando houver repetição ou efeito financeiro. Não inventar contratos de APIs.
- Em Docker, considerar os nomes de serviços e perfis existentes; não presumir que localhost aponta para outro contêiner.
- Não imprimir segredos, incluir credenciais no código ou fazer chamadas reais a pagamentos e mensagens como teste. Usar ambiente de teste ou mocks.
- Não publicar nem alterar produção sem autorização específica.

## Verificar e ensinar
- Usar o wrapper Maven/Gradle e o sistema operacional disponíveis. Executar testes pertinentes ao comportamento alterado e a compilação necessária; verificar primeiro se o perfil aponta para recursos locais de teste.
- Cobrir regras de negócio, entradas inválidas e autorização relevante; não adicionar testes que apenas reproduzem a implementação.
- Se não puder executar, dizer exatamente o que ficou sem validação. Nunca afirmar sucesso de teste não executado.
- Responder em português: o que mudou, arquivos principais, como verificou e um aprendizado curto conectado à alteração. Explicar termos novos com exemplos do próprio código, sem infantilizar.

## Engenharia de back-end em profundidade
- Modelar invariantes de domínio antes de escolher classes. Localizar a unidade de consistência; decidir onde a regra deve ser garantida e quando uma restrição de banco é necessária além da validação Java.
- Em operações concorrentes, considerar duas requisições válidas simultâneas, isolamento e atualização perdida. Escolher restrição única, escrita atômica, lock otimista ou pessimista conforme a disputa real; não presumir que @Transactional serializa tudo.
- Verificar fronteiras e propagação transacional, inclusive chamadas internas quando o mecanismo baseado em proxy for relevante. Não manter transações abertas durante chamadas externas demoradas sem justificativa.
- Em cobrança, notificação e eventos, distinguir entrega repetida de efeito repetido. Definir idempotência persistida, chave, escopo, prazo e tratamento de payload divergente conforme o contrato; não afirmar exactly-once com retry isolado.
- Se precisar coordenar persistência com mensageria, avaliar outbox ou alternativa compatível com a infraestrutura, incluindo recuperação e deduplicação. Não adicionar mensageria apenas por aparência arquitetural.
- Para mudanças de esquema, avaliar dados existentes, backfill, locks, implantação gradual e compatibilidade de leitura/escrita; preferir expandir/migrar/contrair quando o risco justificar.
- Otimizar consultas por evidências: volume, plano e número de consultas pertinentes. Considerar ordenação estável na paginação, índices, limites e impacto da serialização. Não executar consultas pesadas em produção sem escopo autorizado.
- Em segurança multi-tenant, aplicar o contexto autorizado às consultas e escritas, não apenas ocultar itens na interface. Evitar vincular diretamente campos controlados pelo cliente a entidades privilegiadas.
- Escolher testes pela propriedade: unitários para regra isolada; integração real com PostgreSQL quando semântica SQL/transacional importar; contrato quando consumidor externo importar. Não adicionar Testcontainers se não puder justificá-lo e operá-lo no projeto.
- Antes de concluir integração resiliente, verificar timeout total, cancelamento, retries limitados com backoff/jitter quando cabíveis e operações não idempotentes. Diferenciar falha definitiva de estado desconhecido.

## Critério de conclusão específico
Demonstrar que a regra solicitada funciona, entradas/atores indevidos não atravessam o limite afetado e consumidores existentes continuam compatíveis ou têm migração explícita. Informar se concorrência e comportamento do banco foram verificados ou apenas analisados.

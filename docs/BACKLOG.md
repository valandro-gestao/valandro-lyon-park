# Backlog

Itens independentes identificados durante o trabalho, **fora do escopo** das demandas em que apareceram. Não são compromisso de prioridade — o planejamento de produto está no [ROADMAP](ROADMAP.md).

---

## B-001 — PDF aprovado de unidade nova omite o "Histórico Anual"

**Identificado em:** implementação do modelo "Aluguel fixo por faixa de faturamento" (dez/2026). **Não corrigido** nesta demanda, por decisão expressa.

**Sintoma:** para uma unidade criada pela Administração (sem histórico migrado), o PDF gerado na aprovação não traz a seção "Histórico Anual", pois `historico_anual` é um cache preenchido apenas por migrations (nunca na aprovação) e `app.reporter._historico_anual` só ajusta em memória a competência do relatório corrente.

**Relação:** mesma causa-raiz já registrada no ROADMAP, em "Débitos técnicos/arquiteturais conhecidos" → `historico_anual` como cache desincronizado de `lancamentos`. Este item registra apenas o efeito observável em unidades novas; a correção (manter o cache sincronizado ou lê-lo direto de `lancamentos`) segue as opções ali descritas.

**Impacto:** estético/informativo — nenhum valor de cálculo é afetado. O "Comparativo — Últimos N meses" (lido de `lancamentos`) funciona normalmente.

"""
Objeto de dados padronizado que o template HTML consome.
Não conhece regras de cálculo nem estrutura de planilhas.
"""
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class UnidadeInfo:
    nome: str
    contratante: str
    competencia: str        # "2026-06"
    competencia_label: str  # "Junho / 2026"
    data_emissao: str       # "25/06/2026"
    tipo_relatorio: str     # padrao | com_receitas_extras | com_eventos


@dataclass
class Cards:
    faturamento: float
    resultado: float
    # None para unidades sem conceito de repasse (ex.: PATIO_MANUTENCAO) —
    # o template já trata None como "—" (ver app.renderer._fmt_br).
    repasse: Optional[float]
    # Rótulo do terceiro card. Padrão = o de sempre; RESULTADO_SPLIT usa
    # "Saldo a Pagar" (o valor do card sempre foi o saldo a pagar).
    repasse_label: str = "Valor do Repasse"


@dataclass
class ComparativoMes:
    competencia: str        # "2026-06"
    competencia_label: str  # "Jun/26"
    faturamento: float
    variacao_faturamento: Optional[float]   # None na primeira linha
    resultado: float
    variacao_resultado: Optional[float]
    # None para unidades sem conceito de repasse (ex.: PATIO_MANUTENCAO).
    repasse: Optional[float]
    # Só RESULTADO_SPLIT preenche: saldo a pagar do mês, em coluna própria ao
    # lado do repasse ao contratante (ver ReportData.comparativo_com_saldo).
    saldo_a_pagar: Optional[float] = None


@dataclass
class LinhaPrestacao:
    descricao: str
    valor: float | None     # None → linha sem valor monetário (ex: tipo "aliquota")
    tipo: str = "normal"    # normal | deducao | subtotal | destaque | total | aliquota | info
    # Referência visual opcional ("A"/"B"/"C"...) ligando esta linha-resumo
    # ao seu total detalhado em outro bloco (ex.: Nilo Square). None para
    # toda linha de toda outra unidade/calculadora — inerte por padrão.
    ref: str | None = None
    # Texto exibido no lugar do valor quando `valor` é None (ex.: "—" numa
    # faixa não aplicável). None para toda outra linha — inerte por padrão.
    valor_texto: str | None = None


@dataclass
class Prestacao:
    linhas: list[LinhaPrestacao]


@dataclass
class LinhaHistoricoAnual:
    ano: int
    ano_label: str
    # ano_label: rótulo pronto para exibição — "2025" quando o ano tem as 12
    # competências, "2024 (10 meses)" / "2026 (1 mês)" quando é parcial (ver
    # app/reporter.py _formatar_ano_label). O template exibe ano_label, nunca
    # ano puro — mesmo padrão de competencia/competencia_label já usado em
    # UnidadeInfo e ComparativoMes.
    valores: dict
    # valores: {"Faturamento": 100.0, "Resultado": None, ...} — chaveado
    # pelo mesmo rótulo que aparece em Historico.colunas, na mesma ordem.


@dataclass
class Historico:
    """Histórico anual — anos em linha, indicadores em coluna (layout
    definido para não crescer horizontalmente conforme novos anos surgem).
    Visão gerencial sintética: `colunas` é sempre o mesmo trio — Faturamento,
    Resultado e Repasse —, os mesmos conceitos dos cards principais. Nunca
    inclui indicador específico de calculadora (Receita Líquida, Ponto de
    Equilíbrio, impostos etc. ficam só na Prestação de Contas da
    competência). Quando a unidade não tiver o dado para um ano, o valor
    fica `None` — o template exibe '—' em vez de inventar ou substituir por
    outro campo."""
    colunas: list[str]
    linhas: list[LinhaHistoricoAnual]


@dataclass
class BlocoReceita:
    """Bloco de receita extra (Outros Serviços, Carregadores etc.)"""
    titulo: str
    linhas: list[LinhaPrestacao]
    repasse_label: Optional[str] = None   # ex: "Repasse 50% (REAL)"
    # Referência visual opcional ("A"/"B"/"C"...) exibida discretamente no
    # título deste bloco, contraparte da mesma referência na linha-resumo
    # da Prestação de Contas principal (ver LinhaPrestacao.ref) — None
    # para todo bloco de toda outra unidade/relatório, inerte por padrão.
    ref: Optional[str] = None


@dataclass
class EventoCompetencia:
    data: str
    evento: str
    horario: str
    qtd_extras: int
    valor_unitario: float
    valor_total: float


@dataclass
class ResumoEvento:
    mes: str
    qtd_extras: int
    valor_total: float


@dataclass
class BlocoEventos:
    eventos_competencia: list[EventoCompetencia]
    resumo: list[ResumoEvento]


@dataclass
class ReportData:
    """Objeto único entregue ao template. O template não conhece nada além deste objeto."""
    unidade: UnidadeInfo
    cards: Cards
    comparativo_12m: list[ComparativoMes]
    prestacao: Prestacao
    historico: Historico
    # Blocos opcionais — template renderiza apenas os que existirem
    blocos_receitas: list[BlocoReceita] = field(default_factory=list)
    bloco_eventos: Optional[BlocoEventos] = None
    # Meta — usado para avisos no template
    comparativo_meses_disponiveis: int = 0   # total de meses encontrados no DB
    # Comparativo mensal: rótulo da coluna de repasse e coluna extra "Saldo a
    # Pagar". Padrão = o layout de sempre (só RESULTADO_SPLIT altera).
    comparativo_repasse_label: str = "Repasse"
    comparativo_com_saldo: bool = False
    # False para modelos sem o conceito de "Resultado da Operação" (hoje só
    # ALUGUEL_FIXO_FAIXA_FATURAMENTO): oculta o card e as colunas Resultado
    # do comparativo. Padrão True = o layout de sempre, inalterado.
    exibir_resultado: bool = True

"""
Tela de Fechamento Mensal — Lyon Park

Fluxo operacional (página única, sem abas):
  Cabeçalho com competência
  Lista de unidades (agrupada por status)
    → Abrir unidade
    → Parâmetros (esq.) | Resultado (dir.)
    → Calcular → Aprovar → retorno automático
"""
from __future__ import annotations

import base64, io, json, os, tempfile, unicodedata, zipfile
from pathlib import Path

import streamlit as st
from streamlit.components.v1 import html as st_html

from app import run_manager as rm
from app import split_repasse
from app.calculators.patio import ResultadoPatio
from app.engine import calcular, get_unit, get_unit_com_params, get_unidades_ativas
from app.paths import RUNS_DIR
from app.models import (
    ResultadoUnidade, get_db, init_db, salvar_lancamento, get_saldo_acumulado,
    salvar_parametros, corrigir_saldo_anual, limpar_rascunho_unidade,
    get_aucon_codigo_filial,
)
from app.parsers import eventos as eventos_parser
from app.parsers import faturamento as fat_parser
from app.reporter import build_report_data
from app.renderer import render_html
from app.rubricas import normalizar_rubricas, rotulo_exibicao as _custo_label, RubricaItem
from app.calculadora_schema import rubricas_mensais_do_tipo, rubricas_mensais_ativas
from app.integrations import aucon_client

# ─── CSS global ──────────────────────────────────────────────────────────────
# Tokens alinhados ao padrão aprovado no Login (docs/03_DESIGN_LANGUAGE.md).
# Nenhuma fonte é carregada por CDN — mesma stack de sistema do Login.

_CSS = """
<style>
:root {
  --vd-navy:      #1B3A6B;
  --vd-navy-mid:  #2E6DA4;
  --vd-ink:       #1F2937;
  --vd-muted:     #6B7280;
  --vd-faint:     #9CA3AF;
  --vd-border:    #E2E5EA;
  --vd-green:     #059669;
  --vd-amber:     #B45309;
  --vd-red:       #DC2626;
  --vd-font-display: -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  --vd-font-body:    -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}

/* Largura pensada para notebook ~14" — evita dispersão em monitores largos */
.block-container {
  padding-top: 0.7rem !important;
  padding-bottom: 1rem !important;
  max-width: 1180px;
}

/* Divisores mais discretos — aproxima competência, resumo, filtros e ações */
.block-container hr { margin: 0.4rem 0 !important; }

/* Expanders mais compactos — mais unidades visíveis por viewport */
[data-testid="stExpander"] { margin-bottom: 4px !important; }
[data-testid="stExpander"] summary { padding-top: 6px !important; padding-bottom: 6px !important; }

/* Tabelas mais compactas */
[data-testid="stDataFrame"] { font-size: 0.82rem; }

/* Métricas menores (padrão geral — tela de detalhe usa este tamanho) */
[data-testid="stMetric"] { padding: 0.3rem 0.5rem !important; }
[data-testid="stMetricLabel"] { font-size: 0.75rem !important; }
[data-testid="stMetricValue"] { font-size: 1.05rem !important; }

/* Oculta toolbar do Streamlit */
header[data-testid="stHeader"] { display: none !important; }

/* Botões: altura/alinhamento padronizados — prioridade só por cor e peso */
div[data-testid="stButton"] button {
  display: flex !important;
  align-items: center;
  justify-content: center;
  line-height: 1.3;
  min-height: 38px;
}
div[data-testid="stButton"] button[kind="primary"] {
  background: var(--vd-navy) !important;
  border-color: var(--vd-navy) !important;
  color: #fff !important;
  font-weight: 600;
}
div[data-testid="stButton"] button[kind="primary"]:hover {
  background: var(--vd-navy-mid) !important;
  border-color: var(--vd-navy-mid) !important;
}
div[data-testid="stButton"] button[kind="secondary"] {
  color: var(--vd-muted) !important;
  border-color: var(--vd-border) !important;
  font-weight: 500;
}

/* ── Marca Valandro: discreta, mesma identidade do Login ───────────────────── */
.vd-brand-mark { height: 24px; display: block; margin-bottom: 12px; opacity: 0.85; }

/* ── Cabeçalho: competência em primeiro plano ─────────────────────────────── */
.vd-comp-label {
  font-family: var(--vd-font-body);
  font-size: 0.7rem;
  color: var(--vd-faint);
  margin: 0 0 1px;
}
.vd-comp-value {
  font-family: var(--vd-font-display);
  font-size: 1.7rem;
  font-weight: 600;
  color: var(--vd-ink);
  line-height: 1.15;
  letter-spacing: -.2px;
  white-space: nowrap;
}
.st-key-vd-comp-filter p { font-size: 0.72rem !important; color: var(--vd-faint) !important; margin-bottom: 3px !important; }
.st-key-vd-comp-filter [data-baseweb="select"] > div {
  min-height: 40px !important;
  font-size: 0.85rem !important;
}
.st-key-vd-comp-filter [data-baseweb="select"] { min-width: 100px; }

/* ── Resumo operacional: número + rótulo lidos como uma única informação ──── */
.vd-summary {
  display: flex;
  align-items: baseline;
  gap: 14px;
  flex-wrap: wrap;
  font-size: 0.85rem;
  margin: 2px 0;
}
.vd-summary-item { display: inline-flex; align-items: baseline; gap: 4px; white-space: nowrap; }
.vd-summary-item strong { font-size: 1.1rem; font-weight: 700; }
.vd-summary-item span.vd-lbl { color: var(--vd-muted); }
.vd-summary .vd-sep { color: var(--vd-border); }
.vd-summary-pend strong { color: var(--vd-ink); }
.vd-summary-pend span.vd-lbl { color: var(--vd-ink); opacity: .72; }
.vd-summary-and strong  { color: var(--vd-navy-mid); font-size: 1.02rem; }
.vd-summary-and span.vd-lbl { color: var(--vd-navy-mid); opacity: .75; }
.vd-summary-apr strong  { color: var(--vd-green); font-size: 1.02rem; }
.vd-summary-apr span.vd-lbl { color: var(--vd-green); opacity: .75; }
.vd-summary-tot strong  { color: var(--vd-muted); font-size: 1.02rem; font-weight: 500; }
.vd-summary-secondary { font-size: 0.76rem; margin-top: 1px; }
.vd-summary-secondary strong { font-size: 0.88rem; }
.vd-summary-reab strong { color: var(--vd-amber); }
.vd-summary-reab span.vd-lbl { color: var(--vd-amber); opacity: .75; }
.vd-summary-erro strong { color: var(--vd-red); }
.vd-summary-erro span.vd-lbl { color: var(--vd-red); opacity: .75; }
.vd-summary-item.vd-zero strong,
.vd-summary-item.vd-zero span.vd-lbl { color: var(--vd-faint) !important; opacity: 1 !important; }

/* ── Status: círculo + texto, sem emoji (seção 2.1 do Design Language) ────── */
.vd-status { display: inline-flex; align-items: center; gap: 6px; font-size: 0.85rem; font-family: var(--vd-font-body); }
.vd-status-dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; flex-shrink: 0; }
.vd-status--pendente .vd-status-dot  { background: var(--vd-ink); }
.vd-status--pendente                 { color: var(--vd-ink); }
.vd-status--andamento .vd-status-dot { background: var(--vd-navy-mid); }
.vd-status--andamento                { color: var(--vd-navy-mid); }
.vd-status--aprovado .vd-status-dot  { background: var(--vd-green); }
.vd-status--aprovado                 { color: var(--vd-green); font-weight: 600; }
.vd-status--reaberto .vd-status-dot  { background: var(--vd-amber); }
.vd-status--reaberto                 { color: var(--vd-amber); }
.vd-status--erro .vd-status-dot      { background: var(--vd-red); }
.vd-status--erro                     { color: var(--vd-red); font-weight: 600; }

/* ── Alerta de unidade (sem faturamento / sem eventos) ─────────────────────── */
.vd-alert-tag { color: var(--vd-amber); font-size: 0.74rem; font-weight: 500; }

/* ── Importação: sucesso e alertas como leituras distintas ─────────────────── */
.vd-upload-ok   { font-size: 0.85rem; color: var(--vd-ink); }
.vd-upload-warn-group {
  margin-top: 6px;
  padding-left: 10px;
  border-left: 2px solid var(--vd-amber);
}
.vd-upload-warn { font-size: 0.78rem; color: var(--vd-amber); line-height: 1.6; }

/* ── Lista de unidades: linhas compactas, ações próximas do status ────────── */
[class*="st-key-vd-unit-list"] [data-testid="stHorizontalBlock"] {
  align-items: center;
  padding: 4px 0;
  border-bottom: 1px solid var(--vd-border);
}

/* Rótulo de subseção (tela de detalhe) — sem kicker uppercase (seção 5 do
   Design Language descarta esse padrão). Margem reduzida: Dados importados,
   Parâmetros, Calcular e Resultado devem ler como um raciocínio contínuo. */
.section-title {
    font-size: 0.78rem;
    font-weight: 600;
    color: var(--vd-muted);
    margin: 0.3rem 0 0.15rem;
}
/* A leitura sequencial do cálculo fica com o ritmo vertical mais compacto —
   aplicado apenas ao contêiner explicitamente marcado, não à página toda. */
.st-key-vd-fluxo-calculo [data-testid="stElementContainer"] { margin-bottom: 2px !important; }

/* ── Cabeçalho da unidade: mesma identidade do Login/Dashboard ────────────── */
.st-key-vd-back-link button {
  background: none !important;
  border: none !important;
  box-shadow: none !important;
  color: var(--vd-faint) !important;
  font-weight: 500 !important;
  font-size: 0.8rem !important;
  padding: 0 !important;
  min-height: auto !important;
  justify-content: flex-start !important;
}
.st-key-vd-back-link button:hover { color: var(--vd-navy-mid) !important; }
.vd-unit-name {
  font-family: var(--vd-font-display);
  font-size: 1.55rem;
  font-weight: 600;
  color: var(--vd-ink);
  letter-spacing: -.2px;
  line-height: 1.2;
  margin: 2px 0 2px;
}
.vd-unit-meta { font-size: 0.85rem; color: var(--vd-muted); display: flex; align-items: center; gap: 8px; }
.vd-unit-meta .vd-sep { color: var(--vd-border); }

/* Nota inline (reajuste etc.) — mesmo padrão do bloco de avisos de importação */
.vd-inline-note {
  margin-top: 6px;
  padding-left: 10px;
  border-left: 2px solid var(--vd-amber);
  font-size: 0.8rem;
  color: var(--vd-amber);
}

/* ── Comparação de parâmetro alterado: valor anterior riscado → valor atual ─ */
.vd-param-diff { font-size: 0.76rem; margin: -4px 0 8px; }
.vd-param-old { color: var(--vd-faint); text-decoration: line-through; }
.vd-param-arrow { color: var(--vd-faint); margin: 0 4px; }
.vd-param-new { color: var(--vd-amber); font-weight: 600; }

/* ── Ação que desfaz aprovação: tratamento distinto de ação segura ────────── */
[class*="st-key-vd-danger-action"] button {
  color: var(--vd-amber) !important;
  border-color: var(--vd-amber) !important;
}

/* ── Barra de decisão final: uma ferramenta, não três caixas soltas ───────── */
[class*="st-key-vd-decisao-final"] {
  background: #FAFBFC;
  border: 1px solid var(--vd-border);
  border-radius: 4px;
  padding: 8px 10px;
}
[class*="st-key-vd-decisao-final"] div[data-testid="stButton"] button,
[class*="st-key-vd-decisao-final"] div[data-testid="stDownloadButton"] button {
  border: none !important;
  background: transparent !important;
  box-shadow: none !important;
}
[class*="st-key-vd-decisao-final"] div[data-testid="stButton"] button[kind="primary"] {
  background: var(--vd-navy) !important;
  color: #fff !important;
  border-radius: 4px !important;
}
[class*="st-key-vd-decisao-final"] [class*="st-key-vd-danger-action"] button {
  background: transparent !important;
}
[class*="st-key-vd-decisao-final"] [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
  border-right: 1px solid var(--vd-border);
}
[class*="st-key-vd-decisao-final"] [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child {
  border-right: none;
}

/* ── Histórico: um único bloco, dois subconjuntos claramente identificados ── */
.vd-hist-sub {
  font-size: 0.72rem;
  font-weight: 600;
  color: var(--vd-navy-mid);
  margin: 4px 0 6px;
  padding-bottom: 3px;
  border-bottom: 1px solid var(--vd-border);
}

/* Histórico tabela (tela de detalhe) */
.hist-table th { font-size: 0.75rem; }
.hist-table td { font-size: 0.8rem; }
</style>
"""

# ── UX de campos numéricos: primeiro clique seleciona todo o conteúdo ────────
# Streamlit não expõe essa opção nativamente. O componente roda num iframe
# same-origin, então o listener é anexado em window.parent.document — evento
# delegado (focusin) para cobrir também campos renderizados depois deste
# primeiro carregamento, sem precisar reinjetar a cada rerun. Não altera
# nenhuma regra de cálculo; é puramente uma melhoria de digitação.
_NUMBER_SELECT_JS = """
<script>
(function() {
  var doc = window.parent.document;
  if (doc.__vdNumberSelectAttached) return;
  doc.__vdNumberSelectAttached = true;
  doc.addEventListener('focusin', function(e) {
    var el = e.target;
    if (el && el.tagName === 'INPUT' && el.closest('[data-testid="stNumberInput"]')) {
      el.select();
    }
  });
})();
</script>
"""


def _load_valandro_logo_uri() -> str:
    """Mesma marca usada no Login — identidade consistente entre telas."""
    path = Path(__file__).resolve().parent.parent.parent / "assets" / "valandro_logo.png"
    with open(path, "rb") as f:
        return "data:image/png;base64," + base64.b64encode(f.read()).decode()


_VALANDRO_LOGO_URI = _load_valandro_logo_uri()


# ─── helpers ─────────────────────────────────────────────────────────────────

_MESES = ["Janeiro","Fevereiro","Março","Abril","Maio","Junho",
           "Julho","Agosto","Setembro","Outubro","Novembro","Dezembro"]

def _mes_label(mes_ref: str) -> str:
    ano, mes = mes_ref.split("-")
    return f"{_MESES[int(mes)-1]} / {ano}"


def _mes_label_grande(mes_ref: str) -> str:
    """Formato de destaque para o cabeçalho da tela principal: 'Julho 2026'."""
    ano, mes = mes_ref.split("-")
    return f"{_MESES[int(mes)-1]} {ano}"


def _fmt(v: float | None, signed: bool = False) -> str:
    if v is None:
        return "—"
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if v < 0:
        return f"(R$ {s})"
    return f"R$ {s}"


def _ts(ts: str | None) -> str:
    if not ts:
        return "—"
    return ts[:16].replace("T", " ")


def _display_name(uid: str) -> str:
    if uid == "patio_real":
        return "Pátio — REAL (53,52%)"
    if uid == "patio_maiojama":
        return "Pátio — MAIOJAMA (46,48%)"
    try:
        return get_unit(uid)["nome"]
    except Exception:
        return uid


def _pior_status(statuses: list[str]) -> str:
    ordem = ["erro", "pendente", "reaberto", "gerado", "revisado", "aprovado"]
    for s in ordem:
        if s in statuses:
            return s
    return "pendente"


def _report_uids_of(uid: str) -> list[str]:
    try:
        cfg = get_unit(uid)
    except Exception:
        return [uid]
    if cfg.get("tipo_calculo") == "PATIO_OPERACAO":
        return ["patio_real", "patio_maiojama"]
    return [uid]


def _status_chip_html(status: str) -> str:
    """Rótulo de status via cor + círculo (sem emoji) — tela de lista."""
    grupo = {
        "pendente": "pendente",
        "gerado": "andamento",
        "revisado": "andamento",
        "aprovado": "aprovado",
        "reaberto": "reaberto",
        "erro": "erro",
    }.get(status, "pendente")
    label = {
        "pendente": "Pendente", "gerado": "Gerado", "revisado": "Revisado",
        "aprovado": "Aprovado", "reaberto": "Reaberto", "erro": "Erro",
    }.get(status, status.title())
    return f'<span class="vd-status vd-status--{grupo}"><span class="vd-status-dot"></span>{label}</span>'


# _custo_label (= app.rubricas.rotulo_exibicao) resolve o rótulo de uma
# chave crua de `resultado.custos` já congelado num lançamento (formato
# legado) — usado só nas duas tabelas de memória de cálculo mais abaixo.
# A renderização dos INPUTS de rubricas (logo depois de _diff_html) usa o
# `nome` já resolvido de cada RubricaItem diretamente, sem passar por
# esta função — ver app.rubricas.normalizar_rubricas.


# ─── rubricas mensais de custos_variaveis que NÃO são vigência permanente ────
# (homologação set/2026 — Viva Trindade / Investimentos).
#
# Causa raiz investigada: `custos_variaveis.investimentos` e
# `custos_variaveis.outras_despesas` (COM_ALIQUOTA_CUMUL — ver
# app.calculators.cumulativo) são reservados como campos "escalar" no
# schema, mas o dict reconstruído `cfg["custos_variaveis"]` (dot-notation
# -> nested, ver app.models.get_parametros_vigentes) tem, por coincidência
# de forma, o mesmo shape de um mapa_rubricas legado — por isso aparecem
# aqui, no editor genérico de Custos Variáveis, junto de rubricas
# genuinamente recorrentes. Até esta correção, TODA aprovação varria o
# valor digitado de volta para `parametros_vigentes` como uma vigência
# NOVA E ABERTA (sem data de fim) — exatamente o que
# app.models.salvar_parametros faz para um parâmetro contratual de
# verdade (condomínio, IPTU, percentual de aluguel...). Isso é correto
# para esses parâmetros contratuais, mas errado para Investimentos e
# Outras Despesas: os dois são eventos financeiros de UM mês específico,
# não um valor que deveria "grudar" e se repetir em todo mês seguinte.
# Reproduzido: digitar Investimentos em julho e aprovar cria uma vigência
# aberta a partir de julho — abrir agosto em seguida já mostra o mesmo
# valor como default (somando indevidamente no prejuízo de um mês em que
# a operadora nunca digitou nada), e corrigir agosto para 0 fecha a
# vigência de julho exatamente em julho (comportamento correto para
# julho em si, mas o vazamento para a frente já tinha acontecido).
#
# `fundo_recomposicao` (W Tower) FICA DE FORA desta lista, deliberadamente
# — é o único dos três campos reservados que representa um valor
# genuinamente recorrente/contratual (mesmo valor por vários meses
# seguidos, configurado via Administração), homologado e sem relato de
# problema; seu mecanismo de vigência permanece exatamente como estava.
_RUBRICAS_MENSAIS_NAO_VIGENCIA = frozenset({"investimentos", "outras_despesas", "quitacao_prejuizo"})


def _itens_custos_variaveis(u: dict) -> list:
    """Itens de `custos_variaveis` que viram campo no Fechamento. As rubricas
    MENSAIS do tipo (investimentos/outras_despesas) NÃO vêm mais da presença
    de uma linha em parametros_vigentes/YAML — aparecem exatamente quando a
    unidade as liga (`tem_investimentos`/`tem_outras_despesas`, configurados
    na Administração). Linhas antigas dessas chaves ficam preservadas no
    banco, mas não decidem nada aqui. Os demais itens (ex.: fundo_recomposicao,
    rubricas genuínas de outros tipos) seguem o mecanismo de sempre."""
    tc = u.get("tipo_calculo", "")
    itens = normalizar_rubricas(u.get("custos_variaveis"))
    reservadas = rubricas_mensais_do_tipo(tc)
    if not reservadas:
        return itens
    itens = [i for i in itens if i.id not in reservadas]
    for rid in rubricas_mensais_ativas(tc, u):
        itens.append(RubricaItem(id=rid, nome=_custo_label(rid), valor=0.0))
    return itens


def _e_rubrica_mensal_nao_vigente(tipo_calculo: str, item_id: str) -> bool:
    """True quando `item_id` (dentro de custos_variaveis) é uma rubrica
    mensal (não deve virar vigência automática ao aprovar) — combina o id
    conhecido com uma checagem de schema (custos_variaveis NÃO é
    natureza="mapa_rubricas" para este tipo_calculo) para nunca confundir
    isto com uma rubrica genuína de outra unidade que por acaso tenha o
    mesmo nome técnico."""
    if item_id not in _RUBRICAS_MENSAIS_NAO_VIGENCIA:
        return False
    from app.calculadora_schema import SCHEMAS_POR_TIPO
    campos = SCHEMAS_POR_TIPO.get(tipo_calculo, {}).get("campos", [])
    cv_e_mapa_rubricas = any(
        c["chave"] == "custos_variaveis" and c.get("natureza") == "mapa_rubricas"
        for c in campos
    )
    return not cv_e_mapa_rubricas


def _valor_ja_lancado(uid: str, mes_ref: str, item_id: str) -> float | None:
    """Valor de `extras.<item_id>` já congelado no lançamento desta
    competência (se existir) — usado como default do widget para as
    rubricas mensais não-vigência acima, no lugar do valor vigente (que,
    depois desta correção, não reflete mais entradas mensais). Sem isto,
    reabrir uma competência já calculada/aprovada mostraria sempre 0 (ou o
    default estático da Administração), escondendo o que a operadora
    realmente digitou naquele mês."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT resultado_json FROM lancamentos WHERE unidade_id=? AND mes_referencia=?",
            (uid, mes_ref),
        ).fetchone()
    if row is None:
        return None
    try:
        extras = json.loads(row["resultado_json"]).get("extras") or {}
    except (json.JSONDecodeError, TypeError):
        return None
    return extras.get(item_id)


def _valor_du_ja_lancado(uid: str, mes_ref: str, grupo: str, item_id: str) -> float | None:
    """Equivalente a `_valor_ja_lancado`, mas para os 4 grupos de rubricas
    de COM_ALIQUOTA_CUMUL_DU (Nilo Square) — `extras[grupo]` é uma LISTA
    itemizada ([{"id","nome","valor"}, ...], ver app.calculators.cumul_du),
    não um dict plano por id como os demais `extras` — precisa navegar a
    lista procurando o item pelo id estável."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT resultado_json FROM lancamentos WHERE unidade_id=? AND mes_referencia=?",
            (uid, mes_ref),
        ).fetchone()
    if row is None:
        return None
    try:
        extras = json.loads(row["resultado_json"]).get("extras") or {}
    except (json.JSONDecodeError, TypeError):
        return None
    for item in extras.get(grupo) or []:
        if item.get("id") == item_id:
            return item.get("valor")
    return None


def _extras_lancamento_anterior(uid: str, mes_ref: str) -> dict | None:
    """`extras` do lançamento anterior MAIS RECENTE que exista
    (`mes_referencia < mes_ref`, cadeia real, não "mês civil - 1" — mesmo
    princípio de app.models.get_saldo_entrada) — base compartilhada de toda
    sugestão de valor mensal de Direito de Uso (escalar ou rubrica). None
    quando não existe nenhum lançamento anterior."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT resultado_json FROM lancamentos WHERE unidade_id=? AND mes_referencia<? "
            "ORDER BY mes_referencia DESC LIMIT 1",
            (uid, mes_ref),
        ).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row["resultado_json"]).get("extras") or {}
    except (json.JSONDecodeError, TypeError):
        return None


def _valor_du_sugerido(uid: str, mes_ref: str, grupo: str, item_id: str) -> float | None:
    """Sugestão de default para uma rubrica de Direito de Uso quando a
    competência atual ainda não tem NENHUM valor próprio (sem edição em
    andamento, sem rascunho, sem lançamento) — procura o item pelo id
    estável no lançamento anterior mais recente. É só um PONTO DE PARTIDA
    editável: o valor final que for calculado/salvo desta competência nunca
    sobrescreve o lançamento anterior (grava só em resultado_json desta
    competência — ver _inputs_rubricas_du) e uma rubrica nova (sem
    correspondente no lançamento anterior) simplesmente não encontra nada
    aqui, caindo no fallback final de 0.0."""
    extras = _extras_lancamento_anterior(uid, mes_ref)
    if extras is None:
        return None
    for item in extras.get(grupo) or []:
        if item.get("id") == item_id:
            return item.get("valor")
    return None


def _valor_escalar_du_sugerido(uid: str, mes_ref: str, chave: str) -> float | None:
    """Igual a `_valor_du_sugerido`, mas para um campo ESCALAR direto em
    `extras` (ex.: receita_ressarcimento_du) — não uma lista itemizada de
    rubricas."""
    extras = _extras_lancamento_anterior(uid, mes_ref)
    return extras.get(chave) if extras is not None else None


# Rótulos exibidos — renomeados na rodada de refinamento pós-Aucon para
# coerência com "Recebimento de Direitos de Uso" (a receita correspondente,
# ver _input_du_mensal abaixo). A CHAVE do dict ("despesas_ressarcimento_du")
# permanece intacta — é usada como chave de extras/schema, dado já
# persistido; só o texto visível muda.
_LABEL_GRUPO_DU = {
    "despesas_ressarcimento_du": "Despesas do Recebimento de Direitos de Uso",
    "despesas_rateio_du": "Despesas de Rateio de Direito de Uso",
    "despesas_operacao": "Despesas da Operação",
    "despesas_pos_resultado": "Despesas após Resultado",
}


def _marcar_du_editado(key: str):
    """Callback `on_change` de um widget mensal de Direito de Uso — só
    dispara quando o OPERADOR de fato altera o valor (Streamlit nunca
    chama on_change só por renderizar um default) — nunca por abrir a
    competência e ver o default (lançamento anterior sugerido, ou zero).
    Homologação set/2026 (Nilo Square, rodada de correção): antes disso,
    `_salvar_rascunho` persistia o valor mostrado incondicionalmente a
    cada render — inclusive um default nunca editado — e esse rascunho
    "fantasma" passava a ter prioridade sobre a sugestão para sempre,
    mesmo depois de a competência anterior ser aprovada com valores reais.
    Esta flag é o que `_salvar_rascunho` consulta para decidir o que
    persistir — ver ali."""
    st.session_state[f"{key}__editado"] = True


def _input_du_mensal(label: str, key: str, default: float, help_txt: str | None = None) -> float:
    """number_input ASSINADO (aceita positivo, negativo e zero — convenção
    operacional: despesa normal = positivo, estorno/reembolso = negativo)
    para um valor mensal de Direito de Uso, com marcação explícita de
    edição via on_change (ver _marcar_du_editado) — usado tanto pela
    receita de Ressarcimento DU (escalar) quanto por cada rubrica dos 4
    grupos dinâmicos (_inputs_rubricas_du)."""
    return st.number_input(
        label, step=100.0, format="%.2f", value=float(default), key=key,
        on_change=_marcar_du_editado, args=(key,), help=help_txt,
    )


def _inputs_rubricas_du(uid: str, mes_ref: str, grupo: str, itens_cfg: list) -> dict:
    """Renderiza um input mensal (ver `_input_du_mensal`) para cada rubrica
    de um dos 4 grupos dinâmicos de COM_ALIQUOTA_CUMUL_DU. Estrutura (id/
    nome) vem da Administração; o valor é sempre mensal, nunca vigência —
    mesmo princípio de `_RUBRICAS_MENSAIS_NAO_VIGENCIA`, generalizado para
    um conjunto de ids dinâmico. Devolve {id: valor}, pronto para
    custos_extras[grupo].

    Ordem de resolução do default (homologação set/2026, Nilo Square):
      1. edição em andamento nesta sessão / rascunho da própria competência
         QUE REPRESENTE EDIÇÃO EFETIVA (`st.session_state[key]` — só
         populado por `_restaurar_rascunho` quando o rascunho persistido
         realmente veio de uma edição do operador — ver `_salvar_rascunho`
         e `_marcar_du_editado`; abrir a competência sem editar nada nunca
         chega a marcar nem persistir isso);
      2. lançamento já calculado/aprovado DESTA competência
         (`_valor_du_ja_lancado` — nunca sobrescrito por sugestão);
      3. lançamento anterior mais recente, só como SUGESTÃO editável
         (`_valor_du_sugerido`);
      4. zero (rubrica nova, sem histórico)."""
    itens = normalizar_rubricas(itens_cfg)
    if not itens:
        return {}
    st.caption(f"**{_LABEL_GRUPO_DU.get(grupo, grupo)}:**")
    valores: dict = {}
    n = min(3, len(itens))
    cols = st.columns(n)
    for i, item in enumerate(itens):
        key = f"du_{grupo}_{uid}_{item.id}"
        if key in st.session_state:
            default = st.session_state[key]
        else:
            default = _valor_du_ja_lancado(uid, mes_ref, grupo, item.id)
            if default is None:
                default = _valor_du_sugerido(uid, mes_ref, grupo, item.id)
            if default is None:
                default = 0.0
        with cols[i % n]:
            val = _input_du_mensal(
                f"{item.nome} (R$)", key, default,
                help_txt="Positivo = despesa normal. Negativo = estorno/reembolso.",
            )
        valores[item.id] = val
    return valores


# ─── histórico da unidade por lançamentos ────────────────────────────────────

def _get_historico_lancamentos(uid: str) -> list[dict]:
    """Retorna lançamentos históricos do banco, ordenados por competência."""
    with get_db() as conn:
        rows = conn.execute(
            """SELECT mes_referencia, resultado_json
               FROM lancamentos
               WHERE unidade_id = ?
               ORDER BY mes_referencia""",
            (uid,)
        ).fetchall()
    result = []
    for r in rows:
        try:
            d = json.loads(r["resultado_json"])
            result.append({"mes_ref": r["mes_referencia"], **d})
        except Exception:
            pass
    return result


def _get_params_competencia(uid: str, mes_ref: str) -> dict:
    """Retorna parâmetros vigentes planos (dot-notation) para uma competência.
    Usado só para o destaque "valor mudou desde a competência anterior"
    (ver _diff_html) — nunca para o cálculo em si."""
    from app.models import get_parametros_vigentes
    from app.rubricas import por_id
    from app.calculadora_schema import SCHEMAS_POR_TIPO

    # Nem todo parâmetro de valor LISTA é uma rubrica (mapa_rubricas —
    # custos_mensais/custos_variaveis): faixas/faixas_aluguel/splits/repasses
    # também são listas (natureza "lista_estruturada"), mas seus itens não
    # têm necessariamente um "id" técnico (ex.: COM_FAIXAS.faixas só tem
    # {ate, percentual} — sem coluna de identidade, ver app.calculadora_schema).
    # Tratar QUALQUER lista como rubrica e chamar normalizar_rubricas nela
    # cegamente quebra com KeyError('id') para essas unidades — reproduzido
    # com uma unidade COM_FAIXAS criada só pela Administração (ex.: EKOS),
    # sem depender de nenhum YAML. Aqui só entra no caminho de rubrica quando
    # o próprio schema da unidade declara o campo como natureza="mapa_rubricas"
    # — para qualquer outra lista, o destaque por item simplesmente não se
    # aplica (essas listas nunca são editadas nesta tela, só na Administração).
    tipo_calculo = get_unit(uid).get("tipo_calculo", "")
    campos_mapa_rubricas = {
        campo["chave"] for campo in SCHEMAS_POR_TIPO.get(tipo_calculo, {}).get("campos", [])
        if campo.get("natureza") == "mapa_rubricas"
    }

    params = {}
    vigentes = get_parametros_vigentes(uid, mes_ref)
    # Flatten de volta para dot-notation
    def _flatten(d: dict, prefix: str = ""):
        for k, v in d.items():
            chave = f"{prefix}.{k}" if prefix else k
            if isinstance(v, dict):
                _flatten(v, chave)
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                params[chave] = v
            elif isinstance(v, list):
                if chave not in campos_mapa_rubricas:
                    continue
                # mapa_rubricas no formato novo (ver app.rubricas) — chaveia
                # por id (estável entre renomeações), não por posição, para
                # o destaque de "mudou" continuar funcionando por rubrica
                # individual mesmo depois de uma unidade "graduar" para o
                # formato novo.
                for id_, valor in por_id(normalizar_rubricas(v)).items():
                    params[f"{chave}.{id_}"] = valor
    _flatten(vigentes)
    return params


# ─── rascunho de trabalho (persistência de estado antes da aprovação) ───────
# Sprint v1.1.1, item 1: os campos de entrada de uma unidade devem sobreviver
# à navegação, ao fechamento da sessão e à reabertura — sem criar um novo
# status de workflow. "Salvar estado" é automático a cada rerender; "Aprovar"
# continua sendo a única ação que persiste parâmetros vigentes/lançamentos.

_CHAVES_PATIO = [
    "fat_patio", "fp_midia", "fp_eq", "fp_lona",
    "fp_rec_car", "fp_energia", "fp_inv_car", "fp_saldo_car",
    "fp_cond_r", "fp_cond_m", "fp_iptu_m",
]


def _chaves_estado_unidade(uid: str, u: dict) -> list[str]:
    """Lista as chaves de session_state que compõem o estado de entrada de
    uma unidade simples. Precisa refletir exatamente os widgets criados em
    _inputs_parametros — mantidas juntas de propósito."""
    tc = u.get("tipo_calculo", "")
    chaves = [f"fat_{uid}"]
    if u.get("tem_faturamento_carregadores"):
        chaves.append(f"fat_car_{uid}")
    if u.get("tem_receita_selos"):
        chaves.append(f"selos_{uid}")
    pe_default = float(u.get("ponto_equilibrio", 0.0))
    has_pe = (pe_default > 0 or tc in (
        "COM_ALIQUOTA", "COM_ALIQUOTA_CUMUL", "COM_ALIQUOTA_SPLIT",
        "COM_FAIXAS", "PERCENTUAL_SIMPLES", "COM_ALIQUOTA_REPASSE_DUPLO",
    )) and tc != "PATIO_MANUTENCAO"
    if has_pe:
        chaves.append(f"pe_{uid}")
    if tc == "RESULTADO_SPLIT":
        chaves.append(f"despesas_fixas_{uid}")
    if u.get("tem_base_taxa_cobranca"):
        chaves.append(f"base_tc_{uid}")
    for item in normalizar_rubricas(u.get("custos_mensais")):
        chaves.append(f"custo_{uid}_{item.id}")
    for item in _itens_custos_variaveis(u):
        chaves.append(f"cv_{uid}_{item.id}")
    if tc == "COM_ALIQUOTA_CUMUL_DU":
        # Homologação set/2026 (Nilo Square) — sem isso, o rascunho dos 4
        # grupos de rubricas e da receita de Direito de Uso não sobrevive a
        # um refresh de página (_salvar_rascunho/_restaurar_rascunho só
        # tocam as chaves listadas aqui). Cada chave "__editado" é a
        # companheira que marca se aquele valor foi genuinamente digitado
        # pelo operador (ver _marcar_du_editado/_salvar_rascunho) — precisa
        # estar aqui para ser popada/restaurada JUNTO do valor sempre que a
        # competência muda, senão a marca de uma competência "vazaria" para
        # a outra (as chaves de valor não são específicas por mes_ref).
        chaves.append(f"receita_du_{uid}")
        chaves.append(f"receita_du_{uid}__editado")
        for grupo in ("despesas_ressarcimento_du", "despesas_rateio_du",
                      "despesas_operacao", "despesas_pos_resultado"):
            for item in normalizar_rubricas(u.get(grupo)):
                key = f"du_{grupo}_{uid}_{item.id}"
                chaves.append(key)
                chaves.append(f"{key}__editado")
    return chaves


def _restaurar_rascunho(uid: str, mes_ref: str, chaves: list[str]):
    """Restaura o rascunho salvo (models.carregar_rascunho_unidade) sempre que
    a tela é aberta numa nova sessão ou a competência muda dentro da mesma
    sessão. Se não houver rascunho (ex.: acabou de ser limpo por uma
    aprovação), as chaves são removidas para que os widgets voltem a usar o
    valor vigente (YAML + DB de parâmetros) como padrão — que é exatamente o
    valor usado na aprovação, no caso de reabertura.

    Bug real de homologação (Dom Pedro, set/2026): o marcador `_draft_ctx_{uid}`
    por si só não é garantia suficiente de que session_state ainda reflete o
    rascunho. O Streamlit remove (garbage-collect) a entrada de session_state
    de um widget assim que ele deixa de ser instanciado num render — e isso
    acontece exatamente ao navegar para a lista geral ("← Voltar à lista") e
    voltar para a mesma unidade, tudo na MESMA sessão: o marcador sobrevive
    (não é chave de widget), mas `fat_{uid}` (e as demais chaves de widget)
    somem de session_state enquanto a tela da lista está no ar. Ao reabrir a
    unidade, o marcador ainda "bate" com mes_ref, então esta função retornava
    cedo demais — sem recarregar nada — e `_inputs_parametros` caía no
    fallback secundário (`faturamentos[uid]`/`fat_importado`/0.0), que nunca
    reflete uma edição manual feita depois da última importação (planilha OU
    Aucon). Resultado: uma edição manual deliberada "sumia" ao sair e voltar
    à unidade, embora estivesse corretamente persistida no rascunho o tempo
    todo — o cálculo já feito com o valor manual continuava certo, só o
    campo voltava a mostrar um valor antigo.

    Correção: o marcador só é confiável quando as chaves de widget
    "obrigatórias" (todas as de `chaves`, exceto as companheiras "__editado"
    de Direito de Uso, que legitimamente podem nunca ter sido setadas) ainda
    estão presentes em session_state. Se qualquer uma sumiu — sinal de que a
    tela foi desmontada e remontada, mesmo dentro da mesma sessão —, o
    rascunho é recarregado do banco como se fosse uma sessão nova. Enquanto
    o operador permanece na mesma tela (nenhuma navegação para fora), todas
    essas chaves continuam presentes a cada rerender, então o comportamento
    de não sobrescrever uma edição em andamento continua idêntico a antes."""
    from app.models import carregar_rascunho_unidade
    marker = f"_draft_ctx_{uid}"
    chaves_obrigatorias = [k for k in chaves if not k.endswith("__editado")]
    if (st.session_state.get(marker) == mes_ref
            and all(k in st.session_state for k in chaves_obrigatorias)):
        return
    for k in chaves:
        st.session_state.pop(k, None)
    draft = carregar_rascunho_unidade(uid, mes_ref)
    if draft:
        for k, v in draft.items():
            if k in chaves:
                st.session_state[k] = v
    st.session_state[marker] = mes_ref


def _e_chave_valor_du(chave: str) -> bool:
    """True para uma chave de valor mensal de Direito de Uso (não a sua
    companheira "__editado") — ver _marcar_du_editado/_input_du_mensal."""
    return (chave.startswith("du_") or chave.startswith("receita_du_")) and not chave.endswith("__editado")


def _salvar_rascunho(uid: str, mes_ref: str, chaves: list[str]):
    """Persiste o valor atual de cada chave — chamado ao final de toda
    renderização dos parâmetros, ou seja, a cada alteração de campo.

    Correção na origem (homologação set/2026, Nilo Square): uma chave de
    valor mensal de Direito de Uso só é persistida quando a sua
    companheira "__editado" está marcada (ver _marcar_du_editado) — ou
    seja, quando o operador de fato digitou algo nesta sessão, nunca só
    porque a competência foi aberta e o widget mostrou um default (valor
    já lançado, sugestão da competência anterior, ou zero). Sem isso, abrir
    uma competência sem editar nada já persistia esse default como se
    fosse a escolha do operador — e esse rascunho "fantasma" passava a ter
    prioridade sobre a sugestão da competência anterior para sempre,
    mesmo depois de a competência anterior ser aprovada com valores reais.
    Todos os demais campos (faturamento, custos_mensais/variaveis etc.)
    continuam sendo persistidos incondicionalmente, como sempre — o
    comportamento deles não muda.

    Integração Aucon/eCloud (v1.3.0): `estado` aqui é construído do zero,
    só com as chaves de WIDGET (`chaves`) presentes em session_state —
    exatamente como antes, nenhum comportamento existente muda. Mas o
    blob de rascunho pode conter uma chave reservada extra, "_aucon_meta"
    (nunca um widget, nunca em session_state — ver
    _persistir_valor_aucon_no_rascunho), gravada por uma importação Aucon
    feita a partir da tela geral, ANTES de o operador abrir esta tela de
    detalhe. Sem preservá-la aqui, o próximo render desta unidade (que
    sempre termina chamando esta função) apagaria essa metadata
    silenciosamente, mesmo sem o operador ter tocado no faturamento —
    exatamente a classe de bug de escrita-parcial-cega que este projeto já
    corrigiu antes. Só esta chave é preservada; nenhuma chave de widget
    stale (de uma configuração antiga da unidade) volta a ressuscitar."""
    from app.models import carregar_rascunho_unidade, salvar_rascunho_unidade
    estado = {}
    for k in chaves:
        if k not in st.session_state:
            continue
        if _e_chave_valor_du(k) and not st.session_state.get(f"{k}__editado"):
            continue
        estado[k] = st.session_state[k]
    if estado:
        draft_atual = carregar_rascunho_unidade(uid, mes_ref)
        if draft_atual and "_aucon_meta" in draft_atual:
            estado["_aucon_meta"] = draft_atual["_aucon_meta"]
        salvar_rascunho_unidade(uid, mes_ref, estado)


# ─── integração Aucon/eCloud (v1.3.0) ────────────────────────────────────────
# Único ponto que aplica a regra de faturamento validada em homologação real
# de agosto/2026 (seis endpoints, mês completo, exclusão de
# MeioPagamento="CANCELADO") e decide se um valor pode ser aplicado sem
# risco de sobrescrever silenciosamente uma edição manual feita depois da
# última importação. `_importar_faturamento_aucon` é usada tanto pelo lote
# ("Buscar faturamentos no Aucon", tela geral) quanto pela atualização
# individual (dentro da unidade) — nunca duas implementações da mesma regra.

def _ler_meta_aucon(uid: str, mes_ref: str) -> dict | None:
    """Metadata da última importação Aucon para esta unidade/competência,
    lida do próprio rascunho (chave reservada "_aucon_meta") — None se
    nunca foi importado nesta competência, ou se o rascunho já foi limpo
    por uma aprovação (ver _aprovar_unidade: a metadata é transportada
    para resultado.extras["origem_faturamento"] ANTES da limpeza, então
    nada se perde — só deixa de valer para detectar um NOVO conflito
    contra um rascunho que não existe mais)."""
    from app.models import carregar_rascunho_unidade
    draft = carregar_rascunho_unidade(uid, mes_ref)
    return (draft or {}).get("_aucon_meta")


def _persistir_valor_aucon_no_rascunho(uid: str, mes_ref: str, novo_valor: float, meta: dict):
    """Read-modify-write no blob de rascunho: só toca as chaves `fat_{uid}`
    e `_aucon_meta`, preservando integralmente todos os demais campos já
    salvos (custos, faixas, Direito de Uso etc.) — rascunhos_unidade é um
    blob de SUBSTITUIÇÃO TOTAL (salvar_rascunho_unidade), então nunca se
    pode escrever um dict parcial construído só a partir do que está em
    session_state neste contexto: a tela geral do fechamento, de onde o
    lote roda, não tem os demais campos desta unidade carregados na
    sessão — um _salvar_rascunho "normal" apagaria tudo que não estivesse
    em session_state neste instante.

    Atomicidade fat_{uid}/_aucon_meta (homologação real, set/2026): as duas
    chaves são setadas no MESMO dict antes da ÚNICA chamada a
    salvar_rascunho_unidade (um único UPSERT em rascunhos_unidade) — não
    existe, nem pode existir por construção, um estado persistido em que
    `_aucon_meta.valor_importado` mude sem `fat_{uid}` mudar junto (ou
    vice-versa). O caso real observado em homologação (metadata apontando
    9.666,18 com o campo ainda em 0,00) não veio de uma escrita parcial
    aqui — veio de uma versão anterior desta função que, DEPOIS deste
    ponto, tentava escrever em st.session_state[f"fat_{uid}"] diretamente
    e lançava StreamlitAPIException (widget já instanciado no mesmo
    rerun): o par fat_{uid}/_aucon_meta já tinha sido persistido
    corretamente no banco, mas o crash impedia o rerun que sincronizaria o
    widget ao valor novo — divergência entre o rascunho (correto) e o
    widget ao vivo (desatualizado), não entre fat_{uid} e _aucon_meta
    dentro do próprio rascunho. Ver _importar_faturamento_aucon: hoje não
    há mais escrita direta na chave do widget nesse ponto do fluxo."""
    from app.models import carregar_rascunho_unidade, salvar_rascunho_unidade
    draft = carregar_rascunho_unidade(uid, mes_ref) or {}
    draft[f"fat_{uid}"] = novo_valor
    draft["_aucon_meta"] = meta
    salvar_rascunho_unidade(uid, mes_ref, draft)


def _obter_fat_atual_para_conflito(uid: str, mes_ref: str) -> float | None:
    """Melhor valor conhecido de `Faturamento (R$)` para detectar edição
    manual posterior a uma importação Aucon. A tela de detalhe pode não
    ter sido aberta nesta sessão (ex.: lote rodado direto da tela geral),
    então session_state pode não ter a chave — cai para o rascunho
    persistido, e só então para None (sem valor conhecido, sem conflito
    possível: não há o que proteger)."""
    chave = f"fat_{uid}"
    if chave in st.session_state:
        return float(st.session_state[chave])
    from app.models import carregar_rascunho_unidade
    draft = carregar_rascunho_unidade(uid, mes_ref)
    if draft and chave in draft:
        return float(draft[chave])
    return None


def _importar_faturamento_aucon(uid: str, mes_ref: str, u: dict,
                                 forcar: bool = False) -> tuple[str, dict]:
    """Serviço único de importação — usado pelo lote e pela atualização
    individual. Retorna (status, detalhe):

      "ok"       — aplicado; detalhe tem valor/bruto/cancelados.
      "conflito" — o faturamento atual difere do último valor importado
                   E do novo valor retornado pela Aucon (ou seja, foi
                   editado manualmente depois da última importação); nada
                   foi sobrescrito. detalhe tem valor_atual/valor_novo/
                   valor_importado_anterior. `forcar=True` ignora esta
                   proteção — usado só depois de confirmação explícita do
                   operador na tela.
      "erro"     — falha técnica (autenticação, endpoint incompleto,
                   unidade sem código configurado). detalhe tem
                   "mensagem". O faturamento existente nunca é tocado.

    AuconAuthError nunca é convertida em "erro" aqui — se propaga para
    quem chama, porque é uma falha de precondição do LOTE inteiro (ver
    _buscar_faturamentos_aucon_lote), não desta unidade isolada.

    IMPORTANTE (bug real de homologação, set/2026): esta função NUNCA
    escreve diretamente em `st.session_state[f"fat_{uid}"]` — só persiste
    no rascunho (banco). O widget `fat_{uid}` (`st.number_input` em
    _inputs_parametros) pode já ter sido instanciado NESTE MESMO rerun
    quando o botão individual "Atualizar faturamento" é clicado (o botão
    fica logo abaixo do campo, na mesma renderização) — Streamlit proíbe
    (StreamlitAPIException) atribuir a `session_state` de um widget depois
    de ele já existir no run corrente. Em vez disso, invalida o marcador
    de rascunho (`_draft_ctx_{uid}`, usado por _restaurar_rascunho) —
    escrita sempre segura, nunca é chave de widget — para que, no PRÓXIMO
    rerun (disparado por quem chama via st.rerun()), _restaurar_rascunho
    recarregue o valor fresco do banco ANTES de qualquer widget ser
    criado, que é exatamente onde essa restauração já acontece hoje. Isso
    vale tanto para o botão individual (unidade já aberta, widget já
    instanciado neste run) quanto para o lote (roda na tela geral, sem
    nenhum widget de unidade instanciado — mas se o operador já tinha
    aberto essa unidade antes na mesma sessão, o marcador antigo
    também precisa cair, senão a reabertura mostraria o valor antigo)."""
    # Fonte única do código: coluna `unidades.aucon_codigo_filial` (lida
    # direto, sem cache — ver app.models.get_aucon_codigo_filial). `u` não é
    # consultado para isso: o dict da tela da unidade é a cfg mesclada com
    # parametros_vigentes e já chegou a carregar um código antigo.
    codigo_filial = get_aucon_codigo_filial(uid)
    if not codigo_filial:
        return "erro", {"mensagem": "Unidade sem código de filial Aucon configurado."}

    try:
        resultado = aucon_client.buscar_faturamento_aucon(codigo_filial, mes_ref)
    except aucon_client.AuconAuthError:
        raise
    except Exception as e:
        return "erro", {"mensagem": str(e)}

    meta_anterior = _ler_meta_aucon(uid, mes_ref)
    valor_atual = _obter_fat_atual_para_conflito(uid, mes_ref)

    if (not forcar and meta_anterior and valor_atual is not None
            and abs(valor_atual - float(meta_anterior["valor_importado"])) > 0.005
            and abs(valor_atual - resultado.valor) > 0.005):
        return "conflito", {
            "valor_atual": valor_atual,
            "valor_novo": resultado.valor,
            "valor_importado_anterior": meta_anterior["valor_importado"],
        }

    meta = {
        "valor_importado": resultado.valor,
        "importado_em": resultado.importado_em,
        "codigo_filial_usado": resultado.codigo_filial,
        "bruto": resultado.bruto,
        "cancelados": resultado.cancelados,
    }
    _persistir_valor_aucon_no_rascunho(uid, mes_ref, resultado.valor, meta)
    st.session_state.setdefault("faturamentos", {})[uid] = resultado.valor
    # Nunca escrever em st.session_state[f"fat_{uid}"] aqui — ver docstring.
    # Invalida o marcador para que _restaurar_rascunho recarregue do banco
    # (chaves de widget incluídas) no início do PRÓXIMO rerun.
    st.session_state.pop(f"_draft_ctx_{uid}", None)

    return "ok", {"valor": resultado.valor, "bruto": resultado.bruto, "cancelados": resultado.cancelados}


def _buscar_faturamentos_aucon_lote(mes_ref: str, unidades: list[dict]):
    """Ação em lote da tela geral — "Buscar faturamentos no Aucon". Só
    afeta unidades com `aucon_codigo_filial` configurado; as demais
    (fluxo manual/planilha) permanecem totalmente intocadas. Falha de
    autenticação aborta o lote inteiro (precondição); falha por unidade
    (endpoint incompleto, timeout) não impede o processamento das
    demais — mesmo padrão de try/except por item já usado em
    _gerar_pendentes."""
    from datetime import datetime

    alvo = [u for u in unidades if get_aucon_codigo_filial(u["id"])]
    if not alvo:
        st.info("Nenhuma unidade com integração Aucon configurada.")
        return

    ok, conflitos, erros = [], [], []
    bar = st.progress(0, text="Buscando faturamentos na Aucon…")
    for i, u in enumerate(alvo):
        uid = u["id"]
        bar.progress((i + 1) / len(alvo), text=f"Consultando: {_display_name(uid)}")
        try:
            status, detalhe = _importar_faturamento_aucon(uid, mes_ref, u)
        except aucon_client.AuconAuthError as e:
            bar.empty()
            st.session_state["aucon_ultimo_lote"] = {
                "quando": datetime.now().strftime("%d/%m %H:%M"),
                "ok": ok, "conflitos": conflitos, "erros": erros,
                "erro_geral": f"Falha de autenticação na Aucon — nenhuma unidade foi atualizada a partir daqui. {e}",
            }
            return
        if status == "ok":
            ok.append({"uid": uid, "nome": _display_name(uid), **detalhe})
        elif status == "conflito":
            conflitos.append({"uid": uid, "nome": _display_name(uid), **detalhe})
        else:
            erros.append({"uid": uid, "nome": _display_name(uid), **detalhe})
    bar.empty()

    st.session_state["aucon_ultimo_lote"] = {
        "quando": datetime.now().strftime("%d/%m %H:%M"),
        "ok": ok,
        "conflitos": conflitos,
        "erros": erros,
        "erro_geral": None,
    }


def _banner_aucon_lote():
    """Feedback discreto pós-lote — nunca uma tabela permanente na tela
    principal. Detalhes (unidade, erro, valor anterior/retornado) só
    aparecem dentro do expander, sob demanda. Lido de session_state (não
    de uma chamada inline de st.success/st.error) para sobreviver ao
    st.rerun() que o botão de lote dispara logo em seguida."""
    resumo = st.session_state.get("aucon_ultimo_lote")
    if not resumo:
        return
    if resumo.get("erro_geral"):
        st.error(resumo["erro_geral"])
    n_ok = len(resumo["ok"])
    n_problema = len(resumo["conflitos"]) + len(resumo["erros"])
    if n_ok:
        st.success(f"✓ Faturamentos atualizados: {n_ok} unidade(s) · {resumo['quando']}")
    if n_problema:
        st.warning(f"⚠ {n_problema} unidade(s) precisam de atenção")
        with st.expander("Ver detalhes"):
            for c in resumo["conflitos"]:
                st.markdown(
                    f"**{c['nome']}** — editado manualmente após a última importação: "
                    f"atual R$ {c['valor_atual']:,.2f} · Aucon retornou R$ {c['valor_novo']:,.2f} "
                    f"(importação anterior: R$ {c['valor_importado_anterior']:,.2f}). "
                    "Use \"Atualizar faturamento\" dentro da unidade para revisar."
                )
            for e in resumo["erros"]:
                st.markdown(f"**{e['nome']}** — {e['mensagem']}")


def _params_anteriores(uid: str, mes_ref: str) -> dict:
    """Parâmetros vigentes na competência anterior."""
    ano, mes = int(mes_ref[:4]), int(mes_ref[5:7])
    if mes == 1:
        mes_ant = f"{ano-1}-12"
    else:
        mes_ant = f"{ano}-{mes-1:02d}"
    return _get_params_competencia(uid, mes_ant)


# ─── entrada principal ────────────────────────────────────────────────────────

def tela_fechamento(mes_ref: str):
    st.markdown(_CSS, unsafe_allow_html=True)
    st_html(_NUMBER_SELECT_JS, height=0)
    _init_state()

    if st.session_state.get("selected_unit"):
        _tela_detalhe(mes_ref)
    else:
        _tela_lista(mes_ref)


# ═══════════════════════════════════════════════════════════════════════════════
# TELA DE LISTA
# ═══════════════════════════════════════════════════════════════════════════════

def _tela_lista(mes_ref: str):
    # ── Marca + cabeçalho: competência em primeiro plano ──────────────────────
    from datetime import date
    hoje = date.today()

    st.markdown(
        f'<img src="{_VALANDRO_LOGO_URI}" class="vd-brand-mark" alt="Valandro" />',
        unsafe_allow_html=True,
    )

    c_comp, c_filtro = st.columns([3, 2])
    with c_comp:
        st.markdown(
            f'<div class="vd-comp-label">Fechamento Mensal</div>'
            f'<div class="vd-comp-value">{_mes_label_grande(mes_ref)}</div>',
            unsafe_allow_html=True,
        )
    with c_filtro:
        with st.container(key="vd-comp-filter"):
            st.caption("Alterar competência")
            fc1, fc2 = st.columns(2)
            with fc1:
                anos = list(range(2024, hoje.year + 2))
                ano_idx = anos.index(st.session_state.get("sel_ano", hoje.year))
                novo_ano = st.selectbox("Ano", anos, index=ano_idx, key="hdr_ano", label_visibility="collapsed")
                if novo_ano != st.session_state.get("sel_ano"):
                    st.session_state.sel_ano = novo_ano
                    st.rerun()
            with fc2:
                meses_opt = list(range(1, 13))
                mes_idx = meses_opt.index(st.session_state.get("sel_mes", hoje.month))
                novo_mes = st.selectbox(
                    "Mês", meses_opt, index=mes_idx,
                    format_func=lambda m: _MESES[m-1],
                    key="hdr_mes", label_visibility="collapsed",
                )
                if novo_mes != st.session_state.get("sel_mes"):
                    st.session_state.sel_mes = novo_mes
                    st.rerun()

    st.divider()

    unidades = get_unidades_ativas(mes_ref)
    run = rm.load_run(mes_ref)
    # fat_parser.load continua sendo consultado — a integração Aucon é o
    # fluxo operacional de faturamento (v1.3.0), mas uma planilha já
    # importada anteriormente (suporte legado, nunca apagado) continua
    # alimentando uid_map normalmente para alertas/defaults de unidades
    # sem Aucon. Só a UI de UPLOAD (o card "Planilha de Faturamentos") foi
    # retirada da tela geral — refinamento pós-homologação Aucon.
    fat_data = fat_parser.load(mes_ref)
    uid_map = fat_data.get("uid_map", {}) if fat_data else {}

    # ── Resumo operacional + próxima ação, lado a lado (menos rolagem) ───────
    col_resumo, col_acoes = st.columns([1, 1])
    with col_resumo:
        _resumo_operacional(unidades, run)

    todos_uids: list[str] = []
    for u in unidades:
        todos_uids.extend(_report_uids_of(u["id"]))

    tem_unidade_aucon = any(get_aucon_codigo_filial(u["id"]) for u in unidades)

    with col_acoes:
        # Não há aprovação em lote nem atalho de aprovação na lista: a
        # aprovação oficial acontece só na tela de detalhe da unidade
        # (_aprovar_unidade), depois da conferência pela operação.
        if tem_unidade_aucon:
            act1, act2, act3 = st.columns(3)
        else:
            act1, act2 = st.columns(2)
        with act1:
            if st.button("Gerar pendentes", type="primary", use_container_width=True):
                _gerar_pendentes(mes_ref, todos_uids)
                st.rerun()
        with act2:
            _download_zip(mes_ref, todos_uids, run)
        if tem_unidade_aucon:
            with act3:
                if st.button("Buscar no Aucon", use_container_width=True):
                    _buscar_faturamentos_aucon_lote(mes_ref, unidades)
                    st.rerun()

    _banner_aucon_lote()

    st.divider()

    # ── Lista agrupada ────────────────────────────────────────────────────────
    _lista_unidades_agrupada(mes_ref, unidades, uid_map, run)


def _resumo_operacional(unidades: list, run: dict):
    """Leitura rápida do estado da competência. Pendentes/Em andamento/
    Aprovadas são clicáveis (refinamento pós-homologação Aucon) — clicar
    seleciona e abre o grupo correspondente na lista agrupada abaixo
    (`_lista_unidades_agrupada`, via st.session_state["_resumo_foco"]).
    Total permanece só informativo, nunca clicável, por pedido explícito.
    Reabertos e Erros continuam numa segunda linha menor, não clicáveis —
    primeira versão deliberadamente simples (sem scroll automático); se a
    homologação mostrar que ainda falta "levar o olho até lá" sem rolar a
    página, adicionamos isso depois."""
    contagem = {"pendente": 0, "gerado": 0, "revisado": 0, "aprovado": 0, "reaberto": 0, "erro": 0}
    total = 0
    for u in unidades:
        for r_uid in _report_uids_of(u["id"]):
            total += 1
            s = run.get(r_uid, {}).get("status", "pendente")
            contagem[s] = contagem.get(s, 0) + 1
    andamento = contagem["gerado"] + contagem["revisado"]
    foco_atual = st.session_state.get("_resumo_foco")

    c1, c2, c3, c4 = st.columns(4)
    for col, chave, valor, rotulo in (
        (c1, "pendente", contagem["pendente"], "pendentes"),
        (c2, "andamento", andamento, "em andamento"),
        (c3, "aprovado", contagem["aprovado"], "aprovadas"),
    ):
        with col:
            rotulo_botao = f"{valor} {rotulo}"
            if st.button(rotulo_botao, key=f"resumo_foco_btn_{chave}",
                         use_container_width=True,
                         type="primary" if foco_atual == chave else "secondary"):
                st.session_state["_resumo_foco"] = chave
                st.rerun()
    with c4:
        st.markdown(
            f'<div class="vd-summary-item vd-summary-tot">'
            f'<strong>{total}</strong><span class="vd-lbl">total</span></div>',
            unsafe_allow_html=True,
        )

    def _item(cls: str, valor: int, rotulo: str, zero_ok: bool = False) -> str:
        zero_cls = " vd-zero" if (zero_ok and valor == 0) else ""
        return (
            f'<span class="vd-summary-item {cls}{zero_cls}">'
            f'<strong>{valor}</strong><span class="vd-lbl">{rotulo}</span></span>'
        )

    linha2 = (
        _item("vd-summary-reab", contagem["reaberto"], "reabertas", zero_ok=True)
        + '<span class="vd-sep">·</span>'
        + _item("vd-summary-erro", contagem["erro"], "erros", zero_ok=True)
    )
    st.markdown(f'<div class="vd-summary vd-summary-secondary">{linha2}</div>', unsafe_allow_html=True)


def _chave_ordenacao_nome(nome: str) -> str:
    """Chave de ordenação alfabética amigável para nomes de unidade em
    português: ignora maiúsculas/minúsculas e acentuação, para que 'Á'/'A',
    'É'/'E' etc. ordenem juntos como o esperado (não pela posição do
    caractere acentuado na tabela Unicode)."""
    sem_acento = unicodedata.normalize("NFD", nome)
    sem_acento = "".join(c for c in sem_acento if unicodedata.category(c) != "Mn")
    return sem_acento.casefold()


def _alertas_unidade(mes_ref: str, u: dict, uid_map: dict) -> list[str]:
    """Alertas de dados ausentes para uma unidade (usado para priorizar e destacar)."""
    uid = u["id"]
    fat = uid_map.get(uid)
    alertas = []
    if uid_map and fat is None and uid != "patio":
        alertas.append("sem faturamento")
    if u.get("tipo_relatorio") == "com_eventos":
        if eventos_parser.load_uid(mes_ref, uid) is None:
            alertas.append("sem eventos")
    return alertas


def _lista_unidades_agrupada(mes_ref: str, unidades: list, uid_map: dict, run: dict):
    grupos: dict[str, list] = {"pendente": [], "andamento": [], "aprovado": []}

    for u in unidades:
        report_uids = _report_uids_of(u["id"])
        statuses = [run.get(r, {}).get("status", "pendente") for r in report_uids]
        s = _pior_status(statuses)
        alertas = _alertas_unidade(mes_ref, u, uid_map)
        item = (u, s, alertas)
        if s == "aprovado":
            grupos["aprovado"].append(item)
        elif s in ("gerado", "revisado"):
            grupos["andamento"].append(item)
        else:
            grupos["pendente"].append(item)

    # Ordem alfabética pelo nome exibido, amigável para português
    # (case-insensitive, ignora acento) — ponto único, aplicado igualmente
    # aos três grupos, antes de qualquer outro critério de ordenação.
    # Nunca muda quais unidades entram em cada grupo, só a ordem dentro
    # de cada um.
    for k in grupos:
        grupos[k].sort(key=lambda item: _chave_ordenacao_nome(item[0]["nome"]))

    # Unidades com alerta sobem para o topo do próprio grupo — sort() é
    # estável, então a ordem alfabética acima é preservada dentro de cada
    # sub-grupo (com alerta / sem alerta).
    for k in ("pendente", "andamento"):
        grupos[k].sort(key=lambda item: 0 if item[2] else 1)

    # Foco vindo de _resumo_operacional (clique em Pendentes/Em andamento/
    # Aprovadas): quando setado, só o grupo clicado abre expandido — os
    # outros dois fecham, mesmo que fossem o default. Sem foco (nunca
    # clicado nesta sessão), comportamento idêntico a antes (Pendentes
    # aberto, os demais fechados).
    foco = st.session_state.get("_resumo_foco")

    def _render_grupo(items, titulo, expandido_default, key_suffix, chave_grupo, is_aprovado=False):
        if not items:
            return
        expandido = (chave_grupo == foco) if foco else expandido_default
        with st.expander(f"{titulo} ({len(items)})", expanded=expandido):
            with st.container(key=f"vd-unit-list-{key_suffix}"):
                _cabecalho_lista(is_aprovado)
                for u, status, alertas in items:
                    _linha_unidade(mes_ref, u, status, uid_map, run, alertas)

    _render_grupo(grupos["pendente"], "Pendentes", True, "pend", "pendente")
    _render_grupo(grupos["andamento"], "Em andamento", False, "and", "andamento")
    _render_grupo(grupos["aprovado"], "Aprovadas", False, "apr", "aprovado", is_aprovado=True)


def _cabecalho_lista(tem_pdf: bool = False):
    cols = [3, 2, 2, 2] if not tem_pdf else [3, 2, 2, 1, 2]
    h = st.columns(cols)
    h[0].caption("**Unidade**")
    h[1].caption("**Faturamento**")
    h[2].caption("**Status**")
    if tem_pdf:
        h[3].caption("**PDF**")
        h[4].caption("**Ações**")
    else:
        h[3].caption("**Ações**")


def _linha_unidade(mes_ref: str, u: dict, status: str, uid_map: dict, run: dict, alertas: list[str]):
    uid = u["id"]
    fat = uid_map.get(uid)
    report_uids = _report_uids_of(uid)
    is_aprovado = status == "aprovado"

    if is_aprovado:
        row = st.columns([3, 2, 2, 1, 2])
    else:
        row = st.columns([3, 2, 2, 2])

    row[0].write(f"**{u['nome']}**")
    if alertas:
        row[0].markdown(
            f'<span class="vd-alert-tag">{" · ".join(a.capitalize() for a in alertas)}</span>',
            unsafe_allow_html=True,
        )
    row[1].write(_fmt(fat) if fat else "—")
    row[2].markdown(_status_chip_html(status), unsafe_allow_html=True)

    if is_aprovado:
        # Coluna PDF para unidades aprovadas
        pdf_path = run.get(report_uids[0], {}).get("pdf_path")
        if pdf_path and Path(pdf_path).exists():
            with open(pdf_path, "rb") as f:
                row[3].download_button(
                    "PDF", data=f,
                    file_name=Path(pdf_path).name,
                    mime="application/pdf",
                    key=f"lst_dl_{uid}_{mes_ref}",
                    use_container_width=True,
                )
        else:
            row[3].write("—")

        with row[4]:
            bc = st.columns(2)
            if bc[0].button("Abrir", key=f"open_{uid}_{mes_ref}", use_container_width=True):
                st.session_state.selected_unit = uid
                st.rerun()
            if bc[1].button("Reabrir", key=f"reab_{uid}_{mes_ref}", use_container_width=True):
                for r in report_uids:
                    try:
                        rm.reopen(mes_ref, r)
                    except Exception:
                        pass
                st.rerun()
    else:
        with row[3]:
            bc = st.columns(2)
            # Sem atalho de aprovação na lista: "Abrir" é o único caminho
            # para aprovar (tela de detalhe → _aprovar_unidade).
            if bc[0].button("Abrir", key=f"open_{uid}_{mes_ref}", use_container_width=True):
                st.session_state.selected_unit = uid
                st.rerun()


# ═══════════════════════════════════════════════════════════════════════════════
# TELA DE DETALHE
# ═══════════════════════════════════════════════════════════════════════════════

def _tela_detalhe(mes_ref: str):
    uid = st.session_state.selected_unit

    try:
        u_base = get_unit(uid)
    except KeyError:
        st.error(f"Unidade '{uid}' não encontrada.")
        if st.button("← Voltar"):
            st.session_state.selected_unit = None
            st.rerun()
        return

    run = rm.load_run(mes_ref)
    resultados = st.session_state.get("resultados", {})
    fat_data = fat_parser.load(mes_ref)
    uid_map = fat_data.get("uid_map", {}) if fat_data else {}
    is_patio = u_base.get("tipo_calculo") == "PATIO_OPERACAO"

    # Carrega parâmetros vigentes (DB > YAML)
    u = get_unit_com_params(uid, mes_ref)

    # Restaura o rascunho de trabalho (ou limpa, se não houver, para cair no
    # valor vigente) antes de qualquer widget ser criado — ver item 1 da
    # sprint v1.1.1.
    if is_patio:
        _restaurar_rascunho("patio", mes_ref, _CHAVES_PATIO)
    else:
        _restaurar_rascunho(uid, mes_ref, _chaves_estado_unidade(uid, u))

    report_uids = _report_uids_of(uid)
    statuses = [run.get(r, {}).get("status", "pendente") for r in report_uids]
    status = _pior_status(statuses)

    # A página inteira (cabeçalho → raciocínio → decisão → histórico) vive num
    # único ritmo vertical compacto — transições de seção, não blocos soltos.
    with st.container(key="vd-detalhe-page", gap="xsmall"):
        # ── Cabeçalho da unidade: mesma identidade do Login/Dashboard ────────
        st.markdown(
            f'<img src="{_VALANDRO_LOGO_URI}" class="vd-brand-mark" alt="Valandro" />',
            unsafe_allow_html=True,
        )
        with st.container(key="vd-back-link"):
            if st.button("← Voltar à lista", key="btn_voltar"):
                st.session_state.selected_unit = None
                st.rerun()

        nome_exib = "Pátio — Operação" if is_patio else u["nome"]
        meta_parts = [_mes_label(mes_ref), _status_chip_html(status)]
        if u.get("contratante"):
            meta_parts.append(u["contratante"])
        meta_html = '<span class="vd-sep">·</span>'.join(meta_parts)
        st.markdown(
            f'<div class="vd-unit-name">{nome_exib}</div>'
            f'<div class="vd-unit-meta">{meta_html}</div>',
            unsafe_allow_html=True,
        )

        # Alerta de reajuste — nota inline, não banner genérico
        reajuste_mes = u.get("reajuste_mes")
        if reajuste_mes and int(mes_ref.split("-")[1]) == int(reajuste_mes):
            st.markdown(
                '<div class="vd-inline-note">Mês de reajuste contratual — verifique o novo '
                'Ponto de Equilíbrio antes de calcular.</div>',
                unsafe_allow_html=True,
            )

        st.divider()

        if is_patio:
            _detalhe_patio(uid, u, mes_ref, uid_map, resultados, run, status)
        else:
            _detalhe_simples(uid, u, mes_ref, uid_map, resultados, run, status)


# ─── detalhe: unidade simples ─────────────────────────────────────────────────

def _detalhe_simples(uid: str, u: dict, mes_ref: str,
                     uid_map: dict, resultados: dict, run: dict, status: str):
    """Estação de trabalho da operadora para uma unidade: leitura sequencial
    (dado importado → parâmetro → resultado) seguida da ação imediata
    (Calcular) e, só então, da decisão final (Gerar PDF / Aprovar / Reabrir).
    A próxima ação esperada é sempre a que carrega o peso visual primário —
    sem stepper ou assistente, só o botão certo ficando em destaque a cada
    etapa."""
    tc = u.get("tipo_calculo", "")
    fat_importado = uid_map.get(uid)
    params_ant = _params_anteriores(uid, mes_ref)
    params_atual = _get_params_competencia(uid, mes_ref)

    def _alterado(chave: str) -> bool:
        """True se o parâmetro mudou em relação à competência anterior."""
        ant = params_ant.get(chave)
        atu = params_atual.get(chave)
        if ant is None or atu is None:
            return False
        return abs(float(ant) - float(atu)) > 0.001

    def _diff_html(chave: str) -> str | None:
        """Comparação valor anterior → valor atual, exibida apenas quando o
        parâmetro mudou em relação à competência anterior. Substitui o antigo
        aviso de texto (não depende de mensagem de alerta isolada)."""
        if not _alterado(chave):
            return None
        ant, atu = params_ant.get(chave), params_atual.get(chave)
        return (
            f'<span class="vd-param-old">{_fmt(float(ant))}</span>'
            f'<span class="vd-param-arrow">→</span>'
            f'<span class="vd-param-new">{_fmt(float(atu))}</span>'
        )

    # ── Dados importados: só as evidências que existem, sem coluna vazia ─────
    evidencias = [("Faturamento", _fmt(fat_importado) if fat_importado else "—")]
    if tc in ("COM_ALIQUOTA_CUMUL", "PATIO_MANUTENCAO"):
        evidencias.append(("Saldo Acumulado", _fmt(get_saldo_acumulado(uid))))

    ev_total = 0.0
    if u.get("tipo_relatorio") == "com_eventos":
        ev = eventos_parser.load_uid(mes_ref, uid)
        if ev:
            ev_total = eventos_parser.get_total_competencia(ev, mes_ref)
            ev_mes = eventos_parser.get_eventos_competencia(ev, mes_ref)
            evidencias.append(("Eventos", f"{_fmt(ev_total)} · {len(ev_mes)} eventos"))
        else:
            evidencias.append(("Eventos", "Não carregados"))

    # Todo o raciocínio (dado → parâmetro → cálculo → resultado) vive num único
    # contêiner com ritmo vertical compacto — deve ler como uma continuidade,
    # não como blocos separados.
    with st.container(key="vd-fluxo-calculo", gap="xsmall"):
        st.markdown('<p class="section-title">Dados importados</p>', unsafe_allow_html=True)
        di_cols = st.columns(len(evidencias))
        for col, (lbl, val) in zip(di_cols, evidencias):
            col.metric(lbl, val)

        # Planilha de Eventos — só para unidades com tipo_relatorio ==
        # 'com_eventos' (FIERGS, ILP). Movida para dentro do fechamento da
        # própria unidade (refinamento pós-homologação Aucon) — antes
        # vivia agrupada na tela geral.
        if u.get("tipo_relatorio") == "com_eventos":
            _secao_eventos_unidade(mes_ref, u)

        # Correção IPCA (MW Tristeza em janeiro)
        if u.get("prejuizo_correcao_anual") and int(mes_ref.split("-")[1]) == 1:
            saldo_atual = get_saldo_acumulado(uid)
            if saldo_atual < 0:
                with st.expander(f"Correção anual IPCA — saldo: {_fmt(saldo_atual)}", expanded=True):
                    ipca_pct = st.number_input(
                        "IPCA do ano anterior (%)",
                        min_value=0.0, max_value=50.0, step=0.01, format="%.2f",
                        key=f"ipca_corr_{uid}",
                    )
                    if st.button("Aplicar correção", key=f"btn_ipca_{uid}", type="primary"):
                        novo = corrigir_saldo_anual(uid, ipca_pct / 100.0)
                        st.success(f"Saldo corrigido: {_fmt(novo)}")
                        st.rerun()

        # ── Parâmetros: leitura sequencial, alterações comparadas inline ─────
        st.markdown('<p class="section-title">Parâmetros</p>', unsafe_allow_html=True)
        fat, pe_override, custos_extras = _inputs_parametros(
            uid, u, mes_ref, fat_importado, _diff_html
        )
        if ev_total > 0:
            custos_extras["custos_eventos"] = ev_total

        # ── Ação imediata: Calcular, logo após o último parâmetro ────────────
        unit_run = rm.get_unit_run(mes_ref, uid)
        _acao_calcular(mes_ref, uid, u, fat, pe_override, custos_extras)

        # ── Resultado: memória de cálculo — mesma estrutura já utilizada ─────
        st.markdown('<p class="section-title">Resultado</p>', unsafe_allow_html=True)
        r = resultados.get((uid, mes_ref)) or rm.load_resultado_from_db(mes_ref, uid)
        if r is None:
            st.info("Preencha os parâmetros acima e clique em **Calcular**.")
        else:
            _mostrar_resultado_unit(r)

    # ── Barra de decisão final ────────────────────────────────────────────────
    st.divider()
    _barra_decisao_final(mes_ref, uid, u, r, resultados, unit_run, fat, pe_override, custos_extras)

    # ── Histórico ──────────────────────────────────────────────────────────────
    st.divider()
    _secao_historico_unificada(uid, unit_run)


def _inputs_parametros(uid: str, u: dict, mes_ref: str,
                        fat_importado: float | None,
                        _diff_html) -> tuple[float, float | None, dict]:
    tc = u.get("tipo_calculo", "")
    custos_extras: dict = {}

    # Faturamento (+ Faturamento Carregadores ou Receita de Selos, quando
    # aplicável, na mesma linha — melhor aproveitamento horizontal, sem criar
    # uma segunda coluna macro)
    tem_fat_car = bool(u.get("tem_faturamento_carregadores"))
    tem_selos = bool(u.get("tem_receita_selos"))
    fat_val = st.session_state.get(
        f"fat_{uid}",
        st.session_state.get("faturamentos", {}).get(uid, fat_importado or 0.0),
    )
    f1, f2 = st.columns(2) if (tem_fat_car or tem_selos) else (st.container(), None)
    with f1:
        fat = st.number_input(
            "Faturamento (R$)",
            min_value=0.0, step=100.0, format="%.2f",
            value=float(fat_val), key=f"fat_{uid}",
        )

    # Atualização individual via Aucon — discreta, só aparece quando a
    # unidade tem código de filial configurado (unidades sem integração
    # ficam totalmente fora deste bloco). Mesma regra/serviço do lote da
    # tela geral (_importar_faturamento_aucon) — nunca duas implementações.
    if not get_aucon_codigo_filial(uid):
        # Sem código de filial cadastrado: informação discreta (caption, não
        # warning/error — várias unidades legitimamente não usam Aucon), sem
        # botão de atualização, e o preenchimento manual segue livre. Não
        # confundir com "Aucon consultado e retornou R$ 0,00" (esse caso tem
        # código, botão e _aucon_meta no rascunho).
        st.caption("ⓘ Aucon não configurado — código da filial não cadastrado.")
    else:
        meta_aucon = _ler_meta_aucon(uid, mes_ref)
        cap_col, btn_col = st.columns([3, 1])
        with cap_col:
            if meta_aucon:
                st.caption(f"Atualizado via Aucon em {_ts(meta_aucon['importado_em'])}")
            else:
                st.caption("Ainda não importado via Aucon.")
        with btn_col:
            if st.button("Atualizar faturamento", key=f"aucon_refresh_{uid}",
                         use_container_width=True):
                try:
                    status, detalhe = _importar_faturamento_aucon(uid, mes_ref, u)
                except aucon_client.AuconAuthError as e:
                    status, detalhe = "erro", {"mensagem": f"Falha de autenticação na Aucon: {e}"}
                if status == "conflito":
                    st.session_state[f"_aucon_conflito_{uid}"] = detalhe
                else:
                    st.session_state[f"_aucon_conflito_{uid}"] = None
                    if status == "erro":
                        st.session_state[f"_aucon_erro_{uid}"] = detalhe["mensagem"]
                    else:
                        st.session_state[f"_aucon_erro_{uid}"] = None
                st.rerun()

        erro_aucon = st.session_state.get(f"_aucon_erro_{uid}")
        if erro_aucon:
            st.error(f"Falha ao atualizar via Aucon: {erro_aucon}")

        conflito = st.session_state.get(f"_aucon_conflito_{uid}")
        if conflito:
            st.warning(
                f"O faturamento foi editado manualmente depois da última importação "
                f"(atual R$ {conflito['valor_atual']:,.2f}). A Aucon agora retorna "
                f"R$ {conflito['valor_novo']:,.2f} (importação anterior: "
                f"R$ {conflito['valor_importado_anterior']:,.2f}). Sobrescrever?"
            )
            cc1, cc2 = st.columns(2)
            with cc1:
                if st.button("Manter valor atual", key=f"aucon_manter_{uid}",
                             use_container_width=True):
                    st.session_state[f"_aucon_conflito_{uid}"] = None
                    st.rerun()
            with cc2:
                if st.button("Sobrescrever com valor Aucon", key=f"aucon_forcar_{uid}",
                             type="primary", use_container_width=True):
                    _importar_faturamento_aucon(uid, mes_ref, u, forcar=True)
                    st.session_state[f"_aucon_conflito_{uid}"] = None
                    st.rerun()

    if tem_fat_car:
        with f2:
            fat_car = st.number_input(
                "Faturamento Carregadores (R$)",
                min_value=0.0, step=100.0, format="%.2f",
                value=float(st.session_state.get(f"fat_car_{uid}", 0.0)),
                key=f"fat_car_{uid}",
            )
            if fat_car > 0:
                custos_extras["fat_carregadores"] = fat_car
    elif tem_selos:
        with f2:
            # Fiergs: soma-se ao faturamento antes do restante do cálculo —
            # a memória de cálculo mostra a composição explícita, nunca soma
            # silenciosamente (item 3 da sprint v1.1.1).
            receita_selos = st.number_input(
                "Receita de Selos (R$)",
                min_value=0.0, step=100.0, format="%.2f",
                value=float(st.session_state.get(f"selos_{uid}", 0.0)),
                key=f"selos_{uid}",
            )
            if receita_selos > 0:
                custos_extras["receita_selos"] = receita_selos

    # Ponto de Equilíbrio (+ Base Cálculo Taxa de Cobrança, quando ambos
    # existem, na mesma linha)
    pe_default = float(u.get("ponto_equilibrio", 0.0))
    has_pe = (pe_default > 0 or tc in (
        "COM_ALIQUOTA", "COM_ALIQUOTA_CUMUL", "COM_ALIQUOTA_SPLIT",
        "COM_FAIXAS", "PERCENTUAL_SIMPLES", "COM_ALIQUOTA_REPASSE_DUPLO",
    )) and tc != "PATIO_MANUTENCAO"
    tem_base_tc = bool(u.get("tem_base_taxa_cobranca"))
    pe_override = None

    if has_pe and tem_base_tc:
        p_cols = st.columns(2)
    elif has_pe or tem_base_tc:
        p_cols = [st.container()]
    else:
        p_cols = []

    p_idx = 0
    if has_pe:
        with p_cols[p_idx]:
            pe_override = st.number_input(
                "Ponto de Equilíbrio (R$)",
                min_value=0.0, step=100.0, format="%.2f",
                value=float(st.session_state.get(f"pe_{uid}", pe_default)),
                key=f"pe_{uid}",
            )
            diff = _diff_html("ponto_equilibrio")
            if diff:
                st.markdown(f'<div class="vd-param-diff">{diff}</div>', unsafe_allow_html=True)
        p_idx += 1
    if tem_base_tc:
        with p_cols[p_idx]:
            base_tc = st.number_input(
                f"Base Cálculo Taxa Cobrança (R$)",
                min_value=0.0, step=100.0, format="%.2f",
                value=float(st.session_state.get(f"base_tc_{uid}", fat_importado or 0.0)),
                key=f"base_tc_{uid}",
                help=f"Aplica-se {u.get('taxa_cobranca', 0)*100:.1f}%",
            )
            custos_extras["base_calculo_taxa_cobranca"] = base_tc

    # Despesas Fixas (RESULTADO_SPLIT — Medcenter, Viva Open Mall) — editável
    # por competência, com o valor vigente em cfg como padrão. Conceito
    # distinto de Ponto de Equilíbrio: não usar esse nome aqui.
    if tc == "RESULTADO_SPLIT":
        despesas_fixas_default = float(u.get("despesas_fixas", 0.0))
        despesas_fixas_val = st.number_input(
            "Despesas Fixas (R$)",
            min_value=0.0, step=100.0, format="%.2f",
            value=float(st.session_state.get(f"despesas_fixas_{uid}", despesas_fixas_default)),
            key=f"despesas_fixas_{uid}",
        )
        custos_extras["despesas_fixas"] = despesas_fixas_val
        diff = _diff_html("despesas_fixas")
        if diff:
            st.markdown(f'<div class="vd-param-diff">{diff}</div>', unsafe_allow_html=True)

    # Custos mensais e variáveis (rubricas dinâmicas, v1.2.0) — nomes e
    # quantidade vêm de app.rubricas.normalizar_rubricas, que já resolve
    # tanto o dict legado (nome técnico == rótulo) quanto a lista nova
    # (id técnico + nome editável). O widget é sempre chaveado por `id`
    # (estável), nunca por `nome` — evita qualquer ambiguidade caso duas
    # rubricas acabem com o mesmo nome de exibição.
    itens_custos_mensais = normalizar_rubricas(u.get("custos_mensais"))
    if itens_custos_mensais:
        st.caption("**Custos mensais:**")
        n = min(4, len(itens_custos_mensais))
        cc = st.columns(n)
        for i, item in enumerate(itens_custos_mensais):
            chave_db = f"custos_mensais.{item.id}"
            with cc[i % n]:
                val = st.number_input(
                    f"{item.nome} (R$)",
                    min_value=0.0, step=10.0, format="%.2f",
                    value=float(st.session_state.get(f"custo_{uid}_{item.id}", item.valor)),
                    key=f"custo_{uid}_{item.id}",
                )
                diff = _diff_html(chave_db)
                if diff:
                    st.markdown(f'<div class="vd-param-diff">{diff}</div>', unsafe_allow_html=True)
                custos_extras[item.id] = val

    itens_custos_variaveis = _itens_custos_variaveis(u)
    if itens_custos_variaveis:
        st.caption("**Custos variáveis:**")
        n = min(4, len(itens_custos_variaveis))
        cv = st.columns(n)
        for i, item in enumerate(itens_custos_variaveis):
            chave_db = f"custos_variaveis.{item.id}"
            mensal_nao_vigente = _e_rubrica_mensal_nao_vigente(tc, item.id)
            if f"cv_{uid}_{item.id}" in st.session_state:
                default = st.session_state[f"cv_{uid}_{item.id}"]
            elif mensal_nao_vigente:
                # Rubrica mensal (Investimentos/Outras Despesas): o default
                # é o que já foi lançado NESTA competência, não o vigente
                # (que deixou de ser atualizado a cada aprovação — ver
                # _RUBRICAS_MENSAIS_NAO_VIGENCIA). Sem lançamento ainda
                # (mês novo, nada digitado), cai para 0 — nunca herda o
                # valor de outro mês.
                default = _valor_ja_lancado(uid, mes_ref, item.id)
                if default is None:
                    default = 0.0
            else:
                default = item.valor
            with cv[i % n]:
                val = st.number_input(
                    f"{item.nome} (R$)",
                    min_value=0.0, step=10.0, format="%.2f",
                    value=float(default),
                    key=f"cv_{uid}_{item.id}",
                )
                if not mensal_nao_vigente:
                    diff = _diff_html(chave_db)
                    if diff:
                        st.markdown(f'<div class="vd-param-diff">{diff}</div>', unsafe_allow_html=True)
                custos_extras[item.id] = val

    # Direito de Uso (COM_ALIQUOTA_CUMUL_DU — caso-piloto Nilo Square):
    # receita mensal + 4 grupos de rubricas assinadas, todos não-vigência
    # (mesmo princípio de investimentos/outras_despesas, generalizado).
    # custos_extras aqui é ANINHADO por grupo (não achatado como
    # custos_mensais/custos_variaveis acima) — evita colisão de id entre
    # tabelas independentes; só app.calculators.cumul_du interpreta essas
    # chaves, nenhum outro calculator é afetado.
    if tc == "COM_ALIQUOTA_CUMUL_DU":
        st.caption("**Direito de Uso:**")
        key_du = f"receita_du_{uid}"
        if key_du in st.session_state:
            default_du = st.session_state[key_du]
        else:
            default_du = _valor_ja_lancado(uid, mes_ref, "receita_ressarcimento_du")
            if default_du is None:
                # Sugestão da competência anterior mais recente — faltava
                # aqui (só existia para as 4 rubricas dinâmicas); é o mesmo
                # campo citado no relato real da Nilo Square.
                default_du = _valor_escalar_du_sugerido(uid, mes_ref, "receita_ressarcimento_du")
            if default_du is None:
                default_du = 0.0
        receita_du = _input_du_mensal(
            "Recebimento de Direitos de Uso (R$)", key_du, default_du,
        )
        custos_extras["receita_ressarcimento_du"] = receita_du
        for grupo in ("despesas_ressarcimento_du", "despesas_rateio_du",
                      "despesas_operacao", "despesas_pos_resultado"):
            custos_extras[grupo] = _inputs_rubricas_du(uid, mes_ref, grupo, u.get(grupo))

    # Rascunho de trabalho: persiste o estado atual de todos os campos acima
    # a cada rerender — ou seja, a cada alteração feita pela operadora.
    _salvar_rascunho(uid, mes_ref, _chaves_estado_unidade(uid, u))

    return fat, pe_override, custos_extras


def _faturamento_nao_informado(u: dict, fat: float) -> bool:
    """Regra de "faturamento não informado" do Fechamento: 0,00 conta como não
    informado para todos os modelos — EXCETO ALUGUEL_FIXO_FAIXA_FATURAMENTO,
    em que faturamento zero é um mês válido (o aluguel mínimo é devido mesmo
    assim). Para os demais modelos o comportamento é exatamente o de sempre."""
    if u.get("tipo_calculo") == "ALUGUEL_FIXO_FAIXA_FATURAMENTO":
        return fat < 0
    return fat <= 0


def _acao_calcular(mes_ref: str, uid: str, u: dict,
                    fat: float, pe_override: float | None, custos_extras: dict):
    """Ação de rotina, posicionada logo após o último parâmetro — reduz a
    distância entre preencher e calcular. Mesma lógica de app.engine.calcular
    já existente; nenhuma regra de cálculo foi alterada. Só popula o cache de
    sessão (para exibir o resultado e para "Gerar PDF") — a aprovação
    (`_aprovar_unidade`) nunca lê este cache, sempre recalcula na hora.

    "Calcular" é sempre a ação primária do Fechamento (mesmo depois do
    primeiro cálculo — o operador volta a clicar nela toda vez que muda um
    parâmetro), não só quando a competência ainda está pendente/reaberta:
    antes disso, o botão ficava "secondary" (visualmente apagado) assim que
    o status avançava, mesmo continuando sendo a ação mais usada da tela.
    Melhoria genérica de destaque — nenhum comportamento de clique mudou."""
    c1, _ = st.columns([1, 2])
    with c1:
        if st.button("Calcular", key=f"act_calc_{uid}", use_container_width=True,
                     type="primary"):
            if _faturamento_nao_informado(u, fat):
                st.error("Informe o faturamento.")
            else:
                try:
                    resultado = calcular(uid, mes_ref, fat,
                                         custos_extras=custos_extras or None,
                                         pe_override=pe_override)
                    _salvar_resultado_session(uid, mes_ref, fat, resultado)
                    st.rerun()
                except Exception as e:
                    st.error(f"Erro: {e}")


class ErroPosAprovacao(Exception):
    """Levantada por `_aprovar_unidade` quando o lançamento já foi calculado,
    salvo como aprovado e teve seu rascunho limpo, mas um passo POSTERIOR
    (geração de PDF, gravação de parâmetros vigentes, ou marcar o workflow
    como aprovado) falhou. O chamador NUNCA deve interpretar isto como "nada
    foi salvo" — precisa reportar o erro (nunca mascarar), mas o lançamento
    e a limpeza do rascunho já aconteceram e não são desfeitos."""


def _aprovar_unidade(uid: str, mes_ref: str, u: dict, fat: float,
                      pe_override: float | None, custos_extras: dict) -> ResultadoUnidade:
    """Aprovação completa de uma competência — homologação set/2026 (Viva
    Trindade): antes, "Aprovar" reaproveitava `st.session_state.resultados`
    (cache da sessão, sem filtro de competência) ou o último `lancamentos`
    salvo, sem NUNCA recalcular — então, se uma competência ANTERIOR fosse
    reprocessada depois (mudando sua saída de prejuízo acumulado), a
    competência seguinte, se reaprovada sem um "Calcular" manual antes,
    persistia com uma entrada (`get_saldo_entrada`) já desatualizada. Isso
    quebrou a cadeia de julho→agosto da Viva Trindade em produção.

    Agora "Aprovar" SEMPRE chama `app.engine.calcular` aqui, na hora —
    nunca lê `resultados`/`rm.load_resultado_from_db` para decidir o que
    persistir. `get_saldo_entrada` (chamado dentro de `calcular`) portanto
    sempre reflete o estado mais atual da cadeia no momento exato da
    aprovação. Nenhuma fórmula financeira foi alterada — só o MOMENTO em
    que `calcular` é invocado.

    Uma vez que `salvar_lancamento` tenha sucesso, `limpar_rascunho_unidade`
    roda IMEDIATAMENTE — antes de PDF/parâmetros/status, e independente do
    sucesso deles. Antes, a limpeza só acontecia no fim de todo o bloco:
    uma falha na geração do PDF (WeasyPrint é frágil) deixava o lançamento
    já aprovado no banco, mas o rascunho daquela competência sobrevivia —
    contaminando uma reabertura futura com dado obsoleto. PDF/parâmetros/
    status continuam sendo reportados como erro de verdade (via
    ErroPosAprovacao) — nunca mascarados; só não desfazem o que já foi
    persistido.

    Integração Aucon/eCloud (v1.3.0): se houve uma importação Aucon nesta
    competência E o faturamento aprovado agora é, ao centavo, o mesmo
    valor que ela retornou, a metadata (`_ler_meta_aucon`, ainda no
    rascunho neste ponto — antes de `limpar_rascunho_unidade` abaixo) é
    transportada para `resultado.extras["origem_faturamento"]`, que
    sobrevive à aprovação dentro de `lancamentos.resultado_json` (mesmo
    mecanismo já usado por taxa_cobranca/prejuízo acumulado — nenhuma
    tabela ou coluna nova). Se o operador alterou o faturamento
    manualmente depois da importação, o valor aprovado diverge do último
    valor importado e esta marca NUNCA é escrita — não registrar uma
    origem Aucon falsa para um número que, de fato, foi editado à mão."""
    r_atual = calcular(uid, mes_ref, fat, custos_extras=custos_extras or None, pe_override=pe_override)

    meta_aucon = _ler_meta_aucon(uid, mes_ref)
    if meta_aucon and abs(fat - float(meta_aucon["valor_importado"])) < 0.005:
        # Alguns calculators (ex. PERCENTUAL_SIMPLES/COM_ALIQUOTA em
        # app.calculators.base) devolvem extras=None quando não há nada a
        # reportar — nunca assumir que já é um dict.
        if r_atual.extras is None:
            r_atual.extras = {}
        r_atual.extras["origem_faturamento"] = {
            "fonte": "aucon",
            "codigo_filial": meta_aucon["codigo_filial_usado"],
            "valor_importado": meta_aucon["valor_importado"],
            "importado_em": meta_aucon["importado_em"],
            "bruto": meta_aucon["bruto"],
            "cancelados": meta_aucon["cancelados"],
        }

    r_atual.status = "aprovado"
    r_atual.mes_referencia = mes_ref
    salvar_lancamento(r_atual)

    limpar_rascunho_unidade(uid, mes_ref)

    try:
        rm.generate_report(mes_ref, uid, r_atual)
        params = _coletar_params_usados(uid, u, pe_override, custos_extras or {})
        if params:
            salvar_parametros(uid, mes_ref, params, alterado_por="aprovacao")
        rm.mark_approved(mes_ref, uid)
    except Exception as e:
        rm.mark_error(mes_ref, uid, str(e))
        raise ErroPosAprovacao(str(e)) from e

    return r_atual


def _barra_decisao_final(mes_ref: str, uid: str, u: dict, r, resultados: dict, unit_run: dict,
                          fat: float, pe_override: float | None, custos_extras: dict):
    """Gerar PDF / Baixar PDF / Aprovar / Reabrir. Aprovar só recebe peso
    visual de ação primária quando já existe um resultado calculado (r);
    Reabrir, por desfazer uma aprovação, recebe tratamento visual distinto
    de uma ação sem risco como Baixar PDF. A regra de aprovação em si vive
    em `_aprovar_unidade` — sempre recalcula na hora, nunca reaproveita
    cache de sessão ou o último lançamento salvo (ver sua docstring)."""
    status = unit_run["status"]

    # Uma única ferramenta de trabalho — não três caixas independentes.
    with st.container(key="vd-decisao-final"):
        ac1, ac2, ac3, ac4 = st.columns(4)

        # Gerar PDF — só RENDERIZA o que já existe (cache desta competência
        # ou o último lançamento salvo); nunca aprova nem recalcula a cadeia.
        with ac1:
            aprovado = status == "aprovado"
            if st.button("Regenerar PDF" if aprovado else "Gerar PDF",
                         key=f"act_pdf_{uid}", use_container_width=True):
                if aprovado:
                    # Competência APROVADA: regenera só a partir do lançamento
                    # aprovado persistido — nunca de um "Calcular" da sessão —,
                    # preservando status e data de aprovação, e arquivando o PDF
                    # anterior em "Versões". Falha: nada é alterado (nem mark_error).
                    regenerado = False
                    try:
                        rm.regenerar_pdf_aprovado(mes_ref, uid)
                        regenerado = True
                    except Exception as e:
                        st.error(f"Não foi possível regenerar o PDF — a aprovação e o PDF vigente "
                                 f"foram preservados. Detalhe: {e}")
                    if regenerado:
                        st.success("PDF regenerado a partir do lançamento aprovado.")
                        st.rerun()
                else:
                    r_atual = resultados.get((uid, mes_ref)) or rm.load_resultado_from_db(mes_ref, uid)
                    if r_atual is None:
                        st.error("Calcule antes de gerar o PDF.")
                    else:
                        try:
                            rm.generate_report(mes_ref, uid, r_atual)
                            st.success("PDF gerado.")
                            st.rerun()
                        except Exception as e:
                            rm.mark_error(mes_ref, uid, str(e))
                            st.error(f"Erro: {e}")

        # Baixar PDF (se existir)
        with ac2:
            pdf_path = unit_run.get("pdf_path")
            if pdf_path and Path(pdf_path).exists():
                with open(pdf_path, "rb") as f:
                    st.download_button(
                        "Baixar PDF", data=f,
                        file_name=Path(pdf_path).name,
                        mime="application/pdf",
                        key=f"act_dl_{uid}",
                        use_container_width=True,
                    )

        # Aprovar (recalcula + salva + parâmetros + aprovação + volta)
        with ac3:
            if status in ("pendente", "gerado", "revisado", "reaberto", "erro"):
                if st.button("Aprovar", key=f"act_apr_{uid}",
                             type="primary" if r is not None else "secondary",
                             use_container_width=True):
                    if _faturamento_nao_informado(u, fat):
                        st.error("Informe o faturamento antes de aprovar.")
                    else:
                        try:
                            r_atual = _aprovar_unidade(uid, mes_ref, u, fat, pe_override, custos_extras)
                        except ErroPosAprovacao as e:
                            st.error(f"Lançamento aprovado e salvo, mas houve um erro depois: {e}")
                        except Exception as e:
                            rm.mark_error(mes_ref, uid, str(e))
                            st.error(f"Erro na aprovação: {e}")
                        else:
                            _salvar_resultado_session(uid, mes_ref, fat, r_atual)
                            st.session_state.selected_unit = None
                            st.rerun()

        # Reabrir — desfaz uma aprovação: tratamento visual distinto
        with ac4:
            if status == "aprovado":
                with st.container(key="vd-danger-action"):
                    if st.button("Reabrir", key=f"act_reab_{uid}", use_container_width=True):
                        try:
                            rm.reopen(mes_ref, uid)
                            st.rerun()
                        except Exception as e:
                            st.error(str(e))

    # PDF auxiliar de Direito de Uso — refinamento pós-homologação Aucon.
    # Ação discreta, separada da barra principal (não é um artefato formal
    # de fechamento, não entra no workflow gerado/revisado/aprovado — só
    # gera e serve bytes na hora, via render_html/export_pdf diretamente,
    # sem tocar run_manager/status.json). Condicionado por tipo_calculo,
    # não por id de unidade — vale para Nilo Square e qualquer futura
    # unidade nesse modelo.
    if u.get("tipo_calculo") == "COM_ALIQUOTA_CUMUL_DU":
        # Competência aprovada: o PDF auxiliar usa SÓ o lançamento aprovado
        # persistido (nunca um "Calcular" temporário da sessão) e não semeia
        # parâmetros. Demais status: comportamento de sempre.
        du_aprovado = status == "aprovado"
        r_du = (rm.load_resultado_aprovado(mes_ref, uid) if du_aprovado
                else resultados.get((uid, mes_ref)) or rm.load_resultado_from_db(mes_ref, uid))
        if r_du is not None:
            from app.reporter import build_report_data_du
            from app.renderer import render_html, export_pdf
            dcol, _ = st.columns([1, 3])
            with dcol:
                if st.button("PDF Direito de Uso", key=f"act_pdf_du_{uid}", use_container_width=True):
                    report_du = build_report_data_du(r_du, mes_ref, somente_leitura=du_aprovado)
                    html_du = render_html(report_du)
                    nome_du = f"{mes_ref}_{uid}_direito_de_uso.pdf"
                    caminho_du = export_pdf(html_du, nome_du)
                    with open(caminho_du, "rb") as f:
                        st.session_state[f"_pdf_du_bytes_{uid}"] = f.read()
                    st.session_state[f"_pdf_du_nome_{uid}"] = nome_du
                if st.session_state.get(f"_pdf_du_bytes_{uid}"):
                    st.download_button(
                        "Baixar PDF Direito de Uso",
                        data=st.session_state[f"_pdf_du_bytes_{uid}"],
                        file_name=st.session_state[f"_pdf_du_nome_{uid}"],
                        mime="application/pdf",
                        key=f"act_dl_du_{uid}",
                        use_container_width=True,
                    )


# ─── histórico da unidade ─────────────────────────────────────────────────────

def _secao_historico_unificada(uid: str, unit_run: dict):
    """Histórico da unidade em um único ponto da página, com dois sub-blocos
    sem ambiguidade de nome: versões desta competência e competências
    anteriores. Dados e lógica de ambos são exatamente os já existentes —
    apenas reunidos visualmente."""
    import pandas as pd

    with st.expander("Histórico", expanded=False, key=f"vd-expander-hist-{uid}"):
        # ── Versões desta competência (workflow: gerar/revisar/aprovar) ─────
        st.markdown('<p class="vd-hist-sub">Versões desta competência</p>', unsafe_allow_html=True)
        tc1, tc2, tc3 = st.columns(3)
        tc1.caption(f"Gerado: {_ts(unit_run.get('last_generated_at'))}")
        tc2.caption(f"Revisado: {_ts(unit_run.get('last_reviewed_at'))}")
        tc3.caption(f"Aprovado: {_ts(unit_run.get('last_approved_at'))}")
        versions = unit_run.get("versions", [])
        if versions:
            for v in reversed(versions):
                vc1, vc2, vc3 = st.columns([1, 3, 1])
                vc1.caption(f"v{v['version']}")
                vc2.caption(f"{_ts(v['created_at'])} — {v['status_at_time']}")
                vp = v.get("pdf_path", "")
                if vp and Path(vp).exists():
                    with open(vp, "rb") as f:
                        vc3.download_button("PDF", data=f, file_name=Path(vp).name,
                                            mime="application/pdf",
                                            key=f"dl_v{v['version']}_{uid}",
                                            use_container_width=True)
        else:
            st.caption("Nenhuma versão gerada ainda nesta competência.")

        # ── Competências anteriores (DRE por mês) ───────────────────────────
        lancamentos = _get_historico_lancamentos(uid)
        sub_label = (
            f"Competências anteriores ({len(lancamentos)})" if lancamentos
            else "Competências anteriores"
        )
        st.markdown(f'<p class="vd-hist-sub">{sub_label}</p>', unsafe_allow_html=True)
        if not lancamentos:
            st.caption("Nenhum fechamento registrado ainda.")
            return

        # Monta DRE na mesma ordem de _mostrar_resultado_unit — mesma lógica
        # de sempre, sem alteração de linhas ou ordem.
        def _v(l, key):
            v = l.get(key)
            return _fmt(v) if isinstance(v, (int, float)) else "—"

        try:
            eh_split = get_unit(uid).get("tipo_calculo") == "RESULTADO_SPLIT"
        except Exception:
            eh_split = False
        resolver_split = split_repasse.PercentualContratante(uid) if eh_split else None

        def _build_dre_rows(lancamentos):
            linhas = []  # list of (label, key_or_fn)

            # Receita Bruta / Subtotal (se houver impostos)
            tem_subtotal = any(
                l.get("subtotal") and l.get("subtotal") != l.get("faturamento")
                for l in lancamentos
            )
            if tem_subtotal:
                linhas.append(("Receita Bruta",         lambda l: _v(l, "faturamento")))
                linhas.append(("(-) Impostos / ISS",    lambda l: _fmt(
                    (l.get("faturamento") or 0) - (l.get("subtotal") or 0)
                    if isinstance(l.get("faturamento"), (int, float))
                       and isinstance(l.get("subtotal"), (int, float))
                    else None
                )))
                linhas.append(("Subtotal",               lambda l: _v(l, "subtotal")))
            else:
                linhas.append(("Faturamento",            lambda l: _v(l, "faturamento")))

            # Ponto de Equilíbrio
            tem_pe = any(l.get("ponto_equilibrio") for l in lancamentos)
            if tem_pe:
                linhas.append(("(-) Ponto de Equilíbrio", lambda l: _v(l, "ponto_equilibrio")))

            # Custos — em ordem de aparição no primeiro lançamento que os tenha
            custos_keys: list[str] = []
            for l in lancamentos:
                for k in (l.get("custos") or {}):
                    if k not in custos_keys:
                        custos_keys.append(k)
            for k in custos_keys:
                label = f"(-) {_custo_label(k)}"
                k_cap = k  # capture
                linhas.append((label, lambda l, kk=k_cap: _fmt(
                    (l.get("custos") or {}).get(kk)
                )))

            # Outras Despesas — dedução ANTES do Resultado (mesma posição e
            # mesma condição de _mostrar_resultado_unit/PDF, via
            # _valor_outras_despesas). Só aparece se algum lançamento do
            # período efetivamente usou essa rubrica.
            tem_outras_despesas = any(
                _valor_outras_despesas(l.get("extras")) is not None for l in lancamentos
            )
            if tem_outras_despesas:
                linhas.append(("(-) Outras Despesas",
                                lambda l: _fmt(_valor_outras_despesas(l.get("extras")))))

            # Resultado e aluguel. ALUGUEL_FIXO_FAIXA_FATURAMENTO não tem
            # "Resultado da Operação": a linha some quando TODOS os
            # lançamentos exibidos são desse modelo (orientado a dado).
            sem_resultado = bool(lancamentos) and all(
                "faixa_aplicada" in (l.get("extras") or {}) for l in lancamentos
            )
            if not sem_resultado:
                linhas.append(("Resultado",               lambda l: _v(l, "resultado")))

            # Investimentos — dedução DEPOIS do Resultado, antes do repasse,
            # só quando não há saldo_a_pagar (regime pós-repasse antigo, já
            # refletido no próprio Aluguel/Repasse). Mesma condição do PDF,
            # via _valor_investimentos.
            tem_investimentos = any(
                _valor_investimentos(l.get("extras")) is not None for l in lancamentos
            )
            if tem_investimentos:
                linhas.append(("(-) Investimentos",
                                lambda l: _fmt(_valor_investimentos(l.get("extras")))))
            # Quitação de Prejuízo Acumulado — só aparece se algum lançamento
            # do período a aplicou (mesma condição do PDF).
            if any(_valor_quitacao_aplicada(l.get("extras")) is not None for l in lancamentos):
                linhas.append(("(+) Quitação de Prejuízo Acumulado",
                                lambda l: _fmt(_valor_quitacao_aplicada(l.get("extras")))))
            # PATIO_MANUTENCAO não tem conceito de repasse — aluguel_calculado
            # é só um valor técnico (= resultado) nessa calculadora, nunca um
            # repasse real (ver app.calculators.patio_manutencao e a mesma
            # exclusão já feita em _mostrar_resultado_unit).
            if uid == "patio_manutencao":
                pass
            elif eh_split:
                # RESULTADO_SPLIT: aluguel_calculado é o SALDO A PAGAR — não
                # é "repasse". Mostra repasse ao contratante, parcela fixa e
                # saldo separados, pela mesma regra de leitura do PDF
                # (app.split_repasse). Meses sem `extras` (histórico
                # restaurado) são reconstruídos; a linha de origem informa
                # isso. A parcela fixa exibida nesses meses é DERIVADA
                # (repasse - saldo) — um valor fora do padrão dos vizinhos
                # fica visível aqui para conferência, sem alerta automático.
                def _vs(l):
                    return split_repasse.valores_split(l, resolver_split)

                linhas.append((split_repasse.ROTULO_REPASSE, lambda l: _fmt(_vs(l).repasse)))
                linhas.append((f"(-) {split_repasse.ROTULO_PARCELA}",
                               lambda l: _fmt(None if _vs(l).parcela is None else -_vs(l).parcela)))
                linhas.append((split_repasse.ROTULO_SALDO, lambda l: _fmt(_vs(l).saldo)))
                linhas.append(("Origem do repasse", lambda l: _vs(l).origem))
            else:
                linhas.append(("Aluguel/Repasse",     lambda l: _v(l, "aluguel_calculado")))

            return linhas

        dre_linhas = _build_dre_rows(lancamentos)

        # Colunas do mais recente para o mais antigo (uso operacional) — só a
        # ordem de exibição muda; _build_dre_rows acima continua decidindo
        # quais linhas/custos aparecem a partir da ordem cronológica original.
        lancamentos_recente_primeiro = list(reversed(lancamentos))

        rows = []
        for label, fn in dre_linhas:
            row = {"Indicador": label}
            for l in lancamentos_recente_primeiro:
                row[_mes_label(l["mes_ref"])] = fn(l)
            rows.append(row)

        df = pd.DataFrame(rows).set_index("Indicador")
        st.dataframe(df, use_container_width=True)

        # Exportar CSV
        csv = df.to_csv().encode("utf-8")
        st.download_button(
            "Exportar CSV",
            data=csv,
            file_name=f"historico_{uid}.csv",
            mime="text/csv",
            key=f"csv_hist_{uid}",
            use_container_width=True,
        )


# ─── detalhe: pátio ──────────────────────────────────────────────────────────

def _detalhe_patio(uid: str, u: dict, mes_ref: str,
                   uid_map: dict, resultados: dict, run: dict, status: str):
    fat_importado = uid_map.get("patio")

    st.markdown('<p class="section-title">Dados Importados</p>', unsafe_allow_html=True)
    st.metric("Faturamento Total (Planilha)", _fmt(fat_importado) if fat_importado else "—")
    st.divider()

    # Fluxo sequencial em largura total — igual às demais unidades
    # (Parâmetros → Resultado, um abaixo do outro, sem dividir a página em
    # colunas fixas). A memória de cálculo de cada contratante usa exatamente
    # a mesma função e a mesma largura que qualquer outra unidade.
    st.markdown('<p class="section-title">Parâmetros</p>', unsafe_allow_html=True)

    fat_val = st.session_state.get(
        "fat_patio",
        st.session_state.get("faturamentos", {}).get("patio", fat_importado or 0.0),
    )
    fat = st.number_input("Faturamento total (R$)", min_value=0.0, step=100.0,
                           format="%.2f", value=float(fat_val), key="fat_patio")

    st.caption("**Outros Serviços**")
    c1, c2, c3 = st.columns(3)
    midia = c1.number_input("Mídias", min_value=0.0, step=100.0, format="%.2f", key="fp_midia")
    eq    = c2.number_input("Equip.", min_value=0.0, step=100.0, format="%.2f", key="fp_eq")
    lona  = c3.number_input("Lona",   min_value=0.0, step=100.0, format="%.2f", key="fp_lona")

    st.caption("**Carregadores**")
    c1, c2, c3, c4 = st.columns(4)
    rec_car   = c1.number_input("Receita",    min_value=0.0, step=100.0, format="%.2f", key="fp_rec_car")
    en        = c2.number_input("Energia",    min_value=0.0, step=10.0,  format="%.2f", key="fp_energia")
    inv_car   = c3.number_input("Investim.",  min_value=0.0, step=100.0, format="%.2f", key="fp_inv_car")
    saldo_car = c4.number_input("Saldo ant.", step=100.0, format="%.2f",               key="fp_saldo_car")

    # Ponto de Equilíbrio de cada split — vigente em mes_ref (DB, se já
    # tiver sido salvo para esta ou uma competência anterior aberta; YAML
    # como base). Lido de get_unit_com_params, não do YAML puro, para que
    # o campo sempre mostre o valor efetivamente em vigor nesta competência.
    _splits_vigentes = {s["id"]: s for s in get_unit_com_params("patio", mes_ref)["splits"]}

    st.caption("**Custos Variáveis**")
    c1, c2 = st.columns(2)
    with c1:
        st.caption("REAL")
        cond_real = st.number_input("Condomínio", min_value=0.0, step=10.0, format="%.2f", key="fp_cond_r")
        pe_real = st.number_input(
            "Ponto de Equilíbrio", min_value=0.0, step=100.0, format="%.2f",
            value=float(_splits_vigentes["real"]["ponto_equilibrio"]),
            key=f"fp_pe_real_{mes_ref}",
        )
    with c2:
        st.caption("MAIOJAMA")
        cond_mj = st.number_input("Condomínio", min_value=0.0, step=10.0, format="%.2f", key="fp_cond_m")
        iptu_mj = st.number_input("IPTU",       min_value=0.0, step=10.0, format="%.2f", key="fp_iptu_m")
        pe_maiojama = st.number_input(
            "Ponto de Equilíbrio", min_value=0.0, step=100.0, format="%.2f",
            value=float(_splits_vigentes["maiojama"]["ponto_equilibrio"]),
            key=f"fp_pe_maiojama_{mes_ref}",
        )

    # Ponto de Equilíbrio é um parâmetro versionado por competência (não um
    # campo de entrada por cálculo, como faturamento/custos variáveis) —
    # salvo explicitamente aqui, via a mesma vigência de parametros_vigentes
    # já usada pelas demais unidades (app.models.salvar_parametros, com a
    # correção da Etapa 1: nunca invade uma vigência futura já cadastrada).
    # "splits" é um bloco atômico (ver get_parametros_vigentes) — sempre
    # grava o array inteiro, preservando os campos que não são PE.
    if st.button("Salvar Ponto de Equilíbrio", key="fp_salvar_pe"):
        novo_splits = []
        for s in get_unit_com_params("patio", mes_ref)["splits"]:
            s = dict(s)
            if s["id"] == "real":
                s["ponto_equilibrio"] = pe_real
            elif s["id"] == "maiojama":
                s["ponto_equilibrio"] = pe_maiojama
            novo_splits.append(s)
        salvar_parametros("patio", mes_ref, {"splits": novo_splits}, alterado_por="operador")
        st.success("Ponto de Equilíbrio atualizado para esta competência.")
        st.rerun()

    # Rascunho de trabalho do Pátio — mesmo mecanismo das unidades simples.
    _salvar_rascunho("patio", mes_ref, _CHAVES_PATIO)

    st.markdown('<p class="section-title">Resultado</p>', unsafe_allow_html=True)
    r = resultados.get(("patio", mes_ref))
    if r is None:
        st.info("Preencha os dados e clique em **Calcular**.")
    elif isinstance(r, ResultadoPatio):
        _mostrar_resultado_patio(r)

    st.divider()

    # Barra de ações do pátio
    act1, act2 = st.columns(2)
    with act1:
        if st.button("Calcular Pátio", type="primary", key="calc_patio", use_container_width=True):
            if fat <= 0:
                st.error("Informe o faturamento.")
            else:
                extras = {
                    "receitas_midia": midia,
                    "outros_custos_midia": {"investimentos_equipamentos": eq, "troca_de_lona": lona},
                    "receita_carregadores": rec_car,
                    "custo_energia_carregadores": en,
                    "investimento_inicial_carregadores": inv_car,
                    "saldo_carregadores": saldo_car,
                    "custos_variaveis_real": {"condominio": cond_real},
                    "custos_variaveis_maiojama": {"condominio": cond_mj, "iptu": iptu_mj},
                }
                status_real = rm.get_unit_run(mes_ref, "patio_real")["status"]
                status_maiojama = rm.get_unit_run(mes_ref, "patio_maiojama")["status"]
                if _patio_precisa_confirmar_recalculo(status_real, status_maiojama):
                    _dialog_confirmar_recalculo_patio(mes_ref, fat, extras, status_real, status_maiojama)
                else:
                    _executar_calculo_patio(mes_ref, fat, extras)

    st.divider()
    _barra_acoes_patio(mes_ref, resultados, run)


def _patio_precisa_confirmar_recalculo(status_real: str, status_maiojama: str) -> bool:
    """True quando recalcular o Pátio afetaria silenciosamente um contratante
    já aprovado — os campos compartilhados (faturamento total, outros
    serviços, carregadores) alimentam o cálculo de REAL e MAIOJAMA ao mesmo
    tempo, mesmo que só um deles tenha sido reaberto."""
    return status_real == "aprovado" or status_maiojama == "aprovado"


def _patio_deve_limpar_rascunho(status_real: str, status_maiojama: str) -> bool:
    """O rascunho sintético 'patio' só é limpo quando os DOIS contratantes
    estiverem aprovados na competência — se apenas um estiver, o outro ainda
    pode precisar dos mesmos campos compartilhados para ser calculado/aprovado."""
    return status_real == "aprovado" and status_maiojama == "aprovado"


def _executar_calculo_patio(mes_ref: str, fat: float, extras: dict):
    try:
        resultado = calcular("patio", mes_ref, fat, extras_patio=extras)
        _salvar_resultado_session("patio", mes_ref, fat, resultado)
        st.rerun()
    except Exception as e:
        st.error(f"Erro: {e}")


@st.dialog("Confirmar recálculo do Pátio")
def _dialog_confirmar_recalculo_patio(mes_ref: str, fat: float, extras: dict,
                                       status_real: str, status_maiojama: str):
    """Não recalcula silenciosamente: avisa explicitamente que os campos
    compartilhados do Pátio também alimentam o cálculo do contratante já
    aprovado, antes de prosseguir."""
    aprovados = []
    if status_real == "aprovado":
        aprovados.append("REAL")
    if status_maiojama == "aprovado":
        aprovados.append("MAIOJAMA")
    nomes = " e ".join(aprovados)
    st.write(
        f"**{nomes}** já está aprovado nesta competência. Os campos compartilhados "
        "(faturamento total, outros serviços, carregadores) alimentam o cálculo dos "
        f"dois contratantes ao mesmo tempo — recalcular agora também recalcula os "
        f"valores de {nomes}, mesmo que não tenha sido reaberto."
    )
    c1, c2 = st.columns(2)
    with c1:
        if st.button("Cancelar", use_container_width=True):
            st.rerun()
    with c2:
        if st.button("Recalcular mesmo assim", type="primary", use_container_width=True):
            _executar_calculo_patio(mes_ref, fat, extras)


_MSG_PATIO_APROVADO = (
    "A regeneração do PDF de um Pátio aprovado ainda não está disponível: os blocos de Mídias e "
    "Carregadores não ficam no lançamento aprovado. Aprovação e PDF vigente permanecem como estão."
)


def _barra_acoes_patio(mes_ref: str, resultados: dict, run: dict):
    r_patio = resultados.get(("patio", mes_ref))
    for sub_uid, split_id in [("patio_real", "real"), ("patio_maiojama", "maiojama")]:
        ur = rm.get_unit_run(mes_ref, sub_uid)
        status = ur["status"]
        st.markdown(
            f'**{_display_name(sub_uid)}**  <span class="vd-sep">·</span>  {_status_chip_html(status)}',
            unsafe_allow_html=True,
        )

        with st.container(key=f"vd-decisao-final-{sub_uid}"):
            bc1, bc2, bc3, bc4 = st.columns(4)
            with bc1:
                if status == "aprovado":
                    # O PDF do Pátio depende do ResultadoPatio completo (Mídias e
                    # Carregadores), que não fica no lançamento aprovado: ainda
                    # não há como regenerá-lo sem recalcular.
                    st.button("Regenerar PDF", key=f"wf_gen_{sub_uid}", use_container_width=True,
                              disabled=True, help=_MSG_PATIO_APROVADO)
                    st.caption(_MSG_PATIO_APROVADO)
                elif st.button("Gerar PDF", key=f"wf_gen_{sub_uid}", use_container_width=True):
                    r_db = rm.load_resultado_from_db(mes_ref, sub_uid)
                    try:
                        rm.generate_report(mes_ref, sub_uid, r_db,
                                           patio_split_id=split_id, patio_resultado=r_patio)
                        st.success(f"PDF gerado.")
                        st.rerun()
                    except Exception as e:
                        rm.mark_error(mes_ref, sub_uid, str(e))
                        st.error(f"Erro: {e}")

            with bc2:
                pdf_path = ur.get("pdf_path")
                if pdf_path and Path(pdf_path).exists():
                    with open(pdf_path, "rb") as f:
                        st.download_button("Baixar PDF", data=f, file_name=Path(pdf_path).name,
                                           mime="application/pdf",
                                           key=f"wf_dl_{sub_uid}", use_container_width=True)

            with bc3:
                if status in ("pendente", "gerado", "revisado", "reaberto", "erro") and r_patio:
                    if st.button("Aprovar", key=f"wf_apr_{sub_uid}",
                                 type="primary", use_container_width=True):
                        split_r = r_patio.real if split_id == "real" else r_patio.maiojama
                        split_r.status = "aprovado"
                        split_r.mes_referencia = mes_ref
                        salvar_lancamento(split_r)
                        try:
                            rm.generate_report(mes_ref, sub_uid, split_r,
                                               patio_split_id=split_id, patio_resultado=r_patio)
                            rm.mark_approved(mes_ref, sub_uid)
                            # Limpa o rascunho compartilhado só quando REAL e
                            # MAIOJAMA já estiverem os dois aprovados nesta
                            # competência — enquanto só um estiver, o outro
                            # ainda pode precisar dos mesmos campos.
                            outro_uid = "patio_maiojama" if sub_uid == "patio_real" else "patio_real"
                            outro_status = rm.get_unit_run(mes_ref, outro_uid)["status"]
                            status_real = "aprovado" if sub_uid == "patio_real" else outro_status
                            status_maiojama = "aprovado" if sub_uid == "patio_maiojama" else outro_status
                            if _patio_deve_limpar_rascunho(status_real, status_maiojama):
                                from app.models import limpar_rascunho_unidade
                                limpar_rascunho_unidade("patio", mes_ref)
                            st.rerun()
                        except Exception as e:
                            st.error(str(e))

            with bc4:
                if status == "aprovado":
                    with st.container(key=f"vd-danger-action-{sub_uid}"):
                        if st.button("Reabrir", key=f"wf_reab_{sub_uid}", use_container_width=True):
                            try:
                                rm.reopen(mes_ref, sub_uid)
                                st.rerun()
                            except Exception as e:
                                st.error(str(e))

        # Histórico independente por contratante — mesma seção que qualquer
        # outra unidade usa (_detalhe_simples já chama isto); o Pátio nunca
        # chamava, então "Competências anteriores" nunca aparecia aqui.
        _secao_historico_unificada(sub_uid, ur)

        st.divider()


# ─── resultado visual ─────────────────────────────────────────────────────────

def _valor_outras_despesas(extras: dict) -> float | None:
    """Valor (já negativo, pronto para exibição) da dedução de Outras
    Despesas na memória de cálculo — mesma condição usada no PDF
    (app.reporter._prestacao_padrao: extras['outras_despesas'] truthy).
    Usa só o que o calculator já colocou em extras — não recalcula nada.
    Retorna None quando a rubrica não se aplica (some da linha)."""
    v = (extras or {}).get("outras_despesas")
    return -v if v else None


def _valor_investimentos(extras: dict) -> float | None:
    """Valor (já negativo) da dedução de Investimentos na memória de
    cálculo — só quando NÃO há saldo_a_pagar (regime v1.2.0, pré-repasse,
    Viva Trindade); quando há saldo_a_pagar (regime antigo, pós-repasse), o
    líquido já aparece na própria linha de aluguel/repasse, então essa
    dedução não é repetida aqui. Mesma condição usada no PDF."""
    extras = extras or {}
    v = extras.get("investimentos")
    if v and "saldo_a_pagar" not in extras:
        return -v
    return None


def _valor_quitacao_aplicada(extras: dict) -> float | None:
    """Quitação de Prejuízo Acumulado efetivamente APLICADA ao saldo
    histórico (positiva) — mesma condição do PDF
    (app.reporter._prestacao_padrao). None quando não se aplica (some da
    linha). Só lê o que o calculator já gravou em extras."""
    v = (extras or {}).get("quitacao_prejuizo_aplicada")
    return v if v else None


def _linhas_quitacao(r: ResultadoUnidade) -> list[tuple[str, str]]:
    """Demonstração da quitação na memória de cálculo: saldo histórico
    anterior, valor recebido, valor aplicado, excedente (pendente de
    conciliação), saldo após quitação e saldo final a transportar. Só usa o
    que o calculator gravou (app.calculators.cumulativo); nunca recalcula.
    Vazia quando a competência não teve quitação informada."""
    extras = r.extras or {}
    recebida = extras.get("quitacao_prejuizo")
    if not recebida:
        return []
    rows = [
        ("Saldo histórico anterior (prejuízo acumulado)", _fmt(r.prejuizo_acumulado_entrada)),
        ("(+) Quitação recebida", _fmt(recebida)),
        ("(+) Quitação aplicada ao saldo histórico", _fmt(extras.get("quitacao_prejuizo_aplicada") or 0.0)),
    ]
    if extras.get("quitacao_prejuizo_excedente"):
        rows.append(("Excedente PENDENTE DE CONCILIAÇÃO (fora de receita, repasse e saldo futuro)",
                     _fmt(extras["quitacao_prejuizo_excedente"])))
    rows.append(("Saldo histórico após quitação", _fmt(extras.get("prejuizo_acumulado_entrada_ajustada", r.prejuizo_acumulado_entrada))))
    rows.append(("(+/-) Prejuízo Acumulado — saldo final a transportar", _fmt(r.prejuizo_acumulado_saida)))
    return rows


def _linha_taxa_cobranca(extras: dict, faturamento: float) -> tuple[str, str] | None:
    """Linha de Taxa de Cobrança da memória de cálculo — mesmo estágio,
    mesma condição e mesmo texto que app.reporter._prestacao_padrao/
    _prestacao_faixas já usam no PDF: depois do imposto, antes do Subtotal/
    Ponto de Equilíbrio. Usa só o que o calculator já retornou em extras
    (app.calculators.cumulativo/faixas) — nunca recalcula. Retorna None
    quando a rubrica não se aplica (some da linha)."""
    extras = extras or {}
    taxa_cob_pct = extras.get("taxa_cobranca", 0.0)
    taxa_cob_valor = extras.get("taxa_cobranca_valor", 0.0)
    if not (taxa_cob_pct and taxa_cob_valor):
        return None
    base_taxa_cob = extras.get("base_taxa_cobranca", faturamento)
    label = f"(-) Taxa de Cobrança {taxa_cob_pct*100:.1f}% (BC = {_fmt(base_taxa_cob)})"
    return label, _fmt(-taxa_cob_valor)


def _dre_rows_cumul_du(r: ResultadoUnidade) -> list[tuple[str, str]]:
    """Memória de cálculo de COM_ALIQUOTA_CUMUL_DU (caso-piloto Nilo
    Square) — usa só o que app.calculators.cumul_du já retornou em
    `r`/`r.extras`, nunca recalcula. Ordem conforme a fórmula aprovada:
    Faturamento → Impostos → Receita Líquida → (bloco Direito de Uso,
    quando houver) → Subtotal de Receita → Despesas Rateio DU/Operação →
    PE → Resultado → Despesas Pós-Resultado → Prejuízo Acumulado →
    Repasse."""
    extras = r.extras or {}
    rows: list[tuple[str, str]] = []

    impostos = round(r.faturamento * r.aliquota_imposto, 2) if r.aliquota_imposto else 0.0
    receita_liquida = round(r.faturamento - impostos, 2)
    rows.append(("Faturamento", _fmt(r.faturamento)))
    if impostos:
        rows.append((f"(-) Impostos ({r.aliquota_imposto*100:.2f}%)", _fmt(-impostos)))
    rows.append(("Receita Líquida", _fmt(receita_liquida)))

    receita_du = extras.get("receita_ressarcimento_du") or 0.0
    despesas_du = extras.get("despesas_ressarcimento_du") or []
    if receita_du or any(i["valor"] for i in despesas_du):
        rows.append(("Recebimento Bruto DU", _fmt(receita_du)))
        for item in despesas_du:
            if item["valor"]:
                rows.append((f"(-) {item['nome']} (Recebimento DU)", _fmt(-item["valor"])))
        rows.append(("Recebimento Líquido DU", _fmt(extras.get("ressarcimento_liquido_du") or 0.0)))

    rows.append(("Subtotal de Receita", _fmt(r.subtotal)))

    for item in extras.get("despesas_rateio_du") or []:
        if item["valor"]:
            rows.append((f"(-) {item['nome']} (Rateio DU)", _fmt(-item["valor"])))
    for item in extras.get("despesas_operacao") or []:
        if item["valor"]:
            rows.append((f"(-) {item['nome']}", _fmt(-item["valor"])))
    if r.ponto_equilibrio:
        rows.append(("(-) Ponto de Equilíbrio", _fmt(-r.ponto_equilibrio)))

    rows.append(("Resultado", _fmt(r.resultado)))

    for item in extras.get("despesas_pos_resultado") or []:
        if item["valor"]:
            rows.append((f"(-) {item['nome']}", _fmt(-item["valor"])))

    if r.prejuizo_acumulado_entrada or r.prejuizo_acumulado_saida:
        rows.append(("(+/-) Prejuízo Acumulado", _fmt(r.prejuizo_acumulado_saida)))

    rows.append(("Repasse / Aluguel", _fmt(r.aluguel_calculado)))
    return rows


def _dre_rows_aluguel_faixa(r: ResultadoUnidade) -> list[tuple[str, str]]:
    """Memória de cálculo de ALUGUEL_FIXO_FAIXA_FATURAMENTO: mesmas linhas do
    PDF (app.reporter._prestacao_aluguel_faixa), lidas só de `extras`."""
    extras = r.extras or {}
    superior = extras.get("faixa_aplicada") == "superior"
    return [
        ("Faturamento Bruto Total (base de comparação)", _fmt(r.faturamento)),
        ("Limite de Faturamento Bruto da Faixa", _fmt(extras.get("limite_faturamento"))),
        ("Aluguel Mínimo", _fmt(extras.get("aluguel_minimo"))),
        ("Aluguel da Faixa Superior (substitui o mínimo)", _fmt(extras.get("aluguel_faixa_superior"))),
        ("Faixa aplicada", "Faturamento SUPERIOR ao limite → Aluguel da Faixa Superior" if superior
         else "Faturamento ATÉ o limite → Aluguel Mínimo"),
        ("Aluguel Devido", _fmt(r.aluguel_calculado)),
    ]


def _dre_rows_unit(r: ResultadoUnidade) -> list[tuple[str, str]]:
    """Constrói as linhas (rótulo, valor formatado) da memória de cálculo de
    _mostrar_resultado_unit — extraído para função pura, testável sem
    Streamlit. Usa só o que o calculator já retornou em `r`/`r.extras`;
    nunca recalcula a fórmula financeira."""
    extras = r.extras or {}
    if "faixa_aplicada" in extras:
        # Orientado a dado (só app.calculators.aluguel_fixo_faixa popula essa
        # chave) — nenhum outro tipo_calculo é afetado por este desvio.
        return _dre_rows_aluguel_faixa(r)
    if "ressarcimento_liquido_du" in extras:
        # Sinal orientado a dado (só app.calculators.cumul_du popula essa
        # chave) — nenhum outro tipo_calculo é afetado por este desvio.
        return _dre_rows_cumul_du(r)
    aluguel_label = "Saldo a Pagar" if extras.get("saldo_a_pagar") is not None else "Repasse / Aluguel"
    aluguel_val = extras.get("saldo_a_pagar", r.aluguel_calculado)

    receita_selos = extras.get("receita_selos", 0.0)
    fat_carregadores = extras.get("fat_carregadores", 0.0)
    rows: list[tuple[str, str]] = []
    # (-) Impostos / ISS: calculado direto (faturamento × alíquota), não
    # mais por diferença (faturamento - subtotal) — desde que Taxa de
    # Cobrança também passou a ser deduzida no subtotal (v1.3.0,
    # COM_ALIQUOTA_CUMUL/COM_FAIXAS), a diferença passaria a incluir as
    # duas deduções juntas. Mesmo cálculo que o PDF já usa
    # (app.reporter._prestacao_padrao/_prestacao_faixas).
    imposto_valor = round(r.faturamento * r.aliquota_imposto, 2) if r.aliquota_imposto else None
    linha_taxa_cobranca = _linha_taxa_cobranca(extras, r.faturamento)
    if receita_selos:
        # Fiergs: composição explícita — nunca soma silenciosamente.
        rows.append(("Faturamento", _fmt(r.faturamento - receita_selos)))
        rows.append(("Receita de Selos", _fmt(receita_selos)))
        rows.append(("Receita Bruta", _fmt(r.faturamento)))
        if r.subtotal and r.subtotal != r.faturamento:
            if imposto_valor:
                rows.append(("(-) Impostos / ISS", _fmt(-imposto_valor)))
            if linha_taxa_cobranca:
                rows.append(linha_taxa_cobranca)
            rows.append(("Subtotal", _fmt(r.subtotal)))
    elif fat_carregadores:
        # In 1183: Total Faturamento = Estacionamento + Carregadores — mesma
        # composição explícita já usada no PDF (_prestacao_padrao).
        rows.append(("Faturamento Estacionamento", _fmt(r.faturamento - fat_carregadores)))
        rows.append(("(+) Faturamento Carregadores", _fmt(fat_carregadores)))
        rows.append(("Total Faturamento", _fmt(r.faturamento)))
        if r.subtotal and r.subtotal != r.faturamento:
            if imposto_valor:
                rows.append(("(-) Impostos / ISS", _fmt(-imposto_valor)))
            if linha_taxa_cobranca:
                rows.append(linha_taxa_cobranca)
            rows.append(("Subtotal", _fmt(r.subtotal)))
    elif r.subtotal and r.subtotal != r.faturamento:
        rows.append(("Receita Bruta", _fmt(r.faturamento)))
        if imposto_valor:
            rows.append(("(-) Impostos / ISS", _fmt(-imposto_valor)))
        if linha_taxa_cobranca:
            rows.append(linha_taxa_cobranca)
        rows.append(("Subtotal", _fmt(r.subtotal)))
    if r.ponto_equilibrio:
        rows.append(("(-) Ponto de Equilíbrio", _fmt(-r.ponto_equilibrio)))
    for k, v in (r.custos or {}).items():
        if v:
            rows.append((f"(-) {_custo_label(k)}", _fmt(-v)))
    v_outras_despesas = _valor_outras_despesas(extras)
    if v_outras_despesas is not None:
        rows.append(("(-) Outras Despesas", _fmt(v_outras_despesas)))
    rows.append(("Resultado", _fmt(r.resultado)))
    v_investimentos = _valor_investimentos(extras)
    if v_investimentos is not None:
        rows.append(("(-) Investimentos", _fmt(v_investimentos)))
    rows.extend(_linhas_quitacao(r))
    # PATIO_MANUTENCAO não tem conceito de repasse/aluguel — o campo
    # aluguel_calculado só existe ali como valor técnico (= resultado, ver
    # app.calculators.patio_manutencao), nunca um repasse real. O indicador
    # final dessa unidade é "Saldo Acumulado" (extras_metrics, mostrado
    # separadamente por _mostrar_resultado_unit), não esta linha.
    if r.unidade_id != "patio_manutencao":
        rows.append((aluguel_label, _fmt(aluguel_val)))

    return rows


def _mostrar_resultado_unit(r: ResultadoUnidade):
    """Memória de cálculo — mesma estrutura e ordem de linhas já utilizadas
    pela Lyon Park. Os cards que repetiam a primeira e a última linha desta
    tabela (Faturamento/Resultado/Aluguel) foram removidos: a leitura desses
    valores passa a acontecer uma única vez, aqui."""
    import pandas as pd
    extras = r.extras or {}

    # Métricas que não pertencem à memória de cálculo (não fazem parte da DRE)
    extras_metrics = {}
    if r.prejuizo_acumulado_saida and r.prejuizo_acumulado_saida < 0:
        extras_metrics["Prejuízo Acumulado"] = _fmt(r.prejuizo_acumulado_saida)
    if extras.get("saldo_acumulado"):
        extras_metrics["Saldo Acumulado"] = _fmt(extras["saldo_acumulado"])
    if extras.get("du_por_vaga") is not None:
        # Informativo — cobrança de mensalistas (COM_ALIQUOTA_CUMUL_DU,
        # Nilo Square). Fora da cadeia de repasse, nunca some ao Resultado.
        extras_metrics["Direito de Uso por Vaga"] = _fmt(extras["du_por_vaga"])

    if "faixa_aplicada" in extras and not r.faturamento:
        st.warning(
            "Faturamento zero informado. O aluguel mínimo contratual é devido mesmo assim "
            "— confirme que o faturamento do mês está correto antes de aprovar."
        )

    if extras.get("quitacao_prejuizo_excedente"):
        st.warning(
            f"Quitação de Prejuízo Acumulado: {_fmt(extras['quitacao_prejuizo_excedente'])} "
            "excedem o saldo histórico em aberto e ficam PENDENTES DE CONCILIAÇÃO — "
            "não entram em faturamento, repasse nem saldo futuro. Decisão financeira/contábil necessária."
        )

    if extras_metrics:
        ecols = st.columns(len(extras_metrics))
        for col, (lbl, val) in zip(ecols, extras_metrics.items()):
            col.metric(lbl, val)

    rows = _dre_rows_unit(r)
    if rows:
        st.dataframe(
            pd.DataFrame(rows, columns=["", "Valor"]),
            hide_index=True, use_container_width=True,
            column_config={
                "": st.column_config.TextColumn("", width="large"),
                "Valor": st.column_config.TextColumn("Valor", width="medium"),
            },
        )


def _memoria_outros_servicos_patio(os_d: dict, split_id: str):
    """Memória de cálculo de Outros Serviços — mesma estrutura do PDF
    (reporter.py _build_patio): cada etapa explícita, sem combinar as duas
    incidências (repasse 50% do resultado + rateio do contratante) numa
    única linha. Fórmula inalterada — só a apresentação."""
    import pandas as pd

    rep_key = "repasse_real" if split_id == "real" else "repasse_maiojama"
    nome_curto = "REAL" if split_id == "real" else "MAIOJAMA"
    pct_rateio_str = "53,52%" if split_id == "real" else "46,48%"

    receitas_midia = os_d.get("receitas_midia", 0.0)
    subtotal = os_d.get("subtotal", 0.0)
    despesas = sum((os_d.get("despesas") or {}).values())

    rows = [
        ("Receita de Mídias", _fmt(receitas_midia)),
        ("(-) Impostos (14,25%)", _fmt(-(receitas_midia - subtotal))),
        ("Subtotal", _fmt(subtotal)),
        ("(-) Despesas", _fmt(-despesas)),
        ("Resultado", _fmt(os_d.get("resultado", 0.0))),
        ("Repasse 50%", _fmt(os_d.get("repasse_total", 0.0))),
        (f"Rateio {nome_curto} ({pct_rateio_str})", _fmt(os_d.get(rep_key, 0.0))),
    ]
    st.caption("**Outros Serviços**")
    st.dataframe(
        pd.DataFrame(rows, columns=["", "Valor"]),
        hide_index=True, use_container_width=True,
        column_config={
            "": st.column_config.TextColumn("", width="large"),
            "Valor": st.column_config.TextColumn("Valor", width="medium"),
        },
    )


def _mostrar_resultado_patio(r: ResultadoPatio):
    # Um contratante abaixo do outro — evita a rolagem horizontal que a
    # exibição lado a lado forçava dentro da coluna de resultado (item 7 da
    # sprint v1.1.1). Nenhuma regra de cálculo foi alterada, só o layout.
    tem_outros = bool(r.outros_servicos and r.outros_servicos.get("receitas_midia", 0))

    st.caption("**REAL (53,52%)**")
    _mostrar_resultado_unit(r.real)
    if tem_outros:
        _memoria_outros_servicos_patio(r.outros_servicos, "real")
    st.divider()
    st.caption("**MAIOJAMA (46,48%)**")
    _mostrar_resultado_unit(r.maiojama)
    if tem_outros:
        _memoria_outros_servicos_patio(r.outros_servicos, "maiojama")
    if r.carregadores:
        c = r.carregadores
        st.caption(f"Carregadores: resultado {_fmt(c.get('resultado',0))} | repasse {_fmt(c.get('repasse_total',0))}")


# ─── uploads ─────────────────────────────────────────────────────────────────

def _secao_eventos_unidade(mes_ref: str, u: dict):
    """Upload/substituição da planilha de Eventos — só para unidades com
    tipo_relatorio == 'com_eventos' (hoje: FIERGS, ILP). Refinamento
    pós-homologação Aucon: movido de dentro da tela geral (antes,
    _secao_uploads, chamado de _tela_lista para todas as unidades de uma
    vez) para dentro do fechamento da própria unidade — mesmo
    comportamento de persistência/substituição/cálculo de sempre
    (_processar_upload_ev/_limpar_ev_uid, intocados), só muda onde o
    widget aparece."""
    uid = u["id"]
    ev = eventos_parser.load_uid(mes_ref, uid)
    with st.expander("Planilha de Eventos", expanded=not ev):
        if ev:
            total_ev = eventos_parser.get_total_competencia(ev, mes_ref)
            ev_mes = eventos_parser.get_eventos_competencia(ev, mes_ref)
            st.markdown(
                f'<div class="vd-upload-ok">{len(ev_mes)} eventos · {_fmt(total_ev)}</div>',
                unsafe_allow_html=True,
            )
            if st.button("Substituir", key=f"btn_sub_ev_{uid}"):
                _limpar_ev_uid(mes_ref, uid)
                st.rerun()
        else:
            arq_ev = st.file_uploader("Selecione (.xlsx)", type=["xlsx"], key=f"ev_upload_{uid}")
            if arq_ev:
                _processar_upload_ev(mes_ref, uid, arq_ev)


def _processar_upload_fat(mes_ref: str, arq, unidades: list):
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
        tmp.write(arq.read())
        tmp_path = tmp.name
    try:
        parsed = fat_parser.parse_xlsx(tmp_path, unidades)
        fat_parser.salvar(mes_ref, parsed, tmp_path)
        _aplicar_fat_importado(parsed.get("uid_map", {}))
        st.rerun()
    except Exception as e:
        st.error(f"Erro ao processar planilha: {e}")
    finally:
        os.unlink(tmp_path)


def _processar_upload_ev(mes_ref: str, uid: str, arq):
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
        tmp.write(arq.read())
        tmp_path = tmp.name
    try:
        parsed = eventos_parser.parse_xlsx(tmp_path)
        eventos_parser.salvar_uid(mes_ref, uid, parsed, tmp_path)
        total_ev = eventos_parser.get_total_competencia(parsed, mes_ref)
        st.success(f"Eventos importados | {_fmt(total_ev)}")
        st.rerun()
    except Exception as e:
        st.error(f"Erro ao processar eventos {uid.upper()}: {e}")
    finally:
        os.unlink(tmp_path)


def _aplicar_fat_importado(uid_map: dict):
    if "faturamentos" not in st.session_state:
        st.session_state.faturamentos = {}
    for uid, fat in uid_map.items():
        st.session_state.faturamentos[uid] = fat
        st.session_state[f"fat_{uid}"] = fat


def _limpar_fat_import(mes_ref: str):
    fat_path = RUNS_DIR / mes_ref / "processed" / "faturamento.json"
    if fat_path.exists():
        fat_path.unlink()
    if "faturamentos" in st.session_state:
        st.session_state.faturamentos = {}


def _limpar_ev_uid(mes_ref: str, uid: str):
    p = RUNS_DIR / mes_ref / "processed" / f"eventos_{uid}.json"
    if p.exists():
        p.unlink()


# ─── ações em massa ───────────────────────────────────────────────────────────

def _gerar_pendentes(mes_ref: str, todos_uids: list):
    pendentes = [uid for uid in todos_uids
                 if rm.get_unit_run(mes_ref, uid)["status"] in ("pendente", "erro")]
    if not pendentes:
        st.info("Nenhuma unidade pendente.")
        return
    bar = st.progress(0, text="Gerando PDFs…")
    for i, uid in enumerate(pendentes):
        bar.progress((i+1)/len(pendentes), text=f"Gerando: {_display_name(uid)}")
        try:
            resultado = rm.load_resultado_from_db(mes_ref, uid)
            if resultado is None:
                continue
            if uid in ("patio_real", "patio_maiojama"):
                rm.generate_report(mes_ref, uid, None,
                                   patio_split_id=uid.replace("patio_",""), patio_resultado=None)
            else:
                rm.generate_report(mes_ref, uid, resultado)
        except Exception as e:
            rm.mark_error(mes_ref, uid, str(e))
    bar.empty()
    st.success(f"{len(pendentes)} PDF(s) gerado(s).")


def _download_zip(mes_ref: str, todos_uids: list, run: dict):
    disponiveis = [
        uid for uid in todos_uids
        if run.get(uid, {}).get("status") in ("gerado", "revisado", "aprovado")
        and run.get(uid, {}).get("pdf_path")
        and Path(run[uid]["pdf_path"]).exists()
    ]
    if not disponiveis:
        st.button("Baixar ZIP", disabled=True, use_container_width=True)
        return
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for uid in disponiveis:
            p = run[uid]["pdf_path"]
            zf.write(p, Path(p).name)
    buf.seek(0)
    st.download_button(
        f"Baixar ZIP ({len(disponiveis)} PDFs)",
        data=buf, file_name=f"relatorios_lyon_{mes_ref}.zip",
        mime="application/zip", use_container_width=True,
    )


# ─── helpers de sessão ────────────────────────────────────────────────────────

def _salvar_resultado_session(uid: str, mes_ref: str, fat: float, resultado):
    """Cacheia o último resultado calculado desta unidade NESTA competência.

    Chaveado por `(uid, mes_ref)`, nunca só por `uid` — homologação set/2026
    (Viva Trindade): antes, calcular julho e depois agosto (mesma unidade,
    mesma sessão) sobrescrevia a mesma chave, então aprovar um mês podia
    silenciosamente reaproveitar o resultado calculado para OUTRO mês. Ver
    `_aprovar_unidade`, que além disso nunca lê deste cache — sempre
    recalcula na hora de aprovar; este cache serve só para exibir o
    resultado de "Calcular" e para o botão "Gerar PDF"."""
    if "resultados" not in st.session_state:
        st.session_state.resultados = {}
    st.session_state.resultados[(uid, mes_ref)] = resultado
    if "faturamentos" not in st.session_state:
        st.session_state.faturamentos = {}
    st.session_state.faturamentos[(uid, mes_ref)] = fat


def _coletar_params_usados(uid: str, u_cfg: dict,
                            pe_override: float | None,
                            custos_extras: dict) -> dict:
    from app.models import _extrair_editaveis
    tipo_calculo = u_cfg.get("tipo_calculo", "")
    params: dict = {}
    _extrair_editaveis(u_cfg, params)
    if pe_override is not None:
        params["ponto_equilibrio"] = pe_override
    if "despesas_fixas" in custos_extras:
        params["despesas_fixas"] = custos_extras["despesas_fixas"]
    # Grava sempre em dot-notation por rubrica (id), mesmo para uma unidade
    # já no formato novo (lista) — é o único formato que este fluxo de
    # aprovação sabe escrever hoje (ver salvar_lancamento/salvar_parametros
    # logo abaixo, em _barra_decisao_final). Não é uma regressão: pela
    # precedência de app.models.get_parametros_vigentes, um bloco atômico
    # já vigente (criado pela Administração) sempre continua prevalecendo
    # sobre esta linha dot-notation — ela só documenta o valor realmente
    # usado no cálculo aprovado, sem efeito prático numa unidade já
    # migrada para o formato novo.
    for item in normalizar_rubricas(u_cfg.get("custos_mensais")):
        if item.id in custos_extras:
            params[f"custos_mensais.{item.id}"] = custos_extras[item.id]
    for item in normalizar_rubricas(u_cfg.get("custos_variaveis")):
        if _e_rubrica_mensal_nao_vigente(tipo_calculo, item.id):
            # Investimentos/Outras Despesas: rubrica MENSAL, não um
            # parâmetro contratual — nunca vira vigência automática ao
            # aprovar (ver _RUBRICAS_MENSAIS_NAO_VIGENCIA). O valor
            # realmente usado já fica congelado em lancamentos.
            # resultado_json.extras via salvar_lancamento, chamado antes
            # desta função em _barra_decisao_final — não precisa (e não
            # deve) também virar linha em parametros_vigentes.
            continue
        if item.id in custos_extras:
            params[f"custos_variaveis.{item.id}"] = custos_extras[item.id]
    # _extrair_editaveis (acima) também varreu custos_variaveis.investimentos/
    # outras_despesas diretamente do cfg resolvido (antes mesmo do loop
    # acima) — remove aqui pelo mesmo motivo, para as duas chamadas nunca
    # divergirem sobre o que é "mensal, não vigência".
    for campo in list(params):
        if campo.startswith("custos_variaveis."):
            item_id = campo.split(".", 1)[1]
            if _e_rubrica_mensal_nao_vigente(tipo_calculo, item_id):
                del params[campo]
    return params


def _init_state():
    defaults = {"faturamentos": {}, "resultados": {}, "selected_unit": None}
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v

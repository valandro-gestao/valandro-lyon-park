"""
Cobertura permanente do modelo ALUGUEL_FIXO_FAIXA_FATURAMENTO
("Aluguel fixo por faixa de faturamento") — contrato de aluguel fixo em duas
faixas, escolhidas pelo faturamento bruto total do mês.

Regra: faturamento <= limite -> aluguel mínimo; faturamento > limite (estrito,
em centavos) -> aluguel da faixa superior, em SUBSTITUIÇÃO ao mínimo. O mínimo é
devido mesmo com faturamento zero ou operação deficitária. Base de comparação =
campo "Faturamento" padrão (bruto menos cancelamentos), sem impostos/taxas/
despesas.

Os valores de contrato (2.500 / 50.000 / 5.000) existem SÓ neste arquivo de
teste, como massa de teste — nenhum valor de contrato mora no código do modelo.
Nenhuma unidade real é criada: tudo roda em banco SQLite isolado (tempfile),
a partir do data/seed.db versionado + migrations.

Execução: python3 tests/testes_aluguel_fixo_faixa_faturamento.py
"""
import atexit, json, os, shutil, subprocess, sys, tempfile

_SCRATCH = tempfile.mkdtemp(prefix="lyon_testes_aluguel_fixo_faixa_")
os.environ["DATA_DIR"] = _SCRATCH
atexit.register(shutil.rmtree, _SCRATCH, ignore_errors=True)
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)

from migrations import runner
runner.run_all(verbose=False)

_falhas = []


def checar(nome, condicao):
    marca = "[OK]" if condicao else "[FALHOU]"
    print(f"{marca} {nome}")
    if not condicao:
        _falhas.append(nome)


from app import engine, run_manager as rm
from app.engine import calcular, load_units, get_unit, get_unit_com_params, get_unidades_ativas
from app.models import (
    criar_unidade, salvar_parametros, get_parametros_vigentes, atualizar_unidade,
    pode_ativar_unidade, status_configuracao, get_unidade, get_db,
    validar_configuracao_unidade, ResultadoUnidade,
)
from app.calculators.aluguel_fixo_faixa import calcular_aluguel_fixo_faixa, _centavos
from app.calculadora_schema import (
    SCHEMAS_POR_TIPO, TIPO_ALUGUEL_FIXO_FAIXA, validar_parametros, validar_aluguel_fixo_faixa,
)
from app.calculadora_labels import (
    TIPO_CALCULO_LABELS, TIPO_CALCULO_DESCRICOES, TIPOS_CALCULO_PARA_CADASTRO,
)
from app.paths import RUNS_DIR

TIPO = "ALUGUEL_FIXO_FAIXA_FATURAMENTO"
# Massa de teste "estilo Globo" — só aqui, nunca no código do modelo.
CFG = {"id": "t_faixa", "aluguel_minimo": 2500.0, "limite_faturamento": 50000.0,
       "aluguel_faixa_superior": 5000.0}
TEM_PDFTOTEXT = shutil.which("pdftotext") is not None


def aluguel(fat, cfg=CFG):
    return calcular_aluguel_fixo_faixa(cfg, "2026-11", fat).aluguel_calculado


def pdf_texto(caminho) -> str:
    return subprocess.run(["pdftotext", "-layout", str(caminho), "-"],
                          capture_output=True, text=True).stdout


# ═══════════════════════════════════════════════════════════════════════
print("=" * 70)
print("1 — Os seis cenários obrigatórios (parâmetros no estilo Globo)")
print("=" * 70)
for fat, esperado, faixa in [
    (0.00, 2500.00, "minimo"),
    (30000.00, 2500.00, "minimo"),
    (49999.99, 2500.00, "minimo"),
    (50000.00, 2500.00, "minimo"),      # exatamente no limite: AINDA mínimo
    (50000.01, 5000.00, "superior"),    # 1 centavo acima: faixa superior
    (100000.00, 5000.00, "superior"),
]:
    r = calcular_aluguel_fixo_faixa(CFG, "2026-11", fat)
    checar(f"1. faturamento R$ {fat:,.2f} -> aluguel R$ {esperado:,.2f} (faixa {faixa})",
           r.aluguel_calculado == esperado and r.extras["faixa_aplicada"] == faixa)

r = calcular_aluguel_fixo_faixa(CFG, "2026-11", 62340.00)
checar("1g. 62.340,00 -> 5.000,00 (cenário do PDF de homologação)", r.aluguel_calculado == 5000.00)
r = calcular_aluguel_fixo_faixa(CFG, "2026-11", 30000.00)
checar("1h. 30.000,00 -> 2.500,00 (cenário do PDF de homologação)", r.aluguel_calculado == 2500.00)
checar("1i. o aluguel da faixa superior SUBSTITUI o mínimo (não soma 7.500)",
       aluguel(100000.00) == 5000.00)
checar("1j. extras congela os 3 parâmetros usados",
       r.extras["aluguel_minimo"] == 2500.0 and r.extras["limite_faturamento"] == 50000.0
       and r.extras["aluguel_faixa_superior"] == 5000.0)
checar("1k. faturamento do resultado = base de comparação (sem dedução de imposto/taxa)",
       r.faturamento == 30000.00 and r.subtotal == 30000.00 and r.aliquota_imposto == 0.0)


print("=" * 70)
print("2 — Faturamento zero e prejuízo operacional")
print("=" * 70)
r0 = calcular_aluguel_fixo_faixa(CFG, "2026-11", 0.0)
checar("2a. faturamento zero: aluguel mínimo é devido", r0.aluguel_calculado == 2500.0)
checar("2b. sem 'Resultado da Operação' (0.0 técnico) e sem saldo acumulado",
       r0.resultado == 0.0 and r0.prejuizo_acumulado_entrada == 0.0 and r0.prejuizo_acumulado_saida == 0.0)

# Prejuízo operacional: despesas/PE/custos informados NÃO alteram o aluguel (o
# modelo não os usa). Passa pelo engine, com custos e PE absurdos.
UID_P = "t_faixa_prejuizo"
criar_unidade(UID_P, "Faixa Prejuízo", "Contratante Teste", "2026-11-01", TIPO)
salvar_parametros(UID_P, "2026-11", {"aluguel_minimo": 2500.0, "limite_faturamento": 50000.0,
                                      "aluguel_faixa_superior": 5000.0}, alterado_por="teste")
load_units(force=True)
r_prej = calcular(UID_P, "2026-11", 12000.0, custos_extras={"energia": 999999.0, "condominio": 50000.0},
                  pe_override=1_000_000.0)
checar("2c. operação com prejuízo (custos e PE altos informados): aluguel mínimo igual",
       r_prej.aluguel_calculado == 2500.0 and r_prej.resultado == 0.0)
checar("2d. engine.calcular roteia o novo tipo (extras com faixa_aplicada)",
       r_prej.extras["faixa_aplicada"] == "minimo")


print("=" * 70)
print("3 — Parâmetros diferentes dos valores de contrato do teste (reutilizável)")
print("=" * 70)
C2 = {"id": "t_outro", "aluguel_minimo": 1000.0, "limite_faturamento": 20000.0, "aluguel_faixa_superior": 3000.0}
checar("3a. 0,00 -> 1.000,00", aluguel(0.0, C2) == 1000.0)
checar("3b. 20.000,00 (no limite) -> 1.000,00", aluguel(20000.0, C2) == 1000.0)
checar("3c. 20.000,01 -> 3.000,00", aluguel(20000.01, C2) == 3000.0)
checar("3d. 50.000,01 NÃO é especial: com limite 20.000 -> 3.000,00", aluguel(50000.01, C2) == 3000.0)
C3 = {"id": "t_zero", "aluguel_minimo": 0.0, "limite_faturamento": 0.0, "aluguel_faixa_superior": 0.0}
checar("3e. todos zero é válido (não negativos): aluguel 0,00", aluguel(10.0, C3) == 0.0)
C4 = {"id": "t_igual", "aluguel_minimo": 800.0, "limite_faturamento": 10.0, "aluguel_faixa_superior": 800.0}
checar("3f. superior == mínimo é válido", aluguel(5.0, C4) == 800.0 and aluguel(50.0, C4) == 800.0)
C5 = {"id": "t_centavos", "aluguel_minimo": 1234.56, "limite_faturamento": 9999.99, "aluguel_faixa_superior": 2345.67}
checar("3g. valores com centavos preservados", aluguel(9999.99, C5) == 1234.56 and aluguel(10000.00, C5) == 2345.67)


print("=" * 70)
print("4 — Precisão monetária em centavos (sem ruído de ponto flutuante)")
print("=" * 70)
checar("4a. 49999.99 + 0.01 (soma float) é tratado como 50.000,00 -> mínimo",
       aluguel(49999.99 + 0.01) == 2500.0)
checar("4b. 50000.000000001 (ruído float) -> 50.000,00 -> mínimo", aluguel(50000.000000001) == 2500.0)
checar("4c. 50000.004 arredonda a 50.000,00 -> mínimo", aluguel(50000.004) == 2500.0)
checar("4d. 50000.005 arredonda (comercial) a 50.000,01 -> superior", aluguel(50000.005) == 5000.0)
checar("4e. 0.1 + 0.2 em limite 0,30 -> mínimo (sem 0.30000000000000004 > 0.3)",
       aluguel(0.1 + 0.2, {"id": "x", "aluguel_minimo": 1.0, "limite_faturamento": 0.3,
                           "aluguel_faixa_superior": 2.0}) == 1.0)
checar("4f. _centavos converte corretamente", _centavos(50000.01) == 5000001 and _centavos(0) == 0)
checar("4g. faturamento devolvido já em precisão de centavos",
       calcular_aluguel_fixo_faixa(CFG, "2026-11", 50000.004).faturamento == 50000.00)


print("=" * 70)
print("5 — Parâmetros inválidos (validação isolada, sem mecanismo genérico novo)")
print("=" * 70)
ok_params = {"aluguel_minimo": 2500.0, "limite_faturamento": 50000.0, "aluguel_faixa_superior": 5000.0}
checar("5a. parâmetros válidos: sem erros", validar_parametros(TIPO, ok_params) == [])
for chave, label in [("aluguel_minimo", "Aluguel Mínimo"), ("limite_faturamento", "Limite de Faturamento Bruto"),
                     ("aluguel_faixa_superior", "Aluguel da Faixa Superior")]:
    p = dict(ok_params); p.pop(chave)
    checar(f"5b. {chave} ausente -> 'Informe \"{label}\".'", f'Informe "{label}".' in validar_parametros(TIPO, p))
    p = dict(ok_params); p[chave] = -0.01
    checar(f"5c. {chave} negativo é rejeitado",
           any("não pode ser negativo" in e and label in e for e in validar_parametros(TIPO, p)))
checar("5d. todos ausentes: 3 pendências obrigatórias", len(validar_parametros(TIPO, {})) == 3)
p = dict(ok_params); p["aluguel_faixa_superior"] = 2499.99
checar("5e. faixa superior < mínimo é rejeitada",
       any("maior ou igual" in e for e in validar_parametros(TIPO, p)))
p = dict(ok_params); p["aluguel_faixa_superior"] = 2500.0
checar("5f. faixa superior == mínimo é aceita", validar_parametros(TIPO, p) == [])
p = dict(ok_params); p["limite_faturamento"] = "abc"
checar("5g. valor não numérico é rejeitado", any("numérico" in e for e in validar_parametros(TIPO, p)))
p = dict(ok_params); p["aluguel_minimo"] = True
checar("5h. booleano não é aceito como valor monetário", any("numérico" in e for e in validar_parametros(TIPO, p)))
checar("5i. validar_aluguel_fixo_faixa não duplica 'Informe' (ausência é do laço genérico)",
       validar_aluguel_fixo_faixa({}) == [])
for cfg_ruim in ({**CFG, "aluguel_minimo": -1.0}, {**CFG, "aluguel_faixa_superior": 100.0},
                 {"id": "x", "aluguel_minimo": 1.0}):
    try:
        calcular_aluguel_fixo_faixa(cfg_ruim, "2026-11", 100.0)
        levantou = False
    except ValueError:
        levantou = True
    checar(f"5j. calculadora recusa configuração inválida ({sorted(set(cfg_ruim) - {'id'})})", levantou)
checar("5k. o schema não ganhou tipo genérico de regra: 'validacoes' do modelo segue vazio",
       SCHEMAS_POR_TIPO[TIPO]["validacoes"] == [])
checar("5l. validação de OUTROS modelos inalterada (PERCENTUAL_SIMPLES exige Percentual de Aluguel)",
       'Informe "Percentual de Aluguel".' in validar_parametros("PERCENTUAL_SIMPLES", {}))


print("=" * 70)
print("6 — Modelo disponível na criação de unidades (cadastro)")
print("=" * 70)
checar("6a. tipo na lista de cadastro", TIPO in TIPOS_CALCULO_PARA_CADASTRO)
checar("6b. nome na interface = 'Aluguel fixo por faixa de faturamento'",
       TIPO_CALCULO_LABELS[TIPO] == "Aluguel fixo por faixa de faturamento")
checar("6c. descrição operacional presente", bool(TIPO_CALCULO_DESCRICOES.get(TIPO)))
checar("6d. schema com exatamente os 3 campos aprovados, todos obrigatórios e em moeda",
       [c["chave"] for c in SCHEMAS_POR_TIPO[TIPO]["campos"]]
       == ["aluguel_minimo", "limite_faturamento", "aluguel_faixa_superior"]
       and all(c["obrigatorio"] and c["tipo_dado"] == "moeda" and c["aceita_vigencia"]
               for c in SCHEMAS_POR_TIPO[TIPO]["campos"]))
checar("6e. ordem dos modelos anteriores preservada (novo só ao final)",
       TIPOS_CALCULO_PARA_CADASTRO[:-1] == [
           "PERCENTUAL_SIMPLES", "COM_ALIQUOTA", "COM_ALIQUOTA_CUMUL", "COM_ALIQUOTA_CUMUL_DU",
           "COM_FAIXAS", "COM_ALIQUOTA_SPLIT", "RESULTADO_SPLIT", "COM_ALIQUOTA_REPASSE_DUPLO",
           "PATIO_MANUTENCAO"] and TIPOS_CALCULO_PARA_CADASTRO[-1] == TIPO)
checar("6f. nenhuma unidade do banco/seed usa o novo tipo (nada da Globo cadastrado)",
       not any(u["tipo_calculo"] == TIPO for u in
               [u for u in load_units(force=True).values() if not u["id"].startswith("t_faixa")]))


print("=" * 70)
print("7 — Criação pela Administração (início 01/11/2026), vigência e ativação")
print("=" * 70)
UID = "t_faixa_fluxo"
MES = "2026-11"
criar_unidade(UID, "Exemplo Faixa Fluxo", "Contratante Teste", "2026-11-01", TIPO)
load_units(force=True)
u0 = get_unidade(UID)
checar("7a. nasce inativa (nunca ativa por criação)", u0["ativo"] == 0 and u0["tipo_calculo"] == TIPO)
checar("7b. sem parâmetros: configuração incompleta", status_configuracao(u0, MES) == "incompleta")
bloq = pode_ativar_unidade(UID, MES)
checar("7c. ativação bloqueada listando os 3 parâmetros obrigatórios",
       all(f'Informe "{l}".' in bloq for l in
           ("Aluguel Mínimo", "Limite de Faturamento Bruto", "Aluguel da Faixa Superior")))
salvar_parametros(UID, MES, dict(ok_params), alterado_por="teste_admin")
checar("7d. com vigência a partir de 2026-11: ativação liberada em 2026-11", pode_ativar_unidade(UID, MES) == [])
checar("7e. em 2026-10 (antes do início): bloqueada pelo início da operação",
       any("inicia sua operação em 11/2026" in m for m in pode_ativar_unidade(UID, "2026-10")))
checar("7f. validar_configuracao_unidade vazio em 2026-11", validar_configuracao_unidade(UID, MES) == [])
atualizar_unidade(UID, ativo=True)
load_units(force=True)
checar("7g. ativa: aparece no Fechamento de 2026-11",
       UID in [u["id"] for u in get_unidades_ativas("2026-11")])
checar("7h. e NÃO aparece no Fechamento de 2026-10",
       UID not in [u["id"] for u in get_unidades_ativas("2026-10")])
vig = get_parametros_vigentes(UID, MES)
checar("7i. parâmetros salvos com vigência a partir de 2026-11 (não existiam em 2026-10)",
       vig["aluguel_minimo"] == 2500.0 and "aluguel_minimo" not in get_parametros_vigentes(UID, "2026-10"))
with get_db() as conn:
    meta = conn.execute("SELECT tipo_dado, descricao FROM parametros_vigentes WHERE unidade_id=? AND parametro='aluguel_minimo'",
                        (UID,)).fetchone()
checar("7j. metadados do parâmetro (moeda / rótulo) gravados",
       meta["tipo_dado"] == "moeda" and meta["descricao"] == "Aluguel Mínimo")


print("=" * 70)
print("8 — Fechamento: Calcular (inclusive faturamento zero) pela interface")
print("=" * 70)
from streamlit.testing.v1 import AppTest
_PROBES: list[str] = []
atexit.register(lambda: [os.remove(p) for p in _PROBES if os.path.exists(p)])


def _probe(nome: str, corpo: str) -> str:
    path = os.path.join(_REPO_ROOT, "tests", f"_probe_faixa_{nome}.py")
    with open(path, "w") as f:
        f.write(f'''
import os
os.environ["DATA_DIR"] = {_SCRATCH!r}
import sys
sys.path.insert(0, {_REPO_ROOT!r})
import streamlit as st
{corpo}
''')
    _PROBES.append(path)
    return path


def abrir_unidade(uid, mes):
    at = AppTest.from_file(_probe("fech", f'st.session_state.selected_unit = {uid!r}\n'
                                          f'from app.ui.fechamento import tela_fechamento\ntela_fechamento({mes!r})'),
                           default_timeout=90)
    at.run()
    return at


def texto_dataframes(at):
    return "\n".join(str(d.value) for d in at.dataframe)


at8 = abrir_unidade(UID, MES)
checar("8a. tela da unidade abre sem exceção", len(at8.exception) == 0)
checar("8b. NÃO exibe Ponto de Equilíbrio (modelo não usa PE)",
       not any("Ponto de Equilíbrio" in (n.label or "") for n in at8.number_input))
campo_fat = next(n for n in at8.number_input if n.key == f"fat_{UID}")

campo_fat.set_value(0.0)
next(b for b in at8.button if b.key == f"act_calc_{UID}").click()
at8.run()
checar("8c. Calcular com faturamento ZERO é aceito (sem 'Informe o faturamento')",
       not any("Informe o faturamento" in str(e.value) for e in at8.error) and len(at8.exception) == 0)
txt = texto_dataframes(at8)
checar("8d. memória de cálculo na tela: Aluguel Devido 2.500,00 e faixa Mínimo",
       "Aluguel Devido" in txt and "2.500,00" in txt and "ATÉ o limite" in txt)
checar("8e. memória na tela NÃO tem linha 'Resultado' nem 'Repasse / Aluguel'",
       "Resultado" not in txt and "Repasse / Aluguel" not in txt)
checar("8f. aviso de faturamento zero exibido", any("Faturamento zero informado" in str(w.value) for w in at8.warning))

for fat, esperado, trecho in [(30000.0, "2.500,00", "ATÉ o limite"), (50000.0, "2.500,00", "ATÉ o limite"),
                              (50000.01, "5.000,00", "SUPERIOR"), (62340.0, "5.000,00", "SUPERIOR")]:
    at8.number_input(key=f"fat_{UID}").set_value(fat)
    at8.button(key=f"act_calc_{UID}").click()
    at8.run()
    t = texto_dataframes(at8)
    checar(f"8g. UI: faturamento {fat:,.2f} -> Aluguel Devido {esperado} ({trecho})",
           len(at8.exception) == 0 and esperado in t and trecho in t)


print("=" * 70)
print("9 — Aprovação, PDF e regeneração do PDF aprovado")
print("=" * 70)
from app.ui import fechamento as fch
u_cfg = get_unit_com_params(UID, MES)
r_apr = fch._aprovar_unidade(UID, MES, u_cfg, 62340.00, None, {})
checar("9a. aprovação devolve aluguel 5.000,00", r_apr.aluguel_calculado == 5000.00)
with get_db() as conn:
    lanc = conn.execute("SELECT status, faturamento, resultado_json FROM lancamentos WHERE unidade_id=? AND mes_referencia=?",
                        (UID, MES)).fetchone()
checar("9b. lançamento aprovado persistido", lanc["status"] == "aprovado" and lanc["faturamento"] == 62340.00)
rj = json.loads(lanc["resultado_json"])
checar("9c. parâmetros usados congelados no lançamento (extras)",
       rj["extras"]["limite_faturamento"] == 50000.0 and rj["extras"]["faixa_aplicada"] == "superior")
unit_run = rm.get_unit_run(MES, UID)
checar("9d. workflow aprovado e PDF gerado", unit_run["status"] == "aprovado"
       and os.path.exists(unit_run["pdf_path"]))
pdf = unit_run["pdf_path"]
if TEM_PDFTOTEXT:
    t = pdf_texto(pdf)
    checar("9e. PDF: Receita Bruta 62.340,00, Total Aluguel R$ 5.000,00 e card 'Valor do Aluguel'",
           "Receita Bruta" in t and "62.340,00" in t and "R$ 5.000,00" in t
           and "Total Aluguel" in t and "valor do aluguel" in t.lower())
    checar("9f. PDF: rótulos dinâmicos das duas faixas com o limite congelado e traço na faixa não aplicada",
           "Aluguel Mínimo (até R$ 50.000,00)" in t and "Aluguel Faixa 2 (acima de R$ 50.000,00)" in t
           and "—" in t and "5.000,00" in t)
    checar("9f2. PDF: sem memória explicativa/limite/subtotal removidos da prestação",
           "Faixa aplicada" not in t and "SUPERIOR ao limite" not in t and "Limite de Faturamento" not in t
           and "Subtotal" not in t and "Faturamento Bruto Total" not in t)
    checar("9g. PDF: sem 'Resultado' em nenhum lugar (card, comparativo, prestação)",
           "Resultado" not in t)
else:
    print("[AVISO] pdftotext ausente: checagens de texto do PDF puladas")

# HTML (mesma origem do PDF)
from app.reporter import build_report_data
from app.renderer import render_html
rep = build_report_data(rm.load_resultado_from_db(MES, UID), MES)
html = render_html(rep)
checar("9h. ReportData: exibir_resultado=False e card/colunas de Resultado ocultos no HTML",
       rep.exibir_resultado is False and "Resultado da Operação" not in html and "<th>Resultado</th>" not in html)
checar("9i. cards: só Faturamento e 'Valor do Aluguel'; comparativo segue com coluna 'Aluguel Devido'",
       rep.cards.repasse_label == "Valor do Aluguel" and rep.comparativo_repasse_label == "Aluguel Devido"
       and "Valor do Aluguel" in html and "Aluguel Devido" in html)


def _linhas_prestacao(fat, mes=MES):
    r = build_report_data(calcular(UID, mes, fat), mes, somente_leitura=True)
    return [(l.descricao, l.valor, l.valor_texto, l.tipo) for l in r.prestacao.linhas]


L30 = _linhas_prestacao(30000.0)
checar("9i1. prestação abaixo do limite: exatamente 4 linhas, na ordem pedida",
       [l[0] for l in L30] == ["Receita Bruta", "Aluguel Mínimo (até R$ 50.000,00)",
                               "Aluguel Faixa 2 (acima de R$ 50.000,00)", "Total Aluguel"])
checar("9i2. abaixo do limite: Receita 30.000, Mínimo 2.500, Faixa 2 traço, Total 2.500",
       L30[0][1] == 30000.0 and L30[1][1] == 2500.0 and L30[1][2] is None
       and L30[2][1] is None and L30[2][2] == "—" and L30[3][1] == 2500.0 and L30[3][3] == "total")
L62 = _linhas_prestacao(62340.0)
checar("9i3. acima do limite: Receita 62.340, Mínimo traço, Faixa 2 5.000, Total 5.000 (substitutivo)",
       len(L62) == 4 and L62[0][1] == 62340.0 and L62[1][1] is None and L62[1][2] == "—"
       and L62[2][1] == 5000.0 and L62[2][2] is None and L62[3][1] == 5000.0)
checar("9i4. limite exato 50.000,00 -> mínimo; 50.000,01 -> faixa 2",
       _linhas_prestacao(50000.0)[1][1] == 2500.0 and _linhas_prestacao(50000.0)[2][2] == "—"
       and _linhas_prestacao(50000.01)[2][1] == 5000.0 and _linhas_prestacao(50000.01)[1][2] == "—")
html30 = render_html(build_report_data(calcular(UID, MES, 30000.0), MES, somente_leitura=True))
checar("9i5. HTML: traço na faixa não aplicada, 'R$ 2.500,00' no total, sem memória da faixa",
       ">—<" in html30.replace(" ", "").replace("\n", "") and "R$ 2.500,00" in html30
       and "Faixa aplicada" not in html30 and "Limite de Faturamento" not in html30)
checar("9i6. memória de cálculo preservada no lançamento (extras com limite, valores e faixa aplicada)",
       calcular(UID, MES, 62340.0).extras == {"aluguel_minimo": 2500.0, "limite_faturamento": 50000.0,
                                              "aluguel_faixa_superior": 5000.0, "faixa_aplicada": "superior"})
checar("9j. comparativo tem a competência aprovada com o aluguel correto",
       len(rep.comparativo_12m) == 1 and rep.comparativo_12m[0].repasse == 5000.00)

ver_antes = unit_run["version"]
pdf_bytes_antes = open(pdf, "rb").read()
rm.regenerar_pdf_aprovado(MES, UID)
run2 = rm.get_unit_run(MES, UID)
checar("9k. regeneração: continua aprovado, versão +1, PDF anterior arquivado",
       run2["status"] == "aprovado" and run2["version"] == ver_antes + 1
       and run2["last_approved_at"] == unit_run["last_approved_at"] and len(run2["versions"]) >= 1)
if TEM_PDFTOTEXT:
    checar("9l. PDF regenerado com o mesmo conteúdo (Total R$ 5.000,00, Faixa 2 acima de R$ 50.000,00)",
           "R$ 5.000,00" in pdf_texto(run2["pdf_path"])
           and "Aluguel Faixa 2 (acima de R$ 50.000,00)" in pdf_texto(run2["pdf_path"]))

# Histórico anual do relatório quando há cache (colunas sem Resultado)
UID_H = "t_faixa_hist"
criar_unidade(UID_H, "Faixa Histórico", "Contratante Teste", "2025-01-01", TIPO)
salvar_parametros(UID_H, "2025-01", dict(ok_params), alterado_por="teste")
with get_db() as conn:
    conn.execute("INSERT INTO historico_anual (unidade_id, ano, dados_json) VALUES (?,?,?)",
                 (UID_H, 2025, json.dumps({"faturamento": 600000.0, "resultado": 0.0,
                                           "aluguel_calculado": 40000.0, "quantidade_meses": 12})))
load_units(force=True)
r_h = calcular(UID_H, "2026-02", 40000.0)
rep_h = build_report_data(r_h, "2026-02")
checar("9m. Histórico anual do modelo: colunas Faturamento e Aluguel Devido (sem Resultado)",
       rep_h.historico.colunas == ["Faturamento", "Aluguel Devido"]
       and rep_h.historico.linhas[0].valores["Aluguel Devido"] == 40000.0)
checar("9n. histórico anual inclui a competência corrente (em memória) como nos demais modelos",
       rep_h.historico.linhas[-1].ano == 2026 and rep_h.historico.linhas[-1].valores["Aluguel Devido"] == 2500.0)


print("=" * 70)
print("10 — Alteração de vigência sem impacto retroativo")
print("=" * 70)
lanc_antes = lanc["resultado_json"]
salvar_parametros(UID, "2026-12", {"aluguel_minimo": 3000.0, "limite_faturamento": 60000.0,
                                    "aluguel_faixa_superior": 7000.0}, alterado_por="teste_admin")
load_units(force=True)
checar("10a. novembro continua com os parâmetros antigos",
       get_parametros_vigentes(UID, "2026-11")["limite_faturamento"] == 50000.0)
checar("10b. dezembro usa os novos", get_parametros_vigentes(UID, "2026-12")["limite_faturamento"] == 60000.0)
checar("10c. recalcular novembro (mesmo faturamento) segue 5.000,00 e dezembro muda (62.340 > 60.000 -> 7.000)",
       calcular(UID, "2026-11", 62340.0).aluguel_calculado == 5000.0
       and calcular(UID, "2026-12", 62340.0).aluguel_calculado == 7000.0)
checar("10d. 55.000 em dezembro cai no mínimo novo (3.000), em novembro na faixa superior (5.000)",
       calcular(UID, "2026-12", 55000.0).aluguel_calculado == 3000.0
       and calcular(UID, "2026-11", 55000.0).aluguel_calculado == 5000.0)
with get_db() as conn:
    lanc_depois = conn.execute("SELECT resultado_json FROM lancamentos WHERE unidade_id=? AND mes_referencia=?",
                               (UID, MES)).fetchone()["resultado_json"]
checar("10e. lançamento aprovado de novembro intocado pela mudança futura", lanc_depois == lanc_antes)
rm.regenerar_pdf_aprovado(MES, UID)
if TEM_PDFTOTEXT:
    t = pdf_texto(rm.get_unit_run(MES, UID)["pdf_path"])
    checar("10f. PDF de novembro regenerado DEPOIS da mudança: rótulos com limite 50.000,00 e 5.000,00 (não 60.000/7.000)",
           "até R$ 50.000,00" in t and "acima de R$ 50.000,00" in t and "5.000,00" in t
           and "60.000,00" not in t and "7.000,00" not in t)
html_nov = render_html(build_report_data(rm.load_resultado_from_db(MES, UID), MES, somente_leitura=True))
checar("10g. HTML de novembro lê o congelado em extras, não a vigência de hoje",
       "50.000,00" in html_nov and "60.000,00" not in html_nov)


print("=" * 70)
print("11 — Tela 'Competências anteriores' e Administração")
print("=" * 70)
at11 = abrir_unidade(UID, MES)
txt11 = "\n".join(str(d.value) for d in at11.dataframe)
checar("11a. Competências anteriores sem exceção", len(at11.exception) == 0)
df_hist = next((d.value for d in at11.dataframe if "Aluguel/Repasse" in list(d.value.index)), None)
checar("11b. Competências anteriores existe e SEM linha 'Resultado' para o modelo",
       df_hist is not None and "Resultado" not in list(df_hist.index) and "Aluguel/Repasse" in list(df_hist.index))

at_novo = AppTest.from_file(_probe("admin_novo",
    'st.session_state.admin_view = "nova"\n'
    'from app.ui.administracao import tela_administracao_unidades\ntela_administracao_unidades()'),
    default_timeout=60)
at_novo.run()
opcoes = [o for s in at_novo.selectbox for o in s.options]
checar("11c. Administração > Nova unidade oferece 'Aluguel fixo por faixa de faturamento'",
       "Aluguel fixo por faixa de faturamento" in opcoes and len(at_novo.exception) == 0)

at_adm = AppTest.from_file(_probe("admin_editar",
    f'st.session_state.admin_view = "editar"\nst.session_state.admin_editar_uid = {UID!r}\n'
    'from app.ui.administracao import tela_administracao_unidades\ntela_administracao_unidades()'),
    default_timeout=60)
at_adm.run()
labels = [n.label for n in at_adm.number_input]
checar("11d. Administração > Parâmetros mostra os 3 campos (moeda, obrigatórios)",
       any(l.startswith("Aluguel Mínimo *") for l in labels)
       and any(l.startswith("Limite de Faturamento Bruto *") for l in labels)
       and any(l.startswith("Aluguel da Faixa Superior *") for l in labels) and len(at_adm.exception) == 0)
checar("11e. sem campos de imposto/ponto de equilíbrio/custos",
       not any(("Alíquota" in l or "Ponto de Equil" in l) for l in labels))
checar("11f. valores válidos: botão Salvar habilitado",
       not at_adm.button(key=f"param_salvar_{UID}").disabled)
sup = next(n for n in at_adm.number_input if n.label.startswith("Aluguel da Faixa Superior"))
sup.set_value(100.0)         # < mínimo
at_adm.run()
checar("11g. faixa superior < mínimo: erro na tela e Salvar desabilitado",
       any("maior ou igual" in str(e.value) for e in at_adm.error)
       and at_adm.button(key=f"param_salvar_{UID}").disabled)


print()
if _falhas:
    print(f"{len(_falhas)} FALHA(S):")
    for f in _falhas:
        print("  -", f)
    sys.exit(1)
print("Todas as verificações passaram.")

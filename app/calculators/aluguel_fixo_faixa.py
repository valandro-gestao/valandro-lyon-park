"""
Calculadora ALUGUEL_FIXO_FAIXA_FATURAMENTO — "Aluguel fixo por faixa de faturamento".

Modelo contratual de aluguel FIXO com duas faixas, escolhidas pelo faturamento
bruto total do mês (nenhum valor de contrato específico mora neste módulo —
os três parâmetros vêm de `cfg`, com vigência por competência):

    aluguel_minimo          devido sempre que o faturamento NÃO supera o limite
                            (inclusive faturamento zero ou operação deficitária)
    limite_faturamento      limite de faturamento bruto total do mês
    aluguel_faixa_superior  devido, EM SUBSTITUIÇÃO ao mínimo (não cumulativo),
                            quando o faturamento supera ESTRITAMENTE o limite

Regra de cálculo:
    faturamento <= limite  ->  aluguel = aluguel_minimo
    faturamento >  limite  ->  aluguel = aluguel_faixa_superior

Premissas (aprovadas):
  - Base de comparação = campo "Faturamento" padrão da plataforma (o mesmo das
    demais unidades; na integração Aucon, é o bruto MENOS cancelamentos),
    sem dedução de impostos, taxas ou despesas — este modelo não tem alíquota,
    ponto de equilíbrio nem custos, e o aluguel não depende do resultado.
  - A comparação é feita em CENTAVOS inteiros (Decimal), nunca em ponto
    flutuante: R$ 50.000,00 -> mínimo; R$ 50.000,01 -> faixa superior.
  - Sem "Resultado da Operação": o modelo não tem esse conceito. O campo
    `resultado` do `ResultadoUnidade` fica 0.0 apenas por exigência do
    contrato interno, e `extras["faixa_aplicada"]` marca (orientado a dado) que
    toda a apresentação deve ocultá-lo — ver app.reporter e app.ui.fechamento.

Os três parâmetros efetivamente usados ficam congelados em `extras`, de modo
que a memória de cálculo de um lançamento aprovado nunca depende dos
parâmetros vigentes no futuro.
"""
from decimal import Decimal, ROUND_HALF_UP

from app.models import ResultadoUnidade
from app.calculadora_schema import TIPO_ALUGUEL_FIXO_FAIXA, validar_parametros


def _centavos(valor) -> int:
    """Valor monetário -> centavos inteiros (arredondamento comercial)."""
    d = Decimal(str(valor)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return int(d * 100)


def calcular_aluguel_fixo_faixa(cfg: dict, mes: str, faturamento: float,
                                **kwargs) -> ResultadoUnidade:
    erros = validar_parametros(TIPO_ALUGUEL_FIXO_FAIXA, cfg)
    if erros:
        raise ValueError(
            "Configuração do modelo 'Aluguel fixo por faixa de faturamento' inválida: "
            + " ".join(erros)
        )

    fat_c = _centavos(faturamento)
    minimo_c = _centavos(cfg["aluguel_minimo"])
    limite_c = _centavos(cfg["limite_faturamento"])
    superior_c = _centavos(cfg["aluguel_faixa_superior"])

    acima_do_limite = fat_c > limite_c
    devido_c = superior_c if acima_do_limite else minimo_c

    return ResultadoUnidade(
        unidade_id=cfg["id"],
        mes_referencia=mes,
        faturamento=fat_c / 100,
        subtotal=fat_c / 100,
        resultado=0.0,
        aluguel_calculado=devido_c / 100,
        extras={
            "aluguel_minimo": minimo_c / 100,
            "limite_faturamento": limite_c / 100,
            "aluguel_faixa_superior": superior_c / 100,
            "faixa_aplicada": "superior" if acima_do_limite else "minimo",
        },
    )

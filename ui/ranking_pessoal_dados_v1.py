"""Classificação semanal de tempo efetivo; projeção somente leitura."""
from datetime import date, timedelta
from ui import tempo_historico_dados_v1 as fonte


def _consultar_fonte(caminho_banco, hoje, segunda):
    """Usa a API pública da versão instalada, sem alterar a fonte."""
    def inicio(primeiro):
        return date.fromisoformat(primeiro) if primeiro else segunda

    combinada = getattr(fonte, 'consultar_resumo_serie', None)
    if callable(combinada):
        return combinada(
            caminho_banco, hoje=hoje, agrupamento='semana', concurso_id=None,
            origem='todos', intervalo=lambda primeiro: (inicio(primeiro), hoje))

    # Versão de produção: leituras independentes. Reconciliar os resumos
    # anterior e posterior e a série, repetindo em caso de alteração concorrente.
    argumentos = dict(concurso_id=None, origem='todos')
    for _ in range(3):
        antes = fonte.consultar_resumo(caminho_banco, hoje=hoje, **argumentos)
        serie = fonte.consultar_serie(
            caminho_banco, inicio=inicio(antes['primeiro_registro']), fim=hoje,
            agrupamento='semana', **argumentos)
        depois = fonte.consultar_resumo(caminho_banco, hoje=hoje, **argumentos)
        origens = depois['origens_total']
        atual = next((l['liquido'] for l in serie['linhas']
                      if l['inicio'] == segunda.isoformat()), 0)
        anterior = next((l['liquido'] for l in serie['linhas']
                         if l['inicio'] == (segunda-timedelta(days=7)).isoformat()), 0)
        if (antes == depois
                and serie['primeiro_registro'] == depois['primeiro_registro']
                and serie['total_segundos'] == depois['total']
                and serie['total_baterias'] == origens['baterias']
                and serie['total_manual'] == origens['manual']
                and serie['revisoes_manuais'] == origens['revisoes']
                and atual == depois['semana']
                and anterior == depois['semana_anterior']):
            return depois, serie
    raise RuntimeError('O histórico de tempo mudou durante a consulta. Tente atualizar novamente.')

def consultar_ranking(caminho_banco, hoje=None):
    hoje = hoje or date.today()
    segunda = hoje - timedelta(days=hoje.weekday())
    resumo, serie = _consultar_fonte(caminho_banco, hoje, segunda)
    semanas = []
    atual = {'inicio': segunda.isoformat(), 'fim': (segunda+timedelta(days=6)).isoformat(),
             'segundos': 0, 'registrada': False, 'provisoria': True, 'posicao': None}
    for linha in serie['linhas']:
        inicio = date.fromisoformat(linha['inicio'])
        segundos = int(linha['liquido'])
        if segundos < 0:
            raise ValueError('Tempo efetivo negativo.')
        semana = {'inicio': linha['inicio'], 'fim': (inicio+timedelta(days=6)).isoformat(),
                  'segundos': segundos, 'registrada': bool(linha['tem_registro']),
                  'provisoria': inicio == segunda, 'posicao': None}
        if inicio == segunda:
            atual = semana
        if semana['registrada'] and segundos > 0:
            semanas.append(semana)
    if sum(s['segundos'] for s in semanas) != resumo['total']:
        raise ValueError('Divergência com o resumo oficial de tempo.')
    semanas.sort(key=lambda s: (s['segundos'], s['inicio']), reverse=True)
    anterior = None
    for i, s in enumerate(semanas, 1):
        s['posicao'] = i if s['segundos'] != anterior else posicao
        posicao, anterior = s['posicao'], s['segundos']
    fechadas = [s for s in semanas if not s['provisoria']]
    recorde = fechadas[0] if fechadas else None
    return {'hoje': hoje.isoformat(), 'atual': atual, 'recorde': recorde,
            'semanas': semanas, 'total_segundos': resumo['total'],
            'primeiro_registro': resumo['primeiro_registro'],
            'superou': bool(recorde and atual['segundos'] > recorde['segundos'])}


def duracao(segundos):
    h, resto = divmod(int(segundos), 3600)
    m, s = divmod(resto, 60)
    return f'{h}h {m:02d}min' + (f' {s:02d}s' if s else '')


def periodo(semana):
    a, b = (date.fromisoformat(semana[k]) for k in ('inicio', 'fim'))
    return f'{a:%d/%m/%Y} – {b:%d/%m/%Y}'

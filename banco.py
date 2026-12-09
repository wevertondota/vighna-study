import sqlite3
import random
import json
import logging
import math
import re
import statistics
import unicodedata
import uuid
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

from espacamento import (
    calcular_sugestao_espacamento,
    obter_configuracao_queda_padrao,
    obter_tabela_padrao,
    normalizar_tabela_espacamento,
)
from fila_candidata import (
    ACTIVE_QUEUE_VERSION,
    ELIGIBLE_QUEUE_VERSION,
    SHADOW_QUEUE_VERSION,
    compare_shadow_queue,
)
from fila_observacao import (
    SIGNIFICANT_SHADOW_EVENTS,
    evaluate_queue_activation_readiness,
    observation_signature,
    summarize_snapshot_safety,
)
from analise_temporal import build_period, build_temporal_analytics_snapshot
from progresso_edital import build_syllabus_progress_snapshot
from regularidade import build_regularity_snapshot
from gamificacao import build_gamification_snapshot, ensure_gamification_schema
import microtemas as microtemas_engine
from statistics_core import StatisticsService
from statistics_core.models import METRIC_VERSION
from statistics_core.periods import statistical_timezone
from caminhos import CAMINHO_BANCO, PASTA_DADOS
from statistics_core.historico_retencao_segura_q_v1 import garantir_schema_preservacao
from cache_persistente import (
    garantir_schema_cache_persistente,
    obter_ou_calcular as obter_ou_calcular_cache_persistente,
    invalidar_memoria as invalidar_cache_persistente_memoria,
    suspender_revisoes_cache,
)


PASTA_APLICACAO = PASTA_DADOS
LOGGER = logging.getLogger(__name__)


def _chave_periodo_cache(periodo):
    if periodo is None:
        return "all"
    inicio = getattr(periodo, "start", None)
    fim = getattr(periodo, "end_exclusive", None)
    ident = getattr(periodo, "identifier", None) or "period"
    return f"{ident}:{inicio.isoformat() if inicio else '-'}:{fim.isoformat() if fim else '-'}"


CTB_NOME_OFICIAL = "Código de Trânsito Brasileiro"
CTB_SIGLA = "CTB"
CTB_NOME_EXIBICAO = f"{CTB_NOME_OFICIAL} ({CTB_SIGLA})"
CTB_ALIASES = (
    CTB_SIGLA,
    CTB_NOME_OFICIAL,
    CTB_NOME_EXIBICAO,
)


def conectar():
    conexao = sqlite3.connect(CAMINHO_BANCO, timeout=10)
    conexao.execute("PRAGMA foreign_keys = ON")
    conexao.execute("PRAGMA busy_timeout = 5000")
    conexao.execute("PRAGMA temp_store = MEMORY")
    return conexao


def obter_servico_estatistico():
    """Retorna a fonte central de metricas ligada ao banco ativo."""
    return StatisticsService(conectar)


def obter_metricas_globais_nucleo(concurso_id=None, periodo=None):
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    chave = f"nucleo:global:{concurso_id}:{_chave_periodo_cache(periodo)}"
    return obter_ou_calcular_cache_persistente(
        conectar,
        chave,
        lambda: obter_servico_estatistico().get_global_metrics(
            concurso_id,
            periodo,
        ).to_dict(),
        concurso_id=concurso_id,
        dominios=("academico", "catalogo", "configuracao"),
    )


def obter_metricas_topico_nucleo(topico_id, concurso_id=None, periodo=None):
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    return obter_servico_estatistico().get_topic_metrics(
        int(topico_id),
        int(concurso_id),
        periodo,
    ).to_dict()


def obter_metricas_periodo_nucleo(
    data_inicio,
    data_fim_inclusivo,
    concurso_id=None,
):
    """Adapta datas inclusivas da UI para o intervalo semiaberto oficial."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    inicio = date.fromisoformat(str(data_inicio)[:10])
    fim_exclusivo = date.fromisoformat(str(data_fim_inclusivo)[:10]) + timedelta(days=1)
    return obter_servico_estatistico().get_period_metrics(
        inicio,
        fim_exclusivo,
        int(concurso_id),
    ).to_dict()


def obter_progresso_topicos_nucleo(concurso_id=None):
    """Compatibilidade: retorna os tópicos do snapshot oficial de progresso."""
    return obter_snapshot_progresso_edital(concurso_id)["topicos"]


def obter_snapshot_progresso_edital(concurso_id=None, capturar=True):
    """Snapshot V2 compartilhado e persistido por revisão da base."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)

    def calcular():
        with conectar() as conexao:
            linhas = conexao.execute(
                """
                SELECT
                    t.id,
                    d.id,
                    d.nome,
                    t.nome,
                    COALESCE(tc.importancia, 3),
                    c.proxima_revisao
                FROM topicos t
                JOIN disciplinas d ON d.id = t.disciplina_id
                JOIN disciplina_concurso_inclusao dc
                    ON dc.disciplina_id = d.id
                    AND dc.concurso_id = ?
                    AND dc.incluido = 1
                    AND COALESCE(dc.pausado, 0) = 0
                JOIN topico_concurso_importancia tc
                    ON tc.topico_id = t.id
                    AND tc.concurso_id = ?
                    AND tc.incluido = 1
                    AND COALESCE(tc.pausado, 0) = 0
                LEFT JOIN controle_topico c ON c.topico_id = t.id
                ORDER BY d.nome COLLATE NOCASE, t.nome COLLATE NOCASE
                """,
                (concurso_id, concurso_id),
            ).fetchall()

        catalogo = [
            {
                "topico_id": int(linha[0]),
                "disciplina_id": int(linha[1]),
                "disciplina": linha[2],
                "topico": linha[3],
                "importancia": int(linha[4] or 3),
                "proxima_revisao": linha[5],
            }
            for linha in linhas
        ]
        servico = obter_servico_estatistico()
        disciplina_ids = sorted({int(linha[1]) for linha in linhas})
        # get_hierarchy_metrics substitui get_topic_metrics_batch,
        # get_subject_metrics_batch e get_global_metrics por uma única leitura compartilhada.
        hierarquia = servico.get_hierarchy_metrics(
            concurso_id,
            topic_ids=[int(linha[0]) for linha in linhas],
            subject_ids=disciplina_ids,
        )
        return build_syllabus_progress_snapshot(
            concurso_id,
            catalogo,
            hierarquia["topics"],
            hierarquia["subjects"],
            hierarquia["global"],
        ).to_dict()

    snapshot = obter_ou_calcular_cache_persistente(
        conectar,
        f"progresso:v2:{concurso_id}",
        calcular,
        concurso_id=concurso_id,
        dominios=("academico", "catalogo", "configuracao"),
    )
    if capturar:
        capturar_snapshot_progresso_diario(snapshot=snapshot)
    return snapshot


def obter_snapshot_regularidade(data_referencia=None):
    """Resumo global de hábito com cache persistente por dia/revisão."""
    if data_referencia is None:
        referencia = datetime.now(statistical_timezone()).date()
    elif isinstance(data_referencia, datetime):
        referencia = data_referencia.date()
    elif isinstance(data_referencia, date):
        referencia = data_referencia
    else:
        referencia = date.fromisoformat(str(data_referencia)[:10])

    chave = f"regularidade:v2:{referencia.isoformat()}"

    def calcular():
        meta_dias = max(
            0,
            min(7, obter_configuracao_int("meta_dias_estudo_semanal", 0)),
        )
        return build_regularity_snapshot(
            conectar,
            as_of=referencia,
            target_days_per_week=meta_dias,
        ).to_dict()

    return obter_ou_calcular_cache_persistente(
        conectar,
        chave,
        calcular,
        concurso_id=0,
        dominios=("academico", "configuracao", "foco"),
    )


def obter_snapshot_gamificacao(
    concurso_id=None,
    data_referencia=None,
    *,
    progresso_snapshot=None,
    regularidade_snapshot=None,
    sincronizar=True,
):
    """Resumo motivacional global + marcos do perfil ativo.

    A gamificação é uma camada secundária: escreve somente em sua própria
    tabela de eventos e nunca interfere em domínio, fila ou agendamento.
    """
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    if progresso_snapshot is None:
        progresso_snapshot = obter_snapshot_progresso_edital(
            concurso_id, capturar=False
        )
    if regularidade_snapshot is None:
        regularidade_snapshot = obter_snapshot_regularidade(data_referencia)
    referencia = None
    if data_referencia is not None:
        if isinstance(data_referencia, (date, datetime)):
            referencia = data_referencia
        else:
            referencia = date.fromisoformat(str(data_referencia)[:10])
    return build_gamification_snapshot(
        conectar,
        concurso_id,
        progresso_snapshot,
        regularidade_snapshot,
        as_of=referencia,
        synchronize=bool(sincronizar),
    ).to_dict()


def obter_analise_temporal(
    concurso_id=None,
    dias=30,
    data_inicio=None,
    data_fim_inclusivo=None,
):
    """Adaptador temporal com warm cache persistente e revisionado."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    if data_inicio is not None or data_fim_inclusivo is not None:
        periodo = build_period(
            start=date.fromisoformat(str(data_inicio)[:10]),
            end_inclusive=date.fromisoformat(str(data_fim_inclusivo)[:10]),
        )
    else:
        periodo = build_period(days=int(dias or 30))

    chave = f"temporal:v2:{concurso_id}:{_chave_periodo_cache(periodo)}"
    return obter_ou_calcular_cache_persistente(
        conectar,
        chave,
        lambda: build_temporal_analytics_snapshot(
            conectar,
            concurso_id,
            periodo,
            obter_servico_estatistico(),
        ).to_dict(),
        concurso_id=concurso_id,
        dominios=("academico", "catalogo", "configuracao", "foco"),
    )


def _campos_snapshot_progresso(snapshot):
    return {
        "total_topics": int(snapshot.get("total_topics") or 0),
        "started_topics": int(snapshot.get("started_topics") or 0),
        "topic_coverage_rate": snapshot.get("topic_coverage_rate"),
        "question_coverage_rate": snapshot.get("question_coverage_rate"),
        "insufficient_evidence_topics": int(
            snapshot.get("insufficient_evidence_topics") or 0
        ),
        "low_evidence_topics": int(snapshot.get("low_evidence_topics") or 0),
        "moderate_evidence_topics": int(
            snapshot.get("moderate_evidence_topics") or 0
        ),
        "high_evidence_topics": int(snapshot.get("high_evidence_topics") or 0),
        "sufficient_evidence_rate": snapshot.get("sufficient_evidence_rate"),
        "consolidated_topics": int(snapshot.get("consolidated_topics") or 0),
        "consolidated_rate": snapshot.get("consolidated_rate"),
        "global_mastery_score": snapshot.get("global_mastery_score"),
        "global_mastery_state": str(
            snapshot.get("global_mastery_state") or "insufficient_data"
        ),
    }


def capturar_snapshot_progresso_diario(
    concurso_id=None,
    snapshot=None,
    captured_at=None,
):
    """Persiste somente estados reais, com no maximo uma linha por dia/versao.

    Refresh sem mudanca e no-op. Se um evento academico ou alteracao de
    catalogo mudar o estado no mesmo dia, a linha do dia e atualizada.
    """
    if snapshot is None:
        if concurso_id is None:
            concurso_id = obter_concurso_ativo()[0]
        snapshot = obter_snapshot_progresso_edital(concurso_id, capturar=False)
    concurso_id = int(snapshot.get("concurso_id") or concurso_id)
    timezone = statistical_timezone()
    if captured_at is None:
        instante = datetime.now(timezone)
    elif isinstance(captured_at, datetime):
        instante = (
            captured_at.replace(tzinfo=timezone)
            if captured_at.tzinfo is None
            else captured_at.astimezone(timezone)
        )
    else:
        instante = datetime.fromisoformat(str(captured_at).replace("Z", "+00:00"))
        if instante.tzinfo is None:
            instante = instante.replace(tzinfo=timezone)
        instante = instante.astimezone(timezone)

    data_snapshot = instante.date().isoformat()
    captured_text = instante.isoformat(timespec="seconds")
    snapshot_version = str(snapshot.get("snapshot_version") or "syllabus_progress_v2")
    campos = _campos_snapshot_progresso(snapshot)
    nomes = list(campos)
    valores = [campos[nome] for nome in nomes]

    with closing(conectar()) as conexao:
        existente = conexao.execute(
            f"""
            SELECT id, {', '.join(nomes)}
            FROM progresso_snapshots_diarios
            WHERE concurso_id = ? AND data = ?
              AND metric_version = ? AND snapshot_version = ?
            """,
            (concurso_id, data_snapshot, METRIC_VERSION, snapshot_version),
        ).fetchone()
        if existente is not None and tuple(existente[1:]) == tuple(valores):
            return {
                "id": int(existente[0]),
                "created": False,
                "updated": False,
                "data": data_snapshot,
            }

        placeholders = ", ".join("?" for _ in nomes)
        updates = ", ".join(f"{nome} = excluded.{nome}" for nome in nomes)
        cursor = conexao.execute(
            f"""
            INSERT INTO progresso_snapshots_diarios (
                concurso_id, data, captured_at, metric_version,
                snapshot_version, {', '.join(nomes)}
            ) VALUES (?, ?, ?, ?, ?, {placeholders})
            ON CONFLICT(concurso_id, data, metric_version, snapshot_version)
            DO UPDATE SET captured_at = excluded.captured_at, {updates}
            """,
            (
                concurso_id,
                data_snapshot,
                captured_text,
                METRIC_VERSION,
                snapshot_version,
                *valores,
            ),
        )
        row = conexao.execute(
            """
            SELECT id FROM progresso_snapshots_diarios
            WHERE concurso_id = ? AND data = ?
              AND metric_version = ? AND snapshot_version = ?
            """,
            (concurso_id, data_snapshot, METRIC_VERSION, snapshot_version),
        ).fetchone()
        conexao.commit()
        return {
            "id": int(row[0] if row else cursor.lastrowid),
            "created": existente is None,
            "updated": existente is not None,
            "data": data_snapshot,
        }


def comparar_metricas_nucleo_topico(topico_id, concurso_id=None):
    """Compara legado e contrato 1 sem escolher silenciosamente um deles."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    topico_id = int(topico_id)
    concurso_id = int(concurso_id)
    antigo = obter_indice_dominio_topico(topico_id, concurso_id)
    novo = obter_servico_estatistico().get_topic_metrics(topico_id, concurso_id)

    def valor(chave):
        return novo.value(chave)

    pares = {
        "dominio": (antigo.get("score"), valor("mastery_score")),
        "taxa_acerto": (antigo.get("desempenho_base"), valor("accuracy_rate")),
        "cobertura": (antigo.get("cobertura"), valor("question_coverage_rate")),
        "desempenho_recente": (
            antigo.get("desempenho_recente"),
            valor("recent_performance_rate"),
        ),
        "revisoes": (antigo.get("revisoes"), valor("completed_review_count")),
    }
    diferencas = {}
    for chave, (valor_antigo, valor_novo) in pares.items():
        delta = None
        if valor_antigo is not None and valor_novo is not None:
            delta = float(valor_novo) - float(valor_antigo)
        diferencas[chave] = {
            "valor_antigo": valor_antigo,
            "valor_nucleo": valor_novo,
            "delta": delta,
        }
    return {
        "topico_id": topico_id,
        "concurso_id": concurso_id,
        "versao_antiga": antigo.get("versao_indice", "dominio_v2"),
        "versao_nucleo": "1",
        "diferencas": diferencas,
        "estado_evidencia": novo.metric("evidence_level").to_dict(),
    }


def criar_banco():
    # O context manager nativo do sqlite confirma ou reverte a transação, mas
    # não fecha a conexão. O fechamento explícito evita bloquear bancos
    # temporários no Windows após a migração.
    with closing(conectar()) as conexao, conexao:
        # Se os gatilhos de cache já existem de uma abertura anterior, suspenda
        # seus contadores durante as migrações idempotentes do startup.
        suspender_revisoes_cache(conexao, True)

        # Ajustes seguros para uso local: WAL reduz bloqueios entre leituras e
        # escritas curtas; NORMAL evita sincronizações excessivas sem abrir mão
        # da durabilidade esperada do SQLite em desktop.
        try:
            conexao.execute("PRAGMA journal_mode = WAL")
            conexao.execute("PRAGMA synchronous = NORMAL")
        except sqlite3.DatabaseError:
            pass

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS disciplinas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL UNIQUE
            )
        """)

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS topicos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                disciplina_id INTEGER NOT NULL,
                nome TEXT NOT NULL,
                UNIQUE (disciplina_id, nome),
                FOREIGN KEY (disciplina_id)
                    REFERENCES disciplinas(id)
                    ON DELETE CASCADE
            )
        """)

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS revisoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topico_id INTEGER NOT NULL,
                concurso_id INTEGER,
                data TEXT NOT NULL,
                questoes INTEGER NOT NULL,
                acertos INTEGER NOT NULL,
                observacao TEXT,
                texto_erros TEXT,
                continuacao TEXT,
                FOREIGN KEY (topico_id)
                    REFERENCES topicos(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (concurso_id)
                    REFERENCES concursos(id)
                    ON DELETE SET NULL
            )
        """)

        colunas_revisoes = {
            linha[1]
            for linha in conexao.execute(
                "PRAGMA table_info(revisoes)"
            ).fetchall()
        }

        if "origem" not in colunas_revisoes:
            conexao.execute(
                """
                ALTER TABLE revisoes
                ADD COLUMN origem TEXT NOT NULL DEFAULT 'manual'
                """
            )

        if "confianca" not in colunas_revisoes:
            conexao.execute(
                """
                ALTER TABLE revisoes
                ADD COLUMN confianca TEXT
                """
            )

        if "sessao_questoes_id" not in colunas_revisoes:
            conexao.execute(
                """
                ALTER TABLE revisoes
                ADD COLUMN sessao_questoes_id INTEGER
                """
            )

        if "concurso_id" not in colunas_revisoes:
            # SQLite nao permite adicionar uma FK retroativa por ALTER TABLE.
            # Bancos existentes recebem o vinculo logico validado pela
            # aplicacao; bancos novos recebem tambem a FK declarativa acima.
            conexao.execute(
                "ALTER TABLE revisoes ADD COLUMN concurso_id INTEGER"
            )

        # Histórico preciso de prazo: registros antigos permanecem explicitamente
        # sem validade histórica para não inferir datas que o banco não guardava.
        for coluna, definicao in (
            ("prevista_para", "TEXT"),
            ("realizada_em", "TEXT"),
            ("dias_atraso", "INTEGER"),
            ("prazo_historico_valido", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if coluna not in colunas_revisoes:
                conexao.execute(
                    f"ALTER TABLE revisoes ADD COLUMN {coluna} {definicao}"
                )

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS controle_topico (
                topico_id INTEGER PRIMARY KEY,
                revisoes_iniciais INTEGER NOT NULL DEFAULT 0,
                proxima_revisao TEXT,
                percentual_inicial REAL,
                importancia INTEGER NOT NULL DEFAULT 3,
                observacao_inicial TEXT,
                texto_erros_inicial TEXT,
                continuacao_inicial TEXT,
                FOREIGN KEY (topico_id)
                    REFERENCES topicos(id)
                    ON DELETE CASCADE
            )
        """)

        colunas_controle = {
            linha[1]
            for linha in conexao.execute(
                "PRAGMA table_info(controle_topico)"
            ).fetchall()
        }

        if "importancia" not in colunas_controle:
            conexao.execute(
                """
                ALTER TABLE controle_topico
                ADD COLUMN importancia INTEGER NOT NULL DEFAULT 3
                """
            )

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS configuracoes (
                chave TEXT PRIMARY KEY,
                valor TEXT NOT NULL
            )
        """)

        # Gamificação comportamental — isolada das métricas acadêmicas.
        ensure_gamification_schema(conexao)

        # Marco imutavel da migracao: revisoes ate este id sao historicas e
        # podem permanecer sem concurso. Apenas registros posteriores podem
        # caracterizar falha de linhagem nova.
        conexao.execute(
            """
            INSERT OR IGNORE INTO configuracoes (chave, valor)
            SELECT 'revisoes_linhagem_base_max_id',
                   CAST(COALESCE(MAX(id), 0) AS TEXT)
            FROM revisoes
            """
        )

        configuracoes_padrao = {
            "usar_importancia_fila": "1",
            "aplicar_penalizacao_queda": "1",
            "questoes_revisao_min_registro": "5",
            "questoes_revisao_min_agendamento": "10",
            "mostrar_modo_um_clique": "1",
            "calibracao_automatica_foco": "1",
            "aprender_decisoes_estudar_agora": "1",
            "motor_v5_peso_urgencia": "45",
            "motor_v5_peso_necessidade": "40",
            "motor_v5_peso_momento": "15",
            "motor_v5_proteger_revisoes_vencidas": "1",
        }

        for chave, valor in configuracoes_padrao.items():
            conexao.execute(
                """
                INSERT OR IGNORE INTO configuracoes (chave, valor)
                VALUES (?, ?)
                """,
                (chave, valor)
            )

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS prompts_ia (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                categoria TEXT,
                texto TEXT NOT NULL,
                criado_em TEXT NOT NULL
                    DEFAULT (datetime('now', 'localtime')),
                atualizado_em TEXT NOT NULL
                    DEFAULT (datetime('now', 'localtime'))
            )
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_prompts_ia_nome
            ON prompts_ia(nome COLLATE NOCASE)
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_prompts_ia_categoria
            ON prompts_ia(categoria COLLATE NOCASE)
        """)

        # ------------------------------------------------------
        # PAUSA & DESAFIOS
        # ------------------------------------------------------

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS jogos_resultados (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                jogo TEXT NOT NULL,
                pontuacao INTEGER NOT NULL DEFAULT 0,
                nivel INTEGER,
                duracao_segundos INTEGER,
                movimentos INTEGER,
                criado_em TEXT NOT NULL
                    DEFAULT (datetime('now', 'localtime'))
            )
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_jogos_resultados_jogo_data
            ON jogos_resultados(jogo, criado_em DESC)
        """)

        # ------------------------------------------------------
        # MODO FOCO
        # ------------------------------------------------------

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS sessoes_foco (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                inicio TEXT NOT NULL,
                fim TEXT,
                duracao_planejada INTEGER NOT NULL DEFAULT 0,
                duracao_efetiva INTEGER NOT NULL DEFAULT 0,
                disciplina_id INTEGER,
                topico_id INTEGER,
                disciplina_nome TEXT,
                topico_nome TEXT,
                tipo_atividade TEXT NOT NULL DEFAULT 'Estudo livre',
                concluida INTEGER NOT NULL DEFAULT 0,
                observacao TEXT,
                criado_em TEXT NOT NULL
                    DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (disciplina_id)
                    REFERENCES disciplinas(id)
                    ON DELETE SET NULL,
                FOREIGN KEY (topico_id)
                    REFERENCES topicos(id)
                    ON DELETE SET NULL
            )
        """)

        colunas_sessoes_foco = {
            linha[1]
            for linha in conexao.execute(
                "PRAGMA table_info(sessoes_foco)"
            ).fetchall()
        }

        if "meta_questoes" not in colunas_sessoes_foco:
            conexao.execute(
                """
                ALTER TABLE sessoes_foco
                ADD COLUMN meta_questoes INTEGER NOT NULL DEFAULT 0
                """
            )

        if "origem" not in colunas_sessoes_foco:
            conexao.execute(
                """
                ALTER TABLE sessoes_foco
                ADD COLUMN origem TEXT
                """
            )

        if "plano_chave" not in colunas_sessoes_foco:
            conexao.execute(
                """
                ALTER TABLE sessoes_foco
                ADD COLUMN plano_chave TEXT
                """
            )

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_sessoes_foco_inicio
            ON sessoes_foco(inicio DESC)
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_sessoes_foco_topico
            ON sessoes_foco(topico_id, inicio DESC)
        """)

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS migracoes (
                nome TEXT PRIMARY KEY,
                executada_em TEXT NOT NULL
            )
        """)

        disciplinas_padrao = [
            "Geral",
            "Direito Penal",
            "Direito Administrativo",
            CTB_NOME_OFICIAL,
            "Português",
            "Matemática",
            "Informática"
        ]

        # Em bancos novos, cria a estrutura inicial.
        # Depois disso, as disciplinas passam a ser totalmente
        # gerenciadas pelo usuário e uma disciplina excluída não
        # será recriada automaticamente ao abrir o programa.
        quantidade_disciplinas = conexao.execute(
            """
            SELECT COUNT(*)
            FROM disciplinas
            """
        ).fetchone()[0]

        if quantidade_disciplinas == 0:
            for nome in disciplinas_padrao:
                conexao.execute(
                    """
                    INSERT OR IGNORE INTO disciplinas (nome)
                    VALUES (?)
                    """,
                    (nome,)
                )

        # ------------------------------------------------------
        # PERFIS DE CONCURSO
        # ------------------------------------------------------

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS concursos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL UNIQUE,
                e_padrao INTEGER NOT NULL DEFAULT 0
            )
        """)

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS topico_concurso_importancia (
                topico_id INTEGER NOT NULL,
                concurso_id INTEGER NOT NULL,
                importancia INTEGER NOT NULL DEFAULT 3,
                incluido INTEGER NOT NULL DEFAULT 1,
                pausado INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (
                    topico_id,
                    concurso_id
                ),
                FOREIGN KEY (topico_id)
                    REFERENCES topicos(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (concurso_id)
                    REFERENCES concursos(id)
                    ON DELETE CASCADE
            )
        """)

        # Capítulos são conteúdos internos de um tópico (por exemplo, os
        # capítulos de um Título do Código Penal). Eles têm configuração
        # própria por perfil, mas não substituem o tópico pai na agenda.
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS capitulos_topico (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topico_id INTEGER NOT NULL,
                nome TEXT NOT NULL,
                ordem INTEGER NOT NULL DEFAULT 0,
                UNIQUE (topico_id, nome),
                FOREIGN KEY (topico_id)
                    REFERENCES topicos(id)
                    ON DELETE CASCADE
            )
        """)

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS capitulo_concurso_config (
                capitulo_id INTEGER NOT NULL,
                concurso_id INTEGER NOT NULL,
                dificuldade INTEGER NOT NULL DEFAULT 3,
                pausado INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (capitulo_id, concurso_id),
                FOREIGN KEY (capitulo_id)
                    REFERENCES capitulos_topico(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (concurso_id)
                    REFERENCES concursos(id)
                    ON DELETE CASCADE
            )
        """)

        # Registra capítulos-padrão removidos explicitamente pelo usuário.
        # Isso evita que estruturas automáticas (hoje usadas em Direito Penal)
        # recriem um capítulo que foi excluído pela interface.
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS capitulos_padrao_excluidos (
                topico_id INTEGER NOT NULL,
                nome_normalizado TEXT NOT NULL,
                excluido_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                PRIMARY KEY (topico_id, nome_normalizado),
                FOREIGN KEY (topico_id)
                    REFERENCES topicos(id)
                    ON DELETE CASCADE
            )
        """)

        colunas_topico_concurso = {
            linha[1]
            for linha in conexao.execute(
                "PRAGMA table_info(topico_concurso_importancia)"
            ).fetchall()
        }

        if "incluido" not in colunas_topico_concurso:
            conexao.execute(
                """
                ALTER TABLE topico_concurso_importancia
                ADD COLUMN incluido INTEGER NOT NULL DEFAULT 1
                """
            )

        if "pausado" not in colunas_topico_concurso:
            conexao.execute(
                """
                ALTER TABLE topico_concurso_importancia
                ADD COLUMN pausado INTEGER NOT NULL DEFAULT 0
                """
            )

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS disciplina_concurso_inclusao (
                disciplina_id INTEGER NOT NULL,
                concurso_id INTEGER NOT NULL,
                incluido INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (
                    disciplina_id,
                    concurso_id
                ),
                FOREIGN KEY (disciplina_id)
                    REFERENCES disciplinas(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (concurso_id)
                    REFERENCES concursos(id)
                    ON DELETE CASCADE
            )
        """)

        colunas_disciplina_concurso = {
            linha[1]
            for linha in conexao.execute(
                "PRAGMA table_info(disciplina_concurso_inclusao)"
            ).fetchall()
        }

        if "pausado" not in colunas_disciplina_concurso:
            conexao.execute(
                """
                ALTER TABLE disciplina_concurso_inclusao
                ADD COLUMN pausado INTEGER NOT NULL DEFAULT 0
                """
            )

        # ------------------------------------------------------
        # BANCO DE QUESTÕES
        # ------------------------------------------------------

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS questoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topico_id INTEGER NOT NULL,
                capitulo_id INTEGER,
                enunciado TEXT NOT NULL,
                explicacao TEXT,
                banca TEXT,
                ano INTEGER,
                fonte TEXT,
                dificuldade TEXT,
                tipo_questao TEXT NOT NULL DEFAULT 'MULTIPLA_ESCOLHA',
                ativa INTEGER NOT NULL DEFAULT 1,
                criado_em TEXT NOT NULL DEFAULT (
                    datetime('now', 'localtime')
                ),
                atualizado_em TEXT NOT NULL DEFAULT (
                    datetime('now', 'localtime')
                ),
                FOREIGN KEY (topico_id)
                    REFERENCES topicos(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (capitulo_id)
                    REFERENCES capitulos_topico(id)
                    ON DELETE SET NULL
            )
        """)

        colunas_questoes = {
            linha[1]
            for linha in conexao.execute(
                "PRAGMA table_info(questoes)"
            ).fetchall()
        }

        if "capitulo_id" not in colunas_questoes:
            conexao.execute(
                """
                ALTER TABLE questoes
                ADD COLUMN capitulo_id INTEGER
                """
            )

        if "tipo_questao" not in colunas_questoes:
            conexao.execute(
                """
                ALTER TABLE questoes
                ADD COLUMN tipo_questao TEXT NOT NULL DEFAULT 'MULTIPLA_ESCOLHA'
                """
            )

        # Compatibilidade: qualquer registro legado permanece múltipla escolha.
        conexao.execute(
            """
            UPDATE questoes
            SET tipo_questao = 'MULTIPLA_ESCOLHA'
            WHERE TRIM(COALESCE(tipo_questao, '')) = ''
            """
        )

        if "excluida" not in colunas_questoes:
            conexao.execute(
                """
                ALTER TABLE questoes
                ADD COLUMN excluida INTEGER NOT NULL DEFAULT 0
                """
            )

        if "excluida_em" not in colunas_questoes:
            conexao.execute(
                """
                ALTER TABLE questoes
                ADD COLUMN excluida_em TEXT
                """
            )

        if "analise_pendente" not in colunas_questoes:
            conexao.execute(
                """
                ALTER TABLE questoes
                ADD COLUMN analise_pendente INTEGER NOT NULL DEFAULT 0
                """
            )

        if "analise_solicitada_em" not in colunas_questoes:
            conexao.execute(
                """
                ALTER TABLE questoes
                ADD COLUMN analise_solicitada_em TEXT
                """
            )

        conexao.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_questoes_analise_pendente
            ON questoes(analise_pendente, id)
            """
        )

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS alternativas_questoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                questao_id INTEGER NOT NULL,
                letra TEXT NOT NULL,
                texto TEXT NOT NULL,
                correta INTEGER NOT NULL DEFAULT 0,
                ordem INTEGER NOT NULL,
                UNIQUE (
                    questao_id,
                    letra
                ),
                FOREIGN KEY (questao_id)
                    REFERENCES questoes(id)
                    ON DELETE CASCADE
            )
        """)

        # Estrutura criada desde a fundação para que o resolvedor futuro
        # possa registrar sessões e tentativas sem redesenhar o banco.
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS sessoes_questoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concurso_id INTEGER,
                iniciado_em TEXT NOT NULL,
                encerrado_em TEXT,
                modo TEXT,
                objetivo INTEGER,
                concluida INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (concurso_id)
                    REFERENCES concursos(id)
                    ON DELETE SET NULL
            )
        """)

        # Motor de Sessão Unificado V1: ``modo`` continua sendo o rótulo
        # humano; ``origem`` vira o identificador estável usado pela inteligência.
        colunas_sessoes_questoes = {
            linha[1]
            for linha in conexao.execute(
                "PRAGMA table_info(sessoes_questoes)"
            ).fetchall()
        }
        for coluna, definicao in (
            ("origem", "TEXT NOT NULL DEFAULT 'legado'"),
            ("contexto_json", "TEXT"),
            ("versao_motor", "TEXT NOT NULL DEFAULT 'sessao_legacy'"),
        ):
            if coluna not in colunas_sessoes_questoes:
                conexao.execute(
                    f"ALTER TABLE sessoes_questoes ADD COLUMN {coluna} {definicao}"
                )

        # ------------------------------------------------------
        # CICLOS PERSISTENTES DE QUESTÕES
        # ------------------------------------------------------
        # Um ciclo congela o conjunto de questões que o usuário pretende
        # percorrer uma vez. Respostas efetivas marcam cada item como coberto;
        # pulos simples permanecem pendentes. O histórico acadêmico continua
        # exclusivamente em tentativas_questoes.
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS ciclos_questoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concurso_id INTEGER NOT NULL,
                topico_id INTEGER NOT NULL,
                origem TEXT NOT NULL DEFAULT 'topico_estudo',
                status TEXT NOT NULL DEFAULT 'ativo',
                filtros_json TEXT,
                motivo_encerramento TEXT,
                criado_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                encerrado_em TEXT,
                FOREIGN KEY (concurso_id)
                    REFERENCES concursos(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (topico_id)
                    REFERENCES topicos(id)
                    ON DELETE CASCADE
            )
        """)

        conexao.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_ciclos_questoes_ativo
            ON ciclos_questoes(concurso_id, topico_id)
            WHERE status = 'ativo'
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_ciclos_questoes_topico
            ON ciclos_questoes(concurso_id, topico_id, criado_em DESC)
        """)

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS ciclo_questoes_itens (
                ciclo_id INTEGER NOT NULL,
                ordem INTEGER NOT NULL,
                questao_id INTEGER NOT NULL,
                estado TEXT NOT NULL DEFAULT 'pendente',
                respondida_em TEXT,
                tentativa_id INTEGER,
                PRIMARY KEY (ciclo_id, questao_id),
                UNIQUE (ciclo_id, ordem),
                FOREIGN KEY (ciclo_id)
                    REFERENCES ciclos_questoes(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (questao_id)
                    REFERENCES questoes(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (tentativa_id)
                    REFERENCES tentativas_questoes(id)
                    ON DELETE SET NULL
            )
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_ciclo_questoes_itens_estado
            ON ciclo_questoes_itens(ciclo_id, estado, ordem)
        """)

        # ------------------------------------------------------
        # EFETIVIDADE E CALIBRAÇÃO DAS SESSÕES
        # ------------------------------------------------------

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS foco_questoes (
                sessao_foco_id INTEGER NOT NULL,
                sessao_questoes_id INTEGER NOT NULL,
                criado_em TEXT NOT NULL
                    DEFAULT (datetime('now', 'localtime')),
                PRIMARY KEY (sessao_foco_id, sessao_questoes_id),
                FOREIGN KEY (sessao_foco_id)
                    REFERENCES sessoes_foco(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (sessao_questoes_id)
                    REFERENCES sessoes_questoes(id)
                    ON DELETE CASCADE
            )
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_foco_questoes_questoes
            ON foco_questoes(sessao_questoes_id)
        """)

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS efetividade_sessoes (
                sessao_id INTEGER PRIMARY KEY,
                concurso_id INTEGER,
                modo TEXT,
                escopo TEXT,
                criado_em TEXT NOT NULL
                    DEFAULT (datetime('now', 'localtime')),
                finalizado_em TEXT,
                concluida INTEGER NOT NULL DEFAULT 0,
                topicos INTEGER NOT NULL DEFAULT 0,
                respostas INTEGER NOT NULL DEFAULT 0,
                acertos INTEGER NOT NULL DEFAULT 0,
                desempenho REAL,
                tempo_segundos INTEGER NOT NULL DEFAULT 0,
                dominio_medio_antes REAL,
                dominio_medio_depois REAL,
                cobertura_media_antes REAL,
                cobertura_media_depois REAL,
                recorrentes_antes INTEGER NOT NULL DEFAULT 0,
                recorrentes_depois INTEGER NOT NULL DEFAULT 0,
                criticas_antes INTEGER NOT NULL DEFAULT 0,
                criticas_depois INTEGER NOT NULL DEFAULT 0,
                estrategia_json TEXT,
                versao_algoritmo TEXT NOT NULL DEFAULT 'efetividade_v1',
                FOREIGN KEY (sessao_id)
                    REFERENCES sessoes_questoes(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (concurso_id)
                    REFERENCES concursos(id)
                    ON DELETE SET NULL
            )
        """)

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS efetividade_topicos_sessao (
                sessao_id INTEGER NOT NULL,
                topico_id INTEGER,
                disciplina_snapshot TEXT,
                topico_snapshot TEXT,
                motivo_principal TEXT,
                motivo_detalhado TEXT,
                prioridade_adaptativa REAL,
                planejadas INTEGER NOT NULL DEFAULT 0,
                respostas INTEGER NOT NULL DEFAULT 0,
                acertos INTEGER NOT NULL DEFAULT 0,
                tempo_segundos INTEGER NOT NULL DEFAULT 0,
                dominio_antes REAL,
                dominio_depois REAL,
                cobertura_antes REAL,
                cobertura_depois REAL,
                recorrentes_antes INTEGER NOT NULL DEFAULT 0,
                recorrentes_depois INTEGER NOT NULL DEFAULT 0,
                criticas_antes INTEGER NOT NULL DEFAULT 0,
                criticas_depois INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (
                    sessao_id,
                    topico_id
                ),
                FOREIGN KEY (sessao_id)
                    REFERENCES sessoes_questoes(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (topico_id)
                    REFERENCES topicos(id)
                    ON DELETE SET NULL
            )
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_efetividade_sessoes_concurso
            ON efetividade_sessoes(
                concurso_id,
                criado_em
            )
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_efetividade_topicos_topico
            ON efetividade_topicos_sessao(
                topico_id,
                sessao_id
            )
        """)

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS simulados (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sessao_id INTEGER NOT NULL UNIQUE,
                concurso_id INTEGER,
                tipo TEXT NOT NULL,
                tempo_limite_minutos INTEGER NOT NULL DEFAULT 0,
                preferir_ineditas INTEGER NOT NULL DEFAULT 1,
                configuracao_json TEXT,
                criado_em TEXT NOT NULL
                    DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (sessao_id)
                    REFERENCES sessoes_questoes(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (concurso_id)
                    REFERENCES concursos(id)
                    ON DELETE SET NULL
            )
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_simulados_concurso
            ON simulados(
                concurso_id,
                criado_em
            )
        """)

        conexao.execute("""
            CREATE TABLE IF NOT EXISTS tentativas_questoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sessao_id INTEGER,
                questao_id INTEGER,
                concurso_id INTEGER,
                respondida_em TEXT NOT NULL,
                alternativa_marcada TEXT,
                correta INTEGER,
                marcada_duvida INTEGER NOT NULL DEFAULT 0,
                tempo_segundos INTEGER,
                FOREIGN KEY (sessao_id)
                    REFERENCES sessoes_questoes(id)
                    ON DELETE SET NULL,
                FOREIGN KEY (questao_id)
                    REFERENCES questoes(id)
                    ON DELETE SET NULL,
                FOREIGN KEY (concurso_id)
                    REFERENCES concursos(id)
                    ON DELETE SET NULL
            )
        """)

        # Banco de Erros: fila operacional mínima e isolada do histórico
        # acadêmico. A pendência identifica apenas que uma questão precisa ser
        # praticada novamente por um perfil; respostas desse modo não recebem
        # tabela própria e não entram em ``tentativas_questoes``.
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS banco_erros_pendentes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concurso_id INTEGER NOT NULL,
                questao_id INTEGER NOT NULL,
                data_entrada TEXT NOT NULL DEFAULT (
                    datetime('now', 'localtime')
                ),
                tentativa_origem_id INTEGER,
                UNIQUE (concurso_id, questao_id),
                FOREIGN KEY (concurso_id)
                    REFERENCES concursos(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (questao_id)
                    REFERENCES questoes(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (tentativa_origem_id)
                    REFERENCES tentativas_questoes(id)
                    ON DELETE SET NULL
            )
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_banco_erros_concurso_entrada
            ON banco_erros_pendentes(concurso_id, data_entrada, id)
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_banco_erros_questao
            ON banco_erros_pendentes(questao_id)
        """)

        colunas_tentativas = {
            linha[1]
            for linha in conexao.execute(
                "PRAGMA table_info(tentativas_questoes)"
            ).fetchall()
        }

        if "revisao_id" not in colunas_tentativas:
            conexao.execute(
                """
                ALTER TABLE tentativas_questoes
                ADD COLUMN revisao_id INTEGER
                """
            )

        # ------------------------------------------------------
        # INTEGRIDADE HISTÓRICA DAS TENTATIVAS
        # ------------------------------------------------------

        colunas_snapshot = {
            "questao_id_snapshot": "INTEGER",
            "topico_id_snapshot": "INTEGER",
            "disciplina_id_snapshot": "INTEGER",
            "disciplina_snapshot": "TEXT",
            "topico_snapshot": "TEXT",
            "enunciado_snapshot": "TEXT",
            "alternativas_snapshot": "TEXT",
            "gabarito_snapshot": "TEXT",
            "explicacao_snapshot": "TEXT",
            "banca_snapshot": "TEXT",
            "ano_snapshot": "INTEGER",
            "fonte_snapshot": "TEXT",
            "dificuldade_snapshot": "TEXT",
            "snapshot_origem": "TEXT",
        }

        for nome_coluna, tipo_coluna in colunas_snapshot.items():
            if nome_coluna not in colunas_tentativas:
                conexao.execute(
                    f"""
                    ALTER TABLE tentativas_questoes
                    ADD COLUMN {nome_coluna} {tipo_coluna}
                    """
                )

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_tentativas_questao_snapshot
            ON tentativas_questoes(questao_id_snapshot)
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_tentativas_topico_snapshot
            ON tentativas_questoes(topico_id_snapshot)
        """)

        migracao_snapshot = conexao.execute(
            """
            SELECT 1
            FROM migracoes
            WHERE nome = 'tentativas_snapshot_v1'
            """
        ).fetchone()

        if migracao_snapshot is None:
            # Tentativas anteriores à criação do snapshot não possuem uma
            # fotografia verdadeira do momento da resposta. Para impedir
            # perda futura caso a questão seja arquivada/movida, congelamos
            # a versão que existe AGORA e marcamos explicitamente como
            # "migrado". A interface informa essa diferença ao usuário.
            questoes_legadas = conexao.execute(
                """
                SELECT DISTINCT
                    q.id,
                    q.topico_id,
                    d.id,
                    d.nome,
                    t.nome,
                    q.enunciado,
                    q.explicacao,
                    q.banca,
                    q.ano,
                    q.fonte,
                    q.dificuldade
                FROM tentativas_questoes tq
                JOIN questoes q
                    ON q.id = tq.questao_id
                JOIN topicos t
                    ON t.id = q.topico_id
                JOIN disciplinas d
                    ON d.id = t.disciplina_id
                WHERE
                    tq.enunciado_snapshot IS NULL
                """
            ).fetchall()

            for questao in questoes_legadas:
                alternativas = conexao.execute(
                    """
                    SELECT
                        letra,
                        texto,
                        correta,
                        ordem
                    FROM alternativas_questoes
                    WHERE questao_id = ?
                    ORDER BY ordem, letra
                    """,
                    (
                        questao[0],
                    )
                ).fetchall()

                alternativas_serializadas = [
                    {
                        "letra": item[0],
                        "texto": item[1],
                        "correta": bool(
                            item[2]
                        ),
                        "ordem": int(
                            item[3]
                        ),
                    }
                    for item in alternativas
                ]

                gabarito = next(
                    (
                        item[
                            "letra"
                        ]
                        for item in alternativas_serializadas
                        if item[
                            "correta"
                        ]
                    ),
                    None
                )

                conexao.execute(
                    """
                    UPDATE tentativas_questoes
                    SET
                        questao_id_snapshot = ?,
                        topico_id_snapshot = ?,
                        disciplina_id_snapshot = ?,
                        disciplina_snapshot = ?,
                        topico_snapshot = ?,
                        enunciado_snapshot = ?,
                        alternativas_snapshot = ?,
                        gabarito_snapshot = ?,
                        explicacao_snapshot = ?,
                        banca_snapshot = ?,
                        ano_snapshot = ?,
                        fonte_snapshot = ?,
                        dificuldade_snapshot = ?,
                        snapshot_origem = 'migrado'
                    WHERE
                        questao_id = ?
                        AND enunciado_snapshot IS NULL
                    """,
                    (
                        questao[0],
                        questao[1],
                        questao[2],
                        questao[3],
                        questao[4],
                        questao[5],
                        json.dumps(
                            alternativas_serializadas,
                            ensure_ascii=False
                        ),
                        gabarito,
                        questao[6] or "",
                        questao[7] or "",
                        questao[8],
                        questao[9] or "",
                        questao[10]
                        or "Não informada",
                        questao[0],
                    )
                )

            conexao.execute(
                """
                INSERT INTO migracoes (
                    nome,
                    executada_em
                )
                VALUES (
                    'tentativas_snapshot_v1',
                    datetime('now', 'localtime')
                )
                """
            )

        # ------------------------------------------------------
        # MOTOR DE SESSÃO UNIFICADO V1
        # ------------------------------------------------------
        # Congela a fila no início da sessão para distinguir o que foi
        # planejado, apresentado, respondido, pulado ou não alcançado.
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS itens_sessao_questoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sessao_id INTEGER NOT NULL,
                ordem INTEGER NOT NULL,
                questao_id INTEGER,
                estado TEXT NOT NULL DEFAULT 'planejada',
                planejada_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                apresentada_em TEXT,
                finalizada_em TEXT,
                tempo_segundos INTEGER,
                questao_id_snapshot INTEGER,
                topico_id_snapshot INTEGER,
                capitulo_id_snapshot INTEGER,
                disciplina_id_snapshot INTEGER,
                disciplina_snapshot TEXT,
                topico_snapshot TEXT,
                capitulo_snapshot TEXT,
                enunciado_snapshot TEXT,
                alternativas_snapshot TEXT,
                gabarito_snapshot TEXT,
                explicacao_snapshot TEXT,
                banca_snapshot TEXT,
                ano_snapshot INTEGER,
                fonte_snapshot TEXT,
                dificuldade_snapshot TEXT,
                contexto_selecao_json TEXT,
                UNIQUE (sessao_id, ordem),
                FOREIGN KEY (sessao_id) REFERENCES sessoes_questoes(id) ON DELETE CASCADE,
                FOREIGN KEY (questao_id) REFERENCES questoes(id) ON DELETE SET NULL
            )
        """)

        if "item_sessao_id" not in colunas_tentativas:
            conexao.execute(
                "ALTER TABLE tentativas_questoes ADD COLUMN item_sessao_id INTEGER"
            )

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_itens_sessao_sessao_estado
            ON itens_sessao_questoes(sessao_id, estado, ordem)
        """)
        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_itens_sessao_questao
            ON itens_sessao_questoes(questao_id_snapshot, sessao_id)
        """)
        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_tentativas_item_sessao
            ON tentativas_questoes(item_sessao_id)
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_questoes_topico
            ON questoes(topico_id)
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_questoes_banca
            ON questoes(banca)
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_questoes_ano
            ON questoes(ano)
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_tentativas_questao
            ON tentativas_questoes(questao_id)
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_tentativas_concurso_questao
            ON tentativas_questoes(
                concurso_id,
                questao_id
            )
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_tentativas_sessao
            ON tentativas_questoes(sessao_id)
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_tentativas_revisao
            ON tentativas_questoes(revisao_id)
        """)

        conexao.execute("""
            CREATE INDEX IF NOT EXISTS idx_revisoes_origem_data
            ON revisoes(
                topico_id,
                data,
                origem
            )
        """)

        conexao.execute(
            """
            INSERT OR IGNORE INTO concursos (
                nome,
                e_padrao
            )
            VALUES ('Padrão', 1)
            """
        )

        concurso_padrao = conexao.execute(
            """
            SELECT id
            FROM concursos
            WHERE e_padrao = 1
            ORDER BY id
            LIMIT 1
            """
        ).fetchone()

        if concurso_padrao is None:
            concurso_padrao_id = conexao.execute(
                """
                INSERT INTO concursos (
                    nome,
                    e_padrao
                )
                VALUES ('Padrão', 1)
                """
            ).lastrowid
        else:
            concurso_padrao_id = concurso_padrao[0]

        # Preserva os pesos que o usuário já configurou antes
        # da criação dos perfis de concurso.
        conexao.execute(
            """
            INSERT OR IGNORE INTO topico_concurso_importancia (
                topico_id,
                concurso_id,
                importancia,
                incluido
            )
            SELECT
                topico_id,
                ?,
                COALESCE(importancia, 3),
                1
            FROM controle_topico
            """,
            (concurso_padrao_id,)
        )

        migracao_inclusao = conexao.execute(
            """
            SELECT 1
            FROM migracoes
            WHERE nome = 'perfis_inclusao_v1'
            """
        ).fetchone()

        if migracao_inclusao is None:
            # Todos os perfis que JÁ existiam antes deste recurso
            # preservam o comportamento anterior: tudo incluído.
            conexao.execute(
                """
                INSERT OR IGNORE INTO disciplina_concurso_inclusao (
                    disciplina_id,
                    concurso_id,
                    incluido
                )
                SELECT
                    d.id,
                    c.id,
                    1
                FROM disciplinas d
                CROSS JOIN concursos c
                """
            )

            conexao.execute(
                """
                INSERT OR IGNORE INTO topico_concurso_importancia (
                    topico_id,
                    concurso_id,
                    importancia,
                    incluido
                )
                SELECT
                    t.id,
                    c.id,
                    3,
                    1
                FROM topicos t
                CROSS JOIN concursos c
                """
            )

            conexao.execute(
                """
                INSERT INTO migracoes (
                    nome,
                    executada_em
                )
                VALUES (
                    'perfis_inclusao_v1',
                    datetime('now')
                )
                """
            )

        ativo = conexao.execute(
            """
            SELECT valor
            FROM configuracoes
            WHERE chave = 'concurso_ativo_id'
            """
        ).fetchone()

        ativo_valido = False

        if ativo is not None:
            try:
                ativo_id = int(ativo[0])

                existe = conexao.execute(
                    """
                    SELECT 1
                    FROM concursos
                    WHERE id = ?
                    """,
                    (ativo_id,)
                ).fetchone()

                ativo_valido = (
                    existe is not None
                )
            except (
                TypeError,
                ValueError
            ):
                ativo_valido = False

        if not ativo_valido:
            conexao.execute(
                """
                INSERT INTO configuracoes (
                    chave,
                    valor
                )
                VALUES (
                    'concurso_ativo_id',
                    ?
                )
                ON CONFLICT(chave)
                DO UPDATE SET valor = excluded.valor
                """,
                (
                    str(concurso_padrao_id),
                )
            )


        # ------------------------------------------------------
        # RECOMENDAÇÕES — HISTÓRICO DE DECISÕES DO MOTOR V4
        # ------------------------------------------------------
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS recomendacoes_estudo (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concurso_id INTEGER,
                criado_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                origem TEXT,
                disciplina_id INTEGER,
                topico_id INTEGER,
                disciplina_nome TEXT,
                topico_nome TEXT,
                atividade TEXT,
                minutos_sugeridos INTEGER NOT NULL DEFAULT 0,
                questoes_alvo INTEGER NOT NULL DEFAULT 0,
                score_total REAL,
                explicacao_json TEXT,
                decisao TEXT NOT NULL DEFAULT 'exibida',
                decidido_em TEXT,
                minutos_escolhidos INTEGER,
                FOREIGN KEY (concurso_id) REFERENCES concursos(id) ON DELETE SET NULL,
                FOREIGN KEY (disciplina_id) REFERENCES disciplinas(id) ON DELETE SET NULL,
                FOREIGN KEY (topico_id) REFERENCES topicos(id) ON DELETE SET NULL
            )
        """)

        # ------------------------------------------------------
        # FILA CANDIDATA — TELEMETRIA SOMBRA (NAO ACADEMICA)
        # ------------------------------------------------------
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS fila_shadow_execucoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concurso_id INTEGER NOT NULL,
                criada_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                evento_origem TEXT NOT NULL,
                assinatura TEXT NOT NULL,
                active_queue_version TEXT NOT NULL,
                candidate_queue_version TEXT NOT NULL,
                metric_version TEXT NOT NULL,
                topics_evaluated INTEGER NOT NULL DEFAULT 0,
                same_position_rate REAL,
                top1_match INTEGER NOT NULL DEFAULT 0,
                top3_intersection_rate REAL,
                top5_intersection_rate REAL,
                mean_absolute_position_delta REAL,
                expected_divergence_count INTEGER NOT NULL DEFAULT 0,
                unexpected_divergence_count INTEGER NOT NULL DEFAULT 0,
                unexpected_top3_count INTEGER NOT NULL DEFAULT 0,
                fallback_component_count INTEGER NOT NULL DEFAULT 0,
                moderate_high_topic_count INTEGER NOT NULL DEFAULT 0,
                temporal_protection_violation_count INTEGER NOT NULL DEFAULT 0,
                ineligible_topic_violation_count INTEGER NOT NULL DEFAULT 0,
                used_for_queue_order INTEGER NOT NULL DEFAULT 0 CHECK (
                    used_for_queue_order = 0
                ),
                FOREIGN KEY (concurso_id) REFERENCES concursos(id) ON DELETE CASCADE
            )
        """)
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS fila_shadow_itens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                execucao_id INTEGER NOT NULL,
                topico_id INTEGER NOT NULL,
                active_position INTEGER NOT NULL,
                candidate_position INTEGER NOT NULL,
                eligible_candidate_position INTEGER NOT NULL,
                active_score REAL NOT NULL,
                candidate_score REAL NOT NULL,
                eligible_candidate_score REAL NOT NULL,
                evidence_level TEXT NOT NULL,
                fallback_count INTEGER NOT NULL DEFAULT 0,
                unexpected_divergence INTEGER NOT NULL DEFAULT 0,
                principal_difference TEXT,
                active_main_reason TEXT,
                candidate_main_reason TEXT,
                used_for_queue_order INTEGER NOT NULL DEFAULT 0 CHECK (
                    used_for_queue_order = 0
                ),
                UNIQUE (execucao_id, topico_id),
                FOREIGN KEY (execucao_id)
                    REFERENCES fila_shadow_execucoes(id) ON DELETE CASCADE,
                FOREIGN KEY (topico_id) REFERENCES topicos(id) ON DELETE CASCADE
            )
        """)
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS fila_shadow_fallbacks (
                execucao_id INTEGER NOT NULL,
                topico_id INTEGER NOT NULL,
                componente TEXT NOT NULL,
                motivo TEXT NOT NULL,
                PRIMARY KEY (execucao_id, topico_id, componente, motivo),
                FOREIGN KEY (execucao_id)
                    REFERENCES fila_shadow_execucoes(id) ON DELETE CASCADE,
                FOREIGN KEY (topico_id) REFERENCES topicos(id) ON DELETE CASCADE
            )
        """)

        # ------------------------------------------------------
        # PROGRESSO — SNAPSHOTS DIARIOS REAIS A PARTIR DO PASSO 8
        # ------------------------------------------------------
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS progresso_snapshots_diarios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concurso_id INTEGER NOT NULL,
                data TEXT NOT NULL,
                captured_at TEXT NOT NULL,
                metric_version TEXT NOT NULL,
                snapshot_version TEXT NOT NULL,
                total_topics INTEGER NOT NULL,
                started_topics INTEGER NOT NULL,
                topic_coverage_rate REAL,
                question_coverage_rate REAL,
                insufficient_evidence_topics INTEGER NOT NULL,
                low_evidence_topics INTEGER NOT NULL,
                moderate_evidence_topics INTEGER NOT NULL,
                high_evidence_topics INTEGER NOT NULL,
                sufficient_evidence_rate REAL,
                consolidated_topics INTEGER NOT NULL,
                consolidated_rate REAL,
                global_mastery_score REAL,
                global_mastery_state TEXT NOT NULL,
                UNIQUE (
                    concurso_id,
                    data,
                    metric_version,
                    snapshot_version
                ),
                FOREIGN KEY (concurso_id)
                    REFERENCES concursos(id) ON DELETE CASCADE
            )
        """)

        # ------------------------------------------------------
        # ÍNDICES DE PERFORMANCE — consultas mais frequentes
        # ------------------------------------------------------
        indices_performance = [
            "CREATE INDEX IF NOT EXISTS idx_revisoes_topico_data ON revisoes(topico_id, data DESC)",
            "CREATE INDEX IF NOT EXISTS idx_revisoes_data ON revisoes(data)",
            "CREATE INDEX IF NOT EXISTS idx_revisoes_prazo ON revisoes(prazo_historico_valido, realizada_em, dias_atraso)",
            "CREATE INDEX IF NOT EXISTS idx_revisoes_concurso_topico_data ON revisoes(concurso_id, topico_id, data DESC)",
            "CREATE INDEX IF NOT EXISTS idx_controle_topico_proxima ON controle_topico(proxima_revisao, topico_id)",
            "CREATE INDEX IF NOT EXISTS idx_topicos_disciplina_nome ON topicos(disciplina_id, nome COLLATE NOCASE)",
            "CREATE INDEX IF NOT EXISTS idx_tci_concurso_incluido ON topico_concurso_importancia(concurso_id, incluido, topico_id)",
            "CREATE INDEX IF NOT EXISTS idx_tci_concurso_operacional ON topico_concurso_importancia(concurso_id, incluido, pausado, topico_id)",
            "CREATE INDEX IF NOT EXISTS idx_dci_concurso_incluido ON disciplina_concurso_inclusao(concurso_id, incluido, disciplina_id)",
            "CREATE INDEX IF NOT EXISTS idx_dci_concurso_estado ON disciplina_concurso_inclusao(concurso_id, incluido, pausado, disciplina_id)",
            "CREATE INDEX IF NOT EXISTS idx_progresso_snapshot_concurso_data ON progresso_snapshots_diarios(concurso_id, data)",
            "CREATE INDEX IF NOT EXISTS idx_questoes_topico_ativa ON questoes(topico_id, ativa, id)",
            "CREATE INDEX IF NOT EXISTS idx_sessoes_questoes_concurso_inicio ON sessoes_questoes(concurso_id, iniciado_em DESC)",
            "CREATE INDEX IF NOT EXISTS idx_tentativas_concurso_data ON tentativas_questoes(concurso_id, respondida_em DESC)",
            "CREATE INDEX IF NOT EXISTS idx_tentativas_sessao_correta ON tentativas_questoes(sessao_id, correta)",
            "CREATE INDEX IF NOT EXISTS idx_sessoes_foco_disciplina_inicio ON sessoes_foco(disciplina_id, inicio DESC)",
            "CREATE INDEX IF NOT EXISTS idx_sessoes_foco_atividade_inicio ON sessoes_foco(tipo_atividade, inicio DESC)",
            "CREATE INDEX IF NOT EXISTS idx_recomendacoes_concurso_data ON recomendacoes_estudo(concurso_id, criado_em DESC)",
            "CREATE INDEX IF NOT EXISTS idx_recomendacoes_topico ON recomendacoes_estudo(topico_id, criado_em DESC)",
            "CREATE INDEX IF NOT EXISTS idx_recomendacoes_decisao ON recomendacoes_estudo(decisao, criado_em DESC)",
            "CREATE INDEX IF NOT EXISTS idx_shadow_execucoes_concurso_data ON fila_shadow_execucoes(concurso_id, criada_em DESC)",
            "CREATE INDEX IF NOT EXISTS idx_shadow_execucoes_assinatura_data ON fila_shadow_execucoes(assinatura, criada_em DESC)",
            "CREATE INDEX IF NOT EXISTS idx_shadow_itens_topico ON fila_shadow_itens(topico_id, execucao_id)",
            "CREATE INDEX IF NOT EXISTS idx_shadow_fallbacks_motivo ON fila_shadow_fallbacks(motivo, execucao_id)",
        ]
        for comando in indices_performance:
            conexao.execute(comando)

        # Histórico V2 N: arquivamento transacional de revisões quando
        # tópicos/disciplinas forem removidos; preserva linhagem dos concursos.
        # A rotina NÃO arquiva a exclusão corretiva de revisão inválida.
        garantir_schema_preservacao(conexao)

        # A camada de identidade precisa existir antes das sincronizações
        # estruturais. Assim, até uma disciplina renomeada continua sendo
        # encontrada pelos aliases históricos. Uma segunda passagem ao fim
        # registra conteúdos que eventualmente sejam criados pela migração.
        _garantir_identidades_estruturais(conexao)
        _garantir_nomenclatura_ctb(conexao)

        # Sincroniza a árvore oficial de Direito Penal antes de materializar
        # os capítulos. A migração também consolida tópicos legados e adiciona
        # o Título XII sem tocar no histórico de questões/revisões.
        _sincronizar_estrutura_direito_penal(conexao)

        # Materializa os capítulos padrão logo na abertura. Assim, títulos de
        # Direito Penal já chegam completos, inclusive antes do primeiro
        # clique na tela de disciplina.
        topicos_penal = conexao.execute(
            """
            SELECT t.id
            FROM topicos t
            JOIN disciplinas d ON d.id = t.disciplina_id
            WHERE d.nome = 'Direito Penal'
            """
        ).fetchall()
        for (topico_id,) in topicos_penal:
            _garantir_capitulos_padrao(topico_id, conexao)

        conexao.execute(
            """
            INSERT OR IGNORE INTO capitulo_concurso_config (
                capitulo_id, concurso_id, dificuldade, pausado
            )
            SELECT c.id, co.id, 3, 0
            FROM capitulos_topico c
            CROSS JOIN concursos co
            """
        )

        # Identidade estrutural V1: disciplina, tópico e capítulo passam a
        # possuir uma chave persistente independente do nome exibido. O
        # registro de aliases mantém imports e vínculos compatíveis após
        # renomeações futuras.
        _garantir_identidades_estruturais(conexao)

        # ------------------------------------------------------
        # MICROTEMAS V1 — conhecimento estável > questão mutável
        # ------------------------------------------------------
        microtemas_engine.garantir_schema(conexao)
        migracao_microtemas = conexao.execute(
            "SELECT 1 FROM migracoes WHERE nome = ?",
            ("microtemas_crimes_pessoa_v1",),
        ).fetchone()
        if migracao_microtemas is None:
            resultado_microtemas = microtemas_engine.aplicar_catalogo_crimes_pessoa(
                conexao, Path(__file__).resolve().parent
            )
            if resultado_microtemas.get("aplicado"):
                microtemas_engine.backfill_tentativas(conexao)
                conexao.execute(
                    "INSERT INTO migracoes (nome, executada_em) VALUES (?, datetime('now','localtime'))",
                    ("microtemas_crimes_pessoa_v1",),
                )

        migracao_hesitacao = conexao.execute(
            "SELECT 1 FROM migracoes WHERE nome = ?",
            ("microtemas_hesitacao_v1",),
        ).fetchone()
        if migracao_hesitacao is None:
            resultado_hesitacao = microtemas_engine.backfill_hesitacoes(conexao)
            if resultado_hesitacao.get("aplicado"):
                # A fórmula de fragilidade também passa a distinguir erro real
                # de sinais fracos (dúvida/hesitação); recalcule o estado inteiro.
                concursos_microtemas = [
                    int(r[0]) for r in conexao.execute(
                        """
                        SELECT DISTINCT tq.concurso_id
                        FROM tentativa_microtemas tm
                        JOIN tentativas_questoes tq ON tq.id=tm.tentativa_id
                        WHERE tq.concurso_id IS NOT NULL
                        """
                    ).fetchall()
                ]
                for concurso_microtema_id in concursos_microtemas:
                    microtemas_engine.recalcular_estados(conexao, concurso_microtema_id)
                conexao.execute(
                    "INSERT INTO migracoes (nome, executada_em) VALUES (?, datetime('now','localtime'))",
                    ("microtemas_hesitacao_v1",),
                )

        # Cache persistente derivado: triggers entram somente depois das
        # migrações/backfills desta abertura, evitando invalidar snapshots por
        # trabalho estrutural interno do próprio startup.
        garantir_schema_cache_persistente(conexao)
        suspender_revisoes_cache(conexao, False)

        try:
            conexao.execute("PRAGMA optimize")
        except sqlite3.DatabaseError:
            pass

    # O backfill usa a classificação canônica do Caderno de Erros e, por isso,
    # roda somente depois de a migração estrutural acima ter sido confirmada.
    executar_backfill_banco_erros_pendentes()


def listar_concursos():
    # M1c piloto: preservar o contexto transacional do SQLite e garantir
    # o fechamento da conexao mesmo quando a consulta falha.
    with closing(conectar()) as conexao:
        with conexao:
            return conexao.execute(
                """
                SELECT
                    id,
                    nome,
                    e_padrao
                FROM concursos
                ORDER BY
                    e_padrao DESC,
                    nome COLLATE NOCASE
                """
            ).fetchall()


def obter_concurso_padrao():
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT
                id,
                nome
            FROM concursos
            WHERE e_padrao = 1
            ORDER BY id
            LIMIT 1
            """
        ).fetchone()

        if linha is None:
            cursor = conexao.execute(
                """
                INSERT INTO concursos (
                    nome,
                    e_padrao
                )
                VALUES ('Padrão', 1)
                """
            )

            return (
                cursor.lastrowid,
                "Padrão"
            )

        return linha


def obter_concurso_ativo():
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT valor
            FROM configuracoes
            WHERE chave = 'concurso_ativo_id'
            """
        ).fetchone()

        concurso_id = None

        if linha is not None:
            try:
                concurso_id = int(
                    linha[0]
                )
            except (
                TypeError,
                ValueError
            ):
                concurso_id = None

        if concurso_id is not None:
            concurso = conexao.execute(
                """
                SELECT
                    id,
                    nome
                FROM concursos
                WHERE id = ?
                """,
                (concurso_id,)
            ).fetchone()

            if concurso is not None:
                return concurso

        padrao = conexao.execute(
            """
            SELECT
                id,
                nome
            FROM concursos
            WHERE e_padrao = 1
            ORDER BY id
            LIMIT 1
            """
        ).fetchone()

        if padrao is None:
            cursor = conexao.execute(
                """
                INSERT INTO concursos (
                    nome,
                    e_padrao
                )
                VALUES ('Padrão', 1)
                """
            )

            padrao = (
                cursor.lastrowid,
                "Padrão"
            )

        conexao.execute(
            """
            INSERT INTO configuracoes (
                chave,
                valor
            )
            VALUES (
                'concurso_ativo_id',
                ?
            )
            ON CONFLICT(chave)
            DO UPDATE SET valor = excluded.valor
            """,
            (
                str(padrao[0]),
            )
        )

        return padrao


def definir_concurso_ativo(concurso_id):
    concurso_id = int(
        concurso_id
    )

    with conectar() as conexao:
        existe = conexao.execute(
            """
            SELECT 1
            FROM concursos
            WHERE id = ?
            """,
            (concurso_id,)
        ).fetchone()

        if existe is None:
            return False

        conexao.execute(
            """
            INSERT INTO configuracoes (
                chave,
                valor
            )
            VALUES (
                'concurso_ativo_id',
                ?
            )
            ON CONFLICT(chave)
            DO UPDATE SET valor = excluded.valor
            """,
            (
                str(concurso_id),
            )
        )

        return True


def adicionar_concurso(nome):
    """
    Perfis novos começam vazios.
    O usuário escolhe explicitamente as matérias/tópicos,
    ou pode duplicar um perfil existente.
    """
    nome = str(
        nome
    ).strip()

    if not nome:
        return None

    with conectar() as conexao:
        if _alias_conflita_disciplina(conexao, nome):
            return None
        try:
            cursor = conexao.execute(
                """
                INSERT INTO concursos (
                    nome,
                    e_padrao
                )
                VALUES (?, 0)
                """,
                (nome,)
            )

            return cursor.lastrowid

        except sqlite3.IntegrityError:
            return None


def renomear_concurso(
    concurso_id,
    novo_nome
):
    novo_nome = str(
        novo_nome
    ).strip()

    if not novo_nome:
        return False

    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT e_padrao
            FROM concursos
            WHERE id = ?
            """,
            (concurso_id,)
        ).fetchone()

        if (
            linha is None
            or linha[0] == 1
        ):
            return False

        try:
            conexao.execute(
                """
                UPDATE concursos
                SET nome = ?
                WHERE id = ?
                """,
                (
                    novo_nome,
                    concurso_id
                )
            )

            return True

        except sqlite3.IntegrityError:
            return False


def excluir_concurso(concurso_id):
    concurso_id = int(
        concurso_id
    )

    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT
                nome,
                e_padrao
            FROM concursos
            WHERE id = ?
            """,
            (concurso_id,)
        ).fetchone()

        if (
            linha is None
            or linha[1] == 1
        ):
            return False

        ativo = conexao.execute(
            """
            SELECT valor
            FROM configuracoes
            WHERE chave = 'concurso_ativo_id'
            """
        ).fetchone()

        estava_ativo = False

        if ativo is not None:
            try:
                estava_ativo = (
                    int(ativo[0])
                    == concurso_id
                )
            except (
                TypeError,
                ValueError
            ):
                estava_ativo = False

        conexao.execute(
            """
            DELETE FROM concursos
            WHERE id = ?
            """,
            (concurso_id,)
        )

        if estava_ativo:
            padrao = conexao.execute(
                """
                SELECT id
                FROM concursos
                WHERE e_padrao = 1
                ORDER BY id
                LIMIT 1
                """
            ).fetchone()

            if padrao is not None:
                conexao.execute(
                    """
                    INSERT INTO configuracoes (
                        chave,
                        valor
                    )
                    VALUES (
                        'concurso_ativo_id',
                        ?
                    )
                    ON CONFLICT(chave)
                    DO UPDATE SET valor = excluded.valor
                    """,
                    (
                        str(padrao[0]),
                    )
                )

        return True


def duplicar_concurso(
    concurso_origem_id,
    novo_nome
):
    novo_id = adicionar_concurso(
        novo_nome
    )

    if novo_id is None:
        return None

    with conectar() as conexao:
        # Copia as matérias associadas.
        conexao.execute(
            """
            INSERT INTO disciplina_concurso_inclusao (
                disciplina_id,
                concurso_id,
                incluido,
                pausado
            )
            SELECT
                disciplina_id,
                ?,
                incluido,
                COALESCE(pausado, 0)
            FROM disciplina_concurso_inclusao
            WHERE concurso_id = ?
            """,
            (
                novo_id,
                concurso_origem_id
            )
        )

        # Copia tópicos, inclusão e importância.
        conexao.execute(
            """
            INSERT INTO topico_concurso_importancia (
                topico_id,
                concurso_id,
                importancia,
                incluido,
                pausado
            )
            SELECT
                topico_id,
                ?,
                importancia,
                incluido,
                COALESCE(pausado, 0)
            FROM topico_concurso_importancia
            WHERE concurso_id = ?
            """,
            (
                novo_id,
                concurso_origem_id
            )
        )

    return novo_id


def listar_conteudos_concurso(concurso_id):
    """Retorna disciplinas e tópicos do perfil em duas consultas, sem N+1."""
    concurso_id = int(concurso_id)

    ordem = {
        "Geral": 0,
        "Direito Penal": 1,
        "Direito Administrativo": 2,
        CTB_NOME_OFICIAL: 3,
        "Português": 4,
        "Matemática": 5,
        "Informática": 6,
    }

    with conectar() as conexao:
        disciplinas_rows = conexao.execute(
            """
            SELECT
                d.id,
                d.nome,
                COALESCE(dc.incluido, 0) AS incluida
            FROM disciplinas d
            LEFT JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
               AND dc.concurso_id = ?
            """,
            (concurso_id,),
        ).fetchall()

        topicos_rows = conexao.execute(
            """
            SELECT
                t.disciplina_id,
                t.id,
                t.nome,
                COALESCE(tc.incluido, 0) AS incluido,
                COALESCE(tc.importancia, 3) AS importancia
            FROM topicos t
            LEFT JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
               AND tc.concurso_id = ?
            ORDER BY t.disciplina_id, t.nome COLLATE NOCASE
            """,
            (concurso_id,),
        ).fetchall()

    por_disciplina = {}
    for disciplina_id, topico_id, topico, incluido, importancia in topicos_rows:
        por_disciplina.setdefault(int(disciplina_id), []).append({
            "topico_id": int(topico_id),
            "topico": str(topico),
            "incluido": bool(incluido),
            "importancia": int(importancia or 3),
        })

    disciplinas_rows = sorted(
        disciplinas_rows,
        key=lambda item: (ordem.get(item[1], 99), str(item[1]).lower()),
    )

    return [
        {
            "disciplina_id": int(disciplina_id),
            "disciplina": str(nome),
            "incluida": bool(incluida),
            "topicos": por_disciplina.get(int(disciplina_id), []),
        }
        for disciplina_id, nome, incluida in disciplinas_rows
    ]


def salvar_conteudos_concurso(
    concurso_id,
    disciplinas,
    topicos
):
    """
    disciplinas: iterable de (disciplina_id, incluido)
    topicos: iterable de (topico_id, incluido, importancia)
    """
    concurso_id = int(
        concurso_id
    )

    with conectar() as conexao:
        existe = conexao.execute(
            """
            SELECT 1
            FROM concursos
            WHERE id = ?
            """,
            (concurso_id,)
        ).fetchone()

        if existe is None:
            return False

        for disciplina_id, incluido in disciplinas:
            conexao.execute(
                """
                INSERT INTO disciplina_concurso_inclusao (
                    disciplina_id,
                    concurso_id,
                    incluido
                )
                VALUES (?, ?, ?)
                ON CONFLICT(
                    disciplina_id,
                    concurso_id
                )
                DO UPDATE SET
                    incluido = excluded.incluido
                """,
                (
                    int(disciplina_id),
                    concurso_id,
                    1 if incluido else 0
                )
            )

        for (
            topico_id,
            incluido,
            importancia
        ) in topicos:
            importancia = max(
                1,
                min(
                    5,
                    int(importancia)
                )
            )

            conexao.execute(
                """
                INSERT INTO topico_concurso_importancia (
                    topico_id,
                    concurso_id,
                    importancia,
                    incluido
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(
                    topico_id,
                    concurso_id
                )
                DO UPDATE SET
                    importancia = excluded.importancia,
                    incluido = excluded.incluido
                """,
                (
                    int(topico_id),
                    concurso_id,
                    importancia,
                    1 if incluido else 0
                )
            )

            # Mantém compatibilidade do peso do perfil Padrão
            # com versões anteriores do programa.
            padrao = conexao.execute(
                """
                SELECT e_padrao
                FROM concursos
                WHERE id = ?
                """,
                (concurso_id,)
            ).fetchone()

            if (
                padrao is not None
                and padrao[0] == 1
            ):
                conexao.execute(
                    """
                    INSERT OR IGNORE INTO controle_topico (
                        topico_id
                    )
                    VALUES (?)
                    """,
                    (int(topico_id),)
                )

                conexao.execute(
                    """
                    UPDATE controle_topico
                    SET importancia = ?
                    WHERE topico_id = ?
                    """,
                    (
                        importancia,
                        int(topico_id)
                    )
                )

        return True


def contar_conteudos_concurso(concurso_id):
    concurso_id = int(
        concurso_id
    )

    with conectar() as conexao:
        disciplinas = conexao.execute(
            """
            SELECT COUNT(*)
            FROM disciplina_concurso_inclusao
            WHERE
                concurso_id = ?
                AND incluido = 1
            """,
            (concurso_id,)
        ).fetchone()[0]

        topicos = conexao.execute(
            """
            SELECT COUNT(*)
            FROM topico_concurso_importancia
            WHERE
                concurso_id = ?
                AND incluido = 1
            """,
            (concurso_id,)
        ).fetchone()[0]

        return (
            int(disciplinas or 0),
            int(topicos or 0)
        )


def adicionar_disciplina(nome):
    nome = str(
        nome
    ).strip()

    if not nome:
        return None

    concurso_ativo_id = (
        obter_concurso_ativo()[0]
    )

    concurso_padrao_id = (
        obter_concurso_padrao()[0]
    )

    with conectar() as conexao:
        try:
            cursor = conexao.execute(
                """
                INSERT INTO disciplinas (
                    nome
                )
                VALUES (?)
                """,
                (nome,)
            )

            disciplina_id = (
                cursor.lastrowid
            )

            _registrar_alias_disciplina(
                conexao, disciplina_id, nome, "criacao"
            )

            # A nova disciplina nasce visível no perfil Padrão
            # e no perfil atualmente selecionado.
            for concurso_id in {
                concurso_padrao_id,
                concurso_ativo_id
            }:
                conexao.execute(
                    """
                    INSERT INTO disciplina_concurso_inclusao (
                        disciplina_id,
                        concurso_id,
                        incluido
                    )
                    VALUES (?, ?, 1)
                    ON CONFLICT(
                        disciplina_id,
                        concurso_id
                    )
                    DO UPDATE SET
                        incluido = 1
                    """,
                    (
                        disciplina_id,
                        concurso_id
                    )
                )

            return disciplina_id

        except sqlite3.IntegrityError:
            return None


def renomear_disciplina(
    disciplina_id,
    novo_nome
):
    novo_nome = str(novo_nome).strip()

    if not novo_nome:
        return False

    with conectar() as conexao:
        atual = conexao.execute(
            "SELECT nome FROM disciplinas WHERE id = ?",
            (int(disciplina_id),),
        ).fetchone()
        if atual is None:
            return False
        nome_anterior = str(atual[0])
        if _alias_conflita_disciplina(
            conexao, novo_nome, ignorar_id=disciplina_id
        ):
            return False

        try:
            cursor = conexao.execute(
                """
                UPDATE disciplinas
                SET nome = ?
                WHERE id = ?
                """,
                (novo_nome, int(disciplina_id))
            )
            if cursor.rowcount <= 0:
                return False
            _registrar_alias_disciplina(
                conexao, disciplina_id, nome_anterior, "renomeacao"
            )
            _registrar_alias_disciplina(
                conexao, disciplina_id, novo_nome, "atual"
            )
            return True

        except sqlite3.IntegrityError:
            return False


def obter_resumo_disciplina(
    disciplina_id
):
    with conectar() as conexao:
        disciplina = conexao.execute(
            """
            SELECT nome
            FROM disciplinas
            WHERE id = ?
            """,
            (
                int(
                    disciplina_id
                ),
            )
        ).fetchone()

        if disciplina is None:
            return None

        topicos = conexao.execute(
            """
            SELECT COUNT(*)
            FROM topicos
            WHERE disciplina_id = ?
            """,
            (
                int(
                    disciplina_id
                ),
            )
        ).fetchone()[0]

        revisoes_programa = conexao.execute(
            """
            SELECT COUNT(*)
            FROM revisoes r
            JOIN topicos t
                ON t.id = r.topico_id
            WHERE t.disciplina_id = ?
            """,
            (
                int(
                    disciplina_id
                ),
            )
        ).fetchone()[0]

        revisoes_importadas = conexao.execute(
            """
            SELECT COALESCE(
                SUM(
                    COALESCE(
                        c.revisoes_iniciais,
                        0
                    )
                ),
                0
            )
            FROM topicos t
            LEFT JOIN controle_topico c
                ON c.topico_id = t.id
            WHERE t.disciplina_id = ?
            """,
            (
                int(
                    disciplina_id
                ),
            )
        ).fetchone()[0]

        questoes_programa = conexao.execute(
            """
            SELECT COALESCE(
                SUM(r.questoes),
                0
            )
            FROM revisoes r
            JOIN topicos t
                ON t.id = r.topico_id
            WHERE t.disciplina_id = ?
            """,
            (
                int(
                    disciplina_id
                ),
            )
        ).fetchone()[0]

        return {
            "nome": disciplina[0],
            "topicos": int(
                topicos or 0
            ),
            "revisoes_programa": int(
                revisoes_programa or 0
            ),
            "revisoes_importadas": int(
                revisoes_importadas or 0
            ),
            "revisoes_totais": int(
                (revisoes_programa or 0)
                + (revisoes_importadas or 0)
            ),
            "questoes_programa": int(
                questoes_programa or 0
            )
        }


def excluir_disciplina(
    disciplina_id
):
    """
    Exclusão GLOBAL e permanente.
    As FKs com ON DELETE CASCADE removem tópicos, revisões,
    controle de tópicos e associações com concursos.
    """
    with conectar() as conexao:
        cursor = conexao.execute(
            """
            DELETE FROM disciplinas
            WHERE id = ?
            """,
            (
                int(
                    disciplina_id
                ),
            )
        )

        return (
            cursor.rowcount > 0
        )


def listar_disciplinas(
    concurso_id=None,
    somente_incluidas=True,
    incluir_pausadas=False
):
    ordem = {
        "Geral": 0,
        "Direito Penal": 1,
        "Direito Administrativo": 2,
        CTB_NOME_OFICIAL: 3,
        "Português": 4,
        "Matemática": 5,
        "Informática": 6,
    }

    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]

    with conectar() as conexao:
        if somente_incluidas:
            filtro_pausa = "" if incluir_pausadas else "AND COALESCE(dc.pausado, 0) = 0"
            dados = conexao.execute(
                f"""
                SELECT
                    d.id,
                    d.nome
                FROM disciplinas d
                JOIN disciplina_concurso_inclusao dc
                    ON dc.disciplina_id = d.id
                    AND dc.concurso_id = ?
                    AND dc.incluido = 1
                    {filtro_pausa}
                """,
                (concurso_id,)
            ).fetchall()
        else:
            dados = conexao.execute(
                """
                SELECT id, nome
                FROM disciplinas
                """
            ).fetchall()

    return sorted(
        dados,
        key=lambda item: (
            ordem.get(item[1], 99),
            item[1].lower()
        )
    )


def listar_disciplinas_gerenciamento(concurso_id=None):
    """Lista disciplinas incluídas no perfil, inclusive as temporariamente desligadas."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    ordem = {
        "Geral": 0, "Direito Penal": 1, "Direito Administrativo": 2,
        CTB_NOME_OFICIAL: 3, "Português": 4, "Matemática": 5, "Informática": 6,
    }
    with conectar() as conexao:
        dados = conexao.execute(
            """
            SELECT d.id, d.nome, COALESCE(dc.pausado, 0) AS pausado
            FROM disciplinas d
            JOIN disciplina_concurso_inclusao dc
              ON dc.disciplina_id = d.id
             AND dc.concurso_id = ?
             AND dc.incluido = 1
            """,
            (int(concurso_id),),
        ).fetchall()
    return sorted(
        [(int(i), str(n), bool(p)) for i, n, p in dados],
        key=lambda item: (ordem.get(item[1], 99), item[1].lower()),
    )


def definir_disciplina_pausada(disciplina_id, pausada=True, concurso_id=None):
    """Desliga/reativa uma disciplina no perfil sem remover seus dados."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    disciplina_id = int(disciplina_id)
    concurso_id = int(concurso_id)
    valor = 1 if pausada else 0
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT incluido
            FROM disciplina_concurso_inclusao
            WHERE disciplina_id = ? AND concurso_id = ?
            """,
            (disciplina_id, concurso_id),
        ).fetchone()
        if linha is None or not bool(linha[0]):
            return False
        conexao.execute(
            """
            UPDATE disciplina_concurso_inclusao
            SET pausado = ?
            WHERE disciplina_id = ? AND concurso_id = ?
            """,
            (valor, disciplina_id, concurso_id),
        )
    return True


def disciplina_esta_pausada(disciplina_id, concurso_id=None):
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT COALESCE(pausado, 0)
            FROM disciplina_concurso_inclusao
            WHERE disciplina_id = ? AND concurso_id = ? AND incluido = 1
            """,
            (int(disciplina_id), int(concurso_id)),
        ).fetchone()
    return bool(linha and linha[0])


def listar_disciplinas_pausadas(concurso_id=None):
    return [
        item for item in listar_disciplinas_gerenciamento(concurso_id)
        if item[2]
    ]


def _expressao_percentual_atual():
    return """
        COALESCE(
            (
                SELECT ROUND(
                    100.0 * r.acertos / r.questoes,
                    1
                )
                FROM revisoes r
                WHERE r.topico_id = t.id
                ORDER BY r.data DESC, r.id DESC
                LIMIT 1
            ),
            c.percentual_inicial
        )
    """


def _expressao_revisoes_totais():
    return """
        COALESCE(c.revisoes_iniciais, 0)
        +
        (
            SELECT COUNT(*)
            FROM revisoes r
            WHERE r.topico_id = t.id
        )
    """


def listar_topicos(
    nome_disciplina,
    concurso_id=None,
    incluir_pausados=False
):
    percentual = _expressao_percentual_atual()
    revisoes = _expressao_revisoes_totais()

    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    filtro_pausa = "" if incluir_pausados else "AND COALESCE(tc.pausado, 0) = 0"

    with conectar() as conexao:
        disciplina_id = _resolver_disciplina_id_conexao(
            conexao, nome_disciplina
        )
        if disciplina_id is None:
            return []
        linhas = conexao.execute(
            f"""
            SELECT
                t.id,
                t.nome,
                {revisoes} AS quantidade_revisoes,
                (
                    SELECT r.data
                    FROM revisoes r
                    WHERE r.topico_id = t.id
                    ORDER BY r.data DESC, r.id DESC
                    LIMIT 1
                ) AS ultima_revisao,
                c.proxima_revisao,
                {percentual} AS percentual_atual,
                COALESCE(
                    tc.importancia,
                    3
                ) AS importancia
            FROM topicos t
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
                {filtro_pausa}
            LEFT JOIN controle_topico c
                ON c.topico_id = t.id
            WHERE d.id = ?
            ORDER BY t.nome COLLATE NOCASE
            """,
            (
                concurso_id,
                concurso_id,
                disciplina_id
            )
        ).fetchall()
        return _ordenar_linhas_topicos(nome_disciplina, linhas)


def listar_topicos_gerenciamento(nome_disciplina, concurso_id=None):
    """Lista tópicos incluídos no perfil, inclusive os temporariamente desligados.

    Mantém os sete campos históricos de ``listar_topicos`` e acrescenta
    ``pausado`` como oitavo valor.
    """
    percentual = _expressao_percentual_atual()
    revisoes = _expressao_revisoes_totais()
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]

    with conectar() as conexao:
        disciplina_id = _resolver_disciplina_id_conexao(
            conexao, nome_disciplina
        )
        if disciplina_id is None:
            return []
        linhas = conexao.execute(
            f"""
            SELECT
                t.id,
                t.nome,
                {revisoes} AS quantidade_revisoes,
                (
                    SELECT r.data
                    FROM revisoes r
                    WHERE r.topico_id = t.id
                    ORDER BY r.data DESC, r.id DESC
                    LIMIT 1
                ) AS ultima_revisao,
                c.proxima_revisao,
                {percentual} AS percentual_atual,
                COALESCE(tc.importancia, 3) AS importancia,
                COALESCE(tc.pausado, 0) AS pausado
            FROM topicos t
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
            LEFT JOIN controle_topico c
                ON c.topico_id = t.id
            WHERE d.id = ?
            ORDER BY t.nome COLLATE NOCASE
            """,
            (concurso_id, concurso_id, disciplina_id),
        ).fetchall()
        return _ordenar_linhas_topicos(nome_disciplina, linhas)


def definir_topico_pausado(topico_id, pausado=True, concurso_id=None):
    """Desliga/reativa um tópico apenas no perfil informado, sem apagar dados."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    topico_id = int(topico_id)
    concurso_id = int(concurso_id)
    valor = 1 if pausado else 0
    with conectar() as conexao:
        existe = conexao.execute(
            "SELECT 1 FROM topicos WHERE id = ?", (topico_id,)
        ).fetchone()
        if existe is None:
            return False
        conexao.execute(
            """
            INSERT OR IGNORE INTO topico_concurso_importancia
                (topico_id, concurso_id, importancia, incluido, pausado)
            VALUES (?, ?, 3, 1, 0)
            """,
            (topico_id, concurso_id),
        )
        conexao.execute(
            """
            UPDATE topico_concurso_importancia
            SET pausado = ?
            WHERE topico_id = ? AND concurso_id = ?
            """,
            (valor, topico_id, concurso_id),
        )
    return True


def topico_esta_pausado(topico_id, concurso_id=None):
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT COALESCE(pausado, 0)
            FROM topico_concurso_importancia
            WHERE topico_id = ? AND concurso_id = ?
            """,
            (int(topico_id), int(concurso_id)),
        ).fetchone()
    return bool(linha and linha[0])


def listar_topicos_pausados_ids(concurso_id=None):
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT topico_id
            FROM topico_concurso_importancia
            WHERE concurso_id = ?
              AND incluido = 1
              AND COALESCE(pausado, 0) = 1
            """,
            (int(concurso_id),),
        ).fetchall()
    return {int(linha[0]) for linha in linhas}


def adicionar_topico(
    nome_disciplina,
    nome_topico
):
    nome_disciplina = str(nome_disciplina or "").strip()
    nome_topico = str(nome_topico or "").strip()
    if not nome_disciplina or not nome_topico:
        return False

    concurso_ativo_id = obter_concurso_ativo()[0]
    concurso_padrao_id = obter_concurso_padrao()[0]

    with conectar() as conexao:
        disciplina_id = _resolver_disciplina_id_conexao(
            conexao, nome_disciplina
        )

        if disciplina_id is None:
            cursor = conexao.execute(
                "INSERT INTO disciplinas (nome) VALUES (?)",
                (nome_disciplina,)
            )
            disciplina_id = int(cursor.lastrowid)
            _registrar_alias_disciplina(
                conexao, disciplina_id, nome_disciplina, "criacao"
            )

        if _alias_conflita_topico(
            conexao, disciplina_id, nome_topico
        ):
            return False

        try:
            cursor = conexao.execute(
                """
                INSERT INTO topicos (disciplina_id, nome)
                VALUES (?, ?)
                """,
                (disciplina_id, nome_topico)
            )
            topico_id = int(cursor.lastrowid)
            _registrar_alias_topico(
                conexao, topico_id, nome_topico, "criacao"
            )

            conexao.execute(
                "INSERT OR IGNORE INTO controle_topico (topico_id) VALUES (?)",
                (topico_id,)
            )

            perfis_iniciais = {concurso_padrao_id, concurso_ativo_id}
            for concurso_id in perfis_iniciais:
                conexao.execute(
                    """
                    INSERT INTO disciplina_concurso_inclusao (
                        disciplina_id, concurso_id, incluido
                    )
                    VALUES (?, ?, 1)
                    ON CONFLICT(disciplina_id, concurso_id)
                    DO UPDATE SET incluido = 1
                    """,
                    (disciplina_id, concurso_id)
                )
                conexao.execute(
                    """
                    INSERT INTO topico_concurso_importancia (
                        topico_id, concurso_id, importancia, incluido
                    )
                    VALUES (?, ?, 3, 1)
                    ON CONFLICT(topico_id, concurso_id)
                    DO UPDATE SET incluido = 1
                    """,
                    (topico_id, concurso_id)
                )
            return True

        except sqlite3.IntegrityError:
            return False


def renomear_topico(topico_id, novo_nome):
    novo_nome = str(novo_nome or "").strip()
    if not novo_nome:
        return False
    with conectar() as conexao:
        atual = conexao.execute(
            "SELECT nome, disciplina_id FROM topicos WHERE id = ?",
            (int(topico_id),),
        ).fetchone()
        if atual is None:
            return False
        nome_anterior = str(atual[0])
        disciplina_id = int(atual[1])
        if _alias_conflita_topico(
            conexao, disciplina_id, novo_nome, ignorar_id=topico_id
        ):
            return False
        try:
            cursor = conexao.execute(
                "UPDATE topicos SET nome = ? WHERE id = ?",
                (novo_nome, int(topico_id))
            )
            if cursor.rowcount <= 0:
                return False
            _registrar_alias_topico(
                conexao, topico_id, nome_anterior, "renomeacao"
            )
            _registrar_alias_topico(
                conexao, topico_id, novo_nome, "atual"
            )
            return True
        except sqlite3.IntegrityError:
            return False


def excluir_topico(topico_id):
    with conectar() as conexao:
        conexao.execute(
            "DELETE FROM topicos WHERE id = ?",
            (topico_id,)
        )


def contar_revisoes_programa(topico_id):
    with conectar() as conexao:
        return conexao.execute(
            "SELECT COUNT(*) FROM revisoes WHERE topico_id = ?",
            (topico_id,)
        ).fetchone()[0]


def atualizar_importancia_topico(
    topico_id,
    importancia,
    concurso_id=None
):
    importancia = max(
        1,
        min(
            5,
            int(importancia)
        )
    )

    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT incluido
            FROM topico_concurso_importancia
            WHERE
                topico_id = ?
                AND concurso_id = ?
            """,
            (
                topico_id,
                concurso_id
            )
        ).fetchone()

        incluido = (
            1
            if linha is None
            else int(linha[0])
        )

        conexao.execute(
            """
            INSERT INTO topico_concurso_importancia (
                topico_id,
                concurso_id,
                importancia,
                incluido
            )
            VALUES (
                ?,
                ?,
                ?,
                ?
            )
            ON CONFLICT(
                topico_id,
                concurso_id
            )
            DO UPDATE SET
                importancia = excluded.importancia
            """,
            (
                topico_id,
                concurso_id,
                importancia,
                incluido
            )
        )

        padrao = conexao.execute(
            """
            SELECT e_padrao
            FROM concursos
            WHERE id = ?
            """,
            (concurso_id,)
        ).fetchone()

        if (
            padrao is not None
            and padrao[0] == 1
        ):
            conexao.execute(
                """
                INSERT OR IGNORE INTO controle_topico (
                    topico_id
                )
                VALUES (?)
                """,
                (topico_id,)
            )

            conexao.execute(
                """
                UPDATE controle_topico
                SET importancia = ?
                WHERE topico_id = ?
                """,
                (
                    importancia,
                    topico_id
                )
            )


def obter_importancia_topico(
    topico_id,
    concurso_id=None
):
    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT importancia
            FROM topico_concurso_importancia
            WHERE
                topico_id = ?
                AND concurso_id = ?
            """,
            (
                topico_id,
                concurso_id
            )
        ).fetchone()

        if linha is None:
            return 3

        return int(
            linha[0]
        )


def _normalizar_chave_conteudo(texto):
    """Normaliza rótulos legais ignorando caixa, acentos e separadores.

    Títulos e capítulos podem aparecer com dois-pontos, hífen ou travessão
    (ex.: ``TÍTULO I – ...`` e ``Título I: ...``). Para fins de vínculo,
    todos esses formatos representam o mesmo conteúdo.
    """
    texto = unicodedata.normalize(
        "NFD",
        str(texto or "")
    )
    texto = "".join(
        caractere
        for caractere in texto
        if unicodedata.category(caractere) != "Mn"
    )
    texto = re.sub(r"[\W_]+", " ", texto.lower(), flags=re.UNICODE)
    return " ".join(texto.split())


def _gerar_chave_estavel(prefixo):
    return f"{prefixo}_{uuid.uuid4().hex}"


def _garantir_coluna_chave_estavel(conexao, tabela, prefixo):
    colunas = {
        linha[1]
        for linha in conexao.execute(
            f"PRAGMA table_info({tabela})"
        ).fetchall()
    }
    if "chave_estavel" not in colunas:
        conexao.execute(
            f"ALTER TABLE {tabela} ADD COLUMN chave_estavel TEXT"
        )

    linhas = conexao.execute(
        f"SELECT id FROM {tabela} WHERE chave_estavel IS NULL OR TRIM(chave_estavel) = ''"
    ).fetchall()
    for (entidade_id,) in linhas:
        conexao.execute(
            f"UPDATE {tabela} SET chave_estavel = ? WHERE id = ?",
            (_gerar_chave_estavel(prefixo), int(entidade_id)),
        )

    conexao.execute(
        f"""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_{tabela}_chave_estavel
        ON {tabela}(chave_estavel)
        WHERE chave_estavel IS NOT NULL
        """
    )

    # Protege também inserções feitas por scripts legados que ainda gravam
    # diretamente nas tabelas, sem passar pelas funções de alto nível.
    conexao.execute(
        f"""
        CREATE TRIGGER IF NOT EXISTS trg_{tabela}_chave_estavel
        AFTER INSERT ON {tabela}
        WHEN NEW.chave_estavel IS NULL OR TRIM(NEW.chave_estavel) = ''
        BEGIN
            UPDATE {tabela}
            SET chave_estavel = '{prefixo}_' || lower(hex(randomblob(16)))
            WHERE id = NEW.id;
        END
        """
    )


def _registrar_alias_disciplina(conexao, disciplina_id, nome, origem="atual"):
    nome = str(nome or "").strip()
    chave = _normalizar_chave_conteudo(nome)
    if not nome or not chave:
        return
    conexao.execute(
        """
        INSERT INTO aliases_disciplinas (
            disciplina_id, nome, nome_normalizado, origem
        )
        VALUES (?, ?, ?, ?)
        ON CONFLICT(disciplina_id, nome_normalizado)
        DO UPDATE SET nome = excluded.nome
        """,
        (int(disciplina_id), nome, chave, str(origem or "atual")),
    )


def _garantir_nomenclatura_ctb(conexao):
    """Mantém o nome oficial do CTB sem perder compatibilidade com a sigla.

    A identidade estrutural (id/chave_estavel) permanece a mesma. O nome
    histórico ``CTB`` vira alias, assim como a forma de exibição com a sigla.
    """
    linha_oficial = conexao.execute(
        "SELECT id FROM disciplinas WHERE nome = ? LIMIT 1",
        (CTB_NOME_OFICIAL,),
    ).fetchone()
    linha_sigla = conexao.execute(
        "SELECT id FROM disciplinas WHERE nome = ? LIMIT 1",
        (CTB_SIGLA,),
    ).fetchone()

    disciplina_id = None
    if linha_oficial is not None:
        disciplina_id = int(linha_oficial[0])
    elif linha_sigla is not None:
        disciplina_id = int(linha_sigla[0])
        # Guarda o rótulo antigo antes da troca; o ID e todas as FKs são
        # preservados.
        _registrar_alias_disciplina(
            conexao, disciplina_id, CTB_SIGLA, "sigla"
        )
        conexao.execute(
            "UPDATE disciplinas SET nome = ? WHERE id = ?",
            (CTB_NOME_OFICIAL, disciplina_id),
        )

    if disciplina_id is None:
        return None

    for alias in CTB_ALIASES:
        _registrar_alias_disciplina(
            conexao, disciplina_id, alias,
            "sigla" if alias == CTB_SIGLA else "oficial",
        )
    return disciplina_id


def obter_disciplina_ctb_id():
    """Retorna a identidade estrutural da disciplina CTB, se cadastrada."""
    with conectar() as conexao:
        return _resolver_disciplina_id_conexao(conexao, CTB_SIGLA)


def eh_disciplina_ctb(referencia):
    """Aceita ID, nome oficial, sigla ou alias de importação do CTB."""
    with conectar() as conexao:
        alvo = _resolver_disciplina_id_conexao(conexao, CTB_SIGLA)
        atual = _resolver_disciplina_id_conexao(conexao, referencia)
        return (
            alvo is not None
            and atual is not None
            and int(alvo) == int(atual)
        )


def _registrar_alias_topico(conexao, topico_id, nome, origem="atual"):
    nome = str(nome or "").strip()
    chave = _normalizar_chave_conteudo(nome)
    if not nome or not chave:
        return
    linha = conexao.execute(
        "SELECT disciplina_id FROM topicos WHERE id = ?",
        (int(topico_id),),
    ).fetchone()
    if linha is None:
        return
    conexao.execute(
        """
        INSERT INTO aliases_topicos (
            topico_id, disciplina_id, nome, nome_normalizado, origem
        )
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(topico_id, nome_normalizado)
        DO UPDATE SET nome = excluded.nome
        """,
        (
            int(topico_id), int(linha[0]), nome, chave,
            str(origem or "atual"),
        ),
    )


def _registrar_alias_capitulo(conexao, capitulo_id, nome, origem="atual"):
    nome = str(nome or "").strip()
    chave = _normalizar_chave_conteudo(nome)
    if not nome or not chave:
        return
    linha = conexao.execute(
        "SELECT topico_id FROM capitulos_topico WHERE id = ?",
        (int(capitulo_id),),
    ).fetchone()
    if linha is None:
        return
    conexao.execute(
        """
        INSERT INTO aliases_capitulos (
            capitulo_id, topico_id, nome, nome_normalizado, origem
        )
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(capitulo_id, nome_normalizado)
        DO UPDATE SET nome = excluded.nome
        """,
        (
            int(capitulo_id), int(linha[0]), nome, chave,
            str(origem or "atual"),
        ),
    )


def _alias_conflita_disciplina(conexao, nome, ignorar_id=None):
    chave = _normalizar_chave_conteudo(nome)
    if not chave:
        return False
    parametros = [chave]
    filtro = ""
    if ignorar_id is not None:
        filtro = " AND disciplina_id <> ?"
        parametros.append(int(ignorar_id))
    return bool(conexao.execute(
        f"SELECT 1 FROM aliases_disciplinas WHERE nome_normalizado = ?{filtro} LIMIT 1",
        parametros,
    ).fetchone())


def _alias_conflita_topico(conexao, disciplina_id, nome, ignorar_id=None):
    chave = _normalizar_chave_conteudo(nome)
    if not chave:
        return False
    parametros = [int(disciplina_id), chave]
    filtro = ""
    if ignorar_id is not None:
        filtro = " AND topico_id <> ?"
        parametros.append(int(ignorar_id))
    return bool(conexao.execute(
        f"""
        SELECT 1 FROM aliases_topicos
        WHERE disciplina_id = ? AND nome_normalizado = ?{filtro}
        LIMIT 1
        """,
        parametros,
    ).fetchone())


def _alias_conflita_capitulo(conexao, topico_id, nome, ignorar_id=None):
    chave = _normalizar_chave_conteudo(nome)
    if not chave:
        return False
    parametros = [int(topico_id), chave]
    filtro = ""
    if ignorar_id is not None:
        filtro = " AND capitulo_id <> ?"
        parametros.append(int(ignorar_id))
    return bool(conexao.execute(
        f"""
        SELECT 1 FROM aliases_capitulos
        WHERE topico_id = ? AND nome_normalizado = ?{filtro}
        LIMIT 1
        """,
        parametros,
    ).fetchone())


def _garantir_identidades_estruturais(conexao):
    """Cria chaves persistentes e histórico de nomes para toda a árvore.

    ``id`` continua sendo a FK operacional do SQLite. ``chave_estavel`` é a
    identidade lógica durável: renomear um conteúdo não a altera. As tabelas
    de aliases preservam nomes anteriores para que importadores e integrações
    consigam reencontrar o mesmo conteúdo depois de uma renomeação.
    """
    _garantir_coluna_chave_estavel(conexao, "disciplinas", "disc")
    _garantir_coluna_chave_estavel(conexao, "topicos", "top")
    _garantir_coluna_chave_estavel(conexao, "capitulos_topico", "cap")

    conexao.execute(
        """
        CREATE TABLE IF NOT EXISTS aliases_disciplinas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            disciplina_id INTEGER NOT NULL,
            nome TEXT NOT NULL,
            nome_normalizado TEXT NOT NULL,
            origem TEXT NOT NULL DEFAULT 'atual',
            criado_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            UNIQUE (disciplina_id, nome_normalizado),
            FOREIGN KEY (disciplina_id)
                REFERENCES disciplinas(id)
                ON DELETE CASCADE
        )
        """
    )
    conexao.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_alias_disciplina_nome
        ON aliases_disciplinas(nome_normalizado, disciplina_id)
        """
    )

    conexao.execute(
        """
        CREATE TABLE IF NOT EXISTS aliases_topicos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            topico_id INTEGER NOT NULL,
            disciplina_id INTEGER NOT NULL,
            nome TEXT NOT NULL,
            nome_normalizado TEXT NOT NULL,
            origem TEXT NOT NULL DEFAULT 'atual',
            criado_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            UNIQUE (topico_id, nome_normalizado),
            FOREIGN KEY (topico_id)
                REFERENCES topicos(id)
                ON DELETE CASCADE,
            FOREIGN KEY (disciplina_id)
                REFERENCES disciplinas(id)
                ON DELETE CASCADE
        )
        """
    )
    conexao.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_alias_topico_nome
        ON aliases_topicos(disciplina_id, nome_normalizado, topico_id)
        """
    )

    conexao.execute(
        """
        CREATE TABLE IF NOT EXISTS aliases_capitulos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            capitulo_id INTEGER NOT NULL,
            topico_id INTEGER NOT NULL,
            nome TEXT NOT NULL,
            nome_normalizado TEXT NOT NULL,
            origem TEXT NOT NULL DEFAULT 'atual',
            criado_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            UNIQUE (capitulo_id, nome_normalizado),
            FOREIGN KEY (capitulo_id)
                REFERENCES capitulos_topico(id)
                ON DELETE CASCADE,
            FOREIGN KEY (topico_id)
                REFERENCES topicos(id)
                ON DELETE CASCADE
        )
        """
    )
    conexao.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_alias_capitulo_nome
        ON aliases_capitulos(topico_id, nome_normalizado, capitulo_id)
        """
    )

    for disciplina_id, nome in conexao.execute(
        "SELECT id, nome FROM disciplinas"
    ).fetchall():
        _registrar_alias_disciplina(conexao, disciplina_id, nome, "atual")

    for topico_id, nome in conexao.execute(
        "SELECT id, nome FROM topicos"
    ).fetchall():
        _registrar_alias_topico(conexao, topico_id, nome, "atual")

    for capitulo_id, nome in conexao.execute(
        "SELECT id, nome FROM capitulos_topico"
    ).fetchall():
        _registrar_alias_capitulo(conexao, capitulo_id, nome, "atual")

    # Alguns rótulos antigos de Direito Penal já foram consolidados antes da
    # criação desta camada. Eles continuam válidos como aliases de importação.
    penal = conexao.execute(
        "SELECT id FROM disciplinas WHERE nome = 'Direito Penal' LIMIT 1"
    ).fetchone()
    if penal is not None:
        penal_id = int(penal[0])
        aliases_legados = (
            ("Aplicação da Lei Penal", "TÍTULO I – DA APLICAÇÃO DA LEI PENAL"),
            ("Do Crime", "TÍTULO II – DO CRIME"),
            ("Imputabilidade Penal", "TÍTULO III – DA IMPUTABILIDADE PENAL"),
            ("Concurso de Pessoas", "TÍTULO IV – DO CONCURSO DE PESSOAS"),
            ("Das Penas", "TÍTULO V – DAS PENAS"),
            ("Crimes contra o Patrimônio", "TÍTULO II – DOS CRIMES CONTRA O PATRIMÔNIO"),
        )
        topicos_penal = conexao.execute(
            "SELECT id, nome FROM topicos WHERE disciplina_id = ?",
            (penal_id,),
        ).fetchall()
        por_nome = {
            _normalizar_chave_conteudo(nome): int(topico_id)
            for topico_id, nome in topicos_penal
        }
        for alias, atual in aliases_legados:
            destino = por_nome.get(_normalizar_chave_conteudo(atual))
            if destino is not None:
                _registrar_alias_topico(conexao, destino, alias, "legado")


def _resolver_disciplina_id_conexao(conexao, referencia):
    if referencia is None:
        return None
    if isinstance(referencia, int):
        linha = conexao.execute(
            "SELECT id FROM disciplinas WHERE id = ?", (int(referencia),)
        ).fetchone()
        return int(linha[0]) if linha else None

    texto = str(referencia or "").strip()
    if not texto:
        return None

    linha = conexao.execute(
        "SELECT id FROM disciplinas WHERE chave_estavel = ?",
        (texto,),
    ).fetchone()
    if linha:
        return int(linha[0])

    chave = _normalizar_chave_conteudo(texto)
    linhas = conexao.execute(
        """
        SELECT DISTINCT disciplina_id
        FROM aliases_disciplinas
        WHERE nome_normalizado = ?
        """,
        (chave,),
    ).fetchall()
    ids = {int(linha[0]) for linha in linhas}
    return next(iter(ids)) if len(ids) == 1 else None


def _resolver_topico_id_conexao(conexao, disciplina_referencia, topico_referencia):
    if topico_referencia is None:
        return None
    if isinstance(topico_referencia, int):
        linha = conexao.execute(
            "SELECT id, disciplina_id FROM topicos WHERE id = ?",
            (int(topico_referencia),),
        ).fetchone()
        if linha is None:
            return None
        if disciplina_referencia is None:
            return int(linha[0])
        disciplina_id = _resolver_disciplina_id_conexao(conexao, disciplina_referencia)
        return int(linha[0]) if disciplina_id == int(linha[1]) else None

    texto = str(topico_referencia or "").strip()
    if not texto:
        return None

    parametros = [texto]
    filtro_disciplina = ""
    disciplina_id = None
    if disciplina_referencia is not None:
        disciplina_id = _resolver_disciplina_id_conexao(conexao, disciplina_referencia)
        if disciplina_id is None:
            return None
        filtro_disciplina = " AND disciplina_id = ?"
        parametros.append(disciplina_id)

    linhas = conexao.execute(
        f"SELECT id FROM topicos WHERE chave_estavel = ?{filtro_disciplina}",
        parametros,
    ).fetchall()
    if len(linhas) == 1:
        return int(linhas[0][0])

    chave = _normalizar_chave_conteudo(texto)
    if disciplina_id is None:
        linhas = conexao.execute(
            """
            SELECT DISTINCT topico_id
            FROM aliases_topicos
            WHERE nome_normalizado = ?
            """,
            (chave,),
        ).fetchall()
    else:
        linhas = conexao.execute(
            """
            SELECT DISTINCT topico_id
            FROM aliases_topicos
            WHERE disciplina_id = ? AND nome_normalizado = ?
            """,
            (disciplina_id, chave),
        ).fetchall()
    ids = {int(linha[0]) for linha in linhas}
    return next(iter(ids)) if len(ids) == 1 else None


def _resolver_capitulo_id_conexao(conexao, topico_referencia, capitulo_referencia):
    if capitulo_referencia is None:
        return None
    if isinstance(capitulo_referencia, int):
        linha = conexao.execute(
            "SELECT id, topico_id FROM capitulos_topico WHERE id = ?",
            (int(capitulo_referencia),),
        ).fetchone()
        if linha is None:
            return None
        if topico_referencia is None:
            return int(linha[0])
        topico_id = _resolver_topico_id_conexao(conexao, None, topico_referencia)
        return int(linha[0]) if topico_id == int(linha[1]) else None

    texto = str(capitulo_referencia or "").strip()
    if not texto:
        return None

    topico_id = None
    if topico_referencia is not None:
        topico_id = _resolver_topico_id_conexao(conexao, None, topico_referencia)
        if topico_id is None:
            return None

    if topico_id is None:
        linhas = conexao.execute(
            "SELECT id FROM capitulos_topico WHERE chave_estavel = ?",
            (texto,),
        ).fetchall()
    else:
        linhas = conexao.execute(
            "SELECT id FROM capitulos_topico WHERE chave_estavel = ? AND topico_id = ?",
            (texto, topico_id),
        ).fetchall()
    if len(linhas) == 1:
        return int(linhas[0][0])

    chave = _normalizar_chave_conteudo(texto)
    if topico_id is None:
        linhas = conexao.execute(
            """
            SELECT DISTINCT capitulo_id
            FROM aliases_capitulos
            WHERE nome_normalizado = ?
            """,
            (chave,),
        ).fetchall()
    else:
        linhas = conexao.execute(
            """
            SELECT DISTINCT capitulo_id
            FROM aliases_capitulos
            WHERE topico_id = ? AND nome_normalizado = ?
            """,
            (topico_id, chave),
        ).fetchall()
    ids = {int(linha[0]) for linha in linhas}
    return next(iter(ids)) if len(ids) == 1 else None


def resolver_disciplina_id_estrutural(referencia):
    with conectar() as conexao:
        return _resolver_disciplina_id_conexao(conexao, referencia)


def resolver_topico_id_estrutural(disciplina_referencia, topico_referencia):
    with conectar() as conexao:
        return _resolver_topico_id_conexao(
            conexao, disciplina_referencia, topico_referencia
        )


def resolver_capitulo_id_estrutural(topico_referencia, capitulo_referencia):
    with conectar() as conexao:
        return _resolver_capitulo_id_conexao(
            conexao, topico_referencia, capitulo_referencia
        )


def obter_identidade_conteudo(tipo, entidade_id):
    tipo = str(tipo or "").strip().lower()
    tabelas = {
        "disciplina": ("disciplinas", None),
        "topico": ("topicos", "disciplina_id"),
        "capitulo": ("capitulos_topico", "topico_id"),
    }
    if tipo not in tabelas:
        return None
    tabela, coluna_pai = tabelas[tipo]
    with conectar() as conexao:
        campos = "id, nome, chave_estavel"
        if coluna_pai:
            campos += f", {coluna_pai}"
        linha = conexao.execute(
            f"SELECT {campos} FROM {tabela} WHERE id = ?",
            (int(entidade_id),),
        ).fetchone()
    if linha is None:
        return None
    resultado = {
        "tipo": tipo,
        "id": int(linha[0]),
        "nome": str(linha[1]),
        "chave_estavel": str(linha[2] or ""),
    }
    if coluna_pai:
        resultado[coluna_pai] = int(linha[3])
    return resultado


def auditar_estrutura_conteudos():
    """Audita integridade lógica da árvore sem alterar qualquer registro."""
    with conectar() as conexao:
        totais = {
            "disciplinas": int(conexao.execute("SELECT COUNT(*) FROM disciplinas").fetchone()[0]),
            "topicos": int(conexao.execute("SELECT COUNT(*) FROM topicos").fetchone()[0]),
            "capitulos": int(conexao.execute("SELECT COUNT(*) FROM capitulos_topico").fetchone()[0]),
        }
        sem_chave = {
            "disciplinas": int(conexao.execute(
                "SELECT COUNT(*) FROM disciplinas WHERE chave_estavel IS NULL OR TRIM(chave_estavel) = ''"
            ).fetchone()[0]),
            "topicos": int(conexao.execute(
                "SELECT COUNT(*) FROM topicos WHERE chave_estavel IS NULL OR TRIM(chave_estavel) = ''"
            ).fetchone()[0]),
            "capitulos": int(conexao.execute(
                "SELECT COUNT(*) FROM capitulos_topico WHERE chave_estavel IS NULL OR TRIM(chave_estavel) = ''"
            ).fetchone()[0]),
        }

        colisoes_alias = {
            "disciplinas": conexao.execute(
                """
                SELECT nome_normalizado, COUNT(DISTINCT disciplina_id)
                FROM aliases_disciplinas
                GROUP BY nome_normalizado
                HAVING COUNT(DISTINCT disciplina_id) > 1
                """
            ).fetchall(),
            "topicos": conexao.execute(
                """
                SELECT disciplina_id, nome_normalizado, COUNT(DISTINCT topico_id)
                FROM aliases_topicos
                GROUP BY disciplina_id, nome_normalizado
                HAVING COUNT(DISTINCT topico_id) > 1
                """
            ).fetchall(),
            "capitulos": conexao.execute(
                """
                SELECT topico_id, nome_normalizado, COUNT(DISTINCT capitulo_id)
                FROM aliases_capitulos
                GROUP BY topico_id, nome_normalizado
                HAVING COUNT(DISTINCT capitulo_id) > 1
                """
            ).fetchall(),
        }
        fks = conexao.execute("PRAGMA foreign_key_check").fetchall()

    ok = (
        not any(sem_chave.values())
        and not any(colisoes_alias.values())
        and not fks
    )
    return {
        "ok": bool(ok),
        "totais": totais,
        "sem_chave_estavel": sem_chave,
        "colisoes_alias": colisoes_alias,
        "foreign_key_check": fks,
    }


# Estrutura oficial de Direito Penal usada pelo VighnaStudy.
#
# Títulos sem capítulos formais ficam com uma tupla vazia. Isso é
# intencional: o programa não cria subdivisões artificiais nesses casos.
ESTRUTURA_DIREITO_PENAL = (
    # PARTE GERAL
    ("TÍTULO I – DA APLICAÇÃO DA LEI PENAL", ()),
    ("TÍTULO II – DO CRIME", ()),
    ("TÍTULO III – DA IMPUTABILIDADE PENAL", ()),
    ("TÍTULO IV – DO CONCURSO DE PESSOAS", ()),
    (
        "TÍTULO V – DAS PENAS",
        (
            "Capítulo I – Das Espécies de Pena",
            "Capítulo II – Da Cominação das Penas",
            "Capítulo III – Da Aplicação da Pena",
            "Capítulo IV – Da Suspensão Condicional da Pena",
            "Capítulo V – Do Livramento Condicional",
            "Capítulo VI – Dos Efeitos da Condenação",
            "Capítulo VII – Da Reabilitação",
        ),
    ),
    ("TÍTULO VI – DAS MEDIDAS DE SEGURANÇA", ()),
    ("TÍTULO VII – DA AÇÃO PENAL", ()),
    ("TÍTULO VIII – DA EXTINÇÃO DA PUNIBILIDADE", ()),

    # PARTE ESPECIAL
    (
        "TÍTULO I – DOS CRIMES CONTRA A PESSOA",
        (
            "Capítulo I – Dos Crimes Contra a Vida",
            "Capítulo II – Das Lesões Corporais",
            "Capítulo III – Da Periclitação da Vida e da Saúde",
            "Capítulo IV – Da Rixa",
            "Capítulo V – Dos Crimes Contra a Honra",
            "Capítulo VI – Dos Crimes Contra a Liberdade Individual",
            "Capítulo VII – Dos Crimes Contra a Inviolabilidade dos Segredos",
        ),
    ),
    (
        "TÍTULO II – DOS CRIMES CONTRA O PATRIMÔNIO",
        (
            "Capítulo I – Do Furto",
            "Capítulo II – Do Roubo e da Extorsão",
            "Capítulo III – Da Usurpação",
            "Capítulo IV – Do Dano",
            "Capítulo V – Da Apropriação Indébita",
            "Capítulo VI – Do Estelionato e Outras Fraudes",
            "Capítulo VII – Da Receptação",
            "Capítulo VIII – Disposições Gerais",
        ),
    ),
    (
        "TÍTULO III – DOS CRIMES CONTRA A PROPRIEDADE IMATERIAL",
        (
            "Capítulo I – Dos Crimes Contra a Propriedade Intelectual",
            "Capítulo II – Dos Crimes Contra o Privilégio de Invenção",
            "Capítulo III – Dos Crimes Contra as Marcas de Indústria e Comércio",
            "Capítulo IV – Dos Crimes de Concorrência Desleal",
        ),
    ),
    ("TÍTULO IV – DOS CRIMES CONTRA A ORGANIZAÇÃO DO TRABALHO", ()),
    (
        "TÍTULO V – DOS CRIMES CONTRA O SENTIMENTO RELIGIOSO E CONTRA O RESPEITO AOS MORTOS",
        (
            "Capítulo I – Dos Crimes Contra o Sentimento Religioso",
            "Capítulo II – Dos Crimes Contra o Respeito aos Mortos",
        ),
    ),
    (
        "TÍTULO VI – DOS CRIMES CONTRA A DIGNIDADE SEXUAL",
        (
            "Capítulo I – Dos Crimes Contra a Liberdade Sexual",
            "Capítulo II – Dos Crimes Sexuais Contra Vulnerável",
            "Capítulo III – Do Lenocínio e do Tráfico de Pessoas para Fim de Prostituição ou Outra Forma de Exploração Sexual",
            "Capítulo IV – Do Ultraje Público ao Pudor",
            "Capítulo V – Disposições Gerais",
        ),
    ),
    (
        "TÍTULO VII – DOS CRIMES CONTRA A FAMÍLIA",
        (
            "Capítulo I – Dos Crimes Contra o Casamento",
            "Capítulo II – Dos Crimes Contra o Estado de Filiação",
            "Capítulo III – Dos Crimes Contra a Assistência Familiar",
            "Capítulo IV – Dos Crimes Contra o Pátrio Poder, Tutela ou Curatela",
        ),
    ),
    (
        "TÍTULO VIII – DOS CRIMES CONTRA A INCOLUMIDADE PÚBLICA",
        (
            "Capítulo I – Dos Crimes de Perigo Comum",
            "Capítulo II – Dos Crimes Contra a Segurança dos Meios de Comunicação e Transporte e Outros Serviços Públicos",
            "Capítulo III – Dos Crimes Contra a Saúde Pública",
        ),
    ),
    ("TÍTULO IX – DOS CRIMES CONTRA A PAZ PÚBLICA", ()),
    (
        "TÍTULO X – DOS CRIMES CONTRA A FÉ PÚBLICA",
        (
            "Capítulo I – Da Moeda Falsa",
            "Capítulo II – Da Falsidade de Títulos e Outros Papéis Públicos",
            "Capítulo III – Da Falsidade Documental",
            "Capítulo IV – De Outras Falsidades",
            "Capítulo V – Das Fraudes em Certames de Interesse Público",
        ),
    ),
    (
        "TÍTULO XI – DOS CRIMES CONTRA A ADMINISTRAÇÃO PÚBLICA",
        (
            "Capítulo I – Dos Crimes Praticados por Funcionário Público Contra a Administração em Geral",
            "Capítulo II – Dos Crimes Praticados por Particular Contra a Administração em Geral",
            "Capítulo II-A – Dos Crimes Praticados por Particular Contra a Administração Pública Estrangeira",
            "Capítulo III – Dos Crimes Contra a Administração da Justiça",
            "Capítulo IV – Dos Crimes Contra as Finanças Públicas",
        ),
    ),
    (
        "TÍTULO XII – DOS CRIMES CONTRA O ESTADO DEMOCRÁTICO DE DIREITO",
        (
            "Capítulo I – Dos Crimes Contra a Soberania Nacional",
            "Capítulo II – Dos Crimes Contra Instituições Democráticas",
            "Capítulo III – Dos Crimes Contra o Funcionamento das Instituições Democráticas nas Eleições",
            "Capítulo IV – Dos Crimes Contra o Funcionamento dos Serviços Essenciais",
            "Capítulo V – Dos Crimes Contra a Cidadania",
            "Capítulo VI – Disposições Comuns",
        ),
    ),
)

# A ordem legal não é alfabética: a Parte Geral vem inteira antes da Parte
# Especial. Esses mapas permitem que qualquer tela preserve essa hierarquia.
ORDEM_DIREITO_PENAL = {
    _normalizar_chave_conteudo(titulo): indice
    for indice, (titulo, _capitulos) in enumerate(ESTRUTURA_DIREITO_PENAL)
}
PARTES_DIREITO_PENAL = {
    _normalizar_chave_conteudo(titulo): (
        "PARTE GERAL" if indice < 8 else "PARTE ESPECIAL"
    )
    for indice, (titulo, _capitulos) in enumerate(ESTRUTURA_DIREITO_PENAL)
}

def obter_parte_direito_penal(nome_topico):
    chave = _normalizar_chave_conteudo(nome_topico)
    parte = PARTES_DIREITO_PENAL.get(chave)
    if parte is not None:
        return parte

    # Se o título foi renomeado pela interface, consulta seus aliases para
    # recuperar a identidade legal sem depender do rótulo atual.
    try:
        with conectar() as conexao:
            candidatos = conexao.execute(
                """
                SELECT DISTINCT topico_id
                FROM aliases_topicos
                WHERE nome_normalizado = ?
                """,
                (chave,),
            ).fetchall()
            partes = set()
            for (topico_id,) in candidatos:
                aliases = conexao.execute(
                    "SELECT nome_normalizado FROM aliases_topicos WHERE topico_id = ?",
                    (int(topico_id),),
                ).fetchall()
                for (alias_chave,) in aliases:
                    parte_alias = PARTES_DIREITO_PENAL.get(alias_chave)
                    if parte_alias:
                        partes.add(parte_alias)
            if len(partes) == 1:
                return next(iter(partes))
    except sqlite3.DatabaseError:
        pass
    return None


def _ordenar_linhas_topicos(nome_disciplina, linhas):
    eh_penal = (
        _normalizar_chave_conteudo(nome_disciplina) == "direito penal"
    )
    ordem_por_id = {}
    try:
        with conectar() as conexao:
            disciplina_id = _resolver_disciplina_id_conexao(
                conexao, nome_disciplina
            )
            penal_id = _resolver_disciplina_id_conexao(
                conexao, "Direito Penal"
            )
            eh_penal = (
                penal_id is not None
                and disciplina_id is not None
                and int(disciplina_id) == int(penal_id)
            )
            if eh_penal:
                for linha in linhas:
                    topico_id = int(linha[0])
                    aliases = conexao.execute(
                        "SELECT nome_normalizado FROM aliases_topicos WHERE topico_id = ?",
                        (topico_id,),
                    ).fetchall()
                    ordens = [
                        ORDEM_DIREITO_PENAL[chave]
                        for (chave,) in aliases
                        if chave in ORDEM_DIREITO_PENAL
                    ]
                    if ordens:
                        ordem_por_id[topico_id] = min(ordens)
    except sqlite3.DatabaseError:
        pass

    if not eh_penal:
        return list(linhas)

    return sorted(
        linhas,
        key=lambda linha: (
            ordem_por_id.get(
                int(linha[0]),
                ORDEM_DIREITO_PENAL.get(
                    _normalizar_chave_conteudo(linha[1]),
                    10_000,
                ),
            ),
            _normalizar_chave_conteudo(linha[1]),
        ),
    )



CAPITULOS_DIREITO_PENAL = {
    _normalizar_chave_conteudo(titulo): tuple(capitulos)
    for titulo, capitulos in ESTRUTURA_DIREITO_PENAL
}

# Tópicos antigos que existiram antes da árvore completa de títulos. A
# migração abaixo consolida o histórico deles no título oficial equivalente.
ALIASES_TOPICOS_DIREITO_PENAL = {
    _normalizar_chave_conteudo("Aplicação da Lei Penal"):
        "TÍTULO I – DA APLICAÇÃO DA LEI PENAL",
    _normalizar_chave_conteudo("Do Crime"):
        "TÍTULO II – DO CRIME",
    _normalizar_chave_conteudo("Imputabilidade Penal"):
        "TÍTULO III – DA IMPUTABILIDADE PENAL",
    _normalizar_chave_conteudo("Concurso de Pessoas"):
        "TÍTULO IV – DO CONCURSO DE PESSOAS",
    _normalizar_chave_conteudo("Das Penas"):
        "TÍTULO V – DAS PENAS",
    _normalizar_chave_conteudo("Crimes contra o Patrimônio"):
        "TÍTULO II – DOS CRIMES CONTRA O PATRIMÔNIO",
}


def _normalizar_nome_capitulo_sem_numero(texto):
    texto = unicodedata.normalize("NFD", str(texto or "").lower())
    texto = "".join(
        caractere
        for caractere in texto
        if unicodedata.category(caractere) != "Mn"
    )
    texto = re.sub(
        r"^capitulo\s+(?:[ivxlcdm]+(?:-[a-z])?|\d+(?:-[a-z])?)\s*[:.\-–—]?\s*",
        "",
        texto,
    )
    texto = re.sub(r"[^a-z0-9]+", " ", texto)
    return " ".join(texto.split())


def _capitulo_destino_por_nome(nome_antigo, capitulos_destino):
    """Localiza um capítulo equivalente sem depender da numeração antiga."""
    if not capitulos_destino:
        return None

    chave_antiga = _normalizar_nome_capitulo_sem_numero(nome_antigo)
    aliases = {
        "das penas": "das especies de pena",
        "do lenocinio e do trafico de pessoa para fim de prostituicao ou outra forma de exploracao sexual":
            "do lenocinio e do trafico de pessoas para fim de prostituicao ou outra forma de exploracao sexual",
    }
    chave_antiga = aliases.get(chave_antiga, chave_antiga)

    candidatos = [
        item
        for item in capitulos_destino
        if _normalizar_nome_capitulo_sem_numero(item[1]) == chave_antiga
    ]
    if len(candidatos) == 1:
        return candidatos[0]
    return None


def _sincronizar_capitulos_penal_oficiais(conexao, topico_id, titulo, desejados):
    """Ajusta os capítulos de um título preservando questões sempre que seguro."""
    existentes = conexao.execute(
        """
        SELECT id, nome, ordem
        FROM capitulos_topico
        WHERE topico_id = ?
        ORDER BY ordem, id
        """,
        (int(topico_id),),
    ).fetchall()

    if not desejados:
        ids = [int(linha[0]) for linha in existentes]
        if ids:
            marcadores = ",".join("?" for _ in ids)
            conexao.execute(
                f"UPDATE questoes SET capitulo_id = NULL WHERE capitulo_id IN ({marcadores})",
                ids,
            )
            conexao.execute(
                "DELETE FROM capitulos_topico WHERE topico_id = ?",
                (int(topico_id),),
            )
        return

    por_nome_exato = {
        _normalizar_chave_conteudo(linha[1]): linha
        for linha in existentes
    }
    usados = set()
    capitulos_destino = []

    # Renomeações conhecidas em que o conteúdo permaneceu equivalente.
    renomeacoes_legadas = {
        (
            _normalizar_chave_conteudo("TÍTULO V – DAS PENAS"),
            _normalizar_chave_conteudo("Capítulo I: Das penas"),
        ): "Capítulo I: Das espécies de pena",
        (
            _normalizar_chave_conteudo("Título VI: Dos crimes contra a dignidade sexual"),
            _normalizar_chave_conteudo(
                "Capítulo V: Do lenocínio e do tráfico de pessoa para fim de prostituição ou outra forma de exploração sexual"
            ),
        ): "Capítulo III: Do lenocínio e do tráfico de pessoas para fim de prostituição ou outra forma de exploração sexual",
        (
            _normalizar_chave_conteudo("Título VI: Dos crimes contra a dignidade sexual"),
            _normalizar_chave_conteudo("Capítulo VI: Disposições gerais"),
        ): "Capítulo V: Disposições gerais",
    }
    titulo_chave = _normalizar_chave_conteudo(titulo)

    for ordem, nome_desejado in enumerate(desejados, start=1):
        escolhido = por_nome_exato.get(_normalizar_chave_conteudo(nome_desejado))
        if escolhido is not None and int(escolhido[0]) in usados:
            escolhido = None

        if escolhido is None:
            for linha in existentes:
                if int(linha[0]) in usados:
                    continue
                destino = renomeacoes_legadas.get(
                    (titulo_chave, _normalizar_chave_conteudo(linha[1]))
                )
                if destino and _normalizar_chave_conteudo(destino) == _normalizar_chave_conteudo(nome_desejado):
                    escolhido = linha
                    break

        if escolhido is None:
            semanticamente_iguais = [
                linha
                for linha in existentes
                if int(linha[0]) not in usados
                and _normalizar_nome_capitulo_sem_numero(linha[1])
                == _normalizar_nome_capitulo_sem_numero(nome_desejado)
            ]
            if len(semanticamente_iguais) == 1:
                escolhido = semanticamente_iguais[0]

        if escolhido is None:
            cursor = conexao.execute(
                """
                INSERT INTO capitulos_topico (topico_id, nome, ordem)
                VALUES (?, ?, ?)
                """,
                (int(topico_id), nome_desejado, int(ordem)),
            )
            capitulo_id = int(cursor.lastrowid)
            _registrar_alias_capitulo(
                conexao, capitulo_id, nome_desejado, "estrutura_oficial"
            )
        else:
            capitulo_id = int(escolhido[0])
            usados.add(capitulo_id)
            if escolhido[1] != nome_desejado or int(escolhido[2]) != ordem:
                _registrar_alias_capitulo(
                    conexao, capitulo_id, escolhido[1], "migracao"
                )
                conexao.execute(
                    """
                    UPDATE capitulos_topico
                    SET nome = ?, ordem = ?
                    WHERE id = ?
                    """,
                    (nome_desejado, int(ordem), capitulo_id),
                )
            _registrar_alias_capitulo(
                conexao, capitulo_id, nome_desejado, "atual"
            )

        capitulos_destino.append((capitulo_id, nome_desejado))

    ids_destino = {item[0] for item in capitulos_destino}
    for linha in existentes:
        capitulo_id = int(linha[0])
        if capitulo_id in ids_destino:
            continue
        destino = _capitulo_destino_por_nome(linha[1], capitulos_destino)
        if destino is None:
            conexao.execute(
                "UPDATE questoes SET capitulo_id = NULL WHERE capitulo_id = ?",
                (capitulo_id,),
            )
        else:
            conexao.execute(
                "UPDATE questoes SET capitulo_id = ? WHERE capitulo_id = ?",
                (int(destino[0]), capitulo_id),
            )
            _registrar_alias_capitulo(
                conexao, int(destino[0]), linha[1], "migracao"
            )
            aliases_antigos = conexao.execute(
                "SELECT nome FROM aliases_capitulos WHERE capitulo_id = ?",
                (capitulo_id,),
            ).fetchall()
            for (alias_nome,) in aliases_antigos:
                _registrar_alias_capitulo(
                    conexao, int(destino[0]), alias_nome, "migracao"
                )
        conexao.execute(
            "DELETE FROM capitulos_topico WHERE id = ?",
            (capitulo_id,),
        )


def _mesclar_topico_penal_legado(conexao, topico_antigo_id, topico_destino_id, nome_destino):
    """Consolida um tópico legado no título oficial sem perder histórico."""
    topico_antigo_id = int(topico_antigo_id)
    topico_destino_id = int(topico_destino_id)
    if topico_antigo_id == topico_destino_id:
        return

    antigo_nome = conexao.execute(
        "SELECT nome FROM topicos WHERE id = ?",
        (topico_antigo_id,),
    ).fetchone()
    if antigo_nome is not None:
        _registrar_alias_topico(
            conexao, topico_destino_id, antigo_nome[0], "migracao"
        )
    aliases_antigos_topico = conexao.execute(
        "SELECT nome FROM aliases_topicos WHERE topico_id = ?",
        (topico_antigo_id,),
    ).fetchall()
    for (alias_nome,) in aliases_antigos_topico:
        _registrar_alias_topico(
            conexao, topico_destino_id, alias_nome, "migracao"
        )

    capitulos_destino = conexao.execute(
        """
        SELECT id, nome
        FROM capitulos_topico
        WHERE topico_id = ?
        ORDER BY ordem, id
        """,
        (topico_destino_id,),
    ).fetchall()
    capitulos_antigos = conexao.execute(
        "SELECT id, nome FROM capitulos_topico WHERE topico_id = ?",
        (topico_antigo_id,),
    ).fetchall()

    mapa_capitulos = {}
    for capitulo_id, nome in capitulos_antigos:
        destino = _capitulo_destino_por_nome(nome, capitulos_destino)
        mapa_capitulos[int(capitulo_id)] = int(destino[0]) if destino else None

    questoes = conexao.execute(
        "SELECT id, capitulo_id FROM questoes WHERE topico_id = ?",
        (topico_antigo_id,),
    ).fetchall()
    for questao_id, capitulo_id in questoes:
        novo_capitulo = mapa_capitulos.get(int(capitulo_id)) if capitulo_id is not None else None
        conexao.execute(
            "UPDATE questoes SET topico_id = ?, capitulo_id = ? WHERE id = ?",
            (topico_destino_id, novo_capitulo, int(questao_id)),
        )

    conexao.execute(
        "UPDATE revisoes SET topico_id = ? WHERE topico_id = ?",
        (topico_destino_id, topico_antigo_id),
    )
    conexao.execute(
        "UPDATE sessoes_foco SET topico_id = ?, topico_nome = ? WHERE topico_id = ?",
        (topico_destino_id, nome_destino, topico_antigo_id),
    )
    conexao.execute(
        "UPDATE recomendacoes_estudo SET topico_id = ?, topico_nome = ? WHERE topico_id = ?",
        (topico_destino_id, nome_destino, topico_antigo_id),
    )
    colunas_topicos = {
        linha[1] for linha in conexao.execute("PRAGMA table_info(topicos)").fetchall()
    }
    if "parent_id" in colunas_topicos:
        conexao.execute(
            "UPDATE topicos SET parent_id = ? WHERE parent_id = ?",
            (topico_destino_id, topico_antigo_id),
        )

    # Efetividade usa chave composta (sessão, tópico). Quando já existe uma
    # linha equivalente no destino, preservamos o snapshot legado sem forçar
    # uma colisão; o ON DELETE SET NULL mantém o registro histórico.
    conexao.execute(
        """
        UPDATE OR IGNORE efetividade_topicos_sessao
        SET topico_id = ?
        WHERE topico_id = ?
        """,
        (topico_destino_id, topico_antigo_id),
    )

    # Configuração por perfil: transfere customizações do legado apenas quando
    # o destino ainda está com o valor padrão.
    configs = conexao.execute(
        """
        SELECT concurso_id, importancia, incluido, pausado
        FROM topico_concurso_importancia
        WHERE topico_id = ?
        """,
        (topico_antigo_id,),
    ).fetchall()
    for concurso_id, importancia, incluido, pausado in configs:
        atual = conexao.execute(
            """
            SELECT importancia, incluido, pausado
            FROM topico_concurso_importancia
            WHERE topico_id = ? AND concurso_id = ?
            """,
            (topico_destino_id, int(concurso_id)),
        ).fetchone()
        if atual is None:
            conexao.execute(
                """
                INSERT INTO topico_concurso_importancia
                    (topico_id, concurso_id, importancia, incluido, pausado)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    topico_destino_id,
                    int(concurso_id),
                    int(importancia),
                    int(incluido),
                    int(pausado),
                ),
            )
        elif tuple(int(v) for v in atual) == (3, 1, 0) and (
            int(importancia), int(incluido), int(pausado)
        ) != (3, 1, 0):
            conexao.execute(
                """
                UPDATE topico_concurso_importancia
                SET importancia = ?, incluido = ?, pausado = ?
                WHERE topico_id = ? AND concurso_id = ?
                """,
                (
                    int(importancia),
                    int(incluido),
                    int(pausado),
                    topico_destino_id,
                    int(concurso_id),
                ),
            )

    controle_antigo = conexao.execute(
        "SELECT * FROM controle_topico WHERE topico_id = ?",
        (topico_antigo_id,),
    ).fetchone()
    controle_destino = conexao.execute(
        "SELECT * FROM controle_topico WHERE topico_id = ?",
        (topico_destino_id,),
    ).fetchone()
    if controle_antigo is not None and controle_destino is None:
        conexao.execute(
            """
            INSERT INTO controle_topico (
                topico_id, revisoes_iniciais, proxima_revisao,
                percentual_inicial, observacao_inicial, texto_erros_inicial,
                continuacao_inicial, importancia
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (topico_destino_id, *controle_antigo[1:]),
        )
    elif controle_antigo is not None and controle_destino is not None:
        revisoes = max(int(controle_destino[1] or 0), int(controle_antigo[1] or 0))
        importancia_destino = int(controle_destino[7] or 3)
        importancia_antiga = int(controle_antigo[7] or 3)
        if importancia_destino == 3 and importancia_antiga != 3:
            importancia_destino = importancia_antiga
        conexao.execute(
            """
            UPDATE controle_topico
            SET revisoes_iniciais = ?,
                proxima_revisao = COALESCE(proxima_revisao, ?),
                percentual_inicial = COALESCE(percentual_inicial, ?),
                observacao_inicial = COALESCE(observacao_inicial, ?),
                texto_erros_inicial = COALESCE(texto_erros_inicial, ?),
                continuacao_inicial = COALESCE(continuacao_inicial, ?),
                importancia = ?
            WHERE topico_id = ?
            """,
            (
                revisoes,
                controle_antigo[2],
                controle_antigo[3],
                controle_antigo[4],
                controle_antigo[5],
                controle_antigo[6],
                importancia_destino,
                topico_destino_id,
            ),
        )

    conexao.execute("DELETE FROM topicos WHERE id = ?", (topico_antigo_id,))


def _sincronizar_estrutura_direito_penal(conexao):
    """Migração idempotente da árvore de títulos/capítulos de Direito Penal."""
    nome_migracao = "direito_penal_nomenclatura_oficial_v2"
    if conexao.execute(
        "SELECT 1 FROM migracoes WHERE nome = ?",
        (nome_migracao,),
    ).fetchone():
        return

    disciplina_id = _resolver_disciplina_id_conexao(
        conexao, "Direito Penal"
    )
    if disciplina_id is None:
        return

    existentes = conexao.execute(
        "SELECT id, nome FROM topicos WHERE disciplina_id = ? ORDER BY id",
        (disciplina_id,),
    ).fetchall()
    por_chave = {
        _normalizar_chave_conteudo(nome): (int(topico_id), nome)
        for topico_id, nome in existentes
    }

    ids_oficiais = {}
    for titulo, capitulos in ESTRUTURA_DIREITO_PENAL:
        chave = _normalizar_chave_conteudo(titulo)
        atual = por_chave.get(chave)
        if atual is None:
            cursor = conexao.execute(
                "INSERT INTO topicos (disciplina_id, nome) VALUES (?, ?)",
                (disciplina_id, titulo),
            )
            topico_id = int(cursor.lastrowid)
            _registrar_alias_topico(
                conexao, topico_id, titulo, "estrutura_oficial"
            )
            conexao.execute(
                "INSERT OR IGNORE INTO controle_topico (topico_id) VALUES (?)",
                (topico_id,),
            )
            conexao.execute(
                """
                INSERT OR IGNORE INTO topico_concurso_importancia
                    (topico_id, concurso_id, importancia, incluido, pausado)
                SELECT ?, id, 3, 1, 0 FROM concursos
                """,
                (topico_id,),
            )
        else:
            topico_id = int(atual[0])
            if atual[1] != titulo:
                _registrar_alias_topico(
                    conexao, topico_id, atual[1], "migracao"
                )
                conexao.execute(
                    "UPDATE topicos SET nome = ? WHERE id = ?",
                    (titulo, topico_id),
                )
            _registrar_alias_topico(
                conexao, topico_id, titulo, "atual"
            )
        ids_oficiais[chave] = topico_id
        _sincronizar_capitulos_penal_oficiais(
            conexao,
            topico_id,
            titulo,
            tuple(capitulos),
        )

    # Consolida os seis tópicos antigos sem prefixo "Título".
    topicos_agora = conexao.execute(
        "SELECT id, nome FROM topicos WHERE disciplina_id = ? ORDER BY id",
        (disciplina_id,),
    ).fetchall()
    for topico_id, nome in topicos_agora:
        chave_alias = _normalizar_chave_conteudo(nome)
        destino_nome = ALIASES_TOPICOS_DIREITO_PENAL.get(chave_alias)
        if not destino_nome:
            continue
        destino_id = ids_oficiais.get(_normalizar_chave_conteudo(destino_nome))
        if destino_id and int(topico_id) != int(destino_id):
            _mesclar_topico_penal_legado(
                conexao,
                int(topico_id),
                int(destino_id),
                destino_nome,
            )

    conexao.execute(
        """
        INSERT INTO migracoes (nome, executada_em)
        VALUES (?, datetime('now', 'localtime'))
        """,
        (nome_migracao,),
    )

def _obter_capitulos_padrao_topico(topico_id, conexao):
    linha = conexao.execute(
        """
        SELECT t.disciplina_id, t.nome
        FROM topicos t
        WHERE t.id = ?
        """,
        (int(topico_id),),
    ).fetchone()
    if linha is None:
        return ()

    penal_id = _resolver_disciplina_id_conexao(
        conexao, "Direito Penal"
    )
    if penal_id is None or int(linha[0]) != int(penal_id):
        return ()

    chave_atual = _normalizar_chave_conteudo(linha[1])
    if chave_atual in CAPITULOS_DIREITO_PENAL:
        return CAPITULOS_DIREITO_PENAL[chave_atual]

    aliases = conexao.execute(
        "SELECT nome_normalizado FROM aliases_topicos WHERE topico_id = ?",
        (int(topico_id),),
    ).fetchall()
    correspondencias = [
        CAPITULOS_DIREITO_PENAL[chave]
        for (chave,) in aliases
        if chave in CAPITULOS_DIREITO_PENAL
    ]
    return correspondencias[0] if correspondencias else ()


def _capitulos_padrao_disponiveis(topico_id, conexao):
    capitulos = _obter_capitulos_padrao_topico(topico_id, conexao)
    if not capitulos:
        return ()

    excluidos = {
        str(linha[0])
        for linha in conexao.execute(
            """
            SELECT nome_normalizado
            FROM capitulos_padrao_excluidos
            WHERE topico_id = ?
            """,
            (int(topico_id),),
        ).fetchall()
    }
    return tuple(
        nome for nome in capitulos
        if _normalizar_chave_conteudo(nome) not in excluidos
    )


def _garantir_capitulos_padrao(topico_id, conexao):
    capitulos = _capitulos_padrao_disponiveis(topico_id, conexao)
    for ordem, nome in enumerate(capitulos, start=1):
        conexao.execute(
            """
            INSERT OR IGNORE INTO capitulos_topico (topico_id, nome, ordem)
            VALUES (?, ?, ?)
            """,
            (int(topico_id), nome, ordem)
        )
        linha = conexao.execute(
            "SELECT id FROM capitulos_topico WHERE topico_id = ? AND nome = ?",
            (int(topico_id), nome),
        ).fetchone()
        if linha is not None:
            _registrar_alias_capitulo(
                conexao, int(linha[0]), nome, "estrutura_padrao"
            )
    return bool(capitulos)


def topico_possui_capitulos(topico_id):
    with conectar() as conexao:
        existe = conexao.execute(
            "SELECT 1 FROM capitulos_topico WHERE topico_id = ? LIMIT 1",
            (int(topico_id),)
        ).fetchone()
        return bool(existe) or bool(
            _capitulos_padrao_disponiveis(topico_id, conexao)
        )


def listar_capitulos_topico(topico_id, concurso_id=None):
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]

    with conectar() as conexao:
        _garantir_capitulos_padrao(topico_id, conexao)
        conexao.execute(
            """
            INSERT OR IGNORE INTO capitulo_concurso_config (
                capitulo_id, concurso_id, dificuldade, pausado
            )
            SELECT id, ?, 3, 0
            FROM capitulos_topico
            WHERE topico_id = ?
            """,
            (int(concurso_id), int(topico_id))
        )
        return conexao.execute(
            """
            SELECT
                c.id,
                c.nome,
                c.ordem,
                COALESCE(cc.dificuldade, 3) AS dificuldade,
                COALESCE(cc.pausado, 0) AS pausado
            FROM capitulos_topico c
            LEFT JOIN capitulo_concurso_config cc
                ON cc.capitulo_id = c.id
                AND cc.concurso_id = ?
            WHERE c.topico_id = ?
            ORDER BY c.ordem, c.nome COLLATE NOCASE
            """,
            (int(concurso_id), int(topico_id))
        ).fetchall()


def listar_capitulos_perfil(disciplina_nome=None, concurso_id=None):
    """Lista capítulos disponíveis para classificar uma questão no perfil."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]

    with conectar() as conexao:
        disciplina_id = None
        if disciplina_nome:
            disciplina_id = _resolver_disciplina_id_conexao(
                conexao, disciplina_nome
            )
            if disciplina_id is None:
                return []
            topicos = conexao.execute(
                "SELECT id FROM topicos WHERE disciplina_id = ?",
                (int(disciplina_id),),
            ).fetchall()
            for (topico_id,) in topicos:
                _garantir_capitulos_padrao(topico_id, conexao)

        filtro_disciplina = "AND d.id = ?" if disciplina_id is not None else ""
        parametros = [int(concurso_id)]
        if disciplina_id is not None:
            parametros.append(int(disciplina_id))

        return conexao.execute(
            f"""
            SELECT c.id, c.nome, c.topico_id, t.nome, d.nome
            FROM capitulos_topico c
            JOIN topicos t ON t.id = c.topico_id
            JOIN disciplinas d ON d.id = t.disciplina_id
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
            WHERE 1 = 1 {filtro_disciplina}
            ORDER BY d.nome COLLATE NOCASE, t.nome COLLATE NOCASE,
                c.ordem, c.nome COLLATE NOCASE
            """,
            parametros
        ).fetchall()


def adicionar_capitulo(topico_id, nome_capitulo):
    nome_capitulo = str(nome_capitulo or "").strip()
    if not nome_capitulo:
        return False

    with conectar() as conexao:
        if _alias_conflita_capitulo(
            conexao, topico_id, nome_capitulo
        ):
            return False
        try:
            # Se o usuário recriar manualmente um capítulo-padrão que havia
            # excluído, a exclusão deixa de bloquear sua materialização.
            conexao.execute(
                """
                DELETE FROM capitulos_padrao_excluidos
                WHERE topico_id = ? AND nome_normalizado = ?
                """,
                (int(topico_id), _normalizar_chave_conteudo(nome_capitulo)),
            )
            proxima_ordem = conexao.execute(
                """
                SELECT COALESCE(MAX(ordem), 0) + 1
                FROM capitulos_topico
                WHERE topico_id = ?
                """,
                (int(topico_id),)
            ).fetchone()[0]
            cursor = conexao.execute(
                """
                INSERT INTO capitulos_topico (topico_id, nome, ordem)
                VALUES (?, ?, ?)
                """,
                (int(topico_id), nome_capitulo, int(proxima_ordem))
            )
            capitulo_id = int(cursor.lastrowid)
            _registrar_alias_capitulo(
                conexao, capitulo_id, nome_capitulo, "criacao"
            )
            conexao.execute(
                """
                INSERT OR IGNORE INTO capitulo_concurso_config (
                    capitulo_id, concurso_id, dificuldade, pausado
                )
                SELECT ?, id, 3, 0 FROM concursos
                """,
                (capitulo_id,)
            )
            return True
        except sqlite3.IntegrityError:
            return False


def renomear_capitulo(capitulo_id, novo_nome):
    novo_nome = str(novo_nome or "").strip()
    if not novo_nome:
        return False
    with conectar() as conexao:
        atual = conexao.execute(
            "SELECT nome, topico_id FROM capitulos_topico WHERE id = ?",
            (int(capitulo_id),),
        ).fetchone()
        if atual is None:
            return False
        nome_anterior = str(atual[0])
        topico_id = int(atual[1])
        if _alias_conflita_capitulo(
            conexao, topico_id, novo_nome, ignorar_id=capitulo_id
        ):
            return False
        try:
            cursor = conexao.execute(
                "UPDATE capitulos_topico SET nome = ? WHERE id = ?",
                (novo_nome, int(capitulo_id))
            )
            if cursor.rowcount <= 0:
                return False
            _registrar_alias_capitulo(
                conexao, capitulo_id, nome_anterior, "renomeacao"
            )
            _registrar_alias_capitulo(
                conexao, capitulo_id, novo_nome, "atual"
            )
            return True
        except sqlite3.IntegrityError:
            return False


def contar_questoes_topico(topico_id, incluir_lixeira=False):
    """Conta questões vinculadas ao tópico sem depender do estado ativo/arquivado.

    Por padrão, questões enviadas à lixeira não entram no resumo visual do
    tópico. Isso mantém o número exibido na disciplina alinhado à Central de
    Questões, onde a lixeira é tratada separadamente.
    """
    filtro_lixeira = "" if incluir_lixeira else " AND COALESCE(excluida, 0) = 0"
    with conectar() as conexao:
        return int(
            conexao.execute(
                f"SELECT COUNT(*) FROM questoes WHERE topico_id = ?{filtro_lixeira}",
                (int(topico_id),),
            ).fetchone()[0]
        )


def contar_questoes_capitulo(capitulo_id):
    with conectar() as conexao:
        return int(
            conexao.execute(
                "SELECT COUNT(*) FROM questoes WHERE capitulo_id = ?",
                (int(capitulo_id),),
            ).fetchone()[0]
        )


def excluir_capitulo(capitulo_id):
    """Exclui a divisão estrutural sem apagar as questões do título pai.

    Questões classificadas no capítulo permanecem no tópico/título e perdem
    apenas ``capitulo_id``. O procedimento também funciona em bancos legados
    nos quais a coluna ``questoes.capitulo_id`` foi adicionada por migração e
    pode não possuir a FK ``ON DELETE SET NULL`` declarada no banco novo.
    """
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT c.topico_id, c.nome
            FROM capitulos_topico c
            WHERE c.id = ?
            """,
            (int(capitulo_id),),
        ).fetchone()
        if linha is None:
            return False

        topico_id = int(linha[0])
        nome_capitulo = str(linha[1])

        # Se fizer parte de uma estrutura-padrão automática, memoriza a
        # exclusão para que listar o tópico não recrie o capítulo em seguida.
        capitulos_padrao = _obter_capitulos_padrao_topico(topico_id, conexao)
        chaves_padrao = {
            _normalizar_chave_conteudo(nome)
            for nome in capitulos_padrao
        }
        chave_capitulo = _normalizar_chave_conteudo(nome_capitulo)
        if chave_capitulo in chaves_padrao:
            conexao.execute(
                """
                INSERT OR REPLACE INTO capitulos_padrao_excluidos (
                    topico_id, nome_normalizado, excluido_em
                ) VALUES (?, ?, datetime('now', 'localtime'))
                """,
                (topico_id, chave_capitulo),
            )

        # Preserva o banco de questões: excluir o capítulo remove apenas sua
        # classificação interna, nunca as questões pertencentes ao título.
        conexao.execute(
            """
            UPDATE questoes
            SET capitulo_id = NULL,
                atualizado_em = datetime('now', 'localtime')
            WHERE capitulo_id = ?
            """,
            (int(capitulo_id),),
        )

        # Deletes explícitos mantêm compatibilidade com bancos antigos que
        # possam ter sido criados antes das FKs com ON DELETE CASCADE.
        conexao.execute(
            "DELETE FROM capitulo_concurso_config WHERE capitulo_id = ?",
            (int(capitulo_id),),
        )
        conexao.execute(
            "DELETE FROM aliases_capitulos WHERE capitulo_id = ?",
            (int(capitulo_id),),
        )
        cursor = conexao.execute(
            "DELETE FROM capitulos_topico WHERE id = ?",
            (int(capitulo_id),),
        )
        return cursor.rowcount > 0


def definir_capitulo_pausado(capitulo_id, pausado=True, concurso_id=None):
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    with conectar() as conexao:
        existe = conexao.execute(
            "SELECT 1 FROM capitulos_topico WHERE id = ?",
            (int(capitulo_id),)
        ).fetchone()
        if existe is None:
            return False
        conexao.execute(
            """
            INSERT INTO capitulo_concurso_config (
                capitulo_id, concurso_id, dificuldade, pausado
            ) VALUES (?, ?, 3, ?)
            ON CONFLICT(capitulo_id, concurso_id)
            DO UPDATE SET pausado = excluded.pausado
            """,
            (int(capitulo_id), int(concurso_id), 1 if pausado else 0)
        )
    return True


def atualizar_dificuldade_capitulo(capitulo_id, dificuldade, concurso_id=None):
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    dificuldade = max(1, min(5, int(dificuldade)))
    with conectar() as conexao:
        existe = conexao.execute(
            "SELECT 1 FROM capitulos_topico WHERE id = ?",
            (int(capitulo_id),)
        ).fetchone()
        if existe is None:
            return False
        conexao.execute(
            """
            INSERT INTO capitulo_concurso_config (
                capitulo_id, concurso_id, dificuldade, pausado
            ) VALUES (?, ?, ?, 0)
            ON CONFLICT(capitulo_id, concurso_id)
            DO UPDATE SET dificuldade = excluded.dificuldade
            """,
            (int(capitulo_id), int(concurso_id), dificuldade)
        )
    return True


def _data_iso_segura(valor):
    texto = str(valor or "").strip()[:10]
    if not texto:
        return None
    try:
        return date.fromisoformat(texto).isoformat()
    except (TypeError, ValueError):
        return None


def _metadados_prazo_revisao(prevista_para, realizada_em):
    prevista = _data_iso_segura(prevista_para)
    realizada = _data_iso_segura(realizada_em)
    if prevista is None or realizada is None:
        return {
            "prevista_para": None,
            "realizada_em": realizada,
            "dias_atraso": None,
            "prazo_historico_valido": 0,
        }
    atraso = (date.fromisoformat(realizada) - date.fromisoformat(prevista)).days
    return {
        "prevista_para": prevista,
        "realizada_em": realizada,
        "dias_atraso": int(atraso),
        "prazo_historico_valido": 1,
    }


def _resolver_concurso_linhagem_revisao(
    conexao,
    concurso_id=None,
    sessao_questoes_id=None,
):
    """Resolve somente contexto explicito; nunca infere concurso pelo topico."""

    resolvido = None
    if concurso_id not in (None, ""):
        resolvido = int(concurso_id)
    elif sessao_questoes_id not in (None, ""):
        linha = conexao.execute(
            "SELECT concurso_id FROM sessoes_questoes WHERE id = ?",
            (int(sessao_questoes_id),),
        ).fetchone()
        if linha is not None and linha[0] is not None:
            resolvido = int(linha[0])

    if resolvido is None:
        return None

    existe = conexao.execute(
        "SELECT 1 FROM concursos WHERE id = ?",
        (resolvido,),
    ).fetchone()
    if existe is None:
        raise ValueError(f"Concurso de linhagem inexistente: {resolvido}")
    return resolvido


def registrar_revisao(
    topico_id,
    data,
    questoes,
    acertos,
    observacao="",
    texto_erros="",
    continuacao="",
    proxima_revisao=None,
    origem="manual",
    confianca=None,
    sessao_questoes_id=None,
    concurso_id=None,
):
    with conectar() as conexao:
        concurso_id = _resolver_concurso_linhagem_revisao(
            conexao,
            concurso_id,
            sessao_questoes_id,
        )
        controle = conexao.execute(
            "SELECT proxima_revisao FROM controle_topico WHERE topico_id = ?",
            (topico_id,),
        ).fetchone()
        prevista_ativa = controle[0] if controle else None
        prazo = _metadados_prazo_revisao(prevista_ativa, data)

        cursor = conexao.execute(
            """
            INSERT INTO revisoes (
                topico_id, concurso_id, data, questoes, acertos, observacao, texto_erros,
                continuacao, origem, confianca, sessao_questoes_id,
                prevista_para, realizada_em, dias_atraso, prazo_historico_valido
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                topico_id, concurso_id, data, questoes, acertos,
                observacao, texto_erros,
                continuacao, str(origem or "manual"), confianca,
                sessao_questoes_id, prazo["prevista_para"],
                prazo["realizada_em"], prazo["dias_atraso"],
                prazo["prazo_historico_valido"],
            )
        )

        conexao.execute(
            "INSERT OR IGNORE INTO controle_topico (topico_id) VALUES (?)",
            (topico_id,),
        )
        if proxima_revisao is not None:
            conexao.execute(
                "UPDATE controle_topico SET proxima_revisao = ? WHERE topico_id = ?",
                (proxima_revisao, topico_id),
            )
        return int(cursor.lastrowid)


def atualizar_revisao(
    revisao_id,
    data,
    questoes,
    acertos,
    observacao="",
    texto_erros="",
    continuacao=""
):
    with conectar() as conexao:
        linha = conexao.execute(
            "SELECT prevista_para, prazo_historico_valido FROM revisoes WHERE id = ?",
            (revisao_id,),
        ).fetchone()
        if linha and int(linha[1] or 0) == 1:
            prazo = _metadados_prazo_revisao(linha[0], data)
        else:
            prazo = {
                "realizada_em": _data_iso_segura(data),
                "dias_atraso": None,
                "prazo_historico_valido": 0,
            }
        conexao.execute(
            """
            UPDATE revisoes
            SET data = ?, questoes = ?, acertos = ?, observacao = ?,
                texto_erros = ?, continuacao = ?, realizada_em = ?,
                dias_atraso = ?, prazo_historico_valido = ?
            WHERE id = ?
            """,
            (data, questoes, acertos, observacao, texto_erros, continuacao,
             prazo["realizada_em"], prazo["dias_atraso"],
             prazo["prazo_historico_valido"], revisao_id),
        )


def excluir_revisao(revisao_id):
    with conectar() as conexao:
        conexao.execute(
            "DELETE FROM revisoes WHERE id = ?",
            (revisao_id,)
        )


def atualizar_proxima_revisao(topico_id, proxima_revisao):
    with conectar() as conexao:
        conexao.execute(
            """
            INSERT OR IGNORE INTO controle_topico (topico_id)
            VALUES (?)
            """,
            (topico_id,)
        )

        conexao.execute(
            """
            UPDATE controle_topico
            SET proxima_revisao = ?
            WHERE topico_id = ?
            """,
            (proxima_revisao, topico_id)
        )


def listar_revisoes_topico(topico_id):
    with conectar() as conexao:
        return conexao.execute(
            """
            SELECT
                r.id,
                r.data,
                r.questoes,
                r.acertos,
                ROUND(
                    100.0 * r.acertos / r.questoes,
                    1
                ) AS percentual,
                r.observacao,
                r.texto_erros,
                r.continuacao,
                COALESCE(
                    r.origem,
                    'manual'
                ) AS origem,
                COALESCE(
                    r.confianca,
                    ''
                ) AS confianca,
                r.sessao_questoes_id,
                (
                    SELECT COUNT(*)
                    FROM tentativas_questoes tq
                    WHERE tq.revisao_id = r.id
                ) AS tentativas_vinculadas,
                r.prevista_para,
                r.realizada_em,
                r.dias_atraso,
                COALESCE(r.prazo_historico_valido, 0) AS prazo_historico_valido
            FROM revisoes r
            WHERE r.topico_id = ?
            ORDER BY r.data DESC, r.id DESC
            """,
            (topico_id,)
        ).fetchall()


def obter_estatisticas_prazos_revisoes(
    concurso_id=None,
    dias=30,
    data_referencia=None
):
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    dias = max(1, int(dias or 30))
    fim = date.fromisoformat(_data_iso_segura(data_referencia) or date.today().isoformat())
    inicio = fim - timedelta(days=dias - 1)
    fim_anterior = inicio - timedelta(days=1)
    inicio_anterior = fim_anterior - timedelta(days=dias - 1)

    def resumir(de, ate):
        with conectar() as conexao:
            linha = conexao.execute(
                """
                SELECT
                    COUNT(*),
                    SUM(CASE WHEN COALESCE(r.dias_atraso, 0) <= 0 THEN 1 ELSE 0 END),
                    SUM(CASE WHEN r.dias_atraso > 0 THEN 1 ELSE 0 END),
                    AVG(CASE WHEN r.dias_atraso > 0 THEN r.dias_atraso END),
                    AVG(ABS(COALESCE(r.dias_atraso, 0))),
                    MAX(COALESCE(r.dias_atraso, 0))
                FROM revisoes r
                JOIN topicos t ON t.id = r.topico_id
                JOIN disciplinas d ON d.id = t.disciplina_id
                JOIN disciplina_concurso_inclusao dc
                  ON dc.disciplina_id = d.id AND dc.concurso_id = ? AND dc.incluido = 1 AND COALESCE(dc.pausado, 0) = 0
                JOIN topico_concurso_importancia tc
                  ON tc.topico_id = t.id AND tc.concurso_id = ? AND tc.incluido = 1 AND COALESCE(tc.pausado, 0) = 0
                WHERE r.concurso_id = ? AND COALESCE(r.prazo_historico_valido, 0) = 1
                  AND r.realizada_em BETWEEN ? AND ?
                """,
                (concurso_id, concurso_id, concurso_id, de.isoformat(), ate.isoformat()),
            ).fetchone()
        total = int(linha[0] or 0)
        no_prazo = int(linha[1] or 0)
        atrasadas = int(linha[2] or 0)
        return {
            "total_com_prazo": total,
            "no_prazo": no_prazo,
            "atrasadas": atrasadas,
            "percentual_no_prazo": (100.0 * no_prazo / total) if total else None,
            "atraso_medio_dias": float(linha[3]) if linha[3] is not None else None,
            "desvio_medio_dias": float(linha[4]) if linha[4] is not None else None,
            "maior_atraso_dias": int(linha[5]) if linha[5] is not None else None,
        }

    atual = resumir(inicio, fim)
    atual.update({
        "inicio": inicio.isoformat(),
        "fim": fim.isoformat(),
        "anterior": resumir(inicio_anterior, fim_anterior),
        "historico_parcial": True,
    })
    return atual


def obter_contexto_topico(topico_id):
    """Retorna a identidade canônica do tópico e de sua disciplina."""
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT
                t.id,
                t.nome,
                d.id,
                d.nome
            FROM topicos t
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            WHERE t.id = ?
            """,
            (int(topico_id),)
        ).fetchone()

    if linha is None:
        return None

    return {
        "topico_id": int(linha[0]),
        "topico_nome": str(linha[1] or ""),
        "disciplina_id": int(linha[2]),
        "disciplina_nome": str(linha[3] or ""),
    }


def obter_resumo_topico(
    topico_id,
    concurso_id=None
):
    if concurso_id is None:
        concurso = (
            obter_concurso_ativo()
        )
        concurso_id = concurso[0]
        concurso_nome = concurso[1]
    else:
        with conectar() as conexao:
            linha_concurso = conexao.execute(
                """
                SELECT nome
                FROM concursos
                WHERE id = ?
                """,
                (concurso_id,)
            ).fetchone()

        concurso_nome = (
            linha_concurso[0]
            if linha_concurso is not None
            else "—"
        )

    with conectar() as conexao:
        controle = conexao.execute(
            """
            SELECT
                COALESCE(revisoes_iniciais, 0),
                proxima_revisao,
                percentual_inicial
            FROM controle_topico
            WHERE topico_id = ?
            """,
            (topico_id,)
        ).fetchone()

        if controle is None:
            revisoes_iniciais = 0
            proxima_revisao = None
            percentual_inicial = None
        else:
            revisoes_iniciais = controle[0]
            proxima_revisao = controle[1]
            percentual_inicial = controle[2]

        importancia_linha = conexao.execute(
            """
            SELECT importancia
            FROM topico_concurso_importancia
            WHERE
                topico_id = ?
                AND concurso_id = ?
            """,
            (
                topico_id,
                concurso_id
            )
        ).fetchone()

        importancia = (
            3
            if importancia_linha is None
            else importancia_linha[0]
        )

        novas = conexao.execute(
            """
            SELECT COUNT(*)
            FROM revisoes
            WHERE topico_id = ?
            """,
            (topico_id,)
        ).fetchone()[0]

        ultima = conexao.execute(
            """
            SELECT
                data,
                ROUND(
                    100.0 * acertos / questoes,
                    1
                )
            FROM revisoes
            WHERE topico_id = ?
            ORDER BY data DESC, id DESC
            LIMIT 1
            """,
            (topico_id,)
        ).fetchone()

        if ultima is None:
            ultima_revisao = None
            percentual_atual = percentual_inicial
        else:
            ultima_revisao = ultima[0]
            percentual_atual = ultima[1]

        return {
            "revisoes_iniciais": revisoes_iniciais,
            "revisoes_programa": novas,
            "revisoes_totais": (
                revisoes_iniciais
                + novas
            ),
            "ultima_revisao": ultima_revisao,
            "proxima_revisao": proxima_revisao,
            "percentual_atual": percentual_atual,
            "importancia": int(
                importancia or 3
            ),
            "concurso_id": concurso_id,
            "concurso_nome": concurso_nome
        }






def listar_prompts_ia():
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                id,
                nome,
                COALESCE(
                    categoria,
                    ''
                ),
                texto,
                criado_em,
                atualizado_em
            FROM prompts_ia
            ORDER BY
                nome COLLATE NOCASE,
                id
            """
        ).fetchall()

    return [
        {
            "id": int(
                linha[0]
            ),
            "nome": linha[1],
            "categoria": (
                linha[2]
                or ""
            ),
            "texto": linha[3],
            "criado_em": linha[4],
            "atualizado_em": linha[5],
        }
        for linha in linhas
    ]


def obter_prompt_ia(
    prompt_id
):
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT
                id,
                nome,
                COALESCE(
                    categoria,
                    ''
                ),
                texto,
                criado_em,
                atualizado_em
            FROM prompts_ia
            WHERE id = ?
            """,
            (
                int(
                    prompt_id
                ),
            )
        ).fetchone()

    if linha is None:
        return None

    return {
        "id": int(
            linha[0]
        ),
        "nome": linha[1],
        "categoria": (
            linha[2]
            or ""
        ),
        "texto": linha[3],
        "criado_em": linha[4],
        "atualizado_em": linha[5],
    }


def criar_prompt_ia(
    nome,
    texto,
    categoria=""
):
    nome = str(
        nome
        or ""
    ).strip()

    texto = str(
        texto
        or ""
    ).strip()

    categoria = str(
        categoria
        or ""
    ).strip()

    if not nome:
        raise ValueError(
            "Informe um nome para o prompt."
        )

    if not texto:
        raise ValueError(
            "O texto do prompt não pode ficar vazio."
        )

    with conectar() as conexao:
        cursor = conexao.execute(
            """
            INSERT INTO prompts_ia (
                nome,
                categoria,
                texto,
                criado_em,
                atualizado_em
            )
            VALUES (
                ?,
                ?,
                ?,
                datetime('now', 'localtime'),
                datetime('now', 'localtime')
            )
            """,
            (
                nome,
                categoria,
                texto,
            )
        )

        prompt_id = cursor.lastrowid
        conexao.commit()

    return int(
        prompt_id
    )


def atualizar_prompt_ia(
    prompt_id,
    nome,
    texto,
    categoria=""
):
    nome = str(
        nome
        or ""
    ).strip()

    texto = str(
        texto
        or ""
    ).strip()

    categoria = str(
        categoria
        or ""
    ).strip()

    if not nome:
        raise ValueError(
            "Informe um nome para o prompt."
        )

    if not texto:
        raise ValueError(
            "O texto do prompt não pode ficar vazio."
        )

    with conectar() as conexao:
        cursor = conexao.execute(
            """
            UPDATE prompts_ia
            SET
                nome = ?,
                categoria = ?,
                texto = ?,
                atualizado_em = datetime(
                    'now',
                    'localtime'
                )
            WHERE id = ?
            """,
            (
                nome,
                categoria,
                texto,
                int(
                    prompt_id
                ),
            )
        )

        atualizado = (
            cursor.rowcount > 0
        )
        conexao.commit()

    return atualizado


def excluir_prompt_ia(
    prompt_id
):
    with conectar() as conexao:
        cursor = conexao.execute(
            """
            DELETE FROM prompts_ia
            WHERE id = ?
            """,
            (
                int(
                    prompt_id
                ),
            )
        )

        excluido = (
            cursor.rowcount > 0
        )
        conexao.commit()

    return excluido


def duplicar_prompt_ia(
    prompt_id
):
    original = obter_prompt_ia(
        prompt_id
    )

    if original is None:
        raise ValueError(
            "Prompt não encontrado."
        )

    return criar_prompt_ia(
        (
            original[
                "nome"
            ]
            + " — cópia"
        ),
        original[
            "texto"
        ],
        original[
            "categoria"
        ]
    )


TIPOS_QUESTAO_VALIDOS = {
    "MULTIPLA_ESCOLHA",
    "CERTO_ERRADO",
}


def normalizar_tipo_questao(tipo_questao):
    valor = str(tipo_questao or "MULTIPLA_ESCOLHA").strip().upper()
    valor = valor.replace("-", "_").replace("/", "_").replace(" ", "_")
    aliases = {
        "MULTIPLA": "MULTIPLA_ESCOLHA",
        "MULTIPLA_ESCOLHA": "MULTIPLA_ESCOLHA",
        "CERTO_ERRADO": "CERTO_ERRADO",
        "CERTO_OU_ERRADO": "CERTO_ERRADO",
        "CESPE": "CERTO_ERRADO",
        "CEBRASPE": "CERTO_ERRADO",
    }
    valor = aliases.get(valor, valor)
    if valor not in TIPOS_QUESTAO_VALIDOS:
        raise ValueError("Tipo de questão inválido.")
    return valor


def _normalizar_alternativas_questao(
    alternativas,
    tipo_questao="MULTIPLA_ESCOLHA"
):
    tipo_questao = normalizar_tipo_questao(tipo_questao)
    resultado = []

    for ordem, alternativa in enumerate(
        alternativas,
        start=1
    ):
        letra = str(
            alternativa.get(
                "letra",
                ""
            )
        ).strip().upper()

        texto = str(
            alternativa.get(
                "texto",
                ""
            )
        ).strip()

        correta = bool(
            alternativa.get(
                "correta",
                False
            )
        )

        if not letra or not texto:
            continue

        resultado.append({
            "letra": letra,
            "texto": texto,
            "correta": 1 if correta else 0,
            "ordem": ordem,
        })

    corretas = sum(
        item["correta"]
        for item in resultado
    )

    if len(resultado) < 2:
        raise ValueError(
            "A questão precisa ter pelo menos duas alternativas."
        )

    if corretas != 1:
        raise ValueError(
            "A questão precisa ter exatamente uma alternativa correta."
        )

    if tipo_questao == "CERTO_ERRADO":
        letras = [item["letra"] for item in resultado]
        if letras != ["C", "E"]:
            raise ValueError(
                "Questões Certo/Errado devem usar exatamente as opções C e E."
            )
        resultado[0]["texto"] = "Certo"
        resultado[1]["texto"] = "Errado"

    return resultado


def _resolver_classificacao_questao(topico_id, capitulo_id, conexao):
    """Aceita título, capítulo ou ambos e retorna a classificação coerente."""
    topico_id = int(topico_id) if topico_id is not None else None
    capitulo_id = int(capitulo_id) if capitulo_id is not None else None

    if capitulo_id is not None:
        capitulo = conexao.execute(
            """
            SELECT topico_id
            FROM capitulos_topico
            WHERE id = ?
            """,
            (capitulo_id,)
        ).fetchone()
        if capitulo is None:
            raise ValueError("O capítulo selecionado não existe.")
        topico_capitulo_id = int(capitulo[0])
        if topico_id is not None and topico_id != topico_capitulo_id:
            raise ValueError(
                "O capítulo selecionado não pertence ao título informado."
            )
        topico_id = topico_capitulo_id

    if topico_id is None:
        raise ValueError("Informe um título ou um capítulo para a questão.")

    existe_topico = conexao.execute(
        "SELECT 1 FROM topicos WHERE id = ?",
        (topico_id,)
    ).fetchone()
    if existe_topico is None:
        raise ValueError("O título selecionado não existe.")

    return topico_id, capitulo_id


def _normalizar_texto_duplicidade_questao(valor):
    texto = str(valor or "").strip().lower()
    texto = unicodedata.normalize("NFD", texto)
    texto = "".join(
        caractere
        for caractere in texto
        if unicodedata.category(caractere) != "Mn"
    )
    texto = re.sub(r"\s+", " ", texto)
    return texto.strip()


def _assinatura_alternativas_duplicidade(alternativas, gabarito=None):
    if not alternativas:
        return None

    gabarito = str(gabarito or "").strip().upper() or None
    assinatura = []

    for alternativa in alternativas:
        letra = str(alternativa.get("letra", "")).strip().upper()
        texto = _normalizar_texto_duplicidade_questao(
            alternativa.get("texto", "")
        )

        if not letra or not texto:
            continue

        if gabarito is not None:
            correta = letra == gabarito
        elif "correta" in alternativa:
            correta = bool(alternativa.get("correta"))
        else:
            correta = None

        assinatura.append((
            letra,
            texto,
            correta,
        ))

    if len(assinatura) < 2:
        return None

    return tuple(sorted(assinatura))


def questao_existe(
    topico_id,
    enunciado,
    ignorar_id=None,
    alternativas=None,
    gabarito=None
):
    enunciado = str(
        enunciado
    ).strip()

    if not enunciado or topico_id is None:
        return False

    assinatura_nova = _assinatura_alternativas_duplicidade(
        alternativas,
        gabarito
    )

    with conectar() as conexao:
        parametros = [
            int(
                topico_id
            ),
            enunciado,
        ]

        sql = """
            SELECT id
            FROM questoes
            WHERE topico_id = ?
              AND LOWER(TRIM(enunciado))
                  = LOWER(TRIM(?))
              AND COALESCE(excluida, 0) = 0
        """

        if ignorar_id is not None:
            sql += """
              AND id <> ?
            """
            parametros.append(
                int(
                    ignorar_id
                )
            )

        candidatos = conexao.execute(
            sql,
            parametros
        ).fetchall()

        if not candidatos:
            return False

        # Chamadas antigas que não fornecem alternativas mantêm a regra
        # conservadora de enunciado idêntico. Importadores e editores que
        # conhecem as alternativas usam a assinatura completa para evitar
        # falso positivo entre questões que compartilham o mesmo enunciado.
        if assinatura_nova is None:
            return True

        for candidato in candidatos:
            alternativas_existentes = conexao.execute(
                """
                SELECT letra, texto, correta
                FROM alternativas_questoes
                WHERE questao_id = ?
                ORDER BY letra
                """,
                (int(candidato[0]),)
            ).fetchall()

            assinatura_existente = tuple(
                sorted(
                    (
                        str(item[0] or "").strip().upper(),
                        _normalizar_texto_duplicidade_questao(item[1]),
                        bool(item[2]),
                    )
                    for item in alternativas_existentes
                    if str(item[0] or "").strip()
                    and _normalizar_texto_duplicidade_questao(item[1])
                )
            )

            if assinatura_existente == assinatura_nova:
                return True

    return False

def listar_grupos_questoes_duplicadas(concurso_id=None, _cache_bypass=False):
    """Retorna grupos de questões realmente duplicadas no perfil ativo.

    A assinatura considera enunciado normalizado, alternativas e gabarito.
    Questões na lixeira são ignoradas; ativas e arquivadas são analisadas.
    """
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)

    if not _cache_bypass:
        return obter_ou_calcular_cache_persistente(
            conectar,
            f"duplicadas:v1:{concurso_id}",
            lambda: listar_grupos_questoes_duplicadas(
                concurso_id, _cache_bypass=True
            ),
            concurso_id=concurso_id,
            dominios=("catalogo",),
        )

    with conectar() as conexao:
        questoes = conexao.execute(
            """
            SELECT
                q.id,
                q.enunciado,
                q.topico_id,
                t.nome,
                d.nome,
                q.ativa
            FROM questoes q
            JOIN topicos t
                ON t.id = q.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
            WHERE COALESCE(q.excluida, 0) = 0
            ORDER BY q.id
            """,
            (int(concurso_id), int(concurso_id)),
        ).fetchall()

        if not questoes:
            return []

        ids = [int(item[0]) for item in questoes]
        marcadores = ",".join("?" for _ in ids)
        alternativas = conexao.execute(
            f"""
            SELECT questao_id, letra, texto, correta
            FROM alternativas_questoes
            WHERE questao_id IN ({marcadores})
            ORDER BY questao_id, ordem, letra
            """,
            ids,
        ).fetchall()

    alternativas_por_questao = {}
    for questao_id, letra, texto_alternativa, correta in alternativas:
        alternativas_por_questao.setdefault(int(questao_id), []).append({
            "letra": letra,
            "texto": texto_alternativa,
            "correta": bool(correta),
        })

    grupos = {}
    metadados = {}
    for questao_id, enunciado, topico_id, topico, disciplina, ativa in questoes:
        questao_id = int(questao_id)
        assinatura_alternativas = _assinatura_alternativas_duplicidade(
            alternativas_por_questao.get(questao_id, [])
        )
        if assinatura_alternativas is None:
            continue

        assinatura = (
            _normalizar_texto_duplicidade_questao(enunciado),
            assinatura_alternativas,
        )
        if not assinatura[0]:
            continue

        grupos.setdefault(assinatura, []).append(questao_id)
        metadados[questao_id] = {
            "id": questao_id,
            "enunciado": str(enunciado or ""),
            "topico_id": int(topico_id),
            "topico": str(topico or ""),
            "disciplina": str(disciplina or ""),
            "ativa": bool(ativa),
        }

    resultado = []
    for ids_grupo in grupos.values():
        if len(ids_grupo) < 2:
            continue
        itens = [metadados[questao_id] for questao_id in ids_grupo]
        resultado.append({
            "ids": list(ids_grupo),
            "quantidade": len(ids_grupo),
            "enunciado": itens[0]["enunciado"],
            "itens": itens,
        })

    return sorted(
        resultado,
        key=lambda grupo: (-int(grupo["quantidade"]), min(grupo["ids"])),
    )


def atualizar_questoes_lote(questao_ids, campos):
    """Atualiza campos administrativos de várias questões de uma vez.

    ``campos`` aceita: topico_id/capitulo_id (classificação), dificuldade,
    banca, ano e fonte. Campos ausentes permanecem inalterados.
    """
    ids = []
    for valor in questao_ids or []:
        try:
            identificador = int(valor)
        except (TypeError, ValueError):
            continue
        if identificador not in ids:
            ids.append(identificador)

    if not ids:
        return 0

    campos = dict(campos or {})
    permitidos = {
        "topico_id",
        "capitulo_id",
        "dificuldade",
        "banca",
        "ano",
        "fonte",
    }
    campos = {chave: valor for chave, valor in campos.items() if chave in permitidos}
    if not campos:
        return 0

    with conectar() as conexao:
        atribuicoes = []
        parametros = []

        if "topico_id" in campos or "capitulo_id" in campos:
            topico_id, capitulo_id = _resolver_classificacao_questao(
                campos.get("topico_id"),
                campos.get("capitulo_id"),
                conexao,
            )
            atribuicoes.extend(["topico_id = ?", "capitulo_id = ?"])
            parametros.extend([topico_id, capitulo_id])

        if "dificuldade" in campos:
            dificuldade = str(campos.get("dificuldade") or "Não informada").strip()
            if dificuldade not in {"Não informada", "Fácil", "Média", "Difícil"}:
                dificuldade = "Não informada"
            atribuicoes.append("dificuldade = ?")
            parametros.append(dificuldade)

        if "banca" in campos:
            atribuicoes.append("banca = ?")
            parametros.append(str(campos.get("banca") or "").strip())

        if "fonte" in campos:
            atribuicoes.append("fonte = ?")
            parametros.append(str(campos.get("fonte") or "").strip())

        if "ano" in campos:
            ano = campos.get("ano")
            if ano in (None, "", 0, "0"):
                ano = None
            else:
                ano = int(ano)
            atribuicoes.append("ano = ?")
            parametros.append(ano)

        if not atribuicoes:
            return 0

        atribuicoes.append("atualizado_em = datetime('now', 'localtime')")
        marcadores = ",".join("?" for _ in ids)
        cursor = conexao.execute(
            f"""
            UPDATE questoes
            SET {', '.join(atribuicoes)}
            WHERE id IN ({marcadores})
              AND COALESCE(excluida, 0) = 0
            """,
            parametros + ids,
        )
        return int(cursor.rowcount or 0)


def criar_questao(
    topico_id,
    enunciado,
    alternativas,
    explicacao="",
    banca="",
    ano=None,
    fonte="",
    dificuldade="Não informada",
    ativa=True,
    capitulo_id=None,
    tipo_questao="MULTIPLA_ESCOLHA"
):
    enunciado = str(
        enunciado
    ).strip()

    if not enunciado:
        raise ValueError(
            "O enunciado da questão não pode ficar vazio."
        )

    tipo_questao = normalizar_tipo_questao(tipo_questao)
    alternativas = (
        _normalizar_alternativas_questao(
            alternativas,
            tipo_questao=tipo_questao
        )
    )

    if ano in (
        "",
        None,
        0
    ):
        ano = None
    else:
        ano = int(
            ano
        )

    with conectar() as conexao:
        topico_id, capitulo_id = _resolver_classificacao_questao(
            topico_id,
            capitulo_id,
            conexao
        )

        cursor = conexao.execute(
            """
            INSERT INTO questoes (
                topico_id,
                capitulo_id,
                enunciado,
                explicacao,
                banca,
                ano,
                fonte,
                dificuldade,
                tipo_questao,
                ativa
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                topico_id,
                capitulo_id,
                enunciado,
                str(
                    explicacao
                    or ""
                ).strip(),
                str(
                    banca
                    or ""
                ).strip(),
                ano,
                str(
                    fonte
                    or ""
                ).strip(),
                str(
                    dificuldade
                    or "Não informada"
                ).strip(),
                tipo_questao,
                1 if ativa else 0,
            )
        )

        questao_id = (
            cursor.lastrowid
        )

        for alternativa in alternativas:
            conexao.execute(
                """
                INSERT INTO alternativas_questoes (
                    questao_id,
                    letra,
                    texto,
                    correta,
                    ordem
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    questao_id,
                    alternativa[
                        "letra"
                    ],
                    alternativa[
                        "texto"
                    ],
                    alternativa[
                        "correta"
                    ],
                    alternativa[
                        "ordem"
                    ],
                )
            )

        microtemas_engine.registrar_questao_nova(
            conexao,
            int(questao_id),
            motivo="criacao",
        )

        return questao_id


def criar_questoes_lote(
    registros
):
    ids = []

    with conectar() as conexao:
        for registro in registros:
            enunciado = str(
                registro.get(
                    "enunciado",
                    ""
                )
            ).strip()

            if not enunciado:
                raise ValueError(
                    "Há uma questão sem enunciado no lote."
                )

            tipo_questao = normalizar_tipo_questao(
                registro.get("tipo_questao", "MULTIPLA_ESCOLHA")
            )
            alternativas = (
                _normalizar_alternativas_questao(
                    registro.get(
                        "alternativas",
                        []
                    ),
                    tipo_questao=tipo_questao
                )
            )

            ano = registro.get(
                "ano"
            )

            if ano in (
                "",
                None,
                0
            ):
                ano = None
            else:
                ano = int(
                    ano
                )

            topico_id, capitulo_id = _resolver_classificacao_questao(
                registro.get("topico_id"),
                registro.get("capitulo_id"),
                conexao
            )

            cursor = conexao.execute(
                """
                INSERT INTO questoes (
                    topico_id,
                    capitulo_id,
                    enunciado,
                    explicacao,
                    banca,
                    ano,
                    fonte,
                    dificuldade,
                    tipo_questao,
                    ativa
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    topico_id,
                    capitulo_id,
                    enunciado,
                    str(
                        registro.get(
                            "explicacao",
                            ""
                        )
                        or ""
                    ).strip(),
                    str(
                        registro.get(
                            "banca",
                            ""
                        )
                        or ""
                    ).strip(),
                    ano,
                    str(
                        registro.get(
                            "fonte",
                            ""
                        )
                        or ""
                    ).strip(),
                    str(
                        registro.get(
                            "dificuldade",
                            "Não informada"
                        )
                        or "Não informada"
                    ).strip(),
                    tipo_questao,
                )
            )

            questao_id = (
                cursor.lastrowid
            )

            for alternativa in alternativas:
                conexao.execute(
                    """
                    INSERT INTO alternativas_questoes (
                        questao_id,
                        letra,
                        texto,
                        correta,
                        ordem
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        questao_id,
                        alternativa[
                            "letra"
                        ],
                        alternativa[
                            "texto"
                        ],
                        alternativa[
                            "correta"
                        ],
                        alternativa[
                            "ordem"
                        ],
                    )
                )

            microtemas_engine.registrar_questao_nova(
                conexao,
                int(questao_id),
                motivo="criacao_lote",
            )

            ids.append(
                questao_id
            )

    return ids


def obter_questao(
    questao_id
):
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT
                q.id,
                q.topico_id,
                q.capitulo_id,
                d.id,
                d.nome,
                t.nome,
                c.nome,
                q.enunciado,
                q.explicacao,
                q.banca,
                q.ano,
                q.fonte,
                q.dificuldade,
                COALESCE(q.tipo_questao, 'MULTIPLA_ESCOLHA'),
                q.ativa,
                COALESCE(q.excluida, 0),
                q.criado_em,
                q.atualizado_em,
                COALESCE(q.analise_pendente, 0),
                q.analise_solicitada_em
            FROM questoes q
            JOIN topicos t
                ON t.id = q.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            LEFT JOIN capitulos_topico c
                ON c.id = q.capitulo_id
            WHERE q.id = ?
            """,
            (
                int(
                    questao_id
                ),
            )
        ).fetchone()

        if linha is None:
            return None

        alternativas = conexao.execute(
            """
            SELECT
                letra,
                texto,
                correta,
                ordem
            FROM alternativas_questoes
            WHERE questao_id = ?
            ORDER BY ordem, letra
            """,
            (
                int(
                    questao_id
                ),
            )
        ).fetchall()

    return {
        "id": linha[0],
        "topico_id": linha[1],
        "capitulo_id": linha[2],
        "disciplina_id": linha[3],
        "disciplina": linha[4],
        "topico": linha[5],
        "capitulo": linha[6] or "",
        "enunciado": linha[7],
        "explicacao": linha[8] or "",
        "banca": linha[9] or "",
        "ano": linha[10],
        "fonte": linha[11] or "",
        "dificuldade": (
            linha[12]
            or "Não informada"
        ),
        "tipo_questao": linha[13] or "MULTIPLA_ESCOLHA",
        "ativa": bool(
            linha[14]
        ),
        "excluida": bool(
            linha[15]
        ),
        "criado_em": linha[16],
        "atualizado_em": linha[17],
        "analise_pendente": bool(
            linha[18]
        ),
        "analise_solicitada_em": linha[19],
        "alternativas": [
            {
                "letra": alternativa[0],
                "texto": alternativa[1],
                "correta": bool(
                    alternativa[2]
                ),
                "ordem": alternativa[3],
            }
            for alternativa
            in alternativas
        ],
    }



def atualizar_textos_alternativas_questao(questao_id, textos_por_letra):
    """Edita somente os textos existentes, sem alterar letras ou gabarito.

    Atualiza em uma única transação; preserva IDs, ordem, histórico das
    tentativas e registra a nova versão para a taxonomia de microtemas.
    """
    if not isinstance(textos_por_letra, dict):
        raise ValueError("As alternativas devem ser enviadas por letra.")

    textos = {}
    for letra, texto in textos_por_letra.items():
        chave = str(letra).strip().upper()
        if chave not in "ABCDE" or chave in textos:
            raise ValueError("Identificação de alternativa inválida ou repetida.")
        valor = str(texto or "").strip()
        if not valor:
            raise ValueError(f"A alternativa {chave} não pode ficar vazia.")
        textos[chave] = valor

    with conectar() as conexao:
        questao = conexao.execute(
            """SELECT COALESCE(tipo_questao, 'MULTIPLA_ESCOLHA')
               FROM questoes WHERE id = ? AND COALESCE(excluida, 0) = 0""",
            (int(questao_id),),
        ).fetchone()
        if questao is None:
            return False
        if normalizar_tipo_questao(questao[0]) != "MULTIPLA_ESCOLHA":
            raise ValueError("A edição rápida atende questões de múltipla escolha.")

        originais = conexao.execute(
            """SELECT letra, texto FROM alternativas_questoes
               WHERE questao_id = ? ORDER BY ordem, letra""",
            (int(questao_id),),
        ).fetchall()
        atuais = {str(letra).upper(): texto for letra, texto in originais}
        if not atuais or set(textos) != set(atuais):
            raise ValueError(
                "Edite somente as alternativas existentes, sem incluir ou remover letras."
            )
        if textos == atuais:
            return True

        estado_microtemas = microtemas_engine.capturar_estado_pre_edicao(
            conexao, int(questao_id)
        )
        for letra, novo_texto in textos.items():
            if novo_texto == atuais[letra]:
                continue
            cursor = conexao.execute(
                """UPDATE alternativas_questoes SET texto = ?
                   WHERE questao_id = ? AND letra = ? AND texto = ?""",
                (novo_texto, int(questao_id), letra, atuais[letra]),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(
                    "A alternativa foi alterada por outra operação. Reabra a questão."
                )
        conexao.execute(
            """UPDATE questoes SET atualizado_em = datetime('now', 'localtime')
               WHERE id = ?""", (int(questao_id),)
        )
        microtemas_engine.finalizar_edicao_questao(
            conexao, int(questao_id), estado_microtemas, motivo="edicao_alternativas_inline"
        )
        return True

def atualizar_explicacao_questao(questao_id, explicacao=""):
    """Atualiza apenas a explicação de uma questão sem reconstruir o item."""
    with conectar() as conexao:
        cursor = conexao.execute(
            """
            UPDATE questoes
            SET
                explicacao = ?,
                atualizado_em = datetime('now', 'localtime')
            WHERE
                id = ?
                AND COALESCE(excluida, 0) = 0
            """,
            (
                str(explicacao or "").strip(),
                int(questao_id),
            )
        )

        return cursor.rowcount > 0


def definir_questao_analise_pendente(
    questao_id,
    marcada=True
):
    marcada = bool(
        marcada
    )

    with conectar() as conexao:
        cursor = conexao.execute(
            """
            UPDATE questoes
            SET
                analise_pendente = ?,
                analise_solicitada_em = CASE
                    WHEN ? = 1
                    THEN datetime('now', 'localtime')
                    ELSE NULL
                END,
                atualizado_em = datetime('now', 'localtime')
            WHERE
                id = ?
                AND COALESCE(excluida, 0) = 0
            """,
            (
                1 if marcada else 0,
                1 if marcada else 0,
                int(
                    questao_id
                ),
            )
        )

        return cursor.rowcount > 0


def atualizar_questao(
    questao_id,
    topico_id,
    enunciado,
    alternativas,
    explicacao="",
    banca="",
    ano=None,
    fonte="",
    dificuldade="Não informada",
    ativa=True,
    capitulo_id=None,
    tipo_questao="MULTIPLA_ESCOLHA"
):
    enunciado = str(
        enunciado
    ).strip()

    if not enunciado:
        raise ValueError(
            "O enunciado da questão não pode ficar vazio."
        )

    tipo_questao = normalizar_tipo_questao(tipo_questao)
    alternativas = (
        _normalizar_alternativas_questao(
            alternativas,
            tipo_questao=tipo_questao
        )
    )

    if ano in (
        "",
        None,
        0
    ):
        ano = None
    else:
        ano = int(
            ano
        )

    with conectar() as conexao:
        estado_microtemas_anterior = microtemas_engine.capturar_estado_pre_edicao(
            conexao,
            int(questao_id),
        )
        topico_id, capitulo_id = _resolver_classificacao_questao(
            topico_id,
            capitulo_id,
            conexao
        )
        cursor = conexao.execute(
            """
            UPDATE questoes
            SET
                topico_id = ?,
                capitulo_id = ?,
                enunciado = ?,
                explicacao = ?,
                banca = ?,
                ano = ?,
                fonte = ?,
                dificuldade = ?,
                tipo_questao = ?,
                ativa = ?,
                atualizado_em = datetime(
                    'now',
                    'localtime'
                )
            WHERE id = ?
            """,
            (
                topico_id,
                capitulo_id,
                enunciado,
                str(
                    explicacao
                    or ""
                ).strip(),
                str(
                    banca
                    or ""
                ).strip(),
                ano,
                str(
                    fonte
                    or ""
                ).strip(),
                str(
                    dificuldade
                    or "Não informada"
                ).strip(),
                tipo_questao,
                1 if ativa else 0,
                int(
                    questao_id
                ),
            )
        )

        if cursor.rowcount <= 0:
            return False

        conexao.execute(
            """
            DELETE FROM alternativas_questoes
            WHERE questao_id = ?
            """,
            (
                int(
                    questao_id
                ),
            )
        )

        for alternativa in alternativas:
            conexao.execute(
                """
                INSERT INTO alternativas_questoes (
                    questao_id,
                    letra,
                    texto,
                    correta,
                    ordem
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    int(
                        questao_id
                    ),
                    alternativa[
                        "letra"
                    ],
                    alternativa[
                        "texto"
                    ],
                    alternativa[
                        "correta"
                    ],
                    alternativa[
                        "ordem"
                    ],
                )
            )

        microtemas_engine.finalizar_edicao_questao(
            conexao,
            int(questao_id),
            estado_microtemas_anterior,
            motivo="edicao",
        )

        return True


def obter_integridade_questao(
    questao_id
):
    questao_id = int(
        questao_id
    )

    with conectar() as conexao:
        questao = conexao.execute(
            """
            SELECT
                id,
                ativa,
                COALESCE(excluida, 0)
            FROM questoes
            WHERE id = ?
            """,
            (
                questao_id,
            )
        ).fetchone()

        if questao is None:
            return None

        tentativas = conexao.execute(
            """
            SELECT COUNT(*)
            FROM tentativas_questoes
            WHERE
                COALESCE(
                    questao_id_snapshot,
                    questao_id
                ) = ?
            """,
            (
                questao_id,
            )
        ).fetchone()[0]

    return {
        "questao_id": questao_id,
        "ativa": bool(
            questao[1]
        ),
        "excluida": bool(
            questao[2]
        ),
        "tentativas": int(
            tentativas
            or 0
        ),
        "possui_historico": (
            int(
                tentativas
                or 0
            ) > 0
        ),
    }


def arquivar_questao(
    questao_id
):
    with conectar() as conexao:
        cursor = conexao.execute(
            """
            UPDATE questoes
            SET
                ativa = 0,
                excluida = 0,
                atualizado_em = datetime(
                    'now',
                    'localtime'
                )
            WHERE id = ?
            """,
            (
                int(
                    questao_id
                ),
            )
        )

        return (
            cursor.rowcount > 0
        )


def reativar_questao(
    questao_id
):
    with conectar() as conexao:
        cursor = conexao.execute(
            """
            UPDATE questoes
            SET
                ativa = 1,
                excluida = 0,
                excluida_em = NULL,
                atualizado_em = datetime(
                    'now',
                    'localtime'
                )
            WHERE id = ?
            """,
            (
                int(
                    questao_id
                ),
            )
        )

        return (
            cursor.rowcount > 0
        )


def remover_questao_com_integridade(
    questao_id
):
    """
    Questão com tentativa nunca é apagada fisicamente.
    Sem tentativas, a exclusão definitiva continua permitida.
    """

    integridade = obter_integridade_questao(
        questao_id
    )

    if integridade is None:
        return {
            "sucesso": False,
            "acao": "nao_encontrada",
            "tentativas": 0,
        }

    if integridade[
        "possui_historico"
    ]:
        sucesso = arquivar_questao(
            questao_id
        )

        return {
            "sucesso": sucesso,
            "acao": "arquivada",
            "tentativas": integridade[
                "tentativas"
            ],
        }

    with conectar() as conexao:
        cursor = conexao.execute(
            """
            DELETE FROM questoes
            WHERE id = ?
            """,
            (
                int(
                    questao_id
                ),
            )
        )

        sucesso = (
            cursor.rowcount > 0
        )

    return {
        "sucesso": sucesso,
        "acao": "excluida",
        "tentativas": 0,
    }


def mover_questao_para_lixeira(
    questao_id
):
    with conectar() as conexao:
        cursor = conexao.execute(
            """
            UPDATE questoes
            SET
                ativa = 0,
                excluida = 1,
                excluida_em = datetime(
                    'now',
                    'localtime'
                ),
                atualizado_em = datetime(
                    'now',
                    'localtime'
                )
            WHERE id = ?
            """,
            (
                int(
                    questao_id
                ),
            )
        )
        return (
            cursor.rowcount > 0
        )


def restaurar_questao_da_lixeira(
    questao_id,
    reativar=True
):
    with conectar() as conexao:
        cursor = conexao.execute(
            """
            UPDATE questoes
            SET
                excluida = 0,
                excluida_em = NULL,
                ativa = ?,
                atualizado_em = datetime(
                    'now',
                    'localtime'
                )
            WHERE id = ?
            """,
            (
                1 if reativar else 0,
                int(
                    questao_id
                ),
            )
        )
        return (
            cursor.rowcount > 0
        )


def excluir_questao_permanentemente(
    questao_id
):
    # Questões com evidência acadêmica nunca são destruídas fisicamente.
    # A lixeira funciona como soft delete e preserva versões, microtemas e
    # tentativas históricas.
    integridade = obter_integridade_questao(questao_id)
    if integridade and integridade.get("possui_historico"):
        return mover_questao_para_lixeira(questao_id)

    with conectar() as conexao:
        conexao.execute(
            """
            DELETE FROM alternativas_questoes
            WHERE questao_id = ?
            """,
            (
                int(
                    questao_id
                ),
            )
        )
        cursor = conexao.execute(
            """
            DELETE FROM questoes
            WHERE id = ?
            """,
            (
                int(
                    questao_id
                ),
            )
        )
        return (
            cursor.rowcount > 0
        )


def listar_questoes_lixeira(
    concurso_id=None
):
    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                q.id,
                q.topico_id,
                d.nome,
                t.nome,
                q.enunciado,
                q.banca,
                q.ano,
                q.fonte,
                q.dificuldade,
                q.ativa,
                COALESCE(q.excluida, 0),
                q.excluida_em,
                COALESCE(tc.pausado, 0) AS topico_pausado,
                COALESCE(dc.pausado, 0) AS disciplina_pausada
            FROM questoes q
            JOIN topicos t
                ON t.id = q.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
            WHERE COALESCE(q.excluida, 0) = 1
            ORDER BY
                COALESCE(q.excluida_em, q.atualizado_em, q.criado_em) DESC,
                d.nome COLLATE NOCASE,
                t.nome COLLATE NOCASE,
                q.id DESC
            """,
            (
                concurso_id,
                concurso_id,
            )
        ).fetchall()

    return [
        {
            "id": linha[0],
            "topico_id": linha[1],
            "disciplina": linha[2],
            "topico": linha[3],
            "enunciado": linha[4],
            "banca": linha[5] or "",
            "ano": linha[6],
            "fonte": linha[7] or "",
            "dificuldade": (
                linha[8]
                or "Não informada"
            ),
            "ativa": bool(
                linha[9]
            ),
            "excluida": bool(
                linha[10]
            ),
            "excluida_em": linha[11],
            "topico_pausado": bool(
                linha[12]
            ),
            "disciplina_pausada": bool(
                linha[13]
            ),
        }
        for linha in linhas
    ]


def excluir_questao(
    questao_id
):
    """
    Mantido por compatibilidade.
    Agora envia a questão para a lixeira lógica do banco.
    """

    return mover_questao_para_lixeira(
        questao_id
    )


def listar_questoes(
    concurso_id=None,
    incluir_inativas=False,
    incluir_topicos_pausados=False,
    incluir_disciplinas_pausadas=False
):
    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    filtro_ativa = (
        ""
        if incluir_inativas
        else "AND q.ativa = 1"
    )
    filtro_pausa = (
        ""
        if incluir_topicos_pausados
        else "AND COALESCE(tc.pausado, 0) = 0"
    )
    filtro_disciplina_pausa = (
        ""
        if incluir_disciplinas_pausadas
        else "AND COALESCE(dc.pausado, 0) = 0"
    )

    with conectar() as conexao:
        linhas = conexao.execute(
            f"""
            SELECT
                q.id,
                q.topico_id,
                d.nome,
                t.nome,
                q.enunciado,
                q.banca,
                q.ano,
                q.fonte,
                q.dificuldade,
                q.ativa,
                (
                    SELECT aq.letra
                    FROM alternativas_questoes aq
                    WHERE
                        aq.questao_id = q.id
                        AND aq.correta = 1
                    ORDER BY aq.ordem
                    LIMIT 1
                ) AS gabarito,
                (
                    SELECT COUNT(*)
                    FROM alternativas_questoes aq2
                    WHERE aq2.questao_id = q.id
                ) AS quantidade_alternativas,
                CASE
                    WHEN TRIM(
                        COALESCE(
                            q.explicacao,
                            ''
                        )
                    ) <> ''
                    THEN 1
                    ELSE 0
                END AS tem_explicacao,
                COALESCE(tc.pausado, 0) AS topico_pausado,
                COALESCE(dc.pausado, 0) AS disciplina_pausada,
                COALESCE(q.analise_pendente, 0) AS analise_pendente,
                q.analise_solicitada_em,
                q.capitulo_id,
                c.nome AS capitulo,
                COALESCE(q.tipo_questao, 'MULTIPLA_ESCOLHA') AS tipo_questao
            FROM questoes q
            JOIN topicos t
                ON t.id = q.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            LEFT JOIN capitulos_topico c
                ON c.id = q.capitulo_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                {filtro_disciplina_pausa}
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
            WHERE 1 = 1
                AND COALESCE(q.excluida, 0) = 0
                {filtro_ativa}
                {filtro_pausa}
            ORDER BY
                d.nome COLLATE NOCASE,
                t.nome COLLATE NOCASE,
                q.id
            """,
            (
                concurso_id,
                concurso_id,
            )
        ).fetchall()

    return [
        {
            "id": linha[0],
            "topico_id": linha[1],
            "disciplina": linha[2],
            "topico": linha[3],
            "enunciado": linha[4],
            "banca": linha[5] or "",
            "ano": linha[6],
            "fonte": linha[7] or "",
            "dificuldade": (
                linha[8]
                or "Não informada"
            ),
            "ativa": bool(
                linha[9]
            ),
            "gabarito": linha[10] or "",
            "quantidade_alternativas": int(
                linha[11] or 0
            ),
            "tem_explicacao": bool(
                linha[12]
            ),
            "topico_pausado": bool(
                linha[13]
            ),
            "disciplina_pausada": bool(
                linha[14]
            ),
            "analise_pendente": bool(
                linha[15]
            ),
            "analise_solicitada_em": linha[16],
            "capitulo_id": linha[17],
            "capitulo": linha[18] or "",
            "tipo_questao": linha[19] or "MULTIPLA_ESCOLHA",
        }
        for linha in linhas
    ]




def obter_resumo_integridade_historica_questoes(
    concurso_id=None,
    _cache_bypass=False,
):
    """
    Resume a cobertura dos snapshots históricos das tentativas.

    - resposta: snapshot verdadeiro criado no momento da resposta;
    - migrado: tentativa antiga congelada com a versão disponível quando
      a migração de integridade foi executada;
    - sem_snapshot: registro que não possui conteúdo histórico suficiente.
    """

    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]

    concurso_id = int(concurso_id)

    if not _cache_bypass:
        return obter_ou_calcular_cache_persistente(
            conectar,
            f"integridade_historica:v2:{concurso_id}",
            lambda: obter_resumo_integridade_historica_questoes(
                concurso_id, _cache_bypass=True
            ),
            concurso_id=concurso_id,
            dominios=("academico", "catalogo"),
        )

    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(
                    CASE
                        WHEN snapshot_origem = 'resposta'
                        THEN 1
                        ELSE 0
                    END
                ) AS originais,
                SUM(
                    CASE
                        WHEN snapshot_origem = 'migrado'
                        THEN 1
                        ELSE 0
                    END
                ) AS migrados,
                SUM(
                    CASE
                        WHEN enunciado_snapshot IS NULL
                        THEN 1
                        ELSE 0
                    END
                ) AS sem_snapshot
            FROM tentativas_questoes
            WHERE concurso_id = ?
            """,
            (concurso_id,)
        ).fetchone()

        arquivadas = conexao.execute(
            """
            WITH historico AS (
                SELECT DISTINCT
                    COALESCE(questao_id_snapshot, questao_id) AS questao_ref
                FROM tentativas_questoes
                WHERE concurso_id = ?
                  AND COALESCE(questao_id_snapshot, questao_id) IS NOT NULL
            )
            SELECT COUNT(*)
            FROM historico h
            JOIN questoes q ON q.id = h.questao_ref
            WHERE q.ativa = 0
            """,
            (concurso_id,)
        ).fetchone()[0]

    total = int(linha[0] or 0)
    originais = int(linha[1] or 0)
    migrados = int(linha[2] or 0)
    sem_snapshot = int(linha[3] or 0)
    arquivadas = int(arquivadas or 0)

    protegidas = max(
        0,
        total - sem_snapshot
    )

    cobertura = (
        round(
            100.0 * protegidas / total,
            1
        )
        if total > 0
        else 100.0
    )

    if total <= 0:
        status = 'Sem histórico'
        estado = 'empty'
    elif sem_snapshot > 0:
        status = 'Atenção'
        estado = 'warning'
    elif migrados > 0:
        status = 'Protegida · legado identificado'
        estado = 'legacy'
    else:
        status = 'Protegida'
        estado = 'ok'

    return {
        'total_tentativas': total,
        'snapshots_originais': originais,
        'snapshots_migrados': migrados,
        'sem_snapshot': sem_snapshot,
        'protegidas': protegidas,
        'cobertura_percentual': cobertura,
        'questoes_arquivadas_com_historico': arquivadas,
        'status': status,
        'estado': estado,
    }

def _pontuacao_recencia_dominio(
    data_texto
):
    if not data_texto:
        return 0.0, None

    texto = str(
        data_texto
    )[:10]

    try:
        data_evento = datetime.strptime(
            texto,
            "%Y-%m-%d"
        ).date()
    except Exception:
        return 0.0, None

    dias = max(
        0,
        (
            date.today()
            - data_evento
        ).days
    )

    if dias <= 7:
        score = 100.0
    elif dias <= 14:
        score = 90.0
    elif dias <= 30:
        score = 75.0
    elif dias <= 45:
        score = 60.0
    elif dias <= 60:
        score = 45.0
    elif dias <= 90:
        score = 25.0
    else:
        score = 10.0

    return score, dias


def _classificar_nivel_dominio(
    score,
    tentativas_efetivas
):
    if int(
        tentativas_efetivas
        or 0
    ) <= 0:
        return (
            "Sem evidência",
            0
        )

    score = float(
        score
        or 0.0
    )

    if score < 30:
        return (
            "Crítico",
            1
        )

    if score < 50:
        return (
            "Frágil",
            2
        )

    if score < 70:
        return (
            "Em desenvolvimento",
            3
        )

    if score < 85:
        return (
            "Consolidando",
            4
        )

    if score < 95:
        return (
            "Dominado",
            5
        )

    return (
        "Domínio forte",
        6
    )


def _qualidade_evidencia_dominio(
    tentativas,
    dias_ativos,
    questoes_unicas,
    revisoes_ponderadas=0.0
):
    """Classifica a robustez da evidência usada pelo Domínio V2."""

    tentativas = int(
        tentativas
        or 0
    )
    dias_ativos = int(
        dias_ativos
        or 0
    )
    questoes_unicas = int(
        questoes_unicas
        or 0
    )
    revisoes_ponderadas = float(
        revisoes_ponderadas
        or 0.0
    )

    if tentativas <= 0:
        return "Sem evidência"

    if (
        tentativas < 5
        or questoes_unicas < 2
    ):
        return "Muito limitada"

    if (
        tentativas < 10
        or dias_ativos < 2
        or questoes_unicas < 3
    ):
        return "Limitada"

    if (
        tentativas < 20
        or dias_ativos < 3
        or questoes_unicas < 5
    ):
        return "Moderada"

    if (
        tentativas >= 40
        and dias_ativos >= 5
        and questoes_unicas >= 10
        and revisoes_ponderadas >= 2.0
    ):
        return "Forte"

    return "Boa"


def _limitar_score_dominio(
    valor
):
    return max(
        0.0,
        min(
            100.0,
            float(
                valor
                or 0.0
            )
        )
    )


def obter_indices_dominio_topicos(
    concurso_id=None,
    _cache_bypass=False,
):
    """
    Índice de Domínio V2.

    A V2 separa desempenho de robustez da evidência e evita tratar um
    percentual alto obtido em poucas questões como domínio consolidado.

    Componentes do score bruto:
    - desempenho recente: 30%
    - variedade/cobertura: 20%
    - estabilidade temporal: 15%
    - recência: 10%
    - controle de erros e recuperação: 15%
    - robustez da evidência: 10%

    Ajustes adicionais:
    - dúvidas marcadas podem reduzir até 8 pontos;
    - limites de evidência impedem níveis altos com amostra pequena,
      pouca variedade ou poucos dias independentes de prática;
    - revisões manuais/automáticas entram apenas como parte da robustez
      da evidência, sem substituir respostas reais a questões.
    """

    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    concurso_id = int(
        concurso_id
    )

    if not _cache_bypass:
        hoje_cache = date.today().isoformat()
        return obter_ou_calcular_cache_persistente(
            conectar,
            f"dominio:v2:{concurso_id}:{hoje_cache}",
            lambda: obter_indices_dominio_topicos(
                concurso_id, _cache_bypass=True
            ),
            concurso_id=concurso_id,
            dominios=("academico", "catalogo", "configuracao"),
        )

    with conectar() as conexao:
        topicos_linhas = conexao.execute(
            """
            SELECT
                t.id,
                d.id,
                d.nome,
                t.nome,
                COALESCE(
                    ct.revisoes_iniciais,
                    0
                )
            FROM topicos t
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
            LEFT JOIN controle_topico ct
                ON ct.topico_id = t.id
            ORDER BY
                d.nome COLLATE NOCASE,
                t.nome COLLATE NOCASE
            """,
            (
                concurso_id,
                concurso_id,
            )
        ).fetchall()

        questoes_linhas = conexao.execute(
            """
            SELECT
                q.id,
                q.topico_id
            FROM questoes q
            JOIN topicos t
                ON t.id = q.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
            WHERE q.ativa = 1
            """,
            (
                concurso_id,
                concurso_id,
            )
        ).fetchall()

        tentativas_linhas = conexao.execute(
            """
            SELECT
                COALESCE(
                    tq.questao_id_snapshot,
                    tq.questao_id
                ) AS questao_ref,
                COALESCE(
                    tq.topico_id_snapshot,
                    q.topico_id
                ) AS topico_ref,
                tq.respondida_em,
                tq.correta,
                tq.id,
                COALESCE(
                    tq.marcada_duvida,
                    0
                )
            FROM tentativas_questoes tq
            LEFT JOIN questoes q
                ON q.id = tq.questao_id
            WHERE
                tq.concurso_id = ?
                AND tq.correta IS NOT NULL
                AND COALESCE(
                    tq.topico_id_snapshot,
                    q.topico_id
                ) IS NOT NULL
            ORDER BY
                tq.respondida_em DESC,
                tq.id DESC
            """,
            (
                concurso_id,
            )
        ).fetchall()

        revisoes_linhas = conexao.execute(
            """
            SELECT
                r.topico_id,
                r.data,
                r.questoes,
                r.acertos,
                COALESCE(
                    r.origem,
                    'manual'
                ),
                r.confianca
            FROM revisoes r
            JOIN topicos t
                ON t.id = r.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
            ORDER BY
                r.data DESC,
                r.id DESC
            """,
            (
                concurso_id,
                concurso_id,
            )
        ).fetchall()

    topicos = {
        int(
            linha[0]
        ): {
            "topico_id": int(
                linha[0]
            ),
            "disciplina_id": int(
                linha[1]
            ),
            "disciplina": linha[2],
            "topico": linha[3],
            "revisoes_iniciais": int(
                linha[4]
                or 0
            ),
        }
        for linha in topicos_linhas
    }

    questoes_ativas = {
        topico_id: set()
        for topico_id in topicos
    }

    for questao_id, topico_id in questoes_linhas:
        topico_id = int(
            topico_id
        )

        if topico_id in questoes_ativas:
            questoes_ativas[
                topico_id
            ].add(
                int(
                    questao_id
                )
            )

    tentativas_topico = {
        topico_id: []
        for topico_id in topicos
    }

    historico_questao = {
        topico_id: {}
        for topico_id in topicos
    }

    revisoes_topico = {
        topico_id: []
        for topico_id in topicos
    }

    for linha in tentativas_linhas:
        questao_ref = linha[0]
        topico_ref = linha[1]

        if (
            questao_ref is None
            or topico_ref is None
        ):
            continue

        topico_ref = int(
            topico_ref
        )

        if topico_ref not in topicos:
            continue

        registro = {
            "questao_id": int(
                questao_ref
            ),
            "respondida_em": linha[2],
            "correta": bool(
                linha[3]
            ),
            "tentativa_id": int(
                linha[4]
            ),
            "duvida": bool(
                linha[5]
            ),
        }

        tentativas_topico[
            topico_ref
        ].append(
            registro
        )

        historico_questao[
            topico_ref
        ].setdefault(
            int(
                questao_ref
            ),
            []
        ).append(
            registro
        )

    for linha in revisoes_linhas:
        topico_ref = int(
            linha[0]
        )

        if topico_ref not in revisoes_topico:
            continue

        revisoes_topico[
            topico_ref
        ].append({
            "data": linha[1],
            "questoes": int(
                linha[2]
                or 0
            ),
            "acertos": int(
                linha[3]
                or 0
            ),
            "origem": linha[4],
            "confianca": linha[5],
        })

    resultados = {}

    for topico_id, dados_topico in topicos.items():
        todas = tentativas_topico[
            topico_id
        ]

        total_historico = len(
            todas
        )

        # Janela operacional: o passado muito antigo não deve mascarar
        # melhora ou queda atual, mas continua valendo como evidência.
        consideradas = todas[
            :50
        ]
        recentes = consideradas[
            :15
        ]

        total = len(
            consideradas
        )
        total_recente = len(
            recentes
        )

        acertos = sum(
            1
            for item in consideradas
            if item[
                "correta"
            ]
        )
        acertos_recentes = sum(
            1
            for item in recentes
            if item[
                "correta"
            ]
        )

        desempenho_base = (
            100.0
            * acertos
            / total
            if total > 0
            else 0.0
        )

        desempenho_recente = (
            100.0
            * acertos_recentes
            / total_recente
            if total_recente > 0
            else 0.0
        )

        if total > 15:
            desempenho = (
                desempenho_recente
                * 0.65
                + desempenho_base
                * 0.35
            )
        else:
            desempenho = desempenho_base

        ativas = questoes_ativas[
            topico_id
        ]

        respondidas_ativas = {
            item[
                "questao_id"
            ]
            for item in todas
            if item[
                "questao_id"
            ] in ativas
        }

        unicas_historicas = {
            item[
                "questao_id"
            ]
            for item in todas
        }

        if ativas:
            unicas_recentes = {
                item[
                    "questao_id"
                ]
                for item in consideradas
                if item[
                    "questao_id"
                ] in ativas
            }
        else:
            unicas_recentes = {
                item[
                    "questao_id"
                ]
                for item in consideradas
            }

        cobertura = (
            100.0
            * len(
                respondidas_ativas
            )
            / len(
                ativas
            )
            if ativas
            else 0.0
        )

        alvo_variedade = (
            min(
                12,
                len(
                    ativas
                )
            )
            if ativas
            else 12
        )

        diversidade_recente = (
            100.0
            * len(
                unicas_recentes
            )
            / alvo_variedade
            if alvo_variedade > 0
            else 0.0
        )
        diversidade_recente = min(
            100.0,
            diversidade_recente
        )

        if ativas:
            variedade = (
                cobertura
                * 0.55
                + diversidade_recente
                * 0.45
            )
        else:
            variedade = diversidade_recente

        # --------------------------------------------------
        # Estabilidade temporal
        # --------------------------------------------------

        por_dia = {}

        for item in consideradas:
            dia = str(
                item[
                    "respondida_em"
                ]
                or ""
            )[:10]

            if not dia:
                continue

            acumulado = por_dia.setdefault(
                dia,
                [
                    0,
                    0,
                ]
            )
            acumulado[0] += 1
            acumulado[1] += (
                1
                if item[
                    "correta"
                ]
                else 0
            )

        dias_ordenados = sorted(
            por_dia.keys(),
            reverse=True
        )[
            :6
        ]

        percentuais_dia = [
            (
                100.0
                * por_dia[
                    dia
                ][1]
                / por_dia[
                    dia
                ][0]
            )
            for dia in dias_ordenados
            if por_dia[
                dia
            ][0] > 0
        ]

        dias_ativos = len(
            percentuais_dia
        )

        dias_ativos_historicos = len({
            str(
                item[
                    "respondida_em"
                ]
                or ""
            )[:10]
            for item in todas
            if str(
                item[
                    "respondida_em"
                ]
                or ""
            )[:10]
        })

        if percentuais_dia:
            media_dias = (
                sum(
                    percentuais_dia
                )
                / len(
                    percentuais_dia
                )
            )

            variancia = (
                sum(
                    (
                        valor
                        - media_dias
                    ) ** 2
                    for valor in percentuais_dia
                )
                / len(
                    percentuais_dia
                )
            )

            desvio = math.sqrt(
                variancia
            )

            consistencia = max(
                0.0,
                100.0
                - min(
                    100.0,
                    desvio
                    * 2.0
                )
            )

            evidencia_temporal_recente = min(
                100.0,
                dias_ativos
                * 20.0
            )

            estabilidade = (
                evidencia_temporal_recente
                * (
                    0.5
                    + 0.5
                    * consistencia
                    / 100.0
                )
            )
        else:
            consistencia = 0.0
            estabilidade = 0.0

        ultima_resposta = (
            consideradas[0][
                "respondida_em"
            ]
            if consideradas
            else None
        )

        recencia, dias_desde_ultima = (
            _pontuacao_recencia_dominio(
                ultima_resposta
            )
        )

        # --------------------------------------------------
        # Erros, recorrência e recuperação
        # --------------------------------------------------

        criticas = 0
        recorrentes = 0
        recuperacao = 0
        recuperadas = 0
        erros_isolados = 0
        dominadas = 0

        for questao_id in ativas:
            historico = historico_questao[
                topico_id
            ].get(
                questao_id,
                []
            )

            if not historico:
                continue

            total_q = len(
                historico
            )
            acertos_q = sum(
                1
                for item in historico
                if item[
                    "correta"
                ]
            )
            erros_q = (
                total_q
                - acertos_q
            )

            taxa_q = (
                100.0
                * acertos_q
                / total_q
                if total_q > 0
                else 0.0
            )

            erros_consecutivos = 0

            for item in historico:
                if not item[
                    "correta"
                ]:
                    erros_consecutivos += 1
                else:
                    break

            acertos_consecutivos = 0

            for item in historico:
                if item[
                    "correta"
                ]:
                    acertos_consecutivos += 1
                else:
                    break

            if (
                total_q >= 3
                and acertos_consecutivos >= 3
            ):
                dominadas += 1

            if erros_q <= 0:
                continue

            # A V2 reconhece recuperação real: erros antigos deixam de
            # manter uma questão artificialmente crítica após sequência
            # recente consistente de acertos.
            if acertos_consecutivos >= 3:
                recuperadas += 1
                continue

            if acertos_consecutivos in (
                1,
                2,
            ):
                recuperacao += 1
                continue

            if (
                erros_consecutivos >= 3
                or (
                    erros_q >= 3
                    and taxa_q < 50.0
                )
            ):
                criticas += 1

            elif (
                erros_consecutivos >= 2
                or (
                    erros_q >= 2
                    and taxa_q < 70.0
                )
            ):
                recorrentes += 1

            else:
                erros_isolados += 1

        base_questoes_erro = max(
            1,
            len(
                respondidas_ativas
            )
        )

        penalidade_absoluta = (
            criticas
            * 18.0
            + recorrentes
            * 10.0
            + recuperacao
            * 4.0
            + erros_isolados
            * 1.5
        )

        penalidade_proporcional = min(
            35.0,
            (
                (
                    criticas
                    + recorrentes
                    * 0.60
                    + recuperacao
                    * 0.25
                )
                / base_questoes_erro
            )
            * 35.0
        )

        bonus_recuperacao = min(
            10.0,
            (
                recuperadas
                / base_questoes_erro
            )
            * 16.0
        )

        controle_erros = _limitar_score_dominio(
            100.0
            - penalidade_absoluta
            - penalidade_proporcional
            + bonus_recuperacao
        )

        # --------------------------------------------------
        # Robustez da evidência
        # --------------------------------------------------

        revisoes = revisoes_topico[
            topico_id
        ]

        revisoes_ponderadas = 0.0

        for revisao in revisoes:
            confianca = str(
                revisao.get(
                    "confianca"
                )
                or ""
            ).strip().lower()

            if confianca == "muito_baixa":
                peso_revisao = 0.25
            elif confianca == "baixa":
                peso_revisao = 0.50
            else:
                peso_revisao = 1.0

            revisoes_ponderadas += peso_revisao

        revisoes_ponderadas += min(
            4,
            int(
                dados_topico.get(
                    "revisoes_iniciais",
                    0
                )
                or 0
            )
        ) * 0.40

        score_volume = min(
            100.0,
            total_historico
            / 30.0
            * 100.0
        )

        score_unicas = min(
            100.0,
            len(
                unicas_historicas
            )
            / 10.0
            * 100.0
        )

        score_dias = min(
            100.0,
            dias_ativos_historicos
            / 6.0
            * 100.0
        )

        score_revisoes = min(
            100.0,
            revisoes_ponderadas
            / 4.0
            * 100.0
        )

        evidencia = (
            score_volume
            * 0.35
            + score_unicas
            * 0.30
            + score_dias
            * 0.20
            + score_revisoes
            * 0.15
        )

        # Dúvida marcada representa menor confiança mesmo quando a
        # alternativa está correta. Ela reduz pouco, mas impede que uma
        # sequência insegura pareça domínio absoluto.
        amostra_duvida = consideradas[
            :30
        ]
        duvidas = sum(
            1
            for item in amostra_duvida
            if item.get(
                "duvida"
            )
        )
        taxa_duvida = (
            100.0
            * duvidas
            / len(
                amostra_duvida
            )
            if amostra_duvida
            else 0.0
        )
        penalidade_duvida = min(
            8.0,
            taxa_duvida
            * 0.08
        )

        if total <= 0:
            bruto = 0.0
            score_ajustado = 0.0
            score = 0.0
            limite_evidencia = 0.0
        else:
            bruto = (
                desempenho
                * 0.30
                + variedade
                * 0.20
                + estabilidade
                * 0.15
                + recencia
                * 0.10
                + controle_erros
                * 0.15
                + evidencia
                * 0.10
            )

            score_ajustado = max(
                0.0,
                bruto
                - penalidade_duvida
            )

            limite_evidencia = 100.0

            if (
                total_historico < 3
                or len(
                    unicas_historicas
                ) < 2
            ):
                limite_evidencia = min(
                    limite_evidencia,
                    49.0
                )

            elif (
                total_historico < 7
                or dias_ativos_historicos < 2
            ):
                limite_evidencia = min(
                    limite_evidencia,
                    59.0
                )

            elif (
                total_historico < 12
                or len(
                    unicas_historicas
                ) < 3
            ):
                limite_evidencia = min(
                    limite_evidencia,
                    69.0
                )

            elif (
                total_historico < 20
                or len(
                    unicas_historicas
                ) < 4
                or dias_ativos_historicos < 3
            ):
                limite_evidencia = min(
                    limite_evidencia,
                    84.0
                )

            # Dominado exige variedade e repetição temporal mínimas.
            if (
                score_ajustado >= 85.0
                and (
                    total_historico < 20
                    or len(
                        unicas_historicas
                    ) < 4
                    or dias_ativos_historicos < 3
                    or variedade < 45.0
                    or criticas > 0
                    or recorrentes > 0
                    or taxa_duvida > 30.0
                )
            ):
                limite_evidencia = min(
                    limite_evidencia,
                    84.0
                )

            # Domínio forte exige evidência bem mais robusta e ausência
            # de fragilidade atualmente aberta.
            if (
                score_ajustado >= 95.0
                and (
                    total_historico < 40
                    or len(
                        unicas_historicas
                    ) < 8
                    or dias_ativos_historicos < 5
                    or variedade < 70.0
                    or criticas > 0
                    or recorrentes > 0
                    or recencia < 75.0
                    or taxa_duvida > 20.0
                )
            ):
                limite_evidencia = min(
                    limite_evidencia,
                    94.0
                )

            score = min(
                score_ajustado,
                limite_evidencia
            )

        score = round(
            _limitar_score_dominio(
                score
            ),
            1
        )

        nivel, ordem_nivel = (
            _classificar_nivel_dominio(
                score,
                total
            )
        )

        qualidade = (
            _qualidade_evidencia_dominio(
                total_historico,
                dias_ativos_historicos,
                len(
                    unicas_historicas
                ),
                revisoes_ponderadas
            )
        )

        pontos_fortes = []
        motivos = []

        if total <= 0:
            motivos.append(
                "Ainda não há respostas internas efetivas neste tópico."
            )
        else:
            if desempenho >= 80.0:
                pontos_fortes.append(
                    "desempenho recente forte"
                )

            if variedade >= 70.0:
                pontos_fortes.append(
                    "boa variedade de questões"
                )

            if estabilidade >= 70.0:
                pontos_fortes.append(
                    "resultado estável em dias diferentes"
                )

            if recuperadas > 0:
                pontos_fortes.append(
                    (
                        f"{recuperadas} erro(s) recuperado(s) "
                        "com sequência de acertos"
                    )
                )

            if recencia >= 90.0:
                pontos_fortes.append(
                    "prática recente"
                )

            if evidencia >= 70.0:
                pontos_fortes.append(
                    "evidência quantitativa consistente"
                )

            if limite_evidencia < 100.0:
                motivos.append(
                    (
                        "A nota está limitada pela quantidade, variedade "
                        "ou distribuição temporal da evidência."
                    )
                )

            if criticas > 0:
                motivos.append(
                    f"{criticas} questão(ões) com erro crítico aberto."
                )

            if recorrentes > 0:
                motivos.append(
                    f"{recorrentes} questão(ões) com erro recorrente aberto."
                )

            if recuperacao > 0:
                motivos.append(
                    f"{recuperacao} questão(ões) ainda em recuperação."
                )

            if variedade < 50.0 and (
                ativas
                or unicas_historicas
            ):
                motivos.append(
                    "A variedade de questões ainda é baixa para confirmar domínio."
                )

            if taxa_duvida >= 20.0:
                motivos.append(
                    (
                        f"{taxa_duvida:.0f}% das respostas recentes foram "
                        "marcadas com dúvida."
                    )
                )

            if (
                dias_desde_ultima is not None
                and dias_desde_ultima > 30
            ):
                motivos.append(
                    (
                        f"Última resposta interna há "
                        f"{dias_desde_ultima} dias."
                    )
                )

            if evidencia < 45.0:
                motivos.append(
                    "A robustez da evidência ainda é limitada."
                )

            if not pontos_fortes:
                pontos_fortes.append(
                    "evidência ainda em formação"
                )

            if not motivos:
                motivos.append(
                    "Nenhum limitador relevante está aberto no momento."
                )

        resultados[
            topico_id
        ] = {
            **dados_topico,
            "versao_indice": "dominio_v2",
            "score": score,
            "score_bruto": round(
                bruto,
                1
            ),
            "score_ajustado": round(
                score_ajustado,
                1
            ),
            "nivel": nivel,
            "ordem_nivel": ordem_nivel,
            "qualidade_evidencia": qualidade,
            "desempenho": round(
                desempenho,
                1
            ),
            "desempenho_base": round(
                desempenho_base,
                1
            ),
            "desempenho_recente": round(
                desempenho_recente,
                1
            ),
            "variedade": round(
                _limitar_score_dominio(
                    variedade
                ),
                1
            ),
            "diversidade_recente": round(
                diversidade_recente,
                1
            ),
            "cobertura": round(
                min(
                    100.0,
                    cobertura
                ),
                1
            ),
            "estabilidade": round(
                estabilidade,
                1
            ),
            "consistencia": round(
                consistencia,
                1
            ),
            "recencia": round(
                recencia,
                1
            ),
            "controle_erros": round(
                controle_erros,
                1
            ),
            "evidencia": round(
                evidencia,
                1
            ),
            "score_volume": round(
                score_volume,
                1
            ),
            "score_unicas": round(
                score_unicas,
                1
            ),
            "score_dias": round(
                score_dias,
                1
            ),
            "score_revisoes": round(
                score_revisoes,
                1
            ),
            "tentativas": total,
            "tentativas_historicas": total_historico,
            "acertos": acertos,
            "dias_ativos": dias_ativos,
            "dias_ativos_historicos": dias_ativos_historicos,
            "questoes_ativas": len(
                ativas
            ),
            "questoes_respondidas": len(
                respondidas_ativas
            ),
            "questoes_unicas": len(
                unicas_historicas
            ),
            "questoes_dominadas": dominadas,
            "criticas": criticas,
            "recorrentes": recorrentes,
            "recuperacao": recuperacao,
            "recuperadas": recuperadas,
            "erros_isolados": erros_isolados,
            "duvidas": duvidas,
            "taxa_duvida": round(
                taxa_duvida,
                1
            ),
            "penalidade_duvida": round(
                penalidade_duvida,
                1
            ),
            "revisoes": len(
                revisoes
            ),
            "revisoes_ponderadas": round(
                revisoes_ponderadas,
                2
            ),
            "ultima_resposta": (
                ultima_resposta
            ),
            "dias_desde_ultima": (
                dias_desde_ultima
            ),
            "limite_evidencia": round(
                limite_evidencia,
                1
            ),
            "pontos_fortes": pontos_fortes,
            "motivos": motivos,
            "pesos": {
                "desempenho": 30,
                "variedade": 20,
                "estabilidade": 15,
                "recencia": 10,
                "controle_erros": 15,
                "evidencia": 10,
            },
        }

    return resultados


def obter_indice_dominio_topico(
    topico_id,
    concurso_id=None
):
    topico_id = int(
        topico_id
    )

    indices = obter_indices_dominio_topicos(
        concurso_id
    )

    if topico_id in indices:
        return indices[
            topico_id
        ]

    return {
        "topico_id": topico_id,
        "versao_indice": "dominio_v2",
        "score": 0.0,
        "score_bruto": 0.0,
        "score_ajustado": 0.0,
        "nivel": "Sem evidência",
        "ordem_nivel": 0,
        "qualidade_evidencia": "Sem evidência",
        "desempenho": 0.0,
        "desempenho_base": 0.0,
        "desempenho_recente": 0.0,
        "variedade": 0.0,
        "diversidade_recente": 0.0,
        "cobertura": 0.0,
        "estabilidade": 0.0,
        "consistencia": 0.0,
        "recencia": 0.0,
        "controle_erros": 100.0,
        "evidencia": 0.0,
        "score_volume": 0.0,
        "score_unicas": 0.0,
        "score_dias": 0.0,
        "score_revisoes": 0.0,
        "tentativas": 0,
        "tentativas_historicas": 0,
        "acertos": 0,
        "dias_ativos": 0,
        "dias_ativos_historicos": 0,
        "questoes_ativas": 0,
        "questoes_respondidas": 0,
        "questoes_unicas": 0,
        "questoes_dominadas": 0,
        "criticas": 0,
        "recorrentes": 0,
        "recuperacao": 0,
        "recuperadas": 0,
        "erros_isolados": 0,
        "duvidas": 0,
        "taxa_duvida": 0.0,
        "penalidade_duvida": 0.0,
        "revisoes": 0,
        "revisoes_ponderadas": 0.0,
        "ultima_resposta": None,
        "dias_desde_ultima": None,
        "limite_evidencia": 0.0,
        "pontos_fortes": [],
        "motivos": [
            "Tópico sem evidência interna disponível."
        ],
        "pesos": {
            "desempenho": 30,
            "variedade": 20,
            "estabilidade": 15,
            "recencia": 10,
            "controle_erros": 15,
            "evidencia": 10,
        },
    }


def listar_microtemas_topico(topico_id, concurso_id=None):
    """Lista a taxonomia de conhecimento e o estado atual de cada microtema."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    with conectar() as conexao:
        microtemas_engine.garantir_schema(conexao)
        return microtemas_engine.listar_microtemas(
            conexao,
            int(topico_id),
            int(concurso_id) if concurso_id is not None else None,
        )


def obter_refinamento_microtemas_topico(
    topico_id,
    concurso_id=None,
    quantidade=10,
    limiar_dominio=microtemas_engine.LIMIAR_REFINAMENTO_PADRAO,
):
    """Retorna candidatos de refinamento apenas após domínio confiável >= limiar."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    indice = obter_indice_dominio_topico(int(topico_id), int(concurso_id))
    with conectar() as conexao:
        return microtemas_engine.selecionar_refinamento(
            conexao,
            int(concurso_id),
            int(topico_id),
            indice.get("score"),
            quantidade=max(1, int(quantidade or 1)),
            limiar_dominio=float(limiar_dominio),
        )


def obter_diagnostico_microtemas(topico_id=microtemas_engine.TOPICO_CRIMES_PESSOA_ID):
    """Diagnóstico técnico do piloto de microtemas."""
    with conectar() as conexao:
        return microtemas_engine.diagnostico_piloto(conexao, int(topico_id))


def obter_estatisticas_banco_questoes(
    concurso_id=None
):
    questoes = listar_questoes(
        concurso_id,
        incluir_inativas=False
    )

    return {
        "total": len(
            questoes
        ),
        "disciplinas": len({
            item["disciplina"]
            for item in questoes
        }),
        "topicos": len({
            item["topico_id"]
            for item in questoes
        }),
        "com_explicacao": sum(
            1
            for item in questoes
            if item[
                "tem_explicacao"
            ]
        ),
    }




def obter_perfil_selecao_inteligente_questoes(
    concurso_id=None,
    disciplina_id=None,
    topico_id=None,
    capitulos_ids=None,
    tipo_questao=None
):
    """
    Analisa todas as questões visíveis no recorte atual e classifica
    cada uma de acordo com seu histórico individual.

    Categorias:
    - inedita
    - recorrente
    - recuperacao
    - erro
    - controle
    - dominada
    """

    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    concurso_id = int(
        concurso_id
    )

    parametros = [
        concurso_id,
        concurso_id,
    ]

    filtros = [
        "q.ativa = 1"
    ]

    if disciplina_id is not None:
        filtros.append(
            "d.id = ?"
        )
        parametros.append(
            int(
                disciplina_id
            )
        )

    if topico_id is not None:
        filtros.append(
            "t.id = ?"
        )
        parametros.append(
            int(
                topico_id
            )
        )

    if tipo_questao:
        tipo_questao = normalizar_tipo_questao(tipo_questao)
        filtros.append("COALESCE(q.tipo_questao, 'MULTIPLA_ESCOLHA') = ?")
        parametros.append(tipo_questao)

    if capitulos_ids is not None:
        capitulos_ids = [
            int(capitulo_id)
            for capitulo_id in capitulos_ids
        ]
        if capitulos_ids:
            marcadores_capitulos = ",".join(
                "?" for _ in capitulos_ids
            )
            filtros.append(
                f"q.capitulo_id IN ({marcadores_capitulos})"
            )
            parametros.extend(capitulos_ids)
        else:
            filtros.append("1 = 0")

    with conectar() as conexao:
        linhas = conexao.execute(
            f"""
            SELECT
                q.id,
                q.topico_id,
                d.id AS disciplina_id,
                d.nome AS disciplina,
                t.nome AS topico,
                q.enunciado,
                q.banca,
                q.ano,
                q.dificuldade,
                COALESCE(q.tipo_questao, 'MULTIPLA_ESCOLHA') AS tipo_questao
            FROM questoes q
            JOIN topicos t
                ON t.id = q.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
                AND COALESCE(tc.pausado, 0) = 0
            WHERE
                {' AND '.join(filtros)}
            ORDER BY
                d.nome COLLATE NOCASE,
                t.nome COLLATE NOCASE,
                q.id
            """,
            parametros
        ).fetchall()

        ids_questoes = [
            int(
                linha[0]
            )
            for linha in linhas
        ]

        historico = {}

        if ids_questoes:
            marcadores = ",".join(
                "?"
                for _ in ids_questoes
            )

            tentativas = conexao.execute(
                f"""
                SELECT
                    tq.questao_id,
                    tq.correta,
                    tq.respondida_em,
                    tq.marcada_duvida,
                    tq.id
                FROM tentativas_questoes tq
                WHERE
                    tq.concurso_id = ?
                    AND tq.questao_id IN (
                        {marcadores}
                    )
                ORDER BY
                    tq.questao_id,
                    tq.respondida_em DESC,
                    tq.id DESC
                """,
                [
                    concurso_id,
                    *ids_questoes,
                ]
            ).fetchall()

            for tentativa in tentativas:
                historico.setdefault(
                    int(
                        tentativa[0]
                    ),
                    []
                ).append({
                    "correta": (
                        None
                        if tentativa[1] is None
                        else bool(
                            tentativa[1]
                        )
                    ),
                    "respondida_em": tentativa[2],
                    "duvida": bool(
                        tentativa[3]
                    ),
                    "id": tentativa[4],
                })

    questoes = []

    totais_topico = {}

    for linha in linhas:
        questao_id = int(
            linha[0]
        )
        tentativas = historico.get(
            questao_id,
            []
        )
        efetivas = [
            item
            for item in tentativas
            if item[
                "correta"
            ] is not None
        ]

        total = len(
            efetivas
        )
        acertos = sum(
            1
            for item in efetivas
            if item[
                "correta"
            ]
        )
        erros = (
            total
            - acertos
        )

        taxa = (
            100.0
            * acertos
            / total
            if total > 0
            else None
        )

        erros_consecutivos = 0

        for item in efetivas:
            if item[
                "correta"
            ]:
                break

            erros_consecutivos += 1

        acertos_consecutivos = 0

        for item in efetivas:
            if not item[
                "correta"
            ]:
                break

            acertos_consecutivos += 1

        teve_erro = (
            erros > 0
        )

        if total == 0:
            categoria = "inedita"
            categoria_rotulo = "Inédita"
            prioridade_base = 70.0

        elif (
            erros_consecutivos >= 2
            or (
                erros >= 2
                and taxa is not None
                and taxa < 70.0
            )
        ):
            categoria = "recorrente"
            categoria_rotulo = "Erro recorrente"
            prioridade_base = (
                100.0
                + 8.0
                * erros_consecutivos
                + 2.0
                * erros
            )

        elif (
            teve_erro
            and acertos_consecutivos in (
                1,
                2
            )
        ):
            categoria = "recuperacao"
            categoria_rotulo = "Em recuperação"
            prioridade_base = (
                90.0
                - 5.0
                * acertos_consecutivos
                + erros
            )

        elif teve_erro:
            categoria = "erro"
            categoria_rotulo = "Erro anterior"
            prioridade_base = (
                82.0
                + erros
            )

        elif (
            total >= 3
            and acertos_consecutivos >= 3
        ):
            categoria = "dominada"
            categoria_rotulo = "Dominada"
            prioridade_base = 25.0

        else:
            categoria = "controle"
            categoria_rotulo = "Controle"
            prioridade_base = 45.0

        ultima_resposta = (
            efetivas[0][
                "respondida_em"
            ]
            if efetivas
            else None
        )

        duvida = any(
            item[
                "duvida"
            ]
            for item in tentativas
        )

        if duvida:
            prioridade_base += 8.0

        topico_chave = int(
            linha[1]
        )

        acumulado = totais_topico.setdefault(
            topico_chave,
            {
                "respondidas": 0,
                "acertos": 0,
            }
        )
        acumulado[
            "respondidas"
        ] += total
        acumulado[
            "acertos"
        ] += acertos

        questoes.append({
            "id": questao_id,
            "topico_id": topico_chave,
            "disciplina_id": int(
                linha[2]
            ),
            "disciplina": linha[3],
            "topico": linha[4],
            "enunciado": linha[5],
            "banca": linha[6] or "",
            "ano": linha[7],
            "dificuldade": (
                linha[8]
                or "Não informada"
            ),
            "tipo_questao": linha[9] or "MULTIPLA_ESCOLHA",
            "tentativas_anteriores": total,
            "inedita": (
                total == 0
            ),
            "categoria_inteligente": categoria,
            "categoria_rotulo": categoria_rotulo,
            "tentativas": total,
            "acertos": acertos,
            "erros": erros,
            "taxa_acerto": taxa,
            "erros_consecutivos": (
                erros_consecutivos
            ),
            "acertos_consecutivos": (
                acertos_consecutivos
            ),
            "teve_erro": teve_erro,
            "duvida": duvida,
            "ultima_resposta": ultima_resposta,
            "prioridade_base": (
                prioridade_base
            ),
        })

    total_respondidas = sum(
        item[
            "tentativas"
        ]
        for item in questoes
    )
    total_acertos = sum(
        item[
            "acertos"
        ]
        for item in questoes
    )

    taxa_global = (
        100.0
        * total_acertos
        / total_respondidas
        if total_respondidas > 0
        else None
    )

    if total_respondidas == 0:
        perfil = "primeiro_contato"
        perfil_rotulo = "Primeiro contato"

    elif taxa_global < 70.0:
        perfil = "fraco"
        perfil_rotulo = "Desempenho fraco"

    elif taxa_global < 85.0:
        perfil = "medio"
        perfil_rotulo = "Desempenho intermediário"

    else:
        perfil = "forte"
        perfil_rotulo = "Desempenho forte"

    for questao in questoes:
        topico_resumo = totais_topico[
            questao[
                "topico_id"
            ]
        ]
        respondidas_topico = int(
            topico_resumo[
                "respondidas"
            ]
        )
        acertos_topico = int(
            topico_resumo[
                "acertos"
            ]
        )

        taxa_topico = (
            100.0
            * acertos_topico
            / respondidas_topico
            if respondidas_topico > 0
            else None
        )

        questao[
            "desempenho_topico"
        ] = taxa_topico

        if (
            taxa_topico is not None
            and taxa_topico < 70.0
        ):
            questao[
                "prioridade_base"
            ] += 10.0

        elif (
            taxa_topico is not None
            and taxa_topico >= 85.0
            and questao[
                "categoria_inteligente"
            ] == "dominada"
        ):
            questao[
                "prioridade_base"
            ] -= 5.0

    contagens = {}

    for questao in questoes:
        categoria = questao[
            "categoria_inteligente"
        ]
        contagens[
            categoria
        ] = (
            contagens.get(
                categoria,
                0
            )
            + 1
        )

    return {
        "questoes": questoes,
        "perfil": perfil,
        "perfil_rotulo": (
            perfil_rotulo
        ),
        "respondidas": (
            total_respondidas
        ),
        "acertos": total_acertos,
        "taxa_global": taxa_global,
        "contagens": contagens,
        "total_disponivel": len(
            questoes
        ),
    }



def _sessao_tem_natureza_revisao(origem, modo):
    """Indica se a sessão representa uma revisão deliberada do conteúdo."""
    origem = str(origem or "").strip().lower()
    modo_ascii = unicodedata.normalize(
        "NFKD", str(modo or "")
    ).encode("ascii", "ignore").decode("ascii").lower()
    if origem in {"revisao_inteligente", "topico_revisao"}:
        return True
    if "revisao" in modo_ascii:
        return True
    return False


def _ids_questoes_ativas_topico(conexao, topico_id):
    return [
        int(linha[0])
        for linha in conexao.execute(
            """
            SELECT id
            FROM questoes
            WHERE topico_id = ? AND ativa = 1
            ORDER BY id
            """,
            (int(topico_id),),
        ).fetchall()
    ]


def _ultima_tentativa_efetiva_por_questao_desde(
    conexao,
    concurso_id,
    topico_id,
    referencia,
):
    """Retorna a tentativa efetiva mais recente de cada questão desde a referência."""
    linhas = conexao.execute(
        """
        SELECT
            COALESCE(tq.questao_id_snapshot, tq.questao_id) AS questao_id,
            tq.correta,
            tq.respondida_em,
            tq.id
        FROM tentativas_questoes tq
        LEFT JOIN questoes q ON q.id = tq.questao_id
        WHERE tq.concurso_id = ?
          AND COALESCE(tq.topico_id_snapshot, q.topico_id) = ?
          AND tq.correta IS NOT NULL
          AND SUBSTR(tq.respondida_em, 1, 10) >= ?
        ORDER BY
            COALESCE(tq.questao_id_snapshot, tq.questao_id),
            tq.respondida_em DESC,
            tq.id DESC
        """,
        (int(concurso_id), int(topico_id), str(referencia)[:10]),
    ).fetchall()
    resultado = {}
    for questao_id, correta, respondida_em, tentativa_id in linhas:
        if questao_id is None:
            continue
        questao_id = int(questao_id)
        if questao_id in resultado:
            continue
        resultado[questao_id] = {
            "correta": bool(correta),
            "respondida_em": respondida_em,
            "tentativa_id": int(tentativa_id),
        }
    return resultado


def obter_estado_cobertura_revisao(topico_id, concurso_id=None):
    """Estado da rodada de cobertura da revisão atualmente vencida.

    Enquanto ``controle_topico.proxima_revisao`` estiver vencida/hoje, todas
    as questões ativas do tópico formam a rodada atual. Uma questão é coberta
    quando possui ao menos uma resposta efetiva desde a data prevista.
    Puladas não contam. Questões novas entram automaticamente na rodada;
    questões desativadas deixam de compor o denominador.
    """
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    topico_id = int(topico_id)
    hoje = date.today().isoformat()

    with conectar() as conexao:
        linha = conexao.execute(
            "SELECT proxima_revisao FROM controle_topico WHERE topico_id = ?",
            (topico_id,),
        ).fetchone()
        referencia = linha[0] if linha and linha[0] else None
        if not referencia or str(referencia)[:10] > hoje:
            return {
                "ativa": False,
                "topico_id": topico_id,
                "concurso_id": concurso_id,
                "referencia": referencia,
                "total": 0,
                "cobertas": 0,
                "restantes": 0,
                "percentual": None,
                "ids_restantes": [],
                "ids_cobertas": [],
            }

        ids_ativas = _ids_questoes_ativas_topico(conexao, topico_id)
        if not ids_ativas:
            return {
                "ativa": True,
                "topico_id": topico_id,
                "concurso_id": concurso_id,
                "referencia": str(referencia)[:10],
                "total": 0,
                "cobertas": 0,
                "restantes": 0,
                "percentual": 100.0,
                "ids_restantes": [],
                "ids_cobertas": [],
            }

        ultimas = _ultima_tentativa_efetiva_por_questao_desde(
            conexao,
            concurso_id,
            topico_id,
            str(referencia)[:10],
        )
        conjunto_ativas = set(ids_ativas)
        ids_cobertas = sorted(conjunto_ativas.intersection(ultimas))
        ids_restantes = sorted(conjunto_ativas.difference(ultimas))
        total = len(ids_ativas)
        cobertas = len(ids_cobertas)
        percentual = 100.0 * cobertas / total if total else 100.0

    return {
        "ativa": True,
        "topico_id": topico_id,
        "concurso_id": concurso_id,
        "referencia": str(referencia)[:10],
        "total": total,
        "cobertas": cobertas,
        "restantes": len(ids_restantes),
        "percentual": percentual,
        "ids_restantes": ids_restantes,
        "ids_cobertas": ids_cobertas,
    }


def obter_resultado_cobertura_revisao(topico_id, concurso_id=None):
    """Resultado consolidado da rodada usando uma observação por questão."""
    estado = obter_estado_cobertura_revisao(topico_id, concurso_id)
    if not estado.get("ativa"):
        return None
    concurso_id = int(estado["concurso_id"])
    topico_id = int(estado["topico_id"])
    referencia = estado["referencia"]
    with conectar() as conexao:
        ids_ativas = _ids_questoes_ativas_topico(conexao, topico_id)
        ultimas = _ultima_tentativa_efetiva_por_questao_desde(
            conexao, concurso_id, topico_id, referencia
        )
    respostas = [ultimas[qid] for qid in ids_ativas if qid in ultimas]
    acertos = sum(1 for item in respostas if item["correta"])
    return {
        **estado,
        "questoes": len(ids_ativas),
        "respondidas_unicas": len(respostas),
        "acertos": acertos,
        "percentual_resultado": (
            100.0 * acertos / len(respostas) if respostas else None
        ),
        "tentativas_ids": [item["tentativa_id"] for item in respostas],
    }


def selecionar_questoes_revisao_cobertura(
    concurso_id=None,
    topico_id=None,
    quantidade=20,
):
    """Seleciona primeiro — e somente — questões ainda não cobertas na rodada.

    A prioridade interna continua valorizando erros/recuperação, mas nenhuma
    questão já coberta reaparece antes de todas as pendentes terem sido vistas.
    """
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    topico_id = int(topico_id)
    estado = obter_estado_cobertura_revisao(topico_id, concurso_id)
    if not estado.get("ativa") or estado.get("restantes", 0) <= 0:
        return selecionar_questoes_inteligentes(
            concurso_id,
            topico_id=topico_id,
            quantidade=quantidade,
        )

    perfil = obter_perfil_selecao_inteligente_questoes(
        concurso_id,
        topico_id=topico_id,
    )
    pendentes_ids = set(int(qid) for qid in estado.get("ids_restantes", []))
    candidatos = [
        item for item in perfil.get("questoes", [])
        if int(item["id"]) in pendentes_ids
    ]
    ordem_categoria = {
        "recorrente": 0,
        "recuperacao": 1,
        "erro": 2,
        "inedita": 3,
        "controle": 4,
        "dominada": 5,
    }
    random.shuffle(candidatos)
    candidatos.sort(
        key=lambda item: (
            ordem_categoria.get(item.get("categoria_inteligente"), 9),
            -float(item.get("prioridade_base") or 0.0),
            item.get("ultima_resposta") or "",
        )
    )
    quantidade = max(1, int(quantidade or 1))
    quantidade = min(quantidade, len(candidatos))
    fila = []
    for item in candidatos[:quantidade]:
        novo = dict(item)
        novo["motivo_inteligente"] = (
            "Questão ainda não coberta na rodada atual de revisão."
        )
        novo["score_inteligente"] = round(
            float(item.get("prioridade_base") or 0.0), 1
        )
        fila.append(novo)

    composicao = {}
    for item in fila:
        rotulo = item.get("categoria_rotulo") or "Revisão"
        composicao[rotulo] = composicao.get(rotulo, 0) + 1

    return {
        **perfil,
        "fila": fila,
        "composicao": composicao,
        "modo": "Revisão por cobertura",
        "cobertura_revisao": estado,
    }


def reabrir_revisoes_parciais_recentes(concurso_id=None, dias=2):
    """Corrige revisões recentes que foram reagendadas antes de cobrir o banco.

    A correção é deliberadamente conservadora: considera apenas revisões
    automáticas recentes cuja sessão tenha natureza explícita de revisão.
    As tentativas permanecem intactas; remove-se somente o registro prematuro
    de revisão e restaura-se a data prevista anterior.
    """
    if concurso_id is None:
        try:
            concurso_id = obter_concurso_ativo()[0]
        except Exception:
            return {"reabertas": 0, "topicos": []}
    concurso_id = int(concurso_id)
    dias = max(0, min(7, int(dias or 0)))
    limite = (date.today() - timedelta(days=dias)).isoformat()
    hoje = date.today().isoformat()
    reabertas = []

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                r.id, r.topico_id, r.data, r.prevista_para,
                sq.origem, sq.modo
            FROM revisoes r
            JOIN sessoes_questoes sq ON sq.id = r.sessao_questoes_id
            WHERE r.concurso_id = ?
              AND COALESCE(r.origem, 'manual') = 'questoes_internas'
              AND r.data >= ?
              AND r.prevista_para IS NOT NULL
            ORDER BY r.data DESC, r.id DESC
            """,
            (concurso_id, limite),
        ).fetchall()
        vistos = set()
        for revisao_id, topico_id, data_rev, prevista_para, origem, modo in linhas:
            topico_id = int(topico_id)
            if topico_id in vistos:
                continue
            vistos.add(topico_id)
            if not _sessao_tem_natureza_revisao(origem, modo):
                continue
            referencia = str(prevista_para or "")[:10]
            if not referencia or referencia > hoje:
                continue
            ids_ativas = _ids_questoes_ativas_topico(conexao, topico_id)
            if not ids_ativas:
                continue
            ultimas = _ultima_tentativa_efetiva_por_questao_desde(
                conexao, concurso_id, topico_id, referencia
            )
            cobertas = len(set(ids_ativas).intersection(ultimas))
            if cobertas >= len(ids_ativas):
                continue
            atual = conexao.execute(
                "SELECT proxima_revisao FROM controle_topico WHERE topico_id = ?",
                (topico_id,),
            ).fetchone()
            atual = atual[0] if atual else None
            # Só reabre se a revisão prematura de fato tiver empurrado a agenda
            # para a frente. Se a agenda já está vencida, não há o que reparar.
            if atual and str(atual)[:10] <= hoje:
                continue
            conexao.execute(
                "UPDATE tentativas_questoes SET revisao_id = NULL WHERE revisao_id = ?",
                (int(revisao_id),),
            )
            conexao.execute("DELETE FROM revisoes WHERE id = ?", (int(revisao_id),))
            conexao.execute(
                "INSERT OR IGNORE INTO controle_topico (topico_id) VALUES (?)",
                (topico_id,),
            )
            conexao.execute(
                "UPDATE controle_topico SET proxima_revisao = ? WHERE topico_id = ?",
                (referencia, topico_id),
            )
            reabertas.append({
                "topico_id": topico_id,
                "referencia": referencia,
                "total": len(ids_ativas),
                "cobertas": cobertas,
                "restantes": len(ids_ativas) - cobertas,
                "revisao_removida": int(revisao_id),
                "data_revisao_prematura": data_rev,
            })

    return {"reabertas": len(reabertas), "topicos": reabertas}


def _pesos_selecao_inteligente(
    perfil
):
    if perfil == "primeiro_contato":
        return {
            "inedita": 0.85,
            "recorrente": 0.05,
            "recuperacao": 0.04,
            "erro": 0.03,
            "controle": 0.02,
            "dominada": 0.01,
        }

    if perfil == "fraco":
        return {
            "recorrente": 0.30,
            "recuperacao": 0.22,
            "erro": 0.13,
            "inedita": 0.25,
            "controle": 0.05,
            "dominada": 0.05,
        }

    if perfil == "medio":
        return {
            "recorrente": 0.20,
            "recuperacao": 0.15,
            "erro": 0.10,
            "inedita": 0.40,
            "controle": 0.08,
            "dominada": 0.07,
        }

    return {
        "recorrente": 0.10,
        "recuperacao": 0.10,
        "erro": 0.07,
        "inedita": 0.50,
        "controle": 0.10,
        "dominada": 0.13,
    }


def _ordenar_bucket_inteligente(
    categoria,
    itens
):
    itens = list(
        itens
    )

    if categoria == "inedita":
        random.shuffle(
            itens
        )
        return itens

    if categoria in (
        "recorrente",
        "recuperacao",
        "erro",
    ):
        random.shuffle(
            itens
        )
        itens.sort(
            key=lambda item: (
                -item[
                    "prioridade_base"
                ],
                (
                    item[
                        "taxa_acerto"
                    ]
                    if item[
                        "taxa_acerto"
                    ] is not None
                    else 101.0
                ),
                -item[
                    "erros"
                ],
            )
        )
        return itens

    # Controle/dominada: primeiro as menos recentes para espaçar
    # a confirmação de retenção.
    random.shuffle(
        itens
    )
    itens.sort(
        key=lambda item: (
            item[
                "ultima_resposta"
            ]
            or "",
            -item[
                "prioridade_base"
            ],
        )
    )
    return itens



def _score_urgencia_sessao_adaptativa(
    proxima_revisao,
    revisoes_totais=0
):
    """
    Converte a situação temporal do tópico em 0–100.

    A urgência não substitui a fila de revisão tradicional; ela é apenas
    uma das dimensões usadas para escolher tópicos em uma sessão global.
    """

    hoje = date.today()

    if proxima_revisao:
        try:
            data_revisao = datetime.strptime(
                str(
                    proxima_revisao
                )[:10],
                "%Y-%m-%d"
            ).date()
        except Exception:
            data_revisao = None
    else:
        data_revisao = None

    if data_revisao is None:
        if int(
            revisoes_totais
            or 0
        ) <= 0:
            return (
                60.0,
                "sem agendamento • primeiro contato"
            )

        return (
            35.0,
            "sem próxima revisão definida"
        )

    diferenca = (
        data_revisao
        - hoje
    ).days

    if diferenca < 0:
        atraso = abs(
            diferenca
        )

        return (
            min(
                100.0,
                90.0
                + atraso * 2.0
            ),
            (
                f"revisão vencida há {atraso} dia(s)"
            )
        )

    if diferenca == 0:
        return (
            88.0,
            "revisão vence hoje"
        )

    if diferenca <= 3:
        return (
            76.0,
            (
                f"revisão em {diferenca} dia(s)"
            )
        )

    if diferenca <= 7:
        return (
            64.0,
            (
                f"revisão em {diferenca} dia(s)"
            )
        )

    if diferenca <= 14:
        return (
            45.0,
            (
                f"revisão em {diferenca} dia(s)"
            )
        )

    if diferenca <= 30:
        return (
            30.0,
            (
                f"revisão em {diferenca} dia(s)"
            )
        )

    return (
        15.0,
        (
            f"revisão em {diferenca} dia(s)"
        )
    )



def _pesos_topicos_adaptativa_v2():
    """Pesos percentuais da Seleção Adaptativa V2 (somam 100)."""
    return {
        "dominio": 20,
        "erros": 18,
        "evidencia": 15,
        "variedade": 12,
        "estabilidade": 10,
        "recencia": 8,
        "urgencia": 10,
        "importancia": 7,
    }


PESOS_FILA_INTELIGENTE_V3 = {
    "atraso": 18,
    "dominio": 18,
    "erros_recentes": 15,
    "queda": 12,
    "importancia": 12,
    "cobertura": 9,
    "revisoes": 7,
    "espacamento": 9,
}


def _carregar_configuracao_espacamento_fila():
    """Lê a mesma matriz de espaçamento usada pelo agendamento de revisões."""
    tabela = obter_tabela_padrao()
    try:
        texto = obter_configuracao_texto("matriz_espacamento_json", None)
        if texto:
            tabela = normalizar_tabela_espacamento(json.loads(texto))
    except Exception:
        tabela = obter_tabela_padrao()

    padrao_queda = obter_configuracao_queda_padrao()
    try:
        limite_moderada = obter_configuracao_int(
            "queda_limite_moderada", padrao_queda["limite_moderada"]
        )
        limite_forte = obter_configuracao_int(
            "queda_limite_forte", padrao_queda["limite_forte"]
        )
    except Exception:
        limite_moderada = padrao_queda["limite_moderada"]
        limite_forte = padrao_queda["limite_forte"]

    if limite_forte <= limite_moderada:
        limite_moderada = padrao_queda["limite_moderada"]
        limite_forte = padrao_queda["limite_forte"]

    return {
        "tabela": tabela,
        "limite_moderada": float(limite_moderada),
        "limite_forte": float(limite_forte),
    }


def _score_atraso_fila(proxima_revisao, revisoes_totais=0):
    """Pontua apenas a pressão de prazo explícita da revisão."""
    hoje = date.today()
    if proxima_revisao:
        try:
            alvo = datetime.strptime(str(proxima_revisao)[:10], "%Y-%m-%d").date()
        except Exception:
            alvo = None
    else:
        alvo = None

    if alvo is None:
        # Primeiro contato continua relevante, mas não deve parecer uma revisão vencida.
        if int(revisoes_totais or 0) <= 0:
            return 40.0, None, "primeiro contato sem prazo definido"
        return 15.0, None, "sem próxima revisão definida"

    dias_atraso = (hoje - alvo).days
    if dias_atraso > 0:
        return min(100.0, 75.0 + dias_atraso * 2.5), dias_atraso, f"{dias_atraso} dia(s) em atraso"
    if dias_atraso == 0:
        return 70.0, 0, "revisão prevista para hoje"
    return 0.0, dias_atraso, f"revisão futura em {abs(dias_atraso)} dia(s)"


def _score_queda_fila(dominio, config_espacamento):
    tentativas = int(dominio.get("tentativas_historicas", 0) or 0)
    if tentativas < 5:
        return 0.0, 0.0, "amostra ainda pequena para penalizar queda"

    base = dominio.get("desempenho_base")
    recente = dominio.get("desempenho_recente")
    try:
        base = float(base)
        recente = float(recente)
    except Exception:
        return 0.0, 0.0, "sem base comparável"

    queda = max(0.0, base - recente)
    moderada = float(config_espacamento["limite_moderada"])
    forte = float(config_espacamento["limite_forte"])

    if queda < 5.0:
        score = 0.0
    elif queda < moderada:
        score = 40.0 * (queda - 5.0) / max(1.0, moderada - 5.0)
    elif queda < forte:
        score = 40.0 + 60.0 * (queda - moderada) / max(1.0, forte - moderada)
    else:
        score = 100.0

    return max(0.0, min(100.0, score)), queda, f"queda de {queda:.1f} p.p."


def _score_revisoes_fila(revisoes_totais):
    revisoes = max(0, int(revisoes_totais or 0))
    mapa = {0: 100.0, 1: 78.0, 2: 58.0, 3: 40.0, 4: 24.0}
    return mapa.get(revisoes, 12.0)


def _score_espacamento_fila(dominio, revisoes_totais, config_espacamento):
    tentativas = int(dominio.get("tentativas_historicas", 0) or 0)
    dias_desde = dominio.get("dias_desde_ultima")

    if tentativas <= 0 or dias_desde is None:
        return 50.0, None, None, "sem histórico temporal suficiente"

    try:
        dias_desde = max(0, int(dias_desde))
    except Exception:
        return 50.0, None, None, "dias desde a última prática indisponíveis"

    desempenho_atual = dominio.get("desempenho_recente")
    if desempenho_atual is None:
        desempenho_atual = dominio.get("desempenho")
    try:
        desempenho_atual = float(desempenho_atual)
    except Exception:
        desempenho_atual = 50.0

    numero_revisao = max(1, int(revisoes_totais or 0) + 1)
    try:
        sugestao = calcular_sugestao_espacamento(
            numero_revisao=numero_revisao,
            percentual_atual=desempenho_atual,
            percentual_anterior=None,
            aplicar_penalizacao=False,
            tabela_espacamento=config_espacamento["tabela"],
        )
        intervalo_alvo = max(1, int(sugestao["dias"]))
    except Exception:
        intervalo_alvo = max(4, min(90, 7 * numero_revisao))

    proporcao = dias_desde / max(1.0, float(intervalo_alvo))
    if proporcao < 0.40:
        score = 0.0
    elif proporcao < 0.70:
        score = 20.0 + (proporcao - 0.40) / 0.30 * 20.0
    elif proporcao < 1.00:
        score = 40.0 + (proporcao - 0.70) / 0.30 * 30.0
    elif proporcao < 1.25:
        score = 70.0 + (proporcao - 1.00) / 0.25 * 15.0
    else:
        score = min(100.0, 85.0 + (proporcao - 1.25) * 20.0)

    detalhe = f"{dias_desde} dia(s) desde a prática • alvo ~{intervalo_alvo} dia(s)"
    return max(0.0, min(100.0, score)), dias_desde, intervalo_alvo, detalhe


def _calcular_score_fila_inteligente_v3(
    dominio,
    importancia,
    proxima_revisao,
    revisoes_totais,
    score_erros,
    config_espacamento,
):
    """Consolida os oito sinais centrais em uma única prioridade 0–100."""
    score_dominio = max(0.0, min(100.0, 100.0 - float(dominio.get("score", 0.0) or 0.0)))
    score_atraso, dias_atraso, motivo_atraso = _score_atraso_fila(
        proxima_revisao, revisoes_totais
    )
    score_queda, queda_pp, motivo_queda = _score_queda_fila(
        dominio, config_espacamento
    )
    score_importancia = (max(1, min(5, int(importancia or 3))) - 1) / 4.0 * 100.0
    cobertura = max(0.0, min(100.0, float(dominio.get("cobertura", 0.0) or 0.0)))
    score_cobertura = 100.0 - cobertura
    score_revisoes = _score_revisoes_fila(revisoes_totais)
    score_espacamento, dias_desde, intervalo_alvo, motivo_espacamento = _score_espacamento_fila(
        dominio, revisoes_totais, config_espacamento
    )

    componentes = {
        "atraso": score_atraso,
        "dominio": score_dominio,
        "erros_recentes": max(0.0, min(100.0, float(score_erros or 0.0))),
        "queda": score_queda,
        "importancia": score_importancia,
        "cobertura": score_cobertura,
        "revisoes": score_revisoes,
        "espacamento": score_espacamento,
    }
    pesos = dict(PESOS_FILA_INTELIGENTE_V3)
    try:
        usar_importancia = obter_configuracao_bool("usar_importancia_fila", True)
    except Exception:
        usar_importancia = True
    if not usar_importancia:
        pesos["importancia"] = 0.0
        total_ativo = sum(float(v) for v in pesos.values())
        if total_ativo > 0:
            pesos = {
                chave: round(float(valor) * 100.0 / total_ativo, 4)
                for chave, valor in pesos.items()
            }

    contribuicoes = {
        chave: componentes[chave] * float(pesos[chave]) / 100.0
        for chave in pesos
    }
    score_total = sum(contribuicoes.values())

    principal = max(contribuicoes, key=lambda chave: (contribuicoes[chave], pesos[chave]))
    rotulos = {
        "atraso": "atraso da revisão",
        "dominio": "domínio baixo",
        "erros_recentes": "erros recentes",
        "queda": "queda acentuada",
        "importancia": "importância",
        "cobertura": "cobertura insuficiente",
        "revisoes": "poucas revisões",
        "espacamento": "espaçamento",
    }

    if score_total >= 80:
        nivel = "MUITO ALTA"
    elif score_total >= 60:
        nivel = "ALTA"
    elif score_total >= 40:
        nivel = "MÉDIA"
    else:
        nivel = "BAIXA"

    detalhes = {
        "dias_atraso": dias_atraso,
        "motivo_atraso": motivo_atraso,
        "queda_pp": round(queda_pp, 1),
        "motivo_queda": motivo_queda,
        "dias_desde_ultima": dias_desde,
        "intervalo_alvo": intervalo_alvo,
        "motivo_espacamento": motivo_espacamento,
        "cobertura_atual": round(cobertura, 1),
        "revisoes_totais": int(revisoes_totais or 0),
    }
    return {
        "score": round(max(0.0, min(100.0, score_total)), 1),
        "nivel": nivel,
        "motivo_principal_chave": principal,
        "motivo_principal": rotulos[principal],
        "componentes": {k: round(v, 1) for k, v in componentes.items()},
        "contribuicoes": {k: round(v, 2) for k, v in contribuicoes.items()},
        "pesos": pesos,
        "detalhes": detalhes,
    }


def _normalizar_pesos_adaptativos_v2(pesos):
    pesos = {
        chave: max(0.0, float(valor or 0.0))
        for chave, valor in dict(pesos or {}).items()
    }
    total = sum(pesos.values())
    if total <= 0:
        return pesos
    return {
        chave: valor / total
        for chave, valor in pesos.items()
    }


def _pesos_categorias_adaptativas_v2(indice):
    """
    Define a composição das questões dentro de um tópico já escolhido.

    A V2 muda a mistura conforme a necessidade real do tópico:
    - erro aberto -> mais recorrentes/recuperação;
    - pouca evidência/variedade -> mais inéditas;
    - instabilidade -> mais controle;
    - conteúdo antigo já bem dominado -> retenção/controle.
    """
    indice = dict(indice or {})

    tentativas = int(indice.get("tentativas_historicas", 0) or 0)
    score = float(indice.get("dominio", indice.get("score", 0.0)) or 0.0)
    evidencia = float(indice.get("evidencia", 0.0) or 0.0)
    variedade = float(indice.get("variedade", 0.0) or 0.0)
    estabilidade = float(indice.get("estabilidade", 0.0) or 0.0)
    recencia = float(indice.get("recencia", 0.0) or 0.0)
    controle_erros = float(indice.get("controle_erros", 100.0) or 0.0)
    criticas = int(indice.get("criticas", 0) or 0)
    recorrentes = int(indice.get("recorrentes", 0) or 0)
    recuperacao = int(indice.get("recuperacao", 0) or 0)

    if tentativas <= 0:
        return {
            "inedita": 0.86,
            "controle": 0.08,
            "recorrente": 0.02,
            "recuperacao": 0.02,
            "erro": 0.01,
            "dominada": 0.01,
        }, "Exploração inicial"

    pesos = {
        "recorrente": 0.18,
        "recuperacao": 0.15,
        "erro": 0.09,
        "inedita": 0.38,
        "controle": 0.13,
        "dominada": 0.07,
    }

    fragilidade_erros = max(0.0, min(1.0, (100.0 - controle_erros) / 100.0))
    lacuna_evidencia = max(0.0, min(1.0, (100.0 - evidencia) / 100.0))
    lacuna_variedade = max(0.0, min(1.0, (100.0 - variedade) / 100.0))
    instabilidade = max(0.0, min(1.0, (100.0 - estabilidade) / 100.0))
    desatualizacao = max(0.0, min(1.0, (100.0 - recencia) / 100.0))

    pesos["recorrente"] += 0.22 * fragilidade_erros
    pesos["recuperacao"] += 0.18 * fragilidade_erros
    pesos["erro"] += 0.08 * fragilidade_erros

    if criticas > 0 or recorrentes > 0:
        pesos["recorrente"] += 0.10
    if recuperacao > 0:
        pesos["recuperacao"] += 0.10

    lacuna_exploracao = max(lacuna_evidencia, lacuna_variedade)
    pesos["inedita"] += 0.30 * lacuna_exploracao

    # Instabilidade deve ser validada com questões de controle; a parcela é
    # reduzida quando a base histórica é muito pequena, pois nesse caso a
    # prioridade correta é ampliar evidência, não chamar ausência de dados de
    # "instabilidade".
    fator_temporal = min(1.0, tentativas / 12.0)
    pesos["controle"] += 0.18 * instabilidade * fator_temporal

    if score >= 70.0:
        pesos["controle"] += 0.12 * desatualizacao
        pesos["dominada"] += 0.10 * desatualizacao

    pesos = _normalizar_pesos_adaptativos_v2(pesos)

    necessidades = {
        "Correção de fragilidade": fragilidade_erros + (0.20 if criticas or recorrentes else 0.0),
        "Consolidação da recuperação": (0.75 if recuperacao > 0 else 0.0) + 0.25 * fragilidade_erros,
        "Ampliação de evidência": max(lacuna_evidencia, lacuna_variedade),
        "Validação de estabilidade": instabilidade * fator_temporal,
        "Teste de retenção": desatualizacao if score >= 70.0 else 0.0,
        "Equilíbrio adaptativo": 0.25,
    }
    estrategia = max(necessidades, key=necessidades.get)
    return pesos, estrategia

def obter_prioridades_sessao_adaptativa(
    concurso_id=None,
    disciplina_id=None,
    topicos_ids=None,
    capitulos_ids=None,
    tipo_questao=None,
    _cache_bypass=False,
):
    """
    Ranking ativo da Fila Inteligente V3 com comparação candidata em sombra.

    A ordenação retornada continua sendo exclusivamente a V3. A candidata
    usa o mesmo universo elegível e os mesmos pesos, mas aparece somente em
    ``comparacao_fila_sombra`` com ``used_for_queue_order = false``.
    """

    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]

    concurso_id = int(concurso_id)
    disciplina_id = int(disciplina_id) if disciplina_id is not None else None

    if topicos_ids is None:
        topicos_ids_set = None
    else:
        topicos_ids_set = {int(topico_id) for topico_id in topicos_ids}

    if capitulos_ids is None:
        capitulos_ids_set = None
    else:
        capitulos_ids_set = {int(capitulo_id) for capitulo_id in capitulos_ids}
        if not capitulos_ids_set:
            return []

    if not _cache_bypass:
        chave_escopo = json.dumps(
            {
                "disciplina": disciplina_id,
                "topicos": sorted(topicos_ids_set) if topicos_ids_set is not None else None,
                "capitulos": sorted(capitulos_ids_set) if capitulos_ids_set is not None else None,
                "tipo": normalizar_tipo_questao(tipo_questao) if tipo_questao else None,
                "data": date.today().isoformat(),
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return obter_ou_calcular_cache_persistente(
            conectar,
            f"adaptativas:v3:{concurso_id}:{chave_escopo}",
            lambda: obter_prioridades_sessao_adaptativa(
                concurso_id,
                disciplina_id=disciplina_id,
                topicos_ids=sorted(topicos_ids_set) if topicos_ids_set is not None else None,
                capitulos_ids=sorted(capitulos_ids_set) if capitulos_ids_set is not None else None,
                tipo_questao=tipo_questao,
                _cache_bypass=True,
            ),
            concurso_id=concurso_id,
            dominios=("academico", "catalogo", "configuracao"),
        )

    indices = obter_indices_dominio_topicos(concurso_id)
    # O contrato novo roda lado a lado para auditoria. Nesta etapa nenhum
    # valor abaixo participa dos pesos, do score ou da ordenacao da fila.
    metricas_nucleo_fila = obter_servico_estatistico().get_topic_metrics_batch(
        concurso_id,
        topicos_ids_set,
    )

    questoes_por_topico_capitulo = None
    if capitulos_ids_set is not None:
        marcadores = ",".join("?" for _ in capitulos_ids_set)
        with conectar() as conexao:
            linhas_capitulos = conexao.execute(
                f"""
                SELECT q.topico_id, COUNT(*)
                FROM questoes q
                WHERE q.ativa = 1
                  AND q.capitulo_id IN ({marcadores})
                GROUP BY q.topico_id
                """,
                tuple(sorted(capitulos_ids_set)),
            ).fetchall()
        questoes_por_topico_capitulo = {
            int(topico_id): int(total or 0)
            for topico_id, total in linhas_capitulos
        }

    questoes_por_topico_tipo = None
    if tipo_questao:
        tipo_questao = normalizar_tipo_questao(tipo_questao)
        filtros_tipo = [
            "q.ativa = 1",
            "COALESCE(q.tipo_questao, 'MULTIPLA_ESCOLHA') = ?",
        ]
        parametros_tipo = [tipo_questao]
        if capitulos_ids_set is not None:
            marcadores = ",".join("?" for _ in capitulos_ids_set)
            filtros_tipo.append(f"q.capitulo_id IN ({marcadores})")
            parametros_tipo.extend(sorted(capitulos_ids_set))
        with conectar() as conexao:
            linhas_tipo = conexao.execute(
                f"""
                SELECT q.topico_id, COUNT(*)
                FROM questoes q
                WHERE {' AND '.join(filtros_tipo)}
                GROUP BY q.topico_id
                """,
                tuple(parametros_tipo),
            ).fetchall()
        questoes_por_topico_tipo = {
            int(topico_id): int(total or 0)
            for topico_id, total in linhas_tipo
        }

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                t.id,
                d.id,
                d.nome,
                t.nome,
                COALESCE(tc.importancia, 3) AS importancia,
                c.proxima_revisao,
                (
                    COALESCE(c.revisoes_iniciais, 0)
                    + (
                        SELECT COUNT(*)
                        FROM revisoes r
                        WHERE r.topico_id = t.id
                    )
                ) AS revisoes_totais
            FROM topicos t
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
                AND COALESCE(tc.pausado, 0) = 0
            LEFT JOIN controle_topico c
                ON c.topico_id = t.id
            ORDER BY
                d.nome COLLATE NOCASE,
                t.nome COLLATE NOCASE
            """,
            (concurso_id, concurso_id)
        ).fetchall()

    pesos_percentuais = _pesos_topicos_adaptativa_v2()
    pesos = {chave: valor / 100.0 for chave, valor in pesos_percentuais.items()}
    config_espacamento_fila = _carregar_configuracao_espacamento_fila()

    rotulos_motivo = {
        "dominio": "domínio frágil",
        "erros": "erros abertos ou recuperação",
        "evidencia": "evidência insuficiente",
        "variedade": "variedade insuficiente",
        "estabilidade": "instabilidade recente",
        "recencia": "retenção / recência",
        "urgencia": "revisão vencida ou próxima",
        "importancia": "importância do tópico",
    }

    resultados = []

    for linha in linhas:
        topico_id = int(linha[0])
        disciplina_atual_id = int(linha[1])

        if disciplina_id is not None and disciplina_atual_id != disciplina_id:
            continue
        if topicos_ids_set is not None and topico_id not in topicos_ids_set:
            continue

        dominio = indices.get(topico_id)
        if dominio is None:
            continue

        if questoes_por_topico_tipo is not None:
            quantidade_questoes = int(
                questoes_por_topico_tipo.get(topico_id, 0)
            )
        elif questoes_por_topico_capitulo is not None:
            quantidade_questoes = int(
                questoes_por_topico_capitulo.get(topico_id, 0)
            )
        else:
            quantidade_questoes = int(dominio.get("questoes_ativas", 0) or 0)
        if quantidade_questoes <= 0:
            continue

        score_dominio = float(dominio.get("score", 0.0) or 0.0)
        baixo_dominio = max(0.0, min(100.0, 100.0 - score_dominio))

        controle_erros = float(dominio.get("controle_erros", 100.0) or 0.0)
        criticas = int(dominio.get("criticas", 0) or 0)
        recorrentes = int(dominio.get("recorrentes", 0) or 0)
        recuperacao = int(dominio.get("recuperacao", 0) or 0)
        recuperadas = int(dominio.get("recuperadas", 0) or 0)

        score_erros = max(
            max(0.0, min(100.0, 100.0 - controle_erros)),
            min(100.0, criticas * 45.0 + recorrentes * 28.0 + recuperacao * 12.0)
        )

        evidencia = float(dominio.get("evidencia", 0.0) or 0.0)
        score_evidencia = max(0.0, min(100.0, 100.0 - evidencia))

        variedade = float(dominio.get("variedade", 0.0) or 0.0)
        score_variedade = max(0.0, min(100.0, 100.0 - variedade))

        tentativas_historicas = int(dominio.get("tentativas_historicas", 0) or 0)
        estabilidade = float(dominio.get("estabilidade", 0.0) or 0.0)
        fator_temporal = min(1.0, tentativas_historicas / 12.0)
        score_estabilidade = max(
            0.0,
            min(100.0, (100.0 - estabilidade) * fator_temporal)
        )

        recencia = float(dominio.get("recencia", 0.0) or 0.0)
        if tentativas_historicas <= 0:
            score_recencia = 45.0
        else:
            score_recencia = max(0.0, min(100.0, 100.0 - recencia))

        urgencia, motivo_urgencia = _score_urgencia_sessao_adaptativa(
            linha[5], linha[6]
        )

        importancia = max(1, min(5, int(linha[4] or 3)))
        score_importancia = (importancia - 1) / 4.0 * 100.0

        fila_v3 = _calcular_score_fila_inteligente_v3(
            dominio=dominio,
            importancia=importancia,
            proxima_revisao=linha[5],
            revisoes_totais=int(linha[6] or 0),
            score_erros=score_erros,
            config_espacamento=config_espacamento_fila,
        )

        componentes = {
            "dominio": baixo_dominio,
            "erros": score_erros,
            "evidencia": score_evidencia,
            "variedade": score_variedade,
            "estabilidade": score_estabilidade,
            "recencia": score_recencia,
            "urgencia": urgencia,
            "importancia": score_importancia,
        }

        contribuicoes = {
            chave: componentes[chave] * pesos[chave]
            for chave in pesos
        }
        score = sum(contribuicoes.values())

        motivo_principal_chave = max(
            contribuicoes,
            key=lambda chave: (contribuicoes[chave], pesos[chave])
        )

        motivos_detalhados = []
        qualidade_evidencia = str(dominio.get("qualidade_evidencia", "Sem evidência"))

        if score_dominio < 70.0:
            motivos_detalhados.append(f"domínio {score_dominio:.0f}/100")
        if criticas > 0 or recorrentes > 0 or recuperacao > 0:
            motivos_detalhados.append(
                f"erros: {criticas} crítica(s), {recorrentes} recorrente(s), "
                f"{recuperacao} em recuperação"
            )
        if evidencia < 55.0:
            motivos_detalhados.append(
                f"evidência {evidencia:.0f}/100 ({qualidade_evidencia.lower()})"
            )
        if variedade < 55.0:
            motivos_detalhados.append(f"variedade {variedade:.0f}/100")
        if tentativas_historicas >= 5 and estabilidade < 55.0:
            motivos_detalhados.append(f"estabilidade {estabilidade:.0f}/100")
        if tentativas_historicas > 0 and recencia < 60.0:
            dias = dominio.get("dias_desde_ultima")
            if dias is not None:
                motivos_detalhados.append(f"última prática há {int(dias)} dia(s)")
        if urgencia >= 76.0:
            motivos_detalhados.append(motivo_urgencia)
        if importancia >= 4:
            motivos_detalhados.append(f"importância {importancia}/5")
        if recuperadas > 0:
            motivos_detalhados.append(f"{recuperadas} erro(s) já recuperado(s)")

        if not motivos_detalhados:
            motivos_detalhados.append(rotulos_motivo[motivo_principal_chave])

        resultados.append({
            "versao_selecao": "adaptativa_v2",
            "topico_id": topico_id,
            "disciplina_id": disciplina_atual_id,
            "disciplina": linha[2],
            "topico": linha[3],
            "importancia": importancia,
            "proxima_revisao": linha[5],
            "revisoes_totais": int(linha[6] or 0),
            "questoes_disponiveis": quantidade_questoes,
            "dominio": score_dominio,
            "desempenho": round(float(dominio.get("desempenho", 0.0) or 0.0), 1),
            "desempenho_base": round(float(dominio.get("desempenho_base", 0.0) or 0.0), 1),
            "desempenho_recente": round(float(dominio.get("desempenho_recente", 0.0) or 0.0), 1),
            "ultima_resposta": dominio.get("ultima_resposta"),
            "nivel_dominio": dominio.get("nivel", "Sem evidência"),
            "qualidade_evidencia": qualidade_evidencia,
            "evidencia": round(evidencia, 1),
            "variedade": round(variedade, 1),
            "estabilidade": round(estabilidade, 1),
            "recencia": round(recencia, 1),
            "controle_erros": round(controle_erros, 1),
            "cobertura": round(float(dominio.get("cobertura", 0.0) or 0.0), 1),
            "tentativas_historicas": tentativas_historicas,
            "questoes_unicas": int(dominio.get("questoes_unicas", 0) or 0),
            "dias_ativos_historicos": int(dominio.get("dias_ativos_historicos", 0) or 0),
            "dias_desde_ultima": dominio.get("dias_desde_ultima"),
            "taxa_duvida": float(dominio.get("taxa_duvida", 0.0) or 0.0),
            "criticas": criticas,
            "recorrentes": recorrentes,
            "recuperacao": recuperacao,
            "recuperadas": recuperadas,
            "baixo_dominio": round(baixo_dominio, 1),
            "urgencia": round(urgencia, 1),
            "score_importancia": round(score_importancia, 1),
            "score_erros": round(score_erros, 1),
            "score_evidencia": round(score_evidencia, 1),
            "score_variedade": round(score_variedade, 1),
            "score_estabilidade": round(score_estabilidade, 1),
            "score_recencia": round(score_recencia, 1),
            # A Fila Inteligente V3 passa a ser a prioridade canônica usada
            # pelos consumidores atuais; o score adaptativo V2 é preservado
            # para auditoria e compatibilidade histórica.
            "versao_fila": "fila_inteligente_v3",
            "score_adaptativo_v2": round(score, 1),
            "score_fila": float(fila_v3["score"]),
            "nivel_fila": fila_v3["nivel"],
            "motivo_fila": fila_v3["motivo_principal"],
            "motivo_fila_chave": fila_v3["motivo_principal_chave"],
            "componentes_fila": fila_v3["componentes"],
            "contribuicoes_fila": fila_v3["contribuicoes"],
            "pesos_fila": fila_v3["pesos"],
            "detalhes_fila": fila_v3["detalhes"],
            "score_adaptativo": float(fila_v3["score"]),
            "motivo_principal_chave": fila_v3["motivo_principal_chave"],
            "motivo_principal": fila_v3["motivo_principal"],
            "motivo_urgencia": motivo_urgencia,
            "motivo_detalhado": " • ".join(motivos_detalhados),
            "componentes": componentes,
            "contribuicoes": contribuicoes,
            "pesos_adaptativos": pesos_percentuais,
            "comparacao_nucleo_estatistico": {
                "mastery_score": (
                    metricas_nucleo_fila[topico_id].value("mastery_score")
                    if topico_id in metricas_nucleo_fila else None
                ),
                "legacy_domain_v2": score_dominio,
                "accuracy_rate": (
                    metricas_nucleo_fila[topico_id].value("accuracy_rate")
                    if topico_id in metricas_nucleo_fila else None
                ),
                "question_coverage_rate": (
                    metricas_nucleo_fila[topico_id].value("question_coverage_rate")
                    if topico_id in metricas_nucleo_fila else None
                ),
                "recent_performance_rate": (
                    metricas_nucleo_fila[topico_id].value("recent_performance_rate")
                    if topico_id in metricas_nucleo_fila else None
                ),
                "evidence_level": (
                    metricas_nucleo_fila[topico_id].value("evidence_level")
                    if topico_id in metricas_nucleo_fila else "insufficient"
                ),
                "used_for_queue_order": False,
            },
        })

    resultados.sort(
        key=lambda item: (
            -item["score_fila"],
            -item["importancia"],
            item["disciplina"].lower(),
            item["topico"].lower(),
        )
    )
    for posicao, item in enumerate(resultados, 1):
        item["posicao_fila"] = posicao

    comparacao_sombra = compare_shadow_queue(
        resultados,
        metricas_nucleo_fila,
        decline_moderate=config_espacamento_fila["limite_moderada"],
        decline_strong=config_espacamento_fila["limite_forte"],
    )
    comparacao_por_topico = {
        int(item["topico_id"]): item
        for item in comparacao_sombra["comparisons"]
    }
    for item in resultados:
        item["comparacao_fila_sombra"] = comparacao_por_topico[
            int(item["topico_id"])
        ]
    return resultados


def obter_snapshot_paridade_fila(
    concurso_id=None,
    disciplina_id=None,
    topicos_ids=None,
):
    """Retorna telemetria reprodutível sem gravar sessão ou alterar decisão."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    topicos_ids = (
        [int(topico_id) for topico_id in topicos_ids]
        if topicos_ids is not None
        else None
    )
    fila = obter_prioridades_sessao_adaptativa(
        concurso_id,
        disciplina_id=disciplina_id,
        topicos_ids=topicos_ids,
    )
    comparacoes = [
        dict(item["comparacao_fila_sombra"])
        for item in fila
    ]
    candidatos = sorted(
        comparacoes,
        key=lambda item: int(item["candidate_position"]),
    )
    candidatos_elegiveis = sorted(
        comparacoes,
        key=lambda item: int(item["eligible_candidate_position"]),
    )
    total = len(comparacoes)
    deslocamentos = [abs(int(item["position_delta"])) for item in comparacoes]
    iguais = sum(1 for item in comparacoes if int(item["position_delta"]) == 0)

    def top_n(limite):
        efetivo = min(int(limite), total)
        ativos = [int(item["topico_id"]) for item in comparacoes[:efetivo]]
        sombra = [int(item["topico_id"]) for item in candidatos[:efetivo]]
        intersecao = len(set(ativos) & set(sombra))
        return {
            "requested_n": int(limite),
            "effective_n": efetivo,
            "active": ativos,
            "candidate": sombra,
            "intersection_count": intersecao,
            "intersection_rate": (
                round(100.0 * intersecao / efetivo, 1)
                if efetivo
                else None
            ),
        }

    subidas = sorted(
        comparacoes,
        key=lambda item: int(item["position_delta"]),
        reverse=True,
    )
    quedas = sorted(
        comparacoes,
        key=lambda item: int(item["position_delta"]),
    )
    resumo = {
        "topics_evaluated": total,
        "same_position_count": iguais,
        "same_position_rate": round(100.0 * iguais / total, 1) if total else None,
        "mean_absolute_position_delta": (
            round(sum(deslocamentos) / total, 3)
            if total
            else None
        ),
        "largest_rise": subidas[0] if subidas else None,
        "largest_fall": quedas[0] if quedas else None,
        "top_1": top_n(1),
        "top_3": top_n(3),
        "top_5": top_n(5),
        "top_10": top_n(10),
        "fallback_topic_count": sum(
            1 for item in comparacoes if item.get("fallbacks")
        ),
        "fallback_component_count": sum(
            len(item.get("fallbacks") or [])
            for item in comparacoes
        ),
    }
    return {
        "snapshot_type": "queue_shadow_parity",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "concurso_id": concurso_id,
        "filters": {
            "disciplina_id": disciplina_id,
            "topicos_ids": sorted(int(item) for item in topicos_ids)
            if topicos_ids is not None
            else None,
        },
        "active_queue_version": ACTIVE_QUEUE_VERSION,
        "candidate_queue_version": SHADOW_QUEUE_VERSION,
        "eligible_candidate_queue_version": ELIGIBLE_QUEUE_VERSION,
        "metric_version": "1",
        "used_for_queue_order": False,
        "topics_evaluated": total,
        "active_order": [
            {
                "position": int(item["active_position"]),
                "topico_id": int(item["topico_id"]),
                "score": float(item["active_score"]),
            }
            for item in comparacoes
        ],
        "candidate_order": [
            {
                "position": int(item["candidate_position"]),
                "topico_id": int(item["topico_id"]),
                "score": float(item["candidate_score"]),
            }
            for item in candidatos
        ],
        "eligible_candidate_order": [
            {
                "position": int(item["eligible_candidate_position"]),
                "topico_id": int(item["topico_id"]),
                "score": float(item["eligible_candidate_score"]),
            }
            for item in candidatos_elegiveis
        ],
        "summary": resumo,
        "comparisons": comparacoes,
    }


def salvar_snapshot_paridade_fila(
    caminho,
    concurso_id=None,
    disciplina_id=None,
    topicos_ids=None,
    registrar_telemetria=True,
    evento_origem="technical_snapshot",
):
    """Persiste somente quando chamado explicitamente; nunca pela fila ativa."""
    destino = Path(caminho)
    snapshot = obter_snapshot_paridade_fila(
        concurso_id,
        disciplina_id=disciplina_id,
        topicos_ids=topicos_ids,
    )
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    telemetria = None
    if registrar_telemetria:
        telemetria = registrar_observacao_fila_sombra_segura(
            evento_origem,
            concurso_id=snapshot["concurso_id"],
            snapshot=snapshot,
        )
    return {
        "caminho": destino,
        "snapshot": snapshot,
        "telemetria": telemetria,
    }


def registrar_observacao_fila_sombra(
    evento_origem,
    concurso_id=None,
    snapshot=None,
    janela_deduplicacao_minutos=10,
):
    """Persiste uma observacao significativa sem qualquer efeito academico."""

    evento_origem = str(evento_origem or "").strip().lower()
    if evento_origem not in SIGNIFICANT_SHADOW_EVENTS:
        raise ValueError(f"Evento sombra nao significativo: {evento_origem}")
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    snapshot = dict(
        snapshot
        or obter_snapshot_paridade_fila(concurso_id)
    )
    if int(snapshot.get("concurso_id") or 0) != concurso_id:
        raise ValueError("Snapshot pertence a outro concurso")
    if bool(snapshot.get("used_for_queue_order")):
        raise ValueError("Telemetria sombra nao admite uso na ordem ativa")

    safety = summarize_snapshot_safety(snapshot)
    summary = dict(snapshot.get("summary") or {})
    signature = observation_signature(snapshot, evento_origem)
    window_minutes = max(1, int(janela_deduplicacao_minutos or 10))
    window_modifier = f"-{window_minutes} minutes"

    with conectar() as connection:
        duplicate = connection.execute(
            """
            SELECT id
            FROM fila_shadow_execucoes
            WHERE concurso_id = ?
              AND evento_origem = ?
              AND assinatura = ?
              AND criada_em >= datetime('now', 'localtime', ?)
            ORDER BY id DESC
            LIMIT 1
            """,
            (concurso_id, evento_origem, signature, window_modifier),
        ).fetchone()
        if duplicate is not None:
            return {
                "gravada": False,
                "deduplicada": True,
                "execucao_id": int(duplicate[0]),
                "assinatura": signature,
                "used_for_queue_order": False,
            }

        top1 = dict(summary.get("top_1") or {})
        top3 = dict(summary.get("top_3") or {})
        top5 = dict(summary.get("top_5") or {})
        cursor = connection.execute(
            """
            INSERT INTO fila_shadow_execucoes (
                concurso_id, evento_origem, assinatura,
                active_queue_version, candidate_queue_version, metric_version,
                topics_evaluated, same_position_rate, top1_match,
                top3_intersection_rate, top5_intersection_rate,
                mean_absolute_position_delta, expected_divergence_count,
                unexpected_divergence_count, unexpected_top3_count,
                fallback_component_count, moderate_high_topic_count,
                temporal_protection_violation_count,
                ineligible_topic_violation_count, used_for_queue_order
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                concurso_id,
                evento_origem,
                signature,
                str(snapshot.get("active_queue_version") or ACTIVE_QUEUE_VERSION),
                str(snapshot.get("candidate_queue_version") or SHADOW_QUEUE_VERSION),
                str(snapshot.get("metric_version") or "1"),
                int(snapshot.get("topics_evaluated") or 0),
                summary.get("same_position_rate"),
                1 if float(top1.get("intersection_rate") or 0.0) == 100.0 else 0,
                top3.get("intersection_rate"),
                top5.get("intersection_rate"),
                summary.get("mean_absolute_position_delta"),
                int(safety["expected_divergence_count"]),
                int(safety["unexpected_divergence_count"]),
                int(safety["unexpected_top3_count"]),
                int(summary.get("fallback_component_count") or 0),
                int(safety["moderate_high_topic_count"]),
                int(safety["temporal_protection_violation_count"]),
                int(safety["ineligible_topic_violation_count"]),
            ),
        )
        execution_id = int(cursor.lastrowid)

        for comparison in snapshot.get("comparisons") or []:
            differences = list(comparison.get("relevant_differences") or [])
            unexpected = [
                item for item in differences
                if not bool(item.get("expected"))
            ]
            principal = differences[0].get("classification") if differences else None
            connection.execute(
                """
                INSERT INTO fila_shadow_itens (
                    execucao_id, topico_id, active_position,
                    candidate_position, eligible_candidate_position,
                    active_score, candidate_score, eligible_candidate_score,
                    evidence_level, fallback_count, unexpected_divergence,
                    principal_difference, active_main_reason,
                    candidate_main_reason, used_for_queue_order
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    execution_id,
                    int(comparison["topico_id"]),
                    int(comparison["active_position"]),
                    int(comparison["candidate_position"]),
                    int(comparison["eligible_candidate_position"]),
                    float(comparison["active_score"]),
                    float(comparison["candidate_score"]),
                    float(comparison["eligible_candidate_score"]),
                    str(comparison.get("evidence_level") or "unavailable"),
                    len(comparison.get("fallbacks") or []),
                    1 if unexpected else 0,
                    principal,
                    comparison.get("active_main_reason"),
                    comparison.get("candidate_main_reason"),
                ),
            )
            for fallback in comparison.get("fallbacks") or []:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO fila_shadow_fallbacks (
                        execucao_id, topico_id, componente, motivo
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        execution_id,
                        int(comparison["topico_id"]),
                        str(fallback.get("component") or "unknown"),
                        str(fallback.get("reason") or "unknown"),
                    ),
                )

    return {
        "gravada": True,
        "deduplicada": False,
        "execucao_id": execution_id,
        "assinatura": signature,
        "used_for_queue_order": False,
    }


def registrar_observacao_fila_sombra_segura(*args, **kwargs):
    """Falha fechada para telemetria e aberta para o fluxo de estudo V3."""

    try:
        return registrar_observacao_fila_sombra(*args, **kwargs)
    except Exception as error:
        LOGGER.exception("Falha ao registrar telemetria da fila sombra")
        return {
            "gravada": False,
            "deduplicada": False,
            "erro": str(error),
            "used_for_queue_order": False,
        }


def obter_sumario_observacao_fila_sombra(concurso_id=None, thresholds=None):
    """Agrega telemetria sombra e calcula o gate sem ativar a candidata."""

    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    with conectar() as connection:
        execution = connection.execute(
            """
            SELECT COUNT(*), MIN(criada_em), MAX(criada_em),
                   COUNT(DISTINCT SUBSTR(criada_em, 1, 10)),
                   COALESCE(AVG(same_position_rate), 0),
                   COALESCE(AVG(top1_match) * 100.0, 0),
                   COALESCE(AVG(top3_intersection_rate), 0),
                   COALESCE(AVG(top5_intersection_rate), 0),
                   COALESCE(SUM(expected_divergence_count), 0),
                   COALESCE(SUM(unexpected_divergence_count), 0),
                   COALESCE(SUM(unexpected_top3_count), 0),
                   COALESCE(SUM(fallback_component_count), 0),
                   COALESCE(SUM(temporal_protection_violation_count), 0),
                   COALESCE(SUM(ineligible_topic_violation_count), 0),
                   MAX(metric_version)
            FROM fila_shadow_execucoes
            WHERE concurso_id = ?
            """,
            (concurso_id,),
        ).fetchone()
        item_summary = connection.execute(
            """
            SELECT COUNT(DISTINCT i.topico_id),
                   SUM(CASE WHEN i.evidence_level IN ('moderate', 'high') THEN 1 ELSE 0 END),
                   SUM(CASE WHEN i.active_position = i.candidate_position THEN 1 ELSE 0 END),
                   COUNT(*)
            FROM fila_shadow_itens i
            JOIN fila_shadow_execucoes e ON e.id = i.execucao_id
            WHERE e.concurso_id = ?
            """,
            (concurso_id,),
        ).fetchone()
        evidence_rows = connection.execute(
            """
            SELECT i.evidence_level, COUNT(*)
            FROM fila_shadow_itens i
            JOIN fila_shadow_execucoes e ON e.id = i.execucao_id
            WHERE e.concurso_id = ?
            GROUP BY i.evidence_level
            """,
            (concurso_id,),
        ).fetchall()
        fallback_rows = connection.execute(
            """
            SELECT f.motivo, COUNT(*)
            FROM fila_shadow_fallbacks f
            JOIN fila_shadow_execucoes e ON e.id = f.execucao_id
            WHERE e.concurso_id = ?
            GROUP BY f.motivo
            ORDER BY COUNT(*) DESC, f.motivo
            """,
            (concurso_id,),
        ).fetchall()
        review_lineage = connection.execute(
            """
            SELECT
                SUM(CASE WHEN concurso_id IS NOT NULL THEN 1 ELSE 0 END),
                SUM(CASE WHEN concurso_id IS NULL THEN 1 ELSE 0 END),
                SUM(CASE WHEN sessao_questoes_id IS NOT NULL
                              AND concurso_id IS NULL
                              AND id > COALESCE((
                                  SELECT CAST(valor AS INTEGER)
                                  FROM configuracoes
                                  WHERE chave = 'revisoes_linhagem_base_max_id'
                              ), 0)
                         THEN 1 ELSE 0 END)
            FROM revisoes
            """,
        ).fetchone()
        review_lineage_mismatch = connection.execute(
            """
            SELECT COUNT(DISTINCT r.id)
            FROM revisoes r
            JOIN tentativas_questoes tq ON tq.revisao_id = r.id
            WHERE r.concurso_id IS NOT NULL
              AND tq.concurso_id IS NOT NULL
              AND r.concurso_id <> tq.concurso_id
            """,
        ).fetchone()[0]

    total_items = int(item_summary[3] or 0)
    same_items = int(item_summary[2] or 0)
    summary = {
        "concurso_id": concurso_id,
        "observation_count": int(execution[0] or 0),
        "period_start": execution[1],
        "period_end": execution[2],
        "distinct_days": int(execution[3] or 0),
        "distinct_topics": int(item_summary[0] or 0),
        "moderate_high_item_observations": int(item_summary[1] or 0),
        "same_position_rate": (
            round(100.0 * same_items / total_items, 1)
            if total_items
            else None
        ),
        "top1_match_rate": round(float(execution[5] or 0.0), 1),
        "top3_intersection_rate": round(float(execution[6] or 0.0), 1),
        "top5_intersection_rate": round(float(execution[7] or 0.0), 1),
        "expected_divergence_count": int(execution[8] or 0),
        "unexpected_divergence_count": int(execution[9] or 0),
        "unexpected_top3_count": int(execution[10] or 0),
        "fallback_component_count": int(execution[11] or 0),
        "temporal_protection_violation_count": int(execution[12] or 0),
        "ineligible_topic_violation_count": int(execution[13] or 0),
        "metric_version": str(execution[14] or "1"),
        "evidence_distribution": {
            str(level): int(count)
            for level, count in evidence_rows
        },
        "fallbacks_by_type": {
            str(reason): int(count)
            for reason, count in fallback_rows
        },
        "reviews_with_lineage": int(review_lineage[0] or 0),
        "legacy_reviews_without_lineage": int(review_lineage[1] or 0),
        "known_context_without_lineage_count": int(review_lineage[2] or 0),
        "review_lineage_mismatch_count": int(review_lineage_mismatch or 0),
        "used_for_queue_order": False,
    }
    summary["readiness_gate"] = evaluate_queue_activation_readiness(
        summary,
        thresholds=thresholds,
    )
    return summary

def planejar_sessao_adaptativa_global(
    concurso_id=None,
    quantidade=30,
    disciplina_id=None,
    topicos_ids=None,
    capitulos_ids=None,
    tipo_questao=None
):
    """
    Distribui o objetivo da sessão entre os tópicos mais estratégicos.

    A V2 mantém uma base mínima por tópico quando a quantidade permite,
    porque isso produz evidência útil sem fragmentar demais a sessão. A ordem
    dos tópicos já vem do ranking estratégico baseado no Domínio V2.
    """

    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    concurso_id = int(
        concurso_id
    )

    prioridades = obter_prioridades_sessao_adaptativa(
        concurso_id,
        disciplina_id=disciplina_id,
        topicos_ids=topicos_ids,
        capitulos_ids=capitulos_ids,
        tipo_questao=tipo_questao
    )

    total_disponivel = sum(
        int(
            item[
                "questoes_disponiveis"
            ]
        )
        for item in prioridades
    )

    quantidade_solicitada = max(
        1,
        int(
            quantidade
            or 1
        )
    )

    quantidade_alvo = min(
        quantidade_solicitada,
        total_disponivel
    )

    if (
        quantidade_alvo <= 0
        or not prioridades
    ):
        return {
            "concurso_id": concurso_id,
            "quantidade_solicitada": (
                quantidade_solicitada
            ),
            "quantidade": 0,
            "total_disponivel": (
                total_disponivel
            ),
            "prioridades": prioridades,
            "alocacoes": [],
            "resumo_motivos": {},
            "topicos_utilizados": 0,
            "tempo_estimado_minutos": 0,
            "versao_selecao": "adaptativa_v2",
            "pesos": _pesos_topicos_adaptativa_v2(),
        }

    # Aproximadamente um tópico para cada 7 questões, com teto de 6.
    # Isso evita sessões excessivamente fragmentadas e ajuda a atingir o
    # mínimo de evidência usado pela integração automática de revisões.
    max_topicos = max(
        1,
        min(
            6,
            int(
                math.ceil(
                    quantidade_alvo
                    / 7.0
                )
            ),
            len(
                prioridades
            ),
        )
    )

    candidatos = list(
        prioridades[
            :max_topicos
        ]
    )

    capacidade_candidatos = sum(
        int(
            item[
                "questoes_disponiveis"
            ]
        )
        for item in candidatos
    )

    proximo_indice = len(
        candidatos
    )

    while (
        capacidade_candidatos < quantidade_alvo
        and proximo_indice < len(
            prioridades
        )
    ):
        proximo = prioridades[
            proximo_indice
        ]
        candidatos.append(
            proximo
        )
        capacidade_candidatos += int(
            proximo[
                "questoes_disponiveis"
            ]
        )
        proximo_indice += 1

    alocacoes = {
        item[
            "topico_id"
        ]: 0
        for item in candidatos
    }

    disponivel = {
        item[
            "topico_id"
        ]: int(
            item[
                "questoes_disponiveis"
            ]
        )
        for item in candidatos
    }

    restante = quantidade_alvo

    # Base conservadora: quando houver espaço, tenta colocar até 5 questões
    # em cada tópico escolhido.
    base_por_topico = (
        5
        if quantidade_alvo >= 5
        else 1
    )

    for item in candidatos:
        if restante <= 0:
            break

        topico_id = item[
            "topico_id"
        ]

        minimo = min(
            base_por_topico,
            disponivel[
                topico_id
            ],
            restante
        )

        alocacoes[
            topico_id
        ] += minimo

        disponivel[
            topico_id
        ] -= minimo

        restante -= minimo

    # Limite de concentração inicial. Se não houver capacidade suficiente
    # nos outros tópicos, uma segunda passagem relaxa esse limite.
    if len(
        candidatos
    ) >= 3:
        limite_concentracao = max(
            base_por_topico,
            int(
                math.ceil(
                    quantidade_alvo
                    * 0.40
                )
            )
        )
    elif len(
        candidatos
    ) == 2:
        limite_concentracao = max(
            base_por_topico,
            int(
                math.ceil(
                    quantidade_alvo
                    * 0.65
                )
            )
        )
    else:
        limite_concentracao = (
            quantidade_alvo
        )

    pesos_topicos = {
        item[
            "topico_id"
        ]: max(
            5.0,
            float(
                item[
                    "score_adaptativo"
                ]
            )
        )
        for item in candidatos
    }

    soma_pesos = sum(
        pesos_topicos.values()
    ) or 1.0

    def escolher_topico(
        respeitar_limite
    ):
        elegiveis = []

        for item in candidatos:
            topico_id = item[
                "topico_id"
            ]

            if disponivel[
                topico_id
            ] <= 0:
                continue

            if (
                respeitar_limite
                and alocacoes[
                    topico_id
                ] >= limite_concentracao
            ):
                continue

            alvo_teorico = (
                quantidade_alvo
                * pesos_topicos[
                    topico_id
                ]
                / soma_pesos
            )

            deficit = (
                alvo_teorico
                - alocacoes[
                    topico_id
                ]
            )

            elegiveis.append(
                (
                    deficit,
                    item[
                        "score_adaptativo"
                    ],
                    item[
                        "importancia"
                    ],
                    -alocacoes[
                        topico_id
                    ],
                    item
                )
            )

        if not elegiveis:
            return None

        elegiveis.sort(
            key=lambda item: (
                -item[0],
                -item[1],
                -item[2],
                -item[3],
                item[4][
                    "disciplina"
                ].lower(),
                item[4][
                    "topico"
                ].lower(),
            )
        )

        return elegiveis[0][4]

    while restante > 0:
        escolhido = escolher_topico(
            True
        )

        if escolhido is None:
            escolhido = escolher_topico(
                False
            )

        if escolhido is None:
            break

        topico_id = escolhido[
            "topico_id"
        ]

        alocacoes[
            topico_id
        ] += 1
        disponivel[
            topico_id
        ] -= 1
        restante -= 1

    alocacoes_lista = []

    resumo_motivos = {}

    for item in candidatos:
        quantidade_topico = (
            alocacoes[
                item[
                    "topico_id"
                ]
            ]
        )

        if quantidade_topico <= 0:
            continue

        registro = {
            **item,
            "quantidade": (
                quantidade_topico
            ),
        }

        alocacoes_lista.append(
            registro
        )

        motivo = item[
            "motivo_principal"
        ]

        resumo_motivos[
            motivo
        ] = (
            resumo_motivos.get(
                motivo,
                0
            )
            + quantidade_topico
        )

    alocacoes_lista.sort(
        key=lambda item: (
            -item[
                "score_adaptativo"
            ],
            -item[
                "quantidade"
            ],
            item[
                "disciplina"
            ].lower(),
            item[
                "topico"
            ].lower(),
        )
    )

    quantidade_final = sum(
        item[
            "quantidade"
        ]
        for item in alocacoes_lista
    )

    return {
        "concurso_id": concurso_id,
        "quantidade_solicitada": (
            quantidade_solicitada
        ),
        "quantidade": quantidade_final,
        "total_disponivel": (
            total_disponivel
        ),
        "prioridades": prioridades,
        "alocacoes": (
            alocacoes_lista
        ),
        "resumo_motivos": (
            resumo_motivos
        ),
        "topicos_utilizados": len(
            alocacoes_lista
        ),
        # Estimativa simples V1: aproximadamente 75 s por questão.
        "tempo_estimado_minutos": int(
            math.ceil(
                quantidade_final
                * 1.25
            )
        ),
        "versao_selecao": "adaptativa_v2",
        "pesos": _pesos_topicos_adaptativa_v2(),
    }



def selecionar_questoes_adaptativas_v2(
    concurso_id,
    topico_id,
    quantidade,
    indice_topico=None,
    capitulos_ids=None,
    tipo_questao=None
):
    """Seleciona as questões de um tópico com composição dinâmica V2."""
    perfil = obter_perfil_selecao_inteligente_questoes(
        concurso_id,
        topico_id=topico_id,
        capitulos_ids=capitulos_ids,
        tipo_questao=tipo_questao
    )

    quantidade = max(1, int(quantidade or 1))
    quantidade = min(quantidade, int(perfil.get("total_disponivel", 0) or 0))

    if indice_topico is None:
        indice_topico = obter_indice_dominio_topico(topico_id, concurso_id)

    pesos, estrategia = _pesos_categorias_adaptativas_v2(indice_topico)

    # Quando o tópico já atingiu domínio alto, muda a função do motor: em vez
    # de ampliar a cobertura, ele tenta localizar e testar fragilidades residuais
    # por microtema. A fila normal continua como fallback e completa qualquer
    # quantidade não atendida pelo refinamento.
    with conectar() as conexao:
        refinamento = microtemas_engine.selecionar_refinamento(
            conexao,
            int(concurso_id),
            int(topico_id),
            indice_topico.get("score"),
            quantidade=quantidade,
        )

    if quantidade <= 0:
        return {
            **perfil,
            "fila": [],
            "composicao": {},
            "modo": "Treino adaptativo",
            "versao_selecao": "adaptativa_v2",
            "estrategia_v2": estrategia,
            "pesos_categorias": pesos,
        }

    buckets = {}
    for item in perfil["questoes"]:
        buckets.setdefault(item["categoria_inteligente"], []).append(item)

    for categoria in list(buckets):
        buckets[categoria] = _ordenar_bucket_inteligente(categoria, buckets[categoria])

    selecionadas = []
    usados = set()
    contagem = {}

    perfil_por_id = {int(item["id"]): item for item in perfil["questoes"]}
    for alvo in refinamento.get("fila", []):
        if len(selecionadas) >= quantidade:
            break
        base = perfil_por_id.get(int(alvo["id"]))
        if base is None or int(base["id"]) in usados:
            continue
        usados.add(int(base["id"]))
        selecionadas.append({
            **base,
            "categoria_inteligente": "refino_microtema",
            "categoria_rotulo": "Refinamento de microtema",
            "versao_selecao_adaptativa": "adaptativa_v2_microtemas",
            "estrategia_questoes_v2": "Refinamento de pontos fracos",
            "peso_categoria_adaptativo": 100.0,
            "motivo_inteligente": alvo.get(
                "motivo_inteligente",
                "Refinamento de microtema frágil.",
            ),
            "score_inteligente": round(float(alvo.get("score_refino", 0.0)), 1),
            "microtemas_alvo": list(alvo.get("microtemas_alvo") or []),
            "refino_microtemas": True,
        })
        contagem["refino_microtema"] = contagem.get("refino_microtema", 0) + 1
    categorias_ordenadas = [
        "recorrente", "recuperacao", "erro", "inedita", "controle", "dominada"
    ]

    motivos_categoria = {
        "inedita": "Questão inédita para ampliar variedade e evidência.",
        "recorrente": "Erro recorrente priorizado para corrigir fragilidade aberta.",
        "recuperacao": "Questão em recuperação para confirmar retenção após erro.",
        "erro": "Erro anterior selecionado para verificar correção do conceito.",
        "controle": "Questão de controle para medir estabilidade e retenção.",
        "dominada": "Amostra de retenção em conteúdo previamente dominado.",
    }

    while len(selecionadas) < quantidade:
        disponiveis = [categoria for categoria in categorias_ordenadas if buckets.get(categoria)]
        if not disponiveis:
            break

        melhor_categoria = max(
            disponiveis,
            key=lambda categoria: (
                pesos.get(categoria, 0.0) * quantidade - contagem.get(categoria, 0),
                pesos.get(categoria, 0.0),
                -categorias_ordenadas.index(categoria),
            )
        )

        item = buckets[melhor_categoria].pop(0)
        if item["id"] in usados:
            continue
        usados.add(item["id"])

        selecionadas.append({
            **item,
            "versao_selecao_adaptativa": "adaptativa_v2",
            "estrategia_questoes_v2": estrategia,
            "peso_categoria_adaptativo": round(100.0 * pesos.get(melhor_categoria, 0.0), 1),
            "motivo_inteligente": motivos_categoria[melhor_categoria],
            "score_inteligente": round(float(item["prioridade_base"]), 1),
        })
        contagem[melhor_categoria] = contagem.get(melhor_categoria, 0) + 1

    composicao = {}
    for item in selecionadas:
        rotulo = item["categoria_rotulo"]
        composicao[rotulo] = composicao.get(rotulo, 0) + 1

    return {
        **perfil,
        "fila": selecionadas,
        "composicao": composicao,
        "modo": (
            "Refinamento de pontos fracos"
            if contagem.get("refino_microtema", 0) > 0
            else "Treino adaptativo"
        ),
        "versao_selecao": (
            "adaptativa_v2_microtemas"
            if contagem.get("refino_microtema", 0) > 0
            else "adaptativa_v2"
        ),
        "estrategia_v2": (
            "Refinamento de pontos fracos"
            if contagem.get("refino_microtema", 0) > 0
            else estrategia
        ),
        "pesos_categorias": pesos,
        "refinamento_microtemas": refinamento,
    }

def selecionar_sessao_adaptativa_global(
    concurso_id=None,
    quantidade=30,
    disciplina_id=None,
    topicos_ids=None,
    capitulos_ids=None,
    tipo_questao=None
):
    """
    Constrói a fila final da Seleção Adaptativa V2.

    Nível 1: prioriza tópicos pelos oito sinais estratégicos da V2.
    Nível 2: dentro de cada tópico, muda dinamicamente a mistura entre
    inéditas, erros recorrentes, recuperação, controle e retenção.
    """
    plano = planejar_sessao_adaptativa_global(
        concurso_id,
        quantidade=quantidade,
        disciplina_id=disciplina_id,
        topicos_ids=topicos_ids,
        capitulos_ids=capitulos_ids,
        tipo_questao=tipo_questao
    )

    if concurso_id is None:
        concurso_id = plano["concurso_id"]

    filas_por_topico = {}
    composicao_inteligente = {}
    estrategias_questoes = {}

    for alocacao in plano["alocacoes"]:
        selecao = selecionar_questoes_adaptativas_v2(
            concurso_id,
            topico_id=alocacao["topico_id"],
            quantidade=alocacao["quantidade"],
            indice_topico=alocacao,
            capitulos_ids=capitulos_ids,
            tipo_questao=tipo_questao
        )

        fila_topico = []
        estrategias_questoes[
            f"{alocacao['disciplina']} › {alocacao['topico']}"
        ] = selecao.get("estrategia_v2", "Equilíbrio adaptativo")

        for item in selecao["fila"]:
            item_enriquecido = {
                **item,
                "sessao_adaptativa": True,
                "versao_selecao_adaptativa": "adaptativa_v2",
                "prioridade_topico": alocacao["score_adaptativo"],
                "dominio_topico": alocacao["dominio"],
                "nivel_dominio_topico": alocacao["nivel_dominio"],
                "qualidade_evidencia_topico": alocacao.get("qualidade_evidencia", "—"),
                "estrategia_topico_v2": selecao.get("estrategia_v2", "Equilíbrio adaptativo"),
                "motivo_adaptativo": (
                    "Prioridade V2 do tópico: " + alocacao["motivo_detalhado"]
                    + " | Estratégia das questões: "
                    + selecao.get("estrategia_v2", "Equilíbrio adaptativo")
                ),
                "motivo_adaptativo_principal": alocacao["motivo_principal"],
            }
            fila_topico.append(item_enriquecido)

            rotulo_categoria = item.get("categoria_rotulo", "Outras")
            composicao_inteligente[rotulo_categoria] = (
                composicao_inteligente.get(rotulo_categoria, 0) + 1
            )

        filas_por_topico[alocacao["topico_id"]] = fila_topico

    # Intercala tópicos para evitar blocos longos da mesma matéria.
    fila_final = []
    ordem_topicos = [item["topico_id"] for item in plano["alocacoes"]]

    while True:
        adicionou = False
        for topico_id in ordem_topicos:
            fila_topico = filas_por_topico.get(topico_id, [])
            if not fila_topico:
                continue
            fila_final.append(fila_topico.pop(0))
            adicionou = True
        if not adicionou:
            break

    composicao_topicos = {
        f"{item['disciplina']} › {item['topico']}": item["quantidade"]
        for item in plano["alocacoes"]
    }

    return {
        "fila": fila_final,
        "plano": plano,
        "composicao_topicos": composicao_topicos,
        "composicao_inteligente": composicao_inteligente,
        "estrategias_questoes": estrategias_questoes,
        "resumo_motivos": plano["resumo_motivos"],
        "modo": "Treino adaptativo",
        "versao_selecao": "adaptativa_v2",
        "perfil_rotulo": "Seleção Adaptativa V2",
    }

def obter_disponibilidade_simulado_disciplinas(
    concurso_id=None,
    tipo_questao=None
):
    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    concurso_id = int(
        concurso_id
    )
    tipo_questao = (
        normalizar_tipo_questao(tipo_questao)
        if tipo_questao
        else None
    )

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            -- Pré-calcula apenas uma vez as questões já respondidas no
            -- concurso. A subconsulta correlacionada anterior pesquisava
            -- tentativas repetidamente para CADA questão ativa e sua
            -- expressão COALESCE dificultava o uso do índice de questao_id.
            -- Uma chave distinta mantém a cardinalidade das agregações.
            WITH questoes_respondidas AS (
                SELECT DISTINCT
                    COALESCE(questao_id_snapshot, questao_id) AS id
                FROM tentativas_questoes
                WHERE concurso_id = ? AND correta IS NOT NULL
                  AND COALESCE(questao_id_snapshot, questao_id) IS NOT NULL
            )
            SELECT
                d.id,
                d.nome,
                COUNT(
                    DISTINCT CASE
                        WHEN q.ativa = 1
                        THEN t.id
                    END
                ) AS topicos_com_questao,
                COUNT(
                    CASE
                        WHEN q.ativa = 1
                        THEN q.id
                    END
                ) AS questoes_ativas,
                COUNT(
                    CASE
                        WHEN q.ativa = 1 AND q.id NOT IN (
                            SELECT id FROM questoes_respondidas
                        )
                        THEN q.id
                    END
                ) AS ineditas,
                AVG(
                    CASE
                        WHEN q.ativa = 1
                        THEN COALESCE(
                            tc.importancia,
                            3
                        )
                    END
                ) AS importancia_media
            FROM disciplinas d
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topicos t
                ON t.disciplina_id = d.id
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
                AND COALESCE(tc.pausado, 0) = 0
            LEFT JOIN questoes q
                ON q.topico_id = t.id
                AND (
                    ? IS NULL
                    OR COALESCE(q.tipo_questao, 'MULTIPLA_ESCOLHA') = ?
                )
            GROUP BY
                d.id,
                d.nome
            HAVING questoes_ativas > 0
            ORDER BY
                d.nome COLLATE NOCASE
            """,
            (
                concurso_id,
                concurso_id,
                concurso_id,
                tipo_questao,
                tipo_questao,
            )
        ).fetchall()

    resultado = []

    for linha in linhas:
        topicos = int(
            linha[2]
            or 0
        )
        disponiveis = int(
            linha[3]
            or 0
        )
        ineditas = int(
            linha[4]
            or 0
        )
        importancia = float(
            linha[5]
            or 3.0
        )

        # Peso estrutural:
        # número de tópicos com questões, moderadamente ajustado pela
        # importância do perfil. Não usa domínio, acertos ou erros.
        fator_importancia = (
            0.60
            + 0.40
            * (
                importancia
                / 3.0
            )
        )

        peso = max(
            0.1,
            topicos
            * fator_importancia
        )

        resultado.append({
            "disciplina_id": int(
                linha[0]
            ),
            "disciplina": linha[1],
            "topicos": topicos,
            "disponiveis": disponiveis,
            "ineditas": ineditas,
            "importancia_media": round(
                importancia,
                2
            ),
            "peso_estrutural": round(
                peso,
                4
            ),
        })

    return resultado


def planejar_simulado_vighna(
    concurso_id=None,
    quantidade=50,
    tipo_questao=None
):
    """
    Simulado Vighna:
    distribui questões pela estrutura do perfil, não pelas fraquezas.

    Critérios:
    - quantidade de tópicos da disciplina com questões;
    - importância média dos tópicos;
    - capacidade real do banco.
    """

    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    concurso_id = int(
        concurso_id
    )

    disciplinas = (
        obter_disponibilidade_simulado_disciplinas(
            concurso_id,
            tipo_questao=tipo_questao
        )
    )

    total_disponivel = sum(
        item[
            "disponiveis"
        ]
        for item in disciplinas
    )

    solicitado = max(
        1,
        int(
            quantidade
            or 1
        )
    )

    alvo = min(
        solicitado,
        total_disponivel
    )

    if (
        alvo <= 0
        or not disciplinas
    ):
        return {
            "tipo": "Vighna",
            "quantidade_solicitada": solicitado,
            "quantidade": 0,
            "total_disponivel": total_disponivel,
            "alocacoes": [],
            "criterio": (
                "Estrutura do perfil + importância média."
            ),
        }

    # Se houver questões suficientes, garante uma presença mínima das
    # disciplinas antes de distribuir o restante proporcionalmente.
    alocacoes = {
        item[
            "disciplina_id"
        ]: 0
        for item in disciplinas
    }

    restante = alvo

    ordenadas = sorted(
        disciplinas,
        key=lambda item: (
            -item[
                "peso_estrutural"
            ],
            item[
                "disciplina"
            ].lower(),
        )
    )

    if alvo >= len(
        ordenadas
    ):
        for item in ordenadas:
            if restante <= 0:
                break

            if item[
                "disponiveis"
            ] <= 0:
                continue

            alocacoes[
                item[
                    "disciplina_id"
                ]
            ] += 1
            restante -= 1

    pesos = {
        item[
            "disciplina_id"
        ]: float(
            item[
                "peso_estrutural"
            ]
        )
        for item in ordenadas
    }

    soma_pesos = sum(
        pesos.values()
    ) or 1.0

    while restante > 0:
        elegiveis = []

        for item in ordenadas:
            disciplina_id = item[
                "disciplina_id"
            ]

            atual = alocacoes[
                disciplina_id
            ]

            if atual >= item[
                "disponiveis"
            ]:
                continue

            alvo_teorico = (
                alvo
                * pesos[
                    disciplina_id
                ]
                / soma_pesos
            )

            deficit = (
                alvo_teorico
                - atual
            )

            elegiveis.append(
                (
                    deficit,
                    item[
                        "peso_estrutural"
                    ],
                    -atual,
                    item
                )
            )

        if not elegiveis:
            break

        elegiveis.sort(
            key=lambda valor: (
                -valor[0],
                -valor[1],
                -valor[2],
                valor[3][
                    "disciplina"
                ].lower(),
            )
        )

        escolhida = elegiveis[0][3]

        alocacoes[
            escolhida[
                "disciplina_id"
            ]
        ] += 1

        restante -= 1

    alocacoes_lista = []

    for item in disciplinas:
        quantidade_item = alocacoes[
            item[
                "disciplina_id"
            ]
        ]

        if quantidade_item <= 0:
            continue

        alocacoes_lista.append({
            **item,
            "quantidade": (
                quantidade_item
            ),
        })

    alocacoes_lista.sort(
        key=lambda item: (
            -item[
                "quantidade"
            ],
            -item[
                "peso_estrutural"
            ],
            item[
                "disciplina"
            ].lower(),
        )
    )

    return {
        "tipo": "Vighna",
        "quantidade_solicitada": solicitado,
        "quantidade": sum(
            item[
                "quantidade"
            ]
            for item in alocacoes_lista
        ),
        "total_disponivel": total_disponivel,
        "alocacoes": alocacoes_lista,
        "criterio": (
            "Distribuição pela estrutura do perfil e importância média, "
            "sem usar domínio, acertos ou erros."
        ),
    }


def planejar_simulado_personalizado(
    concurso_id,
    quantidades_por_disciplina,
    tipo_questao=None
):
    concurso_id = int(
        concurso_id
    )

    disponibilidade = {
        item[
            "disciplina_id"
        ]: item
        for item in (
            obter_disponibilidade_simulado_disciplinas(
                concurso_id,
                tipo_questao=tipo_questao
            )
        )
    }

    alocacoes = []
    solicitada = 0
    quantidade_final = 0
    ajustes = []

    for disciplina_id, quantidade in (
        quantidades_por_disciplina.items()
    ):
        disciplina_id = int(
            disciplina_id
        )
        quantidade = max(
            0,
            int(
                quantidade
                or 0
            )
        )

        if quantidade <= 0:
            continue

        solicitada += quantidade

        item = disponibilidade.get(
            disciplina_id
        )

        if item is None:
            ajustes.append(
                (
                    f"Disciplina #{disciplina_id}: "
                    "sem questões disponíveis."
                )
            )
            continue

        real = min(
            quantidade,
            item[
                "disponiveis"
            ]
        )

        if real < quantidade:
            ajustes.append(
                (
                    f"{item['disciplina']}: solicitado {quantidade}, "
                    f"disponível {real}."
                )
            )

        if real <= 0:
            continue

        alocacoes.append({
            **item,
            "quantidade": real,
        })

        quantidade_final += real

    alocacoes.sort(
        key=lambda item: (
            item[
                "disciplina"
            ].lower(),
        )
    )

    return {
        "tipo": "Personalizado",
        "quantidade_solicitada": solicitada,
        "quantidade": quantidade_final,
        "alocacoes": alocacoes,
        "ajustes": ajustes,
        "criterio": (
            "Quantidades definidas manualmente pelo usuário."
        ),
    }


def _selecionar_questoes_simulado_disciplina(
    concurso_id,
    disciplina_id,
    quantidade,
    preferir_ineditas=True,
    tipo_questao=None
):
    """
    Seleção para prova, sem usar desempenho.

    Dentro da matéria, distribui as questões entre os tópicos disponíveis
    em rodadas sucessivas, evitando que um tópico com banco muito maior
    domine sozinho o simulado.

    Se preferir_ineditas=True, percorre primeiro as inéditas de todos os
    tópicos e só depois completa com questões já respondidas.
    """

    concurso_id = int(
        concurso_id
    )
    disciplina_id = int(
        disciplina_id
    )
    quantidade = max(
        0,
        int(
            quantidade
            or 0
        )
    )

    if quantidade <= 0:
        return []

    todas = listar_questoes_resolucao(
        concurso_id,
        disciplina_id=disciplina_id,
        somente_ineditas=False,
        aleatorio=True,
        tipo_questao=tipo_questao
    )

    if not todas:
        return []

    por_topico = {}

    for item in todas:
        topico_id = int(
            item[
                "topico_id"
            ]
        )

        grupo = por_topico.setdefault(
            topico_id,
            {
                "ineditas": [],
                "demais": [],
            }
        )

        if item.get(
            "inedita"
        ):
            grupo[
                "ineditas"
            ].append(
                item
            )
        else:
            grupo[
                "demais"
            ].append(
                item
            )

    topicos_ordem = list(
        por_topico.keys()
    )
    random.shuffle(
        topicos_ordem
    )

    for grupo in por_topico.values():
        random.shuffle(
            grupo[
                "ineditas"
            ]
        )
        random.shuffle(
            grupo[
                "demais"
            ]
        )

    selecionadas = []
    usados = set()

    def consumir_rodadas(
        nome_fila
    ):
        while len(
            selecionadas
        ) < quantidade:
            adicionou = False

            ordem_rodada = list(
                topicos_ordem
            )
            random.shuffle(
                ordem_rodada
            )

            for topico_id in ordem_rodada:
                fila = por_topico[
                    topico_id
                ][
                    nome_fila
                ]

                while (
                    fila
                    and fila[0][
                        "id"
                    ] in usados
                ):
                    fila.pop(
                        0
                    )

                if not fila:
                    continue

                item = fila.pop(
                    0
                )

                if item[
                    "id"
                ] in usados:
                    continue

                usados.add(
                    item[
                        "id"
                    ]
                )
                selecionadas.append(
                    item
                )
                adicionou = True

                if len(
                    selecionadas
                ) >= quantidade:
                    break

            if not adicionou:
                break

    if preferir_ineditas:
        consumir_rodadas(
            "ineditas"
        )
        consumir_rodadas(
            "demais"
        )
    else:
        # Junta ambas as origens mantendo a aleatoriedade, mas conserva
        # o balanceamento tópico a tópico.
        for grupo in por_topico.values():
            combinado = (
                grupo[
                    "ineditas"
                ]
                + grupo[
                    "demais"
                ]
            )
            random.shuffle(
                combinado
            )
            grupo[
                "todos"
            ] = combinado

        consumir_rodadas(
            "todos"
        )

    return selecionadas


def selecionar_questoes_simulado(
    concurso_id,
    plano,
    preferir_ineditas=True,
    tipo_questao=None
):
    concurso_id = int(
        concurso_id
    )

    plano = dict(
        plano
        or {}
    )

    filas = {}
    ordem = []

    for alocacao in plano.get(
        "alocacoes",
        []
    ):
        disciplina_id = int(
            alocacao[
                "disciplina_id"
            ]
        )

        fila = (
            _selecionar_questoes_simulado_disciplina(
                concurso_id,
                disciplina_id,
                alocacao[
                    "quantidade"
                ],
                preferir_ineditas=(
                    preferir_ineditas
                ),
                tipo_questao=tipo_questao
            )
        )

        for item in fila:
            item[
                "sessao_simulado"
            ] = True
            item[
                "motivo_simulado"
            ] = (
                "Selecionada para composição de simulado; "
                "a seleção não prioriza fraquezas individuais."
            )

        filas[
            disciplina_id
        ] = fila

        ordem.append(
            disciplina_id
        )

    # Intercala matérias para evitar blocos longos da mesma disciplina.
    fila_final = []

    while True:
        adicionou = False

        for disciplina_id in ordem:
            fila = filas.get(
                disciplina_id,
                []
            )

            if not fila:
                continue

            fila_final.append(
                fila.pop(
                    0
                )
            )
            adicionou = True

        if not adicionou:
            break

    return {
        "fila": fila_final,
        "plano": plano,
        "preferir_ineditas": bool(
            preferir_ineditas
        ),
    }


def montar_simulado_vighna(
    concurso_id,
    quantidade,
    preferir_ineditas=True,
    tipo_questao=None
):
    plano = planejar_simulado_vighna(
        concurso_id,
        quantidade,
        tipo_questao=tipo_questao
    )

    selecao = selecionar_questoes_simulado(
        concurso_id,
        plano,
        preferir_ineditas=(
            preferir_ineditas
        ),
        tipo_questao=tipo_questao
    )

    return {
        **selecao,
        "tipo": "Vighna",
    }


def montar_simulado_personalizado(
    concurso_id,
    quantidades_por_disciplina,
    preferir_ineditas=True,
    tipo_questao=None
):
    plano = planejar_simulado_personalizado(
        concurso_id,
        quantidades_por_disciplina,
        tipo_questao=tipo_questao
    )

    selecao = selecionar_questoes_simulado(
        concurso_id,
        plano,
        preferir_ineditas=(
            preferir_ineditas
        ),
        tipo_questao=tipo_questao
    )

    return {
        **selecao,
        "tipo": "Personalizado",
    }



def _alocar_quantidades_simulado_por_peso(
    disciplinas,
    quantidade,
    campo_peso="peso_estrutural"
):
    """Aloca uma quantidade de questões preservando capacidade real."""
    disciplinas = [dict(item) for item in (disciplinas or [])]
    total_disponivel = sum(int(item.get("disponiveis", 0) or 0) for item in disciplinas)
    solicitado = max(1, int(quantidade or 1))
    alvo = min(solicitado, total_disponivel)

    if alvo <= 0 or not disciplinas:
        return [], solicitado, alvo, total_disponivel

    alocacoes = {int(item["disciplina_id"]): 0 for item in disciplinas}
    ordenadas = sorted(
        disciplinas,
        key=lambda item: (
            -float(item.get(campo_peso, 0.0) or 0.0),
            item.get("disciplina", "").lower(),
        )
    )
    restante = alvo

    # Presença mínima quando a prova comporta todas as matérias.
    if alvo >= len(ordenadas):
        for item in ordenadas:
            if restante <= 0:
                break
            if int(item.get("disponiveis", 0) or 0) <= 0:
                continue
            alocacoes[int(item["disciplina_id"])] += 1
            restante -= 1

    pesos = {
        int(item["disciplina_id"]): max(0.001, float(item.get(campo_peso, 0.0) or 0.0))
        for item in ordenadas
    }
    soma_pesos = sum(pesos.values()) or 1.0

    while restante > 0:
        elegiveis = []
        for item in ordenadas:
            disciplina_id = int(item["disciplina_id"])
            atual = alocacoes[disciplina_id]
            disponiveis = int(item.get("disponiveis", 0) or 0)
            if atual >= disponiveis:
                continue
            alvo_teorico = alvo * pesos[disciplina_id] / soma_pesos
            deficit = alvo_teorico - atual
            elegiveis.append((
                deficit,
                pesos[disciplina_id],
                -atual,
                item,
            ))

        if not elegiveis:
            break

        elegiveis.sort(
            key=lambda valor: (
                -valor[0],
                -valor[1],
                -valor[2],
                valor[3].get("disciplina", "").lower(),
            )
        )
        escolhida = elegiveis[0][3]
        alocacoes[int(escolhida["disciplina_id"])] += 1
        restante -= 1

    resultado = []
    for item in disciplinas:
        qtd = alocacoes[int(item["disciplina_id"])]
        if qtd <= 0:
            continue
        novo = dict(item)
        novo["quantidade"] = qtd
        resultado.append(novo)

    resultado.sort(
        key=lambda item: (
            -int(item.get("quantidade", 0) or 0),
            -float(item.get(campo_peso, 0.0) or 0.0),
            item.get("disciplina", "").lower(),
        )
    )
    return resultado, solicitado, sum(item["quantidade"] for item in resultado), total_disponivel


def obter_disponibilidade_simulado_estrategico_disciplinas(
    concurso_id=None,
    tipo_questao=None
):
    """
    Acrescenta uma pressão estratégica moderada à estrutura do perfil.

    A distribuição nunca vira um treino adaptativo: a fragilidade só corrige
    moderadamente o peso estrutural da disciplina (faixa de 0,82x a 1,18x).
    """
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)

    disciplinas = obter_disponibilidade_simulado_disciplinas(
        concurso_id,
        tipo_questao=tipo_questao
    )
    prioridades = obter_prioridades_sessao_adaptativa(
        concurso_id,
        tipo_questao=tipo_questao
    )

    por_disciplina = {}
    for item in prioridades:
        por_disciplina.setdefault(int(item["disciplina_id"]), []).append(
            float(item.get("score_adaptativo", 0.0) or 0.0)
        )

    resultado = []
    for item in disciplinas:
        scores = sorted(
            por_disciplina.get(int(item["disciplina_id"]), []),
            reverse=True,
        )
        if scores:
            # Usa a metade mais frágil da matéria, sem deixar um único tópico
            # extremo dominar a prova inteira.
            n = max(1, (len(scores) + 1) // 2)
            pressao = sum(scores[:n]) / n
        else:
            pressao = 50.0

        # 0 -> 0,82x | 50 -> 1,00x | 100 -> 1,18x
        fator = 0.82 + 0.36 * max(0.0, min(100.0, pressao)) / 100.0
        novo = dict(item)
        novo["pressao_estrategica"] = round(pressao, 1)
        novo["fator_estrategico"] = round(fator, 3)
        novo["peso_simulado_estrategico"] = round(
            float(item.get("peso_estrutural", 0.0) or 0.0) * fator,
            4,
        )
        resultado.append(novo)

    return resultado


def planejar_simulado_inteligente(
    concurso_id=None,
    quantidade=50,
    estrategia="equilibrado",
    tipo_questao=None
):
    """Planejamento dos modos Equilibrado e Estratégico do Simulado V2."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    estrategia = str(estrategia or "equilibrado").strip().lower()

    if estrategia not in ("equilibrado", "estrategico"):
        estrategia = "equilibrado"

    if estrategia == "equilibrado":
        plano = planejar_simulado_vighna(
            concurso_id,
            quantidade,
            tipo_questao=tipo_questao
        )
        plano = dict(plano)
        plano["tipo"] = "Equilibrado"
        plano["estrategia"] = "equilibrado"
        plano["versao_simulado"] = "simulado_v2"
        plano["criterio"] = (
            "Estrutura do perfil + importância média, sem priorizar fraquezas pessoais."
        )
        return plano

    disciplinas = obter_disponibilidade_simulado_estrategico_disciplinas(
        concurso_id,
        tipo_questao=tipo_questao
    )
    alocacoes, solicitado, quantidade_final, total_disponivel = (
        _alocar_quantidades_simulado_por_peso(
            disciplinas,
            quantidade,
            campo_peso="peso_simulado_estrategico",
        )
    )

    return {
        "tipo": "Estratégico",
        "estrategia": "estrategico",
        "versao_simulado": "simulado_v2",
        "quantidade_solicitada": solicitado,
        "quantidade": quantidade_final,
        "total_disponivel": total_disponivel,
        "alocacoes": alocacoes,
        "criterio": (
            "Estrutura do perfil com ajuste moderado por fragilidades do Domínio V2; "
            "não concentra a prova como um treino adaptativo."
        ),
    }


def _selecionar_questoes_simulado_disciplina_estrategico(
    concurso_id,
    disciplina_id,
    quantidade,
    preferir_ineditas=True,
    tipo_questao=None
):
    """Seleção tópico a tópico com viés moderado para fragilidades."""
    concurso_id = int(concurso_id)
    disciplina_id = int(disciplina_id)
    quantidade = max(0, int(quantidade or 0))
    if quantidade <= 0:
        return []

    todas = listar_questoes_resolucao(
        concurso_id,
        disciplina_id=disciplina_id,
        somente_ineditas=False,
        aleatorio=True,
        tipo_questao=tipo_questao,
    )
    if not todas:
        return []

    prioridades = obter_prioridades_sessao_adaptativa(
        concurso_id,
        disciplina_id=disciplina_id,
        tipo_questao=tipo_questao,
    )
    score_topico = {
        int(item["topico_id"]): float(item.get("score_adaptativo", 50.0) or 50.0)
        for item in prioridades
    }

    grupos = {}
    for item in todas:
        topico_id = int(item["topico_id"])
        grupo = grupos.setdefault(topico_id, {"ineditas": [], "demais": [], "usadas": 0})
        chave = "ineditas" if item.get("inedita") else "demais"
        grupo[chave].append(item)

    for grupo in grupos.values():
        random.shuffle(grupo["ineditas"])
        random.shuffle(grupo["demais"])

    selecionadas = []
    usados = set()

    while len(selecionadas) < quantidade:
        candidatos = []
        pesos = []

        for topico_id, grupo in grupos.items():
            if preferir_ineditas:
                fila = grupo["ineditas"] if grupo["ineditas"] else grupo["demais"]
            else:
                fila = grupo["ineditas"] + grupo["demais"]

            fila = [item for item in fila if int(item["id"]) not in usados]
            if not fila:
                continue

            prioridade = max(0.0, min(100.0, score_topico.get(topico_id, 50.0)))
            # Viés propositalmente moderado (1,00 a 1,70) e penalidade por
            # repetição do mesmo tópico para preservar formato de prova.
            peso = (1.0 + 0.70 * prioridade / 100.0) / (1.0 + 0.75 * grupo["usadas"])
            candidatos.append((topico_id, fila))
            pesos.append(max(0.05, peso))

        if not candidatos:
            break

        indice = random.choices(range(len(candidatos)), weights=pesos, k=1)[0]
        topico_id, fila = candidatos[indice]
        item = random.choice(fila)
        qid = int(item["id"])
        if qid in usados:
            continue

        usados.add(qid)
        grupos[topico_id]["usadas"] += 1
        # Retira da fila original para evitar custo crescente.
        for chave in ("ineditas", "demais"):
            grupos[topico_id][chave] = [
                q for q in grupos[topico_id][chave] if int(q["id"]) != qid
            ]

        item["prioridade_estrategica_topico"] = round(score_topico.get(topico_id, 50.0), 1)
        selecionadas.append(item)

    return selecionadas


def montar_simulado_inteligente(
    concurso_id,
    quantidade,
    estrategia="equilibrado",
    preferir_ineditas=True,
    tipo_questao=None
):
    estrategia = str(estrategia or "equilibrado").strip().lower()
    plano = planejar_simulado_inteligente(
        concurso_id,
        quantidade,
        estrategia=estrategia,
        tipo_questao=tipo_questao,
    )

    if estrategia == "estrategico":
        filas = {}
        ordem = []
        for alocacao in plano.get("alocacoes", []):
            disciplina_id = int(alocacao["disciplina_id"])
            fila = _selecionar_questoes_simulado_disciplina_estrategico(
                concurso_id,
                disciplina_id,
                alocacao["quantidade"],
                preferir_ineditas=preferir_ineditas,
                tipo_questao=tipo_questao,
            )
            for item in fila:
                item["sessao_simulado"] = True
                item["motivo_simulado"] = (
                    "Simulado estratégico V2: leve reforço de fragilidades, "
                    "preservando diversidade de tópicos e formato de prova."
                )
            filas[disciplina_id] = fila
            ordem.append(disciplina_id)

        fila_final = []
        while True:
            adicionou = False
            for disciplina_id in ordem:
                fila = filas.get(disciplina_id, [])
                if not fila:
                    continue
                fila_final.append(fila.pop(0))
                adicionou = True
            if not adicionou:
                break

        return {
            "fila": fila_final,
            "plano": plano,
            "preferir_ineditas": bool(preferir_ineditas),
            "tipo": "Estratégico",
            "estrategia": "estrategico",
            "versao_simulado": "simulado_v2",
        }

    selecao = selecionar_questoes_simulado(
        concurso_id,
        plano,
        preferir_ineditas=preferir_ineditas,
        tipo_questao=tipo_questao,
    )
    return {
        **selecao,
        "tipo": "Equilibrado",
        "estrategia": "equilibrado",
        "versao_simulado": "simulado_v2",
    }


def analisar_resultado_simulado_v2(
    sessao_id,
    concurso_id,
    dominio_antes=None
):
    """Analisa um simulado concluído sem mexer na agenda de revisões."""
    sessao_id = int(sessao_id)
    concurso_id = int(concurso_id)
    dominio_antes = dict(dominio_antes or {})

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                tq.id,
                COALESCE(tq.questao_id_snapshot, tq.questao_id) AS questao_id,
                COALESCE(tq.topico_id_snapshot, q.topico_id) AS topico_id,
                COALESCE(tq.disciplina_snapshot, d.nome, '—') AS disciplina,
                COALESCE(tq.topico_snapshot, t.nome, '—') AS topico,
                COALESCE(NULLIF(tq.dificuldade_snapshot, ''), NULLIF(q.dificuldade, ''), 'Não informada') AS dificuldade,
                tq.correta,
                tq.marcada_duvida,
                (
                    SELECT COUNT(*)
                    FROM tentativas_questoes p
                    WHERE p.concurso_id = ?
                      AND COALESCE(p.sessao_id, -1) <> ?
                      AND COALESCE(p.questao_id_snapshot, p.questao_id) = COALESCE(tq.questao_id_snapshot, tq.questao_id)
                      AND p.correta = 0
                ) AS erros_anteriores
            FROM tentativas_questoes tq
            LEFT JOIN questoes q ON q.id = tq.questao_id
            LEFT JOIN topicos t ON t.id = COALESCE(tq.topico_id_snapshot, q.topico_id)
            LEFT JOIN disciplinas d ON d.id = t.disciplina_id
            WHERE tq.sessao_id = ?
            ORDER BY tq.id
            """,
            (concurso_id, sessao_id, sessao_id),
        ).fetchall()

    def bucket_dificuldade(valor):
        texto = str(valor or "").strip().lower()
        if texto in ("fácil", "facil"):
            return "Fácil"
        if texto in ("média", "media", "médio", "medio"):
            return "Média"
        if texto in ("difícil", "dificil"):
            return "Difícil"
        return "Não informada"

    por_dificuldade = {
        chave: {"total": 0, "respondidas": 0, "acertos": 0, "erros": 0, "puladas": 0}
        for chave in ("Fácil", "Média", "Difícil", "Não informada")
    }
    por_topico = {}
    erros_novos = 0
    erros_recorrentes = 0
    erros_recuperados = 0

    for linha in linhas:
        questao_id = linha[1]
        topico_id = linha[2]
        dificuldade = bucket_dificuldade(linha[5])
        correta = linha[6]
        erros_anteriores = int(linha[8] or 0)

        bucket = por_dificuldade[dificuldade]
        bucket["total"] += 1
        if correta is None:
            bucket["puladas"] += 1
        else:
            bucket["respondidas"] += 1
            if int(correta) == 1:
                bucket["acertos"] += 1
                if erros_anteriores > 0:
                    erros_recuperados += 1
            else:
                bucket["erros"] += 1
                if erros_anteriores > 0:
                    erros_recorrentes += 1
                else:
                    erros_novos += 1

        if topico_id is None:
            continue
        topico_id = int(topico_id)
        item = por_topico.setdefault(
            topico_id,
            {
                "topico_id": topico_id,
                "disciplina": linha[3],
                "topico": linha[4],
                "respondidas": 0,
                "acertos": 0,
                "erros": 0,
                "puladas": 0,
            },
        )
        if correta is None:
            item["puladas"] += 1
        else:
            item["respondidas"] += 1
            if int(correta) == 1:
                item["acertos"] += 1
            else:
                item["erros"] += 1

    for dados in por_dificuldade.values():
        dados["desempenho"] = (
            round(100.0 * dados["acertos"] / dados["respondidas"], 1)
            if dados["respondidas"] > 0 else None
        )

    categorias = {
        "confirmado": [],
        "superestimado": [],
        "recuperacao": [],
        "piorou": [],
        "monitorar": [],
        "insuficiente": [],
    }
    topicos_resultado = []

    for topico_id, item in por_topico.items():
        antes = dominio_antes.get(str(topico_id), dominio_antes.get(topico_id, {}))
        if isinstance(antes, (int, float)):
            score_antes = float(antes)
        else:
            score_antes = float(dict(antes or {}).get("score", 0.0) or 0.0)

        depois_obj = obter_indice_dominio_topico(topico_id, concurso_id)
        score_depois = float((depois_obj or {}).get("score", 0.0) or 0.0)
        desempenho = (
            100.0 * item["acertos"] / item["respondidas"]
            if item["respondidas"] > 0 else None
        )
        delta = score_depois - score_antes

        if item["respondidas"] < 3:
            categoria = "insuficiente"
        elif score_antes >= 75.0 and desempenho is not None and desempenho < 60.0:
            categoria = "superestimado"
        elif score_antes < 70.0 and desempenho is not None and desempenho >= 75.0 and delta >= 2.0:
            categoria = "recuperacao"
        elif desempenho is not None and (desempenho < 50.0 or delta <= -5.0):
            categoria = "piorou"
        elif desempenho is not None and desempenho >= 75.0 and score_depois >= 70.0 and delta >= -3.0:
            categoria = "confirmado"
        else:
            categoria = "monitorar"

        registro = {
            **item,
            "desempenho": round(desempenho, 1) if desempenho is not None else None,
            "dominio_antes": round(score_antes, 1),
            "dominio_depois": round(score_depois, 1),
            "delta_dominio": round(delta, 1),
            "categoria": categoria,
        }
        categorias[categoria].append(registro)
        topicos_resultado.append(registro)

    topicos_resultado.sort(
        key=lambda item: (
            item["categoria"],
            item["disciplina"].lower(),
            item["topico"].lower(),
        )
    )

    return {
        "versao": "simulado_v2",
        "por_dificuldade": por_dificuldade,
        "erros": {
            "novos": erros_novos,
            "recorrentes": erros_recorrentes,
            "recuperados": erros_recuperados,
        },
        "validacao_dominio": {
            chave: len(valor)
            for chave, valor in categorias.items()
        },
        "topicos": topicos_resultado,
    }


def registrar_analise_simulado_v2(sessao_id, analise):
    """Persiste a análise V2 no JSON do simulado para relatórios futuros."""
    sessao_id = int(sessao_id)
    with conectar() as conexao:
        linha = conexao.execute(
            "SELECT configuracao_json FROM simulados WHERE sessao_id = ?",
            (sessao_id,),
        ).fetchone()
        if linha is None:
            return False
        try:
            config = json.loads(linha[0] or "{}")
        except Exception:
            config = {}
        config["analise_v2"] = dict(analise or {})
        conexao.execute(
            "UPDATE simulados SET configuracao_json = ? WHERE sessao_id = ?",
            (json.dumps(config, ensure_ascii=False, default=str), sessao_id),
        )
    return True

def registrar_configuracao_simulado(
    sessao_id,
    configuracao
):
    sessao_id = int(
        sessao_id
    )

    configuracao = dict(
        configuracao
        or {}
    )

    concurso_id = configuracao.get(
        "concurso_id"
    )

    if concurso_id is not None:
        concurso_id = int(
            concurso_id
        )

    tipo = str(
        configuracao.get(
            "tipo_simulado"
        )
        or "Personalizado"
    )

    tempo = max(
        0,
        int(
            configuracao.get(
                "tempo_limite_minutos"
            )
            or 0
        )
    )

    preferir = bool(
        configuracao.get(
            "preferir_ineditas",
            True
        )
    )

    resumo_config = {
        "tipo": tipo,
        "versao_simulado": configuracao.get(
            "versao_simulado",
            "simulado_v1"
        ),
        "estrategia_simulado": configuracao.get(
            "estrategia_simulado",
            "prova_real"
        ),
        "tempo_limite_minutos": tempo,
        "preferir_ineditas": preferir,
        "plano": configuracao.get(
            "plano_simulado",
            {}
        ),
        "dominio_antes": configuracao.get(
            "dominio_antes_simulado",
            {}
        ),
    }

    with conectar() as conexao:
        conexao.execute(
            """
            INSERT OR REPLACE INTO simulados (
                sessao_id,
                concurso_id,
                tipo,
                tempo_limite_minutos,
                preferir_ineditas,
                configuracao_json
            )
            VALUES (
                ?,
                ?,
                ?,
                ?,
                ?,
                ?
            )
            """,
            (
                sessao_id,
                concurso_id,
                tipo,
                tempo,
                1 if preferir else 0,
                json.dumps(
                    resumo_config,
                    ensure_ascii=False,
                    default=str
                ),
            )
        )



def obter_resumo_simulados_dashboard(
    concurso_id=None
):
    """Resumo compacto dos simulados concluídos do perfil ativo."""

    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]

    concurso_id = int(concurso_id)

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                s.id,
                s.criado_em,
                s.tipo,
                COUNT(
                    CASE
                        WHEN tq.correta IS NOT NULL
                        THEN 1
                    END
                ) AS respondidas,
                SUM(
                    CASE
                        WHEN tq.correta = 1
                        THEN 1
                        ELSE 0
                    END
                ) AS acertos
            FROM simulados s
            JOIN sessoes_questoes sq
                ON sq.id = s.sessao_id
            LEFT JOIN tentativas_questoes tq
                ON tq.sessao_id = s.sessao_id
            WHERE
                s.concurso_id = ?
                AND sq.encerrado_em IS NOT NULL
            GROUP BY
                s.id,
                s.criado_em,
                s.tipo
            HAVING respondidas > 0
            ORDER BY
                s.criado_em DESC,
                s.id DESC
            """,
            (concurso_id,)
        ).fetchall()

    if not linhas:
        return {
            "realizados": 0,
            "ultimo_percentual": None,
            "melhor_percentual": None,
            "ultimo_tipo": None,
            "ultimo_em": None,
        }

    resultados = []

    for linha in linhas:
        respondidas = int(linha[3] or 0)
        acertos = int(linha[4] or 0)
        percentual = (
            100.0 * acertos / respondidas
            if respondidas > 0
            else None
        )

        resultados.append({
            "id": int(linha[0]),
            "criado_em": linha[1],
            "tipo": linha[2],
            "respondidas": respondidas,
            "acertos": acertos,
            "percentual": percentual,
        })

    ultimo = resultados[0]
    percentuais = [
        item["percentual"]
        for item in resultados
        if item["percentual"] is not None
    ]

    return {
        "realizados": len(resultados),
        "ultimo_percentual": ultimo["percentual"],
        "melhor_percentual": max(percentuais) if percentuais else None,
        "ultimo_tipo": ultimo["tipo"],
        "ultimo_em": ultimo["criado_em"],
    }


def obter_configuracao_simulado(
    sessao_id
):
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT
                id,
                sessao_id,
                concurso_id,
                tipo,
                tempo_limite_minutos,
                preferir_ineditas,
                configuracao_json,
                criado_em
            FROM simulados
            WHERE sessao_id = ?
            """,
            (
                int(
                    sessao_id
                ),
            )
        ).fetchone()

    if linha is None:
        return None

    try:
        config = json.loads(
            linha[6]
            or "{}"
        )
    except Exception:
        config = {}

    return {
        "id": linha[0],
        "sessao_id": linha[1],
        "concurso_id": linha[2],
        "tipo": linha[3],
        "tempo_limite_minutos": int(
            linha[4]
            or 0
        ),
        "preferir_ineditas": bool(
            linha[5]
        ),
        "configuracao": config,
        "criado_em": linha[7],
    }


def selecionar_questoes_inteligentes(
    concurso_id=None,
    disciplina_id=None,
    topico_id=None,
    quantidade=20,
    tipo_questao=None
):
    perfil = (
        obter_perfil_selecao_inteligente_questoes(
            concurso_id,
            disciplina_id=disciplina_id,
            topico_id=topico_id,
            tipo_questao=tipo_questao
        )
    )

    quantidade = max(
        1,
        int(
            quantidade
        )
    )

    quantidade = min(
        quantidade,
        perfil[
            "total_disponivel"
        ]
    )

    if quantidade <= 0:
        return {
            **perfil,
            "fila": [],
            "composicao": {},
            "modo": "Sessão inteligente",
        }

    pesos = _pesos_selecao_inteligente(
        perfil[
            "perfil"
        ]
    )

    buckets = {}

    for item in perfil[
        "questoes"
    ]:
        buckets.setdefault(
            item[
                "categoria_inteligente"
            ],
            []
        ).append(
            item
        )

    for categoria in list(
        buckets
    ):
        buckets[
            categoria
        ] = _ordenar_bucket_inteligente(
            categoria,
            buckets[
                categoria
            ]
        )

    selecionadas = []
    usados = set()
    contagem_selecionada = {}

    categorias_ordenadas = [
        "recorrente",
        "recuperacao",
        "erro",
        "inedita",
        "controle",
        "dominada",
    ]

    while len(
        selecionadas
    ) < quantidade:
        disponiveis = [
            categoria
            for categoria in categorias_ordenadas
            if buckets.get(
                categoria
            )
        ]

        if not disponiveis:
            break

        # Escolhe a categoria que está mais abaixo da cota adaptativa.
        melhor_categoria = max(
            disponiveis,
            key=lambda categoria: (
                (
                    pesos.get(
                        categoria,
                        0.0
                    )
                    * quantidade
                )
                - contagem_selecionada.get(
                    categoria,
                    0
                ),
                pesos.get(
                    categoria,
                    0.0
                ),
                -categorias_ordenadas.index(
                    categoria
                ),
            )
        )

        item = buckets[
            melhor_categoria
        ].pop(
            0
        )

        if item[
            "id"
        ] in usados:
            continue

        usados.add(
            item[
                "id"
            ]
        )

        motivo = {
            "inedita": (
                "Questão inédita para ampliar a cobertura."
            ),
            "recorrente": (
                "Erro recorrente com prioridade elevada."
            ),
            "recuperacao": (
                "Questão em recuperação; precisa confirmar retenção."
            ),
            "erro": (
                "Questão já errada anteriormente."
            ),
            "controle": (
                "Questão de controle para validar estabilidade."
            ),
            "dominada": (
                "Questão dominada usada como amostra de retenção."
            ),
        }[
            melhor_categoria
        ]

        selecionadas.append({
            **item,
            "motivo_inteligente": motivo,
            "score_inteligente": round(
                float(
                    item[
                        "prioridade_base"
                    ]
                ),
                1
            ),
        })

        contagem_selecionada[
            melhor_categoria
        ] = (
            contagem_selecionada.get(
                melhor_categoria,
                0
            )
            + 1
        )

    composicao = {}

    for item in selecionadas:
        rotulo = item[
            "categoria_rotulo"
        ]
        composicao[
            rotulo
        ] = (
            composicao.get(
                rotulo,
                0
            )
            + 1
        )

    return {
        **perfil,
        "fila": selecionadas,
        "composicao": composicao,
        "modo": "Sessão inteligente",
    }


def selecionar_questoes_por_modo(
    concurso_id=None,
    disciplina_id=None,
    topico_id=None,
    quantidade=20,
    modo="Sessão inteligente",
    tipo_questao=None
):
    modo = str(
        modo
        or "Sessão inteligente"
    )

    perfil = (
        obter_perfil_selecao_inteligente_questoes(
            concurso_id,
            disciplina_id=disciplina_id,
            topico_id=topico_id,
            tipo_questao=tipo_questao
        )
    )

    quantidade = max(
        1,
        int(
            quantidade
        )
    )

    if modo == "Sessão inteligente":
        return selecionar_questoes_inteligentes(
            concurso_id,
            disciplina_id=disciplina_id,
            topico_id=topico_id,
            quantidade=quantidade,
            tipo_questao=tipo_questao
        )

    candidatos = list(
        perfil[
            "questoes"
        ]
    )

    if modo == "Apenas inéditas":
        candidatos = [
            item
            for item in candidatos
            if item[
                "categoria_inteligente"
            ] == "inedita"
        ]
        random.shuffle(
            candidatos
        )

    elif modo == "Revisar erros":
        candidatos = [
            item
            for item in candidatos
            if item[
                "teve_erro"
            ]
        ]

        ordem = {
            "recorrente": 0,
            "recuperacao": 1,
            "erro": 2,
            "dominada": 3,
            "controle": 4,
            "inedita": 5,
        }

        random.shuffle(
            candidatos
        )
        candidatos.sort(
            key=lambda item: (
                ordem.get(
                    item[
                        "categoria_inteligente"
                    ],
                    9
                ),
                -item[
                    "prioridade_base"
                ],
                (
                    item[
                        "taxa_acerto"
                    ]
                    if item[
                        "taxa_acerto"
                    ] is not None
                    else 101.0
                ),
            )
        )

    else:
        random.shuffle(
            candidatos
        )

    fila = candidatos[
        :min(
            quantidade,
            len(
                candidatos
            )
        )
    ]

    for item in fila:
        if modo == "Apenas inéditas":
            motivo = (
                "Questão inédita."
            )
        elif modo == "Revisar erros":
            motivo = (
                "Selecionada pelo histórico de erro."
            )
        else:
            motivo = (
                "Seleção aleatória."
            )

        item[
            "motivo_inteligente"
        ] = motivo
        item[
            "score_inteligente"
        ] = round(
            float(
                item[
                    "prioridade_base"
                ]
            ),
            1
        )

    composicao = {}

    for item in fila:
        rotulo = item[
            "categoria_rotulo"
        ]
        composicao[
            rotulo
        ] = (
            composicao.get(
                rotulo,
                0
            )
            + 1
        )

    return {
        **perfil,
        "fila": fila,
        "composicao": composicao,
        "modo": modo,
    }


def contar_questoes_disponiveis_por_modo(
    concurso_id=None,
    disciplina_id=None,
    topico_id=None,
    modo="Sessão inteligente",
    tipo_questao=None
):
    perfil = (
        obter_perfil_selecao_inteligente_questoes(
            concurso_id,
            disciplina_id=disciplina_id,
            topico_id=topico_id,
            tipo_questao=tipo_questao
        )
    )

    modo = str(
        modo
        or "Sessão inteligente"
    )

    if modo == "Apenas inéditas":
        return int(
            perfil[
                "contagens"
            ].get(
                "inedita",
                0
            )
        )

    if modo == "Revisar erros":
        return sum(
            1
            for item in perfil[
                "questoes"
            ]
            if item[
                "teve_erro"
            ]
        )

    return int(
        perfil[
            "total_disponivel"
        ]
    )


def _normalizar_nome_topico_equivalente(
    nome
):
    texto = unicodedata.normalize(
        "NFD",
        str(
            nome
            or ""
        ).lower()
    )
    texto = "".join(
        caractere
        for caractere in texto
        if unicodedata.category(
            caractere
        ) != "Mn"
    )
    texto = re.sub(
        r"^(?:titulo|capitulo|secao)\s+"
        r"(?:[ivxlcdm]+|\d+)\s*[:.\-–—]?\s*",
        "",
        texto
    )
    texto = re.sub(
        r"^(?:da|das|de|do|dos)\s+",
        "",
        texto
    )
    texto = re.sub(
        r"[^a-z0-9]+",
        " ",
        texto
    )

    return " ".join(
        texto.split()
    )


def listar_topicos_equivalentes_com_questoes(
    concurso_id,
    topico_id
):
    concurso_id = int(
        concurso_id
    )
    topico_id = int(
        topico_id
    )

    with conectar() as conexao:
        origem = conexao.execute(
            """
            SELECT
                disciplina_id,
                nome
            FROM topicos
            WHERE id = ?
            """,
            (
                topico_id,
            )
        ).fetchone()

        if origem is None:
            return []

        candidatos = conexao.execute(
            """
            SELECT
                t.id,
                t.nome,
                COUNT(q.id) AS quantidade
            FROM topicos t
            JOIN questoes q
                ON q.topico_id = t.id
                AND q.ativa = 1
                AND COALESCE(q.excluida, 0) = 0
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = t.disciplina_id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
                AND COALESCE(tc.pausado, 0) = 0
            WHERE
                t.disciplina_id = ?
                AND t.id <> ?
            GROUP BY
                t.id,
                t.nome
            ORDER BY
                quantidade DESC,
                t.nome COLLATE NOCASE,
                t.id
            """,
            (
                concurso_id,
                concurso_id,
                int(
                    origem[0]
                ),
                topico_id,
            )
        ).fetchall()

    chave_origem = (
        _normalizar_nome_topico_equivalente(
            origem[1]
        )
    )

    if not chave_origem:
        return []

    return [
        {
            "topico_id": int(
                candidato[0]
            ),
            "nome": str(
                candidato[1]
            ),
            "quantidade": int(
                candidato[2]
                or 0
            ),
        }
        for candidato in candidatos
        if (
            _normalizar_nome_topico_equivalente(
                candidato[1]
            )
            == chave_origem
        )
    ]



def _normalizar_ids_ciclo_questoes(questoes_ids):
    """Normaliza IDs preservando a ordem e removendo duplicidades."""
    resultado = []
    vistos = set()
    for valor in questoes_ids or []:
        try:
            questao_id = int(valor)
        except (TypeError, ValueError):
            continue
        if questao_id <= 0 or questao_id in vistos:
            continue
        vistos.add(questao_id)
        resultado.append(questao_id)
    return resultado


def criar_ciclo_questoes(
    concurso_id,
    topico_id,
    questoes_ids,
    origem="topico_estudo",
    filtros=None,
):
    """Cria uma rodada persistente com um snapshot explícito de questões.

    O ciclo não substitui o histórico. Ele apenas controla quais itens daquele
    conjunto ainda precisam ser respondidos uma vez. Há no máximo um ciclo
    ativo por perfil+tópico.
    """
    concurso_id = int(concurso_id)
    topico_id = int(topico_id)
    ids = _normalizar_ids_ciclo_questoes(questoes_ids)
    if not ids:
        raise ValueError("O ciclo precisa conter ao menos uma questão.")

    with conectar() as conexao:
        existente = conexao.execute(
            """
            SELECT id
            FROM ciclos_questoes
            WHERE concurso_id = ? AND topico_id = ? AND status = 'ativo'
            ORDER BY id DESC
            LIMIT 1
            """,
            (concurso_id, topico_id),
        ).fetchone()
        if existente is not None:
            raise ValueError(
                "Já existe um ciclo de questões em andamento para este tópico."
            )

        placeholders = ",".join("?" for _ in ids)
        validas = conexao.execute(
            f"""
            SELECT id
            FROM questoes
            WHERE topico_id = ?
              AND ativa = 1
              AND COALESCE(excluida, 0) = 0
              AND id IN ({placeholders})
            """,
            (topico_id, *ids),
        ).fetchall()
        conjunto_validas = {int(linha[0]) for linha in validas}
        ids_validos = [qid for qid in ids if qid in conjunto_validas]
        if not ids_validos:
            raise ValueError(
                "Nenhuma das questões selecionadas está ativa neste tópico."
            )
        if len(ids_validos) != len(ids):
            raise ValueError(
                "O conjunto do ciclo contém questão inativa ou pertencente a outro tópico."
            )

        cursor = conexao.execute(
            """
            INSERT INTO ciclos_questoes (
                concurso_id,
                topico_id,
                origem,
                status,
                filtros_json
            )
            VALUES (?, ?, ?, 'ativo', ?)
            """,
            (
                concurso_id,
                topico_id,
                str(origem or "topico_estudo"),
                json.dumps(filtros or {}, ensure_ascii=False, default=str),
            ),
        )
        ciclo_id = int(cursor.lastrowid)
        conexao.executemany(
            """
            INSERT INTO ciclo_questoes_itens (
                ciclo_id,
                ordem,
                questao_id,
                estado
            )
            VALUES (?, ?, ?, 'pendente')
            """,
            [
                (ciclo_id, ordem, questao_id)
                for ordem, questao_id in enumerate(ids_validos, start=1)
            ],
        )

    return obter_estado_ciclo_questoes(ciclo_id)


def obter_estado_ciclo_questoes(ciclo_id):
    """Retorna progresso e IDs pendentes de um ciclo persistente."""
    ciclo_id = int(ciclo_id)
    with conectar() as conexao:
        ciclo = conexao.execute(
            """
            SELECT
                id, concurso_id, topico_id, origem, status,
                filtros_json, motivo_encerramento, criado_em, encerrado_em
            FROM ciclos_questoes
            WHERE id = ?
            """,
            (ciclo_id,),
        ).fetchone()
        if ciclo is None:
            return None

        linhas = conexao.execute(
            """
            SELECT
                ci.questao_id,
                ci.ordem,
                ci.estado,
                ci.respondida_em,
                ci.tentativa_id,
                CASE
                    WHEN q.id IS NOT NULL
                     AND q.ativa = 1
                     AND COALESCE(q.excluida, 0) = 0
                    THEN 1 ELSE 0
                END AS disponivel
            FROM ciclo_questoes_itens ci
            LEFT JOIN questoes q ON q.id = ci.questao_id
            WHERE ci.ciclo_id = ?
            ORDER BY ci.ordem
            """,
            (ciclo_id,),
        ).fetchall()

    ids_respondidas = [
        int(linha[0]) for linha in linhas if str(linha[2]) == "respondida"
    ]
    ids_pendentes = [
        int(linha[0])
        for linha in linhas
        if str(linha[2]) == "pendente" and bool(linha[5])
    ]
    ids_indisponiveis = [
        int(linha[0])
        for linha in linhas
        if str(linha[2]) == "pendente" and not bool(linha[5])
    ]
    total = len(linhas)
    respondidas = len(ids_respondidas)
    pendentes = len(ids_pendentes)
    percentual = (100.0 * respondidas / total) if total else 100.0

    filtros = {}
    try:
        filtros = json.loads(ciclo[5] or "{}")
        if not isinstance(filtros, dict):
            filtros = {}
    except Exception:
        filtros = {}

    return {
        "id": int(ciclo[0]),
        "concurso_id": int(ciclo[1]),
        "topico_id": int(ciclo[2]),
        "origem": ciclo[3] or "topico_estudo",
        "status": ciclo[4] or "ativo",
        "filtros": filtros,
        "motivo_encerramento": ciclo[6],
        "criado_em": ciclo[7],
        "encerrado_em": ciclo[8],
        "total": total,
        "respondidas": respondidas,
        "pendentes": pendentes,
        "indisponiveis": len(ids_indisponiveis),
        "percentual": percentual,
        "ids_respondidas": ids_respondidas,
        "ids_pendentes": ids_pendentes,
        "ids_indisponiveis": ids_indisponiveis,
        "concluido": str(ciclo[4]) == "concluido",
    }


def obter_ciclo_questoes_ativo(concurso_id, topico_id):
    concurso_id = int(concurso_id)
    topico_id = int(topico_id)
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT id
            FROM ciclos_questoes
            WHERE concurso_id = ? AND topico_id = ? AND status = 'ativo'
            ORDER BY id DESC
            LIMIT 1
            """,
            (concurso_id, topico_id),
        ).fetchone()
    if linha is None:
        return None
    return obter_estado_ciclo_questoes(int(linha[0]))


def marcar_questao_ciclo_respondida(ciclo_id, questao_id, tentativa_id=None):
    """Marca uma questão como coberta no ciclo após resposta efetiva.

    Pulos simples não chamam esta função. O segundo pulo convertido em erro é
    resposta efetiva e, portanto, fecha o item do ciclo.
    """
    ciclo_id = int(ciclo_id)
    questao_id = int(questao_id)
    tentativa_id = int(tentativa_id) if tentativa_id is not None else None

    with conectar() as conexao:
        ciclo = conexao.execute(
            "SELECT status FROM ciclos_questoes WHERE id = ?",
            (ciclo_id,),
        ).fetchone()
        if ciclo is None:
            raise ValueError("Ciclo de questões não encontrado.")
        if str(ciclo[0]) != "ativo":
            return obter_estado_ciclo_questoes(ciclo_id)

        conexao.execute(
            """
            UPDATE ciclo_questoes_itens
            SET
                estado = 'respondida',
                respondida_em = COALESCE(respondida_em, datetime('now', 'localtime')),
                tentativa_id = COALESCE(?, tentativa_id)
            WHERE ciclo_id = ? AND questao_id = ? AND estado = 'pendente'
            """,
            (tentativa_id, ciclo_id, questao_id),
        )

        pendentes_disponiveis = conexao.execute(
            """
            SELECT COUNT(*)
            FROM ciclo_questoes_itens ci
            JOIN questoes q ON q.id = ci.questao_id
            WHERE ci.ciclo_id = ?
              AND ci.estado = 'pendente'
              AND q.ativa = 1
              AND COALESCE(q.excluida, 0) = 0
            """,
            (ciclo_id,),
        ).fetchone()[0]

        if int(pendentes_disponiveis or 0) == 0:
            conexao.execute(
                """
                UPDATE ciclos_questoes
                SET
                    status = 'concluido',
                    motivo_encerramento = 'cobertura_completa',
                    encerrado_em = datetime('now', 'localtime')
                WHERE id = ? AND status = 'ativo'
                """,
                (ciclo_id,),
            )

    return obter_estado_ciclo_questoes(ciclo_id)


def encerrar_ciclo_questoes(ciclo_id, motivo="encerrado_manual"):
    """Encerra sem apagar o ciclo ou seus itens, preservando a auditoria."""
    ciclo_id = int(ciclo_id)
    with conectar() as conexao:
        conexao.execute(
            """
            UPDATE ciclos_questoes
            SET
                status = 'cancelado',
                motivo_encerramento = ?,
                encerrado_em = datetime('now', 'localtime')
            WHERE id = ? AND status = 'ativo'
            """,
            (str(motivo or "encerrado_manual"), ciclo_id),
        )
    return obter_estado_ciclo_questoes(ciclo_id)


def listar_questoes_resolucao(
    concurso_id=None,
    disciplina_id=None,
    topico_id=None,
    somente_ineditas=False,
    limite=None,
    aleatorio=False,
    tipo_questao=None
):
    """
    Lista questões aptas para uma sessão de resolução.

    Uma questão é considerada inédita quando ainda não existe resposta
    efetiva para ela no perfil informado. Registros pulados, cujo campo
    correta é NULL, não retiram a condição de inédita.
    """

    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    concurso_id = int(
        concurso_id
    )

    parametros = [
        concurso_id,
        concurso_id,
        concurso_id,
    ]

    filtros = [
        "q.ativa = 1"
    ]

    if disciplina_id is not None:
        filtros.append(
            "d.id = ?"
        )
        parametros.append(
            int(
                disciplina_id
            )
        )

    if topico_id is not None:
        filtros.append(
            "t.id = ?"
        )
        parametros.append(
            int(
                topico_id
            )
        )

    if tipo_questao:
        tipo_questao = normalizar_tipo_questao(tipo_questao)
        filtros.append("COALESCE(q.tipo_questao, 'MULTIPLA_ESCOLHA') = ?")
        parametros.append(tipo_questao)

    if somente_ineditas:
        filtros.append(
            """
            NOT EXISTS (
                SELECT 1
                FROM tentativas_questoes tq_inedita
                WHERE
                    tq_inedita.questao_id = q.id
                    AND tq_inedita.concurso_id = ?
                    AND tq_inedita.correta IS NOT NULL
            )
            """
        )
        parametros.append(
            concurso_id
        )

    ordem = (
        "RANDOM()"
        if aleatorio
        else (
            "d.nome COLLATE NOCASE, "
            "t.nome COLLATE NOCASE, "
            "q.id"
        )
    )

    limite_sql = ""

    if limite is not None:
        limite = max(
            1,
            int(
                limite
            )
        )
        limite_sql = "LIMIT ?"
        parametros.append(
            limite
        )

    with conectar() as conexao:
        linhas = conexao.execute(
            f"""
            SELECT
                q.id,
                q.topico_id,
                q.capitulo_id,
                d.id AS disciplina_id,
                d.nome AS disciplina,
                t.nome AS topico,
                COALESCE(c.nome, '') AS capitulo,
                q.enunciado,
                q.banca,
                q.ano,
                q.dificuldade,
                (
                    SELECT COUNT(*)
                    FROM tentativas_questoes tq
                    WHERE
                        tq.questao_id = q.id
                        AND tq.concurso_id = ?
                        AND tq.correta IS NOT NULL
                ) AS tentativas_anteriores,
                COALESCE(q.tipo_questao, 'MULTIPLA_ESCOLHA') AS tipo_questao
            FROM questoes q
            JOIN topicos t
                ON t.id = q.topico_id
            LEFT JOIN capitulos_topico c
                ON c.id = q.capitulo_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
                AND COALESCE(tc.pausado, 0) = 0
            WHERE
                {' AND '.join(filtros)}
            ORDER BY {ordem}
            {limite_sql}
            """,
            parametros
        ).fetchall()

    return [
        {
            "id": linha[0],
            "topico_id": linha[1],
            "capitulo_id": linha[2],
            "disciplina_id": linha[3],
            "disciplina": linha[4],
            "topico": linha[5],
            "capitulo": linha[6] or "",
            "enunciado": linha[7],
            "banca": linha[8] or "",
            "ano": linha[9],
            "dificuldade": (
                linha[10]
                or "Não informada"
            ),
            "tentativas_anteriores": int(
                linha[11] or 0
            ),
            "tipo_questao": linha[12] or "MULTIPLA_ESCOLHA",
            "inedita": (
                int(
                    linha[11] or 0
                ) == 0
            ),
        }
        for linha in linhas
    ]



def _media_ou_none(
    valores
):
    valores = [
        float(
            valor
        )
        for valor in valores
        if valor is not None
    ]

    if not valores:
        return None

    return (
        sum(
            valores
        )
        / len(
            valores
        )
    )


def iniciar_medicao_efetividade_sessao(
    sessao_id,
    configuracao
):
    """
    Congela a linha de base ANTES da primeira resposta da sessão.

    Sessões anteriores à instalação desta versão não são reconstruídas,
    porque não existe forma confiável de saber qual era exatamente o
    Índice de Domínio naquele instante.
    """

    sessao_id = int(
        sessao_id
    )

    configuracao = dict(
        configuracao
        or {}
    )

    concurso_id = int(
        configuracao.get(
            "concurso_id"
        )
        or obter_concurso_ativo()[0]
    )

    fila = list(
        configuracao.get(
            "fila"
        )
        or []
    )

    modo = str(
        configuracao.get(
            "modo"
        )
        or "Sessão de questões"
    )

    estrategia = dict(
        configuracao.get(
            "estrategia_adaptativa"
        )
        or {}
    )

    escopo = str(
        estrategia.get(
            "escopo"
        )
        or (
            configuracao.get(
                "topico_nome"
            )
            or configuracao.get(
                "disciplina_nome"
            )
            or "Perfil ativo"
        )
    )

    # Agrupa o plano efetivamente recebido pelo resolvedor.
    topicos_planejados = {}

    for item in fila:
        topico_id = item.get(
            "topico_id"
        )

        if topico_id is None:
            continue

        topico_id = int(
            topico_id
        )

        registro = topicos_planejados.setdefault(
            topico_id,
            {
                "topico_id": topico_id,
                "disciplina": str(
                    item.get(
                        "disciplina"
                    )
                    or "—"
                ),
                "topico": str(
                    item.get(
                        "topico"
                    )
                    or "—"
                ),
                "planejadas": 0,
                "motivos": {},
                "detalhes": [],
                "prioridades": [],
            }
        )

        registro[
            "planejadas"
        ] += 1

        motivo = str(
            item.get(
                "motivo_adaptativo_principal"
            )
            or (
                "seleção inteligente"
                if modo
                == "Sessão inteligente"
                else modo.lower()
            )
        )

        registro[
            "motivos"
        ][
            motivo
        ] = (
            registro[
                "motivos"
            ].get(
                motivo,
                0
            )
            + 1
        )

        detalhe = str(
            item.get(
                "motivo_adaptativo"
            )
            or item.get(
                "motivo_inteligente"
            )
            or ""
        ).strip()

        if (
            detalhe
            and detalhe
            not in registro[
                "detalhes"
            ]
        ):
            registro[
                "detalhes"
            ].append(
                detalhe
            )

        prioridade = item.get(
            "prioridade_topico"
        )

        if prioridade is not None:
            try:
                registro[
                    "prioridades"
                ].append(
                    float(
                        prioridade
                    )
                )
            except Exception:
                pass

    if not topicos_planejados:
        return None

    indices = (
        obter_indices_dominio_topicos(
            concurso_id
        )
    )

    linhas_topicos = []

    for topico_id, registro in (
        topicos_planejados.items()
    ):
        indice = indices.get(
            topico_id,
            {}
        )

        motivo_principal = max(
            registro[
                "motivos"
            ],
            key=lambda chave: (
                registro[
                    "motivos"
                ][
                    chave
                ],
                chave
            )
        )

        prioridade_media = (
            _media_ou_none(
                registro[
                    "prioridades"
                ]
            )
        )

        linhas_topicos.append({
            **registro,
            "motivo_principal": (
                motivo_principal
            ),
            "motivo_detalhado": (
                " | ".join(
                    registro[
                        "detalhes"
                    ][
                        :3
                    ]
                )
            ),
            "prioridade_adaptativa": (
                prioridade_media
            ),
            "dominio_antes": float(
                indice.get(
                    "score",
                    0.0
                )
                or 0.0
            ),
            "cobertura_antes": float(
                indice.get(
                    "cobertura",
                    0.0
                )
                or 0.0
            ),
            "recorrentes_antes": int(
                indice.get(
                    "recorrentes",
                    0
                )
                or 0
            ),
            "criticas_antes": int(
                indice.get(
                    "criticas",
                    0
                )
                or 0
            ),
        })

    dominio_medio = _media_ou_none([
        item[
            "dominio_antes"
        ]
        for item in linhas_topicos
    ])

    cobertura_media = (
        _media_ou_none([
            item[
                "cobertura_antes"
            ]
            for item in linhas_topicos
        ])
    )

    recorrentes_antes = sum(
        item[
            "recorrentes_antes"
        ]
        for item in linhas_topicos
    )

    criticas_antes = sum(
        item[
            "criticas_antes"
        ]
        for item in linhas_topicos
    )

    estrategia_resumida = {
        "escopo": escopo,
        "modo": modo,
        "composicao_topicos": (
            estrategia.get(
                "composicao_topicos",
                {}
            )
        ),
        "resumo_motivos": (
            estrategia.get(
                "resumo_motivos",
                {}
            )
        ),
        "pesos": (
            (
                estrategia.get(
                    "plano",
                    {}
                )
                or {}
            ).get(
                "pesos",
                {}
            )
        ),
    }

    with conectar() as conexao:
        conexao.execute(
            """
            INSERT OR REPLACE INTO efetividade_sessoes (
                sessao_id,
                concurso_id,
                modo,
                escopo,
                criado_em,
                finalizado_em,
                concluida,
                topicos,
                respostas,
                acertos,
                desempenho,
                tempo_segundos,
                dominio_medio_antes,
                dominio_medio_depois,
                cobertura_media_antes,
                cobertura_media_depois,
                recorrentes_antes,
                recorrentes_depois,
                criticas_antes,
                criticas_depois,
                estrategia_json,
                versao_algoritmo
            )
            VALUES (
                ?,
                ?,
                ?,
                ?,
                datetime(
                    'now',
                    'localtime'
                ),
                NULL,
                0,
                ?,
                0,
                0,
                NULL,
                0,
                ?,
                NULL,
                ?,
                NULL,
                ?,
                0,
                ?,
                0,
                ?,
                'efetividade_v1'
            )
            """,
            (
                sessao_id,
                concurso_id,
                modo,
                escopo,
                len(
                    linhas_topicos
                ),
                dominio_medio,
                cobertura_media,
                recorrentes_antes,
                criticas_antes,
                json.dumps(
                    estrategia_resumida,
                    ensure_ascii=False,
                    default=str
                ),
            )
        )

        conexao.execute(
            """
            DELETE FROM efetividade_topicos_sessao
            WHERE sessao_id = ?
            """,
            (
                sessao_id,
            )
        )

        for item in linhas_topicos:
            conexao.execute(
                """
                INSERT INTO efetividade_topicos_sessao (
                    sessao_id,
                    topico_id,
                    disciplina_snapshot,
                    topico_snapshot,
                    motivo_principal,
                    motivo_detalhado,
                    prioridade_adaptativa,
                    planejadas,
                    respostas,
                    acertos,
                    tempo_segundos,
                    dominio_antes,
                    dominio_depois,
                    cobertura_antes,
                    cobertura_depois,
                    recorrentes_antes,
                    recorrentes_depois,
                    criticas_antes,
                    criticas_depois
                )
                VALUES (
                    ?,
                    ?,
                    ?,
                    ?,
                    ?,
                    ?,
                    ?,
                    ?,
                    0,
                    0,
                    0,
                    ?,
                    NULL,
                    ?,
                    NULL,
                    ?,
                    0,
                    ?,
                    0
                )
                """,
                (
                    sessao_id,
                    item[
                        "topico_id"
                    ],
                    item[
                        "disciplina"
                    ],
                    item[
                        "topico"
                    ],
                    item[
                        "motivo_principal"
                    ],
                    item[
                        "motivo_detalhado"
                    ],
                    item[
                        "prioridade_adaptativa"
                    ],
                    item[
                        "planejadas"
                    ],
                    item[
                        "dominio_antes"
                    ],
                    item[
                        "cobertura_antes"
                    ],
                    item[
                        "recorrentes_antes"
                    ],
                    item[
                        "criticas_antes"
                    ],
                )
            )

    return {
        "sessao_id": sessao_id,
        "topicos": len(
            linhas_topicos
        ),
        "dominio_medio_antes": (
            dominio_medio
        ),
        "cobertura_media_antes": (
            cobertura_media
        ),
        "recorrentes_antes": (
            recorrentes_antes
        ),
        "criticas_antes": (
            criticas_antes
        ),
    }


def finalizar_medicao_efetividade_sessao(
    sessao_id
):
    sessao_id = int(
        sessao_id
    )

    with conectar() as conexao:
        cabecalho = conexao.execute(
            """
            SELECT
                concurso_id
            FROM efetividade_sessoes
            WHERE sessao_id = ?
            """,
            (
                sessao_id,
            )
        ).fetchone()

        if cabecalho is None:
            return None

        concurso_id = cabecalho[0]

        linhas_base = conexao.execute(
            """
            SELECT
                topico_id
            FROM efetividade_topicos_sessao
            WHERE sessao_id = ?
            """,
            (
                sessao_id,
            )
        ).fetchall()

        sessao = conexao.execute(
            """
            SELECT
                concluida
            FROM sessoes_questoes
            WHERE id = ?
            """,
            (
                sessao_id,
            )
        ).fetchone()

    if concurso_id is None:
        return None

    concurso_id = int(
        concurso_id
    )

    indices = obter_indices_dominio_topicos(
        concurso_id
    )

    topicos_ids = [
        int(
            linha[0]
        )
        for linha in linhas_base
        if linha[0] is not None
    ]

    with conectar() as conexao:
        desempenho_topico = conexao.execute(
            """
            SELECT
                COALESCE(
                    tq.topico_id_snapshot,
                    q.topico_id
                ) AS topico_ref,
                COUNT(
                    CASE
                        WHEN tq.correta IS NOT NULL
                        THEN 1
                    END
                ) AS respostas,
                SUM(
                    CASE
                        WHEN tq.correta = 1
                        THEN 1
                        ELSE 0
                    END
                ) AS acertos,
                SUM(
                    CASE
                        WHEN tq.correta IS NOT NULL
                        THEN COALESCE(
                            tq.tempo_segundos,
                            0
                        )
                        ELSE 0
                    END
                ) AS tempo_segundos
            FROM tentativas_questoes tq
            LEFT JOIN questoes q
                ON q.id = tq.questao_id
            WHERE tq.sessao_id = ?
            GROUP BY
                topico_ref
            """,
            (
                sessao_id,
            )
        ).fetchall()

        mapa_desempenho = {
            int(
                linha[0]
            ): {
                "respostas": int(
                    linha[1]
                    or 0
                ),
                "acertos": int(
                    linha[2]
                    or 0
                ),
                "tempo_segundos": int(
                    linha[3]
                    or 0
                ),
            }
            for linha in desempenho_topico
            if linha[0] is not None
        }

        for topico_id in topicos_ids:
            indice = indices.get(
                topico_id,
                {}
            )

            resultado = mapa_desempenho.get(
                topico_id,
                {
                    "respostas": 0,
                    "acertos": 0,
                    "tempo_segundos": 0,
                }
            )

            conexao.execute(
                """
                UPDATE efetividade_topicos_sessao
                SET
                    respostas = ?,
                    acertos = ?,
                    tempo_segundos = ?,
                    dominio_depois = ?,
                    cobertura_depois = ?,
                    recorrentes_depois = ?,
                    criticas_depois = ?
                WHERE
                    sessao_id = ?
                    AND topico_id = ?
                """,
                (
                    resultado[
                        "respostas"
                    ],
                    resultado[
                        "acertos"
                    ],
                    resultado[
                        "tempo_segundos"
                    ],
                    float(
                        indice.get(
                            "score",
                            0.0
                        )
                        or 0.0
                    ),
                    float(
                        indice.get(
                            "cobertura",
                            0.0
                        )
                        or 0.0
                    ),
                    int(
                        indice.get(
                            "recorrentes",
                            0
                        )
                        or 0
                    ),
                    int(
                        indice.get(
                            "criticas",
                            0
                        )
                        or 0
                    ),
                    sessao_id,
                    topico_id,
                )
            )

        linhas_finais = conexao.execute(
            """
            SELECT
                dominio_antes,
                dominio_depois,
                cobertura_antes,
                cobertura_depois,
                recorrentes_antes,
                recorrentes_depois,
                criticas_antes,
                criticas_depois,
                respostas,
                acertos,
                tempo_segundos
            FROM efetividade_topicos_sessao
            WHERE sessao_id = ?
            """,
            (
                sessao_id,
            )
        ).fetchall()

        dominio_antes = _media_ou_none([
            linha[0]
            for linha in linhas_finais
        ])
        dominio_depois = _media_ou_none([
            linha[1]
            for linha in linhas_finais
        ])
        cobertura_antes = _media_ou_none([
            linha[2]
            for linha in linhas_finais
        ])
        cobertura_depois = _media_ou_none([
            linha[3]
            for linha in linhas_finais
        ])

        recorrentes_antes = sum(
            int(
                linha[4]
                or 0
            )
            for linha in linhas_finais
        )
        recorrentes_depois = sum(
            int(
                linha[5]
                or 0
            )
            for linha in linhas_finais
        )
        criticas_antes = sum(
            int(
                linha[6]
                or 0
            )
            for linha in linhas_finais
        )
        criticas_depois = sum(
            int(
                linha[7]
                or 0
            )
            for linha in linhas_finais
        )

        respostas = sum(
            int(
                linha[8]
                or 0
            )
            for linha in linhas_finais
        )
        acertos = sum(
            int(
                linha[9]
                or 0
            )
            for linha in linhas_finais
        )
        tempo_segundos = sum(
            int(
                linha[10]
                or 0
            )
            for linha in linhas_finais
        )

        desempenho = (
            100.0
            * acertos
            / respostas
            if respostas > 0
            else None
        )

        concluida = bool(
            sessao[0]
        ) if sessao is not None else False

        conexao.execute(
            """
            UPDATE efetividade_sessoes
            SET
                finalizado_em = datetime(
                    'now',
                    'localtime'
                ),
                concluida = ?,
                topicos = ?,
                respostas = ?,
                acertos = ?,
                desempenho = ?,
                tempo_segundos = ?,
                dominio_medio_antes = ?,
                dominio_medio_depois = ?,
                cobertura_media_antes = ?,
                cobertura_media_depois = ?,
                recorrentes_antes = ?,
                recorrentes_depois = ?,
                criticas_antes = ?,
                criticas_depois = ?
            WHERE sessao_id = ?
            """,
            (
                1 if concluida else 0,
                len(
                    linhas_finais
                ),
                respostas,
                acertos,
                desempenho,
                tempo_segundos,
                dominio_antes,
                dominio_depois,
                cobertura_antes,
                cobertura_depois,
                recorrentes_antes,
                recorrentes_depois,
                criticas_antes,
                criticas_depois,
                sessao_id,
            )
        )

    return obter_efetividade_sessao(
        sessao_id
    )


def obter_efetividade_sessao(
    sessao_id
):
    sessao_id = int(
        sessao_id
    )

    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT
                es.sessao_id,
                es.concurso_id,
                es.modo,
                es.escopo,
                es.criado_em,
                es.finalizado_em,
                es.concluida,
                es.topicos,
                es.respostas,
                es.acertos,
                es.desempenho,
                es.tempo_segundos,
                es.dominio_medio_antes,
                es.dominio_medio_depois,
                es.cobertura_media_antes,
                es.cobertura_media_depois,
                es.recorrentes_antes,
                es.recorrentes_depois,
                es.criticas_antes,
                es.criticas_depois,
                es.estrategia_json
            FROM efetividade_sessoes es
            WHERE es.sessao_id = ?
            """,
            (
                sessao_id,
            )
        ).fetchone()

        if linha is None:
            return None

        topicos = conexao.execute(
            """
            SELECT
                topico_id,
                disciplina_snapshot,
                topico_snapshot,
                motivo_principal,
                motivo_detalhado,
                prioridade_adaptativa,
                planejadas,
                respostas,
                acertos,
                tempo_segundos,
                dominio_antes,
                dominio_depois,
                cobertura_antes,
                cobertura_depois,
                recorrentes_antes,
                recorrentes_depois,
                criticas_antes,
                criticas_depois
            FROM efetividade_topicos_sessao
            WHERE sessao_id = ?
            ORDER BY
                prioridade_adaptativa DESC,
                disciplina_snapshot COLLATE NOCASE,
                topico_snapshot COLLATE NOCASE
            """,
            (
                sessao_id,
            )
        ).fetchall()

    try:
        estrategia = json.loads(
            linha[20]
            or "{}"
        )
    except Exception:
        estrategia = {}

    def delta(
        antes,
        depois
    ):
        if (
            antes is None
            or depois is None
        ):
            return None

        return float(
            depois
        ) - float(
            antes
        )

    dados_topicos = []

    for item in topicos:
        respostas = int(
            item[7]
            or 0
        )
        acertos = int(
            item[8]
            or 0
        )

        dados_topicos.append({
            "topico_id": item[0],
            "disciplina": (
                item[1]
                or "—"
            ),
            "topico": (
                item[2]
                or "—"
            ),
            "motivo_principal": (
                item[3]
                or "—"
            ),
            "motivo_detalhado": (
                item[4]
                or ""
            ),
            "prioridade_adaptativa": (
                item[5]
            ),
            "planejadas": int(
                item[6]
                or 0
            ),
            "respostas": respostas,
            "acertos": acertos,
            "desempenho": (
                100.0
                * acertos
                / respostas
                if respostas > 0
                else None
            ),
            "tempo_segundos": int(
                item[9]
                or 0
            ),
            "dominio_antes": item[10],
            "dominio_depois": item[11],
            "delta_dominio": delta(
                item[10],
                item[11]
            ),
            "cobertura_antes": item[12],
            "cobertura_depois": item[13],
            "delta_cobertura": delta(
                item[12],
                item[13]
            ),
            "recorrentes_antes": int(
                item[14]
                or 0
            ),
            "recorrentes_depois": int(
                item[15]
                or 0
            ),
            "delta_recorrentes": (
                int(
                    item[14]
                    or 0
                )
                - int(
                    item[15]
                    or 0
                )
            ),
            "criticas_antes": int(
                item[16]
                or 0
            ),
            "criticas_depois": int(
                item[17]
                or 0
            ),
            "delta_criticas": (
                int(
                    item[16]
                    or 0
                )
                - int(
                    item[17]
                    or 0
                )
            ),
        })

    return {
        "sessao_id": int(
            linha[0]
        ),
        "concurso_id": linha[1],
        "modo": (
            linha[2]
            or "—"
        ),
        "escopo": (
            linha[3]
            or "—"
        ),
        "criado_em": linha[4],
        "finalizado_em": linha[5],
        "concluida": bool(
            linha[6]
        ),
        "topicos_quantidade": int(
            linha[7]
            or 0
        ),
        "respostas": int(
            linha[8]
            or 0
        ),
        "acertos": int(
            linha[9]
            or 0
        ),
        "desempenho": linha[10],
        "tempo_segundos": int(
            linha[11]
            or 0
        ),
        "tempo_medio_questao": (
            float(
                linha[11]
                or 0
            )
            / int(
                linha[8]
                or 0
            )
            if int(
                linha[8]
                or 0
            ) > 0
            else None
        ),
        "dominio_antes": linha[12],
        "dominio_depois": linha[13],
        "delta_dominio": delta(
            linha[12],
            linha[13]
        ),
        "cobertura_antes": linha[14],
        "cobertura_depois": linha[15],
        "delta_cobertura": delta(
            linha[14],
            linha[15]
        ),
        "recorrentes_antes": int(
            linha[16]
            or 0
        ),
        "recorrentes_depois": int(
            linha[17]
            or 0
        ),
        "delta_recorrentes": (
            int(
                linha[16]
                or 0
            )
            - int(
                linha[17]
                or 0
            )
        ),
        "criticas_antes": int(
            linha[18]
            or 0
        ),
        "criticas_depois": int(
            linha[19]
            or 0
        ),
        "delta_criticas": (
            int(
                linha[18]
                or 0
            )
            - int(
                linha[19]
                or 0
            )
        ),
        "estrategia": estrategia,
        "topicos": dados_topicos,
    }


def obter_central_efetividade(
    concurso_id=None,
    dias=90,
    somente_adaptativas=True
):
    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    concurso_id = int(
        concurso_id
    )

    parametros = [
        concurso_id,
    ]

    filtros = [
        "es.finalizado_em IS NOT NULL"
    ]

    if somente_adaptativas:
        filtros.append(
            "es.modo = 'Treino adaptativo'"
        )

    if dias is not None:
        dias = max(
            1,
            int(
                dias
            )
        )

        filtros.append(
            "date(es.criado_em) >= date('now', ?)"
        )
        parametros.append(
            f"-{dias} days"
        )

    with conectar() as conexao:
        ids_linhas = conexao.execute(
            f"""
            SELECT
                es.sessao_id
            FROM efetividade_sessoes es
            WHERE
                es.concurso_id = ?
                AND {' AND '.join(filtros)}
            ORDER BY
                es.criado_em DESC,
                es.sessao_id DESC
            """,
            parametros
        ).fetchall()

    sessoes = [
        obter_efetividade_sessao(
            linha[0]
        )
        for linha in ids_linhas
    ]

    sessoes = [
        item
        for item in sessoes
        if item is not None
    ]

    total_sessoes = len(
        sessoes
    )

    respostas = sum(
        item[
            "respostas"
        ]
        for item in sessoes
    )

    acertos = sum(
        item[
            "acertos"
        ]
        for item in sessoes
    )

    tempo_segundos = sum(
        item[
            "tempo_segundos"
        ]
        for item in sessoes
    )

    desempenho = (
        100.0
        * acertos
        / respostas
        if respostas > 0
        else None
    )

    todos_topicos = [
        topico
        for sessao in sessoes
        for topico in sessao[
            "topicos"
        ]
    ]

    delta_dominio = _media_ou_none([
        item[
            "delta_dominio"
        ]
        for item in todos_topicos
    ])

    delta_cobertura = _media_ou_none([
        item[
            "delta_cobertura"
        ]
        for item in todos_topicos
    ])

    delta_recorrentes = sum(
        item[
            "delta_recorrentes"
        ]
        for item in todos_topicos
    )

    delta_criticas = sum(
        item[
            "delta_criticas"
        ]
        for item in todos_topicos
    )

    tempo_medio = (
        tempo_segundos
        / respostas
        if respostas > 0
        else None
    )

    # --------------------------------------------------------
    # EFETIVIDADE POR MOTIVO DE SELEÇÃO
    # --------------------------------------------------------

    motivos = {}

    for sessao in sessoes:
        if sessao[
            "modo"
        ] != "Treino adaptativo":
            continue

        for topico in sessao[
            "topicos"
        ]:
            motivo = topico[
                "motivo_principal"
            ]

            info = motivos.setdefault(
                motivo,
                {
                    "motivo": motivo,
                    "sessoes_ids": set(),
                    "planejadas": 0,
                    "respostas": 0,
                    "acertos": 0,
                    "delta_dominio_lista": [],
                    "delta_cobertura_lista": [],
                    "delta_recorrentes": 0,
                    "delta_criticas": 0,
                }
            )

            info[
                "sessoes_ids"
            ].add(
                sessao[
                    "sessao_id"
                ]
            )
            info[
                "planejadas"
            ] += topico[
                "planejadas"
            ]
            info[
                "respostas"
            ] += topico[
                "respostas"
            ]
            info[
                "acertos"
            ] += topico[
                "acertos"
            ]

            if topico[
                "delta_dominio"
            ] is not None:
                info[
                    "delta_dominio_lista"
                ].append(
                    topico[
                        "delta_dominio"
                    ]
                )

            if topico[
                "delta_cobertura"
            ] is not None:
                info[
                    "delta_cobertura_lista"
                ].append(
                    topico[
                        "delta_cobertura"
                    ]
                )

            info[
                "delta_recorrentes"
            ] += topico[
                "delta_recorrentes"
            ]
            info[
                "delta_criticas"
            ] += topico[
                "delta_criticas"
            ]

    motivos_lista = []

    for motivo, info in motivos.items():
        respostas_motivo = info[
            "respostas"
        ]
        acertos_motivo = info[
            "acertos"
        ]

        motivos_lista.append({
            "motivo": motivo,
            "sessoes": len(
                info[
                    "sessoes_ids"
                ]
            ),
            "planejadas": info[
                "planejadas"
            ],
            "respostas": (
                respostas_motivo
            ),
            "acertos": acertos_motivo,
            "desempenho": (
                100.0
                * acertos_motivo
                / respostas_motivo
                if respostas_motivo > 0
                else None
            ),
            "delta_dominio": (
                _media_ou_none(
                    info[
                        "delta_dominio_lista"
                    ]
                )
            ),
            "delta_cobertura": (
                _media_ou_none(
                    info[
                        "delta_cobertura_lista"
                    ]
                )
            ),
            "delta_recorrentes": info[
                "delta_recorrentes"
            ],
            "delta_criticas": info[
                "delta_criticas"
            ],
        })

    motivos_lista.sort(
        key=lambda item: (
            -item[
                "respostas"
            ],
            item[
                "motivo"
            ].lower(),
        )
    )

    # --------------------------------------------------------
    # BASE DE CALIBRAÇÃO
    # --------------------------------------------------------

    adaptativas = [
        item
        for item in sessoes
        if item[
            "modo"
        ] == "Treino adaptativo"
    ]

    respostas_adaptativas = sum(
        item[
            "respostas"
        ]
        for item in adaptativas
    )

    quantidade_adaptativas = len(
        adaptativas
    )

    if (
        quantidade_adaptativas < 3
        or respostas_adaptativas < 50
    ):
        confianca = "Insuficiente"
        status = "Coletando base"
        orientacao = (
            "Mantenha os pesos atuais. Ainda há pouca evidência "
            "para avaliar a estratégia adaptativa."
        )

    elif (
        quantidade_adaptativas < 8
        or respostas_adaptativas < 150
    ):
        confianca = "Inicial"
        status = "Base inicial"
        orientacao = (
            "Já existem sinais úteis, mas ainda não é recomendável "
            "alterar automaticamente os pesos."
        )

    elif (
        quantidade_adaptativas < 20
        or respostas_adaptativas < 500
    ):
        confianca = "Moderada"
        status = "Base moderada"
        orientacao = (
            "A amostra já permite comparar motivos de seleção com "
            "mais segurança; alterações ainda devem ser manuais e graduais."
        )

    else:
        confianca = "Forte"
        status = "Base robusta"
        orientacao = (
            "Há volume suficiente para uma futura rotina assistida de "
            "calibração, mantendo confirmação explícita do usuário."
        )

    observacoes = []

    for item in motivos_lista:
        if (
            item[
                "respostas"
            ] < 20
        ):
            continue

        desempenho_motivo = item[
            "desempenho"
        ]
        delta_dom = item[
            "delta_dominio"
        ]
        delta_cob = item[
            "delta_cobertura"
        ]

        if (
            desempenho_motivo is not None
            and desempenho_motivo < 60.0
        ):
            observacoes.append(
                (
                    f"{item['motivo']}: desempenho de "
                    f"{desempenho_motivo:.0f}% indica dificuldade real "
                    "nas questões selecionadas."
                )
            )

        elif (
            delta_dom is not None
            and delta_dom >= 4.0
        ):
            observacoes.append(
                (
                    f"{item['motivo']}: ganho médio de domínio de "
                    f"{delta_dom:+.1f} ponto(s) por tópico."
                )
            )

        elif (
            delta_cob is not None
            and delta_cob >= 10.0
        ):
            observacoes.append(
                (
                    f"{item['motivo']}: ampliou a cobertura em média "
                    f"{delta_cob:+.1f} p.p. por tópico."
                )
            )

    if not observacoes:
        observacoes.append(
            (
                "A central ainda está acumulando sessões para identificar "
                "padrões confiáveis por motivo de seleção."
            )
        )

    return {
        "periodo_dias": dias,
        "somente_adaptativas": bool(
            somente_adaptativas
        ),
        "sessoes": sessoes,
        "motivos": motivos_lista,
        "resumo": {
            "sessoes": total_sessoes,
            "respostas": respostas,
            "acertos": acertos,
            "desempenho": desempenho,
            "delta_dominio": (
                delta_dominio
            ),
            "delta_cobertura": (
                delta_cobertura
            ),
            "delta_recorrentes": (
                delta_recorrentes
            ),
            "delta_criticas": (
                delta_criticas
            ),
            "tempo_segundos": (
                tempo_segundos
            ),
            "tempo_medio_questao": (
                tempo_medio
            ),
        },
        "calibracao": {
            "status": status,
            "confianca": confianca,
            "sessoes_adaptativas": (
                quantidade_adaptativas
            ),
            "respostas_adaptativas": (
                respostas_adaptativas
            ),
            "orientacao": orientacao,
            "observacoes": observacoes[
                :5
            ],
            "versao_selecao": "adaptativa_v2",
            "pesos_atuais": {
                "Domínio frágil": 20,
                "Erros/recuperação": 18,
                "Evidência": 15,
                "Variedade": 12,
                "Estabilidade": 10,
                "Recência": 8,
                "Urgência": 10,
                "Importância": 7,
            },
        },
    }


def iniciar_sessao_questoes(
    concurso_id,
    modo,
    objetivo,
    origem=None,
    contexto=None,
    versao_motor="sessao_unificado_v1"
):
    """Cria uma sessão no motor unificado.

    ``modo`` é o rótulo humano exibido na interface; ``origem`` é o código
    estável usado pela inteligência (manual, revisao_inteligente,
    treino_adaptativo, simulado, algoritmo_v5 etc.).
    """
    concurso_id = int(concurso_id)
    objetivo = max(1, int(objetivo))
    origem = str(origem or "manual").strip().lower() or "manual"
    versao_motor = str(versao_motor or "sessao_unificado_v1").strip()

    try:
        contexto_json = json.dumps(
            contexto or {},
            ensure_ascii=False,
            default=str,
        )
    except Exception:
        contexto_json = "{}"

    with conectar() as conexao:
        concurso = conexao.execute(
            "SELECT 1 FROM concursos WHERE id = ?",
            (concurso_id,),
        ).fetchone()

        if concurso is None:
            raise ValueError("O perfil informado não existe.")

        cursor = conexao.execute(
            """
            INSERT INTO sessoes_questoes (
                concurso_id,
                iniciado_em,
                modo,
                objetivo,
                concluida,
                origem,
                contexto_json,
                versao_motor
            )
            VALUES (
                ?,
                datetime('now', 'localtime'),
                ?,
                ?,
                0,
                ?,
                ?,
                ?
            )
            """,
            (
                concurso_id,
                str(modo or "Aleatórias"),
                objetivo,
                origem,
                contexto_json,
                versao_motor,
            ),
        )

        return cursor.lastrowid


def registrar_fila_sessao_questoes(sessao_id, fila):
    """Congela a fila e a classificação de cada questão antes da resolução."""
    sessao_id = int(sessao_id)
    fila = list(fila or [])

    if not fila:
        return 0

    with conectar() as conexao:
        sessao = conexao.execute(
            "SELECT encerrado_em FROM sessoes_questoes WHERE id = ?",
            (sessao_id,),
        ).fetchone()

        if sessao is None:
            raise ValueError("A sessão de questões não existe.")

        if sessao[0] is not None:
            raise ValueError("A sessão de questões já foi encerrada.")

        existente = int(
            conexao.execute(
                "SELECT COUNT(*) FROM itens_sessao_questoes WHERE sessao_id = ?",
                (sessao_id,),
            ).fetchone()[0]
            or 0
        )

        if existente:
            return existente

        gravadas = 0

        for ordem, item in enumerate(fila, start=1):
            questao_id = int(item.get("id"))
            questao = conexao.execute(
                """
                SELECT
                    q.id,
                    q.topico_id,
                    q.capitulo_id,
                    d.id,
                    d.nome,
                    t.nome,
                    c.nome,
                    q.enunciado,
                    q.explicacao,
                    q.banca,
                    q.ano,
                    q.fonte,
                    q.dificuldade
                FROM questoes q
                JOIN topicos t
                    ON t.id = q.topico_id
                JOIN disciplinas d
                    ON d.id = t.disciplina_id
                LEFT JOIN capitulos_topico c
                    ON c.id = q.capitulo_id
                WHERE q.id = ?
                """,
                (questao_id,),
            ).fetchone()

            if questao is None:
                raise ValueError(
                    f"A questão {questao_id} da fila não existe."
                )

            alternativas_linhas = conexao.execute(
                """
                SELECT letra, texto, correta, ordem
                FROM alternativas_questoes
                WHERE questao_id = ?
                ORDER BY ordem, letra
                """,
                (questao_id,),
            ).fetchall()

            alternativas = [
                {
                    "letra": str(alternativa[0]).strip().upper(),
                    "texto": alternativa[1],
                    "correta": bool(alternativa[2]),
                    "ordem": int(alternativa[3]),
                }
                for alternativa in alternativas_linhas
            ]

            gabarito = next(
                (
                    alternativa["letra"]
                    for alternativa in alternativas
                    if alternativa["correta"]
                ),
                None,
            )

            try:
                contexto_item = json.dumps(
                    item,
                    ensure_ascii=False,
                    default=str,
                )
            except Exception:
                contexto_item = "{}"

            conexao.execute(
                """
                INSERT INTO itens_sessao_questoes (
                    sessao_id,
                    ordem,
                    questao_id,
                    estado,
                    questao_id_snapshot,
                    topico_id_snapshot,
                    capitulo_id_snapshot,
                    disciplina_id_snapshot,
                    disciplina_snapshot,
                    topico_snapshot,
                    capitulo_snapshot,
                    enunciado_snapshot,
                    alternativas_snapshot,
                    gabarito_snapshot,
                    explicacao_snapshot,
                    banca_snapshot,
                    ano_snapshot,
                    fonte_snapshot,
                    dificuldade_snapshot,
                    contexto_selecao_json
                )
                VALUES (
                    ?, ?, ?, 'planejada',
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    sessao_id,
                    ordem,
                    questao_id,
                    questao[0],
                    questao[1],
                    questao[2],
                    questao[3],
                    questao[4],
                    questao[5],
                    questao[6] or "",
                    questao[7],
                    json.dumps(alternativas, ensure_ascii=False),
                    gabarito,
                    questao[8] or "",
                    questao[9] or "",
                    questao[10],
                    questao[11] or "",
                    questao[12] or "Não informada",
                    contexto_item,
                ),
            )
            gravadas += 1

        return gravadas


def marcar_item_sessao_apresentado(sessao_id, ordem, questao_id=None):
    """Registra o instante em que a questão ficou visível na tela."""
    sessao_id = int(sessao_id)
    ordem = int(ordem)

    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT id, questao_id_snapshot, estado
            FROM itens_sessao_questoes
            WHERE sessao_id = ? AND ordem = ?
            """,
            (sessao_id, ordem),
        ).fetchone()

        if linha is None:
            return None

        if (
            questao_id is not None
            and int(linha[1]) != int(questao_id)
        ):
            raise ValueError(
                "A questão apresentada não corresponde à fila congelada."
            )

        if linha[2] == "planejada":
            conexao.execute(
                """
                UPDATE itens_sessao_questoes
                SET
                    estado = 'apresentada',
                    apresentada_em = datetime('now', 'localtime')
                WHERE id = ?
                """,
                (int(linha[0]),),
            )

        return int(linha[0])


def obter_itens_sessao_questoes(sessao_id):
    """Retorna a telemetria item a item do motor unificado."""
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                id,
                ordem,
                questao_id_snapshot,
                estado,
                planejada_em,
                apresentada_em,
                finalizada_em,
                tempo_segundos,
                disciplina_snapshot,
                topico_snapshot,
                capitulo_snapshot,
                dificuldade_snapshot,
                enunciado_snapshot,
                gabarito_snapshot
            FROM itens_sessao_questoes
            WHERE sessao_id = ?
            ORDER BY ordem
            """,
            (int(sessao_id),),
        ).fetchall()

    return [
        {
            "item_id": linha[0],
            "ordem": linha[1],
            "questao_id": linha[2],
            "estado": linha[3],
            "planejada_em": linha[4],
            "apresentada_em": linha[5],
            "finalizada_em": linha[6],
            "tempo_segundos": linha[7],
            "disciplina": linha[8] or "",
            "topico": linha[9] or "",
            "capitulo": linha[10] or "",
            "dificuldade": linha[11] or "Não informada",
            "enunciado": linha[12] or "",
            "gabarito": linha[13] or "",
        }
        for linha in linhas
    ]


def registrar_tentativa_questao(
    sessao_id,
    questao_id,
    concurso_id,
    alternativa_marcada=None,
    marcada_duvida=False,
    tempo_segundos=None,
    item_sessao_id=None,
    tratar_pulo_como_erro=False,
):
    sessao_id = int(sessao_id)
    questao_id = int(questao_id)
    concurso_id = int(concurso_id)

    alternativa = (
        str(alternativa_marcada).strip().upper()
        if alternativa_marcada
        else None
    )

    # Mantém o commit/rollback transacional do sqlite e fecha o handle ao sair.
    # Isso é especialmente importante nos testes com bancos temporários no
    # Windows, onde um handle vivo impede a remoção do arquivo.
    with closing(conectar()) as conexao, conexao:
        sessao = conexao.execute(
            """
            SELECT concurso_id, encerrado_em
            FROM sessoes_questoes
            WHERE id = ?
            """,
            (sessao_id,),
        ).fetchone()

        if sessao is None:
            raise ValueError("A sessão de questões não existe.")

        if sessao[1] is not None:
            raise ValueError("A sessão de questões já foi encerrada.")

        if sessao[0] is not None and int(sessao[0]) != concurso_id:
            raise ValueError("A sessão pertence a outro perfil.")

        if item_sessao_id is None:
            pendente = conexao.execute(
                """
                SELECT id
                FROM itens_sessao_questoes
                WHERE
                    sessao_id = ?
                    AND questao_id_snapshot = ?
                    AND estado IN ('apresentada', 'planejada')
                ORDER BY
                    CASE estado
                        WHEN 'apresentada' THEN 0
                        ELSE 1
                    END,
                    ordem
                LIMIT 1
                """,
                (sessao_id, questao_id),
            ).fetchone()
            item_sessao_id = int(pendente[0]) if pendente else None
        else:
            item_sessao_id = int(item_sessao_id)

        if item_sessao_id is not None:
            item_linha = conexao.execute(
                """
                SELECT questao_id_snapshot, estado
                FROM itens_sessao_questoes
                WHERE id = ? AND sessao_id = ?
                """,
                (item_sessao_id, sessao_id),
            ).fetchone()

            if (
                item_linha is None
                or int(item_linha[0]) != questao_id
            ):
                raise ValueError(
                    "O item da sessão não corresponde à questão respondida."
                )

            if item_linha[1] == "planejada":
                conexao.execute(
                    """
                    UPDATE itens_sessao_questoes
                    SET
                        estado = 'apresentada',
                        apresentada_em = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (item_sessao_id,),
                )

        questao = conexao.execute(
            """
            SELECT
                q.id,
                q.topico_id,
                d.id AS disciplina_id,
                d.nome AS disciplina,
                t.nome AS topico,
                q.enunciado,
                q.explicacao,
                q.banca,
                q.ano,
                q.fonte,
                q.dificuldade,
                q.ativa
            FROM questoes q
            JOIN topicos t
                ON t.id = q.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            WHERE q.id = ?
            """,
            (questao_id,),
        ).fetchone()

        if questao is None:
            raise ValueError("A questão não existe.")

        if not bool(questao[11]):
            raise ValueError(
                "A questão está arquivada e não pode receber novas tentativas."
            )

        alternativas_linhas = conexao.execute(
            """
            SELECT letra, texto, correta, ordem
            FROM alternativas_questoes
            WHERE questao_id = ?
            ORDER BY ordem, letra
            """,
            (questao_id,),
        ).fetchall()

        alternativas_snapshot = [
            {
                "letra": str(item[0]).strip().upper(),
                "texto": item[1],
                "correta": bool(item[2]),
                "ordem": int(item[3]),
            }
            for item in alternativas_linhas
        ]

        gabarito = next(
            (
                item["letra"]
                for item in alternativas_snapshot
                if item["correta"]
            ),
            None,
        )

        if not gabarito:
            raise ValueError("A questão não possui gabarito válido.")

        letras_existentes = {
            item["letra"]
            for item in alternativas_snapshot
        }

        pulo_convertido_erro = bool(
            tratar_pulo_como_erro
            and alternativa is None
        )

        if alternativa is None:
            resultado = 0 if pulo_convertido_erro else None
        else:
            if alternativa not in letras_existentes:
                raise ValueError(
                    "A alternativa marcada não existe nesta questão."
                )
            resultado = 1 if alternativa == gabarito else 0

        tempo_segundos = (
            None
            if tempo_segundos is None
            else max(0, int(tempo_segundos))
        )

        cursor = conexao.execute(
            """
            INSERT INTO tentativas_questoes (
                sessao_id,
                questao_id,
                concurso_id,
                respondida_em,
                alternativa_marcada,
                correta,
                marcada_duvida,
                tempo_segundos,
                questao_id_snapshot,
                topico_id_snapshot,
                disciplina_id_snapshot,
                disciplina_snapshot,
                topico_snapshot,
                enunciado_snapshot,
                alternativas_snapshot,
                gabarito_snapshot,
                explicacao_snapshot,
                banca_snapshot,
                ano_snapshot,
                fonte_snapshot,
                dificuldade_snapshot,
                snapshot_origem,
                item_sessao_id
            )
            VALUES (
                ?, ?, ?, datetime('now', 'localtime'), ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            (
                sessao_id,
                questao_id,
                concurso_id,
                alternativa,
                resultado,
                1 if marcada_duvida else 0,
                tempo_segundos,
                questao[0],
                questao[1],
                questao[2],
                questao[3],
                questao[4],
                questao[5],
                json.dumps(
                    alternativas_snapshot,
                    ensure_ascii=False,
                ),
                gabarito,
                questao[6] or "",
                questao[7] or "",
                questao[8],
                questao[9] or "",
                questao[10] or "Não informada",
                (
                    "pulo_reincidente"
                    if pulo_convertido_erro
                    else (
                        "pulo"
                        if alternativa is None
                        else "resposta"
                    )
                ),
                item_sessao_id,
            ),
        )

        # O Banco de Erros representa uma pendência operacional atual.
        # Portanto, qualquer erro acadêmico real cria/mantém a pendência,
        # enquanto qualquer acerto acadêmico posterior resolve essa pendência.
        # Pulos sem resultado não alteram a fila. Modos sem impacto não chamam
        # este registrador e continuam isolados da inteligência acadêmica.
        if resultado == 0:
            _inserir_pendencia_banco_erros(
                conexao,
                concurso_id,
                questao_id,
                tentativa_origem_id=cursor.lastrowid,
            )
        elif resultado == 1:
            conexao.execute(
                """
                DELETE FROM banco_erros_pendentes
                WHERE concurso_id = ? AND questao_id = ?
                """,
                (concurso_id, questao_id),
            )

        if item_sessao_id is not None:
            conexao.execute(
                """
                UPDATE itens_sessao_questoes
                SET
                    estado = ?,
                    finalizada_em = datetime('now', 'localtime'),
                    tempo_segundos = ?
                WHERE id = ?
                """,
                (
                    "respondida" if resultado is not None else "pulada",
                    tempo_segundos,
                    item_sessao_id,
                ),
            )

        evidencia_microtemas = microtemas_engine.registrar_evidencia_tentativa(
            conexao,
            int(cursor.lastrowid),
            questao_id,
            concurso_id,
            alternativa,
            gabarito,
            None if resultado is None else bool(resultado),
            bool(marcada_duvida),
            tempo_segundos=tempo_segundos,
        )

        return {
            "tentativa_id": cursor.lastrowid,
            "item_sessao_id": item_sessao_id,
            "gabarito": gabarito,
            "alternativa_marcada": alternativa,
            "correta": (
                None
                if resultado is None
                else bool(resultado)
            ),
            "pulada": resultado is None,
            "pulo_convertido_erro": pulo_convertido_erro,
            "microtemas": evidencia_microtemas,
        }


def reagendar_questao_pulada_no_fim_sessao(
    sessao_id,
    questao_id,
):
    """Adiciona uma segunda passagem da questão ao fim da sessão.

    A primeira ocorrência permanece registrada como ``pulada`` para telemetria.
    A nova ocorrência reutiliza os snapshots congelados da própria sessão, de
    modo que a questão reaparece depois de todos os itens originalmente
    planejados. O retorno não altera o objetivo acadêmico original da bateria.
    """
    sessao_id = int(sessao_id)
    questao_id = int(questao_id)

    with conectar() as conexao:
        sessao = conexao.execute(
            """
            SELECT encerrado_em
            FROM sessoes_questoes
            WHERE id = ?
            """,
            (sessao_id,),
        ).fetchone()

        if sessao is None:
            raise ValueError("A sessão de questões não existe.")

        if sessao[0] is not None:
            raise ValueError("A sessão de questões já foi encerrada.")

        origem = conexao.execute(
            """
            SELECT
                questao_id,
                questao_id_snapshot,
                topico_id_snapshot,
                capitulo_id_snapshot,
                disciplina_id_snapshot,
                disciplina_snapshot,
                topico_snapshot,
                capitulo_snapshot,
                enunciado_snapshot,
                alternativas_snapshot,
                gabarito_snapshot,
                explicacao_snapshot,
                banca_snapshot,
                ano_snapshot,
                fonte_snapshot,
                dificuldade_snapshot,
                contexto_selecao_json
            FROM itens_sessao_questoes
            WHERE
                sessao_id = ?
                AND questao_id_snapshot = ?
            ORDER BY ordem
            LIMIT 1
            """,
            (sessao_id, questao_id),
        ).fetchone()

        if origem is None:
            raise ValueError(
                "A questão pulada não pertence à fila congelada desta sessão."
            )

        proxima_ordem = int(
            conexao.execute(
                """
                SELECT COALESCE(MAX(ordem), 0) + 1
                FROM itens_sessao_questoes
                WHERE sessao_id = ?
                """,
                (sessao_id,),
            ).fetchone()[0]
        )

        contexto_original = {}
        try:
            contexto_original = json.loads(origem[16] or "{}")
            if not isinstance(contexto_original, dict):
                contexto_original = {}
        except Exception:
            contexto_original = {}

        contexto_original["retorno_pulo"] = True
        contexto_original["motivo_retorno"] = (
            "Primeiro pulo: questão reagendada automaticamente para o fim."
        )

        cursor = conexao.execute(
            """
            INSERT INTO itens_sessao_questoes (
                sessao_id,
                ordem,
                questao_id,
                estado,
                questao_id_snapshot,
                topico_id_snapshot,
                capitulo_id_snapshot,
                disciplina_id_snapshot,
                disciplina_snapshot,
                topico_snapshot,
                capitulo_snapshot,
                enunciado_snapshot,
                alternativas_snapshot,
                gabarito_snapshot,
                explicacao_snapshot,
                banca_snapshot,
                ano_snapshot,
                fonte_snapshot,
                dificuldade_snapshot,
                contexto_selecao_json
            )
            VALUES (
                ?, ?, ?, 'planejada',
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            (
                sessao_id,
                proxima_ordem,
                origem[0],
                origem[1],
                origem[2],
                origem[3],
                origem[4],
                origem[5],
                origem[6],
                origem[7],
                origem[8],
                origem[9],
                origem[10],
                origem[11],
                origem[12],
                origem[13],
                origem[14],
                origem[15],
                json.dumps(
                    contexto_original,
                    ensure_ascii=False,
                    default=str,
                ),
            ),
        )

        return {
            "item_id": int(cursor.lastrowid),
            "ordem": proxima_ordem,
            "questao_id": questao_id,
        }


def encerrar_sessao_questoes(sessao_id, concluida=True):
    sessao_id = int(sessao_id)

    with conectar() as conexao:
        cursor = conexao.execute(
            """
            UPDATE sessoes_questoes
            SET
                encerrado_em = datetime('now', 'localtime'),
                concluida = ?
            WHERE
                id = ?
                AND encerrado_em IS NULL
            """,
            (1 if concluida else 0, sessao_id),
        )

        if cursor.rowcount > 0:
            # A questão chegou a ser exibida, mas a sessão terminou sem uma
            # confirmação/pulo explícito.
            conexao.execute(
                """
                UPDATE itens_sessao_questoes
                SET
                    estado = 'nao_respondida',
                    finalizada_em = datetime('now', 'localtime')
                WHERE sessao_id = ? AND estado = 'apresentada'
                """,
                (sessao_id,),
            )

            # Itens que sequer chegaram à tela ficam distintos dos acima.
            conexao.execute(
                """
                UPDATE itens_sessao_questoes
                SET
                    estado = 'nao_alcancada',
                    finalizada_em = datetime('now', 'localtime')
                WHERE sessao_id = ? AND estado = 'planejada'
                """,
                (sessao_id,),
            )

        return cursor.rowcount > 0


def obter_resumo_sessao_questoes(sessao_id):
    sessao_id = int(sessao_id)

    with conectar() as conexao:
        sessao = conexao.execute(
            """
            SELECT
                sq.id,
                sq.concurso_id,
                c.nome,
                sq.iniciado_em,
                sq.encerrado_em,
                sq.modo,
                sq.objetivo,
                sq.concluida,
                sq.origem,
                sq.versao_motor
            FROM sessoes_questoes sq
            LEFT JOIN concursos c
                ON c.id = sq.concurso_id
            WHERE sq.id = ?
            """,
            (sessao_id,),
        ).fetchone()

        if sessao is None:
            return None

        resumo = conexao.execute(
            """
            SELECT
                COUNT(*) AS processadas,
                SUM(CASE WHEN correta IS NOT NULL THEN 1 ELSE 0 END),
                SUM(CASE WHEN correta = 1 THEN 1 ELSE 0 END),
                SUM(CASE WHEN correta = 0 THEN 1 ELSE 0 END),
                SUM(CASE WHEN correta IS NULL THEN 1 ELSE 0 END),
                SUM(CASE WHEN marcada_duvida = 1 THEN 1 ELSE 0 END)
            FROM tentativas_questoes
            WHERE sessao_id = ?
            """,
            (sessao_id,),
        ).fetchone()

        itens = conexao.execute(
            """
            SELECT
                COUNT(*),
                SUM(CASE WHEN apresentada_em IS NOT NULL THEN 1 ELSE 0 END),
                SUM(CASE WHEN estado = 'nao_respondida' THEN 1 ELSE 0 END),
                SUM(CASE WHEN estado = 'nao_alcancada' THEN 1 ELSE 0 END)
            FROM itens_sessao_questoes
            WHERE sessao_id = ?
            """,
            (sessao_id,),
        ).fetchone()

    respondidas = int(resumo[1] or 0)
    acertos = int(resumo[2] or 0)
    desempenho = (
        100.0 * acertos / respondidas
        if respondidas > 0
        else None
    )
    planejadas = int(itens[0] or 0)

    return {
        "sessao_id": sessao[0],
        "concurso_id": sessao[1],
        "concurso": sessao[2] or "—",
        "iniciado_em": sessao[3],
        "encerrado_em": sessao[4],
        "modo": sessao[5] or "",
        "objetivo": int(sessao[6] or 0),
        "concluida": bool(sessao[7]),
        "origem": sessao[8] or "legado",
        "versao_motor": sessao[9] or "sessao_legacy",
        "planejadas": (
            planejadas
            if planejadas
            else int(sessao[6] or 0)
        ),
        "apresentadas": int(itens[1] or 0),
        "nao_respondidas": int(itens[2] or 0),
        "nao_alcancadas": int(itens[3] or 0),
        "processadas": int(resumo[0] or 0),
        "respondidas": respondidas,
        "acertos": acertos,
        "erros": int(resumo[3] or 0),
        "puladas": int(resumo[4] or 0),
        "duvidas": int(resumo[5] or 0),
        "desempenho": desempenho,
    }



def obter_contextos_revisao_automatica_sessao(
    sessao_id
):
    """
    Identifica todos os pares tópico/data tocados pela sessão e retorna
    a consolidação diária real de respostas daquele tópico.

    A consolidação considera todas as respostas internas do mesmo tópico
    naquele dia, inclusive as de outras sessões. Questões puladas não
    entram no total de questões/acertos.
    """

    sessao_id = int(
        sessao_id
    )

    with conectar() as conexao:
        sessao = conexao.execute(
            "SELECT concurso_id FROM sessoes_questoes WHERE id = ?",
            (sessao_id,),
        ).fetchone()
        concurso_id = (
            int(sessao[0])
            if sessao is not None and sessao[0] is not None
            else None
        )
        pares = conexao.execute(
            """
            SELECT DISTINCT
                COALESCE(
                    tq.topico_id_snapshot,
                    q.topico_id
                ) AS topico_id_resposta,
                SUBSTR(
                    tq.respondida_em,
                    1,
                    10
                ) AS data_resposta
            FROM tentativas_questoes tq
            LEFT JOIN questoes q
                ON q.id = tq.questao_id
            WHERE
                tq.sessao_id = ?
                AND tq.correta IS NOT NULL
                AND COALESCE(
                    tq.topico_id_snapshot,
                    q.topico_id
                ) IS NOT NULL
            ORDER BY
                data_resposta,
                topico_id_resposta
            """,
            (
                sessao_id,
            )
        ).fetchall()

        resultado = []

        for topico_id, data_resposta in pares:
            topico = conexao.execute(
                """
                SELECT
                    t.nome,
                    d.nome
                FROM topicos t
                JOIN disciplinas d
                    ON d.id = t.disciplina_id
                WHERE t.id = ?
                """,
                (
                    topico_id,
                )
            ).fetchone()

            consolidado = conexao.execute(
                """
                SELECT
                    COUNT(*),
                    COALESCE(
                        SUM(tq.correta),
                        0
                    )
                FROM tentativas_questoes tq
                LEFT JOIN questoes q
                    ON q.id = tq.questao_id
                WHERE
                    COALESCE(
                        tq.topico_id_snapshot,
                        q.topico_id
                    ) = ?
                    AND tq.correta IS NOT NULL
                    AND (? IS NULL OR tq.concurso_id = ?)
                    AND SUBSTR(
                        tq.respondida_em,
                        1,
                        10
                    ) = ?
                """,
                (
                    topico_id,
                    concurso_id,
                    concurso_id,
                    data_resposta,
                )
            ).fetchone()

            revisao_existente = conexao.execute(
                """
                SELECT id
                FROM revisoes
                WHERE
                    topico_id = ?
                    AND data = ?
                    AND COALESCE(
                        origem,
                        'manual'
                    ) = 'questoes_internas'
                    AND ((? IS NULL AND concurso_id IS NULL) OR concurso_id = ?)
                ORDER BY id
                LIMIT 1
                """,
                (
                    topico_id,
                    data_resposta,
                    concurso_id,
                    concurso_id,
                )
            ).fetchone()

            controle = conexao.execute(
                """
                SELECT
                    COALESCE(
                        revisoes_iniciais,
                        0
                    ),
                    percentual_inicial
                FROM controle_topico
                WHERE topico_id = ?
                """,
                (
                    topico_id,
                )
            ).fetchone()

            if controle is None:
                revisoes_iniciais = 0
                percentual_inicial = None
            else:
                revisoes_iniciais = int(
                    controle[0]
                    or 0
                )
                percentual_inicial = controle[1]

            anterior = conexao.execute(
                """
                SELECT
                    ROUND(
                        100.0 * acertos / questoes,
                        1
                    )
                FROM revisoes
                WHERE
                    topico_id = ?
                    AND data < ?
                    AND concurso_id = ?
                ORDER BY
                    data DESC,
                    id DESC
                LIMIT 1
                """,
                (
                    topico_id,
                    data_resposta,
                    concurso_id,
                )
            ).fetchone()

            if anterior is None:
                percentual_anterior = (
                    percentual_inicial
                )
            else:
                percentual_anterior = anterior[0]

            revisoes_anteriores_programa = conexao.execute(
                """
                SELECT COUNT(*)
                FROM revisoes
                WHERE
                    topico_id = ?
                    AND data < ?
                    AND concurso_id = ?
                """,
                (
                    topico_id,
                    data_resposta,
                    concurso_id,
                )
            ).fetchone()[0]

            total_revisoes_anteriores = (
                revisoes_iniciais
                + int(
                    revisoes_anteriores_programa
                    or 0
                )
            )

            # "Primeiro contato" significa que, antes do dia atual,
            # o tópico nunca teve revisão nem histórico importado.
            # Se houver várias sessões no mesmo dia, todas continuam
            # compondo esse primeiro contato e atualizam a mesma revisão.
            primeiro_contato = (
                total_revisoes_anteriores == 0
            )

            numero_revisao = (
                total_revisoes_anteriores
                + 1
            )

            questoes = int(
                consolidado[0]
                or 0
            )
            acertos = int(
                consolidado[1]
                or 0
            )

            percentual = (
                100.0
                * acertos
                / questoes
                if questoes > 0
                else None
            )

            resultado.append({
                "topico_id": int(
                    topico_id
                ),
                "concurso_id": concurso_id,
                "topico": (
                    topico[0]
                    if topico
                    else "—"
                ),
                "disciplina": (
                    topico[1]
                    if topico
                    else "—"
                ),
                "data": data_resposta,
                "questoes": questoes,
                "acertos": acertos,
                "percentual": percentual,
                "revisao_id": (
                    revisao_existente[0]
                    if revisao_existente
                    else None
                ),
                "numero_revisao": int(
                    numero_revisao
                ),
                "percentual_anterior": (
                    percentual_anterior
                ),
                "revisoes_anteriores": int(
                    total_revisoes_anteriores
                ),
                "primeiro_contato": bool(
                    primeiro_contato
                ),
            })

    return resultado


def salvar_revisao_automatica_questoes(
    topico_id, data, questoes, acertos, confianca,
    proxima_revisao=None, sessao_questoes_id=None, concurso_id=None,
    tentativas_desde=None,
):
    """Consolida revisão interna diária e preserva o prazo histórico original."""
    topico_id = int(topico_id)
    questoes = int(questoes)
    acertos = int(acertos)
    with conectar() as conexao:
        concurso_id = _resolver_concurso_linhagem_revisao(
            conexao,
            concurso_id,
            sessao_questoes_id,
        )
        existente = conexao.execute(
            """SELECT id, prevista_para, realizada_em, dias_atraso,
                      COALESCE(prazo_historico_valido, 0), concurso_id
               FROM revisoes
               WHERE topico_id = ? AND data = ?
                 AND COALESCE(origem, 'manual') = 'questoes_internas'
                 AND ((? IS NULL AND concurso_id IS NULL) OR concurso_id = ?)
               ORDER BY id LIMIT 1""",
            (topico_id, data, concurso_id, concurso_id),
        ).fetchone()
        observacao = (
            "Revisão consolidada automaticamente a partir das questões "
            "respondidas no VighnaStudy."
        )
        prazo = None
        if existente is None:
            controle = conexao.execute(
                "SELECT proxima_revisao FROM controle_topico WHERE topico_id = ?",
                (topico_id,),
            ).fetchone()
            prazo = _metadados_prazo_revisao(controle[0] if controle else None, data)
            cursor = conexao.execute(
                """INSERT INTO revisoes (
                       topico_id, concurso_id, data, questoes, acertos,
                       observacao, texto_erros,
                       continuacao, origem, confianca, sessao_questoes_id,
                       prevista_para, realizada_em, dias_atraso, prazo_historico_valido
                   ) VALUES (?, ?, ?, ?, ?, ?, '', '', 'questoes_internas', ?, ?, ?, ?, ?, ?)""",
                (topico_id, concurso_id, data, questoes, acertos,
                 observacao, confianca,
                 sessao_questoes_id, prazo["prevista_para"], prazo["realizada_em"],
                 prazo["dias_atraso"], prazo["prazo_historico_valido"]),
            )
            revisao_id = cursor.lastrowid
            criada = True
        else:
            revisao_id = existente[0]
            criada = False
            conexao.execute(
                """UPDATE revisoes SET questoes = ?, acertos = ?, observacao = ?,
                       origem = 'questoes_internas', confianca = ?, sessao_questoes_id = ?
                   WHERE id = ?""",
                (questoes, acertos, observacao, confianca, sessao_questoes_id, revisao_id),
            )
            prazo = {
                "prevista_para": existente[1], "realizada_em": existente[2],
                "dias_atraso": existente[3], "prazo_historico_valido": int(existente[4] or 0),
            }

        if tentativas_desde:
            conexao.execute(
                """UPDATE tentativas_questoes SET revisao_id = ?
                   WHERE id IN (
                     SELECT tq.id FROM tentativas_questoes tq
                     LEFT JOIN questoes q ON q.id = tq.questao_id
                     WHERE COALESCE(tq.topico_id_snapshot, q.topico_id) = ?
                       AND tq.correta IS NOT NULL
                       AND SUBSTR(tq.respondida_em, 1, 10) >= ?
                       AND SUBSTR(tq.respondida_em, 1, 10) <= ?
                       AND (? IS NULL OR tq.concurso_id = ?)
                   )""",
                (
                    revisao_id, topico_id, str(tentativas_desde)[:10], data,
                    concurso_id, concurso_id,
                ),
            )
        else:
            conexao.execute(
                """UPDATE tentativas_questoes SET revisao_id = ?
                   WHERE id IN (
                     SELECT tq.id FROM tentativas_questoes tq
                     LEFT JOIN questoes q ON q.id = tq.questao_id
                     WHERE COALESCE(tq.topico_id_snapshot, q.topico_id) = ?
                       AND tq.correta IS NOT NULL
                       AND SUBSTR(tq.respondida_em, 1, 10) = ?
                       AND (? IS NULL OR tq.concurso_id = ?)
                   )""",
                (revisao_id, topico_id, data, concurso_id, concurso_id),
            )
        conexao.execute(
            "INSERT OR IGNORE INTO controle_topico (topico_id) VALUES (?)",
            (topico_id,),
        )
        if proxima_revisao is not None:
            conexao.execute(
                "UPDATE controle_topico SET proxima_revisao = ? WHERE topico_id = ?",
                (proxima_revisao, topico_id),
            )
    return {
        "revisao_id": int(revisao_id),
        "criada": criada,
        "concurso_id": concurso_id,
        **prazo,
    }


def listar_tentativas_revisao_automatica(
    revisao_id
):
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                COALESCE(
                    tq.questao_id_snapshot,
                    tq.questao_id
                ) AS questao_ref,
                COALESCE(
                    tq.enunciado_snapshot,
                    q.enunciado,
                    '[Conteúdo histórico indisponível]'
                ) AS enunciado,
                tq.respondida_em,
                tq.alternativa_marcada,
                COALESCE(
                    tq.gabarito_snapshot,
                    (
                        SELECT aq.letra
                        FROM alternativas_questoes aq
                        WHERE
                            aq.questao_id = tq.questao_id
                            AND aq.correta = 1
                        ORDER BY aq.ordem
                        LIMIT 1
                    )
                ) AS gabarito,
                tq.correta,
                tq.marcada_duvida,
                tq.tempo_segundos,
                tq.id
            FROM tentativas_questoes tq
            LEFT JOIN questoes q
                ON q.id = tq.questao_id
            WHERE tq.revisao_id = ?
            ORDER BY
                tq.respondida_em,
                tq.id
            """,
            (
                int(
                    revisao_id
                ),
            )
        ).fetchall()

    resultado = []

    for linha in linhas:
        if linha[5] is None:
            status = "Pulada"
        elif int(
            linha[5]
        ) == 1:
            status = "Correta"
        else:
            status = "Errada"

        resultado.append({
            "questao_id": linha[0],
            "enunciado": linha[1],
            "respondida_em": linha[2],
            "marcada": linha[3] or "",
            "gabarito": linha[4] or "",
            "status": status,
            "duvida": bool(
                linha[6]
            ),
            "tempo_segundos": linha[7],
            "tentativa_id": linha[8],
        })

    return resultado


def obter_tentativa_questao_snapshot(
    tentativa_id
):
    tentativa_id = int(
        tentativa_id
    )

    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT
                tq.id,
                tq.respondida_em,
                tq.alternativa_marcada,
                tq.correta,
                tq.marcada_duvida,
                tq.tempo_segundos,
                tq.snapshot_origem,
                COALESCE(
                    tq.questao_id_snapshot,
                    tq.questao_id
                ) AS questao_ref,
                COALESCE(
                    tq.topico_id_snapshot,
                    q.topico_id
                ) AS topico_id_ref,
                COALESCE(
                    tq.disciplina_id_snapshot,
                    d.id
                ) AS disciplina_id_ref,
                COALESCE(
                    d.nome,
                    tq.disciplina_snapshot,
                    '—'
                ) AS disciplina,
                COALESCE(
                    tq.topico_snapshot,
                    t.nome,
                    '—'
                ) AS topico,
                COALESCE(
                    tq.enunciado_snapshot,
                    q.enunciado,
                    '[Conteúdo histórico indisponível]'
                ) AS enunciado,
                tq.alternativas_snapshot,
                tq.gabarito_snapshot,
                COALESCE(
                    tq.explicacao_snapshot,
                    q.explicacao,
                    ''
                ) AS explicacao,
                COALESCE(
                    tq.banca_snapshot,
                    q.banca,
                    ''
                ) AS banca,
                COALESCE(
                    tq.ano_snapshot,
                    q.ano
                ) AS ano,
                COALESCE(
                    tq.fonte_snapshot,
                    q.fonte,
                    ''
                ) AS fonte,
                COALESCE(
                    tq.dificuldade_snapshot,
                    q.dificuldade,
                    'Não informada'
                ) AS dificuldade,
                CASE
                    WHEN q.id IS NULL
                    THEN 0
                    ELSE q.ativa
                END AS ativa_atual
            FROM tentativas_questoes tq
            LEFT JOIN questoes q
                ON q.id = tq.questao_id
            LEFT JOIN topicos t
                ON t.id = q.topico_id
            LEFT JOIN disciplinas d
                ON d.id = t.disciplina_id
            WHERE tq.id = ?
            """,
            (
                tentativa_id,
            )
        ).fetchone()

        if linha is None:
            return None

        alternativas = []

        if linha[13]:
            try:
                alternativas = json.loads(
                    linha[13]
                )
            except Exception:
                alternativas = []

        if not alternativas and linha[7] is not None:
            atuais = conexao.execute(
                """
                SELECT
                    letra,
                    texto,
                    correta,
                    ordem
                FROM alternativas_questoes
                WHERE questao_id = ?
                ORDER BY ordem, letra
                """,
                (
                    int(
                        linha[7]
                    ),
                )
            ).fetchall()

            alternativas = [
                {
                    "letra": item[0],
                    "texto": item[1],
                    "correta": bool(
                        item[2]
                    ),
                    "ordem": item[3],
                }
                for item in atuais
            ]

    gabarito = (
        linha[14]
        or next(
            (
                item.get(
                    "letra"
                )
                for item in alternativas
                if item.get(
                    "correta"
                )
            ),
            ""
        )
        or ""
    )

    # Normaliza a marcação de correta de acordo com o gabarito congelado.
    alternativas_normalizadas = []

    for ordem, alternativa in enumerate(
        alternativas,
        start=1
    ):
        letra = str(
            alternativa.get(
                "letra",
                ""
            )
        ).strip().upper()

        alternativas_normalizadas.append({
            "letra": letra,
            "texto": str(
                alternativa.get(
                    "texto",
                    ""
                )
            ),
            "correta": (
                letra == gabarito
            ),
            "ordem": int(
                alternativa.get(
                    "ordem",
                    ordem
                )
                or ordem
            ),
        })

    origem = (
        linha[6]
        or ""
    )

    return {
        "id": linha[7],
        "questao_id": linha[7],
        "tentativa_id": linha[0],
        "respondida_em": linha[1],
        "alternativa_marcada": (
            linha[2]
            or ""
        ),
        "resultado_correto": (
            None
            if linha[3] is None
            else bool(
                linha[3]
            )
        ),
        "duvida": bool(
            linha[4]
        ),
        "tempo_segundos": linha[5],
        "snapshot_origem": origem,
        "snapshot_preservado": (
            origem == "resposta"
        ),
        "snapshot_legado": (
            origem == "migrado"
        ),
        "topico_id": linha[8],
        "disciplina_id": linha[9],
        "disciplina": linha[10],
        "topico": linha[11],
        "enunciado": linha[12],
        "alternativas": alternativas_normalizadas,
        "gabarito": gabarito,
        "explicacao": linha[15] or "",
        "banca": linha[16] or "",
        "ano": linha[17],
        "fonte": linha[18] or "",
        "dificuldade": (
            linha[19]
            or "Não informada"
        ),
        "ativa": bool(
            linha[20]
        ),
        "historico": True,
    }


def listar_historico_tentativas_questoes(
    concurso_id=None
):
    """
    Histórico individual baseado na versão da questão existente no
    momento da resposta. Tentativas antigas migradas são identificadas
    como snapshot legado.
    """

    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    concurso_id = int(
        concurso_id
    )

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                tq.id,
                tq.sessao_id,
                COALESCE(
                    tq.questao_id_snapshot,
                    tq.questao_id
                ) AS questao_ref,
                tq.respondida_em,
                COALESCE(
                    tq.disciplina_id_snapshot,
                    d.id
                ) AS disciplina_id_ref,
                COALESCE(
                    tq.disciplina_snapshot,
                    d.nome,
                    '—'
                ) AS disciplina,
                COALESCE(
                    tq.topico_id_snapshot,
                    q.topico_id
                ) AS topico_id_ref,
                COALESCE(
                    tq.topico_snapshot,
                    t.nome,
                    '—'
                ) AS topico,
                COALESCE(
                    tq.enunciado_snapshot,
                    q.enunciado,
                    '[Conteúdo histórico indisponível]'
                ) AS enunciado,
                COALESCE(
                    tq.banca_snapshot,
                    q.banca,
                    ''
                ) AS banca,
                COALESCE(
                    tq.ano_snapshot,
                    q.ano
                ) AS ano,
                COALESCE(
                    tq.dificuldade_snapshot,
                    q.dificuldade,
                    'Não informada'
                ) AS dificuldade,
                tq.alternativa_marcada,
                COALESCE(
                    tq.gabarito_snapshot,
                    (
                        SELECT aq.letra
                        FROM alternativas_questoes aq
                        WHERE
                            aq.questao_id = tq.questao_id
                            AND aq.correta = 1
                        ORDER BY aq.ordem
                        LIMIT 1
                    )
                ) AS gabarito,
                tq.correta,
                tq.marcada_duvida,
                tq.tempo_segundos,
                sq.modo,
                COALESCE(
                    tq.snapshot_origem,
                    ''
                ) AS snapshot_origem,
                CASE
                    WHEN q.id IS NULL
                    THEN 0
                    ELSE q.ativa
                END AS ativa_atual
            FROM tentativas_questoes tq
            LEFT JOIN questoes q
                ON q.id = tq.questao_id
            LEFT JOIN topicos t
                ON t.id = q.topico_id
            LEFT JOIN disciplinas d
                ON d.id = t.disciplina_id
            LEFT JOIN sessoes_questoes sq
                ON sq.id = tq.sessao_id
            WHERE tq.concurso_id = ?
            ORDER BY
                tq.respondida_em DESC,
                tq.id DESC
            """,
            (
                concurso_id,
            )
        ).fetchall()

    resultado = []

    for linha in linhas:
        if linha[14] is None:
            status = "Pulada"
        elif int(
            linha[14]
        ) == 1:
            status = "Correta"
        else:
            status = "Errada"

        resultado.append({
            "tentativa_id": linha[0],
            "sessao_id": linha[1],
            "questao_id": linha[2],
            "respondida_em": linha[3],
            "disciplina_id": linha[4],
            "disciplina": linha[5],
            "topico_id": linha[6],
            "topico": linha[7],
            "enunciado": linha[8],
            "banca": linha[9] or "",
            "ano": linha[10],
            "dificuldade": (
                linha[11]
                or "Não informada"
            ),
            "alternativa_marcada": (
                linha[12]
                or ""
            ),
            "gabarito": (
                linha[13]
                or ""
            ),
            "correta": (
                None
                if linha[14] is None
                else bool(
                    linha[14]
                )
            ),
            "status": status,
            "duvida": bool(
                linha[15]
            ),
            "tempo_segundos": linha[16],
            "modo": linha[17] or "",
            "snapshot_origem": (
                linha[18]
                or ""
            ),
            "snapshot_preservado": (
                linha[18] == "resposta"
            ),
            "snapshot_legado": (
                linha[18] == "migrado"
            ),
            "ativa": bool(
                linha[19]
            ),
        })

    return resultado


def listar_caderno_erros_questoes(
    concurso_id=None,
    _cache_bypass=False,
):
    """Consolida erros por questão sem N+1 de consultas.

    O histórico inteiro do perfil é lido uma vez e agrupado em memória.
    Metadados atuais das questões com erro são buscados em uma segunda
    consulta em lote. Questões removidas continuam usando o snapshot da
    tentativa mais recente, preservando a semântica histórica anterior.
    """
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)

    if not _cache_bypass:
        return obter_ou_calcular_cache_persistente(
            conectar,
            f"caderno_erros:v2:{concurso_id}",
            lambda: listar_caderno_erros_questoes(
                concurso_id, _cache_bypass=True
            ),
            concurso_id=concurso_id,
            dominios=("academico", "catalogo"),
        )

    with closing(conectar()) as conexao:
        linhas = conexao.execute(
            """
            SELECT
                COALESCE(tq.questao_id_snapshot, tq.questao_id) AS questao_ref,
                tq.respondida_em,
                tq.correta,
                COALESCE(tq.marcada_duvida, 0),
                tq.alternativa_marcada,
                tq.topico_id_snapshot,
                tq.disciplina_id_snapshot,
                tq.disciplina_snapshot,
                tq.topico_snapshot,
                tq.enunciado_snapshot,
                tq.banca_snapshot,
                tq.ano_snapshot,
                tq.dificuldade_snapshot,
                tq.id
            FROM tentativas_questoes tq
            WHERE tq.concurso_id = ?
              AND COALESCE(tq.questao_id_snapshot, tq.questao_id) IS NOT NULL
            ORDER BY
                questao_ref,
                tq.respondida_em DESC,
                tq.id DESC
            """,
            (concurso_id,),
        ).fetchall()

        ids_com_erro = {
            int(linha[0])
            for linha in linhas
            if linha[0] is not None and linha[2] is not None and int(linha[2]) == 0
        }
        if not ids_com_erro:
            return []

        marcadores = ",".join("?" for _ in ids_com_erro)
        atuais_linhas = conexao.execute(
            f"""
            SELECT
                q.id,
                q.topico_id,
                d.id,
                d.nome,
                t.nome,
                q.enunciado,
                q.banca,
                q.ano,
                q.dificuldade,
                q.ativa
            FROM questoes q
            JOIN topicos t ON t.id = q.topico_id
            JOIN disciplinas d ON d.id = t.disciplina_id
            WHERE q.id IN ({marcadores})
            """,
            tuple(sorted(ids_com_erro)),
        ).fetchall()

    atuais = {int(linha[0]): linha for linha in atuais_linhas}
    por_questao = {questao_id: [] for questao_id in ids_com_erro}
    for linha in linhas:
        questao_id = int(linha[0])
        if questao_id in por_questao:
            por_questao[questao_id].append(linha)

    resultado = []
    for questao_id, tentativas in por_questao.items():
        atual = atuais.get(questao_id)
        if atual is not None:
            dados_questao = {
                "questao_id": int(atual[0]),
                "topico_id": int(atual[1]),
                "disciplina_id": int(atual[2]),
                "disciplina": atual[3],
                "topico": atual[4],
                "enunciado": atual[5],
                "banca": atual[6] or "",
                "ano": atual[7],
                "dificuldade": atual[8] or "Não informada",
                "ativa": bool(atual[9]),
            }
        else:
            snapshot = tentativas[0]
            dados_questao = {
                "questao_id": questao_id,
                "topico_id": int(snapshot[5] or 0),
                "disciplina_id": int(snapshot[6] or 0),
                "disciplina": snapshot[7] or "—",
                "topico": snapshot[8] or "—",
                "enunciado": snapshot[9] or "[Conteúdo histórico indisponível]",
                "banca": snapshot[10] or "",
                "ano": snapshot[11],
                "dificuldade": snapshot[12] or "Não informada",
                "ativa": False,
            }

        efetivas = [item for item in tentativas if item[2] is not None]
        total = len(efetivas)
        acertos = sum(1 for item in efetivas if int(item[2]) == 1)
        erros = sum(1 for item in efetivas if int(item[2]) == 0)
        if erros <= 0:
            continue
        taxa = 100.0 * acertos / total if total > 0 else 0.0

        erros_consecutivos = 0
        for item in efetivas:
            if int(item[2]) == 0:
                erros_consecutivos += 1
            else:
                break

        acertos_consecutivos = 0
        for item in efetivas:
            if int(item[2]) == 1:
                acertos_consecutivos += 1
            else:
                break

        duvida = any(bool(item[3]) for item in tentativas)
        ultima_tentativa = tentativas[0][1] if tentativas else None
        ultimo_resultado = (
            (
                "Pulada"
                if tentativas[0][2] is None
                else ("Correta" if int(tentativas[0][2]) == 1 else "Errada")
            )
            if tentativas
            else "—"
        )

        if erros_consecutivos >= 3 or (erros >= 3 and taxa < 50.0):
            status = "Crítica"
            ordem_status = 0
        elif acertos_consecutivos >= 3:
            status = "Recuperada"
            ordem_status = 3
        elif erros_consecutivos >= 2 or (erros >= 2 and taxa < 70.0):
            status = "Recorrente"
            ordem_status = 1
        else:
            status = "Erro isolado"
            ordem_status = 2

        resultado.append({
            **dados_questao,
            "tentativas": total,
            "acertos": acertos,
            "erros": erros,
            "taxa_acerto": taxa,
            "erros_consecutivos": erros_consecutivos,
            "acertos_consecutivos": acertos_consecutivos,
            "duvida": duvida,
            "ultima_tentativa": ultima_tentativa,
            "ultimo_resultado": ultimo_resultado,
            "status": status,
            "ordem_status": ordem_status,
            "inedita": False,
            "tentativas_anteriores": total,
        })

    resultado.sort(
        key=lambda item: (
            item["ordem_status"],
            0 if item["ativa"] else 1,
            -item["erros_consecutivos"],
            item["taxa_acerto"],
            -item["erros"],
            item["disciplina"].lower(),
            item["topico"].lower(),
            item["questao_id"],
        )
    )
    return resultado


def _inserir_pendencia_banco_erros(
    conexao,
    concurso_id,
    questao_id,
    tentativa_origem_id=None,
    data_entrada=None,
):
    """Insere uma pendência sem duplicar a questão dentro do perfil."""
    parametros = (
        int(concurso_id),
        int(questao_id),
        (
            int(tentativa_origem_id)
            if tentativa_origem_id not in (None, "")
            else None
        ),
    )
    if data_entrada:
        cursor = conexao.execute(
            """
            INSERT OR IGNORE INTO banco_erros_pendentes (
                concurso_id, questao_id, tentativa_origem_id, data_entrada
            ) VALUES (?, ?, ?, ?)
            """,
            (*parametros, str(data_entrada)),
        )
    else:
        cursor = conexao.execute(
            """
            INSERT OR IGNORE INTO banco_erros_pendentes (
                concurso_id, questao_id, tentativa_origem_id
            ) VALUES (?, ?, ?)
            """,
            parametros,
        )
    return bool(cursor.rowcount)


def adicionar_pendencia_banco_erros(
    concurso_id,
    questao_id,
    tentativa_origem_id=None,
    data_entrada=None,
):
    """Registra a consequência operacional de um erro acadêmico real."""
    with closing(conectar()) as conexao:
        inserida = _inserir_pendencia_banco_erros(
            conexao,
            concurso_id,
            questao_id,
            tentativa_origem_id,
            data_entrada,
        )
        conexao.commit()
        return inserida


def remover_pendencia_banco_erros(concurso_id, questao_id):
    """Remove apenas a pendência auxiliar, preservando todo o histórico."""
    with closing(conectar()) as conexao:
        cursor = conexao.execute(
            """
            DELETE FROM banco_erros_pendentes
            WHERE concurso_id = ? AND questao_id = ?
            """,
            (int(concurso_id), int(questao_id)),
        )
        conexao.commit()
        return bool(cursor.rowcount)


def processar_resposta_banco_erros(concurso_id, questao_id, correta):
    """Atualiza exclusivamente a fila temporária do Banco de Erros.

    Esta função deliberadamente não cria sessão, tentativa, revisão, evento de
    gamificação ou qualquer outro registro acadêmico.
    """
    concurso_id = int(concurso_id)
    questao_id = int(questao_id)
    correta = bool(correta)

    with closing(conectar()) as conexao:
        if correta:
            cursor = conexao.execute(
                """
                DELETE FROM banco_erros_pendentes
                WHERE concurso_id = ? AND questao_id = ?
                """,
                (concurso_id, questao_id),
            )
            conexao.commit()
            return {
                "correta": True,
                "removida": bool(cursor.rowcount),
                "pendente": False,
            }

        _inserir_pendencia_banco_erros(
            conexao,
            concurso_id,
            questao_id,
        )
        conexao.commit()
        return {
            "correta": False,
            "removida": False,
            "pendente": True,
        }


def listar_banco_erros_pendentes(
    concurso_id=None,
    disciplina_id=None,
    topico_id=None,
    capitulo_id=None,
    tipo_questao=None,
    incluir_indisponiveis=False,
):
    """Lista a fila do perfil, sem misturá-la às fontes acadêmicas.

    Por padrão só retorna questões que podem ser resolvidas agora: ativas,
    fora da Lixeira e pertencentes ao conteúdo habilitado no perfil.
    Pendências indisponíveis continuam armazenadas e reaparecem se a questão
    ou o conteúdo forem reativados.
    """
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)

    filtros = ["be.concurso_id = ?"]
    parametros = [concurso_id]
    if not incluir_indisponiveis:
        filtros.extend([
            "q.ativa = 1",
            "COALESCE(q.excluida, 0) = 0",
            "dc.incluido = 1",
            "COALESCE(dc.pausado, 0) = 0",
            "tc.incluido = 1",
            "COALESCE(tc.pausado, 0) = 0",
            "(q.capitulo_id IS NULL OR COALESCE(cc.pausado, 0) = 0)",
        ])
    if disciplina_id not in (None, ""):
        filtros.append("d.id = ?")
        parametros.append(int(disciplina_id))
    if topico_id not in (None, ""):
        filtros.append("t.id = ?")
        parametros.append(int(topico_id))
    if capitulo_id not in (None, ""):
        filtros.append("q.capitulo_id = ?")
        parametros.append(int(capitulo_id))
    if tipo_questao not in (None, "", "TODOS"):
        filtros.append("COALESCE(q.tipo_questao, 'MULTIPLA_ESCOLHA') = ?")
        parametros.append(normalizar_tipo_questao(tipo_questao))

    with closing(conectar()) as conexao:
        linhas = conexao.execute(
            f"""
            SELECT
                be.id,
                q.id,
                q.topico_id,
                q.capitulo_id,
                d.id,
                d.nome,
                t.nome,
                COALESCE(c.nome, ''),
                q.enunciado,
                COALESCE(q.banca, ''),
                q.ano,
                COALESCE(q.fonte, ''),
                COALESCE(q.dificuldade, 'Não informada'),
                COALESCE(q.tipo_questao, 'MULTIPLA_ESCOLHA'),
                q.ativa,
                COALESCE(q.excluida, 0),
                be.data_entrada,
                be.tentativa_origem_id,
                (
                    SELECT COUNT(*)
                    FROM tentativas_questoes tq
                    WHERE tq.concurso_id = be.concurso_id
                      AND COALESCE(tq.questao_id_snapshot, tq.questao_id) = q.id
                      AND tq.correta IS NOT NULL
                )
            FROM banco_erros_pendentes be
            JOIN questoes q ON q.id = be.questao_id
            JOIN topicos t ON t.id = q.topico_id
            JOIN disciplinas d ON d.id = t.disciplina_id
            LEFT JOIN capitulos_topico c ON c.id = q.capitulo_id
            LEFT JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
               AND dc.concurso_id = be.concurso_id
            LEFT JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
               AND tc.concurso_id = be.concurso_id
            LEFT JOIN capitulo_concurso_config cc
                ON cc.capitulo_id = q.capitulo_id
               AND cc.concurso_id = be.concurso_id
            WHERE {' AND '.join(filtros)}
            ORDER BY
                be.data_entrada ASC,
                d.nome COLLATE NOCASE,
                t.nome COLLATE NOCASE,
                q.id
            """,
            tuple(parametros),
        ).fetchall()

    return [
        {
            "pendencia_id": int(linha[0]),
            "id": int(linha[1]),
            "questao_id": int(linha[1]),
            "topico_id": int(linha[2]),
            "capitulo_id": linha[3],
            "disciplina_id": int(linha[4]),
            "disciplina": linha[5],
            "titulo": linha[6],
            "topico": linha[6],
            "capitulo": linha[7] or "",
            "enunciado": linha[8],
            "banca": linha[9] or "",
            "ano": linha[10],
            "fonte": linha[11] or "",
            "dificuldade": linha[12] or "Não informada",
            "tipo_questao": linha[13] or "MULTIPLA_ESCOLHA",
            "ativa": bool(linha[14]) and not bool(linha[15]),
            "data_entrada": linha[16],
            "tentativa_origem_id": linha[17],
            "tentativas_anteriores": int(linha[18] or 0),
            "inedita": False,
        }
        for linha in linhas
    ]


def contar_banco_erros_pendentes(concurso_id=None, incluir_indisponiveis=False):
    return len(
        listar_banco_erros_pendentes(
            concurso_id,
            incluir_indisponiveis=incluir_indisponiveis,
        )
    )


def executar_backfill_banco_erros_pendentes():
    """Migração idempotente baseada no Caderno de Erros canônico."""
    nome_migracao = "banco_erros_pendentes_backfill_v1"
    try:
        with closing(conectar()) as conexao:
            executada = conexao.execute(
                "SELECT 1 FROM migracoes WHERE nome = ?",
                (nome_migracao,),
            ).fetchone()
            if executada is not None:
                return 0
            concursos = [
                int(linha[0])
                for linha in conexao.execute("SELECT id FROM concursos ORDER BY id")
            ]

        candidatos = []
        for concurso_id in concursos:
            for item in listar_caderno_erros_questoes(concurso_id):
                if item.get("status") not in {
                    "Erro isolado",
                    "Recorrente",
                    "Crítica",
                }:
                    continue
                candidatos.append((concurso_id, int(item["questao_id"])))

        inseridas = 0
        with closing(conectar()) as conexao:
            for concurso_id, questao_id in candidatos:
                questao_existe = conexao.execute(
                    "SELECT 1 FROM questoes WHERE id = ?",
                    (questao_id,),
                ).fetchone()
                if questao_existe is None:
                    # O Caderno preserva snapshots de questões removidas, mas
                    # a fila operacional só pode apontar para questão existente.
                    continue
                origem = conexao.execute(
                    """
                    SELECT id, respondida_em
                    FROM tentativas_questoes
                    WHERE concurso_id = ?
                      AND COALESCE(questao_id_snapshot, questao_id) = ?
                      AND correta = 0
                    ORDER BY respondida_em DESC, id DESC
                    LIMIT 1
                    """,
                    (concurso_id, questao_id),
                ).fetchone()
                if origem is None:
                    continue
                inseridas += int(
                    _inserir_pendencia_banco_erros(
                        conexao,
                        concurso_id,
                        questao_id,
                        tentativa_origem_id=origem[0],
                        data_entrada=origem[1],
                    )
                )

            conexao.execute(
                """
                INSERT OR IGNORE INTO migracoes (nome, executada_em)
                VALUES (?, datetime('now', 'localtime'))
                """,
                (nome_migracao,),
            )
            conexao.commit()
        return inseridas
    except Exception:
        # Uma base antiga atípica não deve impedir a abertura. Sem o marco, o
        # backfill será tentado novamente depois de a causa ser corrigida.
        LOGGER.exception("Falha no backfill inicial do Banco de Erros")
        return 0


def obter_estatisticas_historico_questoes(
    concurso_id=None
):
    historico = listar_historico_tentativas_questoes(
        concurso_id
    )

    respondidas = [
        item
        for item in historico
        if item[
            "status"
        ] in (
            "Correta",
            "Errada"
        )
    ]

    acertos = sum(
        1
        for item in respondidas
        if item[
            "status"
        ] == "Correta"
    )

    erros = sum(
        1
        for item in respondidas
        if item[
            "status"
        ] == "Errada"
    )

    desempenho = (
        100.0
        * acertos
        / len(
            respondidas
        )
        if respondidas
        else None
    )

    caderno = listar_caderno_erros_questoes(
        concurso_id
    )

    return {
        "tentativas": len(
            historico
        ),
        "respondidas": len(
            respondidas
        ),
        "acertos": acertos,
        "erros": erros,
        "puladas": sum(
            1
            for item in historico
            if item[
                "status"
            ] == "Pulada"
        ),
        "duvidas": sum(
            1
            for item in historico
            if item[
                "duvida"
            ]
        ),
        "desempenho": desempenho,
        "questoes_unicas": len({
            item[
                "questao_id"
            ]
            for item in respondidas
        }),
        "caderno_total": len(
            caderno
        ),
        "criticas": sum(
            1
            for item in caderno
            if item[
                "status"
            ] == "Crítica"
        ),
        "recorrentes": sum(
            1
            for item in caderno
            if item[
                "status"
            ] == "Recorrente"
        ),
        "recuperadas": sum(
            1
            for item in caderno
            if item[
                "status"
            ] == "Recuperada"
        ),
    }



def obter_central_minha_evolucao(
    concurso_id=None,
    dias=30
):
    """
    Consolida a visão estratégica de evolução do perfil.

    A evolução temporal usa tentativas internas preservadas por snapshot,
    enquanto o domínio atual vem do Núcleo Estatístico oficial. Nenhuma
    métrica histórica é reconstruída a partir da versão atual de uma questão.
    """

    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]

    concurso_id = int(concurso_id)
    dias = max(7, min(365, int(dias or 30)))

    hoje = datetime.now().astimezone().date()
    inicio_recente = hoje - timedelta(days=dias - 1)
    fim_anterior = inicio_recente - timedelta(days=1)
    inicio_anterior = fim_anterior - timedelta(days=dias - 1)

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                tq.respondida_em,
                tq.correta,
                COALESCE(
                    tq.disciplina_snapshot,
                    d.nome,
                    '—'
                ) AS disciplina,
                COALESCE(
                    tq.topico_id_snapshot,
                    q.topico_id
                ) AS topico_ref,
                COALESCE(
                    tq.questao_id_snapshot,
                    tq.questao_id
                ) AS questao_ref
            FROM tentativas_questoes tq
            LEFT JOIN questoes q
                ON q.id = tq.questao_id
            LEFT JOIN topicos t_ref
                ON t_ref.id = COALESCE(
                    tq.topico_id_snapshot,
                    q.topico_id
                )
            LEFT JOIN disciplinas d
                ON d.id = t_ref.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = t_ref.disciplina_id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t_ref.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
            WHERE
                tq.concurso_id = ?
                AND tq.correta IS NOT NULL
            ORDER BY
                tq.respondida_em ASC,
                tq.id ASC
            """,
            (
                concurso_id,
                concurso_id,
                concurso_id,
            )
        ).fetchall()

    def converter_data(valor):
        texto = str(valor or '')[:10]
        try:
            return date.fromisoformat(texto)
        except (TypeError, ValueError):
            return None

    tentativas = []
    for linha in linhas:
        data_item = converter_data(linha[0])
        if data_item is None:
            continue
        tentativas.append({
            'data': data_item,
            'correta': bool(linha[1]),
            'disciplina': linha[2] or '—',
            'topico_id': linha[3],
            'questao_id': linha[4],
        })

    def dentro(item, inicio, fim):
        return inicio <= item['data'] <= fim

    recentes = [
        item for item in tentativas
        if dentro(item, inicio_recente, hoje)
    ]
    anteriores = [
        item for item in tentativas
        if dentro(item, inicio_anterior, fim_anterior)
    ]

    def resumo_periodo(items):
        total = len(items)
        acertos = sum(1 for item in items if item['correta'])
        desempenho = (
            100.0 * acertos / total
            if total > 0 else None
        )
        return {
            'questoes': total,
            'acertos': acertos,
            'erros': total - acertos,
            'desempenho': desempenho,
            'dias_ativos': len({item['data'] for item in items}),
            'questoes_unicas': len({item['questao_id'] for item in items if item['questao_id'] is not None}),
        }

    resumo_recente = resumo_periodo(recentes)
    resumo_anterior = resumo_periodo(anteriores)

    if (
        resumo_recente['desempenho'] is not None
        and resumo_anterior['desempenho'] is not None
    ):
        variacao_desempenho = (
            resumo_recente['desempenho']
            - resumo_anterior['desempenho']
        )
    else:
        variacao_desempenho = None

    servico_estatistico = obter_servico_estatistico()
    metricas_globais = servico_estatistico.get_global_metrics(concurso_id)
    dominio_medio = metricas_globais.value("mastery_score")

    # O estado corrente usa as dimensoes independentes do contrato oficial.
    progresso_topicos = obter_progresso_topicos_nucleo(concurso_id)
    total_topicos = len(progresso_topicos)
    consolidados = sum(
        1
        for item in progresso_topicos
        if item.get("consolidacao") == "consolidated"
    )
    topicos_com_evidencia = sum(
        1
        for item in progresso_topicos
        if int(item.get("dominio", {}).get("tentativas") or 0) > 0
    )

    disciplinas_ativas = listar_disciplinas(concurso_id)
    metricas_disciplinas = servico_estatistico.get_subject_metrics_batch(
        concurso_id,
        [disciplina_id for disciplina_id, _ in disciplinas_ativas],
    )

    # Comparação por disciplina baseada em tentativas preservadas.
    disciplinas = []

    for disciplina_id, nome in disciplinas_ativas:
        itens_recentes = [item for item in recentes if item['disciplina'] == nome]
        itens_anteriores = [item for item in anteriores if item['disciplina'] == nome]
        rr = resumo_periodo(itens_recentes)
        ra = resumo_periodo(itens_anteriores)

        if rr['desempenho'] is not None and ra['desempenho'] is not None:
            delta = rr['desempenho'] - ra['desempenho']
        else:
            delta = None

        metrica_disciplina = metricas_disciplinas[int(disciplina_id)]
        score_dominio = metrica_disciplina.value("mastery_score")

        if score_dominio is None:
            nivel = 'Sem evidência'
        elif score_dominio < 30:
            nivel = 'Crítico'
        elif score_dominio < 50:
            nivel = 'Frágil'
        elif score_dominio < 70:
            nivel = 'Em desenvolvimento'
        elif score_dominio < 85:
            nivel = 'Consolidando'
        elif score_dominio < 95:
            nivel = 'Dominado'
        else:
            nivel = 'Domínio forte'

        disciplinas.append({
            'disciplina': nome,
            'dominio': score_dominio,
            'nivel': nivel,
            'desempenho': rr['desempenho'],
            'variacao': delta,
            'questoes': rr['questoes'],
            'questoes_anteriores': ra['questoes'],
            'dias_ativos': rr['dias_ativos'],
        })

    disciplinas.sort(
        key=lambda item: (
            item['dominio'] is None,
            -(item['dominio'] or 0.0),
            item['disciplina'].lower(),
        )
    )

    comparaveis = [
        item for item in disciplinas
        if (
            item['variacao'] is not None
            and item['questoes'] >= 5
            and item['questoes_anteriores'] >= 5
        )
    ]

    maior_evolucao = (
        max(comparaveis, key=lambda item: item['variacao'])
        if comparaveis else None
    )
    maior_queda = (
        min(comparaveis, key=lambda item: item['variacao'])
        if comparaveis else None
    )

    dominio_validos = [item for item in disciplinas if item['dominio'] is not None]
    menor_dominio = (
        min(dominio_validos, key=lambda item: item['dominio'])
        if dominio_validos else None
    )

    recuperadas = sum(
        int(item.get("dominio", {}).get("recuperadas") or 0)
        for item in progresso_topicos
    )
    recorrentes = sum(
        int(item.get("dominio", {}).get("recorrentes") or 0)
        + int(item.get("dominio", {}).get("criticas") or 0)
        for item in progresso_topicos
    )

    # Série diária completa para o intervalo selecionado.
    por_dia = {}
    for item in recentes:
        chave = item['data']
        registro = por_dia.setdefault(chave, [0, 0])
        registro[0] += 1
        registro[1] += 1 if item['correta'] else 0

    serie = []
    cursor = inicio_recente
    while cursor <= hoje:
        total, acertos = por_dia.get(cursor, [0, 0])
        serie.append({
            'data': cursor.isoformat(),
            'questoes': total,
            'desempenho': (
                100.0 * acertos / total
                if total > 0 else None
            ),
        })
        cursor += timedelta(days=1)

    return {
        'dias': dias,
        'data_inicio': inicio_recente.isoformat(),
        'data_fim': hoje.isoformat(),
        'resumo': resumo_recente,
        'resumo_anterior': resumo_anterior,
        'variacao_desempenho': variacao_desempenho,
        'dominio_medio': dominio_medio,
        'topicos_com_evidencia': topicos_com_evidencia,
        'total_topicos': total_topicos,
        'consolidados': consolidados,
        'disciplinas': disciplinas,
        'maior_evolucao': maior_evolucao,
        'maior_queda': maior_queda,
        'menor_dominio': menor_dominio,
        'recuperadas': recuperadas,
        'erros_recorrentes': recorrentes,
        'serie': serie,
    }

def obter_eventos_previsao_edital(
    concurso_id=None
):
    """
    Retorna eventos temporais confiáveis para previsão do edital.

    - data_inicio:
      primeira revisão registrada no VighnaStudy apenas quando o tópico
      não possuía revisões importadas. Assim não tratamos um tópico legado
      como se tivesse sido iniciado recentemente.

    - data_consolidacao:
      início da fase de consolidação ATUAL do tópico, quando esse momento
      pode ser determinado por revisões registradas no VighnaStudy.

    O estado consolidado segue a regra da interface:
    pelo menos 4 revisões totais + desempenho >= 85%.
    """

    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            WITH base AS (
                SELECT
                    t.id AS topico_id,
                    d.nome AS disciplina,
                    t.nome AS topico,
                    COALESCE(
                        c.revisoes_iniciais,
                        0
                    ) AS revisoes_iniciais,
                    c.percentual_inicial AS percentual_inicial,
                    COALESCE(
                        tc.importancia,
                        3
                    ) AS importancia
                FROM topicos t
                JOIN disciplinas d
                    ON d.id = t.disciplina_id
                JOIN disciplina_concurso_inclusao dc
                    ON dc.disciplina_id = d.id
                    AND dc.concurso_id = ?
                    AND dc.incluido = 1
                    AND COALESCE(dc.pausado, 0) = 0
                JOIN topico_concurso_importancia tc
                    ON tc.topico_id = t.id
                    AND tc.concurso_id = ?
                    AND tc.incluido = 1
                LEFT JOIN controle_topico c
                    ON c.topico_id = t.id
            ),
            revs AS (
                SELECT
                    r.topico_id,
                    r.data,
                    r.id,
                    ROUND(
                        100.0
                        * r.acertos
                        / r.questoes,
                        1
                    ) AS percentual,
                    ROW_NUMBER() OVER (
                        PARTITION BY r.topico_id
                        ORDER BY r.data ASC, r.id ASC
                    ) AS rn
                FROM revisoes r
                JOIN base b
                    ON b.topico_id = r.topico_id
            ),
            calc AS (
                SELECT
                    rv.topico_id,
                    rv.data,
                    rv.id,
                    rv.rn,
                    rv.percentual,
                    (
                        b.revisoes_iniciais
                        + rv.rn
                    ) AS revisoes_totais,
                    CASE
                        WHEN
                            (
                                b.revisoes_iniciais
                                + rv.rn
                            ) >= 4
                            AND rv.percentual >= 85.0
                        THEN 1
                        ELSE 0
                    END AS consolidado
                FROM revs rv
                JOIN base b
                    ON b.topico_id = rv.topico_id
            ),
            atual AS (
                SELECT
                    b.topico_id,
                    b.disciplina,
                    b.topico,
                    b.revisoes_iniciais,
                    b.percentual_inicial,
                    b.importancia,
                    (
                        SELECT COUNT(*)
                        FROM revs rv
                        WHERE rv.topico_id = b.topico_id
                    ) AS revisoes_programa,
                    (
                        SELECT rv.percentual
                        FROM revs rv
                        WHERE rv.topico_id = b.topico_id
                        ORDER BY rv.rn DESC
                        LIMIT 1
                    ) AS percentual_ultima,
                    (
                        SELECT rv.data
                        FROM revs rv
                        WHERE rv.topico_id = b.topico_id
                        ORDER BY rv.rn DESC
                        LIMIT 1
                    ) AS ultima_revisao
                FROM base b
            )
            SELECT
                a.topico_id,
                a.disciplina,
                a.topico,
                a.revisoes_iniciais,
                a.revisoes_programa,
                (
                    a.revisoes_iniciais
                    + a.revisoes_programa
                ) AS revisoes_totais,
                CASE
                    WHEN a.revisoes_programa > 0
                    THEN a.percentual_ultima
                    ELSE a.percentual_inicial
                END AS percentual_atual,
                a.importancia,
                CASE
                    WHEN a.revisoes_iniciais = 0
                    THEN (
                        SELECT MIN(rv.data)
                        FROM revs rv
                        WHERE rv.topico_id = a.topico_id
                    )
                    ELSE NULL
                END AS data_inicio,
                CASE
                    WHEN
                        (
                            a.revisoes_iniciais
                            + a.revisoes_programa
                        ) >= 4
                        AND (
                            CASE
                                WHEN a.revisoes_programa > 0
                                THEN a.percentual_ultima
                                ELSE a.percentual_inicial
                            END
                        ) >= 85.0
                    THEN
                        CASE
                            -- Se houve queda para fora da consolidação,
                            -- usamos a primeira revisão consolidada depois
                            -- da última queda.
                            WHEN EXISTS (
                                SELECT 1
                                FROM calc c0
                                WHERE
                                    c0.topico_id = a.topico_id
                                    AND c0.consolidado = 0
                            )
                            THEN (
                                SELECT MIN(c1.data)
                                FROM calc c1
                                WHERE
                                    c1.topico_id = a.topico_id
                                    AND c1.consolidado = 1
                                    AND c1.rn > COALESCE(
                                        (
                                            SELECT MAX(c2.rn)
                                            FROM calc c2
                                            WHERE
                                                c2.topico_id = a.topico_id
                                                AND c2.consolidado = 0
                                        ),
                                        0
                                    )
                            )

                            -- Sem queda registrada: só conseguimos datar
                            -- a consolidação se o estado importado inicial
                            -- ainda não era consolidado.
                            WHEN NOT (
                                a.revisoes_iniciais >= 4
                                AND a.percentual_inicial >= 85.0
                            )
                            THEN (
                                SELECT MIN(c3.data)
                                FROM calc c3
                                WHERE
                                    c3.topico_id = a.topico_id
                                    AND c3.consolidado = 1
                            )

                            -- Já chegou consolidado do legado:
                            -- a data real de consolidação é desconhecida.
                            ELSE NULL
                        END
                    ELSE NULL
                END AS data_consolidacao,
                a.ultima_revisao
            FROM atual a
            ORDER BY
                a.disciplina COLLATE NOCASE,
                a.topico COLLATE NOCASE
            """,
            (
                concurso_id,
                concurso_id
            )
        ).fetchall()

    return [
        {
            "topico_id": linha[0],
            "disciplina": linha[1],
            "topico": linha[2],
            "revisoes_iniciais": int(
                linha[3] or 0
            ),
            "revisoes_programa": int(
                linha[4] or 0
            ),
            "revisoes_totais": int(
                linha[5] or 0
            ),
            "percentual_atual": linha[6],
            "importancia": int(
                linha[7] or 3
            ),
            "data_inicio": linha[8],
            "data_consolidacao": linha[9],
            "ultima_revisao": linha[10],
        }
        for linha in linhas
    ]


def obter_eventos_previsao_edital_v2(concurso_id=None):
    """Eventos com linhagem comprovável para a previsão conservadora V2.

    O início usa a primeira tentativa efetiva do tópico no concurso. Não há
    evento histórico oficial que permita datar retrospectivamente a
    consolidação definida por ``topic_consolidation_status@1``; portanto essa
    data permanece ausente até existir histórico versionado próprio.
    """
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                t.id,
                d.nome,
                t.nome,
                MIN(substr(tq.respondida_em, 1, 10)) AS data_inicio
            FROM topicos t
            JOIN disciplinas d ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
                AND COALESCE(tc.pausado, 0) = 0
            LEFT JOIN tentativas_questoes tq
                ON tq.concurso_id = ?
                AND COALESCE(tq.topico_id_snapshot, (
                    SELECT q.topico_id
                    FROM questoes q
                    WHERE q.id = tq.questao_id
                )) = t.id
                AND tq.correta IN (0, 1)
            GROUP BY t.id, d.nome, t.nome
            ORDER BY d.nome COLLATE NOCASE, t.nome COLLATE NOCASE
            """,
            (concurso_id, concurso_id, concurso_id),
        ).fetchall()
    return [
        {
            "topico_id": int(linha[0]),
            "disciplina": linha[1],
            "topico": linha[2],
            "data_inicio": linha[3],
            "data_consolidacao": None,
            "linhagem_inicio_confirmada": bool(linha[3]),
            "linhagem_consolidacao_confirmada": False,
        }
        for linha in linhas
    ]


def listar_revisoes_agendadas_periodo(
    data_inicio,
    data_fim,
    concurso_id=None
):
    """
    Retorna as revisões cuja próxima revisão está dentro do período,
    respeitando as disciplinas e tópicos incluídos no perfil ativo.
    """
    percentual = _expressao_percentual_atual()
    revisoes = _expressao_revisoes_totais()

    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    with conectar() as conexao:
        return conexao.execute(
            f"""
            SELECT
                t.id,
                d.nome,
                t.nome,
                {revisoes} AS revisoes_totais,
                c.proxima_revisao,
                {percentual} AS percentual_atual,
                COALESCE(
                    tc.importancia,
                    3
                ) AS importancia
            FROM topicos t
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
                AND COALESCE(tc.pausado, 0) = 0
            JOIN controle_topico c
                ON c.topico_id = t.id
            WHERE
                c.proxima_revisao IS NOT NULL
                AND c.proxima_revisao >= ?
                AND c.proxima_revisao <= ?
            ORDER BY
                c.proxima_revisao ASC,
                d.nome COLLATE NOCASE,
                t.nome COLLATE NOCASE
            """,
            (
                concurso_id,
                concurso_id,
                data_inicio,
                data_fim
            )
        ).fetchall()


def listar_pendencias(
    data_referencia,
    concurso_id=None
):
    percentual = _expressao_percentual_atual()
    revisoes = _expressao_revisoes_totais()

    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    with conectar() as conexao:
        return conexao.execute(
            f"""
            SELECT
                t.id,
                d.nome,
                t.nome,
                {revisoes} AS revisoes_totais,
                c.proxima_revisao,
                {percentual} AS percentual_atual,
                COALESCE(
                    tc.importancia,
                    3
                ) AS importancia
            FROM topicos t
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
                AND COALESCE(tc.pausado, 0) = 0
            JOIN controle_topico c
                ON c.topico_id = t.id
            WHERE
                c.proxima_revisao IS NOT NULL
                AND c.proxima_revisao <= ?
            ORDER BY
                c.proxima_revisao ASC,
                CASE
                    WHEN ({percentual}) IS NULL
                        THEN 999
                    ELSE ({percentual})
                END ASC,
                d.nome COLLATE NOCASE,
                t.nome COLLATE NOCASE
            """,
            (
                concurso_id,
                concurso_id,
                data_referencia
            )
        ).fetchall()


def obter_dashboard(
    data_referencia,
    concurso_id=None,
    metricas_nucleo=None,
):
    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    if metricas_nucleo is None:
        metricas_nucleo = (
            obter_metricas_globais_nucleo(concurso_id)
            .get("metrics", {})
        )

    def valor_nucleo(chave, padrao=None):
        return metricas_nucleo.get(chave, {}).get("value", padrao)

    with conectar() as conexao:
        filtro = """
            FROM topicos t
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
                AND COALESCE(tc.pausado, 0) = 0
            LEFT JOIN controle_topico c
                ON c.topico_id = t.id
        """

        total_topicos = conexao.execute(
            f"""
            SELECT COUNT(*)
            {filtro}
            """,
            (
                concurso_id,
                concurso_id
            )
        ).fetchone()[0]

        atrasadas = conexao.execute(
            f"""
            SELECT COUNT(*)
            {filtro}
            WHERE
                c.proxima_revisao IS NOT NULL
                AND c.proxima_revisao < ?
            """,
            (
                concurso_id,
                concurso_id,
                data_referencia
            )
        ).fetchone()[0]

        hoje = conexao.execute(
            f"""
            SELECT COUNT(*)
            {filtro}
            WHERE c.proxima_revisao = ?
            """,
            (
                concurso_id,
                concurso_id,
                data_referencia
            )
        ).fetchone()[0]

        return {
            "total_topicos": int(
                total_topicos or 0
            ),
            "atrasadas": int(
                atrasadas or 0
            ),
            "hoje": int(
                hoje or 0
            ),
            "total_questoes": int(
                valor_nucleo("answered_attempt_count", 0) or 0
            ),
            "revisoes_totais": int(
                valor_nucleo("completed_review_count", 0) or 0
            ),
            "estado_revisoes": metricas_nucleo.get(
                "completed_review_count", {}
            ).get("state", "unavailable"),
            "media_atual": valor_nucleo("accuracy_rate"),
        }




# ==========================================================
# CONFIGURAÇÕES
# ==========================================================

def obter_configuracao_texto(
    chave,
    padrao=None
):
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT valor
            FROM configuracoes
            WHERE chave = ?
            """,
            (chave,)
        ).fetchone()

        if linha is None:
            return padrao

        return str(
            linha[0]
        )


def definir_configuracao_texto(
    chave,
    valor
):
    with conectar() as conexao:
        conexao.execute(
            """
            INSERT INTO configuracoes (
                chave,
                valor
            )
            VALUES (?, ?)
            ON CONFLICT(chave)
            DO UPDATE SET
                valor = excluded.valor
            """,
            (
                chave,
                str(valor)
            )
        )


def obter_configuracao_int(
    chave,
    padrao=0
):
    valor = obter_configuracao_texto(
        chave,
        None
    )

    if valor is None:
        return int(
            padrao
        )

    try:
        return int(
            float(valor)
        )
    except (
        TypeError,
        ValueError
    ):
        return int(
            padrao
        )


def definir_configuracao_int(
    chave,
    valor
):
    definir_configuracao_texto(
        chave,
        int(valor)
    )


def obter_configuracao_bool(chave, padrao=True):
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT valor
            FROM configuracoes
            WHERE chave = ?
            """,
            (chave,)
        ).fetchone()

        if linha is None:
            return bool(padrao)

        return str(linha[0]).strip() in {
            "1",
            "true",
            "True",
            "sim",
            "on"
        }


def definir_configuracao_bool(chave, valor):
    valor_texto = "1" if bool(valor) else "0"

    with conectar() as conexao:
        conexao.execute(
            """
            INSERT INTO configuracoes (chave, valor)
            VALUES (?, ?)
            ON CONFLICT(chave)
            DO UPDATE SET valor = excluded.valor
            """,
            (chave, valor_texto)
        )

# ==========================================================
# ESTATÍSTICAS
# ==========================================================

def obter_estatisticas_disciplinas(
    data_referencia,
    concurso_id=None,
):
    """Estatísticas das disciplinas reutilizando o snapshot curricular.

    O Dashboard calcula o snapshot de progresso antes da tela de Estatísticas.
    Reusar essa fotografia evita uma segunda varredura completa de tentativas e
    revisões apenas para montar sete linhas da tabela de disciplinas.
    """
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)

    progresso = obter_snapshot_progresso_edital(concurso_id, capturar=False)
    disciplinas_snapshot = {
        int(item["disciplina_id"]): item
        for item in (progresso.get("disciplinas") or [])
    }

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                d.id,
                d.nome,
                COUNT(DISTINCT t.id) AS total_topicos,
                SUM(CASE WHEN c.proxima_revisao < ? THEN 1 ELSE 0 END) AS atrasadas,
                SUM(CASE WHEN c.proxima_revisao = ? THEN 1 ELSE 0 END) AS hoje
            FROM disciplinas d
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topicos t ON t.disciplina_id = d.id
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
                AND COALESCE(tc.pausado, 0) = 0
            LEFT JOIN controle_topico c ON c.topico_id = t.id
            GROUP BY d.id, d.nome
            ORDER BY d.nome COLLATE NOCASE
            """,
            (data_referencia, data_referencia, concurso_id, concurso_id),
        ).fetchall()

    resultados = []
    for linha in linhas:
        disciplina_id = int(linha[0])
        nucleo = disciplinas_snapshot.get(disciplina_id, {})
        resultados.append((
            linha[1],
            int(linha[2] or 0),
            int(nucleo.get("revisoes") or 0),
            nucleo.get("desempenho"),
            int(nucleo.get("tentativas") or 0),
            int(linha[3] or 0),
            int(linha[4] or 0),
        ))
    return resultados


def listar_ranking_topicos(
    limite=20,
    ordem="asc",
    concurso_id=None
):
    """Ranking por domínio oficial reutilizando o snapshot de progresso.

    Os mesmos valores de domínio/evidência/revisão já são produzidos para o
    Dashboard e o Mapa de domínio; não há motivo para recalculá-los por tópico.
    """
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)

    progresso = obter_snapshot_progresso_edital(concurso_id, capturar=False)
    resultados = []
    for item in (progresso.get("topicos") or []):
        dominio = item.get("dominio_score")
        evidencia = str(item.get("evidencia") or "insufficient")
        if dominio is None or evidencia == "insufficient":
            continue
        resultados.append((
            int(item["topico_id"]),
            str(item.get("disciplina") or ""),
            str(item.get("topico") or ""),
            int(item.get("revisoes") or 0),
            float(dominio),
            item.get("proxima"),
            item.get("ultima"),
            evidencia,
        ))

    reverse = str(ordem).lower() == "desc"
    resultados.sort(
        key=lambda item: (item[4], item[3], item[1].lower(), item[2].lower()),
        reverse=reverse,
    )
    return resultados[:max(0, int(limite))]


def listar_revisoes_recentes(
    limite=30,
    concurso_id=None,
    *,
    data_inicio=None,
    data_fim_exclusivo=None,
):
    """Amostra recente de revisões de tópicos ativos do próprio perfil.

    Registros legados sem perfil não são atribuídos por inferência.
    """
    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    # O intervalo completo é permitido somente com limites explícitos (até 90 dias).
    if (data_inicio is None) != (data_fim_exclusivo is None):
        raise ValueError("Informe ambos os limites do intervalo.")
    intervalo = data_inicio is not None
    if intervalo:
        inicio = date.fromisoformat(str(data_inicio))
        fim = date.fromisoformat(str(data_fim_exclusivo))
        if not 1 <= (fim - inicio).days <= 90:
            raise ValueError("Intervalo de revisões deve ter de 1 a 90 dias.")
    elif limite is None:
        raise ValueError("Consulta integral exige intervalo explícito.")
    # Somente fragmentos SQL constantes; todos os dados são parâmetros.
    condicao = " AND r.data >= ? AND r.data < ?" if intervalo else ""
    limite_sql = "" if limite is None else " LIMIT ?"
    parametros = [int(concurso_id)] * 3
    if intervalo:
        parametros.extend((inicio.isoformat(), fim.isoformat()))
    if limite is not None:
        parametros.append(max(0, int(limite)))
    with conectar() as conexao:
        return conexao.execute(
            """
            SELECT
                r.id,
                t.id AS topico_id,
                r.data,
                d.nome AS disciplina,
                t.nome AS topico,
                r.questoes,
                r.acertos,
                ROUND(
                    100.0 * r.acertos / r.questoes,
                    1
                ) AS percentual
            FROM revisoes r
            JOIN topicos t
                ON t.id = r.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
                AND dc.incluido = 1
                AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
                AND tc.incluido = 1
                AND COALESCE(tc.pausado, 0) = 0
            WHERE r.concurso_id = ?
            """ + condicao + """
            ORDER BY
                r.data DESC,
                r.id DESC
            """ + limite_sql,
            parametros
        ).fetchall()



def resumir_revisoes_independentes_estatisticas(concurso_id, inicio, fim_exclusivo, *, caminho_academico=None, caminho_capitulos=None):
    # Resumo separado: nunca atribui acertos manuais a tentativas do tópico pai,
    # nem infere prazo histórico a partir de proxima_sugerida.
    pid=int(concurso_id)
    inicio=date.fromisoformat(str(inicio)); fim=date.fromisoformat(str(fim_exclusivo))
    if not 1 <= (fim-inicio).days <= 90:
        raise ValueError("Intervalo de revisões deve ter de 1 a 90 dias.")
    academico=Path(caminho_academico if caminho_academico is not None else CAMINHO_BANCO).resolve()
    capitulos=Path(caminho_capitulos if caminho_capitulos is not None else academico.parent/'revisoes_capitulos_v1.db').resolve()
    if not capitulos.is_file():
        return None
    with closing(sqlite3.connect(academico.as_uri()+'?mode=ro',uri=True,timeout=10)) as cx:
        elegiveis={(int(t),int(c)) for t,c in cx.execute("""
            SELECT t.id,c.id FROM capitulos_topico c
            JOIN topicos t ON t.id=c.topico_id
            JOIN disciplina_concurso_inclusao dc ON dc.disciplina_id=t.disciplina_id
              AND dc.concurso_id=? AND dc.incluido=1 AND COALESCE(dc.pausado,0)=0
            JOIN topico_concurso_importancia tc ON tc.topico_id=t.id
              AND tc.concurso_id=? AND tc.incluido=1 AND COALESCE(tc.pausado,0)=0
            LEFT JOIN capitulo_concurso_config cc ON cc.capitulo_id=c.id AND cc.concurso_id=?
            WHERE COALESCE(cc.pausado,0)=0
        """,(pid,pid,pid))}
    with closing(sqlite3.connect(capitulos.as_uri()+'?mode=ro',uri=True,timeout=10)) as cx:
        rows=cx.execute("""
            SELECT u.topico_id,u.capitulo_id,COUNT(*),SUM(r.questoes),SUM(r.acertos)
            FROM unidades u JOIN revisoes r ON r.perfil_id=u.perfil_id AND r.capitulo_id=u.capitulo_id
            WHERE u.perfil_id=? AND u.ativo=1 AND r.data>=? AND r.data<?
            GROUP BY u.topico_id,u.capitulo_id
        """,(pid,inicio.isoformat(),fim.isoformat())).fetchall()
    n=q=a=0
    for tid,cid,nr,qr,ar in rows:
        if (int(tid),int(cid)) in elegiveis:
            n+=int(nr); q+=int(qr or 0); a+=int(ar or 0)
    return {'revisoes':n,'questoes':q,'acertos':a,'percentual':100*a/q if q else None}




# ==========================================================
# RELATÓRIOS POR PERÍODO
# ==========================================================


def obter_relatorio_estrategico(
    data_inicio,
    data_fim,
    concurso_id=None
):
    """Relatório estratégico com warm cache por período e revisões."""
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    try:
        inicio = date.fromisoformat(str(data_inicio)[:10])
        fim = date.fromisoformat(str(data_fim)[:10])
    except (TypeError, ValueError):
        raise ValueError("Período inválido para o relatório estratégico.")
    if inicio > fim:
        inicio, fim = fim, inicio

    chave = (
        f"relatorio_estrategico:v3:{concurso_id}:"
        f"{inicio.isoformat()}:{fim.isoformat()}"
    )
    return obter_ou_calcular_cache_persistente(
        conectar,
        chave,
        lambda: _obter_relatorio_estrategico_calcular(
            inicio.isoformat(), fim.isoformat(), concurso_id
        ),
        concurso_id=concurso_id,
        dominios=("academico", "catalogo", "configuracao", "foco"),
    )


def _obter_relatorio_estrategico_calcular(
    data_inicio,
    data_fim,
    concurso_id=None
):
    """
    Relatórios Estratégicos V1.

    Consolida sinais já existentes no VighnaStudy em uma leitura acionável:
    situação atual, evolução, riscos e prioridades recomendadas.

    Não estima probabilidade de aprovação. O estado de preparação é uma
    classificação explicável baseada em domínio atual, evidência disponível,
    desempenho no período e erros abertos.
    """

    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]

    concurso_id = int(concurso_id)

    try:
        inicio = date.fromisoformat(str(data_inicio)[:10])
        fim = date.fromisoformat(str(data_fim)[:10])
    except (TypeError, ValueError):
        raise ValueError("Período inválido para o relatório estratégico.")

    if inicio > fim:
        inicio, fim = fim, inicio

    dias = (fim - inicio).days + 1
    fim_anterior = inicio - timedelta(days=1)
    inicio_anterior = fim_anterior - timedelta(days=dias - 1)

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                tq.respondida_em,
                tq.correta,
                COALESCE(tq.marcada_duvida, 0),
                COALESCE(tq.questao_id_snapshot, tq.questao_id) AS questao_ref,
                COALESCE(tq.topico_id_snapshot, q.topico_id) AS topico_ref,
                COALESCE(tq.disciplina_snapshot, d.nome, '—') AS disciplina,
                COALESCE(tq.topico_snapshot, t_ref.nome, '—') AS topico
            FROM tentativas_questoes tq
            LEFT JOIN questoes q
                ON q.id = tq.questao_id
            LEFT JOIN topicos t_ref
                ON t_ref.id = COALESCE(tq.topico_id_snapshot, q.topico_id)
            LEFT JOIN disciplinas d
                ON d.id = t_ref.disciplina_id
            WHERE
                tq.concurso_id = ?
                AND tq.correta IS NOT NULL
                AND substr(tq.respondida_em, 1, 10) >= ?
                AND substr(tq.respondida_em, 1, 10) <= ?
            ORDER BY tq.respondida_em ASC, tq.id ASC
            """,
            (
                concurso_id,
                inicio_anterior.isoformat(),
                fim.isoformat(),
            )
        ).fetchall()

        simulados_linhas = conexao.execute(
            """
            SELECT
                s.criado_em,
                s.tipo,
                s.configuracao_json
            FROM simulados s
            WHERE
                s.concurso_id = ?
                AND substr(s.criado_em, 1, 10) >= ?
                AND substr(s.criado_em, 1, 10) <= ?
            ORDER BY s.criado_em DESC, s.id DESC
            """,
            (
                concurso_id,
                inicio.isoformat(),
                fim.isoformat(),
            )
        ).fetchall()

    def converter_data(valor):
        try:
            return date.fromisoformat(str(valor or '')[:10])
        except (TypeError, ValueError):
            return None

    tentativas = []
    for linha in linhas:
        data_item = converter_data(linha[0])
        if data_item is None:
            continue
        tentativas.append({
            "data": data_item,
            "correta": bool(linha[1]),
            "duvida": bool(linha[2]),
            "questao_id": linha[3],
            "topico_id": int(linha[4]) if linha[4] is not None else None,
            "disciplina": linha[5] or "—",
            "topico": linha[6] or "—",
        })

    atuais = [item for item in tentativas if inicio <= item["data"] <= fim]
    anteriores = [
        item for item in tentativas
        if inicio_anterior <= item["data"] <= fim_anterior
    ]

    def resumir(items):
        total = len(items)
        acertos = sum(1 for item in items if item["correta"])
        return {
            "questoes": total,
            "acertos": acertos,
            "erros": total - acertos,
            "desempenho": (100.0 * acertos / total) if total else None,
            "dias_ativos": len({item["data"] for item in items}),
            "questoes_unicas": len({item["questao_id"] for item in items if item["questao_id"] is not None}),
            "topicos": len({item["topico_id"] for item in items if item["topico_id"] is not None}),
            "duvidas": sum(1 for item in items if item["duvida"]),
        }

    resumo = resumir(atuais)
    resumo_anterior = resumir(anteriores)

    desempenho_delta = None
    if resumo["desempenho"] is not None and resumo_anterior["desempenho"] is not None:
        desempenho_delta = resumo["desempenho"] - resumo_anterior["desempenho"]

    questoes_delta = resumo["questoes"] - resumo_anterior["questoes"]
    dias_ativos_delta = resumo["dias_ativos"] - resumo_anterior["dias_ativos"]

    indices = obter_indices_dominio_topicos(concurso_id)
    prioridades = obter_prioridades_sessao_adaptativa(concurso_id)
    caderno = listar_caderno_erros_questoes(concurso_id)

    total_topicos = len(indices)
    indices_evidencia = [
        item for item in indices.values()
        if int(item.get("tentativas_historicas", item.get("tentativas", 0)) or 0) > 0
    ]
    topicos_com_evidencia = len(indices_evidencia)
    cobertura_evidencia = (
        100.0 * topicos_com_evidencia / total_topicos
        if total_topicos else 0.0
    )
    dominio_medio = (
        sum(float(item.get("score") or 0.0) for item in indices_evidencia) / len(indices_evidencia)
        if indices_evidencia else None
    )

    criticas_abertas = sum(int(item.get("criticas") or 0) for item in indices.values())
    recorrentes_abertas = sum(int(item.get("recorrentes") or 0) for item in indices.values())
    recuperacao_aberta = sum(int(item.get("recuperacao") or 0) for item in indices.values())
    recuperadas = sum(1 for item in caderno if item.get("status") == "Recuperada")

    # Desempenho por disciplina no período e no período anterior.
    nomes = sorted({
        item.get("disciplina") or "—"
        for item in indices.values()
    }, key=lambda valor: valor.lower())

    disciplinas = []
    maior_evolucao = None
    maior_queda = None

    for nome in nomes:
        dominio_itens = [
            item for item in indices.values()
            if (item.get("disciplina") or "—") == nome
        ]
        evidencias = [
            item for item in dominio_itens
            if int(item.get("tentativas_historicas", item.get("tentativas", 0)) or 0) > 0
        ]
        dominio_disc = (
            sum(float(item.get("score") or 0.0) for item in evidencias) / len(evidencias)
            if evidencias else None
        )
        cobertura_disc = (
            100.0 * len(evidencias) / len(dominio_itens)
            if dominio_itens else 0.0
        )

        atual_disc = resumir([item for item in atuais if item["disciplina"] == nome])
        anterior_disc = resumir([item for item in anteriores if item["disciplina"] == nome])
        delta = None
        if atual_disc["desempenho"] is not None and anterior_disc["desempenho"] is not None:
            delta = atual_disc["desempenho"] - anterior_disc["desempenho"]

        criticas_disc = sum(int(item.get("criticas") or 0) for item in dominio_itens)
        recorrentes_disc = sum(int(item.get("recorrentes") or 0) for item in dominio_itens)

        if dominio_disc is None and atual_disc["questoes"] < 5:
            nivel = "Evidência insuficiente"
        elif (
            criticas_disc >= 2
            or (dominio_disc is not None and dominio_disc < 50.0)
            or (atual_disc["desempenho"] is not None and atual_disc["questoes"] >= 5 and atual_disc["desempenho"] < 55.0)
        ):
            nivel = "Atenção"
        elif (
            cobertura_disc < 35.0
            or (dominio_disc is not None and dominio_disc < 70.0)
            or (atual_disc["desempenho"] is not None and atual_disc["questoes"] >= 5 and atual_disc["desempenho"] < 70.0)
        ):
            nivel = "Em construção"
        elif (
            dominio_disc is not None
            and dominio_disc >= 85.0
            and cobertura_disc >= 60.0
            and criticas_disc == 0
            and recorrentes_disc <= 1
            and (atual_disc["desempenho"] is None or atual_disc["desempenho"] >= 80.0)
        ):
            nivel = "Forte"
        else:
            nivel = "Boa"

        registro = {
            "disciplina": nome,
            "preparacao": nivel,
            "dominio": dominio_disc,
            "cobertura_evidencia": cobertura_disc,
            "desempenho": atual_disc["desempenho"],
            "variacao": delta,
            "questoes": atual_disc["questoes"],
            "questoes_anteriores": anterior_disc["questoes"],
            "criticas": criticas_disc,
            "recorrentes": recorrentes_disc,
        }
        disciplinas.append(registro)

        if delta is not None and atual_disc["questoes"] >= 5 and anterior_disc["questoes"] >= 5:
            if maior_evolucao is None or delta > maior_evolucao["variacao"]:
                maior_evolucao = registro
            if maior_queda is None or delta < maior_queda["variacao"]:
                maior_queda = registro

    # Estado geral de preparação. É descritivo e não probabilístico.
    if dominio_medio is None and resumo["questoes"] < 5:
        preparacao = "Evidência insuficiente"
    elif (
        criticas_abertas >= 3
        or (dominio_medio is not None and dominio_medio < 50.0)
        or (resumo["desempenho"] is not None and resumo["questoes"] >= 10 and resumo["desempenho"] < 55.0)
    ):
        preparacao = "Atenção"
    elif (
        cobertura_evidencia < 35.0
        or (dominio_medio is not None and dominio_medio < 70.0)
        or (resumo["desempenho"] is not None and resumo["questoes"] >= 10 and resumo["desempenho"] < 70.0)
    ):
        preparacao = "Em construção"
    elif (
        dominio_medio is not None
        and dominio_medio >= 85.0
        and cobertura_evidencia >= 65.0
        and criticas_abertas == 0
        and recorrentes_abertas <= 2
        and (resumo["desempenho"] is None or resumo["desempenho"] >= 80.0)
    ):
        preparacao = "Forte"
    else:
        preparacao = "Boa"

    # Leitura de validações registradas nos Simulados Inteligentes V2.
    validacoes_simulado = []
    for criado_em, tipo, configuracao_json in simulados_linhas:
        try:
            config = json.loads(configuracao_json or "{}")
        except Exception:
            config = {}
        analise = config.get("analise_v2") or {}
        for item in analise.get("topicos") or []:
            categoria = str(item.get("categoria") or "")
            if categoria not in ("superestimado", "piorou"):
                continue
            validacoes_simulado.append({
                "categoria": categoria,
                "disciplina": item.get("disciplina") or "—",
                "topico": item.get("topico") or "—",
                "topico_id": item.get("topico_id"),
                "desempenho": item.get("desempenho"),
                "dominio_antes": item.get("dominio_antes"),
                "dominio_depois": item.get("dominio_depois"),
                "criado_em": criado_em,
                "tipo": tipo,
            })

    riscos = []
    vistos_risco = set()

    def adicionar_risco(nivel, titulo, detalhe, chave=None, topico_id=None):
        chave_final = chave or (titulo, detalhe)
        if chave_final in vistos_risco:
            return
        vistos_risco.add(chave_final)
        riscos.append({
            "nivel": nivel,
            "titulo": titulo,
            "detalhe": detalhe,
            "topico_id": topico_id,
        })

    for item in validacoes_simulado[:4]:
        desempenho = item.get("desempenho")
        texto_desempenho = (
            f"{float(desempenho):.0f}% no simulado"
            if desempenho is not None else "resultado fraco no simulado"
        )
        if item["categoria"] == "superestimado":
            titulo = "Domínio possivelmente superestimado"
            detalhe = f"{item['disciplina']} › {item['topico']} • {texto_desempenho}."
            nivel = "alto"
        else:
            titulo = "Queda confirmada em simulado"
            detalhe = f"{item['disciplina']} › {item['topico']} • {texto_desempenho}."
            nivel = "alto"
        adicionar_risco(nivel, titulo, detalhe, ("sim", item.get("topico_id"), item["categoria"]), item.get("topico_id"))

    if desempenho_delta is not None and desempenho_delta <= -5.0:
        adicionar_risco(
            "medio",
            "Desempenho em queda",
            f"O período caiu {abs(desempenho_delta):.1f} p.p. em relação ao período anterior.",
            "queda_periodo",
        )

    if cobertura_evidencia < 35.0 and total_topicos > 0:
        adicionar_risco(
            "medio",
            "Cobertura de evidência baixa",
            f"Apenas {topicos_com_evidencia} de {total_topicos} tópicos possuem respostas suficientes para compor o domínio.",
            "cobertura_evidencia",
        )

    for item in prioridades[:8]:
        if len(riscos) >= 6:
            break
        score = float(item.get("score_adaptativo") or 0.0)
        if score < 36.0:
            continue
        motivo = item.get("motivo_principal_chave")
        if motivo == "erros":
            nivel = "alto" if int(item.get("criticas") or 0) > 0 else "medio"
            titulo = "Erros ainda abertos"
        elif motivo == "recencia":
            nivel = "medio"
            titulo = "Retenção precisa ser testada"
        elif motivo in ("evidencia", "variedade"):
            nivel = "medio"
            titulo = "Evidência ainda insuficiente"
        elif motivo == "estabilidade":
            nivel = "medio"
            titulo = "Resultado instável"
        elif motivo == "urgencia":
            nivel = "medio"
            titulo = "Revisão exige atenção"
        else:
            nivel = "medio"
            titulo = "Domínio ainda frágil"
        adicionar_risco(
            nivel,
            titulo,
            f"{item['disciplina']} › {item['topico']} • {item.get('motivo_detalhado') or item.get('motivo_principal')}.",
            ("adapt", item.get("topico_id"), motivo),
            item.get("topico_id"),
        )

    if not riscos:
        adicionar_risco(
            "baixo",
            "Nenhum risco crítico identificado",
            "Os sinais atuais não apontam uma fragilidade dominante. Continue acumulando evidência e validando retenção.",
            "sem_risco",
        )

    # Recomendações. Primeiro entram discrepâncias observadas em simulado,
    # depois o ranking Adaptativo V2 completa a lista.
    acoes = []
    vistos_acao = set()

    def adicionar_acao(prioridade, titulo, detalhe, acao, topico_id=None, disciplina=None, topico=None):
        chave = topico_id if topico_id is not None else (titulo, detalhe)
        if chave in vistos_acao:
            return
        vistos_acao.add(chave)
        acoes.append({
            "prioridade": float(prioridade),
            "titulo": titulo,
            "detalhe": detalhe,
            "acao": acao,
            "topico_id": topico_id,
            "disciplina": disciplina,
            "topico": topico,
        })

    for item in validacoes_simulado[:3]:
        adicionar_acao(
            110.0 if item["categoria"] == "superestimado" else 105.0,
            f"Revalidar {item['disciplina']} › {item['topico']}",
            "O simulado apresentou desempenho incompatível com o domínio esperado.",
            "Fazer treino adaptativo e depois um novo teste de retenção.",
            item.get("topico_id"),
            item.get("disciplina"),
            item.get("topico"),
        )

    mapa_acao = {
        "erros": ("Corrigir fragilidade", "Fazer treino adaptativo com foco em erros recorrentes e recuperação."),
        "evidencia": ("Ampliar evidência", "Resolver mais questões, priorizando itens inéditos."),
        "variedade": ("Aumentar variedade", "Resolver questões diferentes do mesmo tópico antes de elevar a confiança do domínio."),
        "estabilidade": ("Estabilizar desempenho", "Fazer uma sessão curta de controle e comparar o resultado com tentativas recentes."),
        "recencia": ("Testar retenção", "Resolver uma amostra sem revisão prévia para verificar retenção real."),
        "urgencia": ("Executar revisão", "Realizar a revisão pendente e validar com algumas questões."),
        "dominio": ("Fortalecer domínio", "Fazer treino adaptativo até reduzir a fragilidade do tópico."),
        "importancia": ("Priorizar no ciclo", "Manter o tópico entre as próximas sessões por sua importância no perfil."),
    }

    for item in prioridades:
        if len(acoes) >= 5:
            break
        chave = item.get("motivo_principal_chave") or "dominio"
        titulo_acao, texto_acao = mapa_acao.get(chave, mapa_acao["dominio"])
        adicionar_acao(
            item.get("score_adaptativo") or 0.0,
            f"{titulo_acao}: {item['disciplina']} › {item['topico']}",
            item.get("motivo_detalhado") or item.get("motivo_principal") or "Prioridade adaptativa elevada.",
            texto_acao,
            item.get("topico_id"),
            item.get("disciplina"),
            item.get("topico"),
        )

    if not acoes:
        adicionar_acao(
            0.0,
            "Manter o ciclo atual",
            "Não há uma prioridade dominante com os dados disponíveis.",
            "Continue estudando e acumulando respostas para melhorar a precisão das recomendações.",
        )

    acoes.sort(key=lambda item: -item["prioridade"])
    acoes = acoes[:5]

    # Ordena riscos por severidade e conserva no máximo seis.
    ordem_nivel = {"alto": 0, "medio": 1, "baixo": 2}
    riscos.sort(key=lambda item: ordem_nivel.get(item["nivel"], 9))
    riscos = riscos[:6]

    disciplinas.sort(
        key=lambda item: (
            {"Atenção": 0, "Em construção": 1, "Evidência insuficiente": 2, "Boa": 3, "Forte": 4}.get(item["preparacao"], 9),
            item["dominio"] is None,
            item["dominio"] if item["dominio"] is not None else 999.0,
            item["disciplina"].lower(),
        )
    )

    return {
        "versao": "relatorio_estrategico_v1",
        "periodo": {
            "inicio": inicio.isoformat(),
            "fim": fim.isoformat(),
            "dias": dias,
            "inicio_anterior": inicio_anterior.isoformat(),
            "fim_anterior": fim_anterior.isoformat(),
        },
        "situacao": {
            "preparacao": preparacao,
            "dominio_medio": dominio_medio,
            "desempenho": resumo["desempenho"],
            "questoes": resumo["questoes"],
            "dias_ativos": resumo["dias_ativos"],
            "total_topicos": total_topicos,
            "topicos_com_evidencia": topicos_com_evidencia,
            "cobertura_evidencia": cobertura_evidencia,
            "criticas_abertas": criticas_abertas,
            "recorrentes_abertas": recorrentes_abertas,
            "em_recuperacao": recuperacao_aberta,
            "recuperadas": recuperadas,
        },
        "evolucao": {
            "desempenho_delta": desempenho_delta,
            "questoes_delta": questoes_delta,
            "dias_ativos_delta": dias_ativos_delta,
            "resumo_anterior": resumo_anterior,
            "maior_evolucao": maior_evolucao,
            "maior_queda": maior_queda,
        },
        "disciplinas": disciplinas,
        "riscos": riscos,
        "acoes": acoes,
        "simulados_validacoes": validacoes_simulado,
    }


def obter_relatorio_periodo(
    data_inicio,
    data_fim,
    concurso_id=None
):
    """
    Resume apenas revisões detalhadas registradas no programa
    dentro do período informado e do perfil de concurso ativo.
    """

    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT
                COUNT(*) AS revisoes,
                COALESCE(
                    SUM(r.questoes),
                    0
                ) AS questoes,
                COALESCE(
                    SUM(r.acertos),
                    0
                ) AS acertos,
                COUNT(
                    DISTINCT r.topico_id
                ) AS topicos,
                COUNT(
                    DISTINCT d.id
                ) AS disciplinas
            FROM revisoes r
            JOIN topicos t
                ON t.id = r.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            LEFT JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
            LEFT JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
            WHERE
                r.data >= ?
                AND r.data <= ?
                AND (
                    r.concurso_id = ?
                    OR (
                        r.concurso_id IS NULL
                        AND COALESCE(dc.incluido, 0) = 1
                        AND COALESCE(dc.pausado, 0) = 0
                        AND COALESCE(tc.incluido, 0) = 1
                    )
                )
            """,
            (
                concurso_id,
                concurso_id,
                data_inicio,
                data_fim,
                concurso_id
            )
        ).fetchone()

        revisoes = int(
            linha[0] or 0
        )
        questoes = int(
            linha[1] or 0
        )
        acertos = int(
            linha[2] or 0
        )
        topicos = int(
            linha[3] or 0
        )
        disciplinas = int(
            linha[4] or 0
        )

        percentual = (
            round(
                100.0
                * acertos
                / questoes,
                1
            )
            if questoes > 0
            else None
        )

        return {
            "revisoes": revisoes,
            "questoes": questoes,
            "acertos": acertos,
            "percentual": percentual,
            "topicos": topicos,
            "disciplinas": disciplinas
        }


def obter_relatorio_disciplinas_periodo(
    data_inicio,
    data_fim,
    concurso_id=None
):
    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    with conectar() as conexao:
        return conexao.execute(
            """
            SELECT
                d.nome,
                COUNT(*) AS revisoes,
                COALESCE(
                    SUM(r.questoes),
                    0
                ) AS questoes,
                COALESCE(
                    SUM(r.acertos),
                    0
                ) AS acertos,
                CASE
                    WHEN SUM(r.questoes) > 0
                    THEN ROUND(
                        100.0
                        * SUM(r.acertos)
                        / SUM(r.questoes),
                        1
                    )
                    ELSE NULL
                END AS percentual,
                COUNT(
                    DISTINCT r.topico_id
                ) AS topicos
            FROM revisoes r
            JOIN topicos t
                ON t.id = r.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            LEFT JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
            LEFT JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
            WHERE
                r.data >= ?
                AND r.data <= ?
                AND (
                    r.concurso_id = ?
                    OR (
                        r.concurso_id IS NULL
                        AND COALESCE(dc.incluido, 0) = 1
                        AND COALESCE(dc.pausado, 0) = 0
                        AND COALESCE(tc.incluido, 0) = 1
                    )
                )
            GROUP BY
                d.id,
                d.nome
            ORDER BY
                percentual ASC,
                questoes DESC,
                d.nome COLLATE NOCASE
            """,
            (
                concurso_id,
                concurso_id,
                data_inicio,
                data_fim,
                concurso_id
            )
        ).fetchall()


def obter_relatorio_topicos_periodo(
    data_inicio,
    data_fim,
    concurso_id=None
):
    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    with conectar() as conexao:
        return conexao.execute(
            """
            SELECT
                t.id,
                d.nome,
                t.nome,
                COUNT(*) AS revisoes,
                COALESCE(
                    SUM(r.questoes),
                    0
                ) AS questoes,
                COALESCE(
                    SUM(r.acertos),
                    0
                ) AS acertos,
                CASE
                    WHEN SUM(r.questoes) > 0
                    THEN ROUND(
                        100.0
                        * SUM(r.acertos)
                        / SUM(r.questoes),
                        1
                    )
                    ELSE NULL
                END AS percentual,
                MIN(r.data) AS primeira_no_periodo,
                MAX(r.data) AS ultima_no_periodo
            FROM revisoes r
            JOIN topicos t
                ON t.id = r.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            LEFT JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
            LEFT JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
            WHERE
                r.data >= ?
                AND r.data <= ?
                AND (
                    r.concurso_id = ?
                    OR (
                        r.concurso_id IS NULL
                        AND COALESCE(dc.incluido, 0) = 1
                        AND COALESCE(dc.pausado, 0) = 0
                        AND COALESCE(tc.incluido, 0) = 1
                    )
                )
            GROUP BY
                t.id,
                d.nome,
                t.nome
            ORDER BY
                percentual ASC,
                questoes DESC,
                d.nome COLLATE NOCASE,
                t.nome COLLATE NOCASE
            """,
            (
                concurso_id,
                concurso_id,
                data_inicio,
                data_fim,
                concurso_id
            )
        ).fetchall()


def obter_relatorio_diario_periodo(
    data_inicio,
    data_fim,
    concurso_id=None
):
    if concurso_id is None:
        concurso_id = (
            obter_concurso_ativo()[0]
        )

    with conectar() as conexao:
        return conexao.execute(
            """
            SELECT
                r.data,
                COUNT(*) AS revisoes,
                COALESCE(
                    SUM(r.questoes),
                    0
                ) AS questoes,
                COALESCE(
                    SUM(r.acertos),
                    0
                ) AS acertos,
                CASE
                    WHEN SUM(r.questoes) > 0
                    THEN ROUND(
                        100.0
                        * SUM(r.acertos)
                        / SUM(r.questoes),
                        1
                    )
                    ELSE NULL
                END AS percentual
            FROM revisoes r
            JOIN topicos t
                ON t.id = r.topico_id
            JOIN disciplinas d
                ON d.id = t.disciplina_id
            LEFT JOIN disciplina_concurso_inclusao dc
                ON dc.disciplina_id = d.id
                AND dc.concurso_id = ?
            LEFT JOIN topico_concurso_importancia tc
                ON tc.topico_id = t.id
                AND tc.concurso_id = ?
            WHERE
                r.data >= ?
                AND r.data <= ?
                AND (
                    r.concurso_id = ?
                    OR (
                        r.concurso_id IS NULL
                        AND COALESCE(dc.incluido, 0) = 1
                        AND COALESCE(dc.pausado, 0) = 0
                        AND COALESCE(tc.incluido, 0) = 1
                    )
                )
            GROUP BY
                r.data
            ORDER BY
                r.data ASC
            """,
            (
                concurso_id,
                concurso_id,
                data_inicio,
                data_fim,
                concurso_id
            )
        ).fetchall()

# ==========================================================
# PLANO DE AÇÃO AUTOMÁTICO V1
# ==========================================================


def _normalizar_carga_plano_acao(carga):
    valor = str(carga or "moderada").strip().lower()
    mapa = {
        "leve": "leve",
        "light": "leve",
        "moderada": "moderada",
        "moderado": "moderada",
        "medium": "moderada",
        "intensa": "intensa",
        "intenso": "intensa",
        "high": "intensa",
    }
    return mapa.get(valor, "moderada")


def _recalcular_resumo_plano_acao(plano):
    itens = list(plano.get("itens") or [])
    datas = sorted({str(item.get("data") or "") for item in itens if item.get("data")})
    return {
        "acoes": len(itens),
        "questoes": sum(int(item.get("questoes") or 0) for item in itens),
        "revisoes": sum(int(item.get("quantidade_revisoes") or 0) for item in itens),
        "dias_com_acao": len(datas),
        "simulados": sum(1 for item in itens if item.get("tipo") == "Simulado"),
    }


def _candidato_plano_por_prioridade(item, questoes_base):
    chave = str(item.get("motivo_principal_chave") or "dominio")
    disciplina = item.get("disciplina") or "—"
    topico = item.get("topico") or "—"
    topico_id = item.get("topico_id")
    detalhe = item.get("motivo_detalhado") or item.get("motivo_principal") or "Prioridade adaptativa relevante."

    mapa = {
        "erros": (
            "Treino adaptativo",
            "Corrigir fragilidade",
            "Focar em erros recorrentes e recuperação.",
            questoes_base,
        ),
        "evidencia": (
            "Questões",
            "Ampliar evidência",
            "Resolver questões, priorizando itens inéditos.",
            questoes_base,
        ),
        "variedade": (
            "Questões",
            "Aumentar variedade",
            "Resolver questões diferentes do mesmo tópico.",
            questoes_base,
        ),
        "estabilidade": (
            "Sessão de controle",
            "Estabilizar desempenho",
            "Fazer uma sessão curta de controle sem revisão imediata antes.",
            max(8, questoes_base - 3),
        ),
        "recencia": (
            "Teste de retenção",
            "Testar retenção",
            "Resolver uma amostra sem revisão prévia para verificar retenção real.",
            max(8, questoes_base - 3),
        ),
        "urgencia": (
            "Revisão",
            "Executar revisão",
            "Realizar a revisão pendente e validar com algumas questões.",
            0,
        ),
        "importancia": (
            "Treino adaptativo",
            "Priorizar no ciclo",
            "Manter o tópico entre as próximas sessões por sua importância.",
            questoes_base,
        ),
    }
    tipo, prefixo, acao, qtd = mapa.get(
        chave,
        (
            "Treino adaptativo",
            "Fortalecer domínio",
            "Fazer treino adaptativo até reduzir a fragilidade do tópico.",
            questoes_base,
        ),
    )

    return {
        "tipo": tipo,
        "titulo": f"{prefixo}: {disciplina} › {topico}",
        "detalhe": detalhe,
        "acao": acao,
        "topico_id": int(topico_id) if topico_id is not None else None,
        "disciplina": disciplina,
        "topico": topico,
        "questoes": int(qtd),
        "quantidade_revisoes": 1 if tipo == "Revisão" else 0,
        "prioridade": float(item.get("score_adaptativo") or 0.0),
        "origem": "adaptativo_v2",
        "fixa": False,
        "motivo_chave": chave,
    }


def gerar_plano_acao_automatico(
    concurso_id=None,
    data_inicio=None,
    carga="moderada",
    horizonte=7,
    variacao=0,
):
    """
    Plano de Ação Automático V2.

    Transforma sinais dos Relatórios Estratégicos, Domínio V2, Seleção
    Adaptativa V2, revisões e tempo real do Modo Foco em uma agenda explicável.
    Não altera revisões nem cria sessões automaticamente: é um plano de ação.
    """

    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)

    if data_inicio is None:
        inicio = date.today()
    elif isinstance(data_inicio, date):
        inicio = data_inicio
    else:
        inicio = date.fromisoformat(str(data_inicio)[:10])

    horizonte = max(3, min(14, int(horizonte or 7)))
    fim = inicio + timedelta(days=horizonte - 1)
    carga = _normalizar_carga_plano_acao(carga)
    variacao = max(0, int(variacao or 0))

    config_carga = {
        "leve": {"fator": 0.65, "max_acoes": 2, "dias_padrao": 5, "simulado": 0},
        "moderada": {"fator": 1.0, "max_acoes": 3, "dias_padrao": 6, "simulado": 20},
        "intensa": {"fator": 1.30, "max_acoes": 4, "dias_padrao": 7, "simulado": 30},
    }[carga]

    meta_diaria = max(0, obter_configuracao_int("meta_questoes_diaria", 60))
    if meta_diaria <= 0:
        meta_diaria = 60
    meta_semanal = max(0, obter_configuracao_int("meta_questoes_semanal", 0))
    dias_meta = max(0, min(7, obter_configuracao_int("meta_dias_estudo_semanal", 0)))

    dias_estudo_alvo = dias_meta if dias_meta > 0 else config_carga["dias_padrao"]
    dias_estudo_alvo = max(1, min(horizonte, dias_estudo_alvo))

    if meta_semanal > 0:
        referencia_diaria = max(10, round(meta_semanal / max(1, dias_estudo_alvo)))
    else:
        referencia_diaria = meta_diaria

    alvo_questoes_dia = max(15, round(referencia_diaria * config_carga["fator"]))
    questoes_base = max(
        8,
        min(
            30,
            round(alvo_questoes_dia / max(1, config_carga["max_acoes"])),
        ),
    )

    datas = [inicio + timedelta(days=i) for i in range(horizonte)]

    # Escolhe dias de estudo distribuídos ao longo da janela.
    if dias_estudo_alvo >= horizonte:
        datas_estudo = list(datas)
    elif dias_estudo_alvo == 1:
        datas_estudo = [datas[0]]
    else:
        indices = []
        for i in range(dias_estudo_alvo):
            pos = round(i * (horizonte - 1) / (dias_estudo_alvo - 1))
            if pos not in indices:
                indices.append(pos)
        while len(indices) < dias_estudo_alvo:
            for pos in range(horizonte):
                if pos not in indices:
                    indices.append(pos)
                    if len(indices) >= dias_estudo_alvo:
                        break
        datas_estudo = [datas[i] for i in sorted(indices[:dias_estudo_alvo])]

    itens = []
    ocupacao = {d.isoformat(): 0 for d in datas}
    questoes_por_dia = {d.isoformat(): 0 for d in datas}

    def adicionar_item(item, data_item, fixa=False):
        data_txt = data_item.isoformat() if isinstance(data_item, date) else str(data_item)[:10]
        novo = dict(item)
        novo["data"] = data_txt
        novo["fixa"] = bool(fixa or novo.get("fixa"))
        novo["ordem"] = len(itens) + 1
        itens.append(novo)
        ocupacao[data_txt] = ocupacao.get(data_txt, 0) + 1
        questoes_por_dia[data_txt] = questoes_por_dia.get(data_txt, 0) + int(novo.get("questoes") or 0)

    # 1) Revisões vencidas e de hoje: ficam no primeiro dia e são agrupadas.
    pendentes = listar_pendencias(inicio.isoformat(), concurso_id)
    if pendentes:
        nomes = [f"{row[1]} › {row[2]}" for row in pendentes]
        detalhe = "; ".join(nomes[:4])
        if len(nomes) > 4:
            detalhe += f"; +{len(nomes) - 4} tópico(s)"
        adicionar_item({
            "tipo": "Revisão",
            "titulo": f"Revisões pendentes ({len(pendentes)})",
            "detalhe": detalhe,
            "acao": "Regularizar as revisões vencidas ou previstas para hoje.",
            "topico_id": None,
            "disciplina": "Várias",
            "topico": "Revisões pendentes",
            "questoes": 0,
            "quantidade_revisoes": len(pendentes),
            "prioridade": 120.0,
            "origem": "agenda_revisoes",
            "motivo_chave": "revisao_pendente",
        }, inicio, fixa=True)

    # 2) Revisões futuras: uma ação agrupada por data prevista.
    futuras = listar_revisoes_agendadas_periodo(
        (inicio + timedelta(days=1)).isoformat(),
        fim.isoformat(),
        concurso_id,
    )
    por_data = {}
    for row in futuras:
        por_data.setdefault(str(row[4]), []).append(row)
    for data_txt, rows in sorted(por_data.items()):
        try:
            dia = date.fromisoformat(data_txt[:10])
        except Exception:
            continue
        nomes = [f"{row[1]} › {row[2]}" for row in rows]
        detalhe = "; ".join(nomes[:4])
        if len(nomes) > 4:
            detalhe += f"; +{len(nomes) - 4} tópico(s)"
        adicionar_item({
            "tipo": "Revisão",
            "titulo": f"Revisões programadas ({len(rows)})",
            "detalhe": detalhe,
            "acao": "Executar as revisões previstas e validar a retenção.",
            "topico_id": None,
            "disciplina": "Várias" if len(rows) > 1 else rows[0][1],
            "topico": "Revisões programadas" if len(rows) > 1 else rows[0][2],
            "questoes": 0,
            "quantidade_revisoes": len(rows),
            "prioridade": 100.0,
            "origem": "agenda_revisoes",
            "motivo_chave": "revisao_programada",
        }, dia, fixa=True)

    # Relatório usa os últimos 30 dias para orientar a semana seguinte.
    periodo_fim = inicio
    periodo_inicio = inicio - timedelta(days=29)
    relatorio = obter_relatorio_estrategico(
        periodo_inicio.isoformat(),
        periodo_fim.isoformat(),
        concurso_id,
    )
    prioridades = obter_prioridades_sessao_adaptativa(concurso_id)

    candidatos = []
    usados_topico = set()

    # Discrepâncias/ações estratégicas vêm primeiro.
    for acao in relatorio.get("acoes") or []:
        topico_id = acao.get("topico_id")
        # A recomendação genérica "manter o ciclo" do relatório serve como
        # estado vazio e não deve virar uma tarefa artificial no plano.
        if topico_id is None and not acao.get("disciplina") and not acao.get("topico"):
            continue
        titulo = str(acao.get("titulo") or "Ação estratégica")
        titulo_lower = titulo.lower()
        if "revalidar" in titulo_lower:
            tipo = "Treino adaptativo"
            prefixo = "Revalidar domínio"
            qtd = questoes_base
        elif "testar retenção" in titulo_lower:
            tipo = "Teste de retenção"
            prefixo = "Testar retenção"
            qtd = max(8, questoes_base - 3)
        elif "executar revisão" in titulo_lower:
            tipo = "Revisão"
            prefixo = "Executar revisão"
            qtd = 0
        elif "evidência" in titulo_lower or "variedade" in titulo_lower:
            tipo = "Questões"
            prefixo = "Ampliar evidência"
            qtd = questoes_base
        elif "estabilizar" in titulo_lower:
            tipo = "Sessão de controle"
            prefixo = "Estabilizar desempenho"
            qtd = max(8, questoes_base - 3)
        else:
            tipo = "Treino adaptativo"
            prefixo = "Fortalecer domínio"
            qtd = questoes_base
        candidatos.append({
            "tipo": tipo,
            "titulo": f"{prefixo}: {acao.get('disciplina') or '—'} › {acao.get('topico') or '—'}",
            "detalhe": acao.get("detalhe") or "Prioridade identificada pelo Relatório Estratégico.",
            "acao": acao.get("acao") or "Executar a ação recomendada.",
            "topico_id": int(topico_id) if topico_id is not None else None,
            "disciplina": acao.get("disciplina") or "—",
            "topico": acao.get("topico") or "—",
            "questoes": int(qtd),
            "quantidade_revisoes": 1 if tipo == "Revisão" else 0,
            "prioridade": float(acao.get("prioridade") or 0.0) + 25.0,
            "origem": "relatorio_estrategico_v1",
            "fixa": False,
            "motivo_chave": "estrategico",
        })
        if topico_id is not None:
            usados_topico.add(int(topico_id))

    # O ranking Adaptativo V2 completa o pool e fornece reservas.
    for item in prioridades[:20]:
        tid = item.get("topico_id")
        if tid is not None and int(tid) in usados_topico:
            continue
        candidatos.append(_candidato_plano_por_prioridade(item, questoes_base))
        if tid is not None:
            usados_topico.add(int(tid))

    # V2: o plano também observa o tempo REAL do Modo Foco. Isso não muda
    # datas de revisões fixas; apenas reordena o pool flexível para reduzir
    # concentração excessiva e favorecer matérias pouco trabalhadas.
    try:
        resumo_foco = obter_resumo_foco(inicio)
        distribuicao_foco = {
            str(item.get("disciplina") or ""): float(item.get("percentual") or 0.0)
            for item in (resumo_foco.get("distribuicao_semana") or [])
        }
        recentes_foco = listar_sessoes_foco(6)
    except Exception:
        resumo_foco = {}
        distribuicao_foco = {}
        recentes_foco = []

    ultimas_disciplinas = [
        str(item.get("disciplina") or "").strip()
        for item in recentes_foco[:3]
        if str(item.get("disciplina") or "").strip()
    ]
    topicos_foco_recentes = {
        int(item.get("topico_id"))
        for item in recentes_foco[:8]
        if item.get("topico_id") not in (None, "")
    }
    total_foco_semana = int(resumo_foco.get("semana_segundos") or 0)

    for candidato in candidatos:
        disciplina = str(candidato.get("disciplina") or "").strip()
        original = float(candidato.get("prioridade") or 0.0)
        ajuste = 0.0
        percentual = float(distribuicao_foco.get(disciplina, 0.0) or 0.0)
        repeticoes = sum(1 for nome in ultimas_disciplinas if nome == disciplina)
        if ultimas_disciplinas and ultimas_disciplinas[0] == disciplina:
            ajuste -= 8.0
        if repeticoes > 1:
            ajuste -= 3.0 * (repeticoes - 1)
        if percentual >= 50.0:
            ajuste -= 7.0
        elif total_foco_semana > 0 and percentual <= 15.0:
            ajuste += 4.0
        tid = candidato.get("topico_id")
        if tid not in (None, "") and int(tid) in topicos_foco_recentes:
            ajuste -= 12.0
            candidato["foco_recente_no_topico"] = True
        candidato["prioridade_original"] = original
        candidato["ajuste_ritmo_foco"] = ajuste
        candidato["prioridade"] = original + ajuste
        if ajuste != 0:
            candidato["ritmo_foco_semana_percentual"] = percentual

    candidatos.sort(
        key=lambda item: (
            -float(item.get("prioridade") or 0.0),
            str(item.get("disciplina") or "").lower(),
            str(item.get("topico") or "").lower(),
        )
    )

    # Rotação controlada para "Regenerar" oferecer variação sem aleatoriedade opaca.
    if candidatos and variacao:
        deslocamento = variacao % len(candidatos)
        candidatos = candidatos[deslocamento:] + candidatos[:deslocamento]

    # Evita sobrepor uma ação adaptativa ao mesmo tópico quando ele já está
    # explicitamente em uma revisão individual. Ações agrupadas não bloqueiam.
    capacidade_total = max(
        1,
        dias_estudo_alvo * config_carga["max_acoes"] - len(itens),
    )
    selecionados = candidatos[:max(3, capacidade_total)]
    reservas = candidatos[max(3, capacidade_total):]

    def melhor_data_flexivel(item):
        # Prioriza os dias escolhidos para estudo, balanceando nº de ações e questões.
        candidatas = list(datas_estudo)
        if not candidatas:
            candidatas = list(datas)
        # Treino/sessão na data inicial é permitido; simulado será tratado depois.
        return min(
            candidatas,
            key=lambda d: (
                ocupacao.get(d.isoformat(), 0) >= config_carga["max_acoes"],
                ocupacao.get(d.isoformat(), 0),
                questoes_por_dia.get(d.isoformat(), 0),
                d,
            ),
        )

    for item in selecionados:
        if len(itens) >= dias_estudo_alvo * config_carga["max_acoes"] + len(por_data) + (1 if pendentes else 0):
            break
        adicionar_item(item, melhor_data_flexivel(item), fixa=False)

    # Simulado de validação: só em cargas moderada/intensa e com banco suficiente.
    stats_questoes = obter_estatisticas_banco_questoes(concurso_id)
    qtd_simulado = int(config_carga["simulado"] or 0)
    if qtd_simulado > 0 and int(stats_questoes.get("total") or 0) >= qtd_simulado:
        # Usa um dia tardio e preferencialmente menos carregado.
        ultimos = datas_estudo[max(0, len(datas_estudo)//2):] or datas_estudo or datas
        dia_sim = min(
            ultimos,
            key=lambda d: (
                ocupacao.get(d.isoformat(), 0),
                questoes_por_dia.get(d.isoformat(), 0),
                -d.toordinal(),
            ),
        )
        adicionar_item({
            "tipo": "Simulado",
            "titulo": f"Simulado de validação ({qtd_simulado} questões)",
            "detalhe": "Medir o desempenho sem correção imediata e confrontar o resultado com o Domínio V2.",
            "acao": "Fazer um Simulado Inteligente V2 em modo equilibrado ou prova real.",
            "topico_id": None,
            "disciplina": "Geral",
            "topico": "Simulado",
            "questoes": qtd_simulado,
            "quantidade_revisoes": 0,
            "prioridade": 55.0,
            "origem": "plano_acao_v1",
            "fixa": False,
            "motivo_chave": "validacao",
        }, dia_sim, fixa=False)

    # Ordena cronologicamente e preserva prioridade dentro do dia.
    itens.sort(key=lambda item: (item.get("data") or "", -float(item.get("prioridade") or 0.0), item.get("titulo") or ""))
    for ordem, item in enumerate(itens, 1):
        item["ordem"] = ordem

    plano = {
        "versao": "plano_acao_automatico_v2",
        "concurso_id": concurso_id,
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "inicio": inicio.isoformat(),
        "fim": fim.isoformat(),
        "horizonte": horizonte,
        "carga": carga,
        "variacao": variacao,
        "alvo_questoes_dia": alvo_questoes_dia,
        "dias_estudo_alvo": dias_estudo_alvo,
        "max_acoes_dia": config_carga["max_acoes"],
        "preparacao": (relatorio.get("situacao") or {}).get("preparacao"),
        "itens": itens,
        "reservas": reservas[:10],
        "criterios": [
            "revisões vencidas e programadas",
            "Relatório Estratégico V1",
            "Índice de Domínio V2",
            "Seleção Adaptativa V2",
            "metas diária/semanal configuradas",
            "tempo real do Modo Foco e rotação entre disciplinas",
            f"carga {carga}",
        ],
    }
    plano["resumo"] = _recalcular_resumo_plano_acao(plano)
    return plano


def redistribuir_plano_acao_automatico(plano):
    plano = json.loads(json.dumps(plano or {}, ensure_ascii=False))
    itens = list(plano.get("itens") or [])
    if not itens:
        plano["resumo"] = _recalcular_resumo_plano_acao(plano)
        return plano

    inicio = date.fromisoformat(str(plano.get("inicio"))[:10])
    horizonte = max(1, int(plano.get("horizonte") or 7))
    dias_alvo = max(1, min(horizonte, int(plano.get("dias_estudo_alvo") or horizonte)))
    datas = [inicio + timedelta(days=i) for i in range(horizonte)]
    if dias_alvo >= horizonte:
        datas_estudo = list(datas)
    else:
        indices = []
        for i in range(dias_alvo):
            pos = round(i * (horizonte - 1) / max(1, dias_alvo - 1))
            if pos not in indices:
                indices.append(pos)
        datas_estudo = [datas[i] for i in indices] or [datas[0]]

    ocupacao = {d.isoformat(): 0 for d in datas}
    questoes = {d.isoformat(): 0 for d in datas}

    # Fixas conservam a data.
    for item in itens:
        if not item.get("fixa"):
            continue
        dt = str(item.get("data") or inicio.isoformat())[:10]
        ocupacao[dt] = ocupacao.get(dt, 0) + 1
        questoes[dt] = questoes.get(dt, 0) + int(item.get("questoes") or 0)

    flexiveis = [item for item in itens if not item.get("fixa")]
    flexiveis.sort(key=lambda item: (-float(item.get("prioridade") or 0.0), -(int(item.get("questoes") or 0))))

    for item in flexiveis:
        candidatas = datas_estudo or datas
        # Simulados preferem a metade final da janela.
        if item.get("tipo") == "Simulado" and len(candidatas) > 2:
            candidatas = candidatas[len(candidatas)//2:]
        dia = min(
            candidatas,
            key=lambda d: (
                ocupacao.get(d.isoformat(), 0),
                questoes.get(d.isoformat(), 0),
                d,
            ),
        )
        dt = dia.isoformat()
        item["data"] = dt
        ocupacao[dt] = ocupacao.get(dt, 0) + 1
        questoes[dt] = questoes.get(dt, 0) + int(item.get("questoes") or 0)

    itens.sort(key=lambda item: (item.get("data") or "", -float(item.get("prioridade") or 0.0), item.get("titulo") or ""))
    for ordem, item in enumerate(itens, 1):
        item["ordem"] = ordem
    plano["itens"] = itens
    plano["resumo"] = _recalcular_resumo_plano_acao(plano)
    plano["redistribuido_em"] = datetime.now().isoformat(timespec="seconds")
    return plano


def substituir_atividade_plano_acao_automatico(plano, indice):
    plano = json.loads(json.dumps(plano or {}, ensure_ascii=False))
    itens = list(plano.get("itens") or [])
    reservas = list(plano.get("reservas") or [])
    indice = int(indice)
    if indice < 0 or indice >= len(itens):
        raise IndexError("Atividade inválida.")
    atual = itens[indice]
    if atual.get("fixa"):
        raise ValueError("Revisões vinculadas à agenda não são substituídas automaticamente.")
    if not reservas:
        # Regera uma reserva adicional alterando a rotação da semana.
        novo = gerar_plano_acao_automatico(
            plano.get("concurso_id"),
            plano.get("inicio"),
            plano.get("carga", "moderada"),
            plano.get("horizonte", 7),
            int(plano.get("variacao") or 0) + 1,
        )
        existentes = {
            (item.get("topico_id"), item.get("tipo"), item.get("titulo"))
            for item in itens
        }
        reservas = [
            item for item in (novo.get("itens") or []) + (novo.get("reservas") or [])
            if not item.get("fixa")
            and (item.get("topico_id"), item.get("tipo"), item.get("titulo")) not in existentes
        ]
    if not reservas:
        raise ValueError("Não há outra atividade relevante disponível para substituir esta ação.")

    substituta = dict(reservas.pop(0))
    data_original = atual.get("data")
    substituta["data"] = data_original
    substituta["fixa"] = False
    # A atividade removida vira reserva, mantendo possibilidade de desfazer por nova substituição.
    removida = dict(atual)
    removida.pop("data", None)
    removida["fixa"] = False
    reservas.append(removida)
    itens[indice] = substituta

    itens.sort(key=lambda item: (item.get("data") or "", -float(item.get("prioridade") or 0.0), item.get("titulo") or ""))
    for ordem, item in enumerate(itens, 1):
        item["ordem"] = ordem
    plano["itens"] = itens
    plano["reservas"] = reservas[:10]
    plano["resumo"] = _recalcular_resumo_plano_acao(plano)
    return plano


def _chave_plano_acao_automatico(concurso_id):
    return f"plano_acao_automatico_v1_{int(concurso_id)}"


def salvar_plano_acao_automatico(plano, indices=None, concurso_id=None):
    if concurso_id is None:
        concurso_id = (plano or {}).get("concurso_id") or obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    plano_salvo = json.loads(json.dumps(plano or {}, ensure_ascii=False))
    itens = list(plano_salvo.get("itens") or [])
    if indices is not None:
        permitidos = {int(i) for i in indices}
        itens = [item for idx, item in enumerate(itens) if idx in permitidos]
    plano_salvo["itens"] = itens
    plano_salvo["concurso_id"] = concurso_id
    plano_salvo["aceito_em"] = datetime.now().isoformat(timespec="seconds")
    plano_salvo["ativo"] = True
    plano_salvo["resumo"] = _recalcular_resumo_plano_acao(plano_salvo)
    # Reservas são úteis apenas durante a edição do preview.
    plano_salvo.pop("reservas", None)
    definir_configuracao_texto(
        _chave_plano_acao_automatico(concurso_id),
        json.dumps(plano_salvo, ensure_ascii=False),
    )
    return plano_salvo


def obter_plano_acao_automatico(concurso_id=None):
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    bruto = obter_configuracao_texto(_chave_plano_acao_automatico(concurso_id), None)
    if not bruto:
        return None
    try:
        plano = json.loads(bruto)
    except Exception:
        return None
    if int(plano.get("concurso_id") or concurso_id) != concurso_id:
        return None
    pausados = listar_topicos_pausados_ids(concurso_id)
    if pausados:
        plano["itens"] = [
            item for item in list(plano.get("itens") or [])
            if item.get("topico_id") in (None, "")
            or int(item.get("topico_id")) not in pausados
        ]
    plano["resumo"] = _recalcular_resumo_plano_acao(plano)
    return plano


def excluir_plano_acao_automatico(concurso_id=None):
    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)
    definir_configuracao_texto(_chave_plano_acao_automatico(concurso_id), "")

# ==========================================================
# PAUSA & DESAFIOS
# ==========================================================

_JOGOS_VALIDOS = {
    "chimpanze",
    "memoria",
    "sequencia",
    "rotacao_visual",
    "quebra_cabeca",
}


def registrar_resultado_jogo(
    jogo,
    pontuacao=0,
    nivel=None,
    duracao_segundos=None,
    movimentos=None,
):
    jogo = str(jogo or "").strip().lower()
    if jogo not in _JOGOS_VALIDOS:
        raise ValueError("Jogo inválido.")

    def inteiro_ou_none(valor):
        if valor is None:
            return None
        try:
            return max(0, int(valor))
        except Exception:
            return None

    try:
        pontuacao = max(0, int(pontuacao or 0))
    except Exception:
        pontuacao = 0

    nivel = inteiro_ou_none(nivel)
    duracao_segundos = inteiro_ou_none(duracao_segundos)
    movimentos = inteiro_ou_none(movimentos)

    with conectar() as conexao:
        cursor = conexao.execute(
            """
            INSERT INTO jogos_resultados (
                jogo,
                pontuacao,
                nivel,
                duracao_segundos,
                movimentos
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                jogo,
                pontuacao,
                nivel,
                duracao_segundos,
                movimentos,
            ),
        )
        return cursor.lastrowid


def obter_recordes_jogos():
    resultado = {
        jogo: {
            "partidas": 0,
            "melhor_pontuacao": None,
            "melhor_nivel": None,
            "melhor_tempo": None,
            "melhor_movimentos": None,
            "ultimo_resultado": None,
        }
        for jogo in _JOGOS_VALIDOS
    }

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                jogo,
                pontuacao,
                nivel,
                duracao_segundos,
                movimentos,
                criado_em
            FROM jogos_resultados
            ORDER BY criado_em DESC, id DESC
            """
        ).fetchall()

    for jogo, pontuacao, nivel, duracao, movimentos, criado_em in linhas:
        if jogo not in resultado:
            continue
        item = resultado[jogo]
        item["partidas"] += 1

        if item["ultimo_resultado"] is None:
            item["ultimo_resultado"] = criado_em

        if pontuacao is not None:
            pontuacao = int(pontuacao)
            atual = item["melhor_pontuacao"]
            item["melhor_pontuacao"] = pontuacao if atual is None else max(atual, pontuacao)

        if nivel is not None:
            nivel = int(nivel)
            atual = item["melhor_nivel"]
            item["melhor_nivel"] = nivel if atual is None else max(atual, nivel)

        if duracao is not None and int(duracao) >= 0:
            duracao = int(duracao)
            atual = item["melhor_tempo"]
            item["melhor_tempo"] = duracao if atual is None else min(atual, duracao)

        if movimentos is not None and int(movimentos) > 0:
            movimentos = int(movimentos)
            atual = item["melhor_movimentos"]
            item["melhor_movimentos"] = movimentos if atual is None else min(atual, movimentos)

    return resultado


def listar_resultados_jogos(jogo=None, limite=30):
    try:
        limite = max(1, min(200, int(limite)))
    except Exception:
        limite = 30

    parametros = []
    filtro = ""
    if jogo is not None:
        jogo = str(jogo or "").strip().lower()
        if jogo not in _JOGOS_VALIDOS:
            return []
        filtro = "WHERE jogo = ?"
        parametros.append(jogo)

    parametros.append(limite)

    with conectar() as conexao:
        linhas = conexao.execute(
            f"""
            SELECT
                id,
                jogo,
                pontuacao,
                nivel,
                duracao_segundos,
                movimentos,
                criado_em
            FROM jogos_resultados
            {filtro}
            ORDER BY criado_em DESC, id DESC
            LIMIT ?
            """,
            parametros,
        ).fetchall()

    return [
        {
            "id": linha[0],
            "jogo": linha[1],
            "pontuacao": linha[2],
            "nivel": linha[3],
            "duracao_segundos": linha[4],
            "movimentos": linha[5],
            "criado_em": linha[6],
        }
        for linha in linhas
    ]



# ==========================================================
# MODO FOCO
# ==========================================================

_TIPOS_ATIVIDADE_FOCO = (
    "Estudo livre",
    "Questões",
    "Treino adaptativo",
    "Teste de retenção",
    "Revisão",
    "Sessão de controle",
    "Leitura / teoria",
    "Resumo / anotações",
    "Simulado",
    "Outro",
)


def tipos_atividade_foco():
    return list(_TIPOS_ATIVIDADE_FOCO)


def registrar_sessao_foco(
    inicio,
    fim,
    duracao_planejada,
    duracao_efetiva,
    disciplina_id=None,
    topico_id=None,
    tipo_atividade="Estudo livre",
    concluida=False,
    observacao=None,
    disciplina_nome=None,
    topico_nome=None,
    meta_questoes=0,
    origem=None,
    plano_chave=None,
):
    inicio = str(inicio or "").strip()
    fim = str(fim or "").strip() or None
    if not inicio:
        raise ValueError("O início da sessão de foco é obrigatório.")

    try:
        duracao_planejada = max(0, int(duracao_planejada or 0))
    except Exception:
        duracao_planejada = 0
    try:
        duracao_efetiva = max(0, int(duracao_efetiva or 0))
    except Exception:
        duracao_efetiva = 0

    tipo_atividade = str(tipo_atividade or "Estudo livre").strip()
    if tipo_atividade not in _TIPOS_ATIVIDADE_FOCO:
        tipo_atividade = "Outro"

    disciplina_id = int(disciplina_id) if disciplina_id not in (None, "") else None
    topico_id = int(topico_id) if topico_id not in (None, "") else None
    observacao = str(observacao or "").strip() or None
    try:
        meta_questoes = max(0, int(meta_questoes or 0))
    except Exception:
        meta_questoes = 0
    origem = str(origem or "").strip() or None
    plano_chave = str(plano_chave or "").strip() or None

    with conectar() as conexao:
        if disciplina_id is not None and not disciplina_nome:
            linha = conexao.execute(
                "SELECT nome FROM disciplinas WHERE id = ?",
                (disciplina_id,),
            ).fetchone()
            disciplina_nome = linha[0] if linha else None

        if topico_id is not None and not topico_nome:
            linha = conexao.execute(
                """
                SELECT t.nome, d.id, d.nome
                FROM topicos t
                JOIN disciplinas d ON d.id = t.disciplina_id
                WHERE t.id = ?
                """,
                (topico_id,),
            ).fetchone()
            if linha:
                topico_nome = linha[0]
                if disciplina_id is None:
                    disciplina_id = linha[1]
                if not disciplina_nome:
                    disciplina_nome = linha[2]

        cursor = conexao.execute(
            """
            INSERT INTO sessoes_foco (
                inicio,
                fim,
                duracao_planejada,
                duracao_efetiva,
                disciplina_id,
                topico_id,
                disciplina_nome,
                topico_nome,
                tipo_atividade,
                concluida,
                observacao,
                meta_questoes,
                origem,
                plano_chave
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                inicio,
                fim,
                duracao_planejada,
                duracao_efetiva,
                disciplina_id,
                topico_id,
                str(disciplina_nome or "").strip() or None,
                str(topico_nome or "").strip() or None,
                tipo_atividade,
                1 if concluida else 0,
                observacao,
                meta_questoes,
                origem,
                plano_chave,
            ),
        )
        return cursor.lastrowid


def listar_sessoes_foco(limite=20):
    try:
        limite = max(1, min(200, int(limite)))
    except Exception:
        limite = 20

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                id,
                inicio,
                fim,
                duracao_planejada,
                duracao_efetiva,
                disciplina_nome,
                topico_nome,
                tipo_atividade,
                concluida,
                observacao,
                meta_questoes,
                origem,
                plano_chave,
                disciplina_id,
                topico_id
            FROM sessoes_foco
            WHERE duracao_efetiva > 0
            ORDER BY inicio DESC, id DESC
            LIMIT ?
            """,
            (limite,),
        ).fetchall()

    return [
        {
            "id": row[0],
            "inicio": row[1],
            "fim": row[2],
            "duracao_planejada": int(row[3] or 0),
            "duracao_efetiva": int(row[4] or 0),
            "disciplina": row[5],
            "topico": row[6],
            "tipo_atividade": row[7],
            "concluida": bool(row[8]),
            "observacao": row[9],
            "meta_questoes": int(row[10] or 0),
            "origem": row[11],
            "plano_chave": row[12],
            "disciplina_id": row[13],
            "topico_id": row[14],
        }
        for row in linhas
    ]


def obter_resumo_foco(data_referencia=None):
    if data_referencia is None:
        referencia = date.today()
    elif isinstance(data_referencia, datetime):
        referencia = data_referencia.date()
    elif isinstance(data_referencia, date):
        referencia = data_referencia
    else:
        texto = str(data_referencia or "").strip()[:10]
        try:
            referencia = datetime.strptime(texto, "%Y-%m-%d").date()
        except Exception:
            referencia = date.today()

    inicio_semana = referencia - timedelta(days=referencia.weekday())
    fim_semana = inicio_semana + timedelta(days=6)
    hoje = referencia.isoformat()

    with conectar() as conexao:
        hoje_row = conexao.execute(
            """
            SELECT
                COALESCE(SUM(duracao_efetiva), 0),
                COUNT(*),
                COALESCE(SUM(CASE WHEN concluida = 1 THEN 1 ELSE 0 END), 0)
            FROM sessoes_foco
            WHERE substr(inicio, 1, 10) = ?
              AND duracao_efetiva > 0
            """,
            (hoje,),
        ).fetchone()

        semana_row = conexao.execute(
            """
            SELECT
                COALESCE(SUM(duracao_efetiva), 0),
                COUNT(*),
                COALESCE(SUM(CASE WHEN concluida = 1 THEN 1 ELSE 0 END), 0),
                COUNT(DISTINCT substr(inicio, 1, 10))
            FROM sessoes_foco
            WHERE substr(inicio, 1, 10) BETWEEN ? AND ?
              AND duracao_efetiva > 0
            """,
            (inicio_semana.isoformat(), fim_semana.isoformat()),
        ).fetchone()

        distribuicao_rows = conexao.execute(
            """
            SELECT
                CASE
                    WHEN disciplina_nome IS NULL OR trim(disciplina_nome) = ''
                    THEN 'Livre / outros'
                    ELSE disciplina_nome
                END AS grupo,
                COALESCE(SUM(duracao_efetiva), 0) AS segundos,
                COUNT(*) AS sessoes
            FROM sessoes_foco
            WHERE substr(inicio, 1, 10) BETWEEN ? AND ?
              AND duracao_efetiva > 0
            GROUP BY grupo
            ORDER BY segundos DESC, grupo COLLATE NOCASE
            """,
            (inicio_semana.isoformat(), fim_semana.isoformat()),
        ).fetchall()

        total_row = conexao.execute(
            """
            SELECT COALESCE(SUM(duracao_efetiva), 0), COUNT(*)
            FROM sessoes_foco
            WHERE duracao_efetiva > 0
            """
        ).fetchone()

        ultima_row = conexao.execute(
            """
            SELECT inicio, duracao_efetiva, disciplina_nome, topico_nome
            FROM sessoes_foco
            WHERE duracao_efetiva > 0
            ORDER BY inicio DESC, id DESC
            LIMIT 1
            """
        ).fetchone()

        melhor_semana_row = conexao.execute(
            """
            SELECT inicio, duracao_efetiva, disciplina_nome, topico_nome
            FROM sessoes_foco
            WHERE substr(inicio, 1, 10) BETWEEN ? AND ?
              AND duracao_efetiva > 0
            ORDER BY duracao_efetiva DESC, inicio DESC, id DESC
            LIMIT 1
            """,
            (inicio_semana.isoformat(), fim_semana.isoformat()),
        ).fetchone()

    hoje_segundos = int(hoje_row[0] or 0)
    hoje_sessoes = int(hoje_row[1] or 0)
    semana_segundos = int(semana_row[0] or 0)
    semana_sessoes = int(semana_row[1] or 0)

    distribuicao_semana = []
    for nome, segundos, sessoes in distribuicao_rows:
        segundos = int(segundos or 0)
        distribuicao_semana.append({
            "disciplina": str(nome or "Livre / outros"),
            "segundos": segundos,
            "sessoes": int(sessoes or 0),
            "percentual": (
                round(100.0 * segundos / semana_segundos, 1)
                if semana_segundos > 0
                else 0.0
            ),
        })

    return {
        "data": hoje,
        "inicio_semana": inicio_semana.isoformat(),
        "fim_semana": fim_semana.isoformat(),
        "hoje_segundos": hoje_segundos,
        "hoje_sessoes": hoje_sessoes,
        "hoje_concluidas": int(hoje_row[2] or 0),
        "semana_segundos": semana_segundos,
        "semana_sessoes": semana_sessoes,
        "semana_concluidas": int(semana_row[2] or 0),
        "dias_com_foco_semana": int(semana_row[3] or 0),
        "media_sessao_semana": (
            int(round(semana_segundos / semana_sessoes))
            if semana_sessoes > 0 else 0
        ),
        "distribuicao_semana": distribuicao_semana,
        "total_segundos": int(total_row[0] or 0),
        "total_sessoes": int(total_row[1] or 0),
        "ultima_sessao": (
            {
                "inicio": ultima_row[0],
                "segundos": int(ultima_row[1] or 0),
                "disciplina": ultima_row[2],
                "topico": ultima_row[3],
            }
            if ultima_row
            else None
        ),
        "melhor_sessao_semana": (
            {
                "inicio": melhor_semana_row[0],
                "segundos": int(melhor_semana_row[1] or 0),
                "disciplina": melhor_semana_row[2],
                "topico": melhor_semana_row[3],
            }
            if melhor_semana_row
            else None
        ),
    }



def registrar_vinculo_foco_questoes(sessao_foco_id, sessao_questoes_id):
    sessao_foco_id = int(sessao_foco_id)
    sessao_questoes_id = int(sessao_questoes_id)
    with conectar() as conexao:
        foco = conexao.execute(
            "SELECT 1 FROM sessoes_foco WHERE id = ?",
            (sessao_foco_id,),
        ).fetchone()
        questoes = conexao.execute(
            "SELECT 1 FROM sessoes_questoes WHERE id = ?",
            (sessao_questoes_id,),
        ).fetchone()
        if foco is None or questoes is None:
            return False
        conexao.execute(
            """
            INSERT OR IGNORE INTO foco_questoes (sessao_foco_id, sessao_questoes_id)
            VALUES (?, ?)
            """,
            (sessao_foco_id, sessao_questoes_id),
        )
    return True


def obter_resultado_foco_questoes(sessao_foco_id):
    """Agrega as baterias de questões executadas durante uma sessão de Foco."""
    sessao_foco_id = int(sessao_foco_id)
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                fq.sessao_questoes_id,
                es.dominio_medio_antes,
                es.dominio_medio_depois,
                es.cobertura_media_antes,
                es.cobertura_media_depois,
                es.tempo_segundos
            FROM foco_questoes fq
            LEFT JOIN efetividade_sessoes es
                ON es.sessao_id = fq.sessao_questoes_id
            WHERE fq.sessao_foco_id = ?
            ORDER BY fq.criado_em, fq.sessao_questoes_id
            """,
            (sessao_foco_id,),
        ).fetchall()

    if not linhas:
        return None

    resumos = []
    antes = []
    depois = []
    cobertura_antes = []
    cobertura_depois = []
    tempo_questoes = 0
    for linha in linhas:
        resumo = obter_resumo_sessao_questoes(linha[0])
        if resumo:
            resumos.append(resumo)
        if linha[1] is not None:
            antes.append(float(linha[1]))
        if linha[2] is not None:
            depois.append(float(linha[2]))
        if linha[3] is not None:
            cobertura_antes.append(float(linha[3]))
        if linha[4] is not None:
            cobertura_depois.append(float(linha[4]))
        tempo_questoes += int(linha[5] or 0)

    respondidas = sum(int(item.get("respondidas") or 0) for item in resumos)
    acertos = sum(int(item.get("acertos") or 0) for item in resumos)
    erros = sum(int(item.get("erros") or 0) for item in resumos)
    puladas = sum(int(item.get("puladas") or 0) for item in resumos)
    desempenho = (100.0 * acertos / respondidas) if respondidas > 0 else None
    dominio_antes = (sum(antes) / len(antes)) if antes else None
    dominio_depois = (sum(depois) / len(depois)) if depois else None
    cobertura_ini = (sum(cobertura_antes) / len(cobertura_antes)) if cobertura_antes else None
    cobertura_fim = (sum(cobertura_depois) / len(cobertura_depois)) if cobertura_depois else None

    return {
        "sessoes_questoes_ids": [int(linha[0]) for linha in linhas],
        "sessoes_questoes": len(linhas),
        "respondidas": respondidas,
        "acertos": acertos,
        "erros": erros,
        "puladas": puladas,
        "desempenho": desempenho,
        "dominio_antes": dominio_antes,
        "dominio_depois": dominio_depois,
        "delta_dominio": (
            dominio_depois - dominio_antes
            if dominio_antes is not None and dominio_depois is not None
            else None
        ),
        "cobertura_antes": cobertura_ini,
        "cobertura_depois": cobertura_fim,
        "delta_cobertura": (
            cobertura_fim - cobertura_ini
            if cobertura_ini is not None and cobertura_fim is not None
            else None
        ),
        "tempo_questoes_segundos": tempo_questoes,
    }


def listar_sessoes_foco_periodo(data_inicio, data_fim):
    inicio = str(data_inicio or "")[:10]
    fim = str(data_fim or "")[:10]
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                id, inicio, fim, duracao_planejada, duracao_efetiva,
                disciplina_id, topico_id, disciplina_nome, topico_nome,
                tipo_atividade, concluida, observacao, meta_questoes,
                origem, plano_chave
            FROM sessoes_foco
            WHERE substr(inicio, 1, 10) BETWEEN ? AND ?
              AND duracao_efetiva > 0
            ORDER BY inicio DESC, id DESC
            """,
            (inicio, fim),
        ).fetchall()
    return [
        {
            "id": int(row[0]), "inicio": row[1], "fim": row[2],
            "duracao_planejada": int(row[3] or 0),
            "duracao_efetiva": int(row[4] or 0),
            "disciplina_id": row[5], "topico_id": row[6],
            "disciplina": row[7], "topico": row[8],
            "tipo_atividade": row[9], "concluida": bool(row[10]),
            "observacao": row[11], "meta_questoes": int(row[12] or 0),
            "origem": row[13], "plano_chave": row[14],
        }
        for row in linhas
    ]


def obter_fechamento_semanal(data_referencia=None, concurso_id=None):
    """Consolida foco, questões, revisões e sinais estratégicos da semana."""
    if data_referencia is None:
        referencia = date.today()
    elif isinstance(data_referencia, datetime):
        referencia = data_referencia.date()
    elif isinstance(data_referencia, date):
        referencia = data_referencia
    else:
        try:
            referencia = date.fromisoformat(str(data_referencia)[:10])
        except Exception:
            referencia = date.today()

    if concurso_id is None:
        concurso_id = obter_concurso_ativo()[0]
    concurso_id = int(concurso_id)

    inicio = referencia - timedelta(days=referencia.weekday())
    fim = inicio + timedelta(days=6)
    anterior_inicio = inicio - timedelta(days=7)
    anterior_fim = inicio - timedelta(days=1)
    resumo_foco = obter_resumo_foco(referencia)

    def desempenho_periodo(conexao, di, df):
        row = conexao.execute(
            """
            SELECT
                COUNT(CASE WHEN tq.correta IS NOT NULL THEN 1 END),
                COALESCE(SUM(CASE WHEN tq.correta = 1 THEN 1 ELSE 0 END), 0)
            FROM tentativas_questoes tq
            WHERE tq.concurso_id = ?
              AND substr(tq.respondida_em, 1, 10) BETWEEN ? AND ?
            """,
            (concurso_id, di.isoformat(), df.isoformat()),
        ).fetchone()
        respondidas = int(row[0] or 0)
        acertos = int(row[1] or 0)
        return respondidas, acertos, (100.0 * acertos / respondidas if respondidas else None)

    with conectar() as conexao:
        respondidas, acertos, desempenho = desempenho_periodo(conexao, inicio, fim)
        ant_resp, ant_acertos, ant_desempenho = desempenho_periodo(
            conexao, anterior_inicio, anterior_fim
        )

        revisoes = int(conexao.execute(
            """
            SELECT COUNT(*)
            FROM revisoes r
            JOIN topicos t ON t.id = r.topico_id
            JOIN disciplinas d ON d.id = t.disciplina_id
            JOIN disciplina_concurso_inclusao dc
              ON dc.disciplina_id = d.id AND dc.concurso_id = ? AND dc.incluido = 1 AND COALESCE(dc.pausado, 0) = 0
            JOIN topico_concurso_importancia tc
              ON tc.topico_id = t.id AND tc.concurso_id = ? AND tc.incluido = 1
            WHERE r.data BETWEEN ? AND ?
            """,
            (concurso_id, concurso_id, inicio.isoformat(), fim.isoformat()),
        ).fetchone()[0] or 0)

        disciplinas_rows = conexao.execute(
            """
            SELECT
                COALESCE(tq.disciplina_snapshot, d.nome, '—') AS disciplina,
                COUNT(CASE WHEN tq.correta IS NOT NULL THEN 1 END) AS respondidas,
                COALESCE(SUM(CASE WHEN tq.correta = 1 THEN 1 ELSE 0 END), 0) AS acertos
            FROM tentativas_questoes tq
            LEFT JOIN questoes q ON q.id = tq.questao_id
            LEFT JOIN topicos t ON t.id = q.topico_id
            LEFT JOIN disciplinas d ON d.id = t.disciplina_id
            WHERE tq.concurso_id = ?
              AND substr(tq.respondida_em, 1, 10) BETWEEN ? AND ?
              AND tq.correta IS NOT NULL
            GROUP BY disciplina
            ORDER BY respondidas DESC, disciplina COLLATE NOCASE
            """,
            (concurso_id, inicio.isoformat(), fim.isoformat()),
        ).fetchall()

        atual_por_disc = {}
        for nome, qtd, ac in disciplinas_rows:
            qtd = int(qtd or 0); ac = int(ac or 0)
            atual_por_disc[str(nome)] = {
                "questoes": qtd,
                "acertos": ac,
                "desempenho": (100.0 * ac / qtd if qtd else None),
            }

        anterior_rows = conexao.execute(
            """
            SELECT
                COALESCE(tq.disciplina_snapshot, d.nome, '—') AS disciplina,
                COUNT(CASE WHEN tq.correta IS NOT NULL THEN 1 END) AS respondidas,
                COALESCE(SUM(CASE WHEN tq.correta = 1 THEN 1 ELSE 0 END), 0) AS acertos
            FROM tentativas_questoes tq
            LEFT JOIN questoes q ON q.id = tq.questao_id
            LEFT JOIN topicos t ON t.id = q.topico_id
            LEFT JOIN disciplinas d ON d.id = t.disciplina_id
            WHERE tq.concurso_id = ?
              AND substr(tq.respondida_em, 1, 10) BETWEEN ? AND ?
              AND tq.correta IS NOT NULL
            GROUP BY disciplina
            """,
            (concurso_id, anterior_inicio.isoformat(), anterior_fim.isoformat()),
        ).fetchall()

    anterior_por_disc = {}
    for nome, qtd, ac in anterior_rows:
        qtd = int(qtd or 0); ac = int(ac or 0)
        anterior_por_disc[str(nome)] = (100.0 * ac / qtd if qtd else None, qtd)

    evolucoes = []
    for nome, atual in atual_por_disc.items():
        anterior = anterior_por_disc.get(nome)
        if not anterior or atual["desempenho"] is None or anterior[0] is None:
            continue
        if atual["questoes"] < 5 or anterior[1] < 5:
            continue
        evolucoes.append({
            "disciplina": nome,
            "delta": float(atual["desempenho"] - anterior[0]),
            "desempenho": atual["desempenho"],
            "questoes": atual["questoes"],
        })
    evolucoes.sort(key=lambda item: item["delta"], reverse=True)

    try:
        prioridades = obter_prioridades_sessao_adaptativa(concurso_id)[:3]
    except Exception:
        prioridades = []

    meta_horas = max(0, obter_configuracao_int("meta_foco_semanal_horas", 0))
    meta_segundos = meta_horas * 3600
    foco_pct = (
        min(100.0, 100.0 * resumo_foco["semana_segundos"] / meta_segundos)
        if meta_segundos > 0 else None
    )

    return {
        "inicio": inicio.isoformat(),
        "fim": fim.isoformat(),
        "foco_segundos": int(resumo_foco["semana_segundos"]),
        "sessoes": int(resumo_foco["semana_sessoes"]),
        "sessoes_concluidas": int(resumo_foco["semana_concluidas"]),
        "dias_com_foco": int(resumo_foco["dias_com_foco_semana"]),
        "distribuicao_foco": list(resumo_foco["distribuicao_semana"]),
        "meta_foco_horas": meta_horas,
        "meta_foco_percentual": foco_pct,
        "questoes": respondidas,
        "acertos": acertos,
        "desempenho": desempenho,
        "desempenho_anterior": ant_desempenho,
        "delta_desempenho": (
            desempenho - ant_desempenho
            if desempenho is not None and ant_desempenho is not None
            else None
        ),
        "revisoes": revisoes,
        "disciplinas_questoes": atual_por_disc,
        "maior_evolucao": evolucoes[0] if evolucoes else None,
        "prioridades": prioridades,
    }

# ============================================================
# EFICIÊNCIA V4 — calibração e histórico de recomendações
# ============================================================

def obter_calibracao_foco(dias=120):
    """Aprende durações a partir do tempo REAL das sessões concluídas.

    Estimativas nunca entram aqui. Para ritmo de questões, usa somente
    questões efetivamente respondidas em baterias vinculadas ao Modo Foco.
    """
    try:
        dias = max(14, min(3650, int(dias)))
    except Exception:
        dias = 120
    limite = (date.today() - timedelta(days=dias)).isoformat()

    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT
                sf.id,
                COALESCE(NULLIF(trim(sf.disciplina_nome), ''), 'Livre / outros') AS disciplina,
                COALESCE(NULLIF(trim(sf.tipo_atividade), ''), 'Estudo livre') AS atividade,
                sf.duracao_efetiva,
                sf.concluida,
                COUNT(CASE WHEN tq.correta IS NOT NULL THEN 1 END) AS respondidas
            FROM sessoes_foco sf
            LEFT JOIN foco_questoes fq
                ON fq.sessao_foco_id = sf.id
            LEFT JOIN tentativas_questoes tq
                ON tq.sessao_id = fq.sessao_questoes_id
            WHERE sf.duracao_efetiva > 0
              AND substr(sf.inicio, 1, 10) >= ?
            GROUP BY sf.id, disciplina, atividade, sf.duracao_efetiva, sf.concluida
            ORDER BY sf.inicio DESC
            """,
            (limite,),
        ).fetchall()

    por_disciplina_raw = {}
    por_atividade_raw = {}
    global_q = []
    for _sid, disciplina, atividade, duracao, concluida, respondidas in linhas:
        duracao = int(duracao or 0)
        respondidas = int(respondidas or 0)
        disciplina = str(disciplina or "Livre / outros")
        atividade = str(atividade or "Estudo livre")
        if bool(concluida) and duracao >= 60:
            por_atividade_raw.setdefault(atividade, []).append(duracao / 60.0)
        if respondidas >= 5 and duracao >= 60:
            segundos_q = duracao / float(respondidas)
            # Remove valores evidentemente incompatíveis com uma bateria real.
            if 8 <= segundos_q <= 900:
                global_q.append(segundos_q)
                por_disciplina_raw.setdefault(disciplina, []).append(segundos_q)

    por_disciplina = {}
    for nome, valores in por_disciplina_raw.items():
        por_disciplina[nome] = {
            "amostras_questoes": len(valores),
            "segundos_por_questao": round(float(statistics.median(valores)), 2),
        }

    por_atividade = {}
    for nome, valores in por_atividade_raw.items():
        por_atividade[nome] = {
            "amostras": len(valores),
            "mediana_minutos": round(float(statistics.median(valores)), 1),
        }

    return {
        "dias": dias,
        "sessoes_analisadas": len(linhas),
        "por_disciplina": por_disciplina,
        "por_atividade": por_atividade,
        "questoes_global": {
            "amostras": len(global_q),
            "segundos_por_questao": (
                round(float(statistics.median(global_q)), 2) if global_q else None
            ),
        },
    }


def registrar_recomendacao_estudo(concurso_id, recomendacao):
    recomendacao = dict(recomendacao or {})
    concurso_id = int(concurso_id) if concurso_id not in (None, "") else None
    topico_id = recomendacao.get("topico_id")
    disciplina_id = None
    if topico_id not in (None, ""):
        try:
            topico_id = int(topico_id)
            with conectar() as conexao:
                linha = conexao.execute(
                    "SELECT disciplina_id FROM topicos WHERE id = ?",
                    (topico_id,),
                ).fetchone()
                if linha:
                    disciplina_id = int(linha[0])
                else:
                    topico_id = None
                    disciplina_id = None
        except Exception:
            topico_id = None
            disciplina_id = None

    explicacao = {
        "versao_motor": recomendacao.get("versao_motor"),
        "score_explicado": recomendacao.get("score_explicado") or [],
        "motivos": recomendacao.get("motivos") or [],
        "evidencias_objetivas": recomendacao.get("evidencias_objetivas") or [],
        "resumo_decisao": recomendacao.get("resumo_decisao"),
        "eixos_v5": recomendacao.get("eixos_v5") or {},
        "pesos_v5": recomendacao.get("pesos_v5") or {},
        "criterio_selecao_v5": recomendacao.get("criterio_selecao_v5"),
        "ranking_resumo": recomendacao.get("ranking_resumo") or [],
        "calibracao_aplicada": bool(recomendacao.get("calibracao_aplicada")),
    }
    with conectar() as conexao:
        cursor = conexao.execute(
            """
            INSERT INTO recomendacoes_estudo (
                concurso_id, origem, disciplina_id, topico_id,
                disciplina_nome, topico_nome, atividade,
                minutos_sugeridos, questoes_alvo, score_total,
                explicacao_json, decisao
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'exibida')
            """,
            (
                concurso_id,
                str(recomendacao.get("origem") or ""),
                disciplina_id,
                topico_id,
                str(recomendacao.get("disciplina") or "") or None,
                str(recomendacao.get("topico") or "") or None,
                str(recomendacao.get("atividade") or "") or None,
                int(recomendacao.get("minutos") or 0),
                int(recomendacao.get("questoes_alvo") or 0),
                float(recomendacao.get("score_total") or 0.0),
                json.dumps(explicacao, ensure_ascii=False),
            ),
        )
        return int(cursor.lastrowid)


def atualizar_decisao_recomendacao(recomendacao_id, decisao, minutos_escolhidos=None):
    if recomendacao_id in (None, ""):
        return False
    decisao = str(decisao or "").strip().lower() or "ignorada"
    minutos = None
    if minutos_escolhidos not in (None, ""):
        try:
            minutos = max(0, int(minutos_escolhidos))
        except Exception:
            minutos = None
    with conectar() as conexao:
        cursor = conexao.execute(
            """
            UPDATE recomendacoes_estudo
            SET decisao = ?,
                decidido_em = datetime('now', 'localtime'),
                minutos_escolhidos = ?
            WHERE id = ?
            """,
            (decisao, minutos, int(recomendacao_id)),
        )
        return cursor.rowcount > 0


def obter_perfil_decisoes_recomendacao(concurso_id, dias=90):
    concurso_id = int(concurso_id)
    try:
        dias = max(14, min(730, int(dias)))
    except Exception:
        dias = 90
    limite = (date.today() - timedelta(days=dias)).isoformat()
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT decisao, minutos_sugeridos, minutos_escolhidos
            FROM recomendacoes_estudo
            WHERE concurso_id = ?
              AND substr(criado_em, 1, 10) >= ?
              AND decisao <> 'exibida'
            ORDER BY criado_em DESC, id DESC
            LIMIT 300
            """,
            (concurso_id, limite),
        ).fetchall()

    aceitas_valores = []
    aceitas = 0
    ignoradas = 0
    diretas = 0
    for decisao, sugeridos, escolhidos in linhas:
        decisao = str(decisao or "").lower()
        if decisao in {"aceita", "aceita_direta"}:
            aceitas += 1
            if decisao == "aceita_direta":
                diretas += 1
            valor = escolhidos if escolhidos not in (None, 0) else sugeridos
            if valor:
                aceitas_valores.append(int(valor))
        elif decisao in {"ignorada", "cancelada"}:
            ignoradas += 1

    total = aceitas + ignoradas
    return {
        "dias": dias,
        "total_decisoes": total,
        "aceitas": aceitas,
        "aceitas_diretas": diretas,
        "ignoradas": ignoradas,
        "taxa_aceite": (100.0 * aceitas / total if total else None),
        "mediana_minutos_aceitos": (
            float(statistics.median(aceitas_valores)) if aceitas_valores else None
        ),
    }

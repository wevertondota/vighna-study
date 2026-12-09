"""Central de Recursos do VighnaStudy — L05c (rotas e prioridades).

UI da Central: os 27 recursos permanecem. A Revisao Inteligente passa
para Questoes e a rota Disciplinas abre a lista do perfil com acesso aos
topicos editaveis. O catalogo e filtrado localmente, sem BD.
"""

import unicodedata

from PySide6.QtCore import Qt, QSize, Signal, QRect, QEvent, QTimer
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QLayout, QStyle,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from PySide6.QtGui import QColor, QPainter

from icones import criar_icone
from ui.design import render_native_qss, render_qss


# Identificadores, categorias, titulos e descricoes preservados do L05.
CATALOGO_RECURSOS = (
    ("inicio", "Navegação", "Início", "Voltar ao portal das três áreas."),
    ("dashboard", "Navegação", "Dashboard de Estudos", "Foco, metas, recomendação e progresso."),
    ("simulados_treinos", "Navegação", "Simulados e Treinos", "Central das modalidades de prática."),
    ("foco", "Estudo", "Modo Foco", "Cronômetro de concentração e sessões."),
    ("disciplinas", "Estudo", "Disciplinas e tópicos", "Listar disciplinas do perfil e gerenciar seus tópicos."),
    ("algoritmo", "Estudo", "Recomendação do algoritmo", "Ir à próxima sessão sugerida."),
    ("jornada", "Estudo", "Jornada do Dia", "Planejar e executar a sequência de estudo."),
    ("questoes", "Questões", "Central de Questões", "Cadastrar, importar e gerenciar o banco."),
    ("bateria", "Questões", "Bateria personalizada", "Configurar uma sessão de questões."),
    ("simulado", "Questões", "Simulado", "Montar uma prova com questões do perfil."),
    ("adaptativo", "Questões", "Treino adaptativo", "Praticar questões por necessidade."),
    ("revisao", "Questões", "Revisão Inteligente", "Acessar a fila de revisões prioritárias."),
    ("banco_erros", "Questões", "Banco de Erros", "Consultar pendências e recuperação."),
    ("historico", "Questões", "Histórico de questões", "Consultar tentativas registradas."),
    ("calendario", "Planejamento", "Calendário", "Consultar tarefas, dias e revisões."),
    ("plano_acao", "Planejamento", "Plano de Ação", "Ver o planejamento automático existente."),
    ("config_planejamento", "Planejamento", "Configuração de planejamento", "Ajustar parâmetros de estudo."),
    ("fechamento", "Planejamento", "Fechamento semanal", "Consultar o balanço da semana."),
    ("estatisticas", "Análise", "Estatísticas", "Analisar acertos, tempo e evolução."),
    ("relatorios", "Análise", "Relatórios", "Consultar relatórios do desempenho."),
    ("progresso_edital", "Análise", "Progresso do edital", "Ver cobertura e avanço do conteúdo."),
    ("previsao_edital", "Análise", "Previsão do edital", "Analisar estimativas e projeções."),
    ("alertas", "Análise", "Alertas de conteúdo", "Examinar pontos que exigem atenção."),
    ("pausa", "Ferramentas", "Pausa & Desafios", "Acessar jogos e pausas."),
    ("perfis", "Ferramentas", "Gerenciar perfis", "Criar ou ajustar concursos ativos."),
    ("configuracoes", "Ferramentas", "Configurações", "Preferências, aparência e atualizações."),
    ("diagnostico", "Ferramentas", "Diagnóstico técnico", "Verificar a integridade do ambiente."),
)

# A vitrine nao duplica entradas: itens destacados sao retirados de seus
# grupos originais e a Navegacao aparece por ultimo, de modo compacto.
PRIORITARIOS = (
    "questoes", "estatisticas", "relatorios",
    "disciplinas", "calendario",
)
GRUPOS_SECUNDARIOS = (
    "Questões", "Estudo", "Planejamento", "Análise", "Ferramentas", "Navegação",
)

# Nome QtAwesome + alternativa textual, caso a fonte opcional nao esteja instalada.
ICONES_RECURSOS = {
    "questoes": ("fa6s.database", "▦"),
    "estatisticas": ("fa6s.chart-column", "▥"),
    "relatorios": ("fa6s.chart-pie", "◔"),
    "disciplinas": ("fa6s.book-open", "▣"),
    "revisao": ("fa6s.arrows-rotate", "↻"),
    "calendario": ("fa6s.calendar-days", "▦"),
    "inicio": ("fa6s.house", "⌂"),
    "dashboard": ("fa6s.chart-line", "▥"),
    "simulados_treinos": ("fa6s.clipboard-check", "☷"),
    "foco": ("fa6s.bullseye", "◎"),
    "algoritmo": ("fa6s.wand-magic-sparkles", "✧"),
    "jornada": ("fa6s.list-check", "☷"),
    "bateria": ("fa6s.list-check", "☷"),
    "simulado": ("fa6s.file-circle-check", "▤"),
    "adaptativo": ("fa6s.sliders", "≡"),
    "banco_erros": ("fa6s.triangle-exclamation", "!"),
    "historico": ("fa6s.clock-rotate-left", "◷"),
    "plano_acao": ("fa6s.route", "↗"),
    "config_planejamento": ("fa6s.sliders", "≡"),
    "fechamento": ("fa6s.calendar-check", "✓"),
    "progresso_edital": ("fa6s.bars-progress", "▤"),
    "previsao_edital": ("fa6s.chart-line", "↗"),
    "alertas": ("fa6s.bell", "!"),
    "pausa": ("fa6s.trophy", "☆"),
    "perfis": ("fa6s.users", "♙"),
    "configuracoes": ("fa6s.gear", "⚙"),
    "diagnostico": ("fa6s.stethoscope", "+"),
}

ESTILO_PORTAL_RECURSOS = r"""
QWidget#portalRecursosPage { background: {{color:canvas.app}}; }
QScrollArea#portalRecursosScroll, QWidget#portalRecursosConteudo {
    background: transparent; border: none;
}
QFrame#portalRecursosCabecalho {
    background-color: {{color:surface.secondary}};
    border: 1px solid {{color:border.default}};
    border-radius: 11px;
}
QLabel#portalRecursosTitulo { color: {{color:text.primary}}; font-size: 17pt; font-weight: 800; }
QLabel#portalRecursosSubtitulo { color: {{color:text.secondary}}; font-size: 10pt; }
QWidget#portalRecursosGrupoCabecalho { background: transparent; border: none; padding: 0; }
QLabel#portalRecursosGrupo { min-height: 0px; padding: 0px; color: {{color:text.primary}}; font-size: 10pt; font-weight: 700; }
QLabel#portalRecursosGrupoContador { min-height: 0px; padding: 0px; color: {{color:text.muted}}; font-size: 9pt; }
QFrame#portalRecursosDivisor { background-color: {{color:border.default}}; border: none; max-height: 1px; }
QLabel#portalRecursosCardTitulo { padding: 0; margin: 0; min-height: 0px; color: {{color:text.primary}}; font-size: 10pt; font-weight: 700; }
QLabel#portalRecursosCardDescricao { padding: 0; margin: 0; min-height: 0px; color: {{color:text.secondary}}; font-size: 8.5pt; }
QLabel#portalRecursosCardSeta { color: {{color:text.muted}}; font-size: 15pt; }
QLabel#portalRecursosIcone { color: {{color:dashboard.nav_border}}; font-size: 15pt; }
QLabel#portalRecursosContador { color: {{color:text.muted}}; font-size: 9pt; }
QLineEdit#portalRecursosFiltro, QComboBox#portalRecursosCategoria {
    background-color: {{color:surface.secondary}};
    color: {{color:text.primary}};
    border: 1px solid {{color:border.default}};
    border-radius: 8px;
    min-height: 26px;
    padding: 3px 9px;
    selection-background-color: {{color:dashboard.nav_surface}};
}
/* Cartao clicavel baseado em QFrame: duas linhas de QLabel sem recorte de
   conteudo pelo QStyle de QPushButton. Mouse e teclado sao tratados no widget. */
QFrame#portalRecursosCard {
    background-color: transparent;
    border: 1px solid transparent;
    border-bottom: 1px solid {{color:border.default}};
    border-radius: 4px;
}
QFrame#portalRecursosPainel {
    background-color: {{color:surface.secondary}};
    border: 1px solid {{color:border.default}};
    border-radius: 8px;
}
QWidget#portalRecursosPage QLabel { background: transparent; border: none; }
QLabel#portalRecursosVazio { color: {{color:text.secondary}}; font-size: 12pt; }
QFrame#portalRecursosCard:hover,
QFrame#portalRecursosCard:focus {
    background-color: {{color:dashboard.nav_hover_surface}};
    border-color: {{color:dashboard.nav_hover_border}};
}
QFrame#portalRecursosCard[portalPressed="true"] {
    background-color: {{color:dashboard.nav_surface}};
}
QPushButton#portalRecursosVoltar {
    background-color: {{color:surface.secondary}};
    color: {{color:dashboard.nav_text}};
    border: 1px solid {{color:border.default}};
    border-radius: 6px;
    min-height: 26px;
    padding: 3px 9px;
    font-size: 9pt;
    font-weight: 700;
}
QPushButton#portalRecursosVoltar:hover {
    background-color: {{color:dashboard.nav_hover_surface}};
    border-color: {{color:dashboard.nav_hover_border}};
}
"""


class CartaoRecurso(QFrame):
    """Card acessivel e acionavel, sem usar QPushButton como layout pai.

    QFrame deixa os QLabel renderizarem o tamanho natural, inclusive sob
    escalas DPI diferentes. A navegacao por mouse/Enter/Espaco e preservada.
    """
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("portalRecursosCard")
        self.setAttribute(Qt.WA_Hover, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self._mouse_pressionado = False

    def mousePressEvent(self, evento):
        if evento.button() == Qt.LeftButton:
            self.setFocus(Qt.MouseFocusReason)
            self._mouse_pressionado = True
            self.setProperty("portalPressed", True)
            self.style().unpolish(self)
            self.style().polish(self)
            evento.accept()
            return
        super().mousePressEvent(evento)

    def mouseReleaseEvent(self, evento):
        if evento.button() == Qt.LeftButton:
            ativar = self._mouse_pressionado and self.rect().contains(evento.pos())
            self._mouse_pressionado = False
            self.setProperty("portalPressed", False)
            self.style().unpolish(self)
            self.style().polish(self)
            if ativar:
                self.clicked.emit()
            evento.accept()
            return
        super().mouseReleaseEvent(evento)

    def keyPressEvent(self, evento):
        if evento.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
            evento.accept()
            return
        super().keyPressEvent(evento)


def _texto(conteudo, nome, quebra=True):
    texto = QLabel(conteudo)
    texto.setObjectName(nome)
    texto.setWordWrap(quebra)
    # Evita interceptar o mouse no card clicavel que contem os textos.
    texto.setAttribute(Qt.WA_TransparentForMouseEvents, True)
    return texto


def normalizar_filtro(texto):
    texto = unicodedata.normalize("NFKD", str(texto or "").casefold())
    return "".join(c for c in texto if not unicodedata.combining(c)).strip()


def _criar_card(ident, rotulo, descricao, acao, *, destaque=False, compacto=False):
    """Card sem clipping: QLabel e layout dimensionam o QFrame naturalmente."""
    card = CartaoRecurso()
    card.setProperty("portalFeatured", bool(destaque))
    card.setProperty("portalCompact", bool(compacto))
    card.setAccessibleName(f"Abrir {rotulo}")
    card.setAccessibleDescription(descricao)
    card.setMinimumWidth(0)
    card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    card.setFixedHeight(42)
    card.clicked.connect(acao)

    linha = QHBoxLayout(card)
    linha.setContentsMargins(7, 3, 7, 3)
    linha.setSpacing(7)
    icone = _texto("", "portalRecursosIcone", False)
    icone.setAlignment(Qt.AlignCenter)
    icone.setFixedSize(23, 23)
    linha.addWidget(icone)

    info = QVBoxLayout()
    info.setContentsMargins(0, 0, 0, 0)
    info.setSpacing(1)
    titulo = _texto(rotulo, "portalRecursosCardTitulo")
    titulo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    titulo.setMargin(0)
    titulo.setIndent(0)
    info.addWidget(titulo)
    subtitulo = _texto(descricao, "portalRecursosCardDescricao")
    subtitulo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    subtitulo.setMargin(0)
    subtitulo.setIndent(0)
    info.addWidget(subtitulo)
    linha.addLayout(info, 1)

    seta = _texto("›", "portalRecursosCardSeta", False)
    seta.setAlignment(Qt.AlignCenter)
    seta.setFixedWidth(12)
    linha.addWidget(seta)
    card._textos_recursos = (titulo, subtitulo)
    return card, icone


CORES_GRUPOS = {
    "Ferramentas principais": "#5EABC0", "Questões": "#A8E9D6",
    "Estudo": "#A5A3D3", "Planejamento": "#E5C88E",
    "Análise": "#87B4D1", "Ferramentas": "#B0C2D0", "Navegação": "#87A6BA",
}
COLUNAS_PADRAO = (("Ferramentas principais", "Análise"),
                  ("Questões", "Estudo"), ("Planejamento", "Ferramentas", "Navegação"))
MENU_QSS = r"""
QMenu { background: {{color:surface.secondary}}; color: {{color:text.primary}};
        border: 1px solid {{color:border.default}}; padding: 4px; }
QMenu::item { padding: 7px 18px 7px 10px; background: transparent; }
QMenu::item:selected { background: {{color:dashboard.nav_hover_surface}};
                       color: {{color:text.primary}}; }
QMenu::item:disabled { color: {{color:text.muted}}; }
"""


def _render(tema, template):
    if tema == "futurista":
        cores = {"canvas.app": "#091421", "surface.secondary": "#102331",
                 "border.default": "#294452", "text.primary": "#E5EFF5",
                 "text.secondary": "#B0C2D0", "text.muted": "#87A6BA",
                 "dashboard.nav_surface": "#1C3D4B", "dashboard.nav_hover_surface": "#183642",
                 "dashboard.nav_hover_border": "#5EABC0", "dashboard.nav_text": "#E5EFF5",
                 "dashboard.nav_border": "#5EABC0"}
        for chave, cor in cores.items():
            template = template.replace("{{color:" + chave + "}}", cor)
        return render_native_qss(template)
    return render_qss(tema, template)


class _CategoriaRecursos(QComboBox):
    def showPopup(self):
        if not self.isEnabled() or not self.count():
            return
        menu = QMenu(self)
        menu.setMinimumWidth(self.width())
        menu.setStyleSheet(getattr(self, "_menu_qss", ""))
        acoes = []
        for i in range(self.count()):
            acao = menu.addAction(("✓  " if i == self.currentIndex() else "    ") + self.itemText(i))
            acoes.append(acao)
        if 0 <= self.currentIndex() < len(acoes):
            menu.setActiveAction(acoes[self.currentIndex()])
        try:
            escolhida = menu.exec(self.mapToGlobal(self.rect().bottomLeft()))
            if escolhida in acoes:
                indice = acoes.index(escolhida)
                self.setCurrentIndex(indice)
                self.activated.emit(indice)
                self.textActivated.emit(self.itemText(indice))
        finally:
            menu.deleteLater()


class _PaginaRecursos(QWidget):
    def resizeEvent(self, evento):
        super().resizeEvent(evento)
        reorganizar = getattr(self, "_reorganizar", None)
        if reorganizar is not None:
            reorganizar()
        ajustar = getattr(self, "_agendar_alturas", None)
        if ajustar is not None:
            ajustar()

    def eventFilter(self, objeto, evento):
        if objeto is getattr(self, "_viewport_recursos", None) and evento.type() == QEvent.Resize:
            ajustar = getattr(self, "_agendar_alturas", None)
            if ajustar is not None:
                ajustar()
        return super().eventFilter(objeto, evento)


def _altura_texto(rotulo, largura):
    """Mede somente a tipografia, nunca o sizeHint do layout anterior."""
    rotulo.ensurePolished()
    fm = rotulo.fontMetrics()
    ret = fm.boundingRect(QRect(0, 0, max(1, largura), 10000),
                          int(getattr(Qt.TextWordWrap, "value", Qt.TextWordWrap)), rotulo.text())
    return max(fm.height(), ret.height()) + 1


def _altura_recurso(altura_titulo, altura_descricao, margem_vertical):
    return max(42, max(23, altura_titulo + altura_descricao + 1) + margem_vertical)


def _altura_painel(alturas, cabecalho, margem_vertical, espaco):
    return sum(alturas) + cabecalho + 1 + 2 * espaco + margem_vertical


def _numero_colunas(largura):
    return 3 if largura >= 1120 else (2 if largura >= 760 else 1)


def _distribuir_grupos(nomes, pesos, n):
    """Distribui grupos inteiros, sem duplicar ou perder recursos."""
    if n == 3 and set(nomes) == {g for col in COLUNAS_PADRAO for g in col}:
        return COLUNAS_PADRAO
    if n == 1:
        return (tuple(nomes),)
    colunas = [[] for _ in range(n)]
    alturas = [0] * n
    for nome in nomes:
        destino = min(range(n), key=lambda i: (alturas[i], i))
        colunas[destino].append(nome)
        alturas[destino] += pesos[nome] + 1
    return tuple(tuple(col) for col in colunas)


def _pintar_icone(rotulo, ident, tema):
    nome, fallback = ICONES_RECURSOS[ident]
    icone = criar_icone(nome, tema=tema, papel="destaque")
    imagem = icone.pixmap(QSize(18, 18))
    grupo = "Ferramentas principais" if ident in PRIORITARIOS else next(
        r[1] for r in CATALOGO_RECURSOS if r[0] == ident)
    cor = CORES_GRUPOS[grupo] if tema == "futurista" else None
    rotulo.setStyleSheet("color: " + cor + ";" if cor else "")
    if imagem.isNull():
        rotulo.clear()
        rotulo.setText(fallback)
    else:
        if cor:
            pintor = QPainter(imagem)
            pintor.setCompositionMode(QPainter.CompositionMode_SourceIn)
            pintor.fillRect(imagem.rect(), QColor(cor))
            pintor.end()
        rotulo.setText("")
        rotulo.setPixmap(imagem)


def criar_portal_recursos(*, abrir_inicio, abrir_dashboard, abrir_destinos):
    """Cria a central reorganizada sem modificar nenhum destino registrado."""
    mapa = dict(abrir_destinos)
    ids = {r[0] for r in CATALOGO_RECURSOS}
    if ids != set(mapa) or len(ids) != len(CATALOGO_RECURSOS):
        raise ValueError("O catálogo de recursos exige uma rota única para cada destino")

    pagina = _PaginaRecursos()
    pagina.setObjectName("portalRecursosPage")
    base = QVBoxLayout(pagina)
    base.setContentsMargins(14, 10, 14, 10)
    base.setSpacing(8)
    scroll = QScrollArea()
    scroll.setObjectName("portalRecursosScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    corpo = QWidget()
    corpo.setObjectName("portalRecursosConteudo")
    coluna = QVBoxLayout(corpo)
    coluna.setContentsMargins(0, 0, 2, 0)
    coluna.setSpacing(8)
    coluna.setSizeConstraint(QLayout.SetMinimumSize)

    topo = QFrame()
    topo.setObjectName("portalRecursosCabecalho")
    linha_topo = QHBoxLayout(topo)
    linha_topo.setContentsMargins(12, 7, 12, 7)
    titulo = QVBoxLayout()
    titulo.setSpacing(2)
    titulo.addWidget(_texto("Central de Recursos", "portalRecursosTitulo"))
    titulo.addWidget(_texto("Ferramentas do VighnaStudy, organizadas por função.", "portalRecursosSubtitulo"))
    linha_topo.addLayout(titulo, 1)
    for rotulo, acao in (("← Início", abrir_inicio), ("Dashboard", abrir_dashboard)):
        botao = QPushButton(rotulo)
        botao.setObjectName("portalRecursosVoltar")
        botao.setCursor(Qt.PointingHandCursor)
        botao.clicked.connect(lambda _checked=False, fn=acao: fn())
        linha_topo.addWidget(botao)
    base.addWidget(topo)

    filtros = QHBoxLayout()
    filtros.setSpacing(10)
    busca = QLineEdit()
    busca.setObjectName("portalRecursosFiltro")
    busca.setPlaceholderText("Buscar ferramenta, tela ou assunto...")
    busca.setClearButtonEnabled(True)
    busca.setAccessibleName("Buscar recursos")
    busca._icone_busca = busca.addAction(criar_icone("fa6s.magnifying-glass", tema="futurista", papel="acao"), QLineEdit.LeadingPosition)
    filtros.addWidget(busca, 1)
    categoria = _CategoriaRecursos()
    categoria.setObjectName("portalRecursosCategoria")
    categoria.addItem("Todas as categorias")
    categoria.addItem("Ferramentas principais")
    for nome in GRUPOS_SECUNDARIOS:
        categoria.addItem(nome)
    categoria.setMinimumWidth(165)
    categoria.setAccessibleName("Filtrar categoria de recursos")
    filtros.addWidget(categoria)
    contador = _texto("", "portalRecursosContador", False)
    filtros.addWidget(contador)
    base.addLayout(filtros)

    # Cada item aparece uma vez: primeiro cinco destaques, depois os demais.
    por_id = {item[0]: item for item in CATALOGO_RECURSOS}
    secao_dados = [("Ferramentas principais", [por_id[i] for i in PRIORITARIOS])]
    for nome in GRUPOS_SECUNDARIOS:
        secao_dados.append((nome, [item for item in CATALOGO_RECURSOS
                                   if item[1] == nome and item[0] not in PRIORITARIOS]))
    grupos = []
    icones = []
    titulos_grupos = []
    grade_paineis = QHBoxLayout()
    grade_paineis.setContentsMargins(0, 0, 0, 0)
    grade_paineis.setSpacing(8)
    coluna.addLayout(grade_paineis, 0)
    colunas_widgets = []
    for i in range(3):
        suporte = QWidget(corpo)
        suporte.setObjectName("portalRecursosConteudo")
        suporte.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        layout = QVBoxLayout(suporte)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        grade_paineis.addWidget(suporte, 1)
        colunas_widgets.append((suporte, layout))
    vazio = _texto("Nenhum recurso encontrado. Experimente outro termo.", "portalRecursosVazio")
    vazio.setAlignment(Qt.AlignCenter)
    coluna.addWidget(vazio, 1)
    for nome, itens in secao_dados:
        if not itens:
            continue
        secao = QFrame(corpo)
        secao.setObjectName("portalRecursosPainel")
        secao.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        secao_layout = QVBoxLayout(secao)
        secao_layout.setContentsMargins(7, 4, 7, 4)
        secao_layout.setSpacing(3)
        # Cabecalho medido a partir da fonte, independente dos cards.
        faixa = QWidget(secao)
        faixa.setObjectName("portalRecursosGrupoCabecalho")
        faixa.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        faixa.setFixedHeight(26)
        cabecalho = QHBoxLayout(faixa)
        cabecalho.setContentsMargins(0, 0, 0, 0)
        cabecalho.setSpacing(6)
        titulo_grupo = _texto(nome, "portalRecursosGrupo", False)
        titulo_grupo.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        titulos_grupos.append((titulo_grupo, nome))
        cabecalho.addWidget(titulo_grupo, 1, Qt.AlignVCenter)
        qtde = _texto("", "portalRecursosGrupoContador", False)
        qtde.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        cabecalho.addWidget(qtde, 0, Qt.AlignVCenter)
        secao_layout.addWidget(faixa, 0)
        divisoria = QFrame()
        divisoria.setObjectName("portalRecursosDivisor")
        divisoria.setFixedHeight(1)
        secao_layout.addWidget(divisoria)
        grade = QVBoxLayout()
        grade.setContentsMargins(0, 0, 0, 0)
        grade.setSpacing(0)
        colunas = 1
        secao_layout.addLayout(grade, 0)
        widgets = []
        for ident, grupo, rotulo, descricao in itens:
            card, icone = _criar_card(ident, rotulo, descricao, mapa[ident],
                                      destaque=nome == "Ferramentas principais",
                                      compacto=nome == "Navegação")
            widgets.append((card, ident, grupo, rotulo, descricao))
            icones.append((icone, ident))
        grupos.append((nome, secao, grade, qtde, colunas, widgets))
    coluna.addStretch(1)
    pesos = {}
    estado = [None]
    temporizador = QTimer(pagina)
    temporizador.setSingleShot(True)

    def atualizar_alturas():
        if estado[0] is None:
            return
        distribuicao = estado[0][1]
        n = max(1, sum(bool(lista) for lista in distribuicao))
        # Reserva a largura da barra mesmo quando oculta: impede ciclos
        # de quebra de texto/rolagem durante resize. Nenhum hint ancestral.
        reserva = scroll.style().pixelMetric(QStyle.PM_ScrollBarExtent)
        largura = min(scroll.viewport().width(), scroll.contentsRect().width() - reserva)
        if largura < 100:
            largura = max(100, pagina.width() - 28 - reserva)
        largura_coluna = max(1, (largura - 2 - 8 * (n - 1)) // n)
        for nome, secao, grade, _, _, widgets in grupos:
            visiveis = [w[0] for w in widgets if not w[0].isHidden()]
            if not visiveis:
                continue
            secao.ensurePolished()
            painel_layout = secao.layout()
            margem = painel_layout.contentsMargins()
            borda = secao.contentsMargins()
            largura_card = largura_coluna - margem.left() - margem.right() - borda.left() - borda.right()
            alturas = []
            for card in visiveis:
                card.ensurePolished()
                cm = card.layout().contentsMargins()
                cb = card.contentsMargins()
                # Dois icones (23 e 12), dois gaps de 7; folga de 3 px.
                largura_texto = max(1, largura_card - cm.left() - cm.right()
                                    - cb.left() - cb.right() - 23 - 12 - 14 - 3)
                titulo, descricao = card._textos_recursos
                at = _altura_texto(titulo, largura_texto)
                ad = _altura_texto(descricao, largura_texto)
                titulo.setFixedHeight(at)
                descricao.setFixedHeight(ad)
                altura = _altura_recurso(at, ad, cm.top() + cm.bottom() + cb.top() + cb.bottom())
                card.setFixedHeight(altura)
                alturas.append(altura)
            faixa = painel_layout.itemAt(0).widget()
            for rotulo in faixa.findChildren(QLabel):
                rotulo.ensurePolished()
                rotulo.setMargin(0)
                rotulo.setIndent(0)
                rotulo.setFixedHeight(rotulo.fontMetrics().height() + 2)
            altura_faixa = max(26, max(w.height() for w in faixa.findChildren(QLabel)))
            faixa.setFixedHeight(altura_faixa)
            altura = _altura_painel(alturas, altura_faixa,
                                    margem.top() + margem.bottom() + borda.top() + borda.bottom(),
                                    painel_layout.spacing())
            secao.setFixedHeight(altura)
            painel_layout.invalidate()
            secao.updateGeometry()
        coluna.invalidate()
        corpo.updateGeometry()

    def agendar_alturas():
        if not temporizador.isActive():
            temporizador.start(0)

    temporizador.timeout.connect(atualizar_alturas)

    def reorganizar():
        n = _numero_colunas(pagina.width())
        nomes = [g[0] for g in grupos if pesos.get(g[0], 0)]
        distribuicao = _distribuir_grupos(nomes, pesos, min(n, max(1, len(nomes))))
        chave = (n, distribuicao)
        if estado[0] == chave:
            return
        estado[0] = chave
        por_nome = {g[0]: g for g in grupos}
        for suporte, layout in colunas_widgets:
            while layout.count():
                layout.takeAt(0)
        for i, (suporte, layout) in enumerate(colunas_widgets):
            lista = distribuicao[i] if i < len(distribuicao) else ()
            for nome in lista:
                secao = por_nome[nome][1]
                layout.addWidget(secao, 0)
                secao.show()
            layout.addStretch(1)
            suporte.setVisible(bool(lista))
            grade_paineis.setStretch(i, 1 if lista else 0)
        # Uma ordem de Tab coerente com as colunas visíveis.
        ordem = [busca, categoria]
        for lista in distribuicao:
            for nome in lista:
                ordem.extend(w[0] for w in por_nome[nome][5] if not w[0].isHidden())
        for anterior, seguinte in zip(ordem, ordem[1:]):
            QWidget.setTabOrder(anterior, seguinte)
        agendar_alturas()


    def filtrar():
        termo = normalizar_filtro(busca.text())
        opcao = categoria.currentText()
        quantidade = 0
        for nome, secao, grade, qtde, colunas, widgets in grupos:
            # Filtro de categoria respeita a categoria original do item; a
            # vitrine aceita filtro geral ou especificamente de destaques.
            posicao = 0
            for card, _, grupo, rotulo, descricao in widgets:
                dentro = (opcao == "Todas as categorias" or
                          (opcao == "Ferramentas principais" and nome == opcao) or
                          (opcao == grupo and opcao != "Ferramentas principais"))
                encontrado = not termo or termo in normalizar_filtro(
                    nome + " " + grupo + " " + rotulo + " " + descricao)
                visivel = dentro and encontrado
                grade.removeWidget(card)
                if visivel:
                    grade.addWidget(card)
                    posicao += 1
                    quantidade += 1
                card.setVisible(visivel)
            qtde.setText(f"{posicao} recursos" if posicao != 1 else "1 recurso")
            pesos[nome] = posicao
            secao.setVisible(posicao > 0)
        contador.setText(f"{quantidade} de {len(CATALOGO_RECURSOS)} recursos")
        vazio.setVisible(quantidade == 0)
        estado[0] = None
        reorganizar()
        scroll.verticalScrollBar().setValue(0)

    busca.textChanged.connect(lambda _texto: filtrar())
    categoria.currentIndexChanged.connect(lambda _indice: filtrar())
    scroll.setWidget(corpo)
    base.addWidget(scroll, 1)
    pagina._reorganizar = reorganizar
    pagina._agendar_alturas = agendar_alturas
    pagina._viewport_recursos = scroll.viewport()
    scroll.viewport().installEventFilter(pagina)
    filtrar()
    pagina.portal_recursos_busca = busca
    pagina.portal_recursos_categoria = categoria
    pagina.portal_recursos_icones = icones
    pagina.portal_recursos_grupos = grupos
    pagina.portal_recursos_titulos = titulos_grupos
    return pagina


def aplicar_estilo_recursos(pagina, tema):
    pagina.setStyleSheet(_render(tema, ESTILO_PORTAL_RECURSOS))
    pagina.portal_recursos_categoria._menu_qss = _render(tema, MENU_QSS)
    pagina.portal_recursos_busca._icone_busca.setIcon(criar_icone("fa6s.magnifying-glass", tema=tema, papel="acao"))
    for titulo, nome in getattr(pagina, "portal_recursos_titulos", ()):
        titulo.setStyleSheet("color: " + CORES_GRUPOS[nome] + ";" if tema == "futurista" else "")
    for rotulo, ident in getattr(pagina, "portal_recursos_icones", ()):
        _pintar_icone(rotulo, ident, tema)
    pagina._agendar_alturas()

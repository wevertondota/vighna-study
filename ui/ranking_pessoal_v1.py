"""Painel pessoal: recordes de tempo semanal, sem interferir nos brasões."""
from PySide6.QtCore import Qt, QTimer, QObject, Signal, QRunnable, QThreadPool, QSettings
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QWidget, QFrame, QLabel, QPushButton, QCheckBox,
    QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QApplication, QScrollArea)
from ui.ranking_pessoal_dados_v1 import consultar_ranking, duracao, periodo


class _Sinais(QObject):
    pronto = Signal(object, object)


class _Consulta(QRunnable):
    def __init__(self, caminho):
        super().__init__()
        self.caminho = caminho
        self.sinais = _Sinais()

    def run(self):
        try:
            dados = consultar_ranking(self.caminho)
        except Exception as exc:
            self.sinais.pronto.emit(None, str(exc))
        else:
            self.sinais.pronto.emit(dados, None)


class _Item(QTableWidgetItem):
    def __init__(self, texto, chave):
        super().__init__(texto)
        self.chave = chave

    def __lt__(self, other):
        return self.chave < getattr(other, 'chave', self.chave)


class RankingPessoal(QWidget):
    def __init__(self, caminho, parent=None):
        super().__init__(parent)
        self.caminho = caminho
        self.dados = None
        self._consulta = None
        self._observado = False
        self._anterior = None
        self._todos = False
        self._settings = QSettings('VighnaStudy', 'RankingPessoal')
        self.timer = QTimer(self)
        self.timer.setInterval(60000)
        self.timer.timeout.connect(self.atualizar)
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        raiz.addWidget(scroll)
        conteudo = QWidget()
        scroll.setWidget(conteudo)
        l = QVBoxLayout(conteudo)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(8)
        cab = QHBoxLayout()
        t = QVBoxLayout()
        t.setSpacing(3)
        t.addWidget(self._label('VIGHNARANKING  /  SUPERAÇÃO PESSOAL', 'chamada'))
        t.addWidget(self._label('Recordes semanais de estudo', 'titulo'))
        t.addWidget(self._label('Seu histórico global de tempo efetivo • segunda a domingo', 'suave'))
        cab.addLayout(t, 1)
        self.refresh = QPushButton('Atualizar ranking')
        self.refresh.clicked.connect(self.atualizar)
        cab.addWidget(self.refresh)
        l.addLayout(cab)
        cards = QHBoxLayout()
        cards.setSpacing(8)
        self.valores = {}
        for key, title, tone in [('atual','Semana atual','cyan'), ('recorde','Recorde encerrado','ouro'), ('posicao','Posição provisória','verde')]:
            frame, lay = self._painel()
            lay.addWidget(self._label(title, 'suave'))
            val = self._label('—', tone)
            detalhe = self._label('Aguardando consulta', 'suave')
            detalhe.setWordWrap(True)
            lay.addWidget(val)
            lay.addWidget(detalhe)
            self.valores[key] = (val, detalhe)
            cards.addWidget(frame, 1)
        l.addLayout(cards)
        faixa, lf = self._painel()
        self.desafio = self._label('Aguardando histórico', 'chamada')
        self.desafio.setWordWrap(True)
        lf.addWidget(self.desafio)
        self.nota = self._label('O resultado da semana atual é provisório até o domingo.', 'suave')
        self.nota.setWordWrap(True)
        lf.addWidget(self.nota)
        l.addWidget(faixa)
        painel, pl = self._painel()
        linha = QHBoxLayout()
        self.titulo_lista = self._label('Top 5 • melhores semanas', 'secao')
        linha.addWidget(self.titulo_lista, 1)
        self.botao_todos = QPushButton('Ver histórico completo')
        self.botao_todos.clicked.connect(self._alternar)
        linha.addWidget(self.botao_todos)
        pl.addLayout(linha)
        self.tabela = QTableWidget(0, 4)
        self.tabela.setHorizontalHeaderLabels(['Posição', 'Semana', 'Tempo efetivo', 'Situação'])
        self.tabela.verticalHeader().hide()
        self.tabela.verticalHeader().setDefaultSectionSize(34)
        self.tabela.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tabela.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tabela.setAlternatingRowColors(True)
        header = self.tabela.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.tabela.setMinimumHeight(214)
        self.tabela.setSortingEnabled(True)
        self.tabela.sortItems(0, Qt.AscendingOrder)
        pl.addWidget(self.tabela, 1)
        self.estado = self._label('Carregando…', 'suave')
        self.estado.setWordWrap(True)
        pl.addWidget(self.estado)
        l.addWidget(painel, 1)
        rod = QHBoxLayout()
        txt = self._label('Baterias finalizadas + revisões manuais elegíveis. Pausas e Modo Foco separado não entram.', 'suave')
        txt.setWordWrap(True)
        rod.addWidget(txt, 1)
        self.som = QCheckBox('Som ao superar recorde')
        self.som.setChecked(str(self._settings.value('som', 'false')).lower() == 'true')
        self.som.toggled.connect(lambda v: self._settings.setValue('som', v))
        rod.addWidget(self.som)
        l.addLayout(rod)
        self.aplicar_tema('futurista')

    @staticmethod
    def _label(text, nome):
        label = QLabel(text)
        label.setObjectName('ranking_'+nome)
        label.setTextFormat(Qt.PlainText)
        return label

    @staticmethod
    def _painel():
        frame = QFrame()
        frame.setObjectName('ranking_painel')
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(4)
        return frame, layout

    def aplicar_tema(self, tema):
        claro = tema == 'claro'
        bg, borda, texto, suave, cyan, ouro, verde, alt = (
            ('#f5f8fa','#c8d9e1','#152b38','#526b78','#146c83','#89601c','#27766a','#eaf1f4') if claro else
            ('#132530','#29404c','#e8f3f8','#a8bdc9','#78c7d7','#e3c78d','#9bd8ca','#10202c'))
        if tema == 'escuro':
            bg, borda, texto, suave, alt = '#20262e','#3b4651','#edf2f5','#aebbc5','#192028'
        self.tons_tabela = (texto, alt, bg, suave, borda)
        self.cores = (ouro, '#819aaa' if claro else '#c3d3df', '#b27a46' if claro else '#d3a67e', cyan)
        self.setStyleSheet(f'''
        QFrame#ranking_painel {{background:{bg}; border:1px solid {borda}; border-radius:10px;}}
        QLabel {{background:transparent; color:{texto}; font-size:13px;}}
        QLabel#ranking_suave {{color:{suave}; font-size:12px;}}
        QLabel#ranking_chamada {{color:{cyan}; font-weight:600; font-size:13px;}}
        QLabel#ranking_titulo {{font-size:24px; font-weight:700;}}
        QLabel#ranking_secao {{font-size:15px; font-weight:600;}}
        QLabel#ranking_cyan, QLabel#ranking_ouro, QLabel#ranking_verde {{font-size:25px; font-weight:700;}}
        QLabel#ranking_cyan {{color:{cyan};}} QLabel#ranking_ouro {{color:{ouro};}} QLabel#ranking_verde {{color:{verde};}}
        QTableWidget {{background:{alt}; alternate-background-color:{bg}; color:{texto}; border:1px solid {borda}; gridline-color:{borda}; selection-background-color:{borda}; selection-color:{texto};}}
        QHeaderView::section {{background:{bg}; color:{suave}; padding:8px; border:0; border-bottom:1px solid {borda};}}
        QPushButton {{background:{bg}; color:{texto}; border:1px solid {borda}; border-radius:6px; min-height:30px; padding:0 12px;}}
        QPushButton:hover {{border-color:{cyan};}} QPushButton:disabled {{color:{suave};}}
        QCheckBox {{color:{suave}; font-size:12px;}}
        QCheckBox::indicator {{width:15px;height:15px;border:1px solid {suave};border-radius:3px;background:{alt};}}
        QCheckBox::indicator:checked {{background:{cyan};border-color:{cyan};}}
        ''')
        self.tabela.setStyleSheet(f"""
            QTableWidget {{background:{alt}; alternate-background-color:{bg}; color:{texto}; border:1px solid {borda}; gridline-color:{borda}; selection-background-color:{borda}; selection-color:{texto};}}
            QTableWidget::item {{padding:5px;}}
        """)
        self.tabela.horizontalHeader().setStyleSheet(f"""
            QHeaderView::section {{background:{bg}; color:{suave}; padding:8px; border:0; border-bottom:1px solid {borda};}}
        """)
        for j in range(self.tabela.columnCount()):
            hitem = self.tabela.horizontalHeaderItem(j)
            hitem.setForeground(QColor(suave))
            hitem.setBackground(QColor(bg))
        if self.dados is not None:
            self._preencher()

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()
        self.atualizar()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def atualizar(self):
        if self._consulta is not None:
            return
        self.refresh.setEnabled(False)
        self._consulta = _Consulta(self.caminho)
        self._consulta.sinais.pronto.connect(self._receber, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(self._consulta)

    def _receber(self, dados, erro):
        self._consulta = None
        self.refresh.setEnabled(True)
        self.dados = dados
        if erro:
            self._observado = False
            self._anterior = None
            for val, detalhe in self.valores.values():
                val.setText('—')
                detalhe.setText('Consulta indisponível')
            self.tabela.setRowCount(0)
            self.desafio.setText('Não foi possível consultar o histórico.')
            self.estado.setText('Tente atualizar novamente. Nenhum tempo foi estimado.')
            self.estado.setToolTip(str(erro))
            return
        self.estado.setToolTip('')
        semana = dados['atual']['inicio']
        segundos = dados['atual']['segundos']
        limite = dados['recorde']['segundos'] if dados['recorde'] else None
        anterior = self._anterior
        cruzou = (self._observado and anterior is not None and anterior[0] == semana
                   and not anterior[1] and anterior[3] == limite
                   and segundos > anterior[2] and dados['superou'])
        self._anterior = (semana, dados['superou'], segundos, limite)
        self._observado = True
        if cruzou and self.isVisible() and self._settings.value('ultima_celebracao', '') != semana:
            self._settings.setValue('ultima_celebracao', semana)
            if self.som.isChecked():
                QApplication.beep()
        self._preencher()

    def _alternar(self):
        self._todos = not self._todos
        self.tabela.sortItems(0, Qt.AscendingOrder)
        self.botao_todos.setText('Mostrar top 5' if self._todos else 'Ver histórico completo')
        self.titulo_lista.setText('Histórico completo • semanas registradas' if self._todos else 'Top 5 • melhores semanas')
        self._preencher()

    def _preencher(self):
        if self.dados is None:
            return
        dados = self.dados
        atual, recorde = dados['atual'], dados['recorde']
        self.valores['atual'][0].setText(duracao(atual['segundos']) if atual['registrada'] else '—')
        self.valores['atual'][1].setText(periodo(atual) if atual['registrada'] else 'Sem registro nesta semana')
        self.valores['recorde'][0].setText(duracao(recorde['segundos']) if recorde else '—')
        self.valores['recorde'][1].setText(periodo(recorde) if recorde else 'Sem semana encerrada com tempo')
        self.valores['posicao'][0].setText(f"{atual['posicao']}º" if atual['posicao'] else '—')
        self.valores['posicao'][1].setText(f"Entre {len(dados['semanas'])} semanas com tempo positivo")
        if not recorde:
            mensagem = 'Seu primeiro recorde será definido ao encerrar uma semana com tempo registrado.'
        elif dados['superou']:
            mensagem = 'Novo recorde provisório! +' + duracao(atual['segundos']-recorde['segundos']) + ' acima da melhor semana encerrada.'
        elif atual['segundos'] == recorde['segundos']:
            mensagem = 'Recorde igualado! A classificação atual ainda é provisória.'
        else:
            mensagem = 'Faltam ' + duracao(recorde['segundos']-atual['segundos']) + ' para igualar seu recorde.'
        self.desafio.setText(mensagem)
        self.nota.setText('A semana em andamento é provisória. Estude no seu ritmo; qualidade e constância também importam.')
        semanas = dados['semanas'] if self._todos else dados['semanas'][:5]
        ordem_col = self.tabela.horizontalHeader().sortIndicatorSection()
        ordem = self.tabela.horizontalHeader().sortIndicatorOrder()
        self.tabela.setSortingEnabled(False)
        self.tabela.setRowCount(len(semanas))
        for i, s in enumerate(semanas):
            rank = s['posicao']
            itens = [(f'{rank}º', rank), (periodo(s), s['inicio']),
                     (duracao(s['segundos']), s['segundos']),
                     ('Em andamento' if s['provisoria'] else 'Encerrada', int(s['provisoria']))]
            for j, (texto, chave) in enumerate(itens):
                item = _Item(texto, chave)
                cor_texto, alt, bg, suave, borda = self.tons_tabela
                item.setForeground(QColor(cor_texto))
                item.setBackground(QColor(bg if i % 2 else alt))
                if j != 1:
                    item.setTextAlignment(Qt.AlignCenter)
                if j == 0 and rank <= 3:
                    item.setForeground(QColor(self.cores[rank-1]))
                    fonte = item.font()
                    fonte.setBold(True)
                    item.setFont(fonte)
                if s['provisoria'] and j == 3:
                    item.setForeground(QColor(self.cores[3]))
                self.tabela.setItem(i,j,item)
        self.tabela.setSortingEnabled(True)
        self.tabela.sortItems(max(0, ordem_col), ordem)
        self.estado.setText(f"{len(dados['semanas'])} semanas classificadas • semanas sem tempo positivo não entram." if dados['semanas'] else 'Ainda não há semanas com tempo efetivo positivo para classificar.')

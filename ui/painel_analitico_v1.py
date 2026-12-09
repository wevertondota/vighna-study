"""Central de Análises — VighnaAnalytics M3. Apresentação local; consultas originais."""
from __future__ import annotations

from datetime import datetime
from PySide6.QtCore import Qt, QRectF, QPointF, QSize
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QIcon, QFont, QFontMetrics, QPainterPath, QLinearGradient, QBrush
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget, QDialog, QBoxLayout, QAbstractButton,
)
from ui.tempo_baterias_v1 import formatar_duracao, obter_resumo_diario
from ui.tempo_historico_dados_v1 import consultar_resumo, formatar_variacao

_TITULOS = (
    ('tempo', 'Tempo efetivo hoje', '0min', 'clock', '—', 'accent'),
    ('baterias', 'Baterias finalizadas', '0', 'layers', 'Concluídas hoje', 'accent'),
    ('pausas', 'Pausas descontadas', '0min', 'pause', 'Tempo não efetivo', 'muted'),
    ('questoes', 'Questões respondidas', '0', 'list', 'Tentativas do dia', 'accent'),
    ('acertos', 'Acertos no dia', '0', 'check', 'Respostas corretas', 'jade'),
    ('desempenho', 'Desempenho do dia', '—', 'target', 'Sem respostas hoje', 'muted'),
)
_METODO = (
    'Tempo efetivo = tempo líquido das baterias concluídas + revisões manuais incluídas no total. '
    'Baterias são divididas por data quando atravessam a meia-noite; revisões manuais usam a data da revisão.',
    'Não são inventadas durações para registros antigos. Sessões antigas não possuem histórico persistente '
    'de pausas e não são estimadas. Questões/acertos exibem os registros acadêmicos do dia já existentes. '
    'Uma bateria em andamento só entra no saldo ao ser encerrada.',
    'A semana e o mês atuais são comparados ao período anterior completo, e não a intervalos de igual duração. '
    'Os valores do período atual podem crescer até seu encerramento. Os totais abrangem todos os perfis.',
)


def _proporcao(baterias, manual):
    b, m = max(0, int(baterias)), max(0, int(manual))
    return b / (b + m) if b + m else None


def _variacao(atual, anterior):
    texto = formatar_variacao(atual, anterior)
    cor = 'muted' if anterior == 0 or atual == anterior else ('jade' if atual > anterior else 'coral')
    return texto, cor


def _percentuais(baterias, manual):
    fracao = _proporcao(baterias, manual)
    if fracao is None:
        return '—', '—'
    b = round(fracao * 100, 1)
    return (f'{b:.1f}%'.replace('.', ','), f'{100-b:.1f}%'.replace('.', ','))


def _colunas(largura):
    return (3, 6, 2) if largura >= 1120 else ((3, 3, 2) if largura >= 760 else (1, 2, 1))


def _icone(nome, cor, tamanho=22):
    pix = QPixmap(tamanho*2, tamanho*2)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    try:
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(tamanho*2/24, tamanho*2/24)
        pen = QPen(QColor(cor), 1.65)
        pen.setCapStyle(Qt.RoundCap); pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen); p.setBrush(Qt.NoBrush)
        def linha(*pts):
            path = QPainterPath(QPointF(*pts[0]))
            for x,y in pts[1:]: path.lineTo(x,y)
            p.drawPath(path)
        def circ(x,y,r): p.drawEllipse(QPointF(x,y),r,r)
        def rect(x,y,w,h,r=1.5): p.drawRoundedRect(QRectF(x,y,w,h),r,r)
        if nome in ('clock','pause','check','info'):
            circ(12,12,8.5)
            if nome=='clock': linha((12,6),(12,12),(16,14))
            elif nome=='pause': linha((10,8),(10,16)); linha((14,8),(14,16))
            elif nome=='check': linha((7.5,12),(10.5,15),(16.5,9))
            else: linha((12,11),(12,16)); circ(12,7.5,.5)
        elif nome=='target':
            circ(12,12,9); circ(12,12,5); circ(12,12,1)
        elif nome=='layers':
            linha((3,8),(12,3),(21,8),(12,13),(3,8)); linha((3,12),(12,17),(21,12)); linha((3,16),(12,21),(21,16))
        elif nome=='list':
            for y in (6,12,18): linha((4,y),(6,y)); linha((10,y),(20,y))
        elif nome=='file':
            linha((6,3),(14,3),(19,8),(19,21),(5,21),(5,3),(6,3)); linha((14,3),(14,8),(19,8)); linha((8,12),(16,12)); linha((8,16),(16,16))
        elif nome=='chart':
            linha((4,4),(4,20),(21,20)); linha((7,15),(11,10),(15,13),(21,5)); linha((16,5),(21,5),(21,10))
        elif nome=='cap':
            linha((2,9),(12,4),(22,9),(12,14),(2,9)); linha((6,12),(6,17),(12,20),(18,17),(18,12)); linha((22,9),(22,16))
        elif nome in ('calendar','month'):
            rect(4,5,16,15); linha((8,3),(8,7)); linha((16,3),(16,7)); linha((4,10),(20,10));
            if nome=='month':
                for x in (8,12,16): linha((x,13),(x,16))
            else: linha((8,14),(12,14))
        elif nome=='users':
            circ(9,7,3); circ(17,8,2.5); p.drawArc(QRectF(3,12,12,10),0,180*16); p.drawArc(QRectF(14,12,8,9),0,90*16)
        elif nome=='refresh':
            p.drawArc(QRectF(4,4,16,16), 35*16, 290*16); linha((20,4),(20,10),(14,10))
        elif nome=='arrow': linha((5,12),(19,12)); linha((14,7),(19,12),(14,17))
    finally: p.end()
    pix.setDevicePixelRatio(2)
    return pix


# Paletas locais: dois tons de fundo, borda e acento. Sem dependência de assets.
_ACESSO_CORES = {
    'file': (('#102536','#17485b','#34798e','#75d9f1'), ('#e8f4f9','#cce8f2','#82b6c9','#11617b')),
    'chart': (('#142237','#303c5c','#56668e','#b4b9f5'), ('#f0f1fa','#dce0f5','#a3a8ce','#4c508e')),
    'cap': (('#102b2b','#1b5045','#367e70','#9aefd3'), ('#e7f5ef','#cde9df','#82b9a8','#176e58')),
}


_ACESSO_ACOES = {'file':'Abrir relatórios', 'chart':'Abrir estatísticas', 'cap':'Abrir histórico'}
_ACESSO_BOTAO = {
    'file': ('#20576b','#d1eaf4'),
    'chart': ('#3c496d','#dfe3f7'),
    'cap': ('#246151','#cdece0'),
}


class _CartaoAcesso(QAbstractButton):
    """Botão real, sem layout de filhos e sem dimensionamento de QPushButton."""
    ALTURA = 128

    def __init__(self, nome, descricao, icone, parent=None):
        super().__init__(parent)
        self.setObjectName('analiticoAcessoM2')
        self.setText(nome)
        self.setAccessibleName(_ACESSO_ACOES[icone])
        self.setAccessibleDescription(descricao)
        self._descricao, self._icone_nome = descricao, icone
        self._foco_teclado = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(210)
        self.setFixedHeight(self.ALTURA)
        self.aplicar_cores(False)

    def sizeHint(self):
        return QSize(300, self.ALTURA)

    def minimumSizeHint(self):
        return QSize(210, self.ALTURA)

    def aplicar_cores(self, claro):
        self._claro = claro
        self._cores = _ACESSO_CORES[self._icone_nome][int(claro)]
        self._pix = _icone(self._icone_nome, self._cores[3], 30)
        self._seta = _icone('arrow', self._cores[3], 22)
        # Reforça os limites reais após reaplicação de estilos ancestrais.
        self.setFixedHeight(self.ALTURA)
        self.updateGeometry()
        self.update()

    def enterEvent(self, event):
        super().enterEvent(event); self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event); self.update()

    def focusInEvent(self, event):
        self._foco_teclado = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        super().focusInEvent(event); self.update()

    def focusOutEvent(self, event):
        self._foco_teclado = False
        super().focusOutEvent(event); self.update()

    def mousePressEvent(self, event):
        self._foco_teclado = False
        super().mousePressEvent(event); self.update()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not event.isAutoRepeat(): self.setDown(True); self.update()
            event.accept(); return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not event.isAutoRepeat() and self.isDown(): self.click()
            event.accept(); return
        super().keyReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            r = QRectF(self.rect()).adjusted(.7,.7,-.7,-.7)
            a,b,borda,acento = map(QColor,self._cores)
            hover = self.underMouse() and self.isEnabled()
            if self.isDown():
                a,b = a.darker(112),b.darker(112)
            elif hover:
                a,b = a.lighter(110),b.lighter(115)
            grad = QLinearGradient(r.bottomLeft(),r.topRight())
            grad.setColorAt(0,a); grad.setColorAt(1,b)
            p.setPen(QPen(acento if hover or self.isDown() else borda,1.2))
            p.setBrush(QBrush(grad)); p.drawRoundedRect(r,9,9)
            if self.hasFocus() and self._foco_teclado:
                p.setBrush(Qt.NoBrush); p.setPen(QPen(acento,1.2))
                p.drawRoundedRect(r.adjusted(3,3,-3,-3),7,7)
            if not self.isEnabled(): p.setOpacity(.55)
            icon_box=QRectF(13,14,50,50)
            cor=QColor(acento); cor.setAlpha(30)
            p.setBrush(cor); p.setPen(QPen(borda,1)); p.drawRoundedRect(icon_box,7,7)
            p.drawPixmap(QPointF(23,24),self._pix)
            def texto(txt, rect, px, cor, bold=False, wrap=False):
                f=QFont(self.font()); f.setPixelSize(px); f.setBold(bold); p.setFont(f); p.setPen(QColor(cor))
                flags=Qt.AlignmentFlag.AlignLeft.value | Qt.AlignmentFlag.AlignVCenter.value
                if wrap: flags |= Qt.TextFlag.TextWordWrap.value
                else: txt=QFontMetrics(f).elidedText(txt,Qt.ElideRight,max(0,int(rect.width())))
                p.drawText(rect,flags,txt)
            largura=max(1,r.width()-88)
            compacto=r.width()<280
            texto(self.text(),QRectF(74,12,largura,26),15 if compacto else 18,'#12293b' if self._claro else '#eaf5fc',True)
            texto(self._descricao,QRectF(74,38,largura,38),11 if compacto else 13,'#435e73' if self._claro else '#c5d9e4',wrap=True)
            # A faixa é pintada no botão inteiro: nenhum segundo alvo de clique.
            acao=QRectF(13,r.height()-42,r.width()-26,30)
            fundo=QColor(_ACESSO_BOTAO[self._icone_nome][int(self._claro)])
            if self.isDown(): fundo=fundo.darker(115)
            elif hover: fundo=fundo.lighter(110 if self._claro else 125)
            contorno=QColor(acento); contorno.setAlpha(235 if hover or self.isDown() else 130)
            p.setPen(QPen(contorno,1)); p.setBrush(fundo); p.drawRoundedRect(acao,5,5)
            texto(_ACESSO_ACOES[self._icone_nome],acao.adjusted(11,0,-38,0),14,acento,True)
            p.drawPixmap(QPointF(acao.right()-31,acao.center().y()-11),self._seta)
        finally:
            p.end()


class _Composicao(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._fracao = None
        self._cores = ('#29495a','#63cce4','#e4bb70')
        self.setFixedHeight(10)
        self.setAccessibleName('Composição do tempo efetivo')
    def atualizar(self,b,m):
        self._fracao = _proporcao(b,m)
        self.setAccessibleDescription('Sem tempo efetivo registrado' if self._fracao is None else
            f'Baterias: {self._fracao*100:.1f}%; revisões manuais: {(1-self._fracao)*100:.1f}%')
        self.update()
    def cores(self,track,cyan,gold):
        self._cores=(track,cyan,gold); self.update()
    def paintEvent(self,event):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            r=QRectF(self.rect()); path=QPainterPath(); path.addRoundedRect(r,5,5)
            p.fillPath(path,QColor(self._cores[0]))
            if self._fracao is not None:
                p.setClipPath(path)
                w=r.width()*self._fracao
                for x,larg,cor in ((0,w,self._cores[1]),(w,r.width()-w,self._cores[2])):
                    if larg>0:
                        gr=QLinearGradient(0,0,0,r.height()); c=QColor(cor)
                        gr.setColorAt(0,c.lighter(112)); gr.setColorAt(1,c.darker(113))
                        p.fillRect(QRectF(x,0,larg,r.height()),QBrush(gr))
        finally: p.end()


class _BarraOrigem(QWidget):
    """Indicador individual, derivado da mesma fração bruta da composição."""
    def __init__(self, nome, parent=None):
        super().__init__(parent)
        self.setFixedHeight(5)
        self.setAccessibleName(nome)
        self._fracao=None
        self._cores=('#29495a','#63cce4')
    def atualizar(self, fracao):
        self._fracao=fracao
        self.setAccessibleDescription('Sem tempo efetivo registrado' if fracao is None else f'{fracao*100:.1f}%')
        self.update()
    def cores(self, track, cor):
        self._cores=(track,cor); self.update()
    def paintEvent(self,event):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            r=QRectF(self.rect()); path=QPainterPath(); path.addRoundedRect(r,2.5,2.5)
            p.fillPath(path,QColor(self._cores[0]))
            if self._fracao is not None and self._fracao>0:
                p.setClipPath(path)
                p.fillRect(QRectF(0,0,r.width()*self._fracao,r.height()),QColor(self._cores[1]))
        finally: p.end()


class PainelAnaliticoV1(QWidget):
    """Mantém a API usada pelo main.py e os três destinos originais."""
    def __init__(self, *, abrir_relatorios, abrir_estatisticas, abrir_historico,
                 caminho_banco, tema='futurista', parent=None):
        super().__init__(parent)
        self.setObjectName('analiticoRaiz')
        self._caminho_banco=caminho_banco
        self._icones=[]; self._cores_rotulos=[]; self._distribuicao=None
        raiz=QVBoxLayout(self); raiz.setContentsMargins(0,0,0,0); raiz.setSpacing(0)
        self._scroll=QScrollArea(self); self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setObjectName('analiticoScroll'); self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        raiz.addWidget(self._scroll)
        conteudo=QWidget(); conteudo.setObjectName('analiticoConteudo')
        corpo=QVBoxLayout(conteudo); corpo.setContentsMargins(16,10,16,10); corpo.setSpacing(7)
        header=self._card(); hl=QHBoxLayout(header); self._header_layout=hl; hl.setContentsMargins(12,6,12,6); hl.setSpacing(10)
        hl.addWidget(self._simbolo('chart','accent',30,True))
        tit=QVBoxLayout(); tit.setSpacing(1)
        tit.addWidget(self._label('ARQUIVO NEURAL','analiticoTag'))
        tit.addWidget(self._label('Central de Análises','analiticoTitulo'))
        tit.addWidget(self._label('Desempenho, atividade e evolução acadêmica','analiticoDescricao',wrap=True))
        hl.addLayout(tit,1)
        escopo=QFrame(); escopo.setObjectName('analiticoEscopoM2'); escopo.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed)
        es=QHBoxLayout(escopo); es.setContentsMargins(9,4,9,4); es.setSpacing(5)
        es.addWidget(self._simbolo('users','icon',18)); es.addWidget(self._label('Todos os perfis','analiticoObservacao'))
        hl.addWidget(escopo,0,Qt.AlignVCenter)
        recarregar=self._botao('Atualizar','refresh',principal=True)
        recarregar.setAccessibleName('Atualizar indicadores'); recarregar.clicked.connect(self.atualizar_dados)
        hl.addWidget(recarregar); corpo.addWidget(header)

        self._acessos=QGridLayout(); self._acessos.setSpacing(8); self._cards_acesso=[]
        for nome,desc,acao,ic in (
            ('Relatórios','Resultados e relatórios de estudo',abrir_relatorios,'file'),
            ('Estatísticas','Indicadores de desempenho',abrir_estatisticas,'chart'),
            ('Histórico acadêmico','Evolução acadêmica e tempo efetivo',abrir_historico,'cap')):
            bt=_CartaoAcesso(nome,desc,ic)
            bt.clicked.connect(lambda _checked=False,fn=acao: fn()); self._cards_acesso.append(bt)
        corpo.addLayout(self._acessos)
        corpo.addLayout(self._secao('Panorama do dia',''))
        self._indicadores=QGridLayout(); self._indicadores.setSpacing(7); self._cards_kpi=[]; self._valores={}
        for chave,rotulo,inicial,ic,nota,tom in _TITULOS:
            card=self._card(); card.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
            col=QVBoxLayout(card); col.setContentsMargins(10,8,10,8); col.setSpacing(3)
            linha=QHBoxLayout(); linha.setSpacing(3); linha.addWidget(self._label(rotulo,'analiticoCardRotulo',wrap=True),1)
            linha.addWidget(self._simbolo(ic,tom,21)); col.addLayout(linha)
            valor=self._label(inicial,'analiticoCardValor',tom); col.addWidget(valor)
            auxiliar=self._label(nota,'analiticoObservacao',wrap=True); col.addWidget(auxiliar)
            card.setMinimumHeight(92); self._valores[chave]=valor; self._cards_kpi.append(card)
            if chave=='tempo': self._origens_hoje=auxiliar
            if chave=='desempenho': self._nota_desempenho=auxiliar
        corpo.addLayout(self._indicadores)
        corpo.addLayout(self._secao('Evolução do tempo efetivo',''))
        self._quadro_tempo=QGridLayout(); self._quadro_tempo.setSpacing(8); self._cards_tempo=[]; self._resumos_tempo={}; self._percentuais_tempo={}; self._notas_comparacao={}; self._barras_origem={}
        for chave,rotulo,ic in (('semana','Esta semana','calendar'),('mes','Este mês','month')):
            card=self._card('analiticoMes' if chave=='mes' else 'analiticoCard')
            card.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
            card.setMinimumHeight(200); card.setMaximumHeight(224)
            col=QVBoxLayout(card); col.setContentsMargins(13,9,13,9); col.setSpacing(5)
            linha=QHBoxLayout(); linha.addWidget(self._simbolo(ic,'jade' if chave=='mes' else 'accent',20)); linha.addWidget(self._label(rotulo,'analiticoModuloTitulo'),1); linha.addWidget(self._label('Em andamento','analiticoObservacao')); col.addLayout(linha)
            valor=self._label('—','analiticoTempoValor','jade' if chave=='mes' else 'accent'); col.addWidget(valor)
            barra=_Composicao(); col.addWidget(barra)
            origens=QHBoxLayout(); origens.setSpacing(12)
            b,bpct,bbarra=self._bloco_origem(origens,'Baterias de questões','accent','layers')
            sep=QFrame(); sep.setObjectName('analiticoDivisor'); sep.setFixedWidth(1); origens.addWidget(sep)
            m,mpct,mbarra=self._bloco_origem(origens,'Revisões manuais','gold','file')
            col.addLayout(origens)
            col.addStretch(1); col.addWidget(self._divisor())
            comparacao=QHBoxLayout(); comparacao.setSpacing(8)
            variacao=self._label('—','analiticoComparacao','muted',wrap=True); comparacao.addWidget(variacao)
            nota=self._label('Em relação ao período anterior completo','analiticoObservacao',wrap=True); comparacao.addWidget(nota,1)
            col.addLayout(comparacao)
            self._percentuais_tempo[chave]=(bpct,mpct); self._notas_comparacao[chave]=nota
            self._barras_origem[chave]=(bbarra,mbarra)
            self._resumos_tempo[chave]=(valor,b,m,barra,variacao); self._cards_tempo.append(card)
        corpo.addLayout(self._quadro_tempo,1)
        formula=self._card(); ml=QHBoxLayout(formula); self._metodo_layout=ml; ml.setContentsMargins(11,4,11,4); ml.setSpacing(9)
        ml.addWidget(self._simbolo('info','icon',22))
        textos=QVBoxLayout(); textos.setSpacing(1); textos.addWidget(self._label('Metodologia de contabilização','analiticoModuloTitulo')); textos.addWidget(self._label('Critérios de cálculo dos registros acadêmicos e do tempo efetivo.','analiticoDescricao',wrap=True)); ml.addLayout(textos,1)
        detalhes=self._botao('Consultar detalhes','arrow'); detalhes.clicked.connect(self._mostrar_metodo); ml.addWidget(detalhes); corpo.addWidget(formula)
        self._atualizado=self._label('—','analiticoAtualizado',wrap=True)
        corpo.addWidget(self._atualizado)
        self._scroll.setWidget(conteudo)
        self._reorganizar(1200)
        self.aplicar_tema(tema)

    def _card(self,nome='analiticoCard'):
        c=QFrame(); c.setObjectName(nome); return c
    def _label(self,texto,nome,tom=None,wrap=False):
        lab=QLabel(texto); lab.setObjectName(nome); lab.setWordWrap(wrap)
        lab.setTextFormat(Qt.PlainText)
        if tom: self._cores_rotulos.append((lab,tom)); lab.setProperty('tomAnalytics',tom)
        return lab
    def _simbolo(self,nome,tom,tam,base=False):
        lab=QLabel(); lab.setObjectName('analiticoIconeBase' if base else 'analiticoIcone'); lab.setAlignment(Qt.AlignCenter)
        lab.setFixedSize(tam+12 if base else tam,tam+12 if base else tam)
        self._icones.append((lab,nome,tom,tam)); return lab
    def _botao(self,texto,icone,principal=False):
        bt=QPushButton(texto); bt.setObjectName('analiticoAtualizar' if principal else 'analiticoSecundario')
        bt.setCursor(Qt.PointingHandCursor); bt.setMinimumHeight(32)
        self._icones.append((bt,icone,'button' if principal else 'icon',16)); return bt
    def _divisor(self):
        linha=QFrame(); linha.setObjectName('analiticoDivisor'); linha.setFixedHeight(1); return linha
    def _secao(self,titulo,escopo):
        linha=QHBoxLayout(); linha.setContentsMargins(1,2,1,0); linha.addWidget(self._label(titulo,'analiticoSecao'),1)
        if escopo: linha.addWidget(self._label(escopo,'analiticoObservacao'))
        return linha
    def _bloco_origem(self,layout,rotulo,tom,icone):
        bloco=QVBoxLayout(); bloco.setSpacing(3)
        linha=QHBoxLayout(); linha.setSpacing(5); linha.addWidget(self._simbolo(icone,tom,16)); linha.addWidget(self._label(rotulo,'analiticoObservacao',wrap=True),1)
        bloco.addLayout(linha)
        valor=self._label('—','analiticoOrigemValor',tom); bloco.addWidget(valor)
        barra=_BarraOrigem(rotulo+' — participação no tempo efetivo'); bloco.addWidget(barra)
        pct=self._label('—','analiticoObservacao'); bloco.addWidget(pct)
        layout.addLayout(bloco,1); return valor,pct,barra
    def _reorganizar(self,largura):
        cols=_colunas(largura)
        if cols==self._distribuicao: return
        self._distribuicao=cols
        direcao=QBoxLayout.TopToBottom if cols[0]==1 else QBoxLayout.LeftToRight
        self._header_layout.setDirection(direcao); self._metodo_layout.setDirection(direcao)
        for grid,widgets,n in ((self._acessos,self._cards_acesso,cols[0]),(self._indicadores,self._cards_kpi,cols[1]),(self._quadro_tempo,self._cards_tempo,cols[2])):
            for w in widgets: grid.removeWidget(w)
            for i in range(6):
                grid.setColumnStretch(i,1 if i<n else 0); grid.setRowStretch(i,0)
            for i,w in enumerate(widgets): grid.addWidget(w,i//n,i%n)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'_cards_tempo'): self._reorganizar(max(0,event.size().width()-32))
    def _mostrar_metodo(self):
        dlg=QDialog(self); dlg.setObjectName('analiticoMetodoDialog'); dlg.setWindowTitle('Metodologia de contabilização')
        dlg.resize(640,330); lay=QVBoxLayout(dlg); lay.setContentsMargins(18,16,18,16); lay.setSpacing(10)
        titulo=self._label('Como o tempo é calculado','analiticoTitulo'); lay.addWidget(titulo)
        for texto in _METODO: lay.addWidget(self._label(texto,'analiticoDescricao',wrap=True))
        lay.addStretch(1); bt=QPushButton('Fechar'); bt.setObjectName('analiticoSecundario'); bt.clicked.connect(dlg.accept); lay.addWidget(bt,0,Qt.AlignRight)
        dlg.exec()

    def aplicar_tema(self,tema):
        modo=str(tema or 'futurista').lower(); claro='claro' in modo and 'escuro' not in modo
        fundo,painel,painel2,texto,sec,borda,track,mes=(('#f5f8fb','#ffffff','#edf5fb','#12293b','#435e73','#b5cedd','#d9e8ef','#e2f3ed') if claro else ('#091421','#102536','#18394b','#eaf5fc','#a3bfce','#304f62','#29495a','#123b35'))
        self._paleta={'accent':'#007b9b' if claro else '#63cce4','jade':'#17745c' if claro else '#adf9dd','gold':'#94651a' if claro else '#f1d69b','coral':'#a64236' if claro else '#e6a197','muted':sec,'icon':'#527e94' if claro else '#8bb8cc','button':'#ffffff'}
        a=self._paleta['accent']; j=self._paleta['jade']
        self.setStyleSheet(f'''
            QWidget#analiticoRaiz, QWidget#analiticoConteudo, QScrollArea#analiticoScroll, QDialog#analiticoMetodoDialog {{ background:{fundo}; border:none; }}
            QFrame#analiticoCard, QFrame#analiticoMes {{ background:{painel}; border:1px solid {borda}; border-radius:9px; }}
            QFrame#analiticoMes {{ background:{mes}; border-color:{'#91c5b3' if claro else '#348c76'}; }}
            QLabel#analiticoTag {{color:{a}; font-size:10px; font-weight:700; letter-spacing:1px;}}
            QLabel#analiticoTitulo {{color:{texto}; font-size:23px; font-weight:700;}}
            QLabel#analiticoSecao, QLabel#analiticoModuloTitulo {{color:{texto}; font-size:14px; font-weight:700;}}
            QLabel#analiticoDescricao, QLabel#analiticoAtualizado, QLabel#analiticoObservacao, QLabel#analiticoCardRotulo {{color:{sec}; font-size:12px;}}
            QLabel#analiticoCardRotulo {{font-weight:500;}}
            QLabel#analiticoCardValor {{font-size:26px; font-weight:700; color:{a};}}
            QLabel#analiticoTempoValor {{font-size:28px; font-weight:700; color:{a};}}
            QLabel#analiticoOrigemValor {{font-size:22px; font-weight:700; color:{texto};}}
            QLabel#analiticoComparacao {{font-size:17px; font-weight:700; color:{texto};}}
            QLabel#analiticoLink {{color:{a}; font-size:12px; font-weight:600;}}
            QLabel#analiticoEscopo {{color:{sec}; background:{painel2}; padding:7px 10px; border:1px solid {borda}; border-radius:6px;}}
            QLabel#analiticoIconeBase {{background:{painel2}; border:1px solid {borda}; border-radius:7px;}}
            QFrame#analiticoDivisor {{background:{borda}; border:none;}}
            QAbstractButton#analiticoAcessoM2 {{ background:transparent; border:none; padding:0; min-height:128px; max-height:128px; }}
            QFrame#analiticoEscopoM2 {{background:{painel2}; border:1px solid {borda}; border-radius:6px;}}
            QPushButton#analiticoAtualizar, QPushButton#analiticoSecundario {{background:{painel2}; color:{texto}; border:1px solid {borda}; border-radius:6px; padding:6px 12px; font-size:12px;}}
            QPushButton#analiticoAtualizar {{background:#176780; color:#ffffff; border-color:#63cce4; font-weight:700;}}
            QPushButton#analiticoAtualizar:hover, QPushButton#analiticoSecundario:hover, QPushButton#analiticoAtualizar:focus, QPushButton#analiticoSecundario:focus {{border-color:{a};}}
            QLabel {{background:transparent; border:none;}}
        ''')
        for card in self._cards_acesso: card.aplicar_cores(claro)
        for lab,ic,tom,tam in self._icones:
            pix=_icone(ic,self._paleta[tom],tam)
            if isinstance(lab,QPushButton):
                lab.setIcon(QIcon(pix)); lab.setIconSize(QSize(tam,tam))
            else: lab.setPixmap(pix)
        for lab,tom in self._cores_rotulos: self._tom(lab,lab.property('tomAnalytics') or tom)
        for _,_,_,barra,_ in self._resumos_tempo.values(): barra.cores(track,a,'#b2863a' if claro else '#e4bb70')
        for b,m in self._barras_origem.values():
            b.cores(track,a); m.cores(track,'#b2863a' if claro else '#e4bb70')
    def _tom(self,lab,tom):
        lab.setProperty('tomAnalytics',tom); lab.setStyleSheet('color:'+self._paleta[tom]+';')

    def atualizar_dados(self):
        # As duas consultas e a aritmética de negócio são as da implementação TEMPO M2.
        try:
            dados=obter_resumo_diario(self._caminho_banco)
            historico=consultar_resumo(self._caminho_banco)
            fontes=historico['origens_hoje']
        except Exception as exc:
            self._atualizado.setText(f'Indicadores indisponíveis; valores exibidos podem estar desatualizados: {str(exc)[:150]}'); return
        respondidas=dados['acertos']+dados['erros']
        atualizacoes={
            'tempo':formatar_duracao(fontes['baterias']+fontes['manual']),
            'baterias':str(dados['baterias']), 'pausas':formatar_duracao(dados['pausa_segundos']),
            'questoes':str(respondidas), 'acertos':str(dados['acertos']),
            'desempenho':f"{100*dados['acertos']/respondidas:.1f}%" if respondidas else '—',
        }
        for chave,valor in atualizacoes.items(): self._valores[chave].setText(valor)
        self._origens_hoje.setText(f"Baterias: {formatar_duracao(fontes['baterias'])} · Manual: {formatar_duracao(fontes['manual'])}")
        self._tom(self._valores['desempenho'],'accent' if respondidas else 'muted')
        self._nota_desempenho.setText('Acertos / respondidas' if respondidas else 'Sem respostas hoje')
        try:
            for chave,anterior in (('semana','semana_anterior'),('mes','mes_anterior')):
                valor,b,m,barra,variacao=self._resumos_tempo[chave]
                valor.setText(formatar_duracao(historico[chave])); f=historico['origens_'+chave]
                b.setText(formatar_duracao(f['baterias'])); m.setText(formatar_duracao(f['manual'])); barra.atualizar(f['baterias'],f['manual'])
                for lab,txt in zip(self._percentuais_tempo[chave],_percentuais(f['baterias'],f['manual'])): lab.setText(txt if txt=='—' else txt+' do total')
                fracao=_proporcao(f['baterias'],f['manual'])
                bb,mb=self._barras_origem[chave]
                bb.atualizar(fracao); mb.atualizar(None if fracao is None else 1-fracao)
                msg,tom=_variacao(historico[chave],historico[anterior]); variacao.setText(msg); self._tom(variacao,tom)
                self._notas_comparacao[chave].setText('Em relação ao período anterior completo' if historico[anterior] else 'Sem comparação disponível com o período anterior')
        except Exception:
            for chave,(valor,b,m,barra,variacao) in self._resumos_tempo.items():
                for lab in (valor,b,m,*self._percentuais_tempo[chave]): lab.setText('—')
                self._notas_comparacao[chave].setText('Não foi possível consultar a evolução')
                barra.atualizar(0,0); variacao.setText('Histórico de tempo indisponível'); self._tom(variacao,'muted')
                for barra_origem in self._barras_origem[chave]: barra_origem.atualizar(None)
        self._atualizado.setText('Atualizado em '+datetime.now().strftime('%d/%m/%Y às %H:%M')+'  ·  Tempo consolidado: baterias e revisões manuais')

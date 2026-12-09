"""Painel visual das Estatísticas, sem SQL e sem estado acadêmico paralelo.

Os dados são recebidos exclusivamente do motor de histórico existente. O
fundo utiliza a mesma imagem local e o mesmo princípio de overlay da tela
Início. O painel não altera resultados, configurações ou esquema do banco.
"""

from __future__ import annotations

import math
from datetime import datetime

from PySide6.QtCore import Qt, QPointF, QRectF, QTimer, QObject, QEvent
from PySide6.QtGui import QColor, QPainter, QPen, QBrush, QFont, QPainterPath, QPolygonF, QPixmap, QLinearGradient, QRadialGradient
from PySide6.QtWidgets import (
    QWidget, QFrame, QVBoxLayout, QHBoxLayout, QBoxLayout, QGridLayout,
    QLabel, QPushButton, QComboBox, QScrollArea, QSizePolicy, QProgressBar, QTabWidget, QTabBar,
)

from tema import normalizar_tema


def _tema_visual_estatisticas(tema):
    """Prefer the native Futurista identity; retain old theme contracts only for rollback.

    In the official visual mode, the runtime does not consult the three-theme
    normalizer. Other values continue through the legacy path until U3-U5.
    """
    if isinstance(tema, str) and tema.strip().lower() == 'futurista':
        return 'futurista'
    return normalizar_tema(tema)
from ui.portal_background_image import imagem_fundo_inicio_bytes

CYAN = '#00c9f2'
TEXT = '#e7f1ff'
MUTED = '#a1b6ca'


def _label(text, cls='statLabel', *, wrap=False):
    lab = QLabel(str(text))
    lab.setObjectName(cls)
    lab.setWordWrap(wrap)
    return lab


def _card(title=None, subtitle=None, *, min_height=0):
    frame = QFrame()
    frame.setObjectName('statGlassCard')
    col = QVBoxLayout(frame)
    col.setContentsMargins(9, 5, 9, 5)
    col.setSpacing(3)
    if title:
        head = QHBoxLayout()
        head.setSpacing(7)
        head.addWidget(_label(title, 'statSectionTitle'))
        if subtitle:
            head.addWidget(_label(subtitle, 'statSecondaryCaption'), 1)
        else:
            head.addStretch(1)
        col.addLayout(head)
    if min_height:
        frame.setMinimumHeight(min_height)
    return frame, col


def _metric(parent_layout, title, *, value='—', detail=''):
    frame = QFrame()
    frame.setObjectName('statFlatMetric')
    box = QVBoxLayout(frame)
    box.setContentsMargins(5, 1, 5, 1)
    box.setSpacing(2)
    box.addWidget(_label(title, 'statMetricLabel'))
    val = _label(value, 'statMetricValue')
    box.addWidget(val)
    sub = _label(detail, 'statSecondaryCaption', wrap=True)
    box.addWidget(sub)
    frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    parent_layout.addWidget(frame, 1)
    return val, sub


def _vertical_divider():
    line = QFrame()
    line.setObjectName('statM2R1Divider')
    line.setFixedWidth(1)
    line.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
    return line


def _heading_icon(kind, color='#63cce4', size=16):
    icon = QLabel()
    icon.setObjectName('statM2R1HeadingIcon')
    icon.setPixmap(_icone(kind, color, size))
    icon.setFixedSize(size+2, size+2)
    icon.setAlignment(Qt.AlignCenter)
    return icon


class FundoEstatisticasPremium(QWidget):
    """Plano de fundo fotográfico com overlay forte, usando a imagem do Início."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('statisticsModernPage')
        self._origem = None
        self._cache = None
        self._tamanho = None

    def paintEvent(self, event):
        super().paintEvent(event)
        tema = _tema_visual_estatisticas(getattr(self.window(), 'tema_atual', 'claro'))
        if tema not in ('escuro', 'futurista'):
            return
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#091421'))
        painter.end()


def _taxa(valor):
    try:
        v = float(valor)
        return v if math.isfinite(v) and 0 <= v <= 100 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _pct(valor):
    v = _taxa(valor)
    return '—' if v is None else f'{v:.1f}%'.replace('.', ',')


def _delta(periodo, acumulado):
    p, a = _taxa(periodo), _taxa(acumulado)
    if p is None or a is None:
        return None
    # Compare the displayed precisions, avoiding a contradictory signed zero.
    return round(round(p, 1) - round(a, 1), 1)


def _escala_volume(maximo):
    alvo = max(1, int(maximo)) / 2
    potencia = 10 ** math.floor(math.log10(alvo))
    passo = next((v * potencia for v in (1, 2, 5, 10) if v * potencia >= alvo), 10 * potencia)
    return max(1, int(math.ceil(passo))) * 2


class GraficoHistoricoPremium(QWidget):
    """Duas escalas explícitas, mesmo eixo temporal; lacunas não são acertos zero."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.serie = []
        self.setMinimumHeight(154)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def definir_serie(self, serie):
        self.serie = list(serie or [])
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            light = _tema_visual_estatisticas(getattr(self.window(), 'tema_atual', 'claro')) == 'claro'
            fg = QColor('#41576e' if light else '#a7c2db')
            grid = QColor('#c7d8e1' if light else '#304b60')
            cyan = QColor('#147e98' if light else '#63cce4')
            p.setFont(QFont('Segoe UI', 8))
            p.setPen(fg)
            data = self.serie
            if not data:
                p.drawText(self.rect(), Qt.AlignCenter, 'Sem dados de evolução no período')
                return
            left, right = 46, max(47, self.width()-20)
            top, low = 23, max(100, self.height()-21)
            middle = top + (low-top)*.45
            vol_top = middle + 22
            span = max(1, right-left)
            n = len(data)
            gap = span/max(1,n)
            def x(i): return left+gap*(i+.5)
            vmax = _escala_volume(max([int(s.get('questoes') or 0) for s in data]+[0]))
            for v in (0,50,100):
                y = middle-(middle-top)*v/100
                p.setPen(QPen(grid, .8, Qt.DashLine)); p.drawLine(QPointF(left,y), QPointF(right,y))
                p.setPen(fg); p.drawText(QRectF(0,y-7,left-5,14),Qt.AlignRight|Qt.AlignVCenter,f'{v}%')
            for v in (0,vmax//2,vmax):
                y = low-(low-vol_top)*v/vmax
                p.setPen(QPen(grid,.8,Qt.DashLine)); p.drawLine(QPointF(left,y),QPointF(right,y))
                p.setPen(fg); p.drawText(QRectF(0,y-7,left-5,14),Qt.AlignRight|Qt.AlignVCenter,str(v))
            p.setPen(fg); p.drawText(QRectF(left,0,span,14),Qt.AlignLeft,'Taxa de acerto (%)')
            p.drawText(QRectF(left,middle+4,span,14),Qt.AlignLeft,'Questões por dia (quantidade)')
            path = QPainterPath(); aberto=False
            segmentos = []; atual = []
            for i,item in enumerate(data):
                v=_taxa(item.get('desempenho'))
                if v is None:
                    aberto=False
                    if atual: segmentos.append(atual); atual=[]
                else:
                    y=middle-(middle-top)*v/100
                    if aberto: path.lineTo(x(i),y)
                    else: path.moveTo(x(i),y)
                    aberto=True
                    atual.append(QPointF(x(i),y))
                vol=max(0,int(item.get('questoes') or 0))
                if vol:
                    bw=max(1,min(16,gap*.68)); bh=(low-vol_top)*vol/vmax
                    bar=QRectF(x(i)-bw/2,low-bh,bw,bh)
                    g=QLinearGradient(bar.topLeft(),bar.bottomLeft())
                    g.setColorAt(0,QColor('#46aabb' if light else '#63cce4')); g.setColorAt(1,QColor('#286d85' if light else '#21536a'))
                    p.setPen(Qt.NoPen); p.setBrush(QBrush(g)); p.drawRoundedRect(bar,min(3,bw/3,bh/2),min(3,bw/3,bh/2))
            if atual: segmentos.append(atual)
            # Fill each contiguous run independently, never bridge missing days.
            fill=QLinearGradient(0,top,0,middle)
            a=QColor(cyan); a.setAlpha(48); b=QColor(cyan); b.setAlpha(0)
            fill.setColorAt(0,a); fill.setColorAt(1,b)
            p.setPen(Qt.NoPen); p.setBrush(QBrush(fill))
            for seg in segmentos:
                if len(seg)<2: continue
                area=QPainterPath(QPointF(seg[0].x(),middle)); area.lineTo(seg[0])
                for pt in seg[1:]: area.lineTo(pt)
                area.lineTo(QPointF(seg[-1].x(),middle)); area.closeSubpath(); p.drawPath(area)
            line=QLinearGradient(left,0,right,0); line.setColorAt(0,cyan); line.setColorAt(1,QColor('#267e68' if light else '#9aefd3'))
            p.setPen(QPen(QBrush(line),1.8,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin)); p.setBrush(Qt.NoBrush); p.drawPath(path)
            p.setBrush(cyan); p.setPen(Qt.NoPen)
            for i,item in enumerate(data):
                v=_taxa(item.get('desempenho'))
                if v is not None: p.drawEllipse(QPointF(x(i),middle-(middle-top)*v/100),2,2)
            p.setPen(QColor('#41576e' if light else '#c1d5e5'))
            max_labels=max(1,int(span//56)); passo=max(1,math.ceil(n/max_labels))
            for i in range(0,n,passo):
                try: label=datetime.strptime(str(data[i].get('data')),'%Y-%m-%d').strftime('%d/%m')
                except (ValueError,TypeError): continue
                cx=max(23,min(self.width()-23,x(i)))
                p.drawText(QRectF(cx-23,low+4,46,15),Qt.AlignCenter,label)
        finally:
            p.end()


class CircularIndicadorPremium(QWidget):
    """Esfera analítica (modelo D): um anel de progresso e meridianos decorativos."""
    def __init__(self):
        super().__init__()
        self.valor = None
        self.acumulado = None
        self.setMinimumSize(196, 154)
        self.setMaximumHeight(190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def definir_valor(self, valor, acumulado=None):
        self.valor, self.acumulado = _taxa(valor), _taxa(acumulado)
        self.setAccessibleName(f'Taxa no período {_pct(self.valor)}; acumulado {_pct(self.acumulado)}')
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            light = _tema_visual_estatisticas(getattr(self.window(), 'tema_atual', 'claro')) == 'claro'
            # Coordinate system matches the approved 220 x 190 SVG. Uniform scaling
            # protects the sphere and its typography at narrow widths / high DPI.
            scale = min(self.width()/220.0, self.height()/190.0)
            if scale <= 0:
                return
            p.translate((self.width()-220*scale)/2, (self.height()-190*scale)/2)
            p.scale(scale, scale)
            center = QPointF(110, 96)
            def circle(r):
                return QRectF(110-r, 96-r, 2*r, 2*r)
            # Discrete orbital outline (not a second data ring).
            orbit = QPen(QColor('#8aa9b7' if light else '#345064'), 1)
            orbit.setDashPattern([2, 5])
            p.setPen(orbit); p.setBrush(Qt.NoBrush); p.drawEllipse(circle(82))
            # The radial gradient, inner meridians and crosshair are decorative.
            sphere = QRadialGradient(center, 70)
            sphere.setColorAt(0, QColor('#e0f3eb' if light else '#285b53'))
            sphere.setColorAt(1, QColor('#c5dbe2' if light else '#0c202c'))
            p.setBrush(QBrush(sphere))
            p.setPen(QPen(QColor('#9ab8c5' if light else '#294555'), 2))
            p.drawEllipse(circle(70))
            grid = QColor('#427a80' if light else '#477a80'); grid.setAlphaF(.40)
            p.setBrush(Qt.NoBrush); p.setPen(QPen(grid, 1))
            p.drawEllipse(QRectF(67, 26, 86, 140))
            p.drawEllipse(QRectF(40, 53, 140, 86))
            grid.setAlphaF(.27); p.setPen(QPen(grid, 1))
            p.drawLine(QPointF(40, 96), QPointF(180, 96))
            p.drawLine(QPointF(110, 26), QPointF(110, 166))
            # Only this ring encodes the selected period's actual accuracy.
            box = circle(74)
            p.setPen(QPen(QColor('#9ab8c5' if light else '#294555'), 5))
            p.drawEllipse(box)
            if self.valor is not None and self.valor > 0:
                gradient = QLinearGradient(box.topLeft(), box.topRight())
                gradient.setColorAt(0, QColor('#2386a0' if light else '#32a4bc'))
                gradient.setColorAt(1, QColor('#147864' if light else '#adf9dd'))
                p.setPen(QPen(QBrush(gradient), 5, Qt.SolidLine, Qt.RoundCap))
                p.drawArc(box, 90*16, -round(360*16*self.valor/100))
            # Translucent central plate preserves contrast over the meridians.
            plate = QColor('#f1faf7' if light else '#102b33'); plate.setAlphaF(.75)
            p.setPen(Qt.NoPen); p.setBrush(plate)
            p.drawRoundedRect(QRectF(47, 66, 126, 64), 16, 16)
            def text(rect, value, size, color, bold=False, spacing=None):
                font = QFont('Segoe UI'); font.setPixelSize(size); font.setBold(bold)
                if spacing is not None:
                    font.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
                p.setFont(font); p.setPen(QColor(color)); p.drawText(rect, Qt.AlignCenter, value)
            text(QRectF(47, 69, 126, 15), 'NO PERÍODO', 10, '#416477' if light else '#a3bfce', spacing=1)
            text(QRectF(47, 81, 126, 36), _pct(self.valor), 34, '#176e60' if light else '#adf9dd', True)
            text(QRectF(47, 113, 126, 14), 'Taxa de acertos', 10, '#416477' if light else '#9db9cd')
            # Static glow follows the real arc endpoint, never a hard-coded 94.4%.
            if self.valor is not None and self.valor > 0:
                ang = math.tau*self.valor/100
                endpoint = QPointF(110+74*math.sin(ang), 96-74*math.cos(ang))
                color = QColor('#147864' if light else '#adf9dd')
                halo = QColor(color); halo.setAlphaF(.12)
                p.setPen(Qt.NoPen); p.setBrush(halo); p.drawEllipse(endpoint, 8, 8)
                p.setBrush(color); p.drawEllipse(endpoint, 4, 4)
        finally:
            p.end()


class _ArcoPontualidade(QWidget):
    def __init__(self):
        super().__init__(); self.valor=None; self.setFixedSize(118,70)
    def definir(self,v):
        self.valor=_taxa(v); self.setAccessibleName('Revisões no prazo '+_pct(self.valor)); self.update()
    def paintEvent(self,event):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            box=QRectF(13,6,92,92)
            p.setPen(QPen(QColor('#294555'),7,Qt.SolidLine,Qt.RoundCap)); p.drawArc(box,180*16,-180*16)
            if self.valor is not None and self.valor>0:
                color = '#f1d69b' if self.valor<50 else '#9aefd3'
                p.setPen(QPen(QColor(color),7,Qt.SolidLine,Qt.RoundCap)); p.drawArc(box,180*16,-round(180*16*self.valor/100))
            p.setPen(QColor('#f1d69b' if self.valor is not None and self.valor<50 else '#9aefd3' if self.valor is not None else '#94afc3'))
            font=QFont('Segoe UI'); font.setPixelSize(21); font.setBold(True); p.setFont(font)
            p.drawText(QRectF(5,22,108,29),Qt.AlignCenter,'—' if self.valor is None else f'{self.valor:.0f}%')
            p.setPen(QColor('#a3bfce')); p.setFont(QFont('Segoe UI',8)); p.drawText(QRectF(4,51,110,16),Qt.AlignCenter,'No prazo')
        finally:
            p.end()


class RadarDominiosPremium(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.valores = []
        self.setMinimumHeight(22)

    def definir(self, valores):
        self.valores = list(valores or [])[:6]
        self.setMinimumHeight(155 if len(self.valores) >= 3 else 22)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if len(self.valores) < 3:
            painter.setPen(QColor('#9cb7cf'))
            painter.drawText(self.rect().adjusted(0,0,-4,0), Qt.AlignLeft | Qt.AlignVCenter, 'Base insuficiente para o mapa')
            painter.end()
            return
        size = min(self.width() - 120, self.height() - 20)
        radius = max(28, size / 2)
        center = QPointF(self.width() / 2, self.height() / 2)
        n = len(self.valores)
        def coord(i, pct):
            ang = -math.pi / 2 + 2 * math.pi * i / n
            return QPointF(center.x() + math.cos(ang) * radius * pct,
                           center.y() + math.sin(ang) * radius * pct)
        for t in (.25, .5, .75, 1):
            polygon = QPolygonF([coord(i, t) for i in range(n)])
            painter.setPen(QPen(QColor(86, 138, 171, 75), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawPolygon(polygon)
        polygon = QPolygonF([coord(i, max(0, min(1, float(v) / 100))) for i, (_, v) in enumerate(self.valores)])
        painter.setPen(QPen(QColor('#00d5ef'), 2))
        painter.setBrush(QBrush(QColor(0, 190, 233, 45)))
        painter.drawPolygon(polygon)
        painter.setPen(QColor('#a9c0d6'))
        painter.setFont(QFont('Segoe UI', 8))
        for i, (name, _) in enumerate(self.valores):
            point = coord(i, 1.16)
            text = str(name)
            if len(text) > 18:
                text = text[:17] + '…'
            painter.drawText(int(point.x() - 58), int(point.y() - 10), 116, 20,
                             Qt.AlignCenter, text)
        painter.end()


class PainelEstatisticasPremium(QWidget):
    """Apresentação de histórico + recortes, sem gravar nada no banco."""

    def __init__(self, *, ao_periodo, abrir_aba, detalhes, parent=None):
        super().__init__(parent)
        self.setObjectName('statisticsPremiumOverview')
        self._ao_periodo = ao_periodo
        self._abrir_aba = abrir_aba
        self._detail_original_callback = detalhes
        self._detalhes = self._abrir_detalhes_m2r3
        self._detail_m2r2 = None
        self._detail_snapshot = None
        self._detail_disabled = False

        base = QVBoxLayout(self)
        base.setContentsMargins(0, 0, 0, 0)
        base.setSpacing(3)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName('statisticsPremiumScroll')
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        base.addWidget(self.scroll, 1)

        content = QWidget()
        content.setObjectName('statisticsPremiumContent')
        root = QVBoxLayout(content)
        root.setContentsMargins(2, 1, 2, 1)
        root.setSpacing(4)

        # Painel principal: cronologia + taxa visual + volumes auditáveis.
        hero, hero_l = _card()
        hd = QHBoxLayout()
        hd.addWidget(_label('↗', 'statAccentSymbol'))
        hd.setSpacing(7)
        hd.addWidget(_label('Visão geral', 'statSectionTitle'))
        hd.addWidget(_label('· Questões e desempenho · perfil ativo', 'statSecondaryCaption'), 1)
        hd.addWidget(_label('Período', 'statSecondaryCaption'))
        self.periodo = QComboBox()
        self.periodo.addItems(['7 dias', '30 dias', '60 dias', '90 dias'])
        self.periodo.setCurrentText('30 dias')
        self.periodo.setFixedWidth(110)
        self.periodo.setObjectName("statPeriodoM2")
        self.periodo.currentTextChanged.connect(self._ao_periodo)
        hd.addWidget(self.periodo)
        hero_l.addLayout(hd)

        self.hero_row = QBoxLayout(QBoxLayout.LeftToRight)
        self.hero_row.setSpacing(6)
        chart_wrap = QFrame()
        chart_wrap.setObjectName('statInnerCard')
        chart_l = QVBoxLayout(chart_wrap)
        chart_l.setContentsMargins(9, 7, 9, 6)
        chart_l.setSpacing(3)
        self.chart = GraficoHistoricoPremium()
        chart_l.addWidget(self.chart, 1)
        self.hero_row.addWidget(chart_wrap, 5)

        rate, rate_l = _card()
        rate.setObjectName('statInnerCard')
        rate_head = QHBoxLayout(); rate_head.setSpacing(5)
        rate_head.addWidget(_heading_icon('target', '#9aefd3'))
        rate_head.addWidget(_label('Desempenho acadêmico', 'statSectionTitle'), 1)
        rate_l.addLayout(rate_head)
        performance_row = QHBoxLayout(); performance_row.setSpacing(7)
        self.ring = CircularIndicadorPremium()
        performance_row.addWidget(self.ring, 2)
        totals_l = QVBoxLayout(); totals_l.setSpacing(3)
        self.delta_ring = _label('—', 'statMetricValueSmall', wrap=True)
        comparison = QHBoxLayout(); comparison.setSpacing(6)
        comparison.addWidget(_label('Vs. acerto acumulado', 'statSecondaryCaption', wrap=True), 1)
        comparison.addWidget(self.delta_ring)
        totals_l.addLayout(comparison)
        divider = QFrame(); divider.setObjectName('statM2R1Horizontal'); divider.setFixedHeight(1)
        totals_l.addWidget(divider)
        self.hero_numbers = {}
        for title, key in [('Tentativas', 'questoes'), ('Questões únicas', 'questoes_unicas'),
                           ('Sessões de questões', 'sessoes'), ('Revisões qualificadas', 'revisoes'), ('Dias ativos','dias_ativos')]:
            row = QHBoxLayout(); row.setSpacing(3)
            row.addWidget(_label(title, 'statMetricLabel'), 1)
            value = _label('—', 'statMetricValueSmall')
            row.addWidget(value); self.hero_numbers[key] = value
            totals_l.addLayout(row)
        performance_row.addLayout(totals_l, 3)
        rate_l.addLayout(performance_row,1)
        self.hero_row.addWidget(rate, 4)
        hero_l.addLayout(self.hero_row)
        root.addWidget(hero)

        # Foco, constância e prazos possuem fontes oficiais distintas.
        self.middle_row = QBoxLayout(QBoxLayout.LeftToRight)
        self.middle_row.setSpacing(6)
        foco, fc = _card('◷  Tempo de estudo registrado', 'Todos os perfis · intervalo selecionado', min_height=86)
        fgrid = QHBoxLayout(); fgrid.setSpacing(8)
        self.foco_val, self.foco_detalhe = _metric(fgrid, 'Tempo efetivo consolidado')
        fgrid.addWidget(_vertical_divider())
        self.consistencia_val, self.consistencia_detalhe = _metric(fgrid, 'Dias com registro de tempo')
        self.constancia_bar = QProgressBar(); self.constancia_bar.setObjectName('statMiniProgress')
        self.constancia_bar.setRange(0,1000); self.constancia_bar.setTextVisible(False); self.constancia_bar.setFixedHeight(5)
        self.consistencia_val.parentWidget().layout().insertWidget(2,self.constancia_bar)
        self.constancia_bar.setObjectName("statConsistencyM2R1")
        fc.addLayout(fgrid)
        self.middle_row.addWidget(foco, 1)

        prazo, pc = _card('▣  Pontualidade das revisões', 'Somente prazos conhecidos', min_height=86)
        pgrid = QHBoxLayout(); pgrid.setSpacing(7)
        self.arco_prazo = _ArcoPontualidade()
        pgrid.addWidget(self.arco_prazo)
        self.prazo = {}
        for title, key in [('Prazo conhecido', 'total'),
                           ('Atraso médio', 'atraso'), ('Concluídas atrasadas', 'atrasadas')]:
            pgrid.addWidget(_vertical_divider())
            val, det = _metric(pgrid, title)
            det.hide()
            val.setObjectName({'total':'statM2R1Count','atraso':'statM2R1Delay','atrasadas':'statM2R1Late'}[key])
            self.prazo[key] = val
        pc.addLayout(pgrid)
        self.middle_row.addWidget(prazo, 1)
        root.addLayout(self.middle_row)

        # A síntese inferior também é preenchida apenas com dados reais.
        self.bottom_row = QBoxLayout(QBoxLayout.LeftToRight)
        self.bottom_row.setSpacing(6)
        access = QWidget(); access_l = QVBoxLayout(access); access_l.setContentsMargins(0,0,0,0); access_l.setSpacing(5)
        disc, dc = _card()
        disc.setObjectName("statM2R1Discipline")
        hb = QHBoxLayout(); hb.setSpacing(5)
        hb.addWidget(_heading_icon("chart"))
        hb.addWidget(_label('Desempenho por disciplina · período','statSectionTitle'),1)
        bt = QPushButton('Ver todas  →')
        bt.setObjectName('statM2R1DisciplineLink')
        bt.setCursor(Qt.PointingHandCursor)
        bt.clicked.connect(lambda: self._abrir_aba('Disciplinas'))
        hb.addWidget(bt)
        dc.addLayout(hb)
        self.disc_box = QVBoxLayout()
        self.disc_box.setSpacing(7)
        self.disc_linhas = []
        for _ in range(5):
            line = QHBoxLayout()
            name = _label('—', 'statMiniRowLabel')
            name.setMinimumWidth(92)
            bar = QProgressBar()
            bar.setObjectName('statMiniProgress')
            bar.setRange(0, 100)
            bar.setTextVisible(False)
            bar.setFixedHeight(7)
            percent = _label('—', 'statMiniRowValue')
            percent.setFixedWidth(50)
            line.addWidget(name, 2)
            line.addWidget(bar, 2)
            line.addWidget(percent)
            self.disc_box.addLayout(line)
            self.disc_linhas.append((name, bar, percent))
            for widget in (name,bar,percent): widget.hide()
        dc.addLayout(self.disc_box)
        self.disc_sem_dados = _label('Série temporal por disciplina indisponível.', 'statSecondaryCaption', wrap=True)
        dc.addWidget(self.disc_sem_dados)
        access_l.addWidget(disc)

        radar, rc = _card()
        radar.setObjectName("statM2R1Domain")
        rb = QHBoxLayout(); rb.setSpacing(5)
        rb.addWidget(_heading_icon("target", "#9aefd3"))
        rb.addWidget(_label('Domínio por disciplina (0–100)','statSectionTitle'),1)
        b = QPushButton('Ver mapa  →')
        b.setObjectName('statM2R1DomainLink')
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda: self._abrir_aba('Mapa de domínio'))
        rb.addWidget(b)
        rc.addLayout(rb)
        self.radar = RadarDominiosPremium()
        rc.addWidget(self.radar)
        access_l.addWidget(radar)
        self.bottom_row.addWidget(access, 2)
        access.hide()

        weak, wc = _card()
        wb = QHBoxLayout(); wb.setSpacing(5)
        wb.addWidget(_heading_icon('list', '#f1d69b'))
        wb.addWidget(_label('3 menores domínios calculáveis (0–100)','statSectionTitle',wrap=True),1)
        b2 = QPushButton('Ver todos  →')
        b2.setObjectName('statLinkButton')
        b2.clicked.connect(lambda: self._abrir_aba('Pontos fracos'))
        more=QPushButton('Comparativos ▸'); more.setObjectName('statLinkButton'); more.setCheckable(True)
        more.setToolTip('Mostrar comparativo de desempenho e radar de domínio por disciplina')
        more.setAccessibleName('Mostrar ou ocultar comparativos por disciplina')
        def expand(checked):
            access.setVisible(checked)
            more.setText('Comparativos ▾' if checked else 'Comparativos ▸')
        more.toggled.connect(expand)
        wb.addWidget(more)
        wb.addWidget(b2)
        wc.addLayout(wb)
        self.weak_rows = []
        self.weak_ranks = []
        for i in range(3):
            row = QHBoxLayout(); row.setSpacing(5)
            rank = _label(f'{i+1:02d}', 'statSecondaryCaption')
            rank.setFixedWidth(20); row.addWidget(rank)
            self.weak_ranks.append(rank)
            name = _label('—', 'statMiniRowLabel', wrap=True)
            name.setMinimumWidth(90)
            bar = QProgressBar()
            bar.setObjectName('statWeakProgress')
            bar.setRange(0, 100)
            bar.setTextVisible(False)
            bar.setFixedHeight(7)
            pct = _label('—', 'statM2R1WeakValue')
            pct.setFixedWidth(58); pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row.addWidget(name, 5)
            row.addWidget(bar, 2)
            row.addWidget(pct)
            wc.addLayout(row)
            self.weak_rows.append((name, bar, pct))
        self.bottom_row.addWidget(weak, 3)
        root.addLayout(self.bottom_row)

        bottom = QHBoxLayout(); bottom.setContentsMargins(2,0,2,0)
        bottom.addWidget(_label('Perfil ativo · Tempo consolidado global · Dados ausentes: —',
                               'statSecondaryCaption', wrap=True), 1)
        details_btn = QPushButton('Histórico detalhado  →')
        details_btn.setObjectName('statLinkButton')
        details_btn.clicked.connect(self._detalhes)
        bottom.addWidget(details_btn)
        base.addLayout(bottom)
        cov,cl=_card('Cobertura do edital · perfil ativo')
        self._m9_cov_label=_label('—','statSecondaryCaption',wrap=True); cl.addWidget(self._m9_cov_label)
        self._m9_cov_bar=QProgressBar(); self._m9_cov_bar.setRange(0,1000); self._m9_cov_bar.setTextVisible(False); self._m9_cov_bar.setFixedHeight(5); cl.addWidget(self._m9_cov_bar); root.addWidget(cov)
        root.addStretch(1)
        self.scroll.setWidget(content)

    def atualizar(self, dados, *, pontos_fracos=None, acumulado=None, tempo_consolidado=None, cobertura_m9=None):
        dados = dados or {}
        cov=cobertura_m9 or {}; total=int(cov.get('total_topics') or 0)
        if total:
            started=int(cov.get('started_topics') or 0); consolidated=int(cov.get('consolidated_topics') or 0); evidence=int(cov.get('sufficient_evidence_topics') or 0)
            self._m9_cov_label.setText(f'{started}/{total} iniciados · {consolidated}/{total} consolidados · {total-started} não iniciados · {evidence}/{total} evidência suficiente')
            self._m9_cov_bar.setValue(round(1000*started/total))
        else:
            self._m9_cov_label.setText('Cobertura indisponível' if cobertura_m9 is None else 'Nenhum tópico ativo'); self._m9_cov_bar.setValue(0)
        resumo = dados.get('resumo') or {}
        serie = dados.get('serie') or []
        desempenho = resumo.get('desempenho')
        self.chart.definir_serie(serie)
        self.ring.definir_valor(desempenho, acumulado)
        delta = _delta(desempenho, acumulado)
        if delta is None:
            texto, cor = 'Sem base comparável', '#94afc3'
        else:
            texto = f'{delta:+.1f} p.p.'.replace('.', ',') if delta else '0,0 p.p.'
            cor = '#adf9dd' if delta>0 else '#e6a197' if delta<0 else '#94afc3'
        self.delta_ring.setText(texto)
        self.delta_ring.setStyleSheet(f'color: {cor}; font-weight: 700; background: transparent; border: none;')
        vals = {
            'questoes': resumo.get('questoes'),
            'questoes_unicas': resumo.get('questoes_unicas'),
            'sessoes': resumo.get('sessoes'),
            'revisoes': dados.get('revisoes_periodo'),
            'dias_ativos': resumo.get('dias_ativos'),
        }
        for key, label in self.hero_numbers.items():
            val = vals.get(key)
            label.setText('—' if val is None else f'{int(val):,}'.replace(',', '.'))

        foco = dados.get('foco') or {}
        foco_seg = int(foco.get('segundos') or 0)
        dias = int(dados.get('dias') or 30)
        self.constancia_bar.setValue(0)
        self.constancia_bar.setVisible(tempo_consolidado is not None and dias>0)
        if tempo_consolidado is None:
            self.foco_val.setText('—'); self.consistencia_val.setText('—')
            self.foco_detalhe.setText('Fonte consolidada indisponível')
            self.consistencia_detalhe.setText('Sem consulta válida')
        else:
            segundos = int(tempo_consolidado.get('total_segundos') or 0)
            dias_reg = int(tempo_consolidado.get('dias_registrados') or 0)
            self.foco_val.setText(f'{segundos//3600}h {segundos%3600//60:02d}min' if dias_reg else '—')
            self.consistencia_val.setText(f'{dias_reg}/{dias} dias')
            self.constancia_bar.setValue(round(1000*max(0,min(1,dias_reg/dias))) if dias>0 else 0)
            self.foco_detalhe.setText('Baterias + revisões manuais' if dias_reg else 'Sem registro consolidado')
            proporcao = f'{100*dias_reg/dias:.1f}%'.replace('.', ',') if dias>0 else '—'
            self.consistencia_detalhe.setText(f'{proporcao} · Modo Foco separado em Ritmo e Tempo')

        prazo = dados.get('prazos_revisao') or {}
        pct = prazo.get('percentual_no_prazo')
        self.arco_prazo.definir(pct)
        atraso = prazo.get('atraso_medio_dias')
        self.prazo['total'].setText(str(prazo.get('total_com_prazo', 0)))
        self.prazo['atraso'].setText('—' if atraso is None else f'{float(atraso):.1f} d'.replace('.', ','))
        self.prazo['atrasadas'].setText(str(int(prazo.get('atrasadas') or 0)))

        disciplinas = dados.get('disciplinas') or []
        disc_validos = [d for d in disciplinas if d.get('desempenho') is not None]
        disc_validos.sort(key=lambda d: int(d.get('questoes') or 0), reverse=True)
        self.disc_sem_dados.setVisible(not disc_validos)
        self.disc_box.setSpacing(4 if disc_validos else 0)
        for i, (name, bar, label) in enumerate(self.disc_linhas):
            for widget in (name, bar, label): widget.setVisible(i < len(disc_validos))
            if i < len(disc_validos):
                item = disc_validos[i]
                pct = max(0, min(100, float(item['desempenho'])))
                name.setText(str(item.get('disciplina') or '—'))
                name.setAccessibleName(name.text())
                bar.setValue(round(pct))
                label.setText(f'{pct:.0f}%')
            else:
                name.setText('—'); bar.setValue(0); label.setText('—')

        radar_values = [
            (str(d.get('disciplina') or '—'), float(d['dominio']))
            for d in disciplinas if d.get('dominio') is not None
        ]
        radar_values.sort(key=lambda x: x[1], reverse=True)
        self.radar.definir(radar_values[:6])

        # Reutiliza o ranking real do módulo Pontos fracos (sem estimativas).
        # Tupla do repositório: id, disciplina, tópico, questões, desempenho,
        # data última, data próxima, evidência.
        fracos = list(pontos_fracos or [])
        for i, (name, bar, label) in enumerate(self.weak_rows):
            valid = i < len(fracos) and len(fracos[i]) > 4 and fracos[i][4] is not None
            self.weak_ranks[i].setText(f'{i+1:02d}' if valid else '—')
            if valid:
                item = fracos[i]
                pct = max(0, min(100, float(item[4])))
                name.setText(' '.join(str(item[1] or '—').split()) + ' · ' + ' '.join(str(item[2] or '—').split()) +
                             (' · prov.' if len(item) > 7 and item[7] == 'low' else ''))
                name.setAccessibleName(
                    f"{item[1]} · {name.text()}" +
                    (' · evidência provisória' if len(item) > 7 and item[7] == 'low' else '')
                )
                bar.setValue(round(pct)); label.setText(f'{pct:.0f}/100')
            else:
                name.setText('—'); bar.setValue(0); label.setText('—')

        self._detail_snapshot = (dados, tempo_consolidado)
        if self._detail_m2r2 is not None:
            try:
                self._detail_m2r2.atualizar(dados, tempo_consolidado)
            except Exception:
                self._recuperar_detalhe_m2r3('atualizacao')

    def _abrir_detalhes_m2r3(self, *args):
        # O scroll original nunca perde seu widget. O moderno e um irmao independente.
        owner = getattr(self._detail_original_callback, '__self__', None)
        legacy = self.parentWidget().findChild(QScrollArea, 'myEvolutionScroll')
        try:
            if self._detail_m2r2 is None and not self._detail_disabled:
                self._detail_m2r2 = _instalar_detalhe_m2r2(self.parentWidget(), self._voltar_detalhe_m2r4)
                if self._detail_m2r2 is None:
                    raise RuntimeError('Estrutura original nao reconhecida')
            painel = self._detail_m2r2
            if painel is not None and self._detail_snapshot is not None:
                painel.atualizar(*self._detail_snapshot)
            if painel is None:
                self._mostrar_legado_m2r4()
                return
            self._detail_original_callback()
            legacy.hide()
            painel._modern_scroll.show()
            painel.show()
            _registrar_falha_detalhe_m2r3('moderno solicitado', erro=False)
            QTimer.singleShot(0, self._verificar_detalhe_m2r4)
            QTimer.singleShot(100, self._verificar_detalhe_m2r4)
        except Exception:
            self._recuperar_detalhe_m2r3('abertura')
            self._mostrar_legado_m2r4()

    def _mostrar_legado_m2r4(self):
        owner = getattr(self._detail_original_callback, '__self__', None)
        legacy = self.parentWidget().findChild(QScrollArea, 'myEvolutionScroll')
        if owner is not None:
            owner._estatisticas_detalhes_visiveis = True
        self.hide()
        if legacy is not None:
            legacy.show()
            if legacy.widget() is not None:
                legacy.widget().show()
        _registrar_falha_detalhe_m2r3('legado visivel', erro=False)

    def _voltar_detalhe_m2r4(self, *args):
        painel = self._detail_m2r2
        if painel is not None:
            painel._modern_scroll.hide()
        owner = getattr(self._detail_original_callback, '__self__', None)
        if owner is not None:
            owner._estatisticas_detalhes_visiveis = False
        legacy = self.parentWidget().findChild(QScrollArea, 'myEvolutionScroll')
        if legacy is not None:
            legacy.hide()
        self.show()
        _registrar_falha_detalhe_m2r3('retorno painel visual', erro=False)

    def _verificar_detalhe_m2r4(self):
        # Avaliar apos a negociacao de geometria do Qt; nao confundir aba inativa com falha.
        try:
            painel = self._detail_m2r2
            owner = getattr(self._detail_original_callback, '__self__', None)
            if painel is None or owner is None or not owner._estatisticas_detalhes_visiveis:
                return
            if not self.parentWidget().isVisible():
                return
            scroll = painel._modern_scroll
            if (scroll.isHidden() or painel.isHidden() or scroll.widget() is not painel
                    or painel.layout() is None or painel.layout().count() == 0):
                raise RuntimeError('Painel detalhado oculto ou sem conteudo')
            if painel.width() <= 1 or painel.height() <= 1 or not painel.isVisible():
                raise RuntimeError('Painel detalhado sem geometria visivel')
            if not painel._header.isVisible() or painel._header.height() <= 1:
                raise RuntimeError('Cabecalho do detalhe sem geometria visivel')
            _registrar_falha_detalhe_m2r3(f'moderno visivel {painel.width()}x{painel.height()}', erro=False)
        except RuntimeError:
            self._recuperar_detalhe_m2r3('verificacao de visibilidade')
            self._mostrar_legado_m2r4()

    def _recuperar_detalhe_m2r3(self, etapa):
        _registrar_falha_detalhe_m2r3(etapa)
        self._detail_disabled = True
        painel = self._detail_m2r2
        self._detail_m2r2 = None
        if painel is not None:
            try:
                _restaurar_detalhe_m2r3(painel)
            except Exception:
                _registrar_falha_detalhe_m2r3('restauracao')
        owner = getattr(self._detail_original_callback, '__self__', None)
        if owner is not None and getattr(owner, '_estatisticas_detalhes_visiveis', False):
            self._mostrar_legado_m2r4()

    def definir_periodo(self, text):
        if self.periodo.currentText() != text:
            self.periodo.blockSignals(True)
            self.periodo.setCurrentText(text)
            self.periodo.blockSignals(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Reorganiza sem recortes em monitores menores; nunca cria rolagem horizontal.
        w = self.width()
        direction = QBoxLayout.LeftToRight if w >= 1030 else QBoxLayout.TopToBottom
        if self.hero_row.direction() != direction:
            self.hero_row.setDirection(direction)
        direction_middle = QBoxLayout.LeftToRight if w >= 1040 else QBoxLayout.TopToBottom
        if self.middle_row.direction() != direction_middle:
            self.middle_row.setDirection(direction_middle)
        direction_bottom = QBoxLayout.LeftToRight if w >= 970 else QBoxLayout.TopToBottom
        if self.bottom_row.direction() != direction_bottom:
            self.bottom_row.setDirection(direction_bottom)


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




# M2 R2 — Histórico detalhado: apresentação derivada do mesmo snapshot do painel.
# Os controles originais permanecem como fonte de eventos. Nenhuma consulta adicional.
def _detail_count(value):
    try:
        n = int(value)
        return n if n >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _detail_num(value):
    n = _detail_count(value)
    return '—' if n is None else f'{n:,}'.replace(',', '.')


def _detail_duration(seconds):
    n = _detail_count(seconds)
    return '—' if n is None else f'{n//3600}h {n%3600//60:02d}min'


def _detail_split(first, second, total):
    a, b, n = map(_detail_count, (first, second, total))
    if a is None or b is None or n is None or n <= 0 or a+b != n:
        return None
    return a/n


def _detail_percent(fraction):
    return '—' if fraction is None else f'{100*fraction:.1f}%'.replace('.', ',')


class _DetailSplitBar(QWidget):
    def __init__(self):
        super().__init__(); self.fraction = None
        self.setFixedHeight(9)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName('Proporção indisponível')

    def definir(self, value):
        self.fraction = value
        self.setAccessibleName('Proporção: '+_detail_percent(value))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            r = QRectF(self.rect()).adjusted(0, 0, -1, -1)
            clip = QPainterPath(); clip.addRoundedRect(r, 4, 4)
            p.setClipPath(clip); p.setPen(Qt.NoPen)
            p.fillRect(r, QColor('#294555'))
            if self.fraction is not None:
                p.fillRect(r, QColor('#e5877d'))
                p.fillRect(QRectF(r.x(), r.y(), r.width()*self.fraction, r.height()), QColor('#85dfc5'))
        finally:
            p.end()


def _detail_series(serie, metrica):
    keys = {'Questões resolvidas':'questoes', 'Foco efetivo (global)':'foco_minutos',
            'Revisões qualificadas':'revisoes'}
    key = keys.get(metrica, 'desempenho')
    out = []
    for item in serie:
        if key == 'desempenho':
            v = _taxa(item.get(key))
        else:
            try:
                v = float(item.get(key, 0))
                if not math.isfinite(v) or v < 0: v = None
            except (ValueError, TypeError, OverflowError): v = None
        try: date = datetime.strptime(str(item.get('data')), '%Y-%m-%d').strftime('%d/%m')
        except (ValueError, TypeError): date = '—'
        out.append((date, v))
    return out, key == 'desempenho'


class _DetailTimeline(QWidget):
    def __init__(self):
        super().__init__(); self.data = []; self.percent = True
        self.setMinimumHeight(128)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def definir(self, serie, metrica):
        self.data, self.percent = _detail_series(serie, metrica)
        self.setAccessibleName('Linha do tempo: '+metrica)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            light = _tema_visual_estatisticas(getattr(self.window(), 'tema_atual', 'claro')) == 'claro'
            fg = QColor('#41576e' if light else '#b8d0e0')
            grid = QColor('#c7d8e1' if light else '#345064')
            cyan = QColor('#147e98' if light else '#63cce4')
            jade = QColor('#267e68' if light else '#9aefd3')
            p.setFont(QFont('Segoe UI', 8)); p.setPen(fg)
            if not self.data or not any(v is not None for _,v in self.data):
                p.drawText(self.rect(), Qt.AlignCenter, 'Sem dados para esta métrica no período'); return
            left, right = 48, self.width()-25
            top, low = 9, self.height()-24
            if right <= left or low <= top: return
            n = len(self.data); span = right-left; gap = span/n
            vmax = 100 if self.percent else _escala_volume(math.ceil(max(v for _,v in self.data if v is not None)))
            def x(i): return left + gap*(i+.5)
            def y(v): return low-(low-top)*v/vmax
            for f in (0,.25,.5,.75,1):
                v=vmax*f; yy=y(v)
                p.setPen(QPen(grid,.8,Qt.DashLine)); p.drawLine(QPointF(left,yy),QPointF(right,yy))
                txt=f'{v:.0f}%' if self.percent else (f'{v:g}'.replace('.',','))
                p.setPen(fg); p.drawText(QRectF(0,yy-7,left-5,14),Qt.AlignRight|Qt.AlignVCenter,txt)
            if self.percent:
                runs=[]; run=[]
                for i,(_,v) in enumerate(self.data):
                    if v is None:
                        if run: runs.append(run); run=[]
                    else: run.append(QPointF(x(i),y(v)))
                if run: runs.append(run)
                fill=QLinearGradient(0,top,0,low); a=QColor(cyan); a.setAlpha(48); b=QColor(cyan); b.setAlpha(0)
                fill.setColorAt(0,a); fill.setColorAt(1,b)
                stroke=QLinearGradient(left,0,right,0); stroke.setColorAt(0,cyan); stroke.setColorAt(1,jade)
                for seg in runs:
                    if len(seg)>1:
                        line=QPainterPath(seg[0]); area=QPainterPath(QPointF(seg[0].x(),low)); area.lineTo(seg[0])
                        for pt in seg[1:]: line.lineTo(pt); area.lineTo(pt)
                        area.lineTo(QPointF(seg[-1].x(),low)); area.closeSubpath()
                        p.setPen(Qt.NoPen); p.setBrush(QBrush(fill)); p.drawPath(area)
                        p.setPen(QPen(QBrush(stroke),1.8,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin)); p.setBrush(Qt.NoBrush); p.drawPath(line)
                    p.setPen(Qt.NoPen); p.setBrush(jade)
                    for pt in seg: p.drawEllipse(pt,2.2,2.2)
            else:
                for i,(_,v) in enumerate(self.data):
                    if v is None or v<=0: continue
                    h=low-y(v); w=min(28,gap*.65); r=QRectF(x(i)-w/2,low-h,w,h)
                    g=QLinearGradient(r.topLeft(),r.bottomLeft()); g.setColorAt(0,cyan); g.setColorAt(1,QColor('#286d85'))
                    p.setPen(Qt.NoPen); p.setBrush(QBrush(g)); radius=min(3,w/3,h/2); p.drawRoundedRect(r,radius,radius)
            p.setPen(QColor('#41576e' if light else '#c6dfed'))
            step=max(1,math.ceil(n/max(1,int(span//65))))
            indices=list(range(0,n,step))
            if n>1 and (n-1-indices[-1])*gap>=48: indices.append(n-1)
            for i in indices:
                xx=max(23,min(self.width()-23,x(i)))
                p.drawText(QRectF(xx-23,low+4,46,15),Qt.AlignCenter,self.data[i][0])
        finally: p.end()


class _DetalheHistoricoM2R2(QWidget):
    def __init__(self, owner, voltar):
        super().__init__(); self.setObjectName('statDetailM2R2'); self.serie=[]
        self._owner=owner; self._cols=0; self._wide=None; self._mirrors=[]
        root=QVBoxLayout(self); root.setContentsMargins(2,0,2,1); root.setSpacing(3)
        header, hl=self._compact_card_r6(); self._header=header; h=QHBoxLayout(); h.setSpacing(7)
        h.addWidget(_heading_icon('chart'))
        h.addWidget(_label('Histórico detalhado','statSectionTitle'))
        h.addWidget(_label('Atividade e evolução cronológica','statSecondaryCaption',wrap=True),1)
        h.addWidget(_label('Período','statSecondaryCaption'))
        self.periodo=self._mirror(owner.combo_periodo_minha_evolucao,110); h.addWidget(self.periodo)
        back=QPushButton('← Painel visual'); back.setObjectName('statDetailBack'); back.clicked.connect(voltar); h.addWidget(back)
        hl.addLayout(h); root.addWidget(header)
        self.grid=QGridLayout(); self.grid.setSpacing(4); root.addLayout(self.grid)
        self.kpis=[]; self.values={}; self.details={}
        for key,title,kind,tone in [('rate','Taxa de acerto','target','jade'),('attempts','Tentativas','list','cyan'),('unique','Questões únicas','layers','cyan'),('errors','Erros','info','coral'),('sessions','Sessões de questões','clock','cyan'),('reviews','Revisões qualificadas','calendar','jade')]:
            card,cl=self._compact_card_r6(); card.setObjectName('statDetailKpi'); card.setProperty('tone',tone); card.setProperty('primary',key=='rate')
            row=QHBoxLayout(); row.setSpacing(2); row.addWidget(_label(title,'statMetricLabel',wrap=True),1); row.addWidget(_heading_icon(kind,size=15)); cl.addLayout(row)
            val=_label('—','statDetailValue'); val.setProperty('tone',tone); cl.addWidget(val)
            sub=_label('—','statSecondaryCaption',wrap=True); cl.addWidget(sub)
            self.kpis.append(card); self.values[key]=val; self.details[key]=sub
        self.middle=QBoxLayout(QBoxLayout.LeftToRight); self.middle.setSpacing(4); root.addLayout(self.middle)
        composition,cc=self._compact_card_r6('Composição das respostas','Perfil ativo'); self.middle.addWidget(composition,1)
        row=QHBoxLayout(); self._metric(row,'correct','Respostas corretas','jade'); row.addWidget(_vertical_divider()); self._metric(row,'wrong','Respostas incorretas','coral'); cc.addLayout(row)
        self.responses=_DetailSplitBar(); cc.addWidget(self.responses)
        activity,ac=self._compact_card_r6('Atividade e constância','Todos os perfis'); self.middle.addWidget(activity,2)
        self._focus_details_button_r6=QPushButton('Detalhes do Modo Foco  ›'); self._focus_details_button_r6.setObjectName('statDetailFocusR6')
        self._focus_details_button_r6.setCheckable(True); self._focus_details_button_r6.setCursor(Qt.PointingHandCursor)
        self._focus_details_button_r6.setAccessibleName('Exibir ou ocultar informações complementares do Modo Foco')
        ac.itemAt(0).layout().addWidget(self._focus_details_button_r6)
        row=QHBoxLayout(); self._metric(row,'time','Tempo efetivo','cyan'); row.addWidget(_vertical_divider()); self._metric(row,'days','Dias com registro','jade'); row.addWidget(_vertical_divider()); self._metric(row,'focus','Modo Foco (separado)','neutral'); ac.addLayout(row)
        self.days_bar=QProgressBar(); self.days_bar.setObjectName('statConsistencyM2R1'); self.days_bar.setRange(0,1000); self.days_bar.setTextVisible(False); self.days_bar.setFixedHeight(5)
        self.values['days'].parentWidget().layout().insertWidget(2,self.days_bar)
        self.focus_note=_label('—','statSecondaryCaption',wrap=True); ac.addWidget(self.focus_note)
        self.focus_note.hide()
        self._focus_details_button_r6.toggled.connect(self._toggle_focus_details_r6)
        agenda,ag=self._compact_card_r6('Cumprimento da agenda','Perfil ativo · somente prazos conhecidos'); root.addWidget(agenda)
        row=QHBoxLayout(); row.setSpacing(8); ag.addLayout(row)
        split_col=QVBoxLayout(); split_col.setSpacing(2); row.addLayout(split_col,3)
        split_row=QHBoxLayout(); self._metric(split_row,'on','No prazo','jade'); self._metric(split_row,'late','Com atraso','coral'); split_col.addLayout(split_row)
        self.agenda=_DetailSplitBar(); split_col.addWidget(self.agenda)
        row.addWidget(_vertical_divider()); self._metric(row,'known','Prazo conhecido','cyan'); row.addWidget(_vertical_divider()); self._metric(row,'delay','Atraso médio','gold'); row.addWidget(_vertical_divider()); self._metric(row,'delta','Variação da pontualidade','neutral')
        self.agenda_note=_label('Registros antigos sem prazo não são inferidos.','statSecondaryCaption',wrap=True)
        # A nota continua sempre visível, na faixa de título quando houver espaço.
        self._agenda_header_r6=ag.itemAt(0).layout(); self._agenda_layout_r6=ag
        self._agenda_header_r6.addWidget(self.agenda_note)
        graph,gl=_card(); root.addWidget(graph,1)
        gh=QHBoxLayout(); gh.addWidget(_heading_icon('chart')); gh.addWidget(_label('Linha do tempo','statSectionTitle'),1)
        self._combo_metrica_linha_tempo=self._mirror(owner.combo_metrica_minha_evolucao,180); gh.addWidget(self._combo_metrica_linha_tempo); gl.addLayout(gh)
        self.chart=_DetailTimeline(); gl.addWidget(self.chart,1)
        self.graph_note=_label('—','statSecondaryCaption',wrap=True); gl.addWidget(self.graph_note)
        self._combo_metrica_linha_tempo.currentTextChanged.connect(self._redraw)
        root.addWidget(_label('Desempenho e revisões: perfil ativo · Tempo e Modo Foco: globais · Dados ausentes: —','statSecondaryCaption',wrap=True))
        self._reflow(1300)
        # Gate preventivo no Qt real: atributos de instância não podem ocultar
        # métodos nativos. A rotina de recuperação R4 trata eventual exceção.
        # Verifica somente os atributos definidos pelo módulo (não sinais do binding).
        owned = ((self, ('serie','agenda','agenda_note','chart','days_bar','details','focus_note','graph_note','grid','kpis','middle','periodo','responses','values','_combo_metrica_linha_tempo','_focus_details_button_r6','_agenda_header_r6','_agenda_layout_r6')),
                 (self.chart, ('data','percent')), (self.responses, ('fraction',)), (self.agenda, ('fraction',)))
        for widget, names in owned:
            for name in names:
                if callable(getattr(QWidget,name,None)) and not callable(getattr(widget,name,None)):
                    raise RuntimeError('Atributo conflitante com QWidget: '+name)

    def _compact_card_r6(self, title=None, subtitle=None):
        card, col = _card(title, subtitle)
        col.setContentsMargins(8,3,8,3); col.setSpacing(1)
        return card, col

    def _toggle_focus_details_r6(self, expanded):
        self.focus_note.setVisible(bool(expanded))
        self._focus_details_button_r6.setText('Ocultar detalhes  ‹' if expanded else 'Detalhes do Modo Foco  ›')
        self.updateGeometry()

    def _set_delta_tone_r6(self, delta):
        # Mesmo limiar de estabilidade do formatador oficial (0,05 p.p.).
        tone = 'neutral' if delta is None or abs(delta)<0.05 else ('jade' if delta>0 else 'coral')
        label=self.values['delta']
        if label.property('tone') != tone:
            label.setProperty('tone',tone)
            label.style().unpolish(label); label.style().polish(label); label.update()

    def _mirror(self, original, width):
        combo=QComboBox(); combo.setObjectName('statDetailCombo'); combo.setFixedWidth(width)
        for i in range(original.count()): combo.addItem(original.itemText(i))
        combo.setCurrentIndex(original.currentIndex())
        combo.currentTextChanged.connect(original.setCurrentText)
        self._mirrors.append((original, combo))
        return combo

    def _metric(self, row, key, title, tone):
        frame=QFrame(); frame.setObjectName('statFlatMetric'); col=QVBoxLayout(frame); col.setContentsMargins(3,0,3,0); col.setSpacing(1)
        col.addWidget(_label(title,'statMetricLabel',wrap=True)); v=_label('—','statDetailValue'); v.setProperty('tone',tone); col.addWidget(v)
        d=_label('—','statSecondaryCaption',wrap=True); col.addWidget(d); row.addWidget(frame,1)
        self.values[key]=v; self.details[key]=d

    def _set(self,key,val,detail=''):
        self.values[key].setText(str(val)); self.details[key].setText(str(detail)); self.details[key].setVisible(bool(detail))

    def _reflow(self,width):
        cols=6 if width>=980 else 3 if width>=500 else 2
        if cols!=self._cols:
            for card in self.kpis: self.grid.removeWidget(card)
            for i in range(6): self.grid.setColumnStretch(i,1 if i<cols else 0)
            for i,card in enumerate(self.kpis): self.grid.addWidget(card,i//cols,i%cols)
            self._cols=cols
        wide=width>=900
        if wide!=self._wide:
            self.middle.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom); self._wide=wide
            # Apenas muda o layout da mesma nota, sem trocar o widget de página.
            if wide and self._agenda_header_r6.indexOf(self.agenda_note)<0:
                self._agenda_layout_r6.removeWidget(self.agenda_note)
                self._agenda_header_r6.addWidget(self.agenda_note)
            elif not wide and self._agenda_layout_r6.indexOf(self.agenda_note)<0:
                self._agenda_header_r6.removeWidget(self.agenda_note)
                self._agenda_layout_r6.addWidget(self.agenda_note)

    def resizeEvent(self,event):
        super().resizeEvent(event); self._reflow(event.size().width())

    def _redraw(self,*args):
        m=self._combo_metrica_linha_tempo.currentText(); self.chart.definir(self.serie,m)
        self.graph_note.setText('Taxa diária · Dias sem respostas permanecem como lacunas.' if m=='Desempenho' else ('Minutos do Modo Foco global · Não inclui tempo consolidado.' if m=='Foco efetivo (global)' else 'Quantidade diária · Perfil ativo.'))

    def atualizar(self,dados,tempo):
        r=dados.get('resumo') or {}; f=dados.get('foco') or {}; prazo=dados.get('prazos_revisao') or {}; dias=_detail_count(dados.get('dias'))
        total=r.get('questoes'); acertos=r.get('acertos'); erros=r.get('erros'); frac=_detail_split(acertos,erros,total)
        self._set('rate',_pct(r.get('desempenho')),f"{_detail_num(r.get('dias_ativos'))} dias ativos")
        self._set('attempts',_detail_num(total),f'{_detail_num(acertos)} acertos')
        self._set('unique',_detail_num(r.get('questoes_unicas')),'Identidade preservada')
        self._set('errors',_detail_num(erros),'Respostas incorretas')
        self._set('sessions',_detail_num(r.get('sessoes')),'Sessões iniciadas')
        self._set('reviews',_detail_num(dados.get('revisoes_periodo')),self._owner.minha_revisoes_periodo_detalhe.text())
        self._set('correct',_detail_num(acertos),_detail_percent(frac)); self._set('wrong',_detail_num(erros),_detail_percent(None if frac is None else 1-frac)); self.responses.definir(frac)
        self.days_bar.setVisible(False); self.days_bar.setValue(0)
        if tempo is None:
            self._set('time','—','Fonte indisponível'); self._set('days','—','Sem consulta válida')
        else:
            dr=_detail_count(tempo.get('dias_registrados')); sec=_detail_count(tempo.get('total_segundos'))
            self._set('time',_detail_duration(sec) if dr else '—','Baterias + revisões manuais' if dr else 'Sem registro consolidado')
            day_ratio=dr/dias if dr is not None and dias and dr<=dias else None
            self._set('days',f'{_detail_num(dr)}/{_detail_num(dias)}',_detail_percent(day_ratio))
            if day_ratio is not None:
                self.days_bar.setValue(round(1000*day_ratio)); self.days_bar.setVisible(True)
        self._set('focus',_detail_duration(f.get('segundos')) if f else '—',f"{_detail_num(f.get('sessoes'))} sessões · {_detail_num(f.get('dias_ativos'))} dias")
        self.focus_note.setText('\n'.join((self._owner.minha_foco_detalhe.text(),self._owner.minha_consistencia_detalhe.text(),self._owner.minha_sessoes_foco_detalhe.text())))
        on,late,known=prazo.get('no_prazo'),prazo.get('atrasadas'),prazo.get('total_com_prazo'); pf=_detail_split(on,late,known)
        self._set('on',_detail_num(on),_detail_percent(pf)); self._set('late',_detail_num(late),_detail_percent(None if pf is None else 1-pf)); self.agenda.definir(pf)
        self._set('known',_detail_num(known),'Prazos válidos'); self._set('delay',self._owner.minha_prazo_atraso.text(),'Só conclusões atrasadas')
        ant=(prazo.get('anterior') or {}).get('percentual_no_prazo'); current=_taxa(prazo.get('percentual_no_prazo')); ant=_taxa(ant)
        delta=current-ant if current is not None and ant is not None and known else None
        self._set('delta',self._owner.formatar_variacao_minha_evolucao(delta) if delta is not None else '—','Ante período anterior')
        self._set_delta_tone_r6(delta)
        self.serie=list(dados.get('serie') or []); self._redraw()


def _registrar_falha_detalhe_m2r3(etapa, *, erro=True):
    # Log local sem resultados academicos. Inclui etapas bem-sucedidas para diagnosticar visibilidade.
    try:
        import tempfile, traceback
        from pathlib import Path
        with (Path(tempfile.gettempdir()) / 'VighnaStatistics_M2R4.log').open('a', encoding='utf-8') as log:
            log.write(datetime.now().isoformat(timespec='seconds')+' M2 R4 - '+str(etapa)+'\n')
            if erro: log.write(traceback.format_exc()+'\n')
    except Exception:
        pass


def _restaurar_detalhe_m2r3(painel):
    # Nunca remove nem transfere o conteudo legado. Apenas descarta o novo scroll.
    scroll = painel._modern_scroll
    scroll.hide()
    for original, combo in painel._mirrors:
        try:
            original.currentTextChanged.disconnect(combo.setCurrentText)
        except (RuntimeError, TypeError):
            pass
    painel.hide()
    parent = scroll.parentWidget()
    if parent is not None and parent.layout() is not None:
        parent.layout().removeWidget(scroll)
    scroll.deleteLater()


def _instalar_detalhe_m2r2(parent, voltar):
    overview = getattr(voltar,'__self__',None)
    owner = getattr(getattr(overview,'_detail_original_callback',None),'__self__',None)
    if parent is None or owner is None: return None
    legacy = parent.findChild(QScrollArea,'myEvolutionScroll')
    layout = parent.layout()
    attrs=('combo_periodo_minha_evolucao','combo_metrica_minha_evolucao','minha_revisoes_periodo_detalhe','minha_foco_detalhe','minha_consistencia_detalhe','minha_sessoes_foco_detalhe','minha_prazo_atraso','formatar_variacao_minha_evolucao')
    if legacy is None or legacy.widget() is None or not all(hasattr(owner,a) for a in attrs): return None
    if legacy.widget().objectName()!='myEvolutionContent' or not isinstance(layout,QBoxLayout) or layout.indexOf(legacy)<0: return None
    scroll = QScrollArea(parent)
    scroll.setObjectName('statDetailScrollM2R4')
    scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.hide()
    painel = None
    try:
        painel = _DetalheHistoricoM2R2(owner,voltar)
        painel._modern_scroll = scroll
        scroll.setWidget(painel)
        layout.insertWidget(layout.indexOf(legacy)+1,scroll,1)
        for original, combo in painel._mirrors:
            original.currentTextChanged.connect(combo.setCurrentText)
        painel.show()
        return painel
    except Exception:
        if painel is not None:
            _restaurar_detalhe_m2r3(painel)
        else:
            scroll.deleteLater()
        raise


# M8B–M8E: grouped navigation; native tabs remain authoritative for cache, timers,
# keyboard shortcuts and all existing detail routes. No page is recreated.
_M8_GROUPS = (
    ("Visão geral", (("Panorama", "Histórico"),)),
    ("Desempenho", (("Tendências", "Tendências"), ("Disciplinas", "Disciplinas"))),
    ("Domínio e Edital", (("Panorama e lacunas", "Progresso"), ("Mapa curricular", "Mapa de domínio"))),
    ("Revisões", (("Revisões", "Revisões recentes"),)),
    ("Ritmo e Tempo", (("Regularidade", "Regularidade"), ("Tempo efetivo", "Tempo de estudo"))),
    ("Conquistas", (("Conquistas", "Conquistas"),)),
)

def _m8_routes():
    routes={leaf:(g,i) for g,(_,items) in enumerate(_M8_GROUPS) for i,(_,leaf) in enumerate(items)}
    routes["Pontos fracos"]=routes["Mapa de domínio"]
    return routes

def _instalar_navegacao_larga(pagina):
    try:
        tabs=pagina.findChild(QTabWidget,'statisticsTabs')
        layout=pagina.layout()
        if tabs is None or not isinstance(layout,QBoxLayout): return
        names={tabs.tabText(i):i for i in range(tabs.count())}
        routes=_m8_routes()
        if set(names)!=set(routes)|{'Algoritmo'} or tabs.count()!=11: return
        existing=pagina.findChild(QWidget,'m8Navigation')
        if existing is not None:
            tabs.tabBar().hide()
            if hasattr(existing,'_m8_sync'): existing._m8_sync(tabs.currentIndex())
            return
        pos=layout.indexOf(tabs)
        if pos<0:return
        # Primary row never shares its geometry with the secondary row.
        shell=QWidget(pagina); shell.setObjectName('m8Navigation')
        shell.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        shell.setFixedHeight(42)
        row=QHBoxLayout(shell); row.setContentsMargins(0,0,0,0); row.setSpacing(5)
        sc=QScrollArea(shell); sc.setObjectName('m8NavScroll'); sc.setFrameShape(QFrame.NoFrame); sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded); sc.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed); sc.setFixedHeight(42)
        strip=QWidget(); strip.setObjectName('m8NavStrip'); buttons_layout=QHBoxLayout(strip); buttons_layout.setContentsMargins(0,0,0,0); buttons_layout.setSpacing(3)
        buttons=[]
        for g,(caption,items) in enumerate(_M8_GROUPS):
            b=QPushButton(caption,strip); b.setObjectName('m8MainNav'); b.setCheckable(True); b.setMinimumHeight(29); b.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed); b.setAccessibleName(caption)
            b.clicked.connect(lambda checked=False,g=g:goto_group(g))
            buttons_layout.addWidget(b,1); buttons.append(b)
        sc.setWidget(strip); row.addWidget(sc,1)
        lab=QPushButton('Laboratório',shell); lab.setObjectName('m8LabNav'); lab.setCheckable(True); lab.setMinimumHeight(29); lab.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Fixed); lab.setAccessibleName('Área avançada: Laboratório do Algoritmo V5'); lab.setToolTip('Área avançada · Motor V5')
        lab.clicked.connect(lambda checked=False:select_leaf('Algoritmo'))
        row.addWidget(lab)
        # Only three secondary bars are needed. Construct them once, never
        # remove/add tabs in a visible bar during selection.
        secondary=QStackedWidget(pagina); secondary.setObjectName('m8SecondaryNav')
        secondary.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed); secondary.setFixedHeight(28)
        bars={}
        for g,(_,items) in enumerate(_M8_GROUPS):
            if len(items)<2:continue
            bar=QTabBar(secondary); bar.setObjectName('m8SubNav'); bar.setDrawBase(False); bar.setExpanding(False); bar.setUsesScrollButtons(True); bar.setElideMode(Qt.ElideNone); bar.setFixedHeight(28); bar.setAccessibleName('Visualizações da área')
            for caption,key in items:bar.addTab(caption)
            bars[g]=bar; secondary.addWidget(bar)
            # A legacy alias such as Ranking shares the Mapa button; click returns to the map.
            bar.tabBarClicked.connect(lambda i,g=g:sub_clicked(g,i))
            bar.currentChanged.connect(lambda i,g=g:sub_changed(g,i))
        current_group=[None]
        def atomic(action):
            # Never leave painting disabled, including error paths and nested calls.
            enabled=pagina.updatesEnabled()
            if enabled:pagina.setUpdatesEnabled(False)
            try:
                action()
                if enabled:layout.activate()
            finally:
                if enabled:pagina.setUpdatesEnabled(True)
        def apply_sync(i):
            if i<0:return
            leaf=tabs.tabText(i); requested=routes.get(leaf)
            g,j=requested if requested is not None else (None,-1)
            for k,button in enumerate(buttons):
                if button.isChecked()!=(k==g):button.setChecked(k==g)
            if lab.isChecked()!=(leaf=='Algoritmo'):lab.setChecked(leaf=='Algoritmo')
            current_group[0]=g
            if g in bars:
                bar=bars[g]
                was=bar.blockSignals(True)
                try:
                    if bar.currentIndex()!=j:bar.setCurrentIndex(j)
                finally:bar.blockSignals(was)
                if secondary.currentWidget() is not bar:secondary.setCurrentWidget(bar)
                secondary.show()
            else:secondary.hide()
        def sync(i):
            atomic(lambda:apply_sync(i))
        def select_leaf(leaf):
            if leaf not in names:return
            i=names[leaf]
            def change():
                if tabs.currentIndex()!=i:
                    tabs.setCurrentIndex(i) # native currentChanged synchronizes once
                    if tabs.signalsBlocked():apply_sync(i)
                else:apply_sync(i) # active checkable button may have been toggled off
            atomic(change)
        def goto_group(g):
            if current_group[0]==g:
                sync(tabs.currentIndex());return
            select_leaf(_M8_GROUPS[g][1][0][1])
        def sub_clicked(g,i):
            if current_group[0]==g and 0<=i<len(_M8_GROUPS[g][1]):
                target=_M8_GROUPS[g][1][i][1]
                if tabs.tabText(tabs.currentIndex())=="Pontos fracos" and target=="Mapa de domínio":select_leaf(target)
        def sub_changed(g,i):
            if current_group[0]==g and 0<=i<len(_M8_GROUPS[g][1]):
                select_leaf(_M8_GROUPS[g][1][i][1])
        tabs.currentChanged.connect(sync)
        shell._m8_sync=sync
        tabs._m8_select_leaf=select_leaf
        layout.insertWidget(pos,shell)
        layout.insertWidget(pos+1,secondary)
        tabs.tabBar().hide(); sync(tabs.currentIndex())
    except Exception:
        import logging
        logging.getLogger(__name__).exception('M8R2: navigation fallback')
        if 'tabs' in locals() and tabs is not None:
            if hasattr(tabs,'_m8_select_leaf'):del tabs._m8_select_leaf
            if 'sync' in locals():
                try:tabs.currentChanged.disconnect(sync)
                except (RuntimeError,TypeError):pass
            tabs.tabBar().show()
        for name in ('shell','secondary'):
            widget=locals().get(name)
            if widget is not None:
                widget.hide(); widget.deleteLater()
        for frame in pagina.findChildren(QFrame,'statsTopIndicator'):frame.show()


def aplicar_estilo_estatisticas_premium(pagina: QWidget, tema='futurista'):
    claro = _tema_visual_estatisticas(tema) == 'claro'
    bg = '#f8fbff' if claro else '#102536'
    inner = '#eaf4fe' if claro else '#0d202f'
    border = '#b9cfde' if claro else '#304b60'
    main = '#19394e' if claro else TEXT
    sub = '#4f6b82' if claro else MUTED
    tab_base = '#e7f1f8' if claro else 'rgba(12,33,52,219)'
    qss = f'''
    QFrame#statsTopIndicator {{ background: {bg}; border: 1px solid {border}; border-radius: 11px; }}
    QFrame#statsTopIndicator QLabel {{ border: none; background: transparent; }}
    QFrame#statsTopIndicator QLabel#miniStatLabel {{ color: {sub}; font-size: 11px; }}
    QFrame#statsTopIndicator QLabel#miniStatValue {{ color: {'#17647b' if claro else '#63cce4'}; font-size: 22px; font-weight: 700; }}
    QFrame#statsTopIndicator[statsTone="jade"] {{ background: {'#e1f5ed' if claro else '#155246'}; border-color: #348c76; }}
    QFrame#statsTopIndicator[statsTone="jade"] QLabel#miniStatValue {{ color: {'#1d6558' if claro else '#adf9dd'}; }}
    QFrame#statsTopIndicator[statsTone="coral"] QLabel#miniStatValue {{ color: {'#9b3c35' if claro else '#efa59b'}; }}
    QFrame#statsTopIndicator[statsTone="gold"] QLabel#miniStatValue {{ color: {'#785b20' if claro else '#f1d69b'}; }}
    QLabel#statsProfileM1 {{ background: {bg}; border: 1px solid {border}; border-radius: 6px; padding: 0 9px; color: {main}; }}
    QLabel#statsTopIndicatorIcon {{ color: #00c9ef; font-size: 16px; font-weight: bold; }}
    QTabWidget#statisticsTabs::tab-bar {{ alignment: left; }}
    QTabWidget#statisticsTabs::pane {{ background: rgba(4,14,26,18); border: 0; }}
    QTabWidget#statisticsTabs QTabBar {{ background: {bg}; border: 1px solid {border}; border-radius: 7px; }}
    QTabWidget#statisticsTabs QTabBar::tab {{ background: {bg}; color: {sub}; border: 0; border-bottom: 2px solid transparent; padding: 5px 8px; min-width: 0px; min-height: 22px; max-height: 28px; font-size: 12px; }}
    QTabWidget#statisticsTabs QTabBar::tab:selected {{ background: {'#d3e8f0' if claro else '#18394b'}; color: {main}; border-bottom: 2px solid #63cce4; }}
    QTabWidget#statisticsTabs QTabBar::tab:hover {{ background: {'#d3e8f0' if claro else '#193245'}; }}
    QWidget#statisticsPremiumContent, QScrollArea#statisticsPremiumScroll, QWidget#statisticsHistoryTab, QWidget#statisticsPremiumOverview {{ background: transparent; border: none; }}
    QWidget#m8Navigation,QWidget#m8SecondaryNav,QWidget#m8NavStrip,QScrollArea#m8NavScroll {{background:transparent;border:none;}}
    QPushButton#m8MainNav,QPushButton#m8LabNav {{background:{bg};color:{sub};border:1px solid {border};border-bottom:2px solid {border};border-radius:6px;padding:4px 8px;font-size:12px;}}
    QPushButton#m8MainNav:checked,QPushButton#m8LabNav:checked {{background:{'#d3e8f0' if claro else '#18394b'};color:{main};border-bottom:2px solid #63cce4;}}
    QPushButton#m8MainNav:hover,QPushButton#m8LabNav:hover {{border-color:#63cce4;}}
    QPushButton#m8LabNav {{border-color:{'#856b35' if claro else '#9b8151'};}}
    QTabBar#m8SubNav::tab {{background:{bg};color:{sub};border:0;border-bottom:2px solid transparent;padding:4px 12px;font-size:12px;}}
    QTabBar#m8SubNav::tab:selected {{color:{main};border-bottom:2px solid #63cce4;}}
    QTabBar#statisticsWideNavM2R1 {{ background: {bg}; border: 1px solid {border}; border-radius: 7px; }}
    QTabBar#statisticsWideNavM2R1::tab {{ background: transparent; color: {sub}; border: 0; border-bottom: 2px solid transparent; padding: 4px 8px; min-height: 24px; font-size: 12px; }}
    QTabBar#statisticsWideNavM2R1::tab:selected {{ background: {'#d3e8f0' if claro else '#18394b'}; color: {main}; border-bottom: 2px solid #63cce4; }}
    QTabBar#statisticsWideNavM2R1::tab:hover {{ background: {'#d3e8f0' if claro else '#193245'}; }}
    QFrame#statFlatMetric {{ background: transparent; border: none; }}
    QFrame#statM2R1Divider, QFrame#statM2R1Horizontal {{ background: {border}; border: none; }}
    QLabel#statM2R1HeadingIcon {{ background: transparent; border: none; }}
    QLabel#statM2R1Accumulated, QLabel#statM2R1Count {{ color: {'#17647b' if claro else '#63cce4'}; font-size: 20px; font-weight: 700; background: transparent; border: none; }}
    QLabel#statM2R1Delay {{ color: {'#785b20' if claro else '#f1d69b'}; font-size: 20px; font-weight: 700; background: transparent; border: none; }}
    QLabel#statM2R1Late, QLabel#statM2R1WeakValue {{ color: {'#9b3c35' if claro else '#efa59b'}; font-weight: 700; background: transparent; border: none; }}
    QLabel#statM2R1Late {{ font-size: 20px; }}
    QLabel#statM2R1WeakValue {{ font-size: 12px; }}
    QFrame#statM2R1Discipline {{ background: {'#e4f2f9' if claro else '#153344'}; border: 1px solid #34798e; border-radius: 10px; }}
    QFrame#statM2R1Domain {{ background: {'#e4f5ee' if claro else '#163b35'}; border: 1px solid #367e70; border-radius: 10px; }}
    QPushButton#statM2R1DisciplineLink, QPushButton#statM2R1DomainLink {{ background: {'#d3e8f0' if claro else '#205063'}; color: {'#19394e' if claro else '#b9eaf6'}; border: 1px solid #34798e; border-radius: 6px; padding: 2px 8px; min-height: 20px; max-height: 24px; font-size: 11px; }}
    QPushButton#statM2R1DomainLink {{ background: {'#d3e8dd' if claro else '#24564a'}; color: {'#1d6558' if claro else '#adf9dd'}; border-color: #367e70; }}
    QPushButton#statM2R1DisciplineLink:hover, QPushButton#statM2R1DomainLink:hover {{ border-color: #63cce4; }}
    QProgressBar#statConsistencyM2R1 {{ background: #294555; border: none; border-radius: 2px; }}
    QProgressBar#statConsistencyM2R1::chunk {{ background: #9aefd3; border-radius: 2px; }}
    QFrame#statGlassCard {{ background: {bg}; border: 1px solid {border}; border-radius: 13px; }}
    QFrame#statInnerCard {{ background: {inner}; border: 1px solid rgba(68,126,164,100); border-radius: 10px; }}
    QLabel#statSectionTitle {{ color: {main}; font-size: 14px; font-weight: 700; border: none; background: transparent; }}
    QLabel#statAccentSymbol {{ color: #00bee9; font-size: 20px; font-weight: 700; border: none; background: transparent; }}
    QLabel#statSecondaryCaption {{ color: {sub}; font-size: 11px; border: none; background: transparent; }}
    QLabel#statMetricLabel {{ color: {sub}; font-size: 11px; border: none; background: transparent; }}
    QLabel#statMetricValue {{ color: {main}; font-size: 20px; font-weight: 700; border: none; background: transparent; }}
    QLabel#statMetricValueSmall {{ color: {main}; font-size: 15px; font-weight: 700; border: none; background: transparent; }}
    QLabel#statMiniRowLabel, QLabel#statMiniRowValue {{ color: {main}; font-size: 11px; border: none; background: transparent; }}
    QPushButton#statLinkButton {{ background: transparent; color: #14c4ee; font-size: 11px; border: 1px solid {border}; border-radius: 8px; padding: 2px 8px; min-height: 20px; max-height: 25px; }}
    QPushButton#statLinkButton:hover {{ color: #ffffff; background: #126186; }}
    QProgressBar#statMiniProgress, QProgressBar#statWeakProgress {{ background: #26465c; border: none; border-radius: 3px; }}
    QProgressBar#statMiniProgress::chunk {{ background: #00cee9; border-radius: 3px; }}
    QProgressBar#statWeakProgress::chunk {{ background: #eb766e; border-radius: 3px; }}
    QComboBox#statPeriodoM2 {{ min-height: 24px; max-height: 28px; background: {inner}; color: {main}; border: 1px solid {border}; border-radius: 6px; padding: 0 6px; }}
    QComboBox {{ min-height: 26px; background: {inner}; color: {main}; border: 1px solid {border}; border-radius: 7px; padding: 0 6px; }}
    '''
    qss += f'''
    QFrame#statDetailKpi {{ background: {bg}; border: 1px solid {border}; border-radius: 9px; }}
    QFrame#statDetailKpi[tone="jade"] {{ border-color: {'#82baad' if claro else '#367e70'}; }}
    QFrame#statDetailKpi[primary="true"] {{ background: {'#e1f5ed' if claro else '#155246'}; border-color: #348c76; }}
    QLabel#statDetailValue {{ color: {'#17647b' if claro else '#63cce4'}; font-size: 20px; font-weight: 700; background: transparent; border: none; }}
    QLabel#statDetailValue[tone="jade"] {{ color: {'#1d6558' if claro else '#adf9dd'}; }}
    QLabel#statDetailValue[tone="coral"] {{ color: {'#9b3c35' if claro else '#efa59b'}; }}
    QLabel#statDetailValue[tone="gold"] {{ color: {'#785b20' if claro else '#f1d69b'}; }}
    QLabel#statDetailValue[tone="neutral"] {{ color: {sub}; }}
    QScrollArea#statDetailScrollM2R4, QWidget#statDetailM2R2 {{ background: transparent; border: none; }}
    QPushButton#statDetailBack {{ background: {'#d3e8f0' if claro else '#205063'}; color: {main}; border: 1px solid #34798e; border-radius: 6px; padding: 0 10px; min-height: 23px; }}
    QPushButton#statDetailBack:hover {{ border-color: #63cce4; }}
    QComboBox#statDetailCombo {{ min-height: 22px; max-height: 25px; background: {inner}; color: {main}; border: 1px solid {border}; border-radius: 6px; padding: 0 6px; }}
    QComboBox#statDetailCombo:hover, QComboBox#statDetailCombo:focus {{ border-color: #63cce4; }}
    QComboBox#statDetailCombo QAbstractItemView {{ background: {bg}; color: {main}; border: 1px solid {border}; selection-background-color: {'#d3e8f0' if claro else '#205063'}; selection-color: {main}; outline: 0; }}
    QPushButton#statDetailFocusR6 {{ background: {'#d3e8f0' if claro else '#18394b'}; color: {main}; border: 1px solid {border}; border-radius: 5px; padding: 0 7px; min-height: 19px; font-size: 11px; }}
    QPushButton#statDetailFocusR6:hover, QPushButton#statDetailFocusR6:checked {{ border-color: #63cce4; }}
    '''
    # Local stylesheet, sem tocar no estilo compartilhado do Vighna.
    pagina.setStyleSheet(qss)
    if isinstance(pagina.layout(), QBoxLayout):
        pagina.layout().setSpacing(5)
    QTimer.singleShot(0, lambda: _instalar_navegacao_larga(pagina))
    # Idempotent rearrangement of existing summary labels; no callbacks replaced.
    specs={'Tópicos':('layers','#63cce4'),'Revisões':('refresh','#63cce4'),
           'Questões':('list','#63cce4'),'Acerto acumulado':('target','#adf9dd'),
           'Atrasadas':('clock','#efa59b'),'Hoje':('calendar','#f1d69b')}
    for frame in pagina.findChildren(QFrame,'statsTopIndicator'):
        label=frame.findChild(QLabel,'miniStatLabel'); icon=frame.findChild(QLabel,'statsTopIndicatorIcon')
        if label is None or icon is None: continue
        kind,color=specs.get(label.text(),('list','#63cce4'))
        icon.setPixmap(_icone(kind,'#28657c' if claro else color,18)); icon.setFixedSize(20,20)
        if not frame.property('statsM2IconRow'):
            layout=frame.layout(); layout.removeWidget(icon); layout.removeWidget(label)
            row=QHBoxLayout(); row.setSpacing(3); row.addWidget(label,1); row.addWidget(icon)
            layout.insertLayout(0,row); layout.setContentsMargins(11,6,11,6); layout.setSpacing(2)
            frame.setProperty('statsM2IconRow',True)
        frame.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred)
    tabs=pagina.findChild(QTabWidget,'statisticsTabs')
    if tabs is not None:
        tabs.tabBar().setExpanding(True); tabs.tabBar().setUsesScrollButtons(True)
        tabs.tabBar().setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        tabs.tabBar().setElideMode(Qt.ElideNone)


# VighnaStatistics M3 A — camada de apresentação; não consulta nem escreve dados.
def _m3a_date(value):
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def _m3a_week_model(snapshot, today):
    """Transpõe as semanas oficiais sem recalcular regularidade ou metas."""
    now = _m3a_date(today)
    first = _m3a_date(snapshot.get('first_activity_date'))
    target = int(snapshot.get('target_days_per_week') or 0)
    result = []
    for week in list(snapshot.get('weeks') or [])[-8:]:
        start, end = _m3a_date(week.get('start')), _m3a_date(week.get('end'))
        dates = list(week.get('days') or [])
        states = []
        for index in range(7):
            item = dates[index] if index < len(dates) else None
            date = _m3a_date(item.get('date')) if item is not None else None
            if item is None or date is None:
                state = 'unknown'
            elif item.get('future') or (now and date > now):
                state = 'future'
            elif not week.get('observed') or (first and date < first):
                state = 'unobserved'
            elif item.get('active'):
                state = 'active'
            elif now and date == now:
                state = 'today'
            else:
                state = 'inactive'
            states.append((state, date, bool(now and date == now)))
        active = int(week.get('active_days') or 0) if week.get('observed') else None
        meta = ('Off' if target <= 0 else '—' if active is None else f'{active}/{target}')
        result.append(dict(start=start, end=end, current=bool(week.get('current')), states=states,
                           active=active, meta=meta, met=bool(target > 0 and active is not None and week.get('target_met'))))
    return result


def _m3a_distribution(snapshot):
    """Usa a quantidade oficial por dia; escala comum, sem inventar frequência."""
    items = list(snapshot.get('weekday_distribution') or [])
    return [(str(item.get('label') or '—'), max(0, int(item.get('active_days') or 0))) for item in items][:7]


def _m3a_extrema(dist):
    """Resumo de contagens, respeita empates e ausência de amostra."""
    if not dist or len(dist) != 7 or not any(n > 0 for _, n in dist):
        return (('—', 'Sem atividade registrada'), ('—', 'Sem atividade registrada'))
    labels = {'Seg':'Segunda-feira','Ter':'Terça-feira','Qua':'Quarta-feira','Qui':'Quinta-feira','Sex':'Sexta-feira','Sáb':'Sábado','Dom':'Domingo'}
    result = []
    for extreme in (max(n for _,n in dist), min(n for _,n in dist)):
        names = [label for label,n in dist if n == extreme]
        title = labels.get(names[0], names[0]) if len(names) == 1 else ', '.join(names)
        result.append((title, f'{extreme} dia(s) registrado(s)' + (' · empate' if len(names) > 1 else '')))
    return tuple(result)


def _m3a_icon_pixmap(kind, color, size=16):
    if kind not in ('flame', 'trophy', 'gear', 'pulse'):
        return _icone(kind, color, size)
    pix=QPixmap(size*2,size*2); pix.fill(Qt.transparent)
    p=QPainter(pix)
    try:
        p.setRenderHint(QPainter.Antialiasing); p.scale(size*2/24,size*2/24)
        pen=QPen(QColor(color),1.6); pen.setCapStyle(Qt.RoundCap); pen.setJoinStyle(Qt.RoundJoin); p.setPen(pen); p.setBrush(Qt.NoBrush)
        def line(*pts):
            path=QPainterPath(QPointF(*pts[0]))
            for x,y in pts[1:]: path.lineTo(x,y)
            p.drawPath(path)
        if kind=='flame':
            path=QPainterPath(QPointF(12,2)); path.cubicTo(19,8,21,12,19,17); path.cubicTo(17,24,5,23,4,16); path.cubicTo(3,11,7,8,9,6); path.cubicTo(8,12,13,12,12,2); p.drawPath(path)
        elif kind=='trophy':
            line((7,3),(17,3),(17,10),(15,14),(12,15),(9,14),(7,10),(7,3)); line((7,5),(3,5),(3,9),(7,12)); line((17,5),(21,5),(21,9),(17,12)); line((12,15),(12,20)); line((7,21),(17,21))
        elif kind=='pulse':
            line((2,12),(7,12),(10,5),(14,19),(17,12),(22,12))
        else:
            pts=[]
            for i in range(24):
                a=2*math.pi*i/24; r=9.5 if i%3 in (0,1) else 7.3
                pts.append((12+r*math.cos(a),12+r*math.sin(a)))
            line(*pts,pts[0]); p.drawEllipse(QPointF(12,12),3.0,3.0)
    finally: p.end()
    pix.setDevicePixelRatio(2); return pix


class _RegularidadeMinimalistaM3A(QWidget):
    def __init__(self, parent, on_goal, light=False):
        super().__init__(parent)
        self.setObjectName('regM3ARoot')
        self._m3a_light = bool(light)
        self._m3a_palette = dict(bg='#f8fbff', panel='#eef5fa', line='#b9cfde', text='#19394e', muted='#4f6b82', cyan='#17647b', jade='#1d6558', gold='#785b20', track='#d5e3ec', active='#79bba8', inactive='#bbcbd7', future='#e8f0f5', unobserved='#e8f0f5') if light else dict(bg='#091421',panel='#102536',line='#304b60',text='#e7f1ff',muted='#a1b6ca',cyan='#63cce4',jade='#adf9dd',gold='#f1d69b',track='#294555',active='#459c86',inactive='#304859',future='#102536',unobserved='#102536')
        c=self._m3a_palette
        self.setStyleSheet(f'''
        QWidget#regM3ARoot {{ background: {c['bg']}; border: none; }}
        QFrame#regM3APanel {{ background: {c['panel']}; border: 1px solid {c['line']}; border-radius: 10px; }}
        QLabel#regM3ATitle {{ color: {c['text']}; font-size: 18px; font-weight: 700; background: transparent; border: none; }}
        QLabel#regM3AHead {{ color: {c['text']}; font-size: 13px; font-weight: 700; background: transparent; border: none; }}
        QLabel#regM3ASub {{ color: {c['muted']}; font-size: 11px; background: transparent; border: none; }}
        QLabel#regM3AValue {{ color: {c['cyan']}; font-size: 28px; font-weight: 700; background: transparent; border: none; }}
        QLabel#regM3AValue[tone="jade"] {{ color: {c['jade']}; }}
        QLabel#regM3AValue[tone="gold"] {{ color: {c['gold']}; }}
        QLabel#regM3AValue[tone="neutral"] {{ color: {c['text']}; }}
        QLabel#regM3AMini {{ color: {c['text']}; font-size: 18px; font-weight: 700; background: transparent; border: none; }}
        QLabel#regM3AMini[tone="jade"] {{ color: {c['jade']}; }}
        QLabel#regM3AMini[tone="gold"] {{ color: {c['gold']}; }}
        QLabel#regM3AMini[tone="cyan"] {{ color: {c['cyan']}; }}
        QFrame#regM3ADivider {{ background: {c['line']}; border: none; }}
        QPushButton#regM3AGoal {{ background: {c['panel']}; color: {c['text']}; border: 1px solid {c['line']}; border-radius: 6px; padding: 4px 12px; min-height: 24px; }}
        QPushButton#regM3AGoal:hover, QPushButton#regM3AGoal:focus {{ border-color: {c['cyan']}; }}
        QProgressBar#regM3ABar, QProgressBar#regM3ADistBar {{ background: {c['track']}; border: none; border-radius: 3px; }}
        QProgressBar#regM3ABar::chunk {{ background: {c['jade']}; border-radius: 3px; }}
        QProgressBar#regM3ADistBar::chunk {{ background: {c['cyan']}; border-radius: 3px; }}
        QProgressBar#regM3ADistBar[peak="true"]::chunk {{ background: {c['jade']}; }}
        ''')
        root=QVBoxLayout(self); root.setContentsMargins(3,3,3,3); root.setSpacing(6)
        header=QHBoxLayout(); header.setSpacing(9)
        intro=QVBoxLayout(); intro.setSpacing(1)
        intro.addWidget(self._m3a_label(self,'Regularidade','regM3ATitle'))
        intro.addWidget(self._m3a_label(self,'Consistência e frequência dos estudos · Todos os perfis','regM3ASub'))
        header.addLayout(intro,1)
        from PySide6.QtGui import QIcon
        goal=QPushButton('Ajustar meta semanal',self); goal.setObjectName('regM3AGoal'); goal.setIcon(QIcon(_m3a_icon_pixmap('gear',c['cyan']))); goal.clicked.connect(on_goal); header.addWidget(goal)
        root.addLayout(header)
        panel,kpis=self._m3a_panel(self,horizontal=True)
        self._m3a_kpis=[]
        for i,(title,tone) in enumerate((('Sequência atual','jade'),('Melhor sequência','gold'),('Últimos 30 dias','neutral'),('Regularidade','jade'))):
            if i: kpis.addWidget(self._m3a_divider(panel))
            col=QVBoxLayout(); col.setSpacing(1)
            headline=QHBoxLayout(); headline.setSpacing(4); headline.addWidget(self._m3a_label(panel,title,'regM3ASub')); headline.addStretch(1)
            icon=self._m3a_label(panel,'','regM3ASub'); icon.setPixmap(_m3a_icon_pixmap(('flame','trophy','calendar','pulse')[i],c[tone if tone!='neutral' else 'cyan'])); icon.setFixedSize(18,18); headline.addWidget(icon); col.addLayout(headline)
            value=self._m3a_label(panel,'—','regM3AValue'); value.setProperty('tone',tone); col.addWidget(value)
            detail=self._m3a_label(panel,'—','regM3ASub',wrap=True); col.addWidget(detail)
            kpis.addLayout(col,1); self._m3a_kpis.append((value,detail))
        root.addWidget(panel)
        panel,week=self._m3a_panel(self)
        row=QHBoxLayout(); row.addWidget(self._m3a_label(panel,'Esta semana','regM3AHead')); row.addStretch(1)
        self._m3a_week_date=self._m3a_label(panel,'—','regM3ASub'); row.addWidget(self._m3a_week_date); week.addLayout(row)
        row=QHBoxLayout(); row.setSpacing(8)
        days=QGridLayout(); days.setSpacing(3); self._m3a_current=[]
        for i,name in enumerate(('Seg','Ter','Qua','Qui','Sex','Sáb','Dom')):
            cell=self._m3a_label(panel,name,'regM3ADay'); cell.setAlignment(Qt.AlignCenter); cell.setMinimumHeight(36); cell.setTextFormat(Qt.RichText)
            days.addWidget(cell,0,i); days.setColumnStretch(i,1); self._m3a_current.append(cell)
        row.addLayout(days,5); row.addWidget(self._m3a_divider(panel))
        meta=QVBoxLayout(); meta.setSpacing(2)
        self._m3a_meta=self._m3a_label(panel,'—','regM3AMini',wrap=True); self._m3a_meta.setProperty('tone','jade'); meta.addWidget(self._m3a_meta)
        self._m3a_progress=QProgressBar(panel); self._m3a_progress.setObjectName('regM3ABar'); self._m3a_progress.setRange(0,100); self._m3a_progress.setTextVisible(False); self._m3a_progress.setFixedHeight(6); meta.addWidget(self._m3a_progress); row.addLayout(meta,3)
        self._m3a_rhythm=[]
        for title,tone in (('Dias por semana','cyan'),('Ante janela anterior','jade'),('Maior intervalo','gold')):
            row.addWidget(self._m3a_divider(panel)); col=QVBoxLayout(); col.setSpacing(1)
            value=self._m3a_label(panel,'—','regM3AMini'); value.setProperty('tone',tone); col.addWidget(value); col.addWidget(self._m3a_label(panel,title,'regM3ASub',wrap=True)); row.addLayout(col,2); self._m3a_rhythm.append(value)
        week.addLayout(row)
        self._m3a_rhythm_note=self._m3a_label(panel,'','regM3ASub',wrap=True); week.addWidget(self._m3a_rhythm_note)
        root.addWidget(panel)
        lower=QHBoxLayout(); lower.setSpacing(6)
        self._m3a_lower=lower
        panel,matrix=self._m3a_panel(self)
        head=QHBoxLayout(); head.addWidget(self._m3a_label(panel,'Constância acadêmica','regM3AHead')); head.addStretch(1); head.addWidget(self._m3a_label(panel,'Últimas 8 semanas','regM3ASub')); matrix.addLayout(head)
        grid=QGridLayout(); grid.setHorizontalSpacing(4); grid.setVerticalSpacing(3)
        self._m3a_weeks=[]
        for j,name in enumerate(('Seg','Ter','Qua','Qui','Sex','Sáb','Dom')):
            grid.addWidget(self._m3a_label(panel,name,'regM3ASub'),j+1,0)
        grid.addWidget(self._m3a_label(panel,'Ativos','regM3ASub'),8,0); grid.addWidget(self._m3a_label(panel,'Meta','regM3ASub'),9,0)
        for i in range(8):
            date=self._m3a_label(panel,'—','regM3ASub'); date.setAlignment(Qt.AlignCenter); grid.addWidget(date,0,i+1)
            cells=[]
            for j in range(7):
                cell=self._m3a_label(panel,'','regM3ADay'); cell.setAlignment(Qt.AlignCenter); cell.setMinimumHeight(16); cell.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed); grid.addWidget(cell,j+1,i+1); cells.append(cell)
            active=self._m3a_label(panel,'—','regM3ASub'); active.setAlignment(Qt.AlignCenter); grid.addWidget(active,8,i+1)
            goal_text=self._m3a_label(panel,'—','regM3ASub'); goal_text.setAlignment(Qt.AlignCenter); grid.addWidget(goal_text,9,i+1)
            grid.setColumnStretch(i+1,1); self._m3a_weeks.append((date,cells,active,goal_text))
        matrix.addLayout(grid)
        legend=QHBoxLayout(); legend.setSpacing(5)
        for state,label in (('active','Ativo'),('inactive','Sem atividade'),('today','Hoje'),('future','Futuro'),('unobserved','Não observado')):
            chip=self._m3a_label(panel,'','regM3ADay'); chip.setFixedSize(10,10); self._m3a_state(chip,state,None,state=='today'); legend.addWidget(chip); legend.addWidget(self._m3a_label(panel,label,'regM3ASub'))
        legend.addStretch(1); matrix.addLayout(legend); lower.addWidget(panel,5)
        panel,dist=self._m3a_panel(self)
        dist.setSpacing(5)
        heading=QHBoxLayout(); heading.addWidget(self._m3a_label(panel,'Distribuição dos dias ativos','regM3AHead')); heading.addStretch(1); icon=self._m3a_label(panel,'','regM3ASub'); icon.setPixmap(_m3a_icon_pixmap('chart',c['cyan'])); heading.addWidget(icon); dist.addLayout(heading)
        self._m3a_dist=[]
        for _ in range(7):
            line=QHBoxLayout(); line.setSpacing(7); name=self._m3a_label(panel,'—','regM3ASub'); name.setMinimumWidth(55); line.addWidget(name)
            bar=QProgressBar(panel); bar.setObjectName('regM3ADistBar'); bar.setFixedHeight(8); bar.setTextVisible(False); bar.setRange(0,1); line.addWidget(bar,1)
            count=self._m3a_label(panel,'—','regM3ASub'); count.setMinimumWidth(24); count.setAlignment(Qt.AlignRight|Qt.AlignVCenter); line.addWidget(count); dist.addLayout(line); self._m3a_dist.append((name,bar,count))
        dist.addStretch(1)
        separator=QFrame(panel); separator.setObjectName('regM3ADivider'); separator.setFixedHeight(1); dist.addWidget(separator)
        summary=QHBoxLayout(); summary.setSpacing(8); self._m3a_extrema_labels=[]
        for i,title in enumerate(('Mais dias ativos','Menos dias ativos')):
            if i: summary.addWidget(self._m3a_divider(panel))
            col=QVBoxLayout(); col.setSpacing(1); col.addWidget(self._m3a_label(panel,title,'regM3ASub'))
            value=self._m3a_label(panel,'—','regM3AHead',wrap=True); value.setStyleSheet(f"color: {c['jade' if i==0 else 'text']}; background: transparent; border: none; font-size: 13px; font-weight: 700;"); col.addWidget(value)
            detail=self._m3a_label(panel,'—','regM3ASub',wrap=True); col.addWidget(detail); summary.addLayout(col,1); self._m3a_extrema_labels.append((value,detail))
        dist.addLayout(summary)
        dist.addWidget(self._m3a_label(panel,'Contagens no histórico · escala: maior valor observado.','regM3ASub',wrap=True)); lower.addWidget(panel,3)
        root.addLayout(lower,1)
        self._m3a_base=self._m3a_label(self,'—','regM3ASub',wrap=True); root.addWidget(self._m3a_base)
        # O escopo metodológico integra o rodapé, sem duplicar linhas fixas.

    def resizeEvent(self, event):
        super().resizeEvent(event)
        lower=getattr(self,'_m3a_lower',None)
        if lower is not None:
            direction=QBoxLayout.LeftToRight if self.width()>=850 else QBoxLayout.TopToBottom
            if lower.direction()!=direction: lower.setDirection(direction)

    def _m3a_label(self,parent,text,name,wrap=False):
        label=QLabel(str(text),parent); label.setObjectName(name); label.setWordWrap(wrap); return label

    def _m3a_panel(self,parent,horizontal=False):
        panel=QFrame(parent); panel.setObjectName('regM3APanel'); layout=QHBoxLayout(panel) if horizontal else QVBoxLayout(panel); layout.setContentsMargins(10,6,10,6); layout.setSpacing(4); return panel,layout

    def _m3a_divider(self,parent):
        line=QFrame(parent); line.setObjectName('regM3ADivider'); line.setFixedWidth(1); line.setSizePolicy(QSizePolicy.Fixed,QSizePolicy.Expanding); return line

    def _m3a_state(self,label,state,date,is_today=False):
        c=self._m3a_palette; bg=c.get(state,c['unobserved']); edge=c['gold'] if is_today or state=='today' else (c['line'] if state in ('unknown','unobserved','future') else bg)
        if state=='future': edge=c['line']
        if state in ('unknown','unobserved'): edge=c['muted']
        fg=c['gold'] if state=='today' else '#082721' if state=='active' else c['muted']
        label.setStyleSheet(f'QLabel {{ background: {bg}; color: {fg}; border: 1px solid {edge}; border-radius: 4px; font-size: 11px; }}')
        names=dict(active='Atividade válida',inactive='Sem atividade',today='Hoje, em andamento',future='Dia futuro',unobserved='Não observado',unknown='Sem dados')
        label.setAccessibleName((date.strftime('%d/%m/%Y')+' · ' if date else '')+names[state]+(' · Hoje' if is_today and state!='today' else ''))

    def atualizar_regularidade_m3a(self,owner,snapshot,today):
        # Os textos oficiais são mantidos, inclusive base provisória ou meta desativada.
        for (value,detail),stem in zip(self._m3a_kpis,('sequencia','melhor','30dias','indice')):
            value.setText(getattr(owner,'regularidade_'+stem).text()); detail.setText(getattr(owner,'regularidade_'+stem+'_detalhe').text())
        weeks=_m3a_week_model(snapshot,today); current=next((w for w in weeks if w['current']),None)
        self._m3a_week_date.setText(f"{current['start']:%d/%m} – {current['end']:%d/%m}" if current and current['start'] and current['end'] else '—')
        for i,cell in enumerate(self._m3a_current):
            state,date,is_today=current['states'][i] if current else ('unknown',None,False)
            cell.setText(('Seg','Ter','Qua','Qui','Sex','Sáb','Dom')[i]+(f'<br><b>{date.day:02}</b>' if date else '')); self._m3a_state(cell,state,date,is_today)
        self._m3a_meta.setText(owner.regularidade_semana_texto.text().replace('Esta semana: ','',1))
        target=int(snapshot.get('target_days_per_week') or 0); self._m3a_progress.setVisible(target>0)
        if target>0: self._m3a_progress.setValue(owner.regularidade_semana_barra.value())
        pace=snapshot.get('pace_days_per_week_4w'); previous=snapshot.get('previous_pace_days_per_week_4w'); delta=snapshot.get('pace_delta')
        self._m3a_rhythm[0].setText(f'{float(pace):.1f}'.replace('.',',') if pace is not None else '—')
        self._m3a_rhythm[1].setText(f'{float(delta or 0):+.1f}'.replace('.',',') if pace is not None and previous is not None else '—')
        self._m3a_rhythm[2].setText(f"{int(snapshot.get('longest_gap_days') or 0)} dias")
        gap=int(snapshot.get('current_full_gap_days') or 0)
        note='Ritmo de 4 semanas: base curta (mínimo de 7 dias observados).' if pace is None else ''
        if gap>0: note+=(' · ' if note else '')+f'Intervalo atual completo: {gap} dia(s).'
        self._m3a_rhythm_note.setText(note); self._m3a_rhythm_note.setVisible(bool(note))
        for i,(date_label,cells,active_label,goal_label) in enumerate(self._m3a_weeks):
            # Se houver menos de oito semanas, alinha a série à direita, sem inventar dias.
            idx=i-(8-len(weeks)); w=weeks[idx] if 0<=idx<len(weeks) else None
            date_label.setText(w['start'].strftime('%d/%m') if w and w['start'] else '—')
            date_label.setStyleSheet(f"color: {self._m3a_palette['cyan' if w and w['current'] else 'muted']}; background: transparent; border: none; font-size: 11px; font-weight: {'700' if w and w['current'] else '400'};")
            for j,cell in enumerate(cells):
                state,date,is_today=w['states'][j] if w else ('unknown',None,False)
                self._m3a_state(cell,state,date,is_today)
            active_label.setText(str(w['active']) if w and w['active'] is not None else '—'); goal_label.setText(w['meta'] if w else '—')
            goal_label.setStyleSheet(f"color: {self._m3a_palette['jade' if w and w['met'] else 'muted']}; background: transparent; border: none; font-size: 11px;")
        dist=_m3a_distribution(snapshot); maximum=max([1]+[n for _,n in dist])
        for i,(name,bar,count) in enumerate(self._m3a_dist):
            label,n=dist[i] if i<len(dist) else ('—',None)
            name.setText(label); count.setText(str(n) if n is not None else '—'); bar.setRange(0,maximum); bar.setValue(n or 0); bar.setProperty('peak',bool(n and n==maximum)); bar.style().unpolish(bar); bar.style().polish(bar)
        for (value,detail),(title,note) in zip(self._m3a_extrema_labels,_m3a_extrema(dist)):
            value.setText(title); detail.setText(note)
        self._m3a_base.setText(owner.regularidade_base.text()+' · Hábito global: respostas, revisões e sessões de foco válidas. Não altera domínio nem Fila Inteligente.')


def _m3a_log_failure():
    try:
        import tempfile, traceback
        from pathlib import Path
        with (Path(tempfile.gettempdir())/'VighnaStatistics_M3A.log').open('a',encoding='utf-8') as log:
            log.write(datetime.now().isoformat()+'\n'+traceback.format_exc()+'\n')
    except Exception:
        pass


def instalar_regularidade_m3a(owner, aba, original_scroll, on_goal):
    # Nova página irmã; sem reparenting dos widgets existentes e sem alterar consultas.
    new_scroll=None
    owner._regularidade_m3a_view=None
    owner._regularidade_m3a_scroll=None
    try:
        if any(hasattr(QWidget,n) for n in ('_m3a_light','_m3a_palette','_m3a_kpis','_m3a_week_date','_m3a_current','_m3a_meta','_m3a_progress','_m3a_rhythm','_m3a_rhythm_note','_m3a_lower','_m3a_weeks','_m3a_dist','_m3a_base','_m3a_extrema_labels')):
            raise RuntimeError('Conflito de atributo Qt na Regularidade M3A')
        new_scroll=QScrollArea(aba); new_scroll.setObjectName('regM3AScroll'); new_scroll.setFrameShape(QFrame.NoFrame); new_scroll.setWidgetResizable(True)
        new_scroll.setStyleSheet('QScrollArea#regM3AScroll { background: transparent; border: none; }')
        view=_RegularidadeMinimalistaM3A(new_scroll, on_goal, _tema_visual_estatisticas(getattr(owner,'tema_atual','futurista'))=='claro')
        new_scroll.setWidget(view); aba.layout().addWidget(new_scroll,1); new_scroll.hide()
        owner._regularidade_m3a_view=view; owner._regularidade_m3a_scroll=new_scroll
    except Exception:
        _m3a_log_failure()
        if new_scroll is not None: new_scroll.hide(); new_scroll.deleteLater()
        original_scroll.show()


def atualizar_regularidade_m3a(owner, snapshot, today):
    view=getattr(owner,'_regularidade_m3a_view',None); scroll=getattr(owner,'_regularidade_m3a_scroll',None)
    if view is None or scroll is None: return
    try:
        view.atualizar_regularidade_m3a(owner,snapshot,today)
        scroll.show(); owner.regularidade_scroll.hide()
    except Exception:
        _m3a_log_failure(); scroll.hide(); owner.regularidade_scroll.show()

# VighnaStatistics M3 B — apresentação exclusiva de Conquistas.
def _m3b_num(value):
    return int(value or 0)


def _m3b_fmt(value):
    return f'{_m3b_num(value):,}'.replace(',', '.')


def _m3b_pct(value):
    return max(0.0, min(100.0, float(value or 0)))


def _m3b_model(snapshot):
    marks = list(snapshot.get('achievements') or [])
    pending = [m for m in marks if not m.get('earned')]
    pending.sort(key=lambda m: (-float(m.get('progress_rate') or 0), float(m.get('target') or 0)))
    breakdown = [(str(k), _m3b_num(v)) for k,v in (snapshot.get('breakdown') or {}).items()]
    xp = _m3b_num(snapshot.get('total_xp'))
    required = int(snapshot.get('level_required_xp') or 250)
    progress = _m3b_num(snapshot.get('level_progress_xp'))
    return dict(level=int(snapshot.get('level') or 1), xp=xp, required=required, progress=progress,
                rate=_m3b_pct(snapshot.get('level_progress_rate')), remaining=max(0,required-progress),
                earned=_m3b_num(snapshot.get('achievements_earned')), total=_m3b_num(snapshot.get('achievements_total')),
                recovered=_m3b_num(snapshot.get('recovered_questions')), count=_m3b_num(snapshot.get('events_count')),
                marks=marks, next_mark=pending[0] if pending else None, breakdown=breakdown,
                events=list(snapshot.get('recent_events') or []))


def _m3b_filtered(marks, state, category):
    return [m for m in marks if (state=='all' or bool(m.get('earned')) == (state=='earned'))
            and (category is None or str(m.get('category') or '—') == category)]


class _M3BLevelBadge(QWidget):
    def __init__(self,parent,palette):
        super().__init__(parent)
        self._m3b_level=1; self._m3b_colors=palette
        self.setFixedSize(132,124)
        self.setAccessibleName('Nível de experiência')
    def set_level(self,level):
        self._m3b_level=level; self.setAccessibleName(f'Nível {level}'); self.update()
    def paintEvent(self,event):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            c=self._m3b_colors; cx=self.width()/2; cy=self.height()/2; radius=min(cx,cy)*.96
            for scale,color,fill in ((1.0,c['line'],False),(.91,c['gold'],True),(.80,c['gold_dim'],False)):
                poly=QPolygonF([QPointF(cx+radius*scale*math.cos(math.radians(-90+i*60)),cy+radius*scale*math.sin(math.radians(-90+i*60))) for i in range(6)])
                if fill:
                    metal=QLinearGradient(cx-radius,cy-radius,cx+radius,cy+radius)
                    metal.setColorAt(0,QColor(c['gold'])); metal.setColorAt(.43,QColor(c['gold_dim'])); metal.setColorAt(.72,QColor(c['gold'])); metal.setColorAt(1,QColor(c['gold_dim']))
                    p.setPen(QPen(QBrush(metal),1.8,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
                else:
                    pen=QPen(QColor(color),.8)
                    if scale==1.0: pen.setStyle(Qt.DotLine)
                    p.setPen(pen)
                if fill:
                    g=QRadialGradient(QPointF(cx,cy),radius); g.setColorAt(0,QColor(c['gold_bg'])); g.setColorAt(1,QColor(c['panel'])); p.setBrush(QBrush(g))
                else: p.setBrush(Qt.NoBrush)
                p.drawPolygon(poly)
            p.setBrush(Qt.NoBrush); subtle=QColor(c['gold_dim']); subtle.setAlpha(95); p.setPen(QPen(subtle,.7))
            for sign in (-1,1):
                p.drawLine(QPointF(cx-19,cy+sign*34),QPointF(cx,cy+sign*45)); p.drawLine(QPointF(cx,cy+sign*45),QPointF(cx+19,cy+sign*34))
            p.setPen(Qt.NoPen); p.setBrush(QColor(c['gold']))
            for sign in (-1,1): p.drawEllipse(QPointF(cx,cy+sign*radius*.91),2.0,2.0)
            p.setPen(QColor(c['gold'])); f=QFont(self.font()); f.setPixelSize(10); f.setBold(True); p.setFont(f)
            p.drawText(QRectF(0,cy-28,self.width(),15),Qt.AlignCenter,'NÍVEL')
            f.setPixelSize(39 if len(str(self._m3b_level))<=3 else 25); p.setFont(f)
            p.drawText(QRectF(0,cy-12,self.width(),46),Qt.AlignCenter,str(self._m3b_level))
        finally: p.end()


class _M3BComposition(QWidget):
    def __init__(self,parent,palette):
        super().__init__(parent); self._m3b_parts=[]; self._m3b_track=palette['track']; self.setFixedHeight(10)
    def set_parts(self,parts):
        self._m3b_parts=list(parts); self.update()
    def paintEvent(self,event):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing); rect=QRectF(self.rect()); clip=QPainterPath(); clip.addRoundedRect(rect,5,5); p.setClipPath(clip)
            p.fillRect(rect,QColor(self._m3b_track)); total=sum(max(0,v) for v,c in self._m3b_parts); x=0.0
            if total:
                for v,c in self._m3b_parts:
                    w=rect.width()*max(0,v)/total; p.fillRect(QRectF(x,0,w,rect.height()),QColor(c)); x+=w
        finally: p.end()


class _M3BR1Glyph(QWidget):
    """Small native marker: hexagonal milestones, linear event timeline, or flag."""
    def __init__(self,parent,palette,mode,earned=False,first=False,last=False,event_kind='info'):
        super().__init__(parent)
        self._m3br1_palette=palette; self._m3br1_mode=mode; self._m3br1_earned=earned; self._m3br1_first=first; self._m3br1_last=last; self._m4a_event_kind=event_kind
        self.setFixedSize(28,28) if mode!='flag' else self.setFixedSize(40,40)
        self.setAccessibleName('Conquistada' if mode=='hex' and earned else 'Pendente' if mode=='hex' else 'Marco' if mode=='flag' else 'Evento de XP')
    def paintEvent(self,event):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing); c=self._m3br1_palette; x=self.width()/2; y=self.height()/2
            if self._m3br1_mode=='event':
                p.setPen(QPen(QColor(c['line']),1));
                if not self._m3br1_first: p.drawLine(QPointF(x,0),QPointF(x,y))
                if not self._m3br1_last: p.drawLine(QPointF(x,y),QPointF(x,self.height()))
                kind,tone=self._m4a_event_kind if isinstance(self._m4a_event_kind,tuple) else ('info','cyan'); p.setPen(Qt.NoPen); p.setBrush(QColor(c['panel'])); p.drawEllipse(QPointF(x,y),9,9); p.drawPixmap(QPointF(x-8,y-8),_m3a_icon_pixmap(kind,c[tone],16))
            elif self._m3br1_mode=='flag':
                p.setPen(QPen(QColor(c['gold_dim']),1)); p.setBrush(QColor(c['gold_bg'])); p.drawRoundedRect(QRectF(1,1,self.width()-2,self.height()-2),6,6)
                p.setPen(QPen(QColor(c['gold']),1.7)); p.setBrush(Qt.NoBrush); path=QPainterPath(); path.moveTo(x-8,y+11); path.lineTo(x-8,y-11); path.lineTo(x+10,y-11); path.lineTo(x+6,y-4); path.lineTo(x+10,y+2); path.lineTo(x-8,y+2); p.drawPath(path)
            else:
                active=self._m3br1_earned; ink=c['jade'] if active else c['muted']; p.setPen(QPen(QColor(ink),1)); p.setBrush(QColor(c['earned_row'] if active else c['row']))
                p.drawPolygon(QPolygonF([QPointF(x+12*math.cos(math.radians(-90+i*60)),y+12*math.sin(math.radians(-90+i*60))) for i in range(6)]))
                p.setBrush(Qt.NoBrush); pen=QPen(QColor(ink),1.5); pen.setCapStyle(Qt.RoundCap); pen.setJoinStyle(Qt.RoundJoin); p.setPen(pen)
                path=QPainterPath()
                if active: path.moveTo(x-5,y); path.lineTo(x-1,y+4); path.lineTo(x+6,y-5)
                else: path.moveTo(x-4,y+2); path.lineTo(x,y-3); path.lineTo(x+4,y+2)
                p.drawPath(path)
        finally: p.end()


class _ConquistasMinimalistaM3B(QWidget):
    def __init__(self,parent,light=False):
        super().__init__(parent); self.setObjectName('achM3BRoot')
        self._m3b_data=None
        c=dict(bg='#f8fbff',panel='#eef5fa',line='#b9cfde',text='#19394e',muted='#4f6b82',cyan='#17647b',jade='#1d6558',gold='#785b20',gold_dim='#b6a477',gold_bg='#e6dcc2',track='#d5e3ec',lavender='#65568e',row='#e5eef4',earned_row='#e0f0e8') if light else dict(bg='#091421',panel='#102536',line='#304b60',text='#e7f1ff',muted='#a1b6ca',cyan='#63cce4',jade='#adf9dd',gold='#f1d69b',gold_dim='#716343',gold_bg='#443c2d',track='#294555',lavender='#9b9bd6',row='#0e202e',earned_row='#14302f')
        self._m3b_colors=c
        self.setStyleSheet(f'''
        QWidget#achM3BRoot {{ background: {c['bg']}; border: none; }}
        QFrame#achM3BPanel {{ background: {c['panel']}; border: 1px solid {c['line']}; border-radius: 9px; }}
        QFrame#achM3BNext {{ background: {c['panel']}; border: 1px solid {c['gold_dim']}; border-radius: 9px; }}
        QFrame#achM3BRow {{ background: {c['row']}; border: none; border-radius: 5px; }}
        QFrame#achM3BEarned {{ background: {c['earned_row']}; border: none; border-radius: 4px; }}
        QFrame#achM3BEvent {{ background: transparent; border: none; }}
        QFrame#achM3BDivider {{ background: {c['line']}; border: none; }}
        QLabel#achM3BTitle {{ color: {c['text']}; font-size: 18px; font-weight: 700; background: transparent; border: none; }}
        QLabel#achM3BHead {{ color: {c['text']}; font-size: 13px; font-weight: 700; background: transparent; border: none; }}
        QLabel#achM3BSub {{ color: {c['muted']}; font-size: 11px; background: transparent; border: none; }}
        QLabel#achM3BValue {{ color: {c['gold']}; font-size: 28px; font-weight: 700; background: transparent; border: none; }}
        QLabel#achM3BMini {{ color: {c['text']}; font-size: 20px; font-weight: 700; background: transparent; border: none; }}
        QLabel#achM3BRowText {{ color: {c['text']}; font-size: 12px; background: transparent; border: none; }}
        QProgressBar#achM3BProgress {{ background: {c['track']}; border: none; border-radius: 3px; }}
        QProgressBar#achM3BProgress::chunk {{ background: {c['gold']}; border-radius: 3px; }}
        QProgressBar#achM3BProgress[tone="jade"]::chunk {{ background: {c['jade']}; }}
        QProgressBar#achM3BProgress[tone="cyan"]::chunk {{ background: {c['cyan']}; }}
        QComboBox#achM3BFilter {{ background: {c['row']}; color: {c['text']}; border: 1px solid {c['line']}; border-radius: 4px; padding: 2px 24px 2px 8px; min-height: 20px; }}
        QComboBox#achM3BFilter::drop-down {{ subcontrol-origin: padding; subcontrol-position: top right; width: 20px; border-left: 1px solid {c['line']}; background: {c['track']}; border-top-right-radius: 4px; border-bottom-right-radius: 4px; }}
        QComboBox#achM3BFilter QAbstractItemView {{ background: {c['panel']}; color: {c['text']}; selection-background-color: {c['track']}; }}
        QScrollArea#achM3BList, QWidget#achM3BListBody {{ background: transparent; border: none; }}
        ''')
        root=QVBoxLayout(self); root.setContentsMargins(3,2,3,2); root.setSpacing(4)
        headline=QHBoxLayout(); headline.setSpacing(9); headline.addWidget(self._m3b_label(self,'Conquistas e jornada','Title')); headline.addWidget(self._m3b_label(self,'Experiência, progressão e marcos acadêmicos','Sub',wrap=True),1); root.addLayout(headline)
        top=QBoxLayout(QBoxLayout.LeftToRight); self._m3b_top=top; top.setSpacing(6)
        panel,body=self._m3b_panel(self,True); top.addWidget(panel, 65)
        self._m3b_badge=_M3BLevelBadge(panel,c); body.addWidget(self._m3b_badge,0,Qt.AlignVCenter)
        xp=QVBoxLayout(); xp.setSpacing(1)
        xp.addWidget(self._m3b_label(panel,'Experiência acumulada','Sub')); self._m3b_xp=self._m3b_label(panel,'—','Value'); xp.addWidget(self._m3b_xp)
        self._m3b_events_count=self._m3b_label(panel,'—','Sub'); xp.addWidget(self._m3b_events_count)
        self._m3b_level_text=self._m3b_label(panel,'—','RowText',wrap=True); xp.addWidget(self._m3b_level_text)
        self._m3b_level_bar=self._m3b_bar(panel,'gold'); xp.addWidget(self._m3b_level_bar)
        self._m3b_level_remaining=self._m3b_label(panel,'—','Sub'); xp.addWidget(self._m3b_level_remaining); body.addLayout(xp,3)
        body.addWidget(self._m3b_divider(panel)); metrics=QVBoxLayout(); metrics.setSpacing(1)
        metrics.addWidget(self._m3b_label(panel,'Conquistas desbloqueadas','Sub')); self._m3b_earned=self._m3b_label(panel,'—','Mini',c['jade']); metrics.addWidget(self._m3b_earned)
        self._m3b_earned_bar=self._m3b_bar(panel,'jade'); metrics.addWidget(self._m3b_earned_bar)
        self._m3br1_earned_caption=self._m3b_label(panel,'—','Sub'); metrics.addWidget(self._m3br1_earned_caption)
        metrics.addSpacing(1); metrics.addWidget(self._m3b_label(panel,'Erros recuperados','Sub')); self._m3b_recovered=self._m3b_label(panel,'—','Mini',c['cyan']); metrics.addWidget(self._m3b_recovered); body.addLayout(metrics,2)
        panel,col=self._m3b_panel(self,False,True); top.addWidget(panel,35)
        head=QHBoxLayout(); head.addWidget(self._m3b_label(panel,'Próximo marco','Head',c['gold'])); head.addStretch(); self._m3b_bonus=self._m3b_label(panel,'—','Mini',c['gold']); head.addWidget(self._m3b_bonus); col.addLayout(head)
        target_line=QHBoxLayout(); target_line.setSpacing(7); target_line.addWidget(_M3BR1Glyph(panel,c,'flag')); target_labels=QVBoxLayout(); target_labels.setSpacing(1)
        self._m3b_next_cat=self._m3b_label(panel,'—','Sub'); target_labels.addWidget(self._m3b_next_cat)
        self._m3b_next_title=self._m3b_label(panel,'—','Head',wrap=True); target_labels.addWidget(self._m3b_next_title); target_line.addLayout(target_labels,1); col.addLayout(target_line)
        col.addStretch(1); next_line=QHBoxLayout(); self._m3br1_next_rate=self._m3b_label(panel,'—','Value'); next_line.addWidget(self._m3br1_next_rate); next_line.addStretch(1); self._m3b_next_text=self._m3b_label(panel,'—','RowText',wrap=True); next_line.addWidget(self._m3b_next_text); col.addLayout(next_line)
        self._m3b_next_bar=self._m3b_bar(panel,'gold'); col.addWidget(self._m3b_next_bar); root.addLayout(top)
        panel,col=self._m3b_panel(self); comp_head=QHBoxLayout(); comp_head.addWidget(self._m3b_label(panel,'Composição da experiência','Head')); comp_head.addStretch(); self._m3br1_comp_total=self._m3b_label(panel,'—','Head',c['gold']); comp_head.addWidget(self._m3br1_comp_total); col.addLayout(comp_head)
        self._m3b_comp=_M3BComposition(panel,c); col.addWidget(self._m3b_comp)
        self._m3b_comp_grid=QGridLayout(); self._m3b_comp_grid.setSpacing(3); col.addLayout(self._m3b_comp_grid); root.addWidget(panel)
        self._m3b_lower=QBoxLayout(QBoxLayout.LeftToRight); self._m3b_lower.setSpacing(6)
        panel,col=self._m3b_panel(self); self._m3b_lower.addWidget(panel, 62)
        head=QHBoxLayout(); head.addWidget(self._m3b_label(panel,'Galeria de conquistas','Head')); head.addStretch(); self._m3b_mark_count=self._m3b_label(panel,'—','Sub'); head.addWidget(self._m3b_mark_count); col.addLayout(head)
        filters=QHBoxLayout(); self._m3b_state_filter=QComboBox(panel); self._m3b_state_filter.setObjectName('achM3BFilter'); self._m3b_state_filter.setAccessibleName('Filtrar estado das conquistas')
        for label,key in (('Todas','all'),('Conquistadas','earned'),('Pendentes','pending')): self._m3b_state_filter.addItem(label,key)
        self._m3b_cat_filter=QComboBox(panel); self._m3b_cat_filter.setObjectName('achM3BFilter'); self._m3b_cat_filter.setAccessibleName('Filtrar categoria das conquistas'); self._m3b_cat_filter.addItem('Todas as categorias',None)
        filters.addWidget(self._m3b_state_filter,1); filters.addWidget(self._m3b_cat_filter,1); col.addLayout(filters)
        self._m3b_marks_body,self._m3b_marks_layout=self._m3b_list(panel,col,'Lista de conquistas')
        panel,col=self._m3b_panel(self); self._m3b_lower.addWidget(panel,38)
        head=QHBoxLayout(); head.addWidget(self._m3b_label(panel,'Atividade recente','Head')); head.addStretch(); self._m3b_recent_count=self._m3b_label(panel,'—','Sub'); head.addWidget(self._m3b_recent_count); col.addLayout(head)
        self._m3b_events_body,self._m3b_events_layout=self._m3b_list(panel,col,'Eventos de XP recentes'); root.addLayout(self._m3b_lower,1)
        root.addWidget(self._m3b_label(self,'XP recompensa constância, revisões, recuperação, cobertura e consolidação. Acertos isolados não geram XP; a gamificação não altera a fila.','Sub',wrap=True))
        self._m3b_state_filter.currentIndexChanged.connect(self._m3b_filter_changed); self._m3b_cat_filter.currentIndexChanged.connect(self._m3b_filter_changed)

    def _m3b_label(self,parent,text,kind='Sub',color=None,wrap=False):
        label=QLabel(parent); label.setObjectName('achM3B'+kind); label.setTextFormat(Qt.PlainText); label.setText(str(text)); label.setWordWrap(wrap)
        if color: label.setStyleSheet(f'color: {color}; background: transparent; border: none;')
        return label
    def _m3b_panel(self,parent,horizontal=False,next_panel=False):
        panel=QFrame(parent); panel.setObjectName('achM3BNext' if next_panel else 'achM3BPanel'); layout=QHBoxLayout(panel) if horizontal else QVBoxLayout(panel); layout.setContentsMargins(10,4,10,4); layout.setSpacing(3); return panel,layout
    def _m3b_divider(self,parent):
        line=QFrame(parent); line.setObjectName('achM3BDivider'); line.setFixedWidth(1); line.setSizePolicy(QSizePolicy.Fixed,QSizePolicy.Expanding); return line
    def _m3b_bar(self,parent,tone):
        bar=QProgressBar(parent); bar.setObjectName('achM3BProgress'); bar.setProperty('tone',tone); bar.setRange(0,1000); bar.setTextVisible(False); bar.setFixedHeight(6); bar.setValue(0); return bar
    def _m3b_list(self,parent,col,name):
        scroll=QScrollArea(parent); scroll.setObjectName('achM3BList'); scroll.setAccessibleName(name); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.NoFrame); scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff); scroll.setMinimumHeight(112); scroll.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
        body=QWidget(scroll); body.setObjectName('achM3BListBody'); layout=QVBoxLayout(body); layout.setContentsMargins(0,0,3,0); layout.setSpacing(1); scroll.setWidget(body); col.addWidget(scroll,1); return body,layout
    @staticmethod
    def _m3b_clear(layout):
        while layout.count():
            item=layout.takeAt(0); widget=item.widget()
            if widget is not None: widget.hide(); widget.deleteLater()
    def _m3b_filter_changed(self,*args):
        try: self._m3b_render_marks()
        except Exception:
            scroll=self.parentWidget()
            while scroll is not None and not isinstance(scroll,QScrollArea): scroll=scroll.parentWidget()
            if scroll is not None:
                parent=scroll.parentWidget(); scroll.hide()
                if parent is not None:
                    for child in parent.findChildren(QScrollArea, options=Qt.FindDirectChildrenOnly):
                        if child is not scroll: child.show()

    def _m3b_render_marks(self,*args):
        if self._m3b_data is None: return
        try:
            c=self._m3b_colors; marks=self._m3b_data['marks']; filtered=_m3b_filtered(marks,self._m3b_state_filter.currentData(),self._m3b_cat_filter.currentData())
            self._m3b_mark_count.setText(f'{len(filtered)} de {len(marks)} · {self._m3b_data["earned"]} conquistadas')
            layout=self._m3b_marks_layout; body=self._m3b_marks_body; self._m3b_clear(layout)
            for m in filtered:
                earned=bool(m.get('earned')); row=QFrame(body); row.setObjectName('achM3BEarned' if earned else 'achM3BRow'); h=QHBoxLayout(row); h.setContentsMargins(5,0,5,0); h.setSpacing(6)
                h.addWidget(_M3BR1Glyph(row,c,'hex',earned))
                info=QVBoxLayout(); info.setSpacing(1); info.addWidget(self._m3b_label(row,m.get('title') or '—','RowText',wrap=True)); info.addWidget(self._m3b_label(row,str(m.get('category') or '—')+' · '+('Conquistada' if earned else 'Pendente'),'Sub')); h.addLayout(info,3)
                progress=QVBoxLayout(); progress.setSpacing(1); progress.addWidget(self._m3b_label(row,m.get('progress_text') or '—','Sub',wrap=True)); bar=self._m3b_bar(row,'jade' if earned else 'cyan'); bar.setValue(1000 if earned else round(_m3b_pct(m.get('progress_rate'))*10)); progress.addWidget(bar); h.addLayout(progress,2)
                bonus=self._m3b_label(row,f'+{_m3b_fmt(m.get("points"))} XP','RowText',c['jade'] if earned else c['gold']); bonus.setAlignment(Qt.AlignRight|Qt.AlignVCenter); bonus.setFixedWidth(max(78, max((bonus.fontMetrics().horizontalAdvance(f'+{_m3b_fmt(a.get("points"))} XP') for a in marks),default=0)+6)); h.addWidget(bonus); layout.addWidget(row)
            if not filtered: layout.addWidget(self._m3b_label(body,'Nenhum marco neste filtro.','Sub'))
            layout.addStretch()
        except Exception:
            _m3b_log_failure(); raise
    def atualizar_m3b(self,snapshot):
        d=_m3b_model(snapshot); self._m3b_data=d; c=self._m3b_colors
        self._m3b_badge.set_level(d['level']); self._m3b_xp.setText(_m3b_fmt(d['xp'])+' XP'); self._m3b_events_count.setText(_m3b_fmt(d['count'])+' eventos válidos')
        self._m3b_level_text.setText(f"Nível {d['level']+1} · {_m3b_fmt(d['progress'])}/{_m3b_fmt(d['required'])} XP · {d['rate']:g}%"); self._m3b_level_bar.setValue(round(d['rate']*10)); self._m3b_level_remaining.setText('Faltam '+_m3b_fmt(d['remaining'])+' XP')
        self._m3b_earned.setText(f"{d['earned']}/{d['total']}"); self._m3b_earned_bar.setValue(round(_m3b_pct(d['earned']*100/d['total'] if d['total'] else 0)*10)); self._m3b_recovered.setText(_m3b_fmt(d['recovered'])); self._m3br1_earned_caption.setText(f"{_m3b_pct(d['earned']*100/d['total']):.1f}% dos marcos".replace('.',',') if d['total'] else 'Sem marcos disponíveis')
        nxt=d['next_mark']; self._m3b_next_bar.setVisible(nxt is not None); self._m3br1_next_rate.setVisible(nxt is not None); self._m3br1_next_rate.setText(_m4a_pct_text(_m3b_pct(nxt.get('progress_rate'))) if nxt else '—')
        self._m3b_bonus.setText(f"+{_m3b_fmt(nxt.get('points'))} XP" if nxt else '—'); self._m3b_next_cat.setText(str(nxt.get('category') or '—') if nxt else 'Jornada')
        self._m3b_next_title.setText(str(nxt.get('title') or '—') if nxt else ('Todos os marcos conquistados' if d['marks'] else 'Nenhum marco disponível'))
        self._m3b_next_text.setText(_m4a_achievement_caption(nxt) if nxt else ''); self._m3b_next_bar.setValue(round(_m3b_pct(nxt.get('progress_rate') if nxt else 0)*10))
        self._m3br1_comp_total.setText(_m3b_fmt(d['xp'])+' XP'); self._m3b_clear(self._m3b_comp_grid); colors=[c['cyan'],c['jade'],c['lavender'],c['muted'],c['gold']]; denom=sum(max(0,v) for _,v in d['breakdown']); parts=[]
        for i,(name,value) in enumerate(d['breakdown']):
            color=colors[i%len(colors)]; parts.append((value,color)); parent=self._m3b_comp.parentWidget(); label=self._m3b_label(parent,name,'Sub',wrap=True); val=self._m3b_label(parent,f'{_m3b_fmt(value)} XP'+(f' · {value/denom*100:.1f}%'.replace('.',',') if denom else ''),'RowText',color); val.setStyleSheet(f'color: {color}; font-size: 14px; font-weight: 600; background: transparent; border: none;'); header=QWidget(parent); header.setStyleSheet('background: transparent; border: none;'); line=QHBoxLayout(header); line.setContentsMargins(0,0,0,0); line.setSpacing(4); icon=self._m3b_label(header,'','Sub'); icon.setPixmap(_m3a_icon_pixmap(('calendar','refresh','check','layers','trophy')[i%5],color,13)); icon.setFixedSize(15,15); line.addWidget(icon); line.addWidget(label,1); self._m3b_comp_grid.addWidget(header,(i//5)*2,i%5); self._m3b_comp_grid.addWidget(val,(i//5)*2+1,i%5); self._m3b_comp_grid.setColumnStretch(i%5,1)
        if not parts: self._m3b_comp_grid.addWidget(self._m3b_label(self._m3b_comp.parentWidget(),'Nenhum XP registrado ainda.','Sub'),0,0)
        self._m3b_comp.set_parts(parts)
        selected=self._m3b_cat_filter.currentData(); categories=list(dict.fromkeys(str(m.get('category') or '—') for m in d['marks'])); self._m3b_cat_filter.blockSignals(True)
        try:
            self._m3b_cat_filter.clear(); self._m3b_cat_filter.addItem('Todas as categorias',None)
            for cat in categories: self._m3b_cat_filter.addItem(cat,cat)
            self._m3b_cat_filter.setCurrentIndex(max(0,self._m3b_cat_filter.findData(selected)))
        finally: self._m3b_cat_filter.blockSignals(False)
        self._m3b_render_marks(); layout=self._m3b_events_layout; body=self._m3b_events_body; self._m3b_clear(layout); self._m3b_recent_count.setText(f"{len(d['events'])} eventos")
        for i,e in enumerate(d['events']):
            row=QFrame(body); row.setObjectName('achM3BEvent'); h=QHBoxLayout(row); h.setContentsMargins(0,0,5,0); h.setSpacing(5); h.addWidget(_M3BR1Glyph(row,c,'event',first=i==0,last=i==len(d['events'])-1,event_kind=_m4a_event_kind(e.get('title'))))
            raw=str(e.get('occurred_at') or '')[:10]; date=_m3a_date(raw); h.addWidget(self._m3b_label(row,date.strftime('%d/%m/%y') if date else raw or '—','Sub'))
            info=QVBoxLayout(); info.setSpacing(1); info.addWidget(self._m3b_label(row,e.get('title') or '—','RowText',wrap=True)); detail=str(e.get('detail') or '');
            if detail: info.addWidget(self._m3b_label(row,detail,'Sub',wrap=True))
            h.addLayout(info,1); h.addWidget(self._m3b_label(row,f'+{_m3b_fmt(e.get("points"))} XP','RowText',c['jade'])); layout.addWidget(row)
        if not d['events']: layout.addWidget(self._m3b_label(body,'Nenhum evento recente registrado.','Sub'))
        layout.addStretch()
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'_m3b_lower'):
            direction=QBoxLayout.LeftToRight if self.width()>=820 else QBoxLayout.TopToBottom
            if self._m3b_lower.direction()!=direction: self._m3b_lower.setDirection(direction)
            if self._m3b_top.direction()!=direction: self._m3b_top.setDirection(direction)


def _m3b_log_failure():
    try:
        import tempfile, traceback
        from pathlib import Path
        with (Path(tempfile.gettempdir())/'VighnaStatistics_M3B.log').open('a',encoding='utf-8') as log:
            log.write(datetime.now().isoformat()+'\n'+traceback.format_exc()+'\n')
    except Exception: pass


def atualizar_conquistas_m3b(owner,snapshot):
    original=getattr(owner,'gamificacao_scroll',None)
    if original is None: return
    view=getattr(owner,'_conquistas_m3b_view',None); scroll=getattr(owner,'_conquistas_m3b_scroll',None)
    try:
        if view is None or scroll is None:
            parent=original.parentWidget()
            if parent is None or parent.layout() is None: raise RuntimeError('Contêiner de Conquistas indisponível')
            # Nomes privados exclusivos; evita colisões como QWidget.metric().
            for name in ('_m3b_badge', '_m3b_bonus', '_m3b_cat_filter', '_m3b_colors', '_m3b_comp', '_m3b_comp_grid', '_m3b_data', '_m3b_earned', '_m3b_earned_bar', '_m3b_events_body', '_m3b_events_count', '_m3b_events_layout', '_m3b_level', '_m3b_level_bar', '_m3b_level_remaining', '_m3b_level_text', '_m3b_lower', '_m3b_mark_count', '_m3b_marks_body', '_m3b_marks_layout', '_m3b_next_bar', '_m3b_next_cat', '_m3b_next_text', '_m3b_next_title', '_m3b_parts', '_m3b_recent_count', '_m3b_recovered', '_m3b_state_filter', '_m3b_top', '_m3b_track', '_m3b_xp'):
                if hasattr(QWidget,name): raise RuntimeError('Atributo Qt conflitante: '+name)
            for cls in (_M3BLevelBadge,_M3BComposition,_M3BR1Glyph,_ConquistasMinimalistaM3B):
                for name in cls.__dict__:
                    if (name.startswith(('_m3b_','_m3br1_')) or name in ('set_level','set_parts','atualizar_m3b')) and hasattr(QWidget,name): raise RuntimeError('Atributo Qt conflitante: '+name)
            for name in ('_m3br1_palette','_m3br1_mode','_m3br1_earned','_m3br1_first','_m3br1_last','_m3br1_earned_caption','_m3br1_next_rate','_m3br1_comp_total','_m4a_event_kind'):
                if hasattr(QWidget,name): raise RuntimeError('Atributo Qt conflitante: '+name)
            scroll=QScrollArea(parent); scroll.setObjectName('achM3BScroll'); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.NoFrame); scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff); scroll.hide()
            view=_ConquistasMinimalistaM3B(scroll,_tema_visual_estatisticas(getattr(owner,'tema_atual','futurista'))=='claro')
            scroll.setWidget(view); parent.layout().addWidget(scroll,1)
            owner._conquistas_m3b_view=view; owner._conquistas_m3b_scroll=scroll
        view.atualizar_m3b(snapshot)
        scroll.show(); original.hide()
    except Exception:
        _m3b_log_failure()
        if scroll is not None:
            scroll.hide()
            if getattr(owner,'_conquistas_m3b_scroll',None) is not scroll: scroll.deleteLater()
        original.show()

# VighnaStatistics M4 A — apresentação comparativa de Disciplinas.
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QLineEdit
import unicodedata as _m4a_unicode


def _m4a_key(value):
    return ''.join(c for c in _m4a_unicode.normalize('NFKD', str(value).casefold()) if not _m4a_unicode.combining(c))


def _m4a_model(rows):
    result=[]
    for row in rows:
        name,t,r,p,q,a,h=row[:7]
        p=None if p is None else float(p)
        if p is not None and (not math.isfinite(p) or not 0<=p<=100): p=None
        result.append(dict(name=str(name),topics=int(t),reviews=int(r),pct=p,questions=int(q),late=int(a),today=int(h)))
    return result


def _m4a_summary(rows):
    valid=[d for d in rows if d['pct'] is not None]
    high=max((d['pct'] for d in valid),default=None); low=min((d['pct'] for d in valid),default=None)
    return dict(high=high,low=low,best=[d for d in valid if d['pct']==high],worst=[d for d in valid if d['pct']==low],missing=[d for d in rows if d['pct'] is None],questions=sum(d['questions'] for d in rows),late=sum(d['late'] for d in rows),today=sum(d['today'] for d in rows))


def _m4a_filter(rows,query,order):
    selected=[d for d in rows if _m4a_key(query.strip()) in _m4a_key(d['name'])]
    def key(d):
        name=_m4a_key(d['name']); p=d['pct']
        if order=='high': return (p is None,-p if p is not None else 0,name)
        if order=='low': return (p is None,p if p is not None else 0,name)
        if order=='questions': return (-d['questions'],name)
        if order=='reviews': return (-d['reviews'],name)
        if order=='pending': return (-d['late'],-d['today'],name)
        return (name,)
    return sorted(selected,key=key)


def _m4a_pct_text(value):
    return '—' if value is None else f'{value:.1f}%'.replace('.',',')


def _m4a_number(value):
    return f'{value:,}'.replace(',','.')


def _m4ar1_table_height(row_count, header_height, row_height, frame_width):
    # Eight visible rows in the normal viewport; scrolling remains available for larger profiles.
    return header_height + max(3, min(8, row_count))*row_height + 2*frame_width + 2


def _m4ar1_search_icon(color):
    from PySide6.QtGui import QIcon
    pix=QPixmap(28,28); pix.fill(Qt.transparent); p=QPainter(pix)
    try:
        p.setRenderHint(QPainter.Antialiasing); p.setPen(QPen(QColor(color),2,Qt.SolidLine,Qt.RoundCap))
        p.setBrush(Qt.NoBrush); p.drawEllipse(QRectF(4,4,14,14)); p.drawLine(QPointF(16,16),QPointF(23,23))
    finally: p.end()
    pix.setDevicePixelRatio(2); return QIcon(pix)


def _m4ar2_legend_position(index, count):
    # Column-major, two balanced columns; no records are hidden.
    split=max(1,(count+1)//2)
    return index%split,index//split


class _M4AR2OrderCombo(QComboBox):
    """Native combo interaction, explicit arrow independent of theme QSS."""
    def __init__(self,parent,color):
        super().__init__(parent); self._m4ar2_arrow_color=color

    def paintEvent(self,event):
        super().paintEvent(event)
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(self._m4ar2_arrow_color),1.5,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            x=self.width()-11; y=self.height()/2
            p.drawLine(QPointF(x-4,y-2),QPointF(x,y+2))
            p.drawLine(QPointF(x,y+2),QPointF(x+4,y-2))
        finally: p.end()


class _DisciplinasM4A(QWidget):
    def __init__(self,parent,light=False):
        super().__init__(parent); self.setObjectName('m4aRoot'); self._m4a_rows=[]; self._m4a_summary_data={}
        c=dict(bg='#f8fbff',panel='#eef5fa',line='#b9cfde',text='#19394e',muted='#4f6b82',cyan='#17647b',jade='#1d6558',gold='#785b20',coral='#a04141',track='#d5e3ec',row='#e5eef4',header='#dbe8f0',hover='#dbe8f0',notice='#e5eef4',palette=['#17647b','#1d6558','#69638d','#785b20','#4f6b82','#597582','#a04141']) if light else dict(bg='#091421',panel='#102331',line='#294452',text='#dceaf3',muted='#b0c2d0',cyan='#5eabc0',jade='#a8e9d6',gold='#e5c88e',coral='#efa59b',track='#243d4b',row='#102331',header='#142b3a',hover='#193747',notice='#0e202d',palette=['#5eabc0','#83c9b6','#9b9bbf','#d1b681','#94aabb','#78919d','#ce9690'])
        self._m4a_colors=c
        self.setStyleSheet(f'''QWidget#m4aRoot {{background:{c['bg']};border:none;}}
        QFrame#m4aPanel {{background:{c['panel']};border:1px solid {c['line']};border-radius:9px;}}
        QLabel#m4aTitle {{color:{c['text']};font-size:20px;font-weight:700;background:transparent;border:none;}}
        QLabel#m4aHead {{color:{c['text']};font-size:14px;font-weight:700;background:transparent;border:none;}}
        QLabel#m4aSub {{color:{c['muted']};font-size:11px;background:transparent;border:none;}}
        QLabel#m4aValue {{font-size:23px;font-weight:700;background:transparent;border:none;}}
        QLabel#m4aTotal {{font-size:22px;font-weight:700;color:{c['text']};background:transparent;border:none;}}
        QFrame#m4aNotice {{background:{c['notice']};border:none;border-radius:5px;}}
        QFrame#m4aLine {{background:{c['line']};border:none;}}
        QTableWidget#m4aTable {{background:{c['panel']};alternate-background-color:{c['panel']};color:{c['text']};border:none;selection-background-color:{c['hover']};selection-color:{c['text']};font-size:13px;}}
        QTableWidget#m4aTable::item {{border:0;border-bottom:1px solid {c['line']};padding-left:4px;padding-right:4px;}}
        QTableWidget#m4aTable::item:hover {{background:{c['hover']};}}
        QTableWidget#m4aTable QHeaderView::section {{background:{c['panel']};color:{c['muted']};padding:4px;border:none;border-bottom:1px solid {c['line']};font-size:12px;}}
        QLineEdit#m4aSearch,QComboBox#m4aOrder {{background:{c['row']};color:{c['text']};border:1px solid {c['line']};border-radius:5px;padding:3px 8px;min-height:20px;}}
        QComboBox#m4aOrder::drop-down {{subcontrol-origin:padding;subcontrol-position:top right;width:20px;border-left:1px solid {c['line']};background:{c['track']};border-top-right-radius:4px;border-bottom-right-radius:4px;}}
        QComboBox#m4aOrder {{padding-right:24px;}}
        QComboBox#m4aOrder::down-arrow {{image:none;width:0px;height:0px;}}
        QComboBox#m4aOrder QAbstractItemView {{background:{c['panel']};color:{c['text']};selection-background-color:{c['header']};}}
        ''')
        root=QVBoxLayout(self); root.setContentsMargins(3,2,3,2); root.setSpacing(4)
        head=QHBoxLayout(); head.addWidget(self._m4a_label(self,'Desempenho acumulado por disciplina','Title')); head.addStretch(1); self._m4a_count=self._m4a_label(self,'—','Sub',c['muted']); head.addWidget(self._m4a_count); root.addLayout(head)
        panel,col=self._m4a_panel(self); h=QHBoxLayout(); h.addWidget(self._m4a_label(panel,'Comparativo das disciplinas','Head')); h.addStretch(); self._m4a_search=QLineEdit(panel); self._m4a_search.setObjectName('m4aSearch'); self._m4a_search.setPlaceholderText('Buscar disciplina…'); self._m4a_search.setAccessibleName('Buscar disciplina'); self._m4a_search.setMaximumWidth(230); self._m4a_search.addAction(_m4ar1_search_icon(c['muted']),QLineEdit.LeadingPosition); h.addWidget(self._m4a_search); self._m4a_order=_M4AR2OrderCombo(panel,c['muted']); self._m4a_order.setObjectName('m4aOrder'); self._m4a_order.setAccessibleName('Ordenar disciplinas')
        for label,key in (('Nome','name'),('Maior desempenho','high'),('Menor desempenho','low'),('Mais questões','questions'),('Mais revisões','reviews'),('Pendências','pending')): self._m4a_order.addItem(label,key)
        _m4b_style_combo(self._m4a_order,c)
        h.addWidget(self._m4a_order); col.addLayout(h)
        table=QTableWidget(panel); self._m4a_table=table; table.setObjectName('m4aTable'); table.setColumnCount(7); table.setHorizontalHeaderLabels(['Disciplina','Tópicos','Revisões','Desempenho','Tentativas','Atrasadas','Hoje']); table.verticalHeader().hide(); table.verticalHeader().setMinimumSectionSize(22); table.verticalHeader().setDefaultSectionSize(26); table.setAlternatingRowColors(False); table.setMouseTracking(True); table.setShowGrid(False); table.setEditTriggers(QAbstractItemView.NoEditTriggers); table.setSelectionBehavior(QAbstractItemView.SelectRows); table.setSelectionMode(QAbstractItemView.SingleSelection); table.setMinimumHeight(130); table.setVerticalScrollMode(QAbstractItemView.ScrollPerItem); table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        header=table.horizontalHeader(); header.setFixedHeight(26); table.horizontalHeaderItem(0).setTextAlignment(Qt.AlignLeft|Qt.AlignVCenter); header.setSectionResizeMode(0,QHeaderView.Stretch); header.setSectionResizeMode(3,QHeaderView.Stretch)
        for i,w in ((1,70),(2,76),(4,90),(5,84),(6,62)): header.setSectionResizeMode(i,QHeaderView.Fixed); table.setColumnWidth(i,w)
        header.setMinimumSectionSize(55); col.addWidget(table,1); root.addWidget(panel,2)
        lower=QBoxLayout(QBoxLayout.LeftToRight); self._m4a_lower=lower; lower.setSpacing(4)
        panel,col=self._m4a_panel(self); h=QHBoxLayout(); h.addWidget(self._m4a_label(panel,'Distribuição das questões respondidas','Head')); h.addStretch(); self._m4a_total=self._m4a_label(panel,'—','Total'); h.addWidget(self._m4a_total); col.addLayout(h); self._m4a_comp=_M3BComposition(panel,c); col.addWidget(self._m4a_comp)
        col.setAlignment(Qt.AlignTop); self._m4a_legend_body,self._m4a_legend=self._m4ar2_body(panel,col,True); col.addWidget(self._m4a_label(panel,'Volume de respostas, não tempo de estudo ou cobertura.','Sub',wrap=True)); lower.addWidget(panel,62)
        panel,col=self._m4a_panel(self); h=QHBoxLayout(); h.addWidget(self._m4a_label(panel,'Disciplinas sem desempenho','Head')); h.addStretch(); h.addWidget(self._m4a_label(panel,'Base acadêmica')); col.addLayout(h); col.setAlignment(Qt.AlignTop); self._m4a_attention_body,self._m4a_attention=self._m4ar2_body(panel,col,False); lower.addWidget(panel,38); root.addLayout(lower,1)
        root.addWidget(self._m4a_label(self,'Perfil ativo · acumulado · pendências de tópicos, não agenda de capítulos. Desempenho observado não equivale ao domínio.','Sub',wrap=True))
        self._m4a_search.textChanged.connect(self._m4a_refresh_table); self._m4a_order.currentIndexChanged.connect(self._m4a_refresh_table)

    def _m4a_label(self,parent,text,kind='Sub',color=None,wrap=False):
        label=QLabel(parent); label.setObjectName('m4a'+kind); label.setTextFormat(Qt.PlainText); label.setText(str(text)); label.setWordWrap(wrap)
        if color: label.setStyleSheet(f'color:{color};background:transparent;border:none;')
        return label

    def _m4a_panel(self,parent,horizontal=False):
        panel=QFrame(parent); panel.setObjectName('m4aPanel'); layout=QHBoxLayout(panel) if horizontal else QVBoxLayout(panel); layout.setContentsMargins(10,5,10,5); layout.setSpacing(3); return panel,layout

    def _m4ar2_body(self,parent,layout,grid):
        # Let the real layout size hints determine height. A single outer scroll
        # area handles large profiles and small windows, never clipping these rows.
        body=QWidget(parent); body.setStyleSheet('background:transparent;border:none;')
        body.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred)
        lay=QGridLayout(body) if grid else QVBoxLayout(body)
        lay.setContentsMargins(0,0,0,0); lay.setSpacing(4); lay.setAlignment(Qt.AlignTop)
        if grid:
            lay.setColumnStretch(0,1); lay.setColumnStretch(1,1); lay.setHorizontalSpacing(16); lay.setVerticalSpacing(4)
        layout.addWidget(body); return body,lay

    def _m4a_refresh_table(self,*args):
        c=self._m4a_colors; table=self._m4a_table; rows=_m4a_filter(self._m4a_rows,self._m4a_search.text(),self._m4a_order.currentData()); s=self._m4a_summary_data
        self._m4a_count.setText(f'{len(rows)} de {len(self._m4a_rows)} disciplinas'); table.setUpdatesEnabled(False)
        try:
            table.setRowCount(0); table.setRowCount(len(rows))
            for i,d in enumerate(rows):
                vals=(d['name'],_m4a_number(d['topics']),_m4a_number(d['reviews']),_m4a_pct_text(d['pct']),_m4a_number(d['questions']),_m4a_number(d['late']),_m4a_number(d['today']))
                for j,value in enumerate(vals):
                    # Only the cell widget paints the performance text. Keep the value in data roles.
                    item=QTableWidgetItem('' if j==3 else value)
                    item.setTextAlignment(Qt.AlignVCenter|(Qt.AlignLeft if j==0 else Qt.AlignRight if j==4 else Qt.AlignCenter))
                    if j==3:
                        item.setData(Qt.UserRole,d['pct']); item.setData(Qt.AccessibleTextRole,value)
                    if j in (1,2,4,5,6) and value=='0': item.setForeground(QColor(c['muted']))
                    if (j==5 and d['late']) or (j==6 and d['today']):
                        item.setForeground(QColor(c['coral'] if j==5 else c['gold'])); font=item.font(); font.setBold(True); item.setFont(font)
                    table.setItem(i,j,item)
                p=d['pct']; color=c['jade'] if p is not None and p==s.get('high') else c['gold'] if p is not None and p==s.get('low') else c['cyan']; cell=QWidget(table); cell.setStyleSheet('background:transparent;border:none;'); line=QHBoxLayout(cell); line.setContentsMargins(6,0,6,0); line.setSpacing(7)
                if p is not None:
                    bar=QProgressBar(cell); bar.setRange(0,1000); bar.setValue(round(p*10)); bar.setTextVisible(False); bar.setFixedHeight(5); bar.setStyleSheet(f'QProgressBar {{background:{c["track"]};border:none;border-radius:2px;}} QProgressBar::chunk {{background:{color};border-radius:2px;}}'); line.addWidget(bar,5); line.addStretch(1)
                else: line.addStretch(1)
                tone=c['muted'] if p is None else c['text'] if color==c['cyan'] else color; txt=self._m4a_label(cell,_m4a_pct_text(p),'Sub',tone); txt.setMinimumWidth(58); txt.setAlignment(Qt.AlignRight|Qt.AlignVCenter); txt.setStyleSheet(f'color:{tone};font-size:13px;font-weight:700;background:transparent;border:none;'); line.addWidget(txt); cell.setAccessibleName('Desempenho: '+_m4a_pct_text(p)); table.setCellWidget(i,3,cell); table.setRowHeight(i,26)
            table.setMinimumHeight(_m4ar1_table_height(len(rows),table.horizontalHeader().height(),table.verticalHeader().defaultSectionSize(),table.frameWidth()))
        finally: table.setUpdatesEnabled(True)

    def atualizar_m4a(self,rows):
        self._m4a_rows=_m4a_model(rows); s=_m4a_summary(self._m4a_rows); self._m4a_summary_data=s; c=self._m4a_colors
        self._m4a_refresh_table(); self._m4a_total.setText(_m4a_number(s['questions'])); _ConquistasMinimalistaM3B._m3b_clear(self._m4a_legend); _ConquistasMinimalistaM3B._m3b_clear(self._m4a_attention)
        palette=c['palette']; parts=[]
        for i,d in enumerate(sorted(self._m4a_rows,key=lambda d:(-d['questions'],_m4a_key(d['name'])))):
            color=palette[i%len(palette)] if d['questions'] else c['muted']; parts.append((d['questions'],color)); pct=d['questions']/s['questions']*100 if s['questions'] else None
            entry=QWidget(self._m4a_legend_body); entry.setMinimumHeight(22); h=QHBoxLayout(entry); h.setContentsMargins(0,0,0,0); h.setSpacing(6)
            swatch=QFrame(entry); swatch.setFixedSize(8,8); swatch.setStyleSheet(f'background:{color};border:none;border-radius:2px;'); h.addWidget(swatch,0,Qt.AlignVCenter)
            name=self._m4a_label(entry,d['name'],'Sub',c['text'],True); name.setStyleSheet(f'color:{c["text"]};font-size:12px;background:transparent;border:none;'); name.setMinimumWidth(0); name.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred); h.addWidget(name,1)
            count=self._m4a_label(entry,_m4a_number(d['questions']),'Sub',c['text']); count.setStyleSheet(f'color:{c["text"]};font-size:14px;font-weight:700;background:transparent;border:none;'); count.setMinimumWidth(50); count.setAlignment(Qt.AlignRight|Qt.AlignVCenter); h.addWidget(count)
            share=self._m4a_label(entry,_m4a_pct_text(pct),'Sub',c['muted']); share.setMinimumWidth(43); share.setAlignment(Qt.AlignRight|Qt.AlignVCenter); h.addWidget(share)
            row,column=_m4ar2_legend_position(i,len(self._m4a_rows)); self._m4a_legend.addWidget(entry,row,column)
        self._m4a_comp.set_parts(parts)
        if not self._m4a_rows: self._m4a_legend.addWidget(self._m4a_label(self._m4a_legend_body,'Nenhuma disciplina registrada.'),0,0)
        notices=[]
        for d in self._m4a_rows:
            if d['pct'] is None: notices.append((2,d['name'],'Sem desempenho registrado',c['muted'],None))
        for i,(kind,name,detail,color,count) in enumerate(sorted(notices)):
            entry=QFrame(self._m4a_attention_body); entry.setObjectName('m4aNotice'); entry.setMinimumHeight(36); h=QHBoxLayout(entry); h.setContentsMargins(5,3,7,3); h.setSpacing(7)
            marker=QFrame(entry); marker.setFixedWidth(3); marker.setMinimumHeight(25); marker.setSizePolicy(QSizePolicy.Fixed,QSizePolicy.Expanding); marker.setStyleSheet(f'background:{color};border:none;border-radius:1px;'); h.addWidget(marker)
            icon=self._m4a_label(entry,''); icon.setPixmap(_icone(('clock','calendar','layers')[kind],color,17)); icon.setFixedWidth(20); h.addWidget(icon)
            text=QVBoxLayout(); text.setContentsMargins(0,0,0,0); text.setSpacing(0); name_label=self._m4a_label(entry,name,'Sub',c['text'],True); name_label.setStyleSheet(f'color:{c["text"]};font-size:12px;font-weight:600;background:transparent;border:none;'); text.addWidget(name_label); text.addWidget(self._m4a_label(entry,detail,'Sub',c['muted'],True)); h.addLayout(text,1)
            amount=self._m4a_label(entry,'—' if count is None else _m4a_number(count),'Head',color); amount.setStyleSheet(f'color:{color};font-size:19px;font-weight:700;background:transparent;border:none;'); amount.setMinimumWidth(33); amount.setAlignment(Qt.AlignRight|Qt.AlignVCenter); h.addWidget(amount)
            self._m4a_attention.addWidget(entry)
        if not notices: self._m4a_attention.addWidget(self._m4a_label(self._m4a_attention_body,'Todas as disciplinas têm desempenho registrado.','Sub',wrap=True))
        # Keep rows contiguous with their heading, with spare space below.
        self._m4a_legend.invalidate(); self._m4a_attention.invalidate()
        self._m4a_legend_body.updateGeometry(); self._m4a_attention_body.updateGeometry(); self.updateGeometry()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'_m4a_lower'):
            direction=QBoxLayout.LeftToRight if self.width()>=800 else QBoxLayout.TopToBottom
            if self._m4a_lower.direction()!=direction: self._m4a_lower.setDirection(direction)


def atualizar_disciplinas_m4a(owner,rows):
    table=getattr(owner,'tabela_estat_disciplinas',None)
    if table is None: return
    parent=table.parentWidget(); layout=parent.layout() if parent is not None else None
    if layout is None: return
    view=getattr(owner,'_disciplinas_m4a_view',None); scroll=getattr(owner,'_disciplinas_m4a_scroll',None); originals=getattr(owner,'_disciplinas_m4a_originals',None)
    try:
        if view is None or scroll is None:
            # Only widgets already belonging to the original tab; never reparent them.
            def widgets(lay):
                for i in range(lay.count()):
                    item=lay.itemAt(i)
                    if item.widget() is not None: yield item.widget()
                    elif item.layout() is not None: yield from widgets(item.layout())
            originals=[(w,w.isHidden()) for w in widgets(layout)]
            owner._disciplinas_m4ar1_original_geometry=(layout.contentsMargins(),layout.spacing())
            for name in _DisciplinasM4A.__dict__:
                if (name.startswith(('_m4a_','_m4ar2_')) or name=='atualizar_m4a') and hasattr(QWidget,name): raise RuntimeError('Atributo Qt conflitante: '+name)
            if hasattr(QComboBox,'_m4ar2_arrow_color'): raise RuntimeError('Atributo Qt conflitante: _m4ar2_arrow_color')
            for name in ('_m4a_rows','_m4a_summary_data','_m4a_colors','_m4a_count','_m4a_search','_m4a_order','_m4a_table','_m4a_lower','_m4a_total','_m4a_comp','_m4a_legend_body','_m4a_legend','_m4a_attention_body','_m4a_attention'):
                if hasattr(QWidget,name): raise RuntimeError('Atributo Qt conflitante: '+name)
            scroll=QScrollArea(parent); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.NoFrame); scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded); scroll.hide()
            view=_DisciplinasM4A(scroll,_tema_visual_estatisticas(getattr(owner,'tema_atual','futurista'))=='claro'); scroll.setWidget(view); layout.addWidget(scroll,1)
            owner._disciplinas_m4a_view=view; owner._disciplinas_m4a_scroll=scroll; owner._disciplinas_m4a_originals=originals
        view.atualizar_m4a(rows)
        for w,_ in originals: w.hide()
        layout.setContentsMargins(0,0,0,0); layout.setSpacing(0)
        view.show(); scroll.show()
    except Exception:
        if scroll is not None:
            scroll.hide()
            if getattr(owner,'_disciplinas_m4a_scroll',None) is not scroll: scroll.deleteLater()
        for w,hidden in originals or []: w.setVisible(not hidden)
        geometry=getattr(owner,'_disciplinas_m4ar1_original_geometry',None)
        if geometry is not None: layout.setContentsMargins(geometry[0]); layout.setSpacing(geometry[1])
        try:
            import tempfile,traceback
            from pathlib import Path
            with (Path(tempfile.gettempdir())/'VighnaStatistics_M4AR3.log').open('a',encoding='utf-8') as log: log.write(datetime.now().isoformat()+'\n'+traceback.format_exc()+'\n')
        except Exception: pass


def _m4a_achievement_caption(mark):
    raw=str(mark.get('progress_text') or '—')
    if _m4a_key(mark.get('category',''))=='cobertura' and '/' in raw:
        # Use the unit and target as explicitly supplied by the original motor.
        target=raw.rsplit('/',1)[1].strip()
        if target.endswith('%') and target[:-1].strip().replace(',','.').replace('.','',1).isdigit():
            return 'Meta: '+target
    return raw


def _m4a_event_kind(title):
    text=_m4a_key(title or '')
    if 'revis' in text: return 'refresh','jade'
    if 'recuper' in text: return 'check','lavender'
    if 'consolid' in text: return 'layers','muted'
    if 'marco' in text or 'conquista' in text: return 'trophy','gold'
    if 'estudo' in text: return 'calendar','cyan'
    return 'info','muted'


# M4 B — Mapa de domínio: apresentação sobre as tabelas e filtros originais.
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QListView, QStyledItemDelegate, QStyleOptionViewItem, QStyle


def _m4b_palette(light):
    return dict(bg='#f8fbff',panel='#eef5fa',line='#b9cfde',text='#19394e',muted='#4f6b82',cyan='#17647b',jade='#1d6558',gold='#785b20',coral='#a04141',track='#d5e3ec',hover='#dbe8f0') if light else dict(bg='#091421',panel='#102331',line='#294452',text='#dceaf3',muted='#b0c2d0',cyan='#5eabc0',jade='#a8e9d6',gold='#e5c88e',coral='#efa59b',track='#243d4b',hover='#1c3c4c')


class _M4BPopupDelegate(QStyledItemDelegate):
    def __init__(self, combo, colors, parent):
        super().__init__(parent); self._m4b_combo=combo; self._m4b_c=colors

    def paint(self,painter,option,index):
        super().paint(painter,option,index)
        if index.row()!=self._m4b_combo.currentIndex(): return
        painter.save()
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor(self._m4b_c['jade']),1.6,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            x=option.rect.right()-11; y=option.rect.center().y()
            painter.drawLine(QPointF(x-4,y),QPointF(x-1,y+3)); painter.drawLine(QPointF(x-1,y+3),QPointF(x+5,y-3))
        finally: painter.restore()


class _M4BPopupView(QListView):
    def __init__(self,combo,colors):
        super().__init__(combo); self._m4b_combo=combo; self._m4b_c=colors
        self.setFrameShape(QFrame.NoFrame); self.setMouseTracking(True); self.setUniformItemSizes(True)
        self.setItemDelegate(_M4BPopupDelegate(combo,colors,self))
        c=colors
        self.setStyleSheet(f'''QListView {{background:{c['panel']};color:{c['text']};border:none;outline:0;padding:2px;}}
            QListView::item {{min-height:25px;padding:2px 23px 2px 8px;border-radius:3px;}}
            QListView::item:selected {{background:{c['hover']};color:{c['jade']};}}
            QListView::item:hover:!selected {{background:{c['track']};color:{c['text']};}}''')
        self._m4b_apply_palette(self); self._m4b_apply_palette(self.viewport())

    def _m4b_apply_palette(self,widget):
        c=self._m4b_c; pal=widget.palette()
        for role,key in ((QPalette.Window,'panel'),(QPalette.Base,'panel'),(QPalette.AlternateBase,'panel'),(QPalette.Button,'panel'),(QPalette.WindowText,'text'),(QPalette.Text,'text'),(QPalette.ButtonText,'text'),(QPalette.Highlight,'hover'),(QPalette.HighlightedText,'jade'),(QPalette.Light,'line'),(QPalette.Dark,'line'),(QPalette.Mid,'line'),(QPalette.Shadow,'line')):
            pal.setColor(role,QColor(c[key]))
        widget.setPalette(pal)

    def _m4b_popup_surface(self):
        # Scope to the combo popup, never to the application window.
        popup=self.window(); c=self._m4b_c
        if popup is not None and popup is not self and popup is not self._m4b_combo.window() and popup.windowType()==Qt.Popup:
            if popup.objectName()!='m4bPopupSurface':
                popup.setObjectName('m4bPopupSurface'); self._m4b_apply_palette(popup)
                popup.setAutoFillBackground(True)
                popup.setStyleSheet(f'''QWidget#m4bPopupSurface {{background:{c['panel']};border:1px solid {c['line']};border-radius:5px;}}
                    QWidget#m4bPopupSurface QFrame {{background:{c['panel']};border:none;}}
                    QWidget#m4bPopupSurface QScrollBar:vertical {{background:{c['panel']};width:9px;margin:0;}}
                    QWidget#m4bPopupSurface QScrollBar::handle:vertical {{background:{c['track']};min-height:20px;border-radius:3px;}}
                    QWidget#m4bPopupSurface QScrollBar::add-line:vertical,QWidget#m4bPopupSurface QScrollBar::sub-line:vertical {{height:0;}}''')

    def showEvent(self,event):
        self._m4b_popup_surface(); super().showEvent(event)


def _m4b_style_combo(combo,c):
    # QComboBox retains its model, values, native keyboard/mouse interaction and signals.
    combo.setView(_M4BPopupView(combo,c)); combo.setMaxVisibleItems(12)
    combo.view()._m4b_popup_surface()


def _m4b_parse_score(value):
    import re
    match=re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*/\s*100(?:\s*·\s*(?:prov\.|provisório))?\s*',str(value))
    if not match: return None
    try: n=float(match.group(1).replace(',','.'))
    except (TypeError,ValueError,OverflowError): return None
    return n if 0<=n<=100 else None


class _M4BDomainDelegate(QStyledItemDelegate):
    """Score drawn once; original item data and double click stay intact."""
    def __init__(self,colors,parent):
        super().__init__(parent); self._m4b_c=colors

    def paint(self,painter,option,index):
        opt=QStyleOptionViewItem(option); self.initStyleOption(opt,index)
        value=opt.text; score=_m4b_parse_score(value)
        if score is None or opt.rect.height()<27 or opt.rect.width()<85:
            super().paint(painter,option,index); return
        c=self._m4b_c; color=c['gold'] if 'prov' in value else c['cyan']
        # Original semantic text color remains visible; neutral bar does not invent a domain band.
        selected=bool(opt.state & QStyle.State_Selected)
        foreground=opt.palette.color(QPalette.HighlightedText if selected else QPalette.Text)
        opt.text=''; style=opt.widget.style() if opt.widget is not None else self.parent().style()
        style.drawControl(QStyle.CE_ItemViewItem,opt,painter,opt.widget)
        painter.save()
        try:
            painter.setRenderHint(QPainter.Antialiasing); painter.setPen(foreground); painter.setFont(opt.font)
            rect=QRectF(opt.rect).adjusted(8,1,-8,-8)
            text=opt.fontMetrics.elidedText(value,Qt.ElideRight,max(1,int(rect.width())))
            painter.drawText(rect,Qt.AlignCenter,text)
            track=QRectF(rect.left(),opt.rect.bottom()-6,rect.width(),4)
            painter.setPen(Qt.NoPen); painter.setBrush(QColor(c['track'])); painter.drawRoundedRect(track,2,2)
            if score>0:
                painter.setBrush(QColor(color)); painter.drawRoundedRect(QRectF(track.x(),track.y(),track.width()*score/100,track.height()),2,2)
        finally: painter.restore()


def instalar_mapa_dominio_m4b(owner,aba):
    """Restyle and reorganize the original controls, without recomputing any metric."""
    root=aba.layout(); c=_m4b_palette(_tema_visual_estatisticas(getattr(owner,'tema_atual','futurista'))=='claro')
    disc=owner.tabela_mapa_disciplinas; topics=owner.tabela_mapa_dominio
    filters=(owner.mapa_busca,owner.mapa_filtro_disciplina,owner.mapa_filtro_evidencia,owner.mapa_filtro_estado,owner.mapa_filtro_dominio,owner.mapa_filtro_consolidacao,owner.mapa_ordenacao)
    disc_card=disc.parentWidget(); filter_card=filters[0].parentWidget(); note=owner.mapa_dominio_nota
    # Validate the reference structure before changing any parent/layout.
    originals=[root.itemAt(i).widget() for i in range(root.count())]
    moving=(disc_card,filter_card,note,topics)
    if len(set(moving))!=4 or any(w not in originals for w in moving): raise RuntimeError('Estrutura original do Mapa divergente')
    for i,w in enumerate(filters):
        if w.parentWidget() is not filter_card: raise RuntimeError('Filtro do Mapa fora do painel original')
    aba.setObjectName('m4bDomainRoot')
    aba.setStyleSheet(f'''QWidget#m4bDomainRoot {{background:{c['bg']};}}
        QLabel#sectionTitle {{font-size:20px;font-weight:700;color:{c['text']};background:transparent;}}
        QLabel#mutedLabel,QLabel#filterCount {{font-size:11px;color:{c['muted']};background:transparent;}}
        QFrame#miniStat,QFrame#myEvolutionPanel,QFrame#evolutionFilterBar {{background:{c['panel']};border:1px solid {c['line']};border-radius:8px;}}
        QLabel#miniStatLabel {{font-size:12px;color:{c['muted']};background:transparent;}}
        QLabel#miniStatValue {{font-size:23px;font-weight:700;color:{c['cyan']};background:transparent;}}
        QLabel#myEvolutionSectionTitle {{font-size:14px;font-weight:700;color:{c['text']};background:transparent;}}
        QTabWidget#m4bDomainTabs::pane {{border:1px solid {c['line']};border-radius:7px;background:{c['panel']};top:-1px;}}
        QTabWidget#m4bDomainTabs QTabBar::tab {{background:{c['panel']};color:{c['muted']};padding:7px 20px;border:1px solid {c['line']};}}
        QTabWidget#m4bDomainTabs QTabBar::tab:selected {{background:{c['hover']};color:{c['text']};border-bottom:2px solid {c['cyan']};}}
        QLineEdit,QComboBox {{background:{c['bg']};color:{c['text']};border:1px solid {c['line']};border-radius:4px;padding:4px 7px;min-height:20px;}}
        QComboBox QAbstractItemView {{background:{c['panel']};color:{c['text']};selection-background-color:{c['hover']};selection-color:{c['jade']};}}
        QTableWidget {{background:{c['panel']};color:{c['text']};alternate-background-color:{c['panel']};border:0;selection-background-color:{c['hover']};selection-color:{c['text']};font-size:12px;}}
        QTableWidget::item {{border:0;border-bottom:1px solid {c['line']};padding:2px;}}
        QHeaderView::section {{background:{c['panel']};color:{c['muted']};border:0;border-bottom:1px solid {c['line']};padding:5px;font-size:12px;}}''')
    root.setContentsMargins(3,3,3,3); root.setSpacing(5)
    for label,tone in ((owner.mapa_dominio_mensuraveis,'cyan'),(owner.mapa_dominio_evidencia,'jade'),(owner.mapa_dominio_consolidados,'jade'),(owner.mapa_dominio_sem_base,'muted')):
        label.setStyleSheet(f'color:{c[tone]};font-size:23px;font-weight:700;background:transparent;'); label.parentWidget().layout().setContentsMargins(9,4,9,4)
    for table,score_col in ((disc,1),(topics,2)):
        table.setAlternatingRowColors(False); table.setMouseTracking(True); table.setTextElideMode(Qt.ElideRight)
        table.setItemDelegateForColumn(score_col,_M4BDomainDelegate(c,table))
        table.horizontalHeader().setMinimumHeight(28); table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        table.horizontalHeader().setSectionResizeMode(score_col,QHeaderView.Fixed); table.setColumnWidth(score_col,166)
    disc.setMinimumHeight(110); disc.setMaximumHeight(16777215)
    # Compact two-row filters: every native control and signal is preserved.
    for control in filters[1:]: _m4b_style_combo(control,c)
    old_filters=filter_card.layout()
    old_filters.setContentsMargins(7,5,7,5); old_filters.setSpacing(5)
    # Two nested rows, using the existing QHBoxLayout as container.
    for control in filters: old_filters.removeWidget(control)
    grid=QGridLayout(); grid.setContentsMargins(0,0,0,0); grid.setHorizontalSpacing(5); grid.setVerticalSpacing(4)
    for i,control in enumerate(filters):
        if i==0: grid.addWidget(control,0,0,1,2)
        elif i<=2: grid.addWidget(control,0,i+1)
        else: grid.addWidget(control,1,i-3)
    for j in range(4): grid.setColumnStretch(j,1)
    old_filters.addLayout(grid)
    # Split the two native views so topic rows are no longer squeezed by a second table.
    tabs=QTabWidget(aba); tabs.setObjectName('m4bDomainTabs'); tabs.setDocumentMode(False)
    topic_page=QWidget(tabs); tl=QVBoxLayout(topic_page); tl.setContentsMargins(7,6,7,6); tl.setSpacing(5)
    disc_page=QWidget(tabs); dl=QVBoxLayout(disc_page); dl.setContentsMargins(7,6,7,6); dl.setSpacing(5)
    hint=QLabel('Domínio não equivale ao desempenho bruto. Compare também evidência e cobertura.',disc_page); hint.setObjectName('mutedLabel'); hint.setWordWrap(True)
    hint2=QLabel('Duplo clique em um tópico para abrir sua Central Integrada.',topic_page); hint2.setObjectName('mutedLabel'); hint2.setWordWrap(True)
    tabs.addTab(topic_page,'Por tópico'); tabs.addTab(disc_page,'Por disciplina')
    # Reparent only original widgets, retaining models, connections and topic IDs.
    try:
        for w in moving: root.removeWidget(w)
        tl.addWidget(filter_card); tl.addWidget(topics,1); tl.addWidget(hint2); dl.addWidget(hint); dl.addWidget(disc_card,1)
        root.addWidget(tabs,1); root.addWidget(note)
    except Exception:
        root.removeWidget(tabs)
        for w in moving:
            w.setParent(aba); root.addWidget(w,1 if w is topics else 0); w.show()
        tabs.deleteLater(); raise

# M4 B R1: compact domain explorer, reads the existing native tables only.
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QStackedWidget


def _m4br1_ratio(text):
    import re
    m = re.fullmatch(r'\s*(\d+)\s+de\s+(\d+)\s*', str(text))
    if not m: return None
    n, total = map(int, m.groups())
    return n / total if total and n <= total else None


def _m4br1_groups(rows):
    # Keep every original row, stable group order and within-group order.
    groups = {}
    for row in rows:
        groups.setdefault(row[0], []).append(row)
    return list(groups.items())


def _m4br2_parse_coverage(value):
    import re
    m = re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*%\s*', str(value))
    if not m: return None
    n = float(m.group(1).replace(',', '.'))
    return n if 0 <= n <= 100 else None


def _m4br2_score_text(value, state):
    # Suppress repeated provisional suffix ONLY when the same row exposes that state.
    text = str(value).replace('provisório', 'prov.')
    if state == 'Provisório' and 'prov.' in text:
        return text.split('·', 1)[0].strip()
    return text


def _m4br2_evidence_level(value):
    return {'Insuficiente': (0,'muted'), 'Baixa': (1,'gold'),
            'Moderada': (2,'cyan'), 'Alta': (3,'jade')}.get(str(value))


def _m4br4_group_parts(text):
    # Split only the generated final separator; preserve the native display text and ID.
    name,sep,count=str(text).rpartition('  ·  ')
    return (name,count.replace('tópico(s)','tópico' if count.startswith('1 ') else 'tópicos')) if sep else (str(text),'')


def _m4br4_bar_width(available,text_width):
    return max(1,available-text_width-9)


def _m4br4_selection_palette(option,c):
    # Explicit active/inactive roles prevent OS blue highlight leaking into custom cells.
    for group in (QPalette.Active,QPalette.Inactive,QPalette.Disabled):
        option.palette.setColor(group,QPalette.Highlight,QColor(c['selected']))
        option.palette.setColor(group,QPalette.HighlightedText,option.palette.color(group,QPalette.Text))


class _M4BR2CompactDelegate(QStyledItemDelegate):
    def __init__(self, parent, height=28):
        super().__init__(parent); self._m4br2_height=height

    def sizeHint(self, option, index):
        s=super().sizeHint(option,index)
        return QSize(s.width(),self._m4br2_height)

    def initStyleOption(self,option,index):
        super().initStyleOption(option,index)
        c=getattr(self,'_m4br4_c',None)
        if c is not None: _m4br4_selection_palette(option,c)

    def paint(self,painter,option,index):
        super().paint(painter,option,index)
        c=getattr(self,'_m4br4_c',None)
        if c is None or index.column()!=0 or not option.state & QStyle.State_Selected: return
        painter.save()
        try:
            r=QRectF(option.rect); painter.setClipRect(option.rect)
            painter.setPen(Qt.NoPen); painter.setBrush(QColor(c['cyan']))
            painter.drawRoundedRect(QRectF(r.left()+1,r.top()+4,2,max(1,r.height()-8)),1,1)
        finally: painter.restore()


class _M4BR1ScoreDelegate(_M4BR2CompactDelegate):
    def __init__(self, colors, parent, state_col=None, height=28):
        super().__init__(parent,height); self._m4br1_c=colors; self._m4br4_c=colors; self._m4br2_state_col=state_col

    def paint(self,painter,option,index):
        opt=QStyleOptionViewItem(option); self.initStyleOption(opt,index)
        value=opt.text; score=_m4b_parse_score(value)
        if score is None or opt.rect.height()<18:
            super().paint(painter,option,index); return
        c=self._m4br1_c; provisional='prov' in value
        state=index.sibling(index.row(),self._m4br2_state_col).data(Qt.DisplayRole) if self._m4br2_state_col is not None else None
        text=_m4br2_score_text(value,state)
        painter.save()
        try:
            f=QFont(opt.font); f.setBold(True); painter.setFont(f)
            # Reserve a constant width in every row, independent of its score or state.
            tw=painter.fontMetrics().horizontalAdvance('100/100' if self._m4br2_state_col is not None else '100/100 · prov.')+6
            r=QRectF(opt.rect).adjusted(7,0,-7,0)
            if r.width()<tw+25:
                super().paint(painter,option,index); return
            opt.text=''; style=opt.widget.style() if opt.widget is not None else self.parent().style()
            style.drawControl(QStyle.CE_ItemViewItem,opt,painter,opt.widget)
            painter.setRenderHint(QPainter.Antialiasing); painter.setFont(f)
            tone=c['gold'] if provisional else c['cyan']
            track=QRectF(r.left(),r.center().y()-2.5,_m4br4_bar_width(r.width(),tw),5)
            painter.setPen(Qt.NoPen); painter.setBrush(QColor(c['track'])); painter.drawRoundedRect(track,2,2)
            if score>0:
                painter.setBrush(QColor(tone)); painter.drawRoundedRect(QRectF(track.x(),track.y(),track.width()*score/100,5),2.5,2.5)
            painter.setPen(QColor(c['gold'] if provisional else c['text']))
            painter.drawText(QRectF(r.right()-tw,r.top(),tw,r.height()),Qt.AlignRight|Qt.AlignVCenter,text)
        finally: painter.restore()


class _M4BR1SemanticDelegate(_M4BR2CompactDelegate):
    def __init__(self,colors,parent,kind,height=28):
        super().__init__(parent,height); self._m4br1_c=colors; self._m4br4_c=colors; self._m4br1_kind=kind

    def initStyleOption(self,option,index):
        super().initStyleOption(option,index)
        c=self._m4br1_c; s=option.text
        if self._m4br1_kind=='evidence':
            level=_m4br2_evidence_level(s); tone=level[1] if level else None
        else:
            tone={'Consolidado':'consolidated' if self._m4br1_kind=='consolidation' else 'jade','Provisório':'gold','Mensurável':'cyan','Dados insuficientes':'muted','Não iniciado':'muted','Não consolidado':'text'}.get(s)
            if s=='Consolidado' and self._m4br1_kind=='consolidation': option.text='◆  '+s
        if tone:
            option.palette.setColor(QPalette.Text,QColor(c[tone]))
            option.palette.setColor(QPalette.HighlightedText,QColor(c[tone]))

    def paint(self,painter,option,index):
        opt=QStyleOptionViewItem(option); self.initStyleOption(opt,index)
        level=_m4br2_evidence_level(opt.text) if self._m4br1_kind=='evidence' else None
        if level is None or opt.rect.height()<18:
            if self._m4br1_kind=='evidence' or opt.rect.height()<18:
                super().paint(painter,option,index); return
            text=opt.text; color=opt.palette.color(QPalette.Text); opt.text=''
            style=opt.widget.style() if opt.widget is not None else self.parent().style()
            painter.save()
            try:
                style.drawControl(QStyle.CE_ItemViewItem,opt,painter,opt.widget)
                painter.setFont(opt.font); painter.setPen(color)
                r=QRectF(opt.rect).adjusted(4,0,-4,0)
                text=painter.fontMetrics().elidedText(text,Qt.ElideRight,max(0,int(r.width())))
                painter.drawText(r,Qt.AlignCenter,text)
            finally: painter.restore()
            return
        text=opt.text; c=self._m4br1_c; n,tone=level
        painter.save()
        try:
            painter.setFont(opt.font)
            tw=painter.fontMetrics().horizontalAdvance(text)
            if opt.rect.width()<tw+30:
                super().paint(painter,option,index); return
            opt.text=''; style=opt.widget.style() if opt.widget is not None else self.parent().style()
            style.drawControl(QStyle.CE_ItemViewItem,opt,painter,opt.widget)
            painter.setRenderHint(QPainter.Antialiasing); painter.setFont(opt.font)
            x=opt.rect.center().x()-(tw+23)/2; cy=opt.rect.center().y()
            painter.setPen(Qt.NoPen)
            for i in range(3):
                h=4+3*i; painter.setBrush(QColor(c[tone] if i<n else c['track']))
                painter.drawRoundedRect(QRectF(x+5*i,cy+5-h,3,h),0.8,0.8)
            painter.setPen(QColor(c[tone])); painter.drawText(QRectF(x+20,opt.rect.y(),tw+3,opt.rect.height()),Qt.AlignLeft|Qt.AlignVCenter,text)
        finally: painter.restore()


def _m4br3_arc_span(ratio):
    # Qt uses sixteenths of a degree; clockwise from twelve o'clock.
    if ratio is None: return None
    return -round(max(0.0,min(1.0,ratio))*5760)


def _m4br3_ring(painter,rect,ratio,track,tone,width):
    if ratio is None: return
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(QColor(track),width,Qt.SolidLine,Qt.RoundCap))
    painter.drawEllipse(rect)
    span=_m4br3_arc_span(ratio)
    if span:
        painter.setPen(QPen(QColor(tone),width,Qt.SolidLine,Qt.RoundCap))
        if span==-5760: painter.drawEllipse(rect)
        else: painter.drawArc(rect,1440,span)


class _M4BR3MetricRing(QWidget):
    def __init__(self,colors,tone,kind,parent):
        super().__init__(parent); self._m4br3_c=colors; self._m4br3_tone=tone; self._m4br3_kind=kind; self._m4br3_ratio_value=None
        self.setFixedSize(46,46)

    def set_ratio(self,ratio):
        if self._m4br3_ratio_value!=ratio:
            self._m4br3_ratio_value=ratio; self.update()

    def paintEvent(self,event):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            c=self._m4br3_c; tone=c[self._m4br3_tone]; x=self.width()/2; y=self.height()/2
            r=QRectF(x-19,y-19,38,38)
            _m4br3_ring(p,r,self._m4br3_ratio_value,c['track'],tone,3.3)
            p.setPen(QPen(QColor(tone if self._m4br3_ratio_value is not None else c['muted']),1.5,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin)); p.setBrush(Qt.NoBrush)
            k=self._m4br3_kind
            if k==0:
                p.drawEllipse(QRectF(x-6,y-6,12,12)); p.drawEllipse(QRectF(x-2,y-2,4,4))
            elif k==1:
                p.drawLine(QPointF(x-6,y),QPointF(x-2,y+4)); p.drawLine(QPointF(x-2,y+4),QPointF(x+6,y-5))
            elif k==2:
                p.drawPolygon(QPolygonF([QPointF(x,y-7),QPointF(x+6,y),QPointF(x,y+7),QPointF(x-6,y)]))
            else: p.drawLine(QPointF(x-6,y),QPointF(x+6,y))
        finally: p.end()


def _m4br3_control_icon(kind,color):
    from PySide6.QtGui import QIcon
    pix=QPixmap(32,32); pix.fill(Qt.transparent); p=QPainter(pix)
    try:
        p.setRenderHint(QPainter.Antialiasing); p.setPen(QPen(QColor(color),2,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin)); p.setBrush(Qt.NoBrush)
        if kind=='group':
            for y in (5,13,21): p.drawRoundedRect(QRectF(5,y,22,6),1.5,1.5)
        elif kind=='filter':
            for y,x in ((7,11),(16,21),(25,14)):
                p.drawLine(QPointF(4,y),QPointF(28,y)); p.setBrush(QColor(color)); p.drawEllipse(QRectF(x-2.5,y-2.5,5,5)); p.setBrush(Qt.NoBrush)
        elif kind=='clear':
            p.drawArc(QRectF(5,5,22,22),35*16,280*16); p.drawLine(QPointF(5,5),QPointF(5,13)); p.drawLine(QPointF(5,13),QPointF(13,13))
        elif kind=='book':
            p.drawRoundedRect(QRectF(5,5,22,22),2,2); p.drawLine(QPointF(12,5),QPointF(12,27)); p.drawLine(QPointF(16,11),QPointF(23,11))
        else:
            for y in (7,16,25): p.drawLine(QPointF(8,y),QPointF(27,y)); p.drawPoint(QPointF(4,y))
    finally: p.end()
    pix.setDevicePixelRatio(2); return QIcon(pix)


class _M4BR3GroupDelegate(_M4BR2CompactDelegate):
    def __init__(self,colors,parent):
        super().__init__(parent,28); self._m4br3_c=colors; self._m4br4_c=colors; self._m4br3_icon=_m4br3_control_icon('book',colors['cyan'])

    def paint(self,painter,option,index):
        if index.parent().isValid() or index.column()!=0:
            super().paint(painter,option,index); return
        opt=QStyleOptionViewItem(option); self.initStyleOption(opt,index); c=self._m4br3_c
        painter.save()
        try:
            # Preserve native branch/expand controls, repaint only the spanned item.
            r=QRectF(opt.rect); painter.setClipRect(opt.rect); painter.setRenderHint(QPainter.Antialiasing)
            painter.fillRect(r,QColor(c['selected'] if opt.state & QStyle.State_Selected else c['group']))
            painter.setPen(Qt.NoPen); painter.setBrush(QColor(c['cyan'])); painter.drawRoundedRect(QRectF(r.left()+2,r.top()+5,2,r.height()-10),1,1)
            self._m4br3_icon.paint(painter, opt.rect.adjusted(8,0,8-opt.rect.width()+16,0), Qt.AlignCenter)
            f=QFont(opt.font); f.setBold(True); painter.setFont(f); painter.setPen(QColor(c['text']))
            name,count=_m4br4_group_parts(opt.text)
            count_font=QFont(opt.font); count_font.setBold(False); painter.setFont(count_font)
            cw=painter.fontMetrics().horizontalAdvance(count)+12 if count else 0
            painter.setPen(QColor(c['muted'])); painter.drawText(r.adjusted(0,0,-10,0),Qt.AlignRight|Qt.AlignVCenter,count)
            painter.setFont(f); painter.setPen(QColor(c['text']))
            text_rect=r.adjusted(30,0,-12-cw,0); txt=painter.fontMetrics().elidedText(name,Qt.ElideRight,max(0,int(text_rect.width())))
            painter.drawText(text_rect,Qt.AlignLeft|Qt.AlignVCenter,txt)
        finally: painter.restore()


class _M4BR2CoverageDelegate(_M4BR2CompactDelegate):
    def __init__(self,colors,parent,tone):
        super().__init__(parent,32); self._m4br2_c=colors; self._m4br4_c=colors; self._m4br2_tone=tone

    def paint(self,painter,option,index):
        opt=QStyleOptionViewItem(option); self.initStyleOption(opt,index)
        text=opt.text; value=_m4br2_parse_coverage(text)
        if value is None or opt.rect.width()<90 or opt.rect.height()<18:
            super().paint(painter,option,index); return
        c=self._m4br2_c; opt.text=''; style=opt.widget.style() if opt.widget is not None else self.parent().style()
        style.drawControl(QStyle.CE_ItemViewItem,opt,painter,opt.widget)
        painter.save()
        try:
            painter.setRenderHint(QPainter.Antialiasing); painter.setFont(opt.font)
            r=QRectF(opt.rect).adjusted(8,0,-8,0); tw=painter.fontMetrics().horizontalAdvance('100,0%')+6
            diameter=20; gap=5; cx=r.center().x()-(tw+diameter+gap)/2+diameter/2; cy=r.center().y()
            _m4br3_ring(painter,QRectF(cx-diameter/2,cy-diameter/2,diameter,diameter),value/100,c['track'],c[self._m4br2_tone],2.8)
            painter.setPen(QColor(c['text'])); painter.drawText(QRectF(cx+diameter/2+gap,r.top(),tw,r.height()),Qt.AlignRight|Qt.AlignVCenter,text)
        finally: painter.restore()


def _m4br1_refine(owner, aba):
    c=_m4b_palette(_tema_visual_estatisticas(getattr(owner,'tema_atual','futurista'))=='claro')
    light=_tema_visual_estatisticas(getattr(owner,'tema_atual','futurista'))=='claro'
    c.update(consolidated='#79551c' if light else '#d9ab58',group='#dfeaf1' if light else '#193442',selected='#d1e3ed' if light else '#1b3544',rowhover='#e4eff5' if light else '#152c3a')
    root=aba.layout(); tabs=aba.findChild(QTabWidget,'m4bDomainTabs')
    if tabs is None or tabs.count()!=2: raise RuntimeError('Abas M4 B ausentes')
    topics=owner.tabela_mapa_dominio; disc=owner.tabela_mapa_disciplinas
    topic_page=tabs.widget(0); tl=topic_page.layout(); dl=tabs.widget(1).layout()
    header=root.itemAt(0).layout(); summary=root.itemAt(1).layout()
    labels=(owner.mapa_dominio_mensuraveis,owner.mapa_dominio_evidencia,owner.mapa_dominio_consolidados,owner.mapa_dominio_sem_base)
    count=owner.mapa_dominio_contagem
    search=owner.mapa_busca; order=owner.mapa_ordenacao
    advanced=(owner.mapa_filtro_disciplina,owner.mapa_filtro_evidencia,owner.mapa_filtro_estado,owner.mapa_filtro_dominio,owner.mapa_filtro_consolidacao)
    filter_card=search.parentWidget(); fl=filter_card.layout(); old_grid=fl.itemAt(0).layout()
    texts=header.itemAt(0).layout() if header else None
    if not (header and summary and texts and texts.count()==2 and old_grid and tl.indexOf(topics)>=0): raise RuntimeError('Estrutura M4 B divergente')
    if any(old_grid.indexOf(w)<0 for w in (search,order,*advanced)): raise RuntimeError('Filtros originais ausentes')
    if any(summary.indexOf(l.parentWidget())<0 for l in labels): raise RuntimeError('Resumo M4 B divergente')
    # Existing counts remain updated by the native refresh method.
    title=texts.itemAt(0).widget(); description=texts.itemAt(1).widget()
    texts.removeWidget(description); description.setText('Domínio, evidência, cobertura e consolidação')
    description.setWordWrap(False); description.setMinimumWidth(0); description.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
    description.setFixedHeight(24); description.setStyleSheet(f'color:{c["muted"]};font-size:11px;background:transparent;border:0;padding:0;')
    header.insertWidget(1,description,1); header.setSpacing(10)
    ranking=QPushButton("Ranking de domínio →",aba); ranking.setFixedHeight(28); ranking.clicked.connect(lambda *_:owner._selecionar_aba_estatisticas("Pontos fracos")); header.addWidget(ranking)
    title.setFixedHeight(27); title.setStyleSheet(f'color:{c["text"]};font-size:20px;font-weight:700;background:transparent;border:0;padding:0;')
    count.setMinimumSize(0,0); count.setFixedHeight(26); count.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Fixed)
    count.setAlignment(Qt.AlignRight|Qt.AlignVCenter); count.setStyleSheet(f'color:{c["muted"]};font-size:12px;background:transparent;border:none;padding:0;')
    # Replace four card outlines with a single compact surface, retaining all four original labels.
    cards=[l.parentWidget() for l in labels]
    for w in cards: summary.removeWidget(w)
    root.removeItem(summary); summary.deleteLater()
    panel=QFrame(aba); panel.setObjectName('m4br1Summary'); panel.setStyleSheet(f'QFrame#m4br1Summary {{background:{c["panel"]};border:1px solid {c["line"]};border-radius:8px;}}')
    h=QHBoxLayout(panel); h.setContentsMargins(4,3,4,3); h.setSpacing(0); metrics=[]
    for i,(card,label,tone) in enumerate(zip(cards,labels,('cyan','jade','consolidated','muted'))):
        if i:
            sep=QFrame(panel); sep.setFixedWidth(1); sep.setStyleSheet(f'background:{c["line"]};border:0;'); h.addWidget(sep)
        card.setObjectName('m4br1Metric'); card.setStyleSheet('QFrame#m4br1Metric {background:transparent;border:0;}'); card.setMinimumHeight(0)
        lay=card.layout(); lay.setContentsMargins(10,1,10,1); lay.setSpacing(2)
        lab=lay.itemAt(0).widget(); lab.setStyleSheet(f'color:{c["muted"]};font-size:11px;background:transparent;border:0;padding:0;')
        lay.removeWidget(lab); lay.removeWidget(label)
        row=QHBoxLayout(); row.setContentsMargins(0,0,0,0); row.setSpacing(10)
        textcol=QVBoxLayout(); textcol.setContentsMargins(0,0,0,0); textcol.setSpacing(0)
        lab.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed); lab.setToolTip(lab.text()); textcol.addWidget(lab)
        label.setStyleSheet(f'color:{c[tone]};font-size:23px;font-weight:700;background:transparent;border:0;padding:0;'); textcol.addWidget(label)
        pct=QLabel('—',card); pct.setStyleSheet(f'color:{c["muted"]};font-size:11px;background:transparent;border:0;padding:0;'); textcol.addWidget(pct)
        ring=_M4BR3MetricRing(c,tone,i,card); row.addWidget(ring,0,Qt.AlignVCenter); row.addLayout(textcol,1); lay.addLayout(row)
        h.addWidget(card,1); metrics.append((label,pct,ring))
    root.insertWidget(1,panel); root.setContentsMargins(3,2,3,2); root.setSpacing(5)
    # Relocate the original search and sort to the internal tab bar; advanced controls collapse.
    for w in (search,order,*advanced): old_grid.removeWidget(w)
    fl.removeItem(old_grid); old_grid.deleteLater()
    fl.setContentsMargins(6,3,6,3); fl.setSpacing(2); ag=QGridLayout(); ag.setHorizontalSpacing(6); ag.setVerticalSpacing(2)
    for i,w in enumerate(advanced):
        w.setMinimumWidth(0); w.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed); w.setFixedHeight(26)
        ag.addWidget(w,i//3,i%3)
    for j in range(3): ag.setColumnStretch(j,1)
    clear=QPushButton('Limpar filtros',filter_card); clear.setObjectName('m4br3Clear'); clear.setFixedHeight(26); clear.setIcon(_m4br3_control_icon('clear',c['muted'])); clear.setIconSize(QSize(14,14)); ag.addWidget(clear,1,2,Qt.AlignRight); fl.addLayout(ag)
    toolbar=QWidget(tabs); th=QHBoxLayout(toolbar); th.setContentsMargins(3,0,3,0); th.setSpacing(5)
    search.setMinimumWidth(265); search.setFixedHeight(29); search.setPlaceholderText('Buscar disciplina ou tópico…'); order.setMinimumWidth(170); order.setFixedHeight(29)
    search.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
    search.setToolTip('Buscar por nome de disciplina ou tópico')
    search.addAction(_m4ar1_search_icon(c['muted']),QLineEdit.LeadingPosition)
    group=QPushButton('Agrupado',toolbar); group.setCheckable(True); group.setChecked(True); group.setFixedHeight(29)
    toggle=QPushButton('Filtros ▾',toolbar); toggle.setCheckable(True); toggle.setFixedHeight(29)
    group_icons={True:_m4br3_control_icon('group',c['cyan']),False:_m4br3_control_icon('list',c['muted'])}; group.setIcon(group_icons[True]); group.setIconSize(QSize(14,14)); toggle.setIcon(_m4br3_control_icon('filter',c['muted'])); toggle.setIconSize(QSize(14,14))
    for button in (group,toggle):
        button.setStyleSheet(f"QPushButton {{background:{c['panel']};color:{c['text']};border:1px solid {c['line']};border-radius:5px;padding:1px 8px;min-height:0px;margin:0;font-size:12px;}} QPushButton:checked {{background:{c['selected']};border-color:{c['cyan']};}} QPushButton:hover {{background:{c['hover']};}} QPushButton:disabled {{color:{c['muted']};}} QPushButton:focus {{border-color:{c['cyan']};}}")
    search.setStyleSheet(f"QLineEdit {{background:{c['bg']};color:{c['text']};border:1px solid {c['line']};border-radius:5px;padding:1px 7px;min-height:0px;margin:0;font-size:12px;}} QLineEdit:focus {{border-color:{c['cyan']};}}")
    th.addWidget(search,1,Qt.AlignVCenter); th.addWidget(order,0,Qt.AlignVCenter); th.addWidget(group,0,Qt.AlignVCenter); th.addWidget(toggle,0,Qt.AlignVCenter)
    tabs.setCornerWidget(toolbar,Qt.TopRightCorner); tabs.tabBar().setExpanding(False)
    filter_card.hide()
    # Single table viewport for each mode; original flat view stays authoritative.
    stack=QStackedWidget(topic_page); tree=QTreeWidget(stack); tree.setObjectName('m4br1Tree'); tree.setColumnCount(6)
    tree.setHeaderLabels(['Tópico','Domínio','Evidência','Cobertura','Consolidação','Estado']); tree.setRootIsDecorated(True); tree.setIndentation(12)
    tree.setUniformRowHeights(True); tree.setSelectionMode(QAbstractItemView.SingleSelection); tree.setSelectionBehavior(QAbstractItemView.SelectRows); tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
    tree.setSortingEnabled(False); tree.setMouseTracking(True); tree.setTextElideMode(Qt.ElideRight); tree.setAlternatingRowColors(False)
    tree.setStyleSheet(f'''QTreeWidget#m4br1Tree {{background:{c['panel']};color:{c['text']};border:0;selection-background-color:{c['hover']};selection-color:{c['text']};font-size:12px;}}
      QTreeWidget#m4br1Tree::item {{height:28px;min-height:0px;padding:0px;border:0;border-bottom:1px solid {c['line']};}}
      QTreeWidget#m4br1Tree::item:selected {{background:{c['hover']};}}
      QTreeWidget#m4br1Tree QHeaderView::section {{background:{c['panel']};color:{c['muted']};border:0;border-bottom:1px solid {c['line']};padding:5px;}}''')
    pos=tl.indexOf(topics); tl.removeWidget(topics); stack.addWidget(tree); stack.addWidget(topics); tl.insertWidget(pos,stack,1)
    tl.setContentsMargins(5,4,5,4); tl.setSpacing(3); dl.setContentsMargins(5,4,5,4); dl.setSpacing(3)
    for table,score,evidence,semantic,height in ((topics,2,3,(5,6),28),(disc,1,2,(),32),(tree,1,2,(4,5),28)):
        # Apply at the actual view, not just the parent: existing local Qt styles can override ancestors.
        pal=table.palette()
        for pg in (QPalette.Active,QPalette.Inactive,QPalette.Disabled):
            pal.setColor(pg,QPalette.Highlight,QColor(c['selected'])); pal.setColor(pg,QPalette.HighlightedText,QColor(c['text']))
        table.setPalette(pal)
        selector='QTreeWidget#m4br1Tree' if table is tree else 'QTableWidget'
        table.setStyleSheet(table.styleSheet()+f"\n{selector} {{selection-background-color:{c['selected']};selection-color:{c['text']};}} {selector}::item:hover:!selected {{background:{c['rowhover']};}} {selector}::item:selected, {selector}::item:selected:active, {selector}::item:selected:!active {{background:{c['selected']};}}")
        delegate=_M4BR2CompactDelegate(table,height); delegate._m4br4_c=c; table.setItemDelegate(delegate)
        table.setItemDelegateForColumn(score,_M4BR1ScoreDelegate(c,table,semantic[-1] if semantic else None,height))
        table.setItemDelegateForColumn(evidence,_M4BR1SemanticDelegate(c,table,'evidence',height))
        for col,kind in zip(semantic,('consolidation','state')):
            table.setItemDelegateForColumn(col,_M4BR1SemanticDelegate(c,table,kind,height))
        hh=table.header() if table is tree else table.horizontalHeader()
        hh.setStretchLastSection(False); hh.setDefaultAlignment(Qt.AlignCenter); hh.setFixedHeight(28)
        hh.setSectionResizeMode(score,QHeaderView.Fixed); table.setColumnWidth(score,220)
        for col in range(table.columnCount()):
            item=table.headerItem() if table is tree else table.horizontalHeaderItem(col)
            alignment=Qt.AlignLeft|Qt.AlignVCenter if col==0 or (table is topics and col==1) else Qt.AlignCenter
            if table is tree: item.setTextAlignment(col,alignment)
            elif item is not None: item.setTextAlignment(alignment)
    tree.setItemDelegateForColumn(0,_M4BR3GroupDelegate(c,tree))
    tree.header().setSectionResizeMode(0,QHeaderView.Stretch)
    for col,width in ((2,116),(3,94),(4,152),(5,130)):
        tree.header().setSectionResizeMode(col,QHeaderView.Fixed); tree.setColumnWidth(col,width)
    # Flat view still uses all seven native columns, preserving globally sorted order.
    for col,width in ((0,195),(3,116),(4,94),(5,152),(6,130)):
        topics.horizontalHeader().setSectionResizeMode(col,QHeaderView.Fixed); topics.setColumnWidth(col,width)
    topics.horizontalHeader().setSectionResizeMode(1,QHeaderView.Stretch)
    for col,width in ((2,116),(3,145),(4,145),(5,100),(6,106)):
        disc.horizontalHeader().setSectionResizeMode(col,QHeaderView.Fixed); disc.setColumnWidth(col,width)
    disc.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
    disc.setItemDelegateForColumn(3,_M4BR2CoverageDelegate(c,disc,'cyan'))
    disc.setItemDelegateForColumn(4,_M4BR2CoverageDelegate(c,disc,'jade'))
    for table,height in ((topics,28),(disc,32)):
        vh=table.verticalHeader(); vh.setMinimumSectionSize(22); vh.setDefaultSectionSize(height); vh.setSectionResizeMode(QHeaderView.Fixed)
        table.setMinimumHeight(100); table.setVerticalScrollMode(QAbstractItemView.ScrollPerItem)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    disc_card=disc.parentWidget(); disc_card.layout().setContentsMargins(7,4,7,4); disc_card.layout().setSpacing(3)
    disc_card.setStyleSheet(f'QFrame#myEvolutionPanel {{background:{c["panel"]};border:1px solid {c["line"]};border-radius:7px;}}')
    disc.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
    # Scoped controls, no global QSS change. Retain the native popup fix from M4 B.
    aba.setStyleSheet(aba.styleSheet()+f'''\nQWidget#m4bDomainRoot QPushButton {{background:{c['panel']};color:{c['text']};border:1px solid {c['line']};border-radius:5px;padding:4px 10px;}}
        QWidget#m4bDomainRoot QPushButton:checked {{background:{c['hover']};border-color:{c['cyan']};}}
        QWidget#m4bDomainRoot QPushButton:hover {{background:{c['hover']};}}
        QWidget#m4bDomainRoot QPushButton:disabled {{color:{c['muted']};}}
        QWidget#m4bDomainRoot QPushButton#m4br3Clear {{background:transparent;border:0;padding:3px 9px;color:{c['muted']};}}
        QWidget#m4bDomainRoot QPushButton#m4br3Clear:hover {{background:{c['hover']};color:{c['text']};}}
        QTabWidget#m4bDomainTabs::pane {{border:0;background:transparent;top:0;}}
        QTabWidget#m4bDomainTabs QTabBar::tab {{padding:5px 20px;min-height:18px;border:0;border-bottom:1px solid {c['line']};border-radius:4px;}}
        QTabWidget#m4bDomainTabs QTabBar::tab:selected {{background:{c['hover']};border-bottom:2px solid {c['cyan']};}}
        QTabWidget#m4bDomainTabs QTabBar::tab:hover {{background:{c['hover']};}}''')
    timer=QTimer(aba); timer.setSingleShot(True)
    state={'collapsed':{},'signature':None}
    def read_rows():
        rows=[]
        for r in range(topics.rowCount()):
            cells=[topics.item(r,j) for j in range(7)]
            if any(cell is None for cell in cells): continue
            tid=cells[1].data(Qt.UserRole)
            if tid is None: continue
            rows.append(tuple(cell.text() for cell in cells)+(tid,))
        return rows
    def sync():
        # Native refresh sets row heights explicitly; restore the visual geometry only.
        for table,height in ((topics,28),(disc,32)):
            for r in range(table.rowCount()):
                if table.rowHeight(r)!=height: table.setRowHeight(r,height)
        for label,pct,ring in metrics:
            ratio=_m4br1_ratio(label.text()); pct.setText('—' if ratio is None else f'{ratio*100:.1f}% dos tópicos'.replace('.',',')); ring.set_ratio(ratio)
        active=sum(w.currentData() not in (None,'') for w in advanced)
        toggle.setText(('Filtros (%d)'%active if active else 'Filtros')+(' ▴' if toggle.isChecked() else ' ▾'))
        grouped=group.isChecked() and order.currentData() in (None,'curricular')
        group.setEnabled(order.currentData() in (None,'curricular')); group.setText('Agrupado' if grouped else 'Lista plana')
        group.setIcon(group_icons[grouped]); stack.setCurrentWidget(tree if grouped else topics)
        if not grouped: return
        rows=read_rows(); sig=tuple(rows)
        if sig==state['signature']: return
        for i in range(tree.topLevelItemCount()):
            item=tree.topLevelItem(i); state['collapsed'][item.data(0,Qt.UserRole)]=not item.isExpanded()
        tree.setUpdatesEnabled(False)
        try:
            tree.clear()
            for name,items in _m4br1_groups(rows):
                parent=QTreeWidgetItem(tree,[f'{name}  ·  {len(items)} tópico(s)']); parent.setData(0,Qt.UserRole,name)
                parent.setFirstColumnSpanned(True); parent.setFlags(Qt.ItemIsEnabled|Qt.ItemIsSelectable); font=QFont(); font.setBold(True); parent.setFont(0,font)
                parent.setForeground(0,QBrush(QColor(c['text']))); parent.setBackground(0,QBrush(QColor(c['hover'])))
                for row in items:
                    child=QTreeWidgetItem(parent,list(row[1:7])); child.setData(0,Qt.UserRole,row[7]); child.setSizeHint(0,QSize(0,28))
                    for col in range(1,6): child.setTextAlignment(col,Qt.AlignCenter)
                parent.setExpanded(not state['collapsed'].get(name,False))
            state['signature']=sig
        finally: tree.setUpdatesEnabled(True)
    def safe_sync():
        try: sync()
        except Exception:
            import logging
            logging.getLogger(__name__).exception('Falha de apresentação agrupada M4 B R1')
            stack.setCurrentWidget(topics); group.setChecked(False); group.setText('Lista plana')
    def schedule(*_): timer.start(0)
    def open_topic(item,col):
        if item.parent() is None: return
        tid=item.data(0,Qt.UserRole)
        for r in range(topics.rowCount()):
            cell=topics.item(r,1)
            if cell is not None and cell.data(Qt.UserRole)==tid:
                owner.abrir_topico_mapa_dominio(r,1); return
    def clear_filters(*_):
        for w in advanced:
            previous=w.blockSignals(True)
            try: w.setCurrentIndex(0)
            finally: w.blockSignals(previous)
        owner.filtrar_mapa_dominio(); schedule()
    def mode_changed(*_):
        toolbar.setVisible(tabs.currentIndex()==0); schedule()
    timer.timeout.connect(safe_sync); tree.itemDoubleClicked.connect(open_topic)
    toggle.toggled.connect(filter_card.setVisible); toggle.toggled.connect(schedule); group.toggled.connect(schedule); clear.clicked.connect(clear_filters); tabs.currentChanged.connect(mode_changed)
    for w in advanced+(order,): w.currentIndexChanged.connect(schedule)
    search.textChanged.connect(schedule)
    for table in (topics,disc):
        model=table.model()
        for signal in (model.dataChanged,model.rowsInserted,model.rowsRemoved,model.modelReset,model.layoutChanged): signal.connect(schedule)
    mode_changed(); safe_sync()


_m4br1_install_base = instalar_mapa_dominio_m4b


def instalar_mapa_dominio_m4b(owner, aba):
    # Keep the installed main.py import contract unchanged.
    _m4br1_install_base(owner,aba)
    try: _m4br1_refine(owner,aba)
    except Exception:
        import logging
        logging.getLogger(__name__).exception('Falha na integração do refinamento M4 B R1')


# M4 C — Diagnóstico Acetinado. Read-only projection of the native weak-topic table.
from datetime import date as _m4c_date_type, timedelta as _m4c_timedelta
import re as _m4c_re


def _m4c_score(text):
    # Parse the original displayed percentage; never convert a missing sample to zero.
    m=_m4c_re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*(?:/100|%)\s*(?:·\s*prov\.)?\s*',str(text),_m4c_re.I)
    if m is None: return None
    value=float(m.group(1).replace(',','.'))
    return value if math.isfinite(value) and 0<=value<=100 else None


def _m4c_date(text):
    for fmt in ('%d/%m/%Y','%Y-%m-%d'):
        try: return datetime.strptime(str(text).strip(),fmt).date()
        except (ValueError,TypeError): pass
    return None


def _m4c_date_state(text,today):
    value=_m4c_date(text)
    if value is None: return ('muted','Data não informada ou não reconhecida')
    if value<today: return ('coral','Data exibida anterior a hoje; não confirma pendência')
    if value==today: return ('gold','Data exibida: hoje')
    if value==today+_m4c_timedelta(days=1): return ('gold','Data exibida: amanhã')
    return ('text','Data futura exibida')


def _m4c_tone(score,provisional):
    if score is None: return 'muted'
    if provisional: return 'gold'
    if score<70: return 'coral'
    if score<80: return 'gold'
    return 'text'


def _m4c_model(rows):
    # Rows are already the official capped ranking. Keep position, source identity and text.
    result=[]
    for rank,row in enumerate(rows,1):
        discipline,topic,reviews,pct,last,next_date,tid,tip=row
        try: count=int(str(reviews).strip())
        except (TypeError,ValueError): count=None
        result.append(dict(rank=rank,discipline=str(discipline),topic=str(topic),reviews=str(reviews),count=count,pct=str(pct),score=_m4c_score(pct),provisional='prov.' in str(pct).casefold(),last=str(last),next=str(next_date),id=tid,tip=str(tip or '')))
    return result


def _m4c_filtered(rows,query,discipline,order):
    q=_m4a_key(' '.join(str(query).split()))
    selected=[r for r in rows if (not discipline or r['discipline']==discipline) and q in _m4a_key(' '.join((r['topic']+' '+r['discipline']).split()))]
    def key(r):
        if order=='reviews': return (r['count'] is None,r['count'] if r['count'] is not None else 0,r['rank'])
        if order=='next':
            d=_m4c_date(r['next']); return (d is None,d or _m4c_date_type.max,r['rank'])
        if order=='name': return (_m4a_key(r['topic']),_m4a_key(r['discipline']),r['rank'])
        return (r['rank'],)
    return sorted(selected,key=key)


def _m4c_top(rows):
    return [r for r in _m4c_filtered(rows,'','','low') if r['score'] is not None][:3]


def _m4c_source_row(table,tid):
    if tid is None: return None
    found=[]
    for row in range(table.rowCount()):
        item=table.item(row,1)
        if item is not None and item.data(Qt.UserRole)==tid: found.append(row)
    return found[0] if len(found)==1 else None


def _m4c_read_source(table):
    raw=[]
    for row in range(table.rowCount()):
        cells=[table.item(row,col) for col in range(6)]
        if any(cell is None for cell in cells): raise RuntimeError('Ranking original ainda incompleto')
        raw.append(tuple(cell.text() for cell in cells)+(cells[1].data(Qt.UserRole),cells[3].toolTip()))
    return raw


# M4 C R1 — Diagnóstico Mineral: refinements scoped to this tab.
class _M4CR1Combo(_M4AR2OrderCombo):
    def showPopup(self):
        # The popup can be wider than the compact closed field; keep it on screen.
        screen=self.screen(); available=screen.availableGeometry() if screen else None
        width=max([self.width()]+[self.fontMetrics().horizontalAdvance(self.itemText(i))+56 for i in range(self.count())])
        if available is not None: width=min(width,available.width()-12)
        self.view().setMinimumWidth(max(1,width))
        super().showPopup()
        popup=self.view().window()
        if available is not None and popup is not self.window() and popup.windowType()==Qt.Popup:
            popup.resize(min(max(popup.width(),width),available.width()),popup.height())
            popup.move(max(available.left(),min(popup.x(),available.right()-popup.width()+1)),popup.y())


class _M4CRing(QWidget):
    def __init__(self,parent):
        super().__init__(parent); self._m4c_data=None; self._m4c_colors={}; self.setFixedSize(50,50)
    def assign(self,row,colors):
        self._m4c_data=row; self._m4c_colors=colors; self.update()
    def paintEvent(self,event):
        if not self._m4c_colors: return
        c=self._m4c_colors; row=self._m4c_data; p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            color=c[_m4c_tone(row['score'],row['provisional'])] if row else c['muted']
            _m4br3_ring(p,QRectF(5,5,40,40),row['score']/100 if row and row['score'] is not None else None,c['track'],color,3.5)
            f=QFont(self.font()); f.setPixelSize(12); f.setBold(True); p.setFont(f); p.setPen(QColor(color)); p.drawText(QRectF(self.rect()),Qt.AlignCenter,f"{row['rank']:02d}" if row else '—')
        finally: p.end()


class _M4CDelegate(QStyledItemDelegate):
    # Paint the full cell ourselves, avoiding the inherited Windows blue selection.
    def __init__(self,parent,colors):
        super().__init__(parent); self._m4c_c=colors
    def sizeHint(self,option,index):
        return QSize(super().sizeHint(option,index).width(),30)
    def paint(self,painter,option,index):
        c=self._m4c_c; col=index.column(); r=QRectF(option.rect); selected=bool(option.state & QStyle.State_Selected)
        hovered=bool(option.state & QStyle.State_MouseOver); row=index.data(int(Qt.UserRole)+1) or {}
        painter.save()
        try:
            painter.setClipRect(option.rect); painter.setRenderHint(QPainter.Antialiasing)
            painter.fillRect(r,QColor(c['selected'] if selected else c['hover'] if hovered else c['panel']))
            painter.setPen(QPen(QColor(c['line']),1)); painter.drawLine(QPointF(r.left(),r.bottom()-0.5),QPointF(r.right(),r.bottom()-0.5))
            if selected and col==0:
                painter.setPen(Qt.NoPen); painter.setBrush(QColor(c['cyan'])); painter.drawRoundedRect(QRectF(r.left()+1,r.top()+4,2,max(1,r.height()-8)),1,1)
            base=QFont(option.font); base.setPixelSize(12); base.setBold(False)
            def text(value,rect,color,bold=False,size=12,align=Qt.AlignCenter):
                font=QFont(base); font.setPixelSize(size); font.setBold(bold); painter.setFont(font); painter.setPen(QColor(color))
                value=painter.fontMetrics().elidedText(' '.join(str(value).split()),Qt.ElideRight,max(0,int(rect.width())))
                painter.drawText(rect,align|Qt.AlignVCenter,value)
            inner=r.adjusted(6,0,-6,0)
            if col==1:
                text(row.get('topic',''),QRectF(inner.left(),r.top()+1,inner.width(),15),c['text'],False,12,Qt.AlignLeft)
                text(row.get('discipline',''),QRectF(inner.left(),r.top()+15,inner.width(),14),c['muted'],False,11,Qt.AlignLeft)
            elif col==2:
                score=row.get('score'); tone=c[_m4c_tone(score,row.get('provisional',False))]; value=row.get('pct','—')
                # Fixed numeric and qualifier slots preserve the same 0–100 scale for every row.
                provisional=row.get('provisional',False)
                numeric=_m4c_re.sub(r'\s*·\s*prov\.\s*$','',value,flags=_m4c_re.I) if provisional else value
                font=QFont(base); font.setBold(True); painter.setFont(font)
                numberw=max(49,painter.fontMetrics().horizontalAdvance('100,0/100')+4)
                small=QFont(base); small.setPixelSize(10); small.setBold(False); painter.setFont(small)
                qualifierw=max(29,painter.fontMetrics().horizontalAdvance('prov.')+5)
                reserve=numberw+qualifierw+3
                trackw=inner.width()-reserve-9
                if score is not None and trackw>=15:
                    track=QRectF(inner.left(),r.center().y()-2.5,trackw,5); painter.setPen(Qt.NoPen); painter.setBrush(QColor(c['track'])); painter.drawRoundedRect(track,2.5,2.5)
                    if score>0:
                        painter.setBrush(QColor(c['bar_'+_m4c_tone(score,provisional)])); painter.drawRoundedRect(QRectF(track.left(),track.top(),track.width()*score/100,5),2.5,2.5)
                    text(numeric,QRectF(inner.right()-reserve,inner.top(),numberw,inner.height()),tone,True,12,Qt.AlignRight)
                    if provisional: text('prov.',QRectF(inner.right()-qualifierw,inner.top(),qualifierw,inner.height()),c['gold'],False,10,Qt.AlignLeft)
                else: text(value,inner,tone,True,12,Qt.AlignCenter)
            elif col==5:
                value=row.get('next','—'); tone,_=_m4c_date_state(value,datetime.now().date()); text(value,inner,c[tone],tone in ('gold','coral'))
            else:
                value=index.data(Qt.DisplayRole) or '—'; text(value,inner,c['muted'] if col in (0,4) else c['text'])
        finally: painter.restore()


class _PontosFracosM4C(QWidget):
    def __init__(self,parent,source,light=False):
        super().__init__(parent); self.setObjectName('m4cRoot'); self._m4c_source=source; self._m4c_rows=[]; self._m4c_signature=None; self._m4c_light=None
        root=QVBoxLayout(self); root.setContentsMargins(3,2,3,2); root.setSpacing(4)
        head=QHBoxLayout(); head.setSpacing(8); head.addWidget(self.label('Pontos fracos','Title')); head.addWidget(self.label('Diagnóstico do domínio acadêmico','Sub'),1); self._m4c_count=self.label('—','Sub'); head.addWidget(self._m4c_count); back=QPushButton('← Mapa curricular',self); back.clicked.connect(lambda *_:_m9_select_parent(self,'Mapa de domínio')); head.addWidget(back); root.addLayout(head)
        summary,sv=self.panel(); h=QHBoxLayout(); h.addWidget(self.label('Menores domínios calculáveis','Head'),1); h.addWidget(self.label('Todos os mensuráveis · perfil ativo','Sub')); sv.addLayout(h)
        hs=QHBoxLayout(); hs.setSpacing(7); self._m4c_cards=[]
        for i in range(3):
            if i:
                line=QFrame(summary); line.setObjectName('m4cLine'); line.setFixedWidth(1); hs.addWidget(line)
            cell=QWidget(summary); cell.setObjectName('m4cSummaryCell'); cell.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred); hl=QHBoxLayout(cell); hl.setContentsMargins(2,0,3,0); hl.setSpacing(8)
            ring=_M4CRing(cell); hl.addWidget(ring,0,Qt.AlignVCenter); vl=QVBoxLayout(); vl.setSpacing(1)
            val=self.label('—','Value'); provisional=self.label('Provisório','Qualifier'); provisional.hide(); topic=self.label('Sem registro','Topic'); discipline=self.label('—','Sub')
            for lab in (topic,discipline): lab.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
            value_line=QHBoxLayout(); value_line.setSpacing(6); value_line.addWidget(val); value_line.addWidget(provisional); value_line.addStretch(1)
            vl.addLayout(value_line); vl.addWidget(topic); vl.addWidget(discipline); hl.addLayout(vl,1); hs.addWidget(cell,1); self._m4c_cards.append((ring,val,topic,discipline,provisional))
        sv.addLayout(hs); root.addWidget(summary); summary.hide()
        panel,pl=self.panel(); controls=QHBoxLayout(); controls.setSpacing(5); controls.addWidget(self.label('Ranking de domínio','Head'),1)
        self._m4c_search=QLineEdit(panel); self._m4c_search.setObjectName('m4cSearch'); self._m4c_search.setPlaceholderText('Buscar disciplina ou tópico…'); self._m4c_search.setAccessibleName('Buscar disciplina ou tópico'); self._m4c_search.setMaximumWidth(265); self._m4c_search.setMinimumWidth(150); controls.addWidget(self._m4c_search,1)
        self._m4c_disc=_M4CR1Combo(panel,'#b0c2d0'); self._m4c_order=_M4CR1Combo(panel,'#b0c2d0')
        self._m4c_disc.setAccessibleName('Filtrar por disciplina'); self._m4c_order.setAccessibleName('Ordenar pontos fracos'); self._m4c_disc.setMinimumWidth(180); self._m4c_disc.setMaximumWidth(250); self._m4c_disc.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon); self._m4c_disc.setMinimumContentsLength(15); self._m4c_order.setMinimumWidth(160); self._m4c_order.setMaximumWidth(190)
        self._m4c_disc.addItem('Todas as disciplinas','')
        for label,key in (('Menor domínio','low'),('Menos revisões','reviews'),('Próxima revisão','next'),('Nome do tópico','name')): self._m4c_order.addItem(label,key)
        for combo in (self._m4c_disc,self._m4c_order): combo.setObjectName('m4cCombo'); controls.addWidget(combo)
        clear=QPushButton('Limpar',panel); clear.setObjectName('m4cClear'); clear.setAccessibleName('Limpar busca, filtro e ordenação'); controls.addWidget(clear); pl.addLayout(controls)
        self._m4c_table=table=QTableWidget(panel); table.setObjectName('m4cTable'); table.setColumnCount(6); table.setHorizontalHeaderLabels(['Pos.','Tópico / disciplina','Domínio (0–100)','Rev.','Última revisão','Próxima revisão']); table.setEditTriggers(QAbstractItemView.NoEditTriggers); table.setSelectionBehavior(QAbstractItemView.SelectRows); table.setSelectionMode(QAbstractItemView.SingleSelection); table.setAlternatingRowColors(False); table.setShowGrid(False); table.setMouseTracking(True); table.verticalHeader().hide(); table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed); table.verticalHeader().setMinimumSectionSize(30); table.verticalHeader().setDefaultSectionSize(30); table.setVerticalScrollMode(QAbstractItemView.ScrollPerItem); table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded); table.setMinimumHeight(100)
        hh=table.horizontalHeader(); hh.setFixedHeight(26); hh.setMinimumSectionSize(44); hh.setSectionResizeMode(1,QHeaderView.Stretch); table.horizontalHeaderItem(1).setTextAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        for col,width in ((0,44),(2,280),(3,52),(4,110),(5,116)): hh.setSectionResizeMode(col,QHeaderView.Fixed); table.setColumnWidth(col,width)
        pl.addWidget(table,1); self._m4c_empty=self.label('Nenhum tópico encontrado.','Sub'); self._m4c_empty.setAlignment(Qt.AlignCenter); self._m4c_empty.hide(); pl.addWidget(self._m4c_empty); root.addWidget(panel,1)
        footer=self.label('Pos.: ranking original  ·  Duplo clique: histórico  ·  Prov.: evidência baixa  ·  Datas: calendário, não confirmação de pendência.','Sub'); footer.setWordWrap(True); root.addWidget(footer)
        self._m4c_search.textChanged.connect(self.refresh_from_controls); self._m4c_disc.currentIndexChanged.connect(self.refresh_from_controls); self._m4c_order.currentIndexChanged.connect(self.refresh_from_controls); clear.clicked.connect(self.clear); table.cellDoubleClicked.connect(self.open_topic); self.apply_theme(light)

    def label(self,text,kind):
        l=QLabel(self); l.setObjectName('m4c'+kind); l.setTextFormat(Qt.PlainText); l.setText(text); return l
    def panel(self):
        f=QFrame(self); f.setObjectName('m4cPanel'); lay=QVBoxLayout(f); lay.setContentsMargins(9,5,9,5); lay.setSpacing(4); return f,lay
    def apply_theme(self,light):
        if self._m4c_light==light: return
        c=_m4b_palette(light); c.update(selected='#d1e3ed' if light else '#1b3544',hover='#e4eff5' if light else '#152c3a',bar_coral=c['coral'] if light else '#d58d85',bar_gold=c['gold'] if light else '#cbb27d',bar_text=c['cyan'],bar_muted=c['muted']); self._m4c_c=c
        self.setStyleSheet(f'''QWidget#m4cRoot {{background:{c['bg']};border:0;}}
        QFrame#m4cPanel {{background:{c['panel']};border:1px solid {c['line']};border-radius:8px;}}
        QFrame#m4cLine {{background:{c['line']};border:0;}}
        QWidget#m4cSummaryCell {{background:{c['panel']};border:0;}}
        QLabel#m4cQualifier {{background:transparent;color:{c['gold']};border:1px solid {c['gold']};border-radius:4px;padding:1px 4px;font-size:10px;font-weight:400;}}
        QLabel#m4cTitle,QLabel#m4cHead,QLabel#m4cTopic,QLabel#m4cSub,QLabel#m4cValue {{background:transparent;border:0;color:{c['text']};}}
        QLabel#m4cTitle {{font-size:20px;font-weight:700;}} QLabel#m4cHead {{font-size:14px;font-weight:700;}} QLabel#m4cTopic {{font-size:12px;font-weight:400;}} QLabel#m4cSub {{font-size:11px;color:{c['muted']};}} QLabel#m4cValue {{font-size:21px;font-weight:700;}}
        QTableWidget#m4cTable {{background:{c['panel']};color:{c['text']};border:0;selection-background-color:{c['selected']};selection-color:{c['text']};font-size:12px;}}
        QTableWidget#m4cTable QHeaderView::section {{background:{c['panel']};color:{c['muted']};border:0;border-bottom:1px solid {c['line']};padding:3px;font-size:12px;}}
        QLineEdit#m4cSearch,QComboBox#m4cCombo,QPushButton#m4cClear {{background:{c['panel']};color:{c['text']};border:1px solid {c['line']};border-radius:5px;padding:2px 7px;min-height:22px;font-size:12px;}}
        QComboBox#m4cCombo {{padding-right:23px;}} QComboBox#m4cCombo::drop-down {{subcontrol-origin:padding;subcontrol-position:top right;width:20px;border-left:1px solid {c['line']};background:{c['track']};}} QComboBox#m4cCombo::down-arrow {{image:none;width:0;height:0;}}
        QComboBox#m4cCombo QAbstractItemView {{background:{c['panel']};color:{c['text']};selection-background-color:{c['selected']};selection-color:{c['text']};}}
        QLineEdit#m4cSearch:focus,QComboBox#m4cCombo:focus,QPushButton#m4cClear:hover,QPushButton#m4cClear:focus {{border-color:{c['cyan']};}}''')
        for combo in (self._m4c_disc,self._m4c_order):
            combo._m4ar2_arrow_color=c['muted']; _m4b_style_combo(combo,c)
        for a in self._m4c_search.actions(): self._m4c_search.removeAction(a); a.deleteLater()
        self._m4c_search.addAction(_m4ar1_search_icon(c['muted']),QLineEdit.LeadingPosition)
        pal=self._m4c_table.palette()
        for pg in (QPalette.Active,QPalette.Inactive,QPalette.Disabled):
            pal.setColor(pg,QPalette.Highlight,QColor(c['selected'])); pal.setColor(pg,QPalette.HighlightedText,QColor(c['text']))
        self._m4c_table.setPalette(pal); self._m4c_table.setItemDelegate(_M4CDelegate(self._m4c_table,c)); self._m4c_light=light; self.refresh_summary(); self.refresh_table()

    def clear(self,*_):
        controls=(self._m4c_search,self._m4c_disc,self._m4c_order); states=[w.blockSignals(True) for w in controls]
        try: self._m4c_search.clear(); self._m4c_disc.setCurrentIndex(0); self._m4c_order.setCurrentIndex(0)
        finally:
            for w,old in zip(controls,states): w.blockSignals(old)
        self.refresh_from_controls()
    def refresh_from_controls(self,*_):
        self._m4c_disc.setToolTip(self._m4c_disc.currentText())
        self.refresh_table(reset_view=True)
    def read_and_refresh(self):
        raw=_m4c_read_source(self._m4c_source); signature=tuple(raw)
        if signature==self._m4c_signature:
            self._m4c_table.viewport().update(); return
        self._m4c_rows=_m4c_model(raw); prev=self._m4c_disc.currentData(); blocked=self._m4c_disc.blockSignals(True)
        try:
            self._m4c_disc.clear(); self._m4c_disc.addItem('Todas as disciplinas','')
            for name in sorted(set(r['discipline'] for r in self._m4c_rows),key=_m4a_key):
                self._m4c_disc.addItem(name,name); self._m4c_disc.setItemData(self._m4c_disc.count()-1,name,Qt.ToolTipRole)
            self._m4c_disc.setCurrentIndex(max(0,self._m4c_disc.findData(prev)))
        finally: self._m4c_disc.blockSignals(blocked)
        self._m4c_disc.setToolTip(self._m4c_disc.currentText()); self.refresh_summary(); self.refresh_table(); self._m4c_signature=signature
    def refresh_summary(self):
        top=_m4c_top(self._m4c_rows); c=self._m4c_c
        for i,(ring,val,topic,discipline,provisional) in enumerate(self._m4c_cards):
            row=top[i] if i<len(top) else None; ring.assign(row,c)
            val.setText(_m4c_re.sub(r'\s*·\s*prov\.\s*$','',row['pct'],flags=_m4c_re.I) if row else '—'); provisional.setVisible(bool(row and row['provisional'])); val.setStyleSheet(f"color:{c[_m4c_tone(row['score'],row['provisional'])] if row else c['muted']};background:transparent;border:0;font-size:21px;font-weight:700;")
            topic.setText(' '.join(row['topic'].split()) if row else 'Sem registro'); discipline.setText(' '.join(row['discipline'].split()) if row else '—')
            tip=(row['topic']+'\n'+row['discipline']+'\n'+row['pct']+('\n'+row['tip'] if row['tip'] else '')) if row else 'Sem domínio calculável'
            for w in (ring,val,topic,discipline,provisional): w.setToolTip(tip)
    def refresh_table(self,*_,reset_view=False):
        table=self._m4c_table; current=table.item(table.currentRow(),1) if table.currentRow()>=0 else None; oldid=current.data(Qt.UserRole) if current is not None and not reset_view else None
        rows=_m4c_filtered(self._m4c_rows,self._m4c_search.text(),self._m4c_disc.currentData(),self._m4c_order.currentData()); self._m4c_count.setText(f'{len(rows)} de {len(self._m4c_rows)} tópicos'); self._m4c_empty.setVisible(not rows)
        table.setUpdatesEnabled(False); selected=None
        try:
            table.clearContents(); table.setRowCount(len(rows))
            for i,row in enumerate(rows):
                vals=(f"{row['rank']:02d}",row['topic']+'\n'+row['discipline'],row['pct'],row['reviews'],row['last'],row['next'])
                for j,value in enumerate(vals):
                    item=QTableWidgetItem(value); item.setData(int(Qt.UserRole)+1,row); item.setTextAlignment(Qt.AlignLeft|Qt.AlignVCenter if j==1 else Qt.AlignCenter)
                    if j==1: item.setData(Qt.UserRole,row['id'])
                    tip=value
                    if j==2 and row['tip']: tip+='\n'+row['tip']
                    if j==5: tip+='\n'+_m4c_date_state(row['next'],datetime.now().date())[1]
                    item.setToolTip(tip); table.setItem(i,j,item)
                table.setRowHeight(i,30)
                if oldid is not None and row['id']==oldid: selected=i
            if reset_view:
                table.selectionModel().clear()
            elif selected is not None: table.selectRow(selected)
        finally: table.setUpdatesEnabled(True)
        if reset_view: table.scrollToTop()
    def open_topic(self,row,col):
        item=self._m4c_table.item(row,1)
        if item is None: return
        src=_m4c_source_row(self._m4c_source,item.data(Qt.UserRole))
        if src is not None: self._m4c_source.cellDoubleClicked.emit(src,1)


def _m4c_install(page,tema):
    # Called on next event-loop turn: main constructs Pontos fracos after styling the page.
    try:
        tabs=page.findChild(QTabWidget,'statisticsTabs')
        if tabs is None: return
        aba=next((tabs.widget(i) for i in range(tabs.count()) if tabs.tabText(i)=='Pontos fracos'),None)
        if aba is None: return
        light=normalizar_tema(tema)=='claro'
        existing=getattr(aba,'_m4c_view',None)
        if existing is not None: existing.apply_theme(light); return
        layout=aba.layout(); candidates=[w for w in aba.findChildren(QTableWidget) if w.parentWidget() is aba and w.columnCount()==6 and w.horizontalHeaderItem(0) is not None and w.horizontalHeaderItem(0).text()=='Disciplina' and w.horizontalHeaderItem(1).text()=='Tópico']
        if layout is None or len(candidates)!=1: return
        source=candidates[0]
        def widgets(lay):
            for i in range(lay.count()):
                item=lay.itemAt(i)
                if item.widget() is not None: yield item.widget()
                elif item.layout() is not None: yield from widgets(item.layout())
        originals=[(w,w.isHidden()) for w in widgets(layout)]; margins=layout.contentsMargins(); spacing=layout.spacing(); view=None
        def fallback():
            if view is not None: view.hide()
            for w,hidden in originals: w.setVisible(not hidden)
            layout.setContentsMargins(margins); layout.setSpacing(spacing)
        def log():
            import logging
            logging.getLogger(__name__).exception('Falha de apresentação M4 C; preservado ranking original')
        try:
            view=_PontosFracosM4C(aba,source,light); view.hide(); view.read_and_refresh(); layout.addWidget(view,1)
            timer=QTimer(view); timer.setSingleShot(True)
            def sync():
                try:
                    view.read_and_refresh()
                    for w,_ in originals: w.hide()
                    layout.setContentsMargins(0,0,0,0); layout.setSpacing(0); view.show()
                except Exception: fallback(); log()
            def schedule(*_): timer.start(0)
            timer.timeout.connect(sync); model=source.model()
            for signal in (model.dataChanged,model.rowsInserted,model.rowsRemoved,model.modelReset,model.layoutChanged): signal.connect(schedule)
            tabs.currentChanged.connect(schedule); aba._m4c_view=view; sync()
        except Exception:
            fallback()
            if view is not None: view.deleteLater()
            log()
    except RuntimeError:
        # Page disposed before deferred install.
        return
    except Exception:
        import logging
        logging.getLogger(__name__).exception('Falha de integração M4 C')


_m4c_style_original=aplicar_estilo_estatisticas_premium


def aplicar_estilo_estatisticas_premium(pagina: QWidget, tema='futurista'):
    _m4c_style_original(pagina,tema)
    QTimer.singleShot(0,lambda: _m4c_install(pagina,tema))

# M5 A — Inteligência Evolutiva. Read-only presentation of the original temporal engine.
from PySide6.QtWidgets import QDateEdit, QMenu, QMessageBox


def _m5a_number(value):
    try:
        v=float(value)
        return v if math.isfinite(v) else None
    except (TypeError,ValueError,OverflowError): return None


def _m5a_pct(value):
    v=_m5a_number(value)
    return v if v is not None and 0<=v<=100 else None


def _m5a_series(values,labels,percent):
    out=[]
    for value,label in zip(values,labels):
        v=_m5a_pct(value) if percent else _m5a_number(value)
        out.append((str(label),v if v is not None and v>=0 else None))
    return out


def _m5a_runs(series):
    runs=[]; run=[]
    for i,(_,v) in enumerate(series):
        if v is None:
            if run: runs.append(run); run=[]
        else: run.append((i,v))
    if run: runs.append(run)
    return runs


def _m5a_fmt(v):
    return '—' if v is None else f'{v:.1f}%'.replace('.',',')


def _m5a_delta(v):
    return '—' if v is None else 'Estável' if abs(v)<0.05 else f'{v:+.1f}'.replace('.',',')+' p.p.'


def _m5a_rows(data,topics=False):
    # Exactly the engine's original eligibility and order; no new threshold.
    rows=[r for r in data.get('topics' if topics else 'subjects',[]) if r['current']['attempts'] or r['previous']['attempts']]
    if topics: rows.sort(key=lambda r:(not r.get('comparable'),-abs(r['comparison']['accuracy'].get('delta_pp') or 0.0),r.get('subject','').casefold(),r.get('name','').casefold()))
    return rows


def _m5a_filter(rows,mode):
    return [r for r in rows if mode=='all' or bool(r.get('comparable'))==(mode=='yes')]


def _m5a_valid_delta(r):
    return _m5a_number(r['comparison']['accuracy'].get('delta_pp')) if r.get('comparable') else None


def _m5a_axis(rows):
    return max(1.,max((abs(v) for r in rows if (v:=_m5a_valid_delta(r)) is not None),default=0.))


def _m5a_palette(light):
    c=_m4b_palette(light); c['selected']='#dbe8f0' if light else '#1b3544'; return c


class _M5ACanvas(QWidget):
    def __init__(self,parent,c,coverage=False):
        super().__init__(parent); self._m5a_c=c; self._m5a_coverage=coverage; self._m5a_series_data=[]; self._m5a_reference=None
        self.setMinimumHeight(140 if coverage else 250); self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding if coverage else QSizePolicy.Preferred)
        if not coverage: self.setMaximumHeight(304)
    def sizeHint(self): return QSize(440,195 if self._m5a_coverage else 288)
    def assign(self,series,reference=None):
        self._m5a_series_data=series; self._m5a_reference=reference; self.update()
    def paintEvent(self,event):
        p=QPainter(self); c=self._m5a_c
        try:
            p.fillRect(self.rect(),QColor(c['panel'])); p.setRenderHint(QPainter.Antialiasing); p.setFont(QFont('Segoe UI',8)); p.setPen(QColor(c['muted']))
            series=self._m5a_series_data
            if not series: p.drawText(self.rect(),Qt.AlignCenter,'Sem registros disponíveis'); return
            left=43; right=self.width()-17; bottom=self.height()-20
            if right-left<40 or bottom<45: return
            count=len(series); block=(bottom-2)/count
            for k,(name,values,percent,tone) in enumerate(series):
                color=QColor(c[tone]); top=2+k*block+15; low=2+(k+1)*block-5; n=len(values); gap=(right-left)/max(1,n)
                p.setPen(QColor(c['text'])); p.drawText(QRectF(left,top-16,right-left,13),Qt.AlignLeft|Qt.AlignVCenter,name)
                if not any(v is not None for _,v in values):
                    p.setPen(QColor(c['muted'])); p.drawText(QRectF(left,top,right-left,max(1,low-top)),Qt.AlignCenter,'Sem dados registrados'); continue
                vmax=100 if percent else _escala_volume(math.ceil(max(v for _,v in values if v is not None)))
                def x(i): return left+gap*(i+.5)
                def y(v): return low-(low-top)*v/vmax
                for f in ((0,.25,.5,.75,1) if self._m5a_coverage else (0,.5,1)):
                    v=vmax*f; yy=y(v); p.setPen(QPen(QColor(c['line']),.8,Qt.DashLine)); p.drawLine(QPointF(left,yy),QPointF(right,yy)); p.setPen(QColor(c['muted'])); p.drawText(QRectF(0,yy-7,left-5,14),Qt.AlignRight|Qt.AlignVCenter,f'{v:g}'+('%' if percent else ''))
                if percent:
                    for run in _m5a_runs(values):
                        pts=[QPointF(x(i),y(v)) for i,v in run]
                        if len(pts)>1:
                            path=QPainterPath(pts[0]); area=QPainterPath(QPointF(pts[0].x(),low)); area.lineTo(pts[0])
                            for pt in pts[1:]: path.lineTo(pt); area.lineTo(pt)
                            area.lineTo(QPointF(pts[-1].x(),low)); area.closeSubpath(); g=QLinearGradient(0,top,0,low); a=QColor(color); a.setAlpha(48); b=QColor(color); b.setAlpha(0); g.setColorAt(0,a); g.setColorAt(1,b)
                            p.setPen(Qt.NoPen); p.setBrush(QBrush(g)); p.drawPath(area); p.setBrush(Qt.NoBrush); p.setPen(QPen(color,1.7,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin)); p.drawPath(path)
                        p.setPen(Qt.NoPen); p.setBrush(color)
                        if gap>=5 or len(pts)==1:
                            for pt in pts: p.drawEllipse(pt,2.1,2.1)
                    if k==0 and self._m5a_reference is not None:
                        yy=y(self._m5a_reference); ref=QColor(c['gold']); ref.setAlpha(150 if self._m5a_coverage else 255); p.setPen(QPen(ref,1,Qt.DashLine)); p.drawLine(QPointF(left,yy),QPointF(right,yy))
                    if self._m5a_coverage:
                        valid=[(i,v) for i,(_,v) in enumerate(values) if v is not None]
                        if valid:
                            i,v=valid[-1]; p.setPen(QPen(QColor(c['panel']),1.2)); p.setBrush(color); p.drawEllipse(QPointF(x(i),y(v)),4,4)
                else:
                    for i,(_,v) in enumerate(values):
                        if v is None or v<=0: continue
                        w=max(.5,min(18,gap*.52)); h=low-y(v); rect=QRectF(x(i)-w/2,low-h,w,h); g=QLinearGradient(rect.topLeft(),rect.bottomLeft()); g.setColorAt(0,QColor(_m9r2_mix(c[tone],c['text'],.25))); g.setColorAt(.32,color); g.setColorAt(1,QColor(_m9r2_mix(c[tone],c['panel'],.48))); p.setPen(Qt.NoPen); p.setBrush(QBrush(g)); rad=min(3,w/2,h/2); p.drawRoundedRect(rect,rad,rad)
                if k==count-1:
                    step=max(1,math.ceil(n/max(1,int((right-left)//76)))); inds=list(range(0,n,step))
                    if inds and n-1!=inds[-1]:
                        if len(inds)>1 and (n-1-inds[-1])*gap<60: inds[-1]=n-1
                        else: inds.append(n-1)
                    p.setPen(QColor(c['muted']))
                    for i in inds:
                        xx=max(34,min(self.width()-34,x(i))); p.drawText(QRectF(xx-34,bottom+1,68,15),Qt.AlignCenter,values[i][0])
        finally: p.end()


def _m5ar1_bounds(a,b):
    # Visible adaptive domain, always contains both values and at least 20 p.p.
    if a is None or b is None: return (0,100)
    lo=max(0,10*math.floor((min(a,b)-2)/10)); hi=min(100,10*math.ceil((max(a,b)+2)/10))
    while hi-lo<20:
        if lo>0: lo=max(0,lo-10)
        elif hi<100: hi=min(100,hi+10)
        else: break
    return lo,hi


def _m5ar1_coverage(series):
    values=[v for _,v in series if v is not None]
    return (values[-1],values[-1]-values[0] if len(values)>1 else None,max(values),len(values)) if values else (None,None,None,0)


def _m5ar1_int(n):
    return f'{int(n):,}'.replace(',','.')


def _m5ar1_text(text):
    import re
    return re.sub(r'(?<![\d.,])\d{4,}(?![\d.,])',lambda m:_m5ar1_int(m.group()),str(text))


def _m5ar2_order(rows,mode):
    """Presentation only: preserve all records, absent/invalid deltas last."""
    if mode=='original': return list(rows)
    def name(r): return (str(r.get('name','')).casefold(),str(r.get('subject','')).casefold())
    if mode=='name': return sorted(rows,key=name)
    def key(r):
        d=_m5a_valid_delta(r)
        return (d is None,0 if d is None else (-d if mode=='high' else d),name(r))
    return sorted(rows,key=key)


def _m5ar2_axis(rows):
    return float(math.ceil(_m5a_axis(rows)))


def _m5ar2_axis_text(axis):
    return f'{axis:.1f}'.replace('.',',').removesuffix(',0')


class _M5AR2Stack(QStackedWidget):
    """Inactive pages must not inflate the active page's minimum height."""
    def minimumSizeHint(self):
        w=self.currentWidget()
        return w.minimumSizeHint().expandedTo(w.minimumSize()) if w is not None else QSize(0,0)
    def sizeHint(self):
        w=self.currentWidget()
        return w.sizeHint().expandedTo(self.minimumSizeHint()) if w is not None else QSize(0,0)
    def setCurrentIndex(self,i):
        super().setCurrentIndex(i)
        for j in range(self.count()):
            policy=QSizePolicy.Expanding if j==self.currentIndex() else QSizePolicy.Ignored
            self.widget(j).setSizePolicy(policy,policy)
        if self.layout() is not None: self.layout().invalidate()
        self.updateGeometry()
        if self.parentWidget() is not None: self.parentWidget().updateGeometry()


class _M5AR2PeriodCombo(_M4AR2OrderCombo):
    """Native menu with all choices; no QComboBox popup scroller clipping."""
    def __init__(self,parent,c):
        super().__init__(parent,c['muted']); self.c=c
    def showPopup(self):
        c=self.c; menu=QMenu(self)
        menu.setStyleSheet(f"QMenu {{background:{c['panel']};color:{c['text']};border:1px solid {c['line']};padding:4px;}} QMenu::item {{padding:6px 23px 6px 9px;min-width:115px;}} QMenu::item:selected {{background:{c['hover']};color:{c['jade']};}}")
        actions=[]
        for i in range(self.count()):
            action=menu.addAction(self.itemText(i)); action.setCheckable(True); action.setChecked(i==self.currentIndex()); actions.append(action)
        if 0<=self.currentIndex()<len(actions): menu.setActiveAction(actions[self.currentIndex()])
        # QMenu positions itself in the screen's available geometry.
        chosen=menu.exec(self.mapToGlobal(self.rect().bottomLeft()))
        if chosen in actions: self.setCurrentIndex(actions.index(chosen))
        menu.deleteLater()


class _M5AR1Combo(_M4AR2OrderCombo):
    def showPopup(self):
        super().showPopup()
        QTimer.singleShot(0,self._fit_popup_safe)
    def _fit_popup_safe(self):
        try: self._fit_popup()
        except (RuntimeError,AttributeError,TypeError): pass
    def _fit_popup(self):
        view=self.view(); popup=view.window()
        if not view.isVisible() or popup is self.window() or popup.windowType()!=Qt.Popup: return
        screen=self.screen()
        if screen is None: return
        available=screen.availableGeometry(); top=self.mapToGlobal(self.rect().topLeft()); bottom=self.mapToGlobal(self.rect().bottomLeft()); row=max(28,view.sizeHintForRow(0))
        wanted=row*self.count()+12; below=available.bottom()-bottom.y(); above=top.y()-available.top(); use_below=below>=wanted or below>=above; height=min(wanted,below if use_below else above)
        if height<row+8: return
        width=min(available.width(),max(self.width(),popup.width(),view.sizeHintForColumn(0)+36)); x=max(available.left(),min(top.x(),available.right()-width+1)); y=bottom.y()+1 if use_below else top.y()-height
        popup.setGeometry(x,y,width,height)


class _M5AR1MetricIcon(QWidget):
    def __init__(self,parent,c,i):
        super().__init__(parent); self.c=c; self.i=i; self.value=None; self.tone='muted'; self.setFixedSize(38,38)
    def assign(self,value,tone): self.value=value; self.tone=tone; self.update()
    def paintEvent(self,event):
        p=QPainter(self)
        try:
            p.fillRect(self.rect(),QColor(self.c['panel'])); p.setRenderHint(QPainter.Antialiasing); color=QColor(self.c[self.tone]); r=QRectF(4,4,30,30)
            p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(self.c['track']),3)); p.drawEllipse(r)
            p.setPen(QPen(color,2.6,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            if self.i==0:
                if self.value is not None: p.drawArc(r,90*16,-round(360*16*self.value/100))
                p.drawEllipse(QRectF(14,14,10,10)); p.drawEllipse(QRectF(18,18,2,2))
            elif self.i==1:
                v=self.value
                if v is None or abs(v)<.05: p.drawLine(QPointF(11,19),QPointF(27,19))
                elif v>0: p.drawPolyline(QPolygonF([QPointF(11,24),QPointF(17,18),QPointF(21,21),QPointF(27,12),QPointF(27,19)]))
                else: p.drawPolyline(QPolygonF([QPointF(11,14),QPointF(17,20),QPointF(21,17),QPointF(27,26),QPointF(27,19)]))
            elif (self.i==3 and self.value) or (self.i==2 and self.value=='improvement'):
                p.drawPolyline(QPolygonF([QPointF(11,19),QPointF(17,25),QPointF(27,13)]))
            elif self.i==2 and self.value=='stable': p.drawLine(QPointF(12,19),QPointF(26,19))
            elif self.i==2 and self.value=='decline': p.drawPolyline(QPolygonF([QPointF(11,14),QPointF(18,20),QPointF(27,26),QPointF(27,19)]))
            else:
                p.drawLine(QPointF(19,11),QPointF(19,20)); p.drawPoint(QPointF(19,26))
        finally: p.end()


class _M5AR2CoverageIcon(_M5AR1MetricIcon):
    def paintEvent(self,event):
        if self.i<2: return super().paintEvent(event)
        p=QPainter(self)
        try:
            p.fillRect(self.rect(),QColor(self.c['panel'])); p.setRenderHint(QPainter.Antialiasing); p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(self.c['track']),3)); p.drawEllipse(QRectF(4,4,30,30)); p.setPen(QPen(QColor(self.c[self.tone]),1.8,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            if self.i==2:
                p.drawPolyline(QPolygonF([QPointF(13,27),QPointF(13,12),QPointF(25,12),QPointF(22,17),QPointF(25,21),QPointF(13,21)]))
            else:
                p.drawRoundedRect(QRectF(11,13,16,14),2,2); p.drawLine(QPointF(11,17),QPointF(27,17)); p.drawLine(QPointF(15,11),QPointF(15,15)); p.drawLine(QPointF(23,11),QPointF(23,15))
        finally: p.end()


class _M5ADumbbell(QWidget):
    def __init__(self,parent,c):
        super().__init__(parent); self._m5a_c=c; self._m5a_vals=(None,None,None); self.setFixedHeight(36)
    def assign(self,a,b,d): self._m5a_vals=(a,b,d); self.update()
    def paintEvent(self,event):
        p=QPainter(self); c=self._m5a_c; a,b,d=self._m5a_vals
        try:
            p.fillRect(self.rect(),QColor(c['panel'])); p.setRenderHint(QPainter.Antialiasing); p.setFont(QFont('Segoe UI',8)); p.setPen(QColor(c['muted']))
            if a is None or b is None or d is None: p.drawText(self.rect(),Qt.AlignCenter,'Sem comparação válida'); return
            lo,hi=_m5ar1_bounds(a,b); left=21; right=self.width()-21; y=13; x=lambda v:left+(right-left)*(v-lo)/(hi-lo)
            if right<=left: return
            color=c['jade'] if d>=.05 else c['coral'] if d<=-.05 else c['muted']; p.setPen(QPen(QColor(c['track']),4,Qt.SolidLine,Qt.RoundCap)); p.drawLine(QPointF(left,y),QPointF(right,y)); p.setPen(QPen(QColor(color),4,Qt.SolidLine,Qt.RoundCap)); p.drawLine(QPointF(x(a),y),QPointF(x(b),y)); p.setPen(QPen(QColor(c['muted']),2)); p.setBrush(QColor(c['panel'])); p.drawEllipse(QPointF(x(a),y),5,5); p.setPen(Qt.NoPen); p.setBrush(QColor(color)); p.drawEllipse(QPointF(x(b),y),4,4)
            p.setPen(QColor(c['muted']))
            for v in (lo,(lo+hi)/2,hi):
                xx=x(v); p.drawText(QRectF(xx-23,y+8,46,15),Qt.AlignCenter,f'{v:g}%')
        finally: p.end()


class _M5AR1Variations(QWidget):
    def __init__(self,parent,c):
        super().__init__(parent); self.c=c; self.rows=[]; self.axis=1.; self.setFixedHeight(105); self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
    def assign(self,rows):
        self.rows=rows[:3]; self.axis=_m5ar2_axis(rows); self.setToolTip('Escala simétrica: ±'+f'{self.axis:.1f}'.replace('.',',')+' p.p. · '+ '\n'.join(str(r['name'])+': '+_m5a_delta(_m5a_valid_delta(r)) for r in self.rows)); self.update()
    def paintEvent(self,event):
        p=QPainter(self); c=self.c
        try:
            p.fillRect(self.rect(),QColor(c['panel'])); p.setRenderHint(QPainter.Antialiasing); f=QFont('Segoe UI'); f.setPixelSize(11); p.setFont(f)
            if not self.rows: p.setPen(QColor(c['muted'])); p.drawText(self.rect(),Qt.AlignCenter,'Sem disciplinas comparáveis'); return
            h=min(31,(self.height()-15)/len(self.rows)); w=self.width()
            for i,r in enumerate(self.rows):
                d=_m5a_valid_delta(r); y=i*h; tone=c['jade'] if d>=.05 else c['coral'] if d<=-.05 else c['muted']; p.setPen(QColor(c['text'])); p.drawText(QRectF(0,y,w-92,15),Qt.AlignVCenter|Qt.AlignLeft,p.fontMetrics().elidedText(str(r['name']),Qt.ElideRight,max(0,w-92))); p.setPen(QColor(tone)); p.drawText(QRectF(w-90,y,90,15),Qt.AlignRight|Qt.AlignVCenter,_m5a_delta(d))
                if h>=22:
                    yy=y+20; mid=w/2; half=max(1,mid-3); p.setPen(QPen(QColor(c['track']),3,Qt.SolidLine,Qt.RoundCap)); p.drawLine(QPointF(2,yy),QPointF(w-2,yy)); p.setPen(QPen(QColor(c['muted']),1)); p.drawLine(QPointF(mid,yy-4),QPointF(mid,yy+4)); p.setPen(QPen(QColor(tone),5,Qt.SolidLine,Qt.RoundCap)); p.drawLine(QPointF(mid,yy),QPointF(mid+half*d/self.axis,yy))
            p.setPen(QColor(c['muted'])); a=_m5ar2_axis_text(self.axis); y=self.height()-14
            p.drawText(QRectF(0,y,w/3,13),Qt.AlignLeft|Qt.AlignVCenter,'−'+a+' p.p.'); p.drawText(QRectF(w/3,y,w/3,13),Qt.AlignCenter,'0'); p.drawText(QRectF(w*2/3,y,w/3,13),Qt.AlignRight|Qt.AlignVCenter,'+'+a+' p.p.')
        finally: p.end()


class _M5ADeltaDelegate(QStyledItemDelegate):
    def __init__(self,parent,c): super().__init__(parent); self._m5a_c=c
    def paint(self,p,option,index):
        c=self._m5a_c; r=QRectF(option.rect); sel=bool(option.state & QStyle.State_Selected); col=index.column(); table=self.parent(); delta_col=table.columnCount()-3
        p.save()
        try:
            p.setClipRect(option.rect); p.setRenderHint(QPainter.Antialiasing); p.fillRect(r,QColor(c['selected'] if sel else c['hover'] if option.state & QStyle.State_MouseOver else c['panel'])); p.setPen(QPen(QColor(c['line']),.7)); p.drawLine(QPointF(r.left(),r.bottom()-.5),QPointF(r.right(),r.bottom()-.5))
            if sel and col==0: p.fillRect(QRectF(r.left()+1,r.top()+4,2,r.height()-8),QColor(c['cyan']))
            text=' '.join(str(index.data(Qt.DisplayRole) or '—').split()); v=index.data(int(Qt.UserRole)+1); axis=index.data(int(Qt.UserRole)+2); tone=c['text']; inner=r.adjusted(6,0,-6,0); align=Qt.AlignLeft if col<(2 if table.columnCount()==7 else 1) else Qt.AlignCenter
            f=QFont(option.font); f.setPixelSize(12); f.setBold(False)
            if col==delta_col:
                tone=c['jade'] if v is not None and v>=.05 else c['coral'] if v is not None and v<=-.05 else c['muted']
                if v is not None and axis and inner.width()>=120:
                    graph=QRectF(inner.left(),inner.top(),inner.width()-76,inner.height()); mid=graph.center().x(); yy=r.center().y(); half=max(1,graph.width()/2-3); p.setPen(QPen(QColor(c['track']),1)); p.drawLine(QPointF(graph.left(),yy),QPointF(graph.right(),yy)); p.setPen(QPen(QColor(c['muted']),1)); p.drawLine(QPointF(mid,yy-5),QPointF(mid,yy+5)); p.setPen(QPen(QColor(tone),4,Qt.SolidLine,Qt.RoundCap)); p.drawLine(QPointF(mid,yy),QPointF(mid+half*max(-1,min(1,v/axis)),yy)); inner.setLeft(graph.right()+4); align=Qt.AlignRight
                f.setBold(v is not None)
            elif col==table.columnCount()-1: tone=c['jade'] if text=='Comparável' else c['muted']
            p.setFont(f); p.setPen(QColor(tone)); p.drawText(inner,align|Qt.AlignVCenter,p.fontMetrics().elidedText(text,Qt.ElideRight,max(0,int(inner.width()))))
        finally: p.restore()


def _m10_metric_style(c,tone):
    tint=c[tone]; start=_m9r2_mix(c['panel'],tint,.095); end=_m9r2_mix(c['panel'],c['bg'],.12); edge=_m9r2_mix(c['line'],tint,.30)
    return f"QFrame#m10MetricCard{{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {start},stop:1 {end});border:1px solid {edge};border-radius:9px;}}"

class _M10TrendIcon(_M5AR1MetricIcon):
    def __init__(self,parent,c,i):
        super().__init__(parent,c,i); self.setObjectName('m10TrendIcon'); self.setFixedSize(46,46)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
    def paintEvent(self,event):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing); p.scale(self.width()/38.,self.height()/38.); color=QColor(self.c[self.tone]); r=QRectF(6,6,26,26)
            p.setPen(QPen(QColor(_m9r2_mix(self.c['panel'],self.c[self.tone],.34)),.8))
            p.setBrush(QColor(_m9r2_mix(self.c['panel'],self.c[self.tone],.10))); p.drawRoundedRect(QRectF(1,1,36,36),10,10)
            p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(self.c['track']),3)); p.drawEllipse(r)
            p.setPen(QPen(color,2.6,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            if self.i==0:
                if self.value is not None: p.drawArc(r,90*16,-round(360*16*self.value/100))
                p.drawEllipse(QRectF(14,14,10,10)); p.drawEllipse(QRectF(18,18,2,2))
            elif self.i==1:
                v=self.value
                if v is None or abs(v)<.05: p.drawLine(QPointF(11,19),QPointF(27,19))
                elif v>0: p.drawPolyline(QPolygonF([QPointF(11,24),QPointF(17,18),QPointF(21,21),QPointF(27,12),QPointF(27,19)]))
                else: p.drawPolyline(QPolygonF([QPointF(11,14),QPointF(17,20),QPointF(21,17),QPointF(27,26),QPointF(27,19)]))
            elif (self.i==3 and self.value) or (self.i==2 and self.value=='improvement'):
                p.drawPolyline(QPolygonF([QPointF(11,19),QPointF(17,25),QPointF(27,13)]))
            elif self.i==2 and self.value=='stable': p.drawLine(QPointF(12,19),QPointF(26,19))
            elif self.i==2 and self.value=='decline': p.drawPolyline(QPolygonF([QPointF(11,14),QPointF(18,20),QPointF(27,26),QPointF(27,19)]))
            else:
                p.drawLine(QPointF(19,11),QPointF(19,20)); p.drawPoint(QPointF(19,26))
        finally: p.end()


class _TendenciasM5A(QWidget):
    def __init__(self,parent,owner,source,light):
        super().__init__(parent); self.setObjectName('m5aRoot'); self._m5a_owner=owner; self._m5a_source=source; self._m5a_c=_m5a_palette(light); self._m5a_last=None; self._m5a_rows_data=([],[]); c=self._m5a_c
        self.setStyleSheet(f'''QWidget#m5aRoot {{background:{c['bg']};border:none;}} QFrame#m5aPanel {{background:{c['panel']};border:1px solid {c['line']};border-radius:8px;}} QLabel#m5aTitle {{font-size:20px;font-weight:700;color:{c['text']};background:transparent;border:0;}} QLabel#m5aHead {{font-size:13px;font-weight:700;color:{c['text']};background:transparent;border:0;}} QLabel#m5aSub {{font-size:11px;color:{c['muted']};background:transparent;border:0;}} QLabel#m5aValue {{font-size:21px;font-weight:700;background:transparent;border:0;padding:0;}} QWidget#m10MetricStrip,QWidget#m10TrendHeader,QWidget#m10TrendIcon,QFrame#m5aNav {{background:transparent;border:0;}} QPushButton#m5aTab {{background:transparent;color:{c['muted']};border:0;border-bottom:2px solid transparent;border-radius:4px;padding:2px 10px;min-height:0px;font-size:12px;font-weight:600;}} QPushButton#m5aTab:checked {{background:{c['panel']};color:{c['text']};border-bottom:2px solid {c['cyan']};}} QPushButton#m5aTab:hover {{background:{c['hover']};color:{c['text']};}} QPushButton#m5aTab:focus {{border:1px solid {c['cyan']};border-bottom:2px solid {c['cyan']};}} QWidget#m5aPane {{background:{c['bg']};border:0;}} QFrame#m5aLine {{background:{c['line']};border:0;}} QComboBox#m5aCombo,QDateEdit#m5aDate,QPushButton#m5aButton {{background:{c['panel']};color:{c['text']};border:1px solid {c['line']};border-radius:5px;padding:3px 7px;min-height:20px;font-size:12px;}} QComboBox#m5aCombo {{padding-right:22px;}} QComboBox#m5aCombo::drop-down {{border:0;width:20px;}} QComboBox#m5aCombo::down-arrow {{image:none;}} QPushButton#m5aButton:hover,QPushButton#m5aButton:checked {{background:{c['hover']};border-color:{c['cyan']};}} QTableWidget#m5aTable {{background:{c['panel']};color:{c['text']};border:0;outline:0;selection-background-color:{c['selected']};selection-color:{c['text']};font-size:12px;}} QTableWidget#m5aTable QHeaderView::section {{background:{c['panel']};color:{c['muted']};border:0;border-bottom:1px solid {c['line']};font-size:11px;padding:3px;}}''')
        outer=QVBoxLayout(self); outer.setContentsMargins(0,0,0,0); outer.setSpacing(0)
        root=outer; root.setContentsMargins(3,2,3,2); root.setSpacing(4)
        head=QHBoxLayout(); head.setSpacing(6); head.addWidget(self.lab('Tendências','Title')); head.addWidget(self.lab('Inteligência evolutiva','Sub'),1); self._m5a_period_label=self.lab('—','Sub'); head.addWidget(self._m5a_period_label); self._m5a_period=_M5AR2PeriodCombo(self,c); self._m5a_period.setObjectName('m5aCombo'); self._m5a_period.setAccessibleName('Período de desempenho'); orig=owner.combo_periodo_evolucao
        for i in range(orig.count()): self._m5a_period.addItem(orig.itemText(i))
        self._m5a_period.setFixedWidth(132); self._m5a_period.setFixedHeight(28); head.addWidget(self._m5a_period); self._m5a_date_widgets=[]
        for name,src in [('De',owner.data_inicio_evolucao),('Até',owner.data_fim_evolucao)]:
            label=self.lab(name,'Sub'); edit=QDateEdit(); edit.setObjectName('m5aDate'); edit.setCalendarPopup(True); edit.setDisplayFormat(src.displayFormat()); edit.setDateRange(src.minimumDate(),src.maximumDate()); edit.setFixedWidth(112); edit.setFixedHeight(28); head.addWidget(label); head.addWidget(edit); self._m5a_date_widgets.append((label,edit,src)); edit.dateChanged.connect(src.setDate)
        refresh=QPushButton('Atualizar'); refresh.setObjectName('m5aButton'); refresh.setFixedHeight(28); head.addWidget(refresh); self._m9_trend_head=QWidget(self); self._m9_trend_head.setObjectName('m10TrendHeader'); head.setContentsMargins(0,0,0,0); self._m9_trend_head.setLayout(head); root.addWidget(self._m9_trend_head)
        self._m5a_period_label.setAlignment(Qt.AlignRight)
        self._m5a_period.currentTextChanged.connect(orig.setCurrentText); refresh.clicked.connect(lambda:owner.atualizar_evolucao_temporal()); self._m5a_metrics=[]; self._m5a_icons=[]
        # Keep hidden metric bindings, but no enclosing framed panel or nested opaque squares.
        panel=QWidget(self); panel.setObjectName('m10MetricStrip'); panel.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        row=QHBoxLayout(panel); row.setContentsMargins(0,0,0,0); row.setSpacing(6); self._m10_cards=[]
        for i,name in enumerate(('Desempenho atual','Comparação equivalente','Tendência recente por tentativas','Base da comparação')):
            cell=QFrame(panel); cell.setObjectName('m10MetricCard')
            cell.setStyleSheet(_m10_metric_style(c,'muted'))
            segment=QHBoxLayout(cell); segment.setContentsMargins(10,4,10,4); segment.setSpacing(9)
            ico=_M10TrendIcon(cell,c,i); self._m5a_icons.append(ico)
            col=QVBoxLayout(); col.setContentsMargins(0,0,0,0); col.setSpacing(0)
            col.addWidget(self.lab(name,'Sub')); val=self.lab('—','Value',True); sub=self.lab('—','Sub',True)
            col.addWidget(val); col.addWidget(sub); segment.addLayout(col,1); segment.addWidget(ico,0,Qt.AlignVCenter)
            self._m5a_metrics.append((val,sub)); self._m10_cards.append(cell)
            if i>=2: row.addWidget(cell,1)
            else: cell.hide()
        root.addWidget(panel); self._m9_trend_metrics=panel; self._m5a_methodology='Aguardando dados'; self._m5a_notice=self.lab('Aguardando dados','Sub'); self._m5a_notice.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Fixed)
        nav_frame=QFrame(); nav_frame.setObjectName('m5aNav'); nav=QHBoxLayout(nav_frame); nav.setContentsMargins(0,0,0,0); nav.setSpacing(3); self._m5a_nav=[]; self._m5a_stack=_M5AR2Stack(); self._m5a_stack.setObjectName('m5aPane')
        for i,name in enumerate(('Panorama','Comparações','Histórico da cobertura')):
            b=QPushButton(name); b.setObjectName('m5aTab'); b.setCheckable(True); b.setFixedHeight(27); b.setMinimumWidth(106 if i<2 else 140); b.clicked.connect(lambda checked=False,i=i:self.select_view(i)); nav.addWidget(b); self._m5a_nav.append(b)
        for name,mode in (('Erros e recuperação','erros'),('Simulados','simulados')):
            idx=len(self._m5a_nav); btn=QPushButton(name); btn.setObjectName('m5aTab'); btn.setCheckable(True); btn.setFixedHeight(27); btn.clicked.connect(lambda checked=False,i=idx:self.select_view(i)); nav.addWidget(btn); self._m5a_nav.append(btn)
        nav_row=QHBoxLayout(); nav_row.setSpacing(8); nav_frame.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed); nav_row.addWidget(nav_frame); nav_row.addStretch(1); nav_row.addWidget(self._m5a_notice); method=QPushButton('ⓘ Metodologia'); method.setObjectName('m5aButton'); method.setFixedHeight(26); method.clicked.connect(self.show_methodology); nav_row.addWidget(method); root.addLayout(nav_row); scroll=QScrollArea(self); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.NoFrame); scroll.setObjectName('m5aPane'); scroll.viewport().setObjectName('m5aPane'); scroll.setWidget(self._m5a_stack); self._m5a_scroll=scroll; self._m5ar2_reset_timer=QTimer(self); self._m5ar2_reset_timer.setSingleShot(True); self._m5ar2_reset_timer.timeout.connect(self._m5ar2_scroll_top); root.addWidget(scroll,1)
        pan=QWidget(); pan.setObjectName('m5aPane'); ph=QHBoxLayout(pan); ph.setContentsMargins(0,0,0,0); ph.setSpacing(5); self._m5a_pan_layout=ph
        p,lay=self.panel('Séries temporais · mesmo intervalo'); self._m5a_chart=_M5ACanvas(p,c); lay.addWidget(self._m5a_chart,1); self._m5a_reference_label=self.lab('Dias sem questões permanecem como lacunas.','Sub',True); lay.addWidget(self._m5a_reference_label); ph.addWidget(p,3,Qt.AlignTop)
        side=QWidget(); side.setObjectName('m5aPane'); sv=QVBoxLayout(side); sv.setContentsMargins(0,0,0,0); sv.setSpacing(5)
        p,lay=self.panel('Comparação entre períodos'); pair=QHBoxLayout(); pair.setSpacing(6); self._m5a_pair_values=[]; self._m5a_pair_counts=[]
        for label in ('Anterior','Atual'):
            col=QVBoxLayout(); col.setSpacing(1); col.addWidget(self.lab(label,'Sub')); v=self.lab('—','Value'); col.addWidget(v); sub=self.lab('—','Sub',True); col.addWidget(sub); pair.addLayout(col,1); self._m5a_pair_values.append(v); self._m5a_pair_counts.append(sub)
        col=QVBoxLayout(); col.setSpacing(1); col.addWidget(self.lab('Variação','Sub')); self._m5a_pair_delta=self.lab('—','Value'); col.addWidget(self._m5a_pair_delta); col.addWidget(self.lab('Pontos percentuais','Sub')); pair.addLayout(col,1)
        lay.addLayout(pair); self._m5a_dumbbell=_M5ADumbbell(p,c); lay.addWidget(self._m5a_dumbbell); self._m5a_pair_detail=self.lab('—','Sub',True); lay.addWidget(self._m5a_pair_detail); sv.addWidget(p,0)
        p,lay=self.panel('Maiores variações comparáveis'); self._m5a_summary=_M5AR1Variations(p,c); lay.addWidget(self._m5a_summary); b=QPushButton('Ver comparações →'); b.setObjectName('m5aButton'); b.setFixedHeight(26); b.clicked.connect(lambda:self.select_view(1)); lay.addWidget(b); sv.addWidget(p,0); sv.addStretch(1); ph.addWidget(side,2,Qt.AlignTop); self._m5a_stack.addWidget(pan)
        comp=QWidget(); comp.setObjectName('m5aPane'); cv=QVBoxLayout(comp); cv.setContentsMargins(0,0,0,0); cv.setSpacing(4); self._m5a_tables=[]; self._m5a_filters=[]; self._m5a_counts=[]; self._m5a_orders=[]
        comp_nav=QHBoxLayout(); self._m5a_comp_nav=[]; self._m5a_comp_stack=_M5AR2Stack(); self._m5a_comp_stack.setObjectName('m5aPane')
        for i,name in enumerate(('Por disciplina','Por tópico')):
            b=QPushButton(name); b.setObjectName('m5aTab'); b.setCheckable(True); b.setFixedHeight(26); b.clicked.connect(lambda checked=False,i=i:self.select_comparison(i)); comp_nav.addWidget(b); self._m5a_comp_nav.append(b)
        comp_nav.addStretch(); cv.addLayout(comp_nav); cv.addWidget(self._m5a_comp_stack,1)
        for i,headers in enumerate((['Disciplina','Atual','Anterior','Delta','Tentativas','Base'],['Disciplina','Tópico','Atual','Anterior','Delta','Tentativas','Base'])):
            p,lay=self.panel(); h=QHBoxLayout(); h.addWidget(self.lab('Evolução por disciplina' if i==0 else 'Comparação por tópico','Head'),1); count=self.lab('—','Sub'); h.addWidget(count); combo=self.combo(); combo.addItem('Todos','all'); combo.addItem('Comparáveis','yes'); combo.addItem('Base insuficiente','no'); combo.setFixedWidth(150); h.addWidget(combo); order=self.combo(); order.setAccessibleName('Ordenar comparação'); order.setFixedWidth(151)
            for text,key in (('Ordem original','original'),('Maior evolução','high'),('Maior queda','low'),('Nome','name')): order.addItem(text,key)
            h.addWidget(order); lay.addLayout(h); table=QTableWidget(); table.setObjectName('m5aTable'); table.setColumnCount(len(headers)); table.setHorizontalHeaderLabels(headers); table.setSelectionBehavior(QAbstractItemView.SelectRows); table.setSelectionMode(QAbstractItemView.SingleSelection); table.setEditTriggers(QAbstractItemView.NoEditTriggers); table.setMouseTracking(True); table.setShowGrid(False); table.verticalHeader().hide(); table.verticalHeader().setDefaultSectionSize(26); table.horizontalHeader().setFixedHeight(25); table.setMinimumHeight(120); table.setItemDelegate(_M5ADeltaDelegate(table,c)); hd=table.horizontalHeader(); hd.setSectionResizeMode(QHeaderView.Fixed)
            widths=([0,82,82,350,130,158] if i==0 else [190,0,75,75,290,115,145]); stretch=0 if i==0 else 1
            for j,w in enumerate(widths):
                if j==stretch: hd.setSectionResizeMode(j,QHeaderView.Stretch)
                else: table.setColumnWidth(j,w)
            for j in range(2 if i else 1): table.horizontalHeaderItem(j).setTextAlignment(Qt.AlignLeft|Qt.AlignVCenter)
            lay.addWidget(table,1); self._m5a_tables.append(table); self._m5a_filters.append(combo); self._m5a_counts.append(count); self._m5a_orders.append(order); combo.currentIndexChanged.connect(lambda _,i=i:self.fill_table(i)); order.currentIndexChanged.connect(lambda _,i=i:self.fill_table(i)); self._m5a_comp_stack.addWidget(p)
            if i: self._m5a_topics_note=self.lab('—','Sub',True); lay.addWidget(self._m5a_topics_note)
        self._m5a_stack.addWidget(comp); self.select_comparison(0)
        cov=QWidget(); cov.setObjectName('m5aPane'); vl=QVBoxLayout(cov); vl.setContentsMargins(0,0,0,0); vl.setSpacing(4); cp,cl=self.panel(); cr=QHBoxLayout(); self._m5a_cov_metrics=[]; self._m5a_cov_icons=[]
        for i,name in enumerate(('Cobertura mais recente','Variação observada','Maior cobertura histórica','Histórico observado')):
            if i: line=QFrame(); line.setObjectName('m5aLine'); line.setFixedWidth(1); cr.addWidget(line)
            segment=QHBoxLayout(); segment.setSpacing(6); ico=_M5AR2CoverageIcon(cp,c,i); segment.addWidget(ico); self._m5a_cov_icons.append(ico); col=QVBoxLayout(); col.setSpacing(1); col.addWidget(self.lab(name,'Sub')); value=self.lab('—','Value'); col.addWidget(value); segment.addLayout(col,1); cr.addLayout(segment,1); self._m5a_cov_metrics.append(value)
        cl.addLayout(cr); vl.addWidget(cp); p,lay=self.panel('Progresso do edital ao longo do tempo'); self._m5a_cov_note=self.lab('—','Sub',True); lay.addWidget(self._m5a_cov_note); self._m5a_cov=_M5ACanvas(p,c,True); lay.addWidget(self._m5a_cov,1); self._m5a_cov_range=self.lab('—','Sub',True); lay.addWidget(self._m5a_cov_range); vl.addWidget(p,1); self._m5a_stack.addWidget(cov)
        for mode in ('erros','simulados'):
            insight=_M9Insights(self,owner,mode,c); self._m5a_stack.addWidget(insight)
        self.select_view(0)
    def lab(self,text,kind='Sub',wrap=False):
        w=QLabel(str(text)); w.setObjectName('m5a'+kind); w.setTextFormat(Qt.PlainText); w.setWordWrap(wrap); w.setContentsMargins(0,0,0,0); w.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Maximum); return w
    def panel(self,title=None):
        f=QFrame(); f.setObjectName('m5aPanel'); l=QVBoxLayout(f); l.setContentsMargins(9,4,9,4); l.setSpacing(2)
        if title:l.addWidget(self.lab(title,'Head'))
        return f,l
    def combo(self):
        c=self._m5a_c; w=_M5AR1Combo(self,c['muted']); w.setObjectName('m5aCombo'); w.setView(_M4BPopupView(w,c)); w.setMaxVisibleItems(12); w.view().setMinimumHeight(0); return w
    def show_methodology(self):
        msg=QMessageBox(self); msg.setWindowTitle('Metodologia de Tendências'); msg.setIcon(QMessageBox.Information); msg.setTextFormat(Qt.PlainText); msg.setText(self._m5a_methodology); msg.setStandardButtons(QMessageBox.Ok); msg.exec()
    def select_view(self,i):
        self._m9_trend_head.setVisible(i<3); self._m9_trend_metrics.setVisible(i<3); self._m5a_notice.setVisible(i<3)
        self._m5a_stack.setCurrentIndex(i)
        for j,b in enumerate(self._m5a_nav): b.setChecked(i==j)
        self._m5a_scroll.verticalScrollBar().setValue(0); self._m5ar2_reset_timer.start(0)
    def _m5ar2_scroll_top(self):
        self._m5a_scroll.verticalScrollBar().setValue(0)
    def select_comparison(self,i):
        self._m5a_comp_stack.setCurrentIndex(i)
        for j,b in enumerate(self._m5a_comp_nav): b.setChecked(i==j)
        self._m5a_stack.updateGeometry(); self._m5ar2_scroll_top()
    def sync(self):
        o=self._m5a_owner; c=self._m5a_c; period=o.combo_periodo_evolucao.currentText(); previous=self._m5a_period.blockSignals(True); self._m5a_period.setCurrentText(period); self._m5a_period.blockSignals(previous)
        for label,edit,src in self._m5a_date_widgets:
            previous=edit.blockSignals(True); edit.setDate(src.date()); edit.blockSignals(previous); label.setVisible(period=='Personalizado'); edit.setVisible(period=='Personalizado')
        data=getattr(o,'dados_evolucao_temporal',None)
        if not isinstance(data,dict): return
        if not o.evolucao_periodo_label.text(): return
        signature=(id(data),o.evolucao_periodo_label.text(),o.evolucao_desempenho.text(),o.evolucao_topicos_aviso.text(),len(o.grafico_evolucao_desempenho.valores),len(o.grafico_evolucao_progresso.valores))
        if data is self._m5a_last and signature==self._m5a_signature: return
        # Source update is synchronous; copy only after it returns to the event loop.
        names=(('evolucao_desempenho','evolucao_desempenho_tendencia'),('evolucao_questoes_dia','evolucao_questoes_tendencia'),('evolucao_revisoes_dia','evolucao_revisoes_tendencia'),('evolucao_dias_estudados','evolucao_dias_tendencia'))
        d=_m5a_number(data['comparisons']['accuracy'].get('delta_pp')); official=data['official_performance_trend'].get('value'); ready=bool(data['sufficiency'].get('ready')); a=_m5a_pct(data['previous_metrics'].get('accuracy_rate')); b=_m5a_pct(data['current_metrics'].get('accuracy_rate'))
        tones=('jade','jade' if d is not None and d>0 else 'coral' if d is not None and d<0 else 'muted',{'improvement':'jade','decline':'coral','stable':'muted'}.get(official,'gold'),'cyan' if ready else 'gold')
        for i,((v,s),(vn,sn)) in enumerate(zip(self._m5a_metrics,names)):
            v.setText(getattr(o,vn).text()); s.setText('Janelas de tentativas · diferente da comparação por período' if i==2 else _m5ar1_text(getattr(o,sn).text())); s.setToolTip(getattr(o,sn).text()); self._m5a_icons[i].assign((b,d,official,ready)[i],tones[i]); v.setStyleSheet(f'color:{c[tones[i]]};font-size:{21 if i<2 else 19}px;font-weight:700;background:transparent;border:0;')
            card_style=_m10_metric_style(c,tones[i]); card=self._m10_cards[i]
            if card.styleSheet()!=card_style: card.setStyleSheet(card_style)
        self._m5a_period_label.setText(o.evolucao_periodo_label.text()); self._m5a_methodology=o.evolucao_estado_comparacao.text()+'\n\nTendência oficial (janelas de tentativas, não necessariamente igual à variação entre períodos): '+o.evolucao_revisoes_tendencia.text()+'\nDias sem questões permanecem como lacunas. Revisões: legado sem linhagem excluído. Cobertura: somente snapshots reais, sem backfill.'; valid=ready and d is not None; self._m5a_notice.setText('✓ Comparação válida' if valid else 'Comparação indisponível'); self._m5a_notice.setToolTip(self._m5a_methodology); self._m5a_notice.setStyleSheet(f'color:{c["jade" if valid else "gold"]};background:transparent;border:0;font-size:11px;')
        chart=[]
        for name,attr,percent,tone in [('Taxa de acerto (%)','grafico_evolucao_desempenho',True,'jade'),('Questões registradas','grafico_evolucao_questoes',False,'cyan'),('Revisões qualificadas','grafico_evolucao_revisoes',False,'muted')]:
            source=getattr(o,attr); chart.append((name,_m5a_series(source.valores,source.rotulos,percent),percent,tone))
        self._m5a_chart.assign(chart,a if ready and d is not None else None); self._m5a_reference_label.setText(('Linha champagne: anterior '+_m5a_fmt(a)+' · ' if ready and d is not None and a is not None else '')+'Dias sem questões permanecem como lacunas. Revisões: legado sem linhagem excluído.')
        for j,(value,sub,key,rate) in enumerate(zip(self._m5a_pair_values,self._m5a_pair_counts,('previous_metrics','current_metrics'),(a,b))):
            value.setText(_m5a_fmt(rate)); value.setStyleSheet(f'color:{c["muted" if j==0 else "jade"]};font-size:25px;font-weight:700;background:transparent;border:0;'); metric=data[key]; attempts=metric.get('attempts'); sub.setText(('—' if attempts is None else _m5ar1_int(attempts))+' tentativas')
        self._m5a_pair_delta.setText(_m5a_delta(d).replace(' p.p.','') if ready and d is not None else '—'); self._m5a_pair_delta.setStyleSheet(f'color:{c[tones[1] if ready else "muted"]};font-size:25px;font-weight:700;background:transparent;border:0;'); self._m5a_dumbbell.assign(a,b,d if ready else None); self._m5a_pair_detail.setText('Escala adaptativa · atual × anterior' if ready and d is not None else 'Sem comparação válida'); self._m5a_pair_detail.setToolTip(_m5ar1_text(o.evolucao_dias_tendencia.text())); self._m5a_rows_data=(_m5a_rows(data),_m5a_rows(data,True)); self._m5a_topics_note.setText(o.evolucao_topicos_aviso.text())
        ranked=sorted((r for r in self._m5a_rows_data[0] if _m5a_valid_delta(r) is not None),key=lambda r:-abs(_m5a_valid_delta(r))); self._m5a_summary.assign(ranked)
        for i in (0,1): self.fill_table(i)
        src=o.grafico_evolucao_progresso; series=_m5a_series(src.valores,src.rotulos,True); latest,change,peak,n=_m5ar1_coverage(series); self._m5a_cov.assign([('Cobertura de questões (%) · máximo '+_m5a_fmt(peak),series,True,'gold')],peak); progress=data.get('progress_history') or []; history='—' if not progress else str(progress[0]['date'])[8:10]+'/'+str(progress[0]['date'])[5:7]+' a '+str(progress[-1]['date'])[8:10]+'/'+str(progress[-1]['date'])[5:7];
        for idx,(label,value,tone) in enumerate(zip(self._m5a_cov_metrics,(_m5a_fmt(latest),_m5a_delta(change),_m5a_fmt(peak),history),('gold','jade' if change is not None and change>0 else 'coral' if change is not None and change<0 else 'muted','gold','cyan'))):
            self._m5a_cov_icons[idx].assign((latest,change,peak,history)[idx],tone); label.setText(value); label.setStyleSheet(f'color:{c[tone]};font-size:20px;font-weight:700;background:transparent;border:0;')
        self._m5a_cov_metrics[1].setToolTip('Última cobertura válida menos a primeira válida, em pontos percentuais. Exige dois registros.'); self._m5a_cov_metrics[3].setToolTip(f'{n} registros válidos'); self._m5a_cov_note.setText(o.evolucao_progresso_historico_aviso.text()); progress=data.get('progress_history') or []; self._m5a_cov_range.setText(('Histórico registrado: '+str(progress[0]['date'])+' — '+str(progress[-1]['date'])+' · ' if progress else '')+'Cobertura não equivale a desempenho; intervalo histórico independente do seletor de desempenho.'); self._m5a_last=data; self._m5a_signature=signature
    def fill_table(self,i):
        table=self._m5a_tables[i]; allrows=self._m5a_rows_data[i]; rows=_m5ar2_order(_m5a_filter(allrows,self._m5a_filters[i].currentData() or 'all'),self._m5a_orders[i].currentData() or 'original'); axis=_m5ar2_axis(allrows); self._m5a_counts[i].setText(f'{len(rows)} de {len(allrows)} · {sum(bool(r.get("comparable")) for r in allrows)} comparáveis · ±{_m5ar2_axis_text(axis)} p.p.'); self._m5a_counts[i].setToolTip(f'Escala simétrica das barras: ±{axis:.1f} p.p. (todos os registros comparáveis desta tabela)'.replace('.',',',1)); table.setUpdatesEnabled(False)
        try:
            table.clearContents(); table.setRowCount(len(rows))
            for j,r in enumerate(rows):
                now=r['current']; old=r['previous']; d=_m5a_valid_delta(r); raw=_m5a_number(r['comparison']['accuracy'].get('delta_pp')); delta=_m5a_delta(raw) if raw is not None else '—' if i else 'Dados insuficientes'; vals=([r.get('subject','—'),r.get('name','—')] if i else [r['name']])+[_m5a_fmt(_m5a_pct(now.get('accuracy_rate'))),_m5a_fmt(_m5a_pct(old.get('accuracy_rate'))),delta,f"{_m5ar1_int(now.get('attempts',0) or 0)} / {_m5ar1_int(old.get('attempts',0) or 0)}",'Comparável' if r.get('comparable') else 'Não comparável ainda' if i else 'Não comparável']
                for k,t in enumerate(vals):
                    item=QTableWidgetItem(t); item.setToolTip(t); item.setData(int(Qt.UserRole)+1,d); item.setData(int(Qt.UserRole)+2,axis); table.setItem(j,k,item)
                table.setRowHeight(j,26)
            table.clearSelection(); table.scrollToTop()
        finally: table.setUpdatesEnabled(True)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'_m5a_pan_layout'): self._m5a_pan_layout.setDirection(QBoxLayout.LeftToRight if self.width()>=820 else QBoxLayout.TopToBottom)


# M7 E2: visibility-scoped synchronization, with a coalesced Qt event path.
class _M7E2Sync(QObject):
    def __init__(self,view,tabs,aba,timer,callback,failed):
        super().__init__(view)
        self.view=view; self.tabs=tabs; self.aba=aba; self.timer=timer
        self.callback=callback; self.failed=failed
        self.pending=QTimer(self); self.pending.setSingleShot(True)
        self.pending.timeout.connect(self.flush)
        self.timer.timeout.connect(self.flush)
        view.installEventFilter(self)
    def visible(self):
        return not self.failed() and self.tabs.currentWidget() is self.aba and self.view.isVisible()
    def stop(self):
        self.pending.stop(); self.timer.stop()
    def active(self,*_):
        if self.visible():
            if not self.timer.isActive():self.timer.start()
            self.schedule()
        else:self.stop()
    def schedule(self,*_):
        if self.visible() and not self.pending.isActive():self.pending.start(0)
    def flush(self):
        if not self.visible():self.stop(); return
        # A periodic fallback and an already queued event need only one sync.
        self.pending.stop()
        self.callback()
        if self.failed():self.stop()
    def eventFilter(self,watched,event):
        if watched is self.view:
            if event.type()==QEvent.Type.Hide:self.stop()
            elif event.type()==QEvent.Type.Show:self.active()
        return False
    def watch(self,signal):
        signal.connect(self.schedule)
    def watch_table(self,table):
        model=table.model()
        for name in ('dataChanged','rowsInserted','rowsRemoved','columnsInserted','columnsRemoved','modelReset','layoutChanged'):
            self.watch(getattr(model,name))


def _m7e2_attach(view,tabs,aba,timer,callback,failed):
    gate=_M7E2Sync(view,tabs,aba,timer,callback,failed)
    view._m7e2_gate=gate
    tabs.currentChanged.connect(gate.active)
    return gate


def _m5a_install(page,tema):
    try:
        tabs=page.findChild(QTabWidget,'statisticsTabs')
        if tabs is None:return
        aba=next((tabs.widget(i) for i in range(tabs.count()) if tabs.tabText(i)=='Tendências'),None)
        if aba is None:return
        source=aba.findChild(QScrollArea,'evolutionScroll'); layout=aba.layout()
        if source is None or layout is None:return
        owner=page
        while owner is not None and not hasattr(owner,'combo_periodo_evolucao'): owner=owner.parentWidget()
        if owner is None:return
        if not source.isAncestorOf(owner.combo_periodo_evolucao):return
        light=normalizar_tema(tema)=='claro'; old=getattr(aba,'_m5a_view',None)
        if old is not None:
            if old._m5a_light==light and not getattr(old,'_m5a_failed',False):return
            old._m5a_timer.stop();
            try: tabs.currentChanged.disconnect(old._m5a_active)
            except (RuntimeError,TypeError): pass
            layout.removeWidget(old); old.hide(); old.deleteLater(); aba._m5a_view=None; source.show()
        view=None
        try:
            view=_TendenciasM5A(aba,owner,source,light); view._m5a_light=light; view.hide(); layout.addWidget(view,1); view.sync(); timer=QTimer(view); timer.setInterval(350); view._m5a_timer=timer
            def sync():
                if tabs.currentWidget() is not aba or not aba.isVisible():return
                try: view.sync()
                except Exception:
                    timer.stop(); view._m5a_failed=True; view.hide(); source.show(); import logging; logging.getLogger(__name__).exception('M5 A: retorno à apresentação original de Tendências')
            gate=_m7e2_attach(view,tabs,aba,timer,sync,lambda:getattr(view,'_m5a_failed',False))
            view._m5a_active=gate.active; aba._m5a_view=view; source.hide(); view.show(); gate.active()
        except Exception:
            if view is not None: view.hide(); view.deleteLater()
            source.show(); import logging; logging.getLogger(__name__).exception('M5 A: falha de instalação visual')
    except RuntimeError:return
    except Exception:
        import logging; logging.getLogger(__name__).exception('M5 A: falha de integração')


_m5a_style_original=aplicar_estilo_estatisticas_premium


def aplicar_estilo_estatisticas_premium(pagina: QWidget, tema='futurista'):
    _m5a_style_original(pagina,tema)
    QTimer.singleShot(0,lambda:_m5a_install(pagina,tema))

# M5 B — Evolução Estratégica. Presentation only: native widgets remain the
# authoritative source for values, filters, classifications and forecasts.
import re as _m5b_re
import unicodedata as _m5b_unicode
from datetime import date as _M5BDate


def _m5b_norm(value):
    return ''.join(c for c in _m5b_unicode.normalize('NFD',str(value).casefold()) if _m5b_unicode.category(c)!='Mn')


def _m5b_number(value):
    m=_m5b_re.match(r'^\s*([+-]?\d+(?:[.,]\d+)?)\s*(?:%|/100|$)',str(value))
    if not m:return None
    try:
        n=float(m.group(1).replace(',','.'))
        return n if math.isfinite(n) else None
    except (ValueError,OverflowError):return None


def _m5b_counts(value):
    m=_m5b_re.search(r'(\d+)\s+de\s+(\d+)',str(value))
    return tuple(map(int,m.groups())) if m else (None,None)


def _m5b_date(value):
    try:return datetime.strptime(str(value).strip(),'%d/%m/%Y').date()
    except (ValueError,TypeError):return None


def _m5b_dates(rows,window):
    dates=[(r[0],_m5b_date(r[2]),r[1]) for r in rows if len(r)>=3]
    valid=[d for _,d,_ in dates if d is not None]
    ends=_m5b_re.findall(r'\d{2}/\d{2}/\d{4}',str(window)); start=_m5b_date(ends[-1]) if ends else None
    if start is None or not valid:return [],None,None
    start=min(start,min(valid)); end=max(valid)
    if start==end:return [],None,None
    return dates,start,end


def _m5b_order(rows,mode,query=''):
    terms=_m5b_norm(query).split(); rows=[r for r in rows if all(t in _m5b_norm(r[0][0]) for t in terms)]
    if mode=='name':return sorted(rows,key=lambda r:_m5b_norm(r[0][0]))
    col={'topics':2,'questions':3,'evidence':4,'consolidated':5,'mastery':6}.get(mode)
    if col is None:return rows
    return sorted(rows,key=lambda r:(_m5b_number(r[0][col]) is None,-(_m5b_number(r[0][col]) or 0)))


def _m5b_read(table):
    rows=[]
    for i in range(table.rowCount()):
        cells=[table.item(i,j) for j in range(table.columnCount())]
        vals=[x.text() if x else '' for x in cells]; tips=[x.toolTip() if x else '' for x in cells]
        for j,x in enumerate(cells):
            if x is None:
                widget=table.cellWidget(i,j); rating=getattr(widget,'valor',None)
                if isinstance(rating,int) and 0<=rating<=5: vals[j]='★'*rating+'☆'*(5-rating); tips[j]=f'Importância: {rating}/5'
        rows.append((tuple(vals),tuple(tips),tuple(x.data(Qt.UserRole) if x else None for x in cells)))
    return rows


def _m5br2_domain_parts(text):
    parts=[v.strip() for v in _m5b_re.split(r'\s+[·•]\s+',str(text))]
    if len(parts) not in (2,3) or not _m5b_re.fullmatch(r'\d+(?:[.,]\d+)?\s*/\s*100',parts[0]):return None
    if len(parts)==3 and _m5b_norm(parts[2]) not in ('provisorio','prov.','prov'):return None
    return parts


def _m5br2_decimal(text):
    # Only standalone decimal values; do not transform dates, thousands or identifiers.
    return _m5b_re.sub(r'(?<![\d.,/])([+-]?\d+)\.(\d{1,2})(?![\d.,/])',r'\1,\2',str(text))


class _M5BRing(QWidget):
    def __init__(self,c,parent=None):
        super().__init__(parent); self.c=c; self.value=None; self.setFixedSize(190,190); self.setSizePolicy(QSizePolicy.Fixed,QSizePolicy.Fixed)
    def sizeHint(self):return QSize(190,190)
    def assign(self,value):
        if self.value!=value:self.value=value; self.update()
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); c=self.c; s=min(self.width(),self.height())-12; cx=self.width()/2; cy=self.height()/2; r=max(1,s*.39)
        p.setPen(QPen(QColor(c['track']),5)); p.setBrush(Qt.NoBrush); p.drawEllipse(QPointF(cx,cy),r,r)
        v=self.value
        if v is not None:
            pen=QPen(QColor(c['jade']),5); pen.setCapStyle(Qt.RoundCap); p.setPen(pen); p.drawArc(QRectF(cx-r,cy-r,2*r,2*r),90*16,-round(max(0,min(100,v))*57.6))
        for i in range(60):
            a=math.radians(i*6-90); u=r+5; z=u+(5 if i%5==0 else 2); p.setPen(QPen(QColor(c['cyan'] if v is not None and i/60*100<v else c['track']),1)); p.drawLine(QPointF(cx+u*math.cos(a),cy+u*math.sin(a)),QPointF(cx+z*math.cos(a),cy+z*math.sin(a)))
        p.setPen(QColor(c['muted'])); p.setFont(QFont('Segoe UI',8)); p.drawText(QRectF(cx-r-5,cy-34,2*r+10,16),Qt.AlignCenter,'INICIADOS')
        f=QFont('Segoe UI'); f.setPixelSize(max(24,round(s*.22))); f.setBold(True); p.setFont(f); p.setPen(QColor(c['jade'])); p.drawText(QRectF(cx-r,cy-17,2*r,54),Qt.AlignCenter,'—' if v is None else f'{v:.0f}%'); p.end()


class _M5BDelegate(QStyledItemDelegate):
    def __init__(self,table,c,bars,semantic):super().__init__(table); self.c=c; self.bars=bars; self.semantic=semantic
    def paint(self,p,opt,index):
        c=self.c; r=QRectF(opt.rect); col=index.column(); text=str(index.data(Qt.DisplayRole) or ''); p.save(); p.setClipRect(r); p.setRenderHint(QPainter.Antialiasing)
        group=bool(index.data(int(Qt.UserRole)+3)); selected=bool(opt.state & QStyle.State_Selected); bg=c['selected'] if selected else c['hover'] if group else c['panel']; p.fillRect(r,QColor(bg)); p.setPen(QPen(QColor(c['line']),1)); p.drawLine(r.bottomLeft(),r.bottomRight()); color=c['text']; align=Qt.AlignVCenter| (Qt.AlignLeft if col==0 or col in self.semantic else Qt.AlignHCenter); f=QFont(opt.font); f.setPixelSize(12); f.setBold(group); p.setFont(f)
        if group: color=c['jade']; align=Qt.AlignVCenter|Qt.AlignLeft
        elif col in self.semantic:
            n=_m5b_norm(text); color=c['coral'] if n in ('critico','nao iniciado','insuficiente') else c['gold'] if n in ('atencao','baixa','em andamento','em consolidacao') or 'provisorio' in n else c['jade'] if n in ('consolidado','alta') else c['cyan'] if n in ('monitorar','moderada') else c['text']
        if '★' in text or '☆' in text: color=c['gold']
        table=self.parent()
        if table.property('m5br1Alerts'):
            if col==5 and text.strip() not in ('','—','-','0','0 d'):color=c['coral']
            if col in (1,2):align=Qt.AlignVCenter|Qt.AlignLeft
        if table.property('m5br2Scenarios'):
            if col in (1,3):text=_m5br2_decimal(text)
            current='atual' in _m5b_norm(index.sibling(index.row(),0).data(Qt.DisplayRole))
            if current:
                if not selected:p.fillRect(r,QColor(c['hover'])); p.setPen(QPen(QColor(c['line']),1)); p.drawLine(r.bottomLeft(),r.bottomRight())
                if col in (0,1,2):color=c['gold']; f.setBold(True); p.setFont(f)
        if table.property('m5br1Topics') and col==4 and not group:
            parts=_m5br2_domain_parts(text); fm=p.fontMetrics(); x=r.left()+6; right=r.right()-6
            if parts:
                score,classification=parts[:2]; provisional=parts[2] if len(parts)==3 else ''
                v=_m5b_number(score); score_w=fm.horizontalAdvance(score)+8
                badge_w=fm.horizontalAdvance(provisional)+12 if provisional else 0
                class_w=fm.horizontalAdvance(classification)+8
                # On narrow cells preserve the original text with its full tooltip.
                if right-x>=score_w+class_w+badge_w:
                    p.setPen(QColor(c['purple'])); p.drawText(QRectF(x,r.top(),score_w,r.height()),Qt.AlignLeft|Qt.AlignVCenter,score); x+=score_w
                    if v is not None and 0<=v<=100 and right-x>=class_w+badge_w+42:
                        track=QRectF(x,r.center().y()-2,30,4); p.setPen(Qt.NoPen); p.setBrush(QColor(c['track'])); p.drawRoundedRect(track,2,2); p.setBrush(QColor(c['purple'])); p.drawRoundedRect(QRectF(track.x(),track.y(),30*v/100,4),2,2); x+=38
                    p.setPen(QColor(c['text'])); p.drawText(QRectF(x,r.top(),class_w,r.height()),Qt.AlignLeft|Qt.AlignVCenter,classification); x+=class_w
                    if provisional:
                        badge=QRectF(x,r.center().y()-9,badge_w,18); p.setPen(QPen(QColor(c['gold']),1)); p.setBrush(Qt.NoBrush); p.drawRoundedRect(badge,4,4); p.drawText(badge,Qt.AlignCenter,provisional)
                    p.restore(); return
        if not group and col in self.bars and (v:=_m5b_number(text)) is not None and 0<=v<=100 and r.width()>75:
            tone=c[self.bars[col]];
            if isinstance(self.parent(),QTableWidget) and self.parent().property('m5bDiscipline') and col in (2,3,4):
                radius=10; center=QPointF(r.center().x()-24,r.center().y()); p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(c['track']),2)); p.drawEllipse(center,radius,radius); pen=QPen(QColor(tone),2); pen.setCapStyle(Qt.RoundCap); p.setPen(pen); p.drawArc(QRectF(center.x()-radius,center.y()-radius,2*radius,2*radius),90*16,-round(v*57.6)); p.setPen(QColor(tone)); p.drawText(QRectF(center.x()+13,r.top(),r.width()/2,r.height()),Qt.AlignLeft|Qt.AlignVCenter,text); p.restore(); return
            width=max(12,r.width()-62); x=r.left()+6; y=r.center().y()-2; p.setPen(Qt.NoPen); p.setBrush(QColor(c['track'])); p.drawRoundedRect(QRectF(x,y,width,4),2,2); p.setBrush(QColor(tone)); p.drawRoundedRect(QRectF(x,y,width*v/100,4),2,2); p.setPen(QColor(tone)); p.drawText(QRectF(x+width+3,r.top(),r.width()-width-10,r.height()),Qt.AlignRight|Qt.AlignVCenter,text); p.restore(); return
        if not group and index.data(int(Qt.UserRole)+5):
            first,second=text.split('\n',1); p.setPen(QColor(c['text'])); p.drawText(r.adjusted(6,1,-6,-r.height()/2),Qt.AlignVCenter|Qt.AlignLeft,p.fontMetrics().elidedText(first,Qt.ElideRight,max(0,int(r.width()-12)))); f.setPixelSize(10); p.setFont(f); p.setPen(QColor(c['muted'])); p.drawText(r.adjusted(6,r.height()/2,-6,-1),Qt.AlignVCenter|Qt.AlignLeft,p.fontMetrics().elidedText(second,Qt.ElideRight,max(0,int(r.width()-12)))); p.restore(); return
        p.setPen(QColor(color)); text=p.fontMetrics().elidedText(text,Qt.ElideRight,max(0,int(r.width()-12))); p.drawText(r.adjusted(6,0,-6,0),align,text); p.restore()


class _M5BTimeline(QWidget):
    def __init__(self,c,parent=None):
        super().__init__(parent); self.c=c; self.rows=[]; self.window=''; self.setFixedHeight(102); self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
    def assign(self,rows,window):
        if self.rows!=rows or self.window!=window:self.rows=rows; self.window=window; self.update()
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); c=self.c; rows,start,end=_m5b_dates(self.rows,self.window); p.setFont(QFont('Segoe UI',8)); p.setPen(QColor(c['muted']))
        if not rows or self.width()<260:
            p.drawText(self.rect(),Qt.AlignCenter,'Sem datas suficientes para representar os cenários.' if not rows else 'Consulte as datas na tabela.'); p.end(); return
        x=112; width=max(1,self.width()-226); span=(end-start).days
        # Real date scale, including the observed date and the latest scenario.
        def pos(d):return x+width*(d-start).days/span
        ticks=4 if width>=420 else 2
        for i in range(ticks+1):
            d=start+_m4c_timedelta(days=round(span*i/ticks)); dx=pos(d)
            p.setPen(QPen(QColor(c['line']),1,Qt.DotLine)); p.drawLine(QPointF(dx,5),QPointF(dx,74)); p.setPen(QColor(c['muted']))
            p.drawText(QRectF(dx-38,79,76,18),Qt.AlignCenter,d.strftime('%d/%m/%y'))
        for i,(name,d,rate) in enumerate(rows[:3]):
            y=14+i*25; tone=c['gold'] if 'atual' in _m5b_norm(name) else c['jade'] if 'acelerado' in _m5b_norm(name) else c['muted']; f=QFont('Segoe UI',8); f.setBold('atual' in _m5b_norm(name)); p.setFont(f); p.setPen(QColor(tone if f.bold() else c['text'])); p.drawText(QRectF(0,y-9,108,18),Qt.AlignVCenter,name)
            p.setPen(QPen(QColor(c['track']),3,Qt.SolidLine,Qt.RoundCap)); p.drawLine(QPointF(x,y),QPointF(x+width,y))
            if d is not None:
                dx=pos(d); p.setPen(QPen(QColor(tone),3,Qt.SolidLine,Qt.RoundCap)); p.drawLine(QPointF(x,y),QPointF(dx,y)); p.setPen(Qt.NoPen); halo=QColor(tone); halo.setAlpha(45); p.setBrush(halo); p.drawEllipse(QPointF(dx,y),7,7); p.setBrush(QColor(tone)); p.drawEllipse(QPointF(dx,y),3.5,3.5); p.setPen(QColor(tone)); p.drawText(QRectF(x+width+10,y-9,100,18),Qt.AlignVCenter,d.strftime('%d/%m/%Y'))
            else:p.setPen(QColor(c['muted'])); p.drawText(QRectF(x+width+10,y-9,100,18),Qt.AlignVCenter,'—')
        p.end()


class _ProgressoM5B(QWidget):
    def __init__(self,parent,o,light):
        super().__init__(parent); self.o=o; self.light=light; self.c=c=_m5a_palette(light); c['purple']='#655a96' if light else '#a5a3d3'; self.setObjectName('m5bRoot'); self.cache={}; self.proxies=[]; self.searches=[]; self.collapsed=set(); self._syncing=False; self.page_scrolls={}
        self.setStyleSheet(f'''QWidget#m5bRoot {{background:{c['bg']};}} QFrame#m5bPanel,QFrame#m5bNav {{background:{c['panel']};border:1px solid {c['line']};border-radius:7px;}} QLabel#m5bLabel {{color:{c['muted']};background:transparent;border:0;font-size:11px;padding:0;margin:0;min-height:0px;}} QLabel#m5bHead {{color:{c['text']};background:transparent;border:0;font-size:13px;font-weight:700;padding:0;margin:0;min-height:0px;}} QPushButton#m5bButton,QLineEdit#m5bSearch,QComboBox#m5bCombo {{background:{c['panel']};color:{c['text']};border:1px solid {c['line']};border-radius:4px;padding:3px 7px;margin:0;min-height:24px;font-size:12px;}} QComboBox#m5bCombo {{padding-right:22px;}} QComboBox#m5bCombo::drop-down {{border:0;width:20px;}} QComboBox#m5bCombo::down-arrow {{image:none;}} QPushButton#m5bButton:hover,QPushButton#m5bButton:checked {{background:{c['hover']};border-color:{c['cyan']};}} QPushButton#m5bTab {{background:transparent;color:{c['muted']};border:0;border-bottom:2px solid transparent;padding:4px 14px;margin:0;min-height:24px;font-size:12px;}} QPushButton#m5bTab:checked {{background:{c['hover']};color:{c['text']};border-bottom:2px solid {c['cyan']};}} QTableWidget#m5bTable {{background:{c['panel']};color:{c['text']};border:0;outline:0;selection-background-color:{c['hover']};}} QTableWidget#m5bTable QHeaderView::section {{background:{c['panel']};color:{c['muted']};border:0;border-bottom:1px solid {c['line']};font-size:11px;padding:2px 6px;}} QPushButton#m5br1Action {{background:transparent;color:{c['cyan']};border:1px solid {c['line']};border-radius:4px;padding:3px 10px;margin:0;min-height:22px;font-size:12px;}} QPushButton#m5br1Action:hover,QPushButton#m5br1Action:focus {{background:{c['hover']};border-color:{c['cyan']};}}''')
        root=QVBoxLayout(self); root.setContentsMargins(3,2,3,2); root.setSpacing(6); head=QHBoxLayout(); head.setSpacing(12); head.addWidget(self.label('Domínio e Edital','Head',size=20)); head.addWidget(self.label('Evolução estratégica do edital'),1); self.total=self.label('—'); head.addWidget(self.total); head.addWidget(self.button('ⓘ Critérios',lambda:o.progresso_criterios_botao.click())); root.addLayout(head)
        nav=QHBoxLayout(); frame=QFrame(); frame.setObjectName('m5bNav'); nl=QHBoxLayout(frame); nl.setContentsMargins(1,0,1,0); nl.setSpacing(0); self.nav=[]; self.stack=_M5AR2Stack()
        for i,name in enumerate(('Panorama','Lacunas','Base por disciplina','Revisões por tópico','Projeções')):
            b=self.button(name,lambda _,i=i:self.select(i),True,'m5bTab'); self.nav.append(b); nl.addWidget(b)
        nav.addWidget(frame); nav.addStretch(); root.addLayout(nav)
        root.addWidget(self.stack,1)
        # Panorama
        page,pl=self.page(); top=QHBoxLayout(); p,l=self.panel('Avanço curricular'); p.setMinimumHeight(244); row=QHBoxLayout(); row.setSpacing(16); self.ring=_M5BRing(c); row.addWidget(self.ring,0,Qt.AlignCenter); col=QVBoxLayout(); col.setSpacing(5); col.addStretch(); col.addWidget(self.label('Tópicos iniciados')); self.started=self.label('—',size=21,tone='jade'); col.addWidget(self.started); col.addWidget(self.label('Ainda não iniciados')); self.remaining=self.label('—',size=21,tone='gold'); col.addWidget(self.remaining); col.addWidget(self.action('Explorar tópicos →',lambda:self.select(3)),0,Qt.AlignLeft); col.addStretch(); row.addLayout(col,1); l.addLayout(row,1); top.addWidget(p,5)
        p,l=self.panel('Dimensões da aprendizagem'); p.setMinimumHeight(244); l.setSpacing(4); self.dim=[]
        for title,tone in [('Cobertura de questões','cyan'),('Evidência suficiente','jade'),('Consolidação','gold'),('Índice de domínio','purple')]:
            h=QHBoxLayout(); h.setSpacing(5); h.addWidget(self.label(title),1); value=self.label('—',size=16,tone=tone); h.addWidget(value); l.addLayout(h); bar=self.bar(tone); l.addWidget(bar); detail=self.label('—',wrap=True); l.addWidget(detail); self.dim.append((value,bar,detail))
        top.addWidget(p,7); pl.addLayout(top); lower=QHBoxLayout(); p,l=self.panel('Radar de lacunas'); p.setMinimumHeight(128); l.setSpacing(5); h=QHBoxLayout(); self.pan_alert=[]
        for title,tone in [('Críticos','coral'),('Atenção','gold'),('Monitorar','cyan')]:
            v=QVBoxLayout(); v.addWidget(self.label(title)); val=self.label('—',size=23,tone=tone); v.addWidget(val); h.addLayout(v,1); self.pan_alert.append(val)
        l.addLayout(h); self.overdue=self.label('—',tone='coral'); h=QHBoxLayout(); h.addWidget(self.overdue,1); h.addWidget(self.action('Analisar lacunas →',lambda:self.select(1))); l.addLayout(h); lower.addWidget(p,6)
        p,l=self.panel('Horizonte de cobertura · tópicos iniciados'); p.setMinimumHeight(128); l.setSpacing(5); self.pan_date=self.label('—',size=22,tone='gold',wrap=True); l.addWidget(self.pan_date); self.pan_rate=self.label('—',wrap=True); l.addWidget(self.pan_rate); h=QHBoxLayout(); h.addWidget(self.label('Estimativa, não garantia.'),1); h.addWidget(self.action('Ver projeções →',lambda:self.select(4))); l.addLayout(h); lower.addWidget(p,5); pl.addLayout(lower); pl.addWidget(self.label('Cobertura, evidência, consolidação e domínio são dimensões distintas.')); pl.addStretch(1)
        # Lacunas
        page,pl=self.page(); p,l=self.panel('Lacunas do conteúdo'); h=QHBoxLayout(); self.gaps={}
        for key,title,tone in [('not_started','Não iniciados','gold'),('started_insufficient_evidence','Amostra insuficiente','muted'),('low_evidence','Evidência baixa','gold'),('sufficient_evidence_not_consolidated','Suficiente, não consolidado','cyan'),('overdue_review','Revisões vencidas','coral')]:
            v=QVBoxLayout(); v.addWidget(self.label(title,wrap=True)); val=self.label('—',size=20,tone=tone); v.addWidget(val); h.addLayout(v,1); self.gaps[key]=val
        l.addLayout(h); pl.addWidget(p); p,l=self.panel(); h=QHBoxLayout(); self.alert_buttons={}
        for key in o.alertas_filtros_botoes_r2:
            b=self.button(key,lambda _,k=key:self.change(o.alertas_filtro_nivel,k),True); h.addWidget(b); self.alert_buttons[key]=b
        h.addStretch(); l.addLayout(h); h=QHBoxLayout(); h.addWidget(self.search(o.alertas_busca),1); h.addWidget(self.proxy(o.alertas_filtro_tipo)); l.addLayout(h)
        self.alert_table=self.table(['Nível','Tópico / disciplina','Motivo','Última','Próxima','Atraso','% atual','Importância'],[86,0,320,90,90,54,70,90],{}, {0,2}); self.alert_table.setProperty('m5br1Alerts',True); self.alert_table.cellDoubleClicked.connect(lambda r,col:self.open_native(self.alert_table,r,o.tabela_alertas_conteudo,2,o.abrir_topico_alerta)); l.addWidget(self.alert_table,1); self.alert_empty=self.label(''); l.addWidget(self.alert_empty); pl.addWidget(p,1); pl.addWidget(self.label('As categorias de lacunas podem se sobrepor. Duplo clique: abrir tópico.'))
        # Disciplinas
        page,pl=self.page(); p,l=self.panel(); h=QHBoxLayout(); h.addWidget(self.label('Avanço por disciplina','Head'),1); self.disc_count=self.label('—'); h.addWidget(self.disc_count); self.disc_search=QLineEdit(); self.disc_search.setObjectName('m5bSearch'); self.disc_search.setPlaceholderText('Buscar disciplina...'); self.disc_search.setClearButtonEnabled(True); self.disc_search.setFixedHeight(32); self.disc_search.textChanged.connect(lambda _:self.refresh_disc(True)); self.disc_search.setMinimumWidth(180); h.addWidget(self.disc_search,1); self.disc_order=self.combo([('Ordem original','original'),('Nome','name'),('Cobertura de tópicos','topics'),('Cobertura de questões','questions'),('Evidência suficiente','evidence'),('Consolidação','consolidated'),('Domínio','mastery')]); self.disc_order.currentIndexChanged.connect(lambda _:self.refresh_disc(True)); h.addWidget(self.disc_order); l.addLayout(h); self.disc_table=self.table(['Disciplina','Tópicos','Cob. tópicos','Cob. questões','Evidência suficiente','Consolidados','Domínio'],[0,64,155,155,160,100,125],{2:'jade',3:'cyan',4:'jade',6:'purple'},set()); self.disc_table.setProperty('m5bDiscipline',True); [self.disc_table.hideColumn(i) for i in (2,3,6)]; map_link=self.action('Mapa curricular →',lambda:o._selecionar_aba_estatisticas('Mapa de domínio')); l.addWidget(map_link,0,Qt.AlignRight); l.addWidget(self.disc_table,1); pl.addWidget(p,1); pl.addWidget(self.label('Contagens da base curricular. Cobertura e domínio completos estão no Mapa curricular.'))
        # Tópicos
        page,pl=self.page(); p,l=self.panel(); h=QHBoxLayout(); h.addWidget(self.label('Tópicos do edital','Head'),1); self.topic_count=self.label('—'); h.addWidget(self.topic_count); h.addWidget(self.search(o.progresso_busca),1); self.group=self.button('Agrupado',self.toggle_group,True); self.group.setChecked(True); h.addWidget(self.group); self.filter_btn=self.button('Filtros',lambda checked:self.filter_frame.setVisible(checked),True); h.addWidget(self.filter_btn); l.addLayout(h); self.filter_frame=QWidget(); fh=QHBoxLayout(self.filter_frame); fh.setContentsMargins(0,0,0,0)
        for src in (o.progresso_filtro_disciplina,o.progresso_filtro_estado,o.progresso_filtro_evidencia):fh.addWidget(self.proxy(src),1)
        fh.addWidget(self.button('Limpar',self.clear_topics)); l.addWidget(self.filter_frame); self.filter_frame.hide(); self.topic_table=self.table(['Tópico / disciplina','Estado','Cobertura','Evidência','Domínio','Revisões','Próxima revisão'],[0,124,100,96,284,68,106],{2:'cyan'}, {1,3,4}); self.topic_table.setProperty('m5br1Topics',True); [self.topic_table.hideColumn(i) for i in (2,3,4)]; map_link=self.action('Mapa curricular →',lambda:o._selecionar_aba_estatisticas('Mapa de domínio')); l.addWidget(map_link,0,Qt.AlignRight); self.topic_table.cellDoubleClicked.connect(self.topic_double); l.addWidget(self.topic_table,1); pl.addWidget(p,1); pl.addWidget(self.label('Prazos do tópico e registros acumulados; agenda operacional de tópicos e capítulos está em Revisões.'))
        # Projeções
        page,pl=self.page(); h=QHBoxLayout(); h.addWidget(self.label('Horizonte estratégico','Head'),1); self.window=self.label('—'); h.addWidget(self.window); h.addWidget(self.label('Ritmo:')); h.addWidget(self.proxy(o.previsao_janela)); pl.addLayout(h); h=QHBoxLayout(); self.forecast=[]
        for title,attrs,tone in [('Cobertura do conteúdo',('previsao_cobertura_valor','previsao_cobertura_ritmo','previsao_cobertura_data','previsao_cobertura_necessario','previsao_cobertura_status'),'jade'),('Consolidação',('previsao_consolidacao_valor','previsao_consolidacao_ritmo','previsao_consolidacao_80','previsao_consolidacao_100','previsao_consolidacao_base'),'gold')]:
            p,l=self.panel(title); l.setContentsMargins(10,5,10,5); l.setSpacing(2); vals=[]
            for i,attr in enumerate(attrs):
                val=self.label('—',size=19 if i==0 else None,tone=tone if i in (0,2) else None,wrap=True); l.addWidget(val); vals.append((val,attr))
                if i==0:bar=self.bar(tone); l.addWidget(bar)
            self.forecast.append((vals,bar,tone)); h.addWidget(p,1)
        pl.addLayout(h); p,l=self.panel('Cenários de ritmo · cobertura'); l.setContentsMargins(10,5,10,5); l.setSpacing(2); self.timeline=_M5BTimeline(c); l.addWidget(self.timeline); self.scenarios=self.table(['Cenário','Novos tópicos/sem.','100% iniciado','Consolidações/sem.','80% consolidado','100% consolidado'],[0,145,130,145,130,130],{},set()); self.scenarios.setProperty('m5br2Scenarios',True); self.scenarios.setMinimumHeight(126); self.scenarios.setMaximumHeight(126); l.addWidget(self.scenarios); pl.addWidget(p); pl.addWidget(self.label('Estimativas, não garantias. O ritmo usa somente inícios e consolidações com data comprovável por revisões registradas; dados importados podem compor o estado atual.',wrap=True)); pl.addStretch(1); self.select(0)
    def label(self,text,kind='Label',size=None,tone=None,wrap=False):
        w=QLabel(str(text)); w.setObjectName('m5b'+kind); w.setTextFormat(Qt.PlainText); w.setWordWrap(wrap); w.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Maximum); w.setMargin(0); w.setContentsMargins(0,0,0,0); w.setMinimumHeight(0)
        if size or tone:w.setStyleSheet(f'background:transparent;border:0;color:{self.c[tone or "text"]};font-size:{size or 11}px;padding:0;margin:0;min-height:0px;'+('font-weight:700;' if size else ''))
        return w
    def panel(self,title=None):
        p=QFrame(); p.setObjectName('m5bPanel'); l=QVBoxLayout(p); l.setContentsMargins(10,7,10,7); l.setSpacing(3)
        if title:l.addWidget(self.label(title,'Head'))
        return p,l
    def page(self):
        w=QWidget(); l=QVBoxLayout(w); l.setContentsMargins(0,0,0,0); l.setSpacing(4)
        idx=self.stack.count()
        if idx in (0,4):
            scroll=QScrollArea(); scroll.setObjectName('m5br1Contingency'); scroll.setFrameShape(QFrame.NoFrame); scroll.setWidgetResizable(True); scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded); scroll.setWidget(w); self.page_scrolls[idx]=scroll; self.stack.addWidget(scroll)
        else:self.stack.addWidget(w)
        return w,l
    def button(self,text,callback,check=False,name='m5bButton'):
        b=QPushButton(text); b.setObjectName(name); b.setCheckable(check); b.setFixedHeight(32 if name=='m5bTab' else 30); b.clicked.connect(callback); return b
    def action(self,text,callback):
        b=self.button(text,callback); b.setObjectName('m5br1Action'); b.setFixedHeight(29); b.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed); return b
    def bar(self,tone):
        b=QProgressBar(); b.setRange(0,1000); b.setTextVisible(False); b.setFixedHeight(5); b.setStyleSheet(f'QProgressBar{{background:{self.c["track"]};border:0;border-radius:2px;}} QProgressBar::chunk{{background:{self.c[tone]};border-radius:2px;}}'); return b
    def combo(self,items=()):
        w=_M5AR2PeriodCombo(self,self.c); w.setObjectName('m5bCombo'); w.setMinimumWidth(122); w.setFixedHeight(32)
        for label,data in items:w.addItem(label,data)
        return w
    def proxy(self,src):
        w=self.combo(); self.proxies.append((w,src)); w.currentTextChanged.connect(lambda text:self.change(src,text)); return w
    def search(self,src):
        w=QLineEdit(); w.setObjectName('m5bSearch'); w.setPlaceholderText(src.placeholderText()); w.setClearButtonEnabled(True); w.setFixedHeight(32); w.textChanged.connect(lambda text:self.change(src,text)); self.searches.append((w,src)); return w
    def change(self,src,text):
        if self._syncing:return
        try:
            if isinstance(src,QComboBox):src.setCurrentText(text)
            else:src.setText(text)
            self.sync()
        except Exception:self.fail()
    def table(self,headers,widths,bars,semantic):
        t=QTableWidget(); t.setObjectName('m5bTable'); t.setColumnCount(len(headers)); t.setHorizontalHeaderLabels(headers); t.setEditTriggers(QAbstractItemView.NoEditTriggers); t.setSelectionBehavior(QAbstractItemView.SelectRows); t.setSelectionMode(QAbstractItemView.SingleSelection); t.setShowGrid(False); t.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel); t.verticalHeader().hide(); t.verticalHeader().setDefaultSectionSize(29); t.horizontalHeader().setFixedHeight(28); t.setMinimumHeight(78); t.setItemDelegate(_M5BDelegate(t,self.c,bars,semantic)); hd=t.horizontalHeader()
        for i,w in enumerate(widths):
            hd.setSectionResizeMode(i,QHeaderView.Interactive if w else QHeaderView.Stretch)
            if w:t.setColumnWidth(i,w)
            if i==0 or not w or headers[i] in ('Estado','Evidência','Domínio','Motivo'):
                t.horizontalHeaderItem(i).setTextAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        return t
    def select(self,i):
        self.stack.setCurrentIndex(i)
        for j,b in enumerate(self.nav):b.setChecked(i==j)
        if i in self.page_scrolls:self.page_scrolls[i].verticalScrollBar().setValue(0)
    def clear_topics(self):
        self.o.progresso_busca.clear()
        for src in (self.o.progresso_filtro_disciplina,self.o.progresso_filtro_estado,self.o.progresso_filtro_evidencia):src.setCurrentIndex(0)
        self.collapsed.clear(); self.sync()
    def toggle_group(self,checked):self.group.setText('Agrupado' if checked else 'Lista plana'); self.refresh_topics(True)
    def open_native(self,table,row,source,idcol,callback):
        cell=table.item(row,0); ident=cell.data(int(Qt.UserRole)+2) if cell else None
        if ident is None:return
        for i in range(source.rowCount()):
            original=source.item(i,idcol)
            if original is not None and original.data(Qt.UserRole)==ident:callback(i,idcol); return
    def topic_double(self,r,col):
        item=self.topic_table.item(r,0)
        if item and item.data(int(Qt.UserRole)+3):
            name=item.data(int(Qt.UserRole)+4)
            if name in self.collapsed:self.collapsed.remove(name)
            else:self.collapsed.add(name)
            self.refresh_topics(True)
        else:self.open_native(self.topic_table,r,self.o.tabela_progresso_topicos,1,self.o.abrir_topico_progresso)
    def fill(self,table,rows):
        table.setUpdatesEnabled(False)
        try:
            table.clearSpans(); table.clearContents(); table.setRowCount(len(rows))
            for i,(vals,tips,ident,group) in enumerate(rows):
                if group is not None:
                    item=QTableWidgetItem(vals[0]); item.setData(int(Qt.UserRole)+3,True); item.setData(int(Qt.UserRole)+4,group); table.setItem(i,0,item); table.setSpan(i,0,1,table.columnCount()); table.setRowHeight(i,30); continue
                for j,value in enumerate(vals):
                    item=QTableWidgetItem(str(value)); item.setToolTip(tips[j] or str(value)); item.setData(int(Qt.UserRole)+2,ident)
                    if ((table is self.alert_table and j==1) or (table is self.topic_table and j==0 and not self.group.isChecked())) and '\n' in str(value):item.setData(int(Qt.UserRole)+5,True)
                    table.setItem(i,j,item)
                table.setRowHeight(i,38 if table is self.disc_table else 31 if table is self.scenarios else 38 if table is self.alert_table or (table is self.topic_table and not self.group.isChecked()) else 30)
        finally:table.setUpdatesEnabled(True)
    def refresh_disc(self,force=False):
        if not hasattr(self,'disc_table'):return
        src=_m5b_read(self.o.tabela_progresso_disciplinas); key=(src,self.disc_search.text(),self.disc_order.currentData())
        if not force and self.cache.get('disc')==key:return
        rows=_m5b_order(src,key[2],key[1]); self.disc_count.setText(f'{len(rows)} de {len(src)} disciplinas'); self.fill(self.disc_table,[(v,t,None,None) for v,t,_ in rows]); self.cache['disc']=key
    def refresh_topics(self,force=False):
        if not hasattr(self,'topic_table'):return
        src=_m5b_read(self.o.tabela_progresso_topicos); key=(src,self.group.isChecked(),frozenset(self.collapsed))
        if not force and self.cache.get('topics')==key:return
        out=[]; groups={}
        for v,t,ids in src:groups.setdefault(v[0],[]).append((v,t,ids))
        def add(r,grouped):
            v,t,ids=r; first=v[1] if grouped else v[1]+'\n'+v[0]; out.append(((first,*v[2:]),(v[0]+' · '+v[1],*t[2:]),ids[1],None))
        if self.group.isChecked():
            for name,rows in groups.items():
                out.append(((('▸ ' if name in self.collapsed else '▾ ')+name+f' · {len(rows)} tópicos',),(),None,name))
                if name not in self.collapsed:
                    for r in rows:add(r,True)
        else:
            for r in src:add(r,False)
        self.fill(self.topic_table,out); self.topic_count.setText(self.o.progresso_contagem_topicos.text()); self.cache['topics']=key
    def sync(self):
        if self._syncing:return
        self._syncing=True
        try:
            o=self.o
            for w,src in self.proxies:
                items=[src.itemText(i) for i in range(src.count())]; old=w.blockSignals(True)
                try:
                    if items!=[w.itemText(i) for i in range(w.count())]:w.clear(); w.addItems(items)
                    w.setCurrentText(src.currentText())
                finally:w.blockSignals(old)
            for w,src in self.searches:
                if w.text()!=src.text():old=w.blockSignals(True); w.setText(src.text()); w.blockSignals(old)
            a,b=_m5b_counts(o.progresso_card_trabalhado_hint.text()); v=_m5b_number(o.progresso_card_trabalhado.text()); self.ring.assign(None if v is None or not b or a is None else 100*a/b); self.started.setText(o.progresso_card_trabalhado_hint.text()); self.remaining.setText('—' if a is None or b is None else f'{max(0,b-a)} tópicos'); self.total.setText((f'{b} tópicos · ' if b is not None else '')+o.progresso_contagem_disciplinas.text());
            for (val,bar,detail),attr in zip(self.dim,('nao_iniciado','consolidando','consolidado','dominio')):
                text=getattr(o,'progresso_card_'+attr).text(); val.setText(text); detail.setText(getattr(o,'progresso_card_'+attr+'_hint').text()); n=_m5b_number(text); bar.setVisible(n is not None); bar.setValue(round(max(0,min(100,n or 0))*10))
            for key,val in self.gaps.items():val.setText(o.progresso_lacunas_valores_r2[key].text())
            self.overdue.setText(o.progresso_lacunas_valores_r2['overdue_review'].text()+' revisões vencidas')
            for key,btn in self.alert_buttons.items():btn.setText(o.alertas_filtros_botoes_r2[key].text()); btn.setChecked(key==o.alertas_filtro_nivel.currentText())
            for val,key in zip(self.pan_alert,('Crítico','Atenção','Monitorar')):
                txt=o.alertas_filtros_botoes_r2[key].text(); match=_m5b_re.search(r'(\d+)\s*$',txt); val.setText(match.group(1) if match else '—')
            self.pan_date.setText(o.previsao_cobertura_data.text().replace('100% iniciado: ','')); self.pan_rate.setText(_m5br2_decimal(o.previsao_cobertura_ritmo.text().replace('Ritmo recente: ','Janela '+o.previsao_janela.currentText()+' · ')));
            alerts=_m5b_read(o.tabela_alertas_conteudo)
            if self.cache.get('alerts')!=alerts:
                out=[]
                for v,t,ids in alerts:out.append(((v[0],v[2]+'\n'+v[1],*v[3:]),(t[0],v[2]+' · '+v[1],*t[3:]),ids[2],None))
                self.fill(self.alert_table,out); self.cache['alerts']=alerts
            self.alert_empty.setText('Nenhum alerta no filtro atual.' if not alerts else f'{len(alerts)} registros no filtro atual'); self.refresh_disc(); self.refresh_topics()
            for vals,bar,tone in self.forecast:
                for label,attr in vals:label.setText(_m5br2_decimal(getattr(o,attr).text()) if attr.endswith(('_ritmo','_necessario')) else getattr(o,attr).text())
                source=o.previsao_cobertura_barra if vals[0][1]=='previsao_cobertura_valor' else o.previsao_consolidacao_barra; bar.setValue(source.value()*10)
            self.window.setText(o.previsao_base_eventos.text()); scenarios=_m5b_read(o.tabela_previsao_cenarios)
            if self.cache.get('scenarios')!=scenarios:
                self.fill(self.scenarios,[(v,t,None,None) for v,t,_ in scenarios]); self.cache['scenarios']=scenarios
            self.timeline.assign([v for v,_,_ in scenarios],self.window.text())
        finally:self._syncing=False
    def fail(self):
        import logging
        logging.getLogger(__name__).exception('M5 B: retorno à interface original de Progresso'); self.failed=True; self.timer.stop(); self.hide(); self.o.progresso_scroll.show()


def _m5b_install(page,tema):
    try:
        tabs=page.findChild(QTabWidget,'statisticsTabs')
        if tabs is None:return
        aba=next((tabs.widget(i) for i in range(tabs.count()) if tabs.tabText(i)=='Progresso'),None)
        if aba is None or aba.layout() is None:return
        owner=page
        while owner is not None and not hasattr(owner,'progresso_scroll'):owner=owner.parentWidget()
        if owner is None:return
        source=owner.progresso_scroll
        if not aba.isAncestorOf(source):return
        light=normalizar_tema(tema)=='claro'; old=getattr(aba,'_m5b_view',None)
        if old is not None:
            if old.light==light and not getattr(old,'failed',False):return
            old.timer.stop()
            try:tabs.currentChanged.disconnect(old.active)
            except (RuntimeError,TypeError):pass
            aba.layout().removeWidget(old); old.hide(); old.deleteLater(); aba._m5b_view=None; source.show()
        view=None
        try:
            view=_ProgressoM5B(aba,owner,light); view.hide(); aba.layout().addWidget(view,1); view.timer=QTimer(view); view.timer.setInterval(500); view.sync()
            def tick():
                if tabs.currentWidget() is aba and aba.isVisible() and not getattr(view,'failed',False):
                    try:view.sync()
                    except Exception:view.fail()
            gate=_m7e2_attach(view,tabs,aba,view.timer,tick,lambda:getattr(view,'failed',False))
            view.active=gate.active; aba._m5b_view=view; source.hide(); view.show(); gate.active()
        except Exception:
            if view is not None:view.hide(); view.deleteLater()
            source.show(); import logging; logging.getLogger(__name__).exception('M5 B: falha de instalação visual')
    except RuntimeError:return
    except Exception:
        import logging; logging.getLogger(__name__).exception('M5 B: falha de integração')


_m5b_style_original=aplicar_estilo_estatisticas_premium

def aplicar_estilo_estatisticas_premium(pagina: QWidget, tema='futurista'):
    _m5b_style_original(pagina,tema)
    QTimer.singleShot(0,lambda:_m5b_install(pagina,tema))

# M6 A — Laboratório de Inteligência. Presentation adapter only.
# The original controls, report and connected actions remain authoritative.
from PySide6.QtWidgets import QSpinBox, QCheckBox, QStyleOptionButton
# M6 A R1 — refinamento visual; comparação somente dos registros oficiais.
from PySide6.QtWidgets import QSlider


def _m6ar1_identity(item, recommendation=False):
    if not isinstance(item,dict) or item.get('topico_id') is None:return None
    origin=item.get('origem' if recommendation else 'origem_candidato')
    if origin is None:return None
    return (item['topico_id'],origin)


def _m6ar1_selected_index(report):
    if not isinstance(report,dict):return None
    target=_m6ar1_identity(report.get('recomendacao'),True)
    if target is None:return None
    rows=report.get('ranking') or []
    matches=[i for i,r in enumerate(rows) if _m6ar1_identity(r)==target]
    return matches[0] if len(matches)==1 else None


def _m6ar1_comparison(report):
    if not isinstance(report,dict):return None
    i=_m6ar1_selected_index(report)
    if i is None:return None
    ranking=report.get('ranking') or []
    a=report.get('selecionado'); b=report.get('segundo')
    if not isinstance(a,dict) or not isinstance(b,dict):return None
    if a!=ranking[i] or _m6ar1_identity(b) is None or _m6ar1_identity(a)==_m6ar1_identity(b):return None
    if sum(r==b for r in ranking)!=1:return None
    def values(row):
        nums=[]
        for key in ('score_total','urgencia','necessidade','momento'):
            try:v=float(row[key])
            except (KeyError,TypeError,ValueError,OverflowError):return None
            if not math.isfinite(v) or not 0<=v<=100:return None
            nums.append(v)
        if not row.get('topico') or not row.get('disciplina'):return None
        return (str(row['disciplina'])+' › '+str(row['topico']),*nums)
    av,bv=values(a),values(b)
    return (av,bv) if av is not None and bv is not None else None




def _m6a_rows(rows, query='', band='', order='original'):
    terms=_m5b_norm(query).split()
    result=[(i,row) for i,row in enumerate(rows) if len(row)==8 and all(t in _m5b_norm(row[1]+' '+row[2]) for t in terms) and (not band or _m5b_norm(row[7])==_m5b_norm(band))]
    if order=='name':return sorted(result,key=lambda x:(_m5b_norm(x[1][1]),_m5b_norm(x[1][2]),x[0]))
    col={'score':6,'urgency':3,'need':4,'moment':5}.get(order)
    if col is not None:
        return sorted(result,key=lambda x:(_m5b_number(x[1][col]) is None,-(_m5b_number(x[1][col]) or 0),x[0]))
    return result


def _m6a_snapshot(table):
    return tuple(tuple(cell.text() if cell is not None else '' for cell in (table.item(i,j) for j in range(8))) for i in range(table.rowCount()))


def _m6a_weight_segments(values):
    values=[max(0,float(v)) for v in values]; total=sum(values)
    return tuple(v/total for v in values) if total else (0.,0.,0.)


class _M6AWeights(QWidget):
    def __init__(self,c):
        super().__init__(); self.c=c; self.values=(0,0,0); self.setFixedHeight(12); self.setAccessibleName('Distribuição visual dos pesos informados')
    def assign(self,values):
        values=tuple(values)
        if values!=self.values:self.values=values; self.update()
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); r=QRectF(self.rect()); p.setPen(Qt.NoPen); p.setBrush(QColor(self.c['track'])); p.drawRoundedRect(r,4,4)
        path=QPainterPath(); path.addRoundedRect(r,4,4); p.setClipPath(path); x=0.
        for part,tone in zip(_m6a_weight_segments(self.values),('coral','cyan','purple')):
            w=r.width()*part; p.fillRect(QRectF(x,0,w,r.height()),QColor(self.c[tone])); x+=w
        p.end()


class _M6AScore(QWidget):
    def __init__(self,c):
        super().__init__(); self.c=c; self.text='—'; self.setFixedSize(144,144)
    def assign(self,text):
        if text!=self.text:self.text=text; self.setAccessibleName('Score '+text); self.update()
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); c=self.c; center=QPointF(72,72); n=_m5b_number(self.text)
        for i in range(60):
            a=math.radians(i*6); r=65; rr=69 if i%5==0 else 67; p.setPen(QPen(QColor(c['jade'] if n is not None and 0<=n<=100 and i<n*.6 else c['line']),1)); p.drawLine(QPointF(72+r*math.sin(a),72-r*math.cos(a)),QPointF(72+rr*math.sin(a),72-rr*math.cos(a)))
        rect=QRectF(13,13,118,118); p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(c['track']),4)); p.drawEllipse(rect)
        if n is not None and 0<=n<=100:
            pen=QPen(QColor(c['jade']),5); pen.setCapStyle(Qt.RoundCap); p.setPen(pen); p.drawArc(rect,90*16,-round(n*57.6))
        f=QFont('Segoe UI'); f.setPixelSize(11); p.setFont(f); p.setPen(QColor(c['muted'])); p.drawText(QRectF(10,43,124,19),Qt.AlignCenter,'SCORE')
        f.setPixelSize(30); f.setBold(True); p.setFont(f); p.setPen(QColor(c['jade'])); p.drawText(QRectF(4,62,136,42),Qt.AlignCenter,self.text); p.end()


def _m6ar3_single_line(value):
    # Presentation only: native snapshots, IDs and diagnostic queries stay intact.
    return ' '.join(str(value).split())


def _m6ar3_difference(a,b):
    delta=float(a)-float(b)
    if abs(delta)<0.05:return '0,0'
    return f'{delta:+.1f}'.replace('.',',').replace('-', '−')


class _M6ARankingDelegate(QStyledItemDelegate):
    def __init__(self,table,c):super().__init__(table); self.c=c
    def paint(self,p,opt,index):
        p.save(); r=QRectF(opt.rect); p.setClipRect(r,Qt.IntersectClip); p.setRenderHint(QPainter.Antialiasing); c=self.c; col=index.column(); text=_m6ar3_single_line(index.data(Qt.DisplayRole) or ''); selected=bool(opt.state & QStyle.State_Selected); recommended=bool(index.data(Qt.UserRole+1)); p.fillRect(r,QColor(c['selected'] if selected else c['hover'] if recommended else c['panel'])); p.setPen(QPen(QColor(c['line']),1)); p.drawLine(r.bottomLeft(),r.bottomRight()); f=QFont(opt.font); f.setPixelSize(12); f.setBold(col==6 or (col==7 and _m5b_norm(text)=='protegida')); p.setFont(f)
        if recommended and col==0:p.fillRect(QRectF(r.left(),r.top()+3,3,max(0,r.height()-6)),QColor(c['jade']))
        tone={3:'coral',4:'cyan',5:'purple',6:'jade'}.get(col,'gold' if col==7 and _m5b_norm(text)=='protegida' else 'muted' if col in (0,7) else 'text'); n=_m5b_number(text)
        if col in (3,4,5,6) and n is not None and 0<=n<=100 and r.width()>=80:
            w=max(12,r.width()-48); track=QRectF(r.left()+6,r.center().y()-2,w,4); p.setPen(Qt.NoPen); p.setBrush(QColor(c['track'])); p.drawRoundedRect(track,2,2); p.setBrush(QColor(c[tone])); p.drawRoundedRect(QRectF(track.x(),track.y(),w*n/100,4),2,2); p.setPen(QColor(c[tone])); p.drawText(QRectF(track.right()+3,r.top(),r.width()-w-12,r.height()),Qt.AlignRight|Qt.AlignVCenter,text)
        else:
            p.setPen(QColor(c['jade'] if recommended and col==0 else c[tone])); p.drawText(r.adjusted(6,0,-6,0),Qt.AlignVCenter|(Qt.AlignLeft if col in (1,2) else Qt.AlignHCenter),p.fontMetrics().elidedText(('• '+text) if recommended and col==0 else text,Qt.ElideRight,max(0,int(r.width()-12))))
        p.restore()



# M6 A R2 — presentation-only geometry and analytics.
def _m6ar2_radar_points(values, cx, cy, radius):
    return tuple((cx+radius*float(v)/100*math.sin(i*2*math.pi/3), cy-radius*float(v)/100*math.cos(i*2*math.pi/3)) for i,v in enumerate(values))


def _m6ar2_summary(rows):
    values=[]
    for _,row in rows:
        n=_m5b_number(row[6])
        if n is not None and math.isfinite(n) and 0<=n<=100:values.append(n)
    return len(rows),max(values) if values else None


class _M6AR2Matrix(_M6AWeights):
    def __init__(self,c):
        super().__init__(c); self.setFixedSize(182,182)
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); c=self.c; cx=self.width()/2; cy=self.height()/2; r=67; rect=QRectF(cx-r,cy-r,2*r,2*r)
        p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(c['line']),1)); p.drawEllipse(QPointF(cx,cy),83,83); p.drawEllipse(QPointF(cx,cy),49,49)
        for i in range(60):
            a=math.radians(i*6); r1=80; r2=87 if i%5==0 else 84; p.setPen(QPen(QColor(c['line']),1)); p.drawLine(QPointF(cx+r1*math.sin(a),cy-r1*math.cos(a)),QPointF(cx+r2*math.sin(a),cy-r2*math.cos(a)))
        p.setPen(QPen(QColor(c['track']),13)); p.drawEllipse(rect)
        start=90*16
        for part,tone in zip(_m6a_weight_segments(self.values),('coral','cyan','purple')):
            span=round(part*5760)
            if span>0:
                gap=min(48,max(0,span-1)) if part<0.99999 else 0
                p.setPen(QPen(QColor(c[tone]),13,Qt.SolidLine,Qt.FlatCap)); p.drawArc(rect,start-gap//2,-(span-gap)); start-=span
        f=QFont('Segoe UI'); f.setPixelSize(29); f.setBold(True); p.setFont(f); p.setPen(QColor(c['text'])); p.drawText(QRectF(cx-56,cy-22,112,33),Qt.AlignCenter,f'{sum(self.values):g}%')
        f.setPixelSize(9); f.setBold(False); p.setFont(f); p.setPen(QColor(c['muted'])); p.drawText(QRectF(cx-51,cy+11,102,16),Qt.AlignCenter,'PESOS INFORMADOS'); p.end()


class _M6AR2Score(_M6AScore):
    def __init__(self,c):
        super().__init__(c); self.setFixedSize(182,182)
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); c=self.c; cx=self.width()/2; cy=self.height()/2; n=_m5b_number(self.text); valid=n is not None and math.isfinite(n) and 0<=n<=100
        p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(c['line']),1)); p.drawEllipse(QPointF(cx,cy),53,53)
        for i in range(72):
            a=math.radians(i*5); r=80; rr=87 if i%6==0 else 83; p.setPen(QPen(QColor(c['jade'] if valid and i<n*.72 else c['line']),1)); p.drawLine(QPointF(cx+r*math.sin(a),cy-r*math.cos(a)),QPointF(cx+rr*math.sin(a),cy-rr*math.cos(a)))
        rect=QRectF(cx-69,cy-69,138,138); p.setPen(QPen(QColor(c['track']),5)); p.drawEllipse(rect)
        if valid:
            pen=QPen(QColor(c['jade']),6); pen.setCapStyle(Qt.RoundCap); p.setPen(pen); p.drawArc(rect,1440,-round(n*57.6))
        f=QFont('Segoe UI'); f.setPixelSize(10); p.setFont(f); p.setPen(QColor(c['muted'])); p.drawText(QRectF(cx-54,cy-34,108,18),Qt.AlignCenter,'SCORE')
        f.setPixelSize(35); f.setBold(True); p.setFont(f); p.setPen(QColor(c['jade'])); p.drawText(QRectF(cx-65,cy-18,130,45),Qt.AlignCenter,self.text); p.end()


class _M6AR2Radar(QWidget):
    def __init__(self,c):
        super().__init__(); self.c=c; self.data=None; self.setFixedSize(330,184); self.setAccessibleName('Perfil comparativo de prioridade')
    def assign(self,data):
        if self.data!=data:self.data=data; self.update()
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); c=self.c; cx=self.width()/2; cy=101; radius=86
        def polygon(vals):return QPolygonF([QPointF(x,y) for x,y in _m6ar2_radar_points(vals,cx,cy,radius)])
        p.setBrush(Qt.NoBrush)
        for tick in (20,40,60,80,100):
            p.setPen(QPen(QColor(c['line']),1.3 if tick==100 else 1)); p.drawPolygon(polygon((tick,)*3))
        for x,y in _m6ar2_radar_points((100,)*3,cx,cy,radius):p.drawLine(QPointF(cx,cy),QPointF(x,y))
        if self.data:
            for record,tone,style in ((self.data[1],'muted',Qt.DashLine),(self.data[0],'jade',Qt.SolidLine)):
                poly=polygon(record[2:5]); fill=QColor(c[tone]); fill.setAlpha(25 if tone=='muted' else 45); p.setBrush(fill); p.setPen(QPen(QColor(c[tone]),2,style)); p.drawPolygon(poly); p.setBrush(QColor(c[tone])); p.setPen(Qt.NoPen)
                for point in poly:p.drawEllipse(point,2.5,2.5)
        f=QFont('Segoe UI'); f.setPixelSize(9); p.setFont(f); p.setPen(QColor(c['muted']))
        # External scale key, same radial distance as the upper axis, no overlaid text.
        scale_x=cx+105; p.drawText(QRectF(scale_x-8,0,55,14),Qt.AlignLeft|Qt.AlignVCenter,'Escala')
        p.setPen(QPen(QColor(c['line']),1)); p.drawLine(QPointF(scale_x,cy-radius),QPointF(scale_x,cy))
        for tick in (0,20,40,60,80,100):
            y=cy-radius*tick/100; p.setPen(QPen(QColor(c['muted']),1)); p.drawLine(QPointF(scale_x,y),QPointF(scale_x+4,y)); p.drawText(QRectF(scale_x+8,y-6,28,12),Qt.AlignLeft|Qt.AlignVCenter,str(tick))
        f.setPixelSize(11); f.setBold(True); p.setFont(f)
        for label,tone,rect in (('Urgência','coral',QRectF(0,0,330,15)),('Momento','purple',QRectF(0,144,106,19)),('Necessidade','cyan',QRectF(220,144,110,19))):
            p.setPen(QColor(c[tone])); p.drawText(rect,Qt.AlignCenter,label)
        f.setBold(False); f.setPixelSize(11); p.setFont(f); p.setPen(QPen(QColor(c['jade']),2)); p.drawLine(QPointF(20,172),QPointF(40,172)); p.setPen(QColor(c['text'])); p.drawText(QRectF(46,163,118,18),Qt.AlignLeft|Qt.AlignVCenter,'Recomendado')
        p.setPen(QPen(QColor(c['muted']),2,Qt.DashLine)); p.drawLine(QPointF(174,172),QPointF(194,172)); p.setPen(QColor(c['muted'])); p.drawText(QRectF(200,163,118,18),Qt.AlignLeft|Qt.AlignVCenter,'Comparado'); p.end()


# M6 A R4: fixed symmetric scale; exact values from validated comparison only.
def _m6ar4_delta_position(delta, left, width):
    delta=float(delta)
    if not math.isfinite(delta) or not -100<=delta<=100:raise ValueError('Diferencial fora da escala')
    return left+width/2, left+width*(delta+100)/200


# M6 A R5: shared geometry for the scale and divergent bars.
def _m6ar5_track_geometry(widget_width):
    return 3., max(0.,float(widget_width)-6.)


def _m6ar5_decimal_prose(text):
    # Restrict localization to explicit metric contexts; identifiers and dates remain intact.
    s=str(text)
    s=_m5b_re.sub(r'(?<![\w.,/])([+-]?\d+)\.(\d{1,2})(?=\s*(?:ponto(?:s|\(s\))?\b|ponto\(s\)|pts\b|/100\b|%))',r'\1,\2',s,flags=_m5b_re.I)
    return _m5b_re.sub(r'(\bscore(?:\s+total)?\s*[:=]?\s*)([+-]?\d+)\.(\d{1,2})(?![\d.,/])',r'\1\2,\3',s,flags=_m5b_re.I)


class _M6AR5DecimalLabel(QLabel):
    def setText(self,text):
        super().setText(_m6ar5_decimal_prose(text))


class _M6AR5Check(QCheckBox):
    # Keep native input, accessibility, keyboard and focus; paint only the check mark.
    def __init__(self,text,c):
        super().__init__(text); self.c=c
    def paintEvent(self,event):
        super().paintEvent(event)
        if not self.isChecked():return
        opt=QStyleOptionButton(); self.initStyleOption(opt)
        rect=QRectF(self.style().subElementRect(QStyle.SE_CheckBoxIndicator,opt,self))
        if rect.width()<8 or rect.height()<8:return
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        color=self.c['panel'] if self.isEnabled() else self.c['muted']
        p.setPen(QPen(QColor(color),2,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        path=QPainterPath(QPointF(rect.left()+rect.width()*.23,rect.top()+rect.height()*.51)); path.lineTo(rect.left()+rect.width()*.43,rect.top()+rect.height()*.71); path.lineTo(rect.left()+rect.width()*.78,rect.top()+rect.height()*.30); p.drawPath(path); p.end()


class _M6AR5DeltaAxis(QWidget):
    def __init__(self,c):
        super().__init__(); self.c=c; self.setMinimumWidth(80); self.setFixedHeight(18); self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed); self.setAccessibleName('Escala do diferencial: menos cem, zero, mais cem pontos')
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); c=self.c; left,width=_m6ar5_track_geometry(self.width()); f=QFont('Segoe UI'); f.setPixelSize(10); p.setFont(f)
        ticks=(-100,-50,0,50,100) if width>=230 else (-100,0,100)
        for v in ticks:
            _,x=_m6ar4_delta_position(v,left,width); label=f'{v:+d}'.replace('-','−') if v else '0'; tw=p.fontMetrics().horizontalAdvance(label)+2
            rect=QRectF(x if v==-100 else x-tw if v==100 else x-tw/2,0,tw,13)
            p.setPen(QColor(c['muted'])); p.drawText(rect,Qt.AlignCenter,label); p.setPen(QPen(QColor(c['line']),1)); p.drawLine(QPointF(x,14),QPointF(x,17))
        p.end()


class _M6AR4Delta(QWidget):
    def __init__(self,c):
        super().__init__(); self.c=c; self.delta=None; self.setMinimumWidth(80); self.setFixedHeight(15); self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed); self.setAccessibleName('Diferencial de prioridade em pontos')
    def assign(self,delta):
        if delta!=self.delta:
            self.delta=delta; self.setAccessibleName('Diferencial '+(_m6ar3_difference(delta,0)+' pontos' if delta is not None else 'indisponível')); self.update()
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); c=self.c; left,width=_m6ar5_track_geometry(self.width()); y=self.height()/2
        p.setPen(Qt.NoPen); p.setBrush(QColor(c['track'])); p.drawRoundedRect(QRectF(left,y-4,width,8),4,4)
        if self.delta is not None:
            mid,end=_m6ar4_delta_position(self.delta,left,width)
            tone='jade' if self.delta>0 else 'coral' if self.delta<0 else 'muted'; p.setBrush(QColor(c[tone]))
            if abs(end-mid)>=0.5:p.drawRoundedRect(QRectF(min(mid,end),y-4,abs(end-mid),8),2,2)
            else:p.drawEllipse(QPointF(mid,y),2.5,2.5)
        p.setPen(QPen(QColor(c['muted']),1)); p.drawLine(QPointF(left+width/2,y-6),QPointF(left+width/2,y+6)); p.end()


class _M6AView(QWidget):
    def __init__(self,parent,o,source,buttons,light):
        super().__init__(parent); self.o=o; self.source=source; self.native_buttons=buttons; self.light=light; self.c=c=_m5a_palette(light); c['purple']='#655a96' if light else '#a5a3d3'; self.setObjectName('m6aRoot'); self.failed=False; self._syncing=False; self.busy=False; self.report=None; self.report_inputs=None; self.rows=(); self.rank_key=None; self.explanation=None; self.nav=[]; self.inputs=[]; self.result_labels=[]; self.diagnosis_labels=[]; self.buttons=[]; self.sliders=[]; self.recommended_index=None; self.comparison_key=None
        self.setStyleSheet(f'''QWidget#m6aRoot {{background:{c['bg']};}} QFrame#m6aPanel,QFrame#m6aNav {{background:{c['panel']};border:1px solid {c['line']};border-radius:7px;}} QLabel#m6aLabel {{background:transparent;border:0;color:{c['muted']};font-size:12px;padding:0;margin:0;min-height:0px;}} QLabel#m6aTitle {{background:transparent;border:0;color:{c['text']};font-size:14px;font-weight:700;padding:0;margin:0;min-height:0px;}} QPushButton#m6aBtn,QLineEdit#m6aSearch,QComboBox#m6aCombo,QSpinBox#m6aSpin {{background:{c['panel']};color:{c['text']};border:1px solid {c['line']};border-radius:5px;padding:3px 8px;margin:0;font-size:12px;min-height:22px;}} QComboBox#m6aCombo {{padding-right:23px;}} QComboBox#m6aCombo::drop-down {{border:0;width:20px;background:transparent;}} QComboBox#m6aCombo::down-arrow {{image:none;width:0px;height:0px;}} QPushButton#m6aBtn:hover,QPushButton#m6aBtn:focus,QLineEdit#m6aSearch:focus,QSpinBox#m6aSpin:focus {{border-color:{c['cyan']};background:{c['hover']};}} QPushButton#m6aTab {{background:transparent;border:0;border-bottom:2px solid transparent;color:{c['muted']};padding:4px 14px;margin:0;font-size:12px;}} QPushButton#m6aTab:checked {{background:{c['hover']};border-bottom:2px solid {c['cyan']};color:{c['text']};}} QPushButton#m6aSim {{background:{c['hover']};border:1px solid {c['jade']};border-radius:5px;color:{c['jade']};font-weight:600;padding:4px 10px;}} QPushButton#m6aWrite {{background:transparent;border:1px solid {'#a79466' if light else '#796d51'};border-radius:5px;color:{c['gold']};padding:4px 10px;}} QPushButton#m6aWrite:hover,QPushButton#m6aWrite:focus {{border-color:{c['gold']};background:{c['hover']};}} QPushButton:disabled {{color:{c['muted']};border-color:{c['line']};}} QCheckBox#m6aCheck {{color:{c['text']};background:transparent;font-size:12px;spacing:7px;}} QCheckBox#m6aCheck::indicator {{width:16px;height:16px;border:1px solid {c['muted']};border-radius:4px;background:{c['panel']};image:none;}} QCheckBox#m6aCheck::indicator:checked {{background:{c['jade']};border-color:{c['jade']};image:none;}} QCheckBox#m6aCheck::indicator:hover {{border-color:{c['cyan']};}} QCheckBox#m6aCheck::indicator:disabled {{background:{c['track']};border-color:{c['line']};}} QTableWidget#m6aTable {{background:{c['panel']};border:0;color:{c['text']};outline:0;}} QTableWidget#m6aTable QHeaderView::section {{background:{c['panel']};color:{c['muted']};border:0;border-bottom:1px solid {c['line']};padding:3px 6px;font-size:11px;}}''')
        root=QVBoxLayout(self); root.setContentsMargins(3,2,3,2); root.setSpacing(4); head=QHBoxLayout(); head.setSpacing(12); head.addWidget(self.label('Algoritmo',size=20,tone='text')); head.addWidget(self.label('Inteligência de priorização acadêmica'),1); motor=self.label('Motor V5',tone='jade',size=12); motor.setStyleSheet(f'background:{c["panel"]};border:1px solid {c["line"]};border-radius:4px;color:{c["jade"]};font-size:12px;font-weight:600;padding:1px 7px;margin:0;min-height:0px;'); head.addWidget(motor); root.addLayout(head)
        nav=QFrame(); nav.setObjectName('m6aNav'); nav.setFixedHeight(34); nl=QHBoxLayout(nav); nl.setContentsMargins(1,0,1,0); nl.setSpacing(0); h=QHBoxLayout(); self.stack=_M5AR2Stack()
        for i,name in enumerate(('Laboratório','Ranking','Diagnóstico')):
            b=self.button(name,lambda _,i=i:self.select(i),'m6aTab'); b.setCheckable(True); b.setFixedHeight(30); self.nav.append(b); nl.addWidget(b)
        h.addWidget(nav); h.addStretch(1); root.addLayout(h); root.addWidget(self.stack,1)
        # Laboratory: edit only the native draft controls. Sliders mirror the same spin boxes.
        pl=self.page(True)
        p,l=self.panel('Recomendação · última simulação'); h=QHBoxLayout(); h.setSpacing(12); col=QVBoxLayout(); col.setSpacing(2); self.chosen=self.label('—',tone='jade',size=15,wrap=True); col.addWidget(self.chosen); self.criterion=self.label('—',wrap=True,decimal=True); col.addWidget(self.criterion); h.addLayout(col,1); h.addWidget(self.button('Ver diagnóstico →',lambda:self.select(2)),0,Qt.AlignVCenter); l.addLayout(h); pl.addWidget(p)
        pair=QHBoxLayout(); pair.setSpacing(6); p,l=self.panel('Matriz de prioridade · rascunho'); l.setSpacing(4); self.weight_bar=_M6AR2Matrix(c); matrix_row=QHBoxLayout(); matrix_row.setSpacing(9); matrix_row.addWidget(self.weight_bar,0,Qt.AlignVCenter); controls=QVBoxLayout(); controls.setSpacing(8); controls.addStretch(1); matrix_row.addLayout(controls,1); l.addLayout(matrix_row)
        for name,attr,tone,description in (('Urgência','lab_peso_urgencia','coral','Dimensão temporal'),('Necessidade','lab_peso_necessidade','cyan','Dimensão acadêmica'),('Momento','lab_peso_momento','purple','Dimensão contextual')):
            src=getattr(o,attr); h=QHBoxLayout(); h.setSpacing(5); label=self.label(name,tone=tone,size=12); label.setToolTip(description); label.setFixedWidth(83); h.addWidget(label); spin=QSpinBox(); spin.setObjectName('m6aSpin'); spin.setAccessibleName('Peso de '+name); spin.setToolTip(description); spin.setRange(src.minimum(),src.maximum()); spin.setSingleStep(src.singleStep()); spin.setSuffix(src.suffix()); spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons); spin.setValue(src.value()); spin.setFixedHeight(30); spin.setFixedWidth(58)
            step=h; minus=self.button('−',lambda _,w=spin:w.stepDown()); plus=self.button('+',lambda _,w=spin:w.stepUp()); minus.setAccessibleName('Diminuir '+name); plus.setAccessibleName('Aumentar '+name); minus.setFixedSize(25,28); plus.setFixedSize(25,28); slider=QSlider(Qt.Horizontal); slider.setAccessibleName('Ajustar peso de '+name); slider.setRange(src.minimum(),src.maximum()); slider.setSingleStep(src.singleStep()); slider.setTracking(True); slider.setValue(src.value()); slider.setFixedHeight(26); slider.setStyleSheet(f'QSlider {{background:transparent;border:0;}} QSlider::groove:horizontal {{height:5px;background:{c["track"]};border-radius:2px;}} QSlider::sub-page:horizontal {{background:{c[tone]};border-radius:2px;}} QSlider::handle:horizontal {{background:{c[tone]};border:1px solid {c["panel"]};width:13px;margin:-5px 0;border-radius:7px;}} QSlider::handle:horizontal:focus {{border:2px solid {c["text"]};}}'); step.addWidget(minus); step.addWidget(slider,1); step.addWidget(plus); step.addWidget(spin); controls.addLayout(step); self.inputs.append((spin,src)); self.sliders.append((slider,spin)); spin.valueChanged.connect(lambda v,s=src:self.edit(s,v)); slider.valueChanged.connect(spin.setValue)
        controls.addStretch(1); self.weight_info=self.label('—',wrap=True); l.addWidget(self.weight_info); pair.addWidget(p,5)
        p,l=self.panel(); l.setSpacing(4); sh=QHBoxLayout(); sh.addWidget(self.label('Índice de prioridade',kind='Title'),1); self.score_state=self.label('Última simulação',tone='muted'); sh.addWidget(self.score_state); l.addLayout(sh); h=QHBoxLayout(); h.setSpacing(14); self.score=_M6AR2Score(c); h.addWidget(self.score,0,Qt.AlignVCenter); metrics=QVBoxLayout(); metrics.setSpacing(8); metrics.addStretch(1); h.addLayout(metrics,1); l.addLayout(h)
        for name,attr,tone in (('Urgência','lab_urgencia','coral'),('Necessidade','lab_necessidade','cyan'),('Momento','lab_momento','purple')):
            h=QHBoxLayout(); h.addWidget(self.label(name),1); val=self.label('—',tone=tone,size=15); h.addWidget(val); metrics.addLayout(h); bar=self.bar(tone); metrics.addWidget(bar); self.result_labels.append((val,bar,attr))
        metrics.addStretch(1); l.addWidget(self.label('A faixa temporal pode prevalecer sobre a maior pontuação isolada.',wrap=True)); pair.addWidget(p,5); pl.addLayout(pair)
        # Independent action strip, shared native draft state and explicit write confirmation.
        p,l=self.panel(); h=QHBoxLayout(); h.setSpacing(8); self.protect=_M6AR5Check(o.lab_proteger.text(),c); self.protect.setObjectName('m6aCheck'); self.protect.setChecked(o.lab_proteger.isChecked()); self.protect.toggled.connect(lambda v:self.edit(o.lab_proteger,v)); h.addWidget(self.protect); self.protect_state=self.label('—',tone='gold'); h.addWidget(self.protect_state); h.addStretch(1); h.addWidget(self.button('Restaurar padrão',lambda:self.action('restore'),'m6aWrite')); self.sim=self.button('Simular resultado',lambda:self.action('sim'),'m6aSim'); h.addWidget(self.sim); h.addWidget(self.button('Aplicar configuração',lambda:self.action('apply'),'m6aWrite')); l.addLayout(h); l.addWidget(self.label('Simular não grava. Aplicar e restaurar alteram a configuração real.',tone='gold',wrap=True)); pl.addWidget(p); self.lab_status=self.label('—',wrap=True); pl.addWidget(self.lab_status); pl.addStretch(1)
        # Ranking uses a read-only copy. Original row indices are retained even when sorted.
        pl=self.page(False); p,l=self.panel(); h=QHBoxLayout(); h.addWidget(self.label('Classificação dos candidatos',kind='Title'),1); self.count=self.label('—'); h.addWidget(self.count); self.query=QLineEdit(); self.query.setObjectName('m6aSearch'); self.query.setPlaceholderText('Buscar disciplina ou tópico…'); self.query.setClearButtonEnabled(True); self.query.setFixedHeight(32); h.addWidget(self.query,1); self.band=self.combo([('Todas as faixas',''),('Protegida','Protegida'),('Flexível','Flexível')]); h.addWidget(self.band); self.order=self.combo([('Ordem do motor','original'),('Score ↓','score'),('Urgência ↓','urgency'),('Necessidade ↓','need'),('Momento ↓','moment'),('Disciplina / tópico','name')]); h.addWidget(self.order); self.summary_toggle=self.button('Resumo',lambda checked:self.rank_summary.setVisible(checked)); self.summary_toggle.setCheckable(True); h.addWidget(self.summary_toggle); l.addLayout(h)
        self.rank_summary=QFrame(); self.rank_summary.setObjectName('m6aPanel'); summary=QHBoxLayout(self.rank_summary); summary.setContentsMargins(10,5,10,5); self.summary_values=[]
        for name,tone in (('Candidatos filtrados','cyan'),('Score recomendado (simulação)','jade'),('Maior score filtrado','gold')):
            col=QVBoxLayout(); col.setSpacing(1); col.addWidget(self.label(name,wrap=True)); value=self.label('—',tone=tone,size=20); col.addWidget(value); self.summary_values.append(value); summary.addLayout(col,1)
        l.addWidget(self.rank_summary); self.rank_summary.hide()
        self.table=QTableWidget(); self.table.setObjectName('m6aTable'); headers=['#','Disciplina','Tópico','Urgência','Necessidade','Momento','Score','Faixa']; self.table.setColumnCount(8); self.table.setHorizontalHeaderLabels(headers); self.table.setEditTriggers(QAbstractItemView.NoEditTriggers); self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.setSelectionMode(QAbstractItemView.SingleSelection); self.table.setSortingEnabled(False); self.table.setShowGrid(False); self.table.verticalHeader().hide(); self.table.setWordWrap(False); self.table.setTextElideMode(Qt.ElideRight); self.table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed); self.table.verticalHeader().setDefaultSectionSize(34); hd=self.table.horizontalHeader(); hd.setFixedHeight(30)
        for i,w in enumerate((52,190,0,100,112,98,100,96)):
            hd.setSectionResizeMode(i,QHeaderView.Interactive if w else QHeaderView.Stretch)
            if w:self.table.setColumnWidth(i,w)
            if i in (1,2):self.table.horizontalHeaderItem(i).setTextAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        self.table.setItemDelegate(_M6ARankingDelegate(self.table,c)); self.table.currentCellChanged.connect(self.rank_select); l.addWidget(self.table,1); h=QHBoxLayout(); h.addWidget(self.label('Traço jade e •: recomendado, quando presente. # mantém a posição original do motor.',wrap=True),1); h.addWidget(self.button('Ver diagnóstico →',lambda:self.select(2))); l.addLayout(h); pl.addWidget(p,1); self.rank_status=self.label('—',wrap=True); pl.addWidget(self.rank_status)
        self.query.textChanged.connect(lambda _:self.filter()); self.band.currentIndexChanged.connect(lambda _:self.filter()); self.order.currentIndexChanged.connect(lambda _:self.filter())
        # Diagnostic: native explanation + exact official comparison records, when available.
        pl=self.page(True); p,l=self.panel('Fundamento da recomendação'); top=QHBoxLayout(); top.setSpacing(14); first=QVBoxLayout(); first.setSpacing(2); self.diag_chosen=self.label('—',tone='jade',size=16,wrap=True); first.addWidget(self.diag_chosen); self.diag_criterion=self.label('—',tone='text',wrap=True,decimal=True); first.addWidget(self.diag_criterion); top.addLayout(first,6); second=QVBoxLayout(); second.setSpacing(2); second.addWidget(self.label('Comparação informada pelo motor',kind='Title')); self.diag_comparison=self.label('—',wrap=True,decimal=True); second.addWidget(self.diag_comparison); top.addLayout(second,5); l.addLayout(top); pl.addWidget(p)
        self.comparison_panel,l=self.panel('Perfil comparativo de prioridade'); compare_row=QHBoxLayout(); compare_row.setSpacing(12); self.radar=_M6AR2Radar(c); compare_row.addWidget(self.radar,0,Qt.AlignVCenter); compare_bars=QVBoxLayout(); compare_bars.setSpacing(4); compare_row.addLayout(compare_bars,1); l.addLayout(compare_row); names=QHBoxLayout(); self.comp_names=[]
        for title,tone in (('Recomendado','jade'),('Candidato comparado','muted')):
            col=QVBoxLayout(); col.setSpacing(2); col.addWidget(self.label(title,tone=tone)); score=self.label('—',tone=tone,size=19); name=self.label('—',wrap=True); col.addWidget(score); col.addWidget(name); names.addLayout(col,1); self.comp_names.append((score,name))
        compare_bars.addLayout(names); self.comp_axes=[]; self.comp_deltas=[]; self.delta_charts=[]
        columns=QGridLayout(); columns.setContentsMargins(0,1,0,0); columns.setHorizontalSpacing(7); columns.setVerticalSpacing(5); columns.setColumnStretch(3,1)
        columns.addWidget(_M6AR5DeltaAxis(c),0,3)
        for col,heading in ((0,'Dimensão'),(1,'Rec.'),(2,'Comp.'),(4,'Δ pts')):
            header=self.label(heading); header.setAlignment(Qt.AlignCenter if col else Qt.AlignLeft|Qt.AlignVCenter); columns.addWidget(header,0,col)
        for row,(title,tone) in enumerate((('Urgência','coral'),('Necessidade','cyan'),('Momento','purple')),1):
            title_label=self.label(title,tone=tone); title_label.setFixedWidth(88); columns.addWidget(title_label,row,0); vals=[]
            for col,t in ((1,tone),(2,'muted')):
                v=self.label('—',tone=t); v.setFixedWidth(48); v.setAlignment(Qt.AlignCenter); columns.addWidget(v,row,col); vals.append(v)
            chart=_M6AR4Delta(c); columns.addWidget(chart,row,3); self.delta_charts.append(chart)
            delta=self.label('—',tone='text'); delta.setFixedWidth(52); delta.setAlignment(Qt.AlignRight|Qt.AlignVCenter); columns.addWidget(delta,row,4); self.comp_deltas.append(delta); self.comp_axes.append(vals)
        compare_bars.addLayout(columns); compare_bars.addWidget(self.label('Δ = recomendado − comparado, em pontos. Coral: desvantagem · jade: vantagem.',wrap=True)); pl.addWidget(self.comparison_panel)
        p,l=self.panel('Por que outro tópico não apareceu?'); h=QHBoxLayout(); self.lookup=QLineEdit(); self.lookup.setObjectName('m6aSearch'); self.lookup.setPlaceholderText(o.lab_busca.placeholderText()); self.lookup.setText(o.lab_busca.text()); self.lookup.setClearButtonEnabled(True); self.lookup.setFixedHeight(32); self.lookup.textChanged.connect(lambda v:self.edit(o.lab_busca,v)); self.lookup.returnPressed.connect(lambda:self.action('explain')); h.addWidget(self.lookup,1); self.explain_btn=self.button('Explicar',lambda:self.action('explain')); h.addWidget(self.explain_btn); l.addLayout(h); self.diag_explanation=self.label('Simule primeiro e depois pesquise um conteúdo.',tone='text',wrap=True,decimal=True); self.diag_explanation.setTextInteractionFlags(Qt.TextSelectableByMouse); l.addWidget(self.diag_explanation); pl.addWidget(p); self.diag_status=self.label('—',wrap=True); pl.addWidget(self.diag_status); pl.addStretch(1); self.select(0)
    def label(self,text,kind='Label',tone=None,size=None,wrap=False,decimal=False):
        w=_M6AR5DecimalLabel() if decimal else QLabel(); w.setText(str(text)); w.setObjectName('m6a'+kind); w.setTextFormat(Qt.PlainText); w.setWordWrap(wrap); w.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Maximum); w.setMargin(0)
        if tone or size:w.setStyleSheet(f'background:transparent;border:0;color:{self.c[tone or "text"]};font-size:{size or 12}px;padding:0;margin:0;min-height:0px;'+('font-weight:700;' if size else ''))
        return w
    def panel(self,title=None):
        p=QFrame(); p.setObjectName('m6aPanel'); l=QVBoxLayout(p); l.setContentsMargins(10,6,10,6); l.setSpacing(4)
        if title:l.addWidget(self.label(title,kind='Title'))
        return p,l
    def page(self,scroll):
        w=QWidget(); l=QVBoxLayout(w); l.setContentsMargins(0,0,0,0); l.setSpacing(4)
        if scroll:
            s=QScrollArea(); s.setFrameShape(QFrame.NoFrame); s.setWidgetResizable(True); s.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded); s.setWidget(w); self.stack.addWidget(s)
        else:self.stack.addWidget(w)
        return l
    def button(self,text,callback,name='m6aBtn'):
        b=QPushButton(text); b.setObjectName(name); b.setFixedHeight(30 if name in ('m6aWrite','m6aSim') else 32); b.clicked.connect(callback); return b
    def combo(self,items):
        w=_M5AR2PeriodCombo(self,self.c); w.setObjectName('m6aCombo'); w.setFixedHeight(32)
        for label,value in items:w.addItem(label,value)
        return w
    def bar(self,tone):
        b=QProgressBar(); b.setRange(0,1000); b.setTextVisible(False); b.setFixedHeight(5); b.setStyleSheet(f'QProgressBar{{background:{self.c["track"]};border:0;border-radius:2px;}} QProgressBar::chunk{{background:{self.c[tone]};border-radius:2px;}}'); return b
    def select(self,i):
        changed=self.stack.currentIndex()!=i; self.stack.setCurrentIndex(i)
        if changed and isinstance(self.stack.currentWidget(),QScrollArea):self.stack.currentWidget().verticalScrollBar().setValue(0)
        for j,b in enumerate(self.nav):b.setChecked(i==j)
    def native_inputs(self):return tuple(s.value() for _,s in self.inputs)+(self.o.lab_proteger.isChecked(),)
    def edit(self,src,value):
        if self._syncing or self.failed or self.busy:return
        try:
            self.sync()
            if isinstance(src,QSpinBox):src.setValue(value)
            elif isinstance(src,QCheckBox):src.setChecked(value)
            else:
                src.setText(value)
                self.explanation=None
            self.sync()
        except Exception:self.fail()
    def action(self,key):
        if self.failed or self.busy:return
        try:
            self.sync()
            if key=='explain' and not self.valid:
                self.diag_explanation.setText('Simule um resultado válido primeiro.'); return
            if key in ('apply','restore'):
                text='Aplicar os pesos informados às próximas recomendações?' if key=='apply' else 'Restaurar e gravar os pesos padrão do Motor V5?'
                if QMessageBox.question(self,'Motor V5 · alteração real',text,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            btn=self.native_buttons[key]
            if not btn.isEnabled():return
            self.busy=True
            try:btn.click()
            finally:self.busy=False
            self.sync()
            if key=='explain' and self.valid:self.explanation=self.o.lab_explicacao.text(); self.diag_explanation.setText(self.explanation)
        except Exception:self.fail()
    def filter(self):
        if self.failed or self._syncing:return
        try:self.fill_ranking()
        except Exception:self.fail()
    def fill_ranking(self):
        key=(self.rows,self.query.text(),self.band.currentData(),self.order.currentData(),self.recommended_index)
        score=_m5br2_decimal(self.o.lab_score.text()) if self.valid else '—'
        if self.summary_values[1].text()!=score:self.summary_values[1].setText(score)
        if key==self.rank_key:return
        result=_m6a_rows(*key[:4]); count,highest=_m6ar2_summary(result); self.summary_values[0].setText(str(count)); self.summary_values[2].setText('—' if highest is None else f'{highest:.1f}'.replace('.',','))
        t=self.table; old=t.blockSignals(True); t.setUpdatesEnabled(False)
        try:
            t.clearSelection(); t.setCurrentCell(-1,-1); t.setRowCount(len(result))
            for row,(original,values) in enumerate(result):
                for col,value in enumerate(values):
                    item=QTableWidgetItem(_m5br2_decimal(value) if col==6 else value); item.setToolTip(value); item.setData(Qt.UserRole,original); item.setData(Qt.UserRole+1,original==self.recommended_index);
                    if original==self.recommended_index:item.setToolTip(value+' · Tópico recomendado pelo motor')
                    t.setItem(row,col,item)
            self.count.setText(f'{len(result)} de {len(self.rows)} tópicos'); self.rank_key=key
        finally:t.setUpdatesEnabled(True); t.blockSignals(old)
    def rank_select(self,row,col,*_):
        if self.failed or self._syncing or self.busy or row<0:return
        try:
            item=self.table.item(row,0); original=item.data(Qt.UserRole) if item else None
            if original is None or not self.valid or _m5b_norm(self.o.lab_escolhido.text()).startswith('falha na simulacao') or self.o.lab_relatorio is not self.report or _m6a_snapshot(self.o.lab_tabela)!=self.rows:
                self.sync(); return
            t=self.o.lab_tabela
            if not 0<=original<t.rowCount():return
            prior=t.currentRow(); t.setCurrentCell(original,0)
            if prior==original:self.o.selecionar_linha_laboratorio()
            self.explanation=self.o.lab_explicacao.text(); self.diag_explanation.setText(self.explanation)
        except Exception:self.fail()
    def sync(self):
        if self._syncing or self.failed or self.busy:return
        self._syncing=True
        try:
            o=self.o; inputs=self.native_inputs(); self.weight_bar.assign(inputs[:3]); self.weight_info.setText(o.lab_pesos_info.text())
            for w,s in (*self.inputs,(self.protect,o.lab_proteger),(self.lookup,o.lab_busca)):
                old=w.blockSignals(True)
                try:
                    if isinstance(w,QSpinBox):w.setValue(s.value())
                    elif isinstance(w,QCheckBox):w.setChecked(s.isChecked())
                    else:
                        if w.text()!=s.text():w.setText(s.text())
                finally:w.blockSignals(old)
            for slider,spin in self.sliders:
                old=slider.blockSignals(True)
                try:slider.setValue(spin.value())
                finally:slider.blockSignals(old)
            self.protect_state.setText('Ativa (rascunho)' if inputs[3] else 'Inativa (rascunho)'); report=o.lab_relatorio; chosen=o.lab_escolhido.text(); failure=_m5b_norm(chosen).startswith('falha na simulacao'); self.valid=isinstance(report,dict) and bool(report) and not failure
            if report is not self.report:
                self.report=report; self.report_inputs=inputs if self.valid else None; self.explanation=None
            if not self.valid:self.explanation=None; self.report_inputs=None
            dirty=self.valid and inputs!=self.report_inputs; state='Desatualizado · simule novamente' if dirty else 'Última simulação' if self.valid else 'Sem simulação válida';
            if self.score_state.text()!=state:
                self.score_state.setText(state); self.score_state.setStyleSheet(f'background:transparent;border:0;color:{self.c["gold" if dirty else "muted"]};font-size:12px;padding:0;margin:0;min-height:0px;')
            self.score.assign(_m5br2_decimal(o.lab_score.text()) if self.valid else '—'); self.chosen.setText(chosen if self.valid or failure else 'Aguardando simulação'); self.criterion.setText(o.lab_criterio.text() if self.valid or failure else '—'); self.diag_chosen.setText(self.chosen.text()); self.diag_criterion.setText(self.criterion.text()); self.diag_comparison.setText(o.lab_comparacao.text() if self.valid else '—')
            for val,bar,attr in self.result_labels:
                txt=getattr(o,attr).text() if self.valid else '—'; val.setText(txt); n=_m5b_number(txt); bar.setValue(round(10*max(0,min(100,n or 0)))); bar.setVisible(n is not None)
            self.rows=_m6a_snapshot(o.lab_tabela) if self.valid else (); self.recommended_index=_m6ar1_selected_index(report) if self.valid else None
            if self.recommended_index is not None:
                idx=self.recommended_index; rec=report.get('ranking')[idx]
                if idx>=len(self.rows) or self.rows[idx][1:3]!=(str(rec.get('disciplina') or '—'),str(rec.get('topico') or '—')):self.recommended_index=None
            data=_m6ar1_comparison(report) if self.valid else None
            if data!=self.comparison_key:
                self.comparison_key=data
                if data is not None:
                    for (score,name),record in zip(self.comp_names,data):score.setText(f'{record[1]:.1f}'.replace('.',',')); name.setText(record[0])
                    for axis,bars in enumerate(self.comp_axes,2):
                        for label,record in zip(bars,data):label.setText(f'{record[axis]:.0f}/100')
                        difference=data[0][axis]-data[1][axis]; self.delta_charts[axis-2].assign(difference); self.comp_deltas[axis-2].setText(_m6ar3_difference(data[0][axis],data[1][axis]))
            if data is None:
                for delta,chart in zip(self.comp_deltas,self.delta_charts):delta.setText('—'); chart.assign(None)
            self.radar.assign(data); self.comparison_panel.setVisible(data is not None); self.fill_ranking(); msg='Falha na simulação. Resultado anterior ocultado.' if failure else 'Aguardando simulação válida.' if not self.valid else 'Pesos ou proteção editados. O resultado exibido é da última simulação; simule novamente.' if inputs!=self.report_inputs else 'Resultado da última simulação do Motor V5. Simular não altera a configuração real.'
            for w in (self.lab_status,self.rank_status,self.diag_status):w.setText(msg)
            self.explain_btn.setEnabled(self.valid and self.native_buttons['explain'].isEnabled()); self.diag_explanation.setText(self.explanation if self.explanation is not None else 'Pesquise um conteúdo ou selecione um tópico no Ranking.' if self.valid else 'Simule primeiro e depois pesquise um conteúdo.')
        finally:self._syncing=False
    def fail(self):
        import logging
        logging.getLogger(__name__).exception('M6 A: retorno ao laboratório original'); self.failed=True
        if hasattr(self,'timer'):self.timer.stop()
        self.hide(); self.source.show()


def _m6a_install(page,tema):
    import logging
    source=None; view=None
    try:
        tabs=page.findChild(QTabWidget,'statisticsTabs')
        if tabs is None:return
        aba=next((tabs.widget(i) for i in range(tabs.count()) if tabs.tabText(i)=='Algoritmo'),None)
        if aba is None or aba.layout() is None:return
        source=aba.findChild(QScrollArea,'algorithmLabScroll')
        if source is None:return
        o=page
        while o is not None and not hasattr(o,'lab_tabela'):o=o.parentWidget()
        if o is None:return
        required={'lab_peso_urgencia':QSpinBox,'lab_peso_necessidade':QSpinBox,'lab_peso_momento':QSpinBox,'lab_proteger':QCheckBox,'lab_pesos_info':QLabel,'lab_score':QLabel,'lab_urgencia':QLabel,'lab_necessidade':QLabel,'lab_momento':QLabel,'lab_escolhido':QLabel,'lab_criterio':QLabel,'lab_comparacao':QLabel,'lab_tabela':QTableWidget,'lab_busca':QLineEdit,'lab_explicacao':QLabel}
        for name,cls in required.items():
            obj=getattr(o,name,None)
            if not isinstance(obj,cls) or not source.isAncestorOf(obj):return
        expected=['#','Disciplina','Tópico','Urgência','Necessidade','Momento','Score','Faixa']
        if o.lab_tabela.columnCount()!=8 or any(o.lab_tabela.horizontalHeaderItem(i) is None or o.lab_tabela.horizontalHeaderItem(i).text()!=v for i,v in enumerate(expected)):return
        buttons={}
        for key,text in (('sim','Simular resultado'),('apply','Aplicar configuração'),('restore','Restaurar padrão'),('explain','Explicar')):
            matches=[b for b in source.findChildren(QPushButton) if b.text()==text]
            if len(matches)!=1:return
            buttons[key]=matches[0]
        light=normalizar_tema(tema)=='claro'; old=getattr(aba,'_m6a_view',None)
        if old is not None:
            if old.failed or old.light==light:return
            old.timer.stop()
            try:tabs.currentChanged.disconnect(old.active)
            except (RuntimeError,TypeError):pass
            aba.layout().removeWidget(old); old.hide(); old.deleteLater(); aba._m6a_view=None; source.show()
        view=_M6AView(aba,o,source,buttons,light); view.hide(); aba.layout().addWidget(view,1); view.timer=QTimer(view); view.timer.setInterval(1500); view.sync()
        def tick():
            if tabs.currentWidget() is aba and aba.isVisible() and not view.failed:
                try:view.sync()
                except Exception:view.fail()
        gate=_m7e2_attach(view,tabs,aba,view.timer,tick,lambda:view.failed)
        view.active=gate.active
        gate.watch_table(o.lab_tabela)
        for control in (o.lab_peso_urgencia,o.lab_peso_necessidade,o.lab_peso_momento):gate.watch(control.valueChanged)
        gate.watch(o.lab_proteger.toggled); gate.watch(o.lab_busca.textChanged)
        for button in buttons.values():gate.watch(button.clicked)
        aba._m6a_view=view; source.hide(); view.show(); gate.active()
    except Exception:
        logging.getLogger(__name__).exception('M6 A: falha de integração visual')
        if view is not None:
            if hasattr(view,'timer'):view.timer.stop()
            if hasattr(view,'active'):
                try:tabs.currentChanged.disconnect(view.active)
                except (RuntimeError,TypeError):pass
            if getattr(aba,'_m6a_view',None) is view:aba._m6a_view=None
            aba.layout().removeWidget(view); view.hide(); view.deleteLater()
        if source is not None:source.show()


_m6a_style_original=aplicar_estilo_estatisticas_premium

def aplicar_estilo_estatisticas_premium(pagina: QWidget, tema='futurista'):
    _m6a_style_original(pagina,tema)
    QTimer.singleShot(0,lambda:_m6a_install(pagina,tema))

# M6 B — Memória Acadêmica. Read-only presentation of the native recent table.
from datetime import timedelta as _M6BTimedelta


def _m6b_int(value):
    text=str(value).strip()
    if not _m5b_re.fullmatch(r'\d+(?:\.\d{3})*',text):return None
    try:return int(text.replace('.',''))
    except (ValueError,OverflowError):return None


def _m6b_counts(row):
    q,a=(_m6b_int(row[i]) for i in (3,4))
    return (q,a) if q is not None and a is not None and 0<=a<=q else None


def _m6b_pct(row):
    counts=_m6b_counts(row)
    return 100*counts[1]/counts[0] if counts and counts[0]>0 else None


def _m6b_fmt(n):
    return f'{n:,}'.replace(',','.')


def _m6b_filter(rows,query='',discipline='',days=0,order='recent',today=None):
    today=today or _M5BDate.today(); terms=_m5b_norm(_m6ar3_single_line(query)).split(); out=[]
    for i,row in enumerate(rows):
        if discipline and row[1]!=discipline:continue
        hay=_m5b_norm(_m6ar3_single_line(' '.join(row[:3])))
        if not all(t in hay for t in terms):continue
        if days:
            d=_m5b_date(row[0])
            if d is None or not today-_M6BTimedelta(days=days-1)<=d<=today:continue
        out.append((i,row))
    if order=='old':return list(reversed(out))
    if order in ('high','low','volume'):
        def key(pair):
            i,row=pair; counts=_m6b_counts(row); n=counts[0] if order=='volume' and counts else _m6b_pct(row) if order!='volume' else None
            return (n is None,(n or 0)*(1 if order=='low' else -1),i)
        return sorted(out,key=key)
    return out


def _m6b_summary(pairs):
    valid=[v for _,r in pairs if (v:=_m6b_counts(r)) is not None]
    q=sum(v[0] for v in valid); a=sum(v[1] for v in valid)
    return len(pairs),q,a,(100*a/q if q else None),len(pairs)-len(valid)


def _m6b_series(pairs):
    # Native source is newest-first; reverse ties as well. No invented values.
    return tuple((r[0],_m6b_pct(r)) for _,r in sorted(pairs,key=lambda p:p[0],reverse=True))


def _m6b_snapshot(table):
    rows=[]
    for i in range(table.rowCount()):
        cells=[table.item(i,j) for j in range(6)]
        if any(c is None for c in cells):return None
        rows.append(tuple(c.text() for c in cells)+(cells[2].data(Qt.UserRole),)+tuple(cells[2].data(Qt.UserRole+1) or ('Não informada','—')))
    return tuple(rows)


def _m6b_tone(pct):
    # Same thresholds as the native recent table: <60 danger, >=90 success.
    return 'muted' if pct is None else 'coral' if pct<60 else 'jade' if pct>=90 else 'text'


# M6 B R1 — visual helpers; no new academic criteria.


def _m6br1_axis(values, detailed):
    valid=[v for v in values if v is not None and 0<=v<=100]
    lower=max(0,min(70,10*math.floor(min(valid)/10))) if detailed and valid else 0
    if not lower:return 0,(0,25,50,75,100)
    # Limit labels to four in the compact chart to prevent vertical overlap.
    span=100-lower; step=10*math.ceil(span/30); ticks=tuple(range(lower,100,step))
    if 100-ticks[-1]<step/2 and len(ticks)>1:ticks=ticks[:-1]
    return lower,ticks+(100,)


def _m6br1_chart_records(pairs):
    return tuple((r[0],_m6b_pct(r),r[1],r[2],r[3],r[4]) for _,r in sorted(pairs,key=lambda p:p[0],reverse=True))


class _M6BR1Tip(QLabel):
    """Local tooltip surface, without application-wide palette or QSS mutation."""
    def __init__(self,parent,c):
        super().__init__(parent,Qt.ToolTip); self.setObjectName('m6br1LocalTip'); self.setTextFormat(Qt.PlainText); self.setWordWrap(True); self.setMargin(0); self.setAttribute(Qt.WA_ShowWithoutActivating); self.setAttribute(Qt.WA_TransparentForMouseEvents); self.setStyleSheet(f"QLabel#m6br1LocalTip {{background:{c['panel']};color:{c['text']};border:1px solid {c['line']};border-radius:4px;padding:5px 8px;font-size:11px;}}")
        self.timer=QTimer(self); self.timer.setSingleShot(True); self.timer.timeout.connect(self.hide)
    def present(self,text,point):
        from PySide6.QtGui import QGuiApplication
        screen=QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
        if screen is None:return
        area=screen.availableGeometry(); self.setText(text); self.setFixedWidth(max(80,min(390,area.width()-12,self.fontMetrics().horizontalAdvance(max(text.splitlines(),key=len,default=''))+24))); self.adjustSize()
        self.move(max(area.left(),min(point.x()+12,area.right()-self.width()+1)),max(area.top(),min(point.y()+16,area.bottom()-self.height()+1))); self.show(); self.timer.start(4500)


class _M6BR1Distribution(QWidget):
    def __init__(self,c):
        super().__init__(); self.c=c; self.q=0; self.a=0; self.setFixedHeight(5); self.setAccessibleName('Distribuição de acertos e erros')
    def assign(self,q,a):self.q=q; self.a=a; self.update()
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); r=QRectF(self.rect()); p.setPen(Qt.NoPen); p.setBrush(QColor(self.c['track'])); p.drawRoundedRect(r,2,2)
        if self.q>0:
            path=QPainterPath(); path.addRoundedRect(r,2,2); p.setClipPath(path); p.fillRect(r,QColor(self.c['coral'])); p.fillRect(QRectF(0,0,r.width()*self.a/self.q,r.height()),QColor(self.c['jade']))
        p.end()


# M6 B R2 — visual refinements; reference derived from existing filtered totals.
def _m6br2_dates(data, width):
    """Indices of chronological date labels; no calendar interpolation."""
    n=len(data)
    if n<=1:return tuple(range(n))
    slots=min(n,max(2,min(5,int(width//150)+1)))
    used={data[0][0],data[-1][0]}; result=[0]
    for k in range(1,slots-1):
        i=round(k*(n-1)/(slots-1))
        if 0<i<n-1 and data[i][0] not in used:
            result.append(i); used.add(data[i][0])
    if data[-1][0]!=data[0][0]:result.append(n-1)
    return tuple(result)


class _M6BR2Glyph(QWidget):
    """Local decorative line icon; never intercepts input."""
    def __init__(self,c,kind):
        super().__init__(); self.c=c; self.kind=kind; self.setFixedSize(36,36); self.setAttribute(Qt.WA_TransparentForMouseEvents)
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); c=self.c; tone='muted' if self.kind=='calendar' else 'cyan'
        p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(c['line']),1)); p.drawRoundedRect(QRectF(1,1,34,34),7,7)
        p.setPen(QPen(QColor(c[tone]),1.4,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        if self.kind=='calendar':
            p.drawRoundedRect(QRectF(9,10,18,17),2,2); p.drawLine(QPointF(9,15),QPointF(27,15))
            for x in (14,22):p.drawLine(QPointF(x,8),QPointF(x,13))
            for x in (14,18,22):p.drawPoint(QPointF(x,20)); p.drawPoint(QPointF(x,24))
        else:
            for y in (12,18,24):
                if y==12:
                    path=QPainterPath(QPointF(8,y)); path.lineTo(18,y-5); path.lineTo(28,y); path.lineTo(18,y+5); path.closeSubpath(); p.drawPath(path)
                else:
                    p.drawLine(QPointF(8,y),QPointF(18,y+5)); p.drawLine(QPointF(18,y+5),QPointF(28,y))
        p.end()


class _M6BR1Ring(QWidget):
    def __init__(self,c):
        super().__init__(); self.c=c; self.value=None; self.setFixedSize(48,48); self.setAccessibleName('Desempenho ponderado')
    def assign(self,value):self.value=value; self.update()
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); r=QRectF(7,7,34,34); p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(self.c['track']),3)); p.drawEllipse(r)
        for i in range(36):
            angle=i*math.tau/36; cs=math.cos(angle); sn=math.sin(angle); outer=23 if i%3==0 else 22
            p.setPen(QPen(QColor(self.c['line']),.8)); p.drawLine(QPointF(24+20*cs,24+20*sn),QPointF(24+outer*cs,24+outer*sn))
        p.setPen(QPen(QColor(self.c['line']),.8)); p.drawEllipse(QRectF(12,12,24,24))
        if self.value is not None and self.value>0:
            p.setPen(QPen(QColor(self.c[_m6b_tone(self.value)]),3,Qt.SolidLine,Qt.RoundCap)); p.drawArc(r,90*16,-round(360*16*self.value/100))
        p.end()


class _M6BChart(QWidget):
    def __init__(self,c):
        super().__init__(); self.c=c; self.data=(); self.reference=None; self.detailed=False; self.points=[]; self.setFixedHeight(83); self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed); self.setAccessibleName('Desempenho por sessão, em ordem cronológica'); self.setMouseTracking(True); self.tip=_M6BR1Tip(self,c); self.hovered=None
    def assign(self,data,reference=None):
        if data!=self.data or reference!=self.reference:self.data=data; self.reference=reference; self.points=[]; self.hovered=None; self.tip.hide(); self.update()
    def mode(self,detail):
        self.detailed=bool(detail); self.points=[]; self.hovered=None; self.tip.hide(); self.update()
    def hideEvent(self,event):self.tip.hide(); super().hideEvent(event)
    def leaveEvent(self,event):self.hovered=None; self.tip.hide(); self.update(); super().leaveEvent(event)
    def mouseMoveEvent(self,event):
        pos=event.position(); hit=min(self.points,key=lambda t:(t[1].x()-pos.x())**2+(t[1].y()-pos.y())**2,default=None)
        if hit is None or (hit[1].x()-pos.x())**2+(hit[1].y()-pos.y())**2>100:
            self.hovered=None; self.tip.hide(); self.update(); return
        i=hit[0]
        if i!=self.hovered or not self.tip.isVisible():
            self.hovered=i; d,v,s,t,q,a=self.data[i]; self.tip.present(f"{d} · {_m6ar3_single_line(s)}\n{_m6ar3_single_line(t)}\n{q} questões · {a} acertos · {v:.1f}%".replace(f'{v:.1f}%',f'{v:.1f}%'.replace('.',',')),event.globalPosition().toPoint()); self.update()
    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); c=self.c; w=self.width(); h=self.height(); f=QFont('Segoe UI'); f.setPixelSize(10); p.setFont(f); self.points=[]
        left=40.; right=max(left+1,w-16.); top=8.; bottom=h-19.; height=max(1.,bottom-top)
        values=[r[1] for r in self.data]; valid=any(v is not None for v in values)
        lower,ticks=_m6br1_axis(values+([self.reference] if self.reference is not None else []),self.detailed)
        def y(v):return bottom-height*(v-lower)/(100-lower)
        n=len(self.data)
        def x(i):return (left+right)/2 if n==1 else left+(right-left)*i/max(1,n-1)
        for v in ticks:
            yy=y(v); p.setPen(QPen(QColor(c['line']),.8,Qt.DotLine)); p.drawLine(QPointF(left,yy),QPointF(right,yy)); p.setPen(QColor(c['muted'])); p.drawText(QRectF(0,yy-7,left-6,14),Qt.AlignRight|Qt.AlignVCenter,str(v)+'%')
        # Keep missing records as gaps. Fill each continuous segment separately.
        segments=[]; segment=[]
        for i,r in enumerate(self.data):
            v=r[1]
            if v is None:
                if segment:segments.append(segment); segment=[]
                continue
            point=QPointF(x(i),y(v)); self.points.append((i,point)); segment.append(point)
        if segment:segments.append(segment)
        p.save(); p.setClipRect(QRectF(left-4,top-4,right-left+8,height+8),Qt.IntersectClip)
        for segment in segments:
            if len(segment)<2:continue
            area=QPainterPath(QPointF(segment[0].x(),bottom))
            for point in segment:area.lineTo(point)
            area.lineTo(QPointF(segment[-1].x(),bottom)); area.closeSubpath()
            g=QLinearGradient(0,top,0,bottom); a=QColor(c['cyan']); a.setAlpha(31); b=QColor(c['cyan']); b.setAlpha(2); g.setColorAt(0,a); g.setColorAt(1,b); p.fillPath(area,QBrush(g))
        if valid and self.reference is not None:
            yy=y(self.reference); p.setPen(QPen(QColor(c['gold']),1.1,Qt.DashLine)); p.drawLine(QPointF(left,yy),QPointF(right,yy))
        for segment in segments:
            p.setPen(QPen(QColor(c['cyan']),1.6,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            for a,b in zip(segment,segment[1:]):p.drawLine(a,b)
        for i,point in self.points:
            v=self.data[i][1]; p.setPen(QPen(QColor(c['panel']),.8)); p.setBrush(QColor(c[_m6b_tone(v)])); radius=4.1 if i==self.hovered else 2.8; p.drawEllipse(point,radius,radius)
        p.restore(); p.setPen(QColor(c['muted'])); p.setBrush(Qt.NoBrush)
        if not self.points:p.drawText(QRectF(left,top,right-left,height),Qt.AlignCenter,'Nenhum resultado percentual disponível')
        else:
            for i in _m6br2_dates(self.data,right-left):
                if n==1 or self.data[0][0]==self.data[-1][0]:rect=QRectF(left,bottom+3,right-left,14); align=Qt.AlignHCenter
                elif i==0:rect=QRectF(left,bottom+3,106,14); align=Qt.AlignLeft
                elif i==n-1:rect=QRectF(right-106,bottom+3,106,14); align=Qt.AlignRight
                else:rect=QRectF(x(i)-53,bottom+3,106,14); align=Qt.AlignHCenter
                p.drawText(rect,align|Qt.AlignVCenter,self.data[i][0])
        p.end()


class _M6BDelegate(QStyledItemDelegate):
    def __init__(self,table,c):super().__init__(table); self.c=c; self.tip=_M6BR1Tip(table,c); table.viewport().installEventFilter(self)
    def eventFilter(self,obj,event):
        if event.type() in (QEvent.Leave,QEvent.Hide,QEvent.Wheel,QEvent.MouseButtonPress):self.tip.hide()
        return super().eventFilter(obj,event)
    def helpEvent(self,event,view,option,index):
        if event.type()!=QEvent.ToolTip:return super().helpEvent(event,view,option,index)
        text=_m6ar3_single_line(index.data(Qt.DisplayRole) or ''); f=QFont(option.font); f.setPixelSize(12); f.setBold(index.column()==6)
        from PySide6.QtGui import QFontMetrics
        if index.column() in (1,2) and QFontMetrics(f).horizontalAdvance(text)>max(0,option.rect.width()-16):
            self.tip.present(text,event.globalPos())
        else:self.tip.hide()
        return True
    def paint(self,p,opt,index):
        p.save(); r=QRectF(opt.rect); p.setClipRect(r,Qt.IntersectClip); p.setRenderHint(QPainter.Antialiasing); c=self.c; col=index.column(); text=_m6ar3_single_line(index.data(Qt.DisplayRole) or ''); selected=bool(opt.state & QStyle.State_Selected)
        p.fillRect(r,QColor(c['selected'] if selected else c['panel']));
        if selected and col==0:p.fillRect(QRectF(r.left(),r.top()+2,2,max(0,r.height()-4)),QColor(c['jade']));
        p.setPen(QPen(QColor(c['line']),1)); p.drawLine(r.bottomLeft(),r.bottomRight())
        if index.data(Qt.UserRole+2):p.setPen(QPen(QColor(c['track']),1)); p.drawLine(r.topLeft(),r.topRight())
        f=QFont(opt.font); f.setPixelSize(12); f.setBold(col==6); p.setFont(f); tone={0:'muted',3:'cyan',4:'jade',5:'coral' if (_m6b_int(text) or 0)>0 else 'muted',6:_m6b_tone(index.data(Qt.UserRole+1))}.get(col,'text'); p.setPen(QColor(c[tone])); inner=r.adjusted(8,0,-8,0)
        if col==6 and index.data(Qt.UserRole+1) is not None and inner.width()>90:
            value=float(index.data(Qt.UserRole+1)); tw=54; bw=max(0,inner.width()-tw-7); y=r.center().y()-2; p.setPen(Qt.NoPen); p.setBrush(QColor(c['track'])); p.drawRoundedRect(QRectF(inner.left(),y,bw,4),2,2); p.setBrush(QColor(c[tone])); p.drawRoundedRect(QRectF(inner.left(),y,bw*value/100,4),2,2); p.setPen(QColor(c[tone])); p.drawText(QRectF(inner.right()-tw,r.top(),tw,r.height()),Qt.AlignRight|Qt.AlignVCenter,text)
        else:
            alignment=(Qt.AlignLeft if col in (1,2) else Qt.AlignHCenter)|Qt.AlignVCenter|Qt.TextSingleLine
            p.drawText(inner,alignment,p.fontMetrics().elidedText(text,Qt.ElideRight,max(0,int(inner.width()))))
        p.restore()


def _m8_paginacao(registros,pagina,tamanho=40):
    tamanho=max(1,int(tamanho))
    paginas=max(1,(len(registros)+tamanho-1)//tamanho)
    pagina=max(0,min(int(pagina),paginas-1))
    return pagina,registros[pagina*tamanho:(pagina+1)*tamanho],paginas


class _M6BView(QWidget):
    def __init__(self,parent,owner,source,light):
        super().__init__(parent); self.owner=owner; self.source=source; self.light=light; self.c=c=_m5a_palette(light); self.failed=False; self.rows=None; self.filtered=[]; self._rendering=False; self.day=None; self._m8_key=None; self._m8_scope=None; self._m8_page=0; self._m8_page_rows=[]; self.setObjectName('m6bRoot')
        self.setStyleSheet(f'''QWidget#m6bRoot {{background:{c['bg']};}} QFrame#m6bPanel {{background:{c['panel']};border:1px solid {c['line']};border-radius:7px;}} QComboBox#m6bCombo {{padding-right:23px;}} QComboBox#m6bCombo::drop-down {{border:0;width:20px;background:transparent;}} QComboBox#m6bCombo::down-arrow {{image:none;width:0px;height:0px;}} QLabel#m6bLabel {{background:transparent;border:0;color:{c['muted']};font-size:12px;padding:0;margin:0;min-height:0px;}} QPushButton#m6bButton,QLineEdit#m6bSearch,QComboBox#m6bCombo {{background:{c['panel']};color:{c['text']};border:1px solid {c['line']};border-radius:5px;padding:3px 8px;font-size:12px;min-height:22px;}} QPushButton#m6bButton:hover,QPushButton#m6bButton:focus,QLineEdit#m6bSearch:focus,QComboBox#m6bCombo:focus {{border-color:{c['cyan']};background:{c['hover']};}} QTableWidget#m6bTable {{background:{c['panel']};border:0;color:{c['text']};outline:0;}} QTableWidget#m6bTable QHeaderView::section {{background:{c['panel']};color:{c['muted']};border:0;border-bottom:1px solid {c['line']};padding:4px 8px;font-size:12px;font-weight:600;}} QComboBox#m6bCombo {{padding-right:23px;}}''')
        outer=QVBoxLayout(self); outer.setContentsMargins(0,0,0,0); outer.setSpacing(3)
        nav=QHBoxLayout(); nav.setContentsMargins(0,0,0,0); nav.setSpacing(3); self._m9_rev_tabs=[]
        self._m9_rev_stack=_M5AR2Stack(self); history=QWidget(self._m9_rev_stack)
        self._m9_agenda=_M9Insights(self._m9_rev_stack,owner,'agenda',c)
        self._m9_rev_stack.addWidget(self._m9_agenda); self._m9_rev_stack.addWidget(history)
        for i,title in enumerate(('Agenda','Histórico e pontualidade')):
            b=QPushButton(title); b.setObjectName('m9r1ReviewTab'); b.setCheckable(True); b.setChecked(i==0); b.setFixedHeight(27)
            b.setStyleSheet(f"QPushButton#m9r1ReviewTab{{background:transparent;color:{c['muted']};border:0;border-bottom:2px solid transparent;border-radius:4px;padding:2px 12px;min-height:0px;font-size:12px;}} QPushButton#m9r1ReviewTab:checked{{background:{c['panel']};color:{c['text']};border-bottom:2px solid {c['cyan']};font-weight:600;}} QPushButton#m9r1ReviewTab:hover{{background:{c['hover']};}} QPushButton#m9r1ReviewTab:focus{{border:1px solid {c['cyan']};border-bottom:2px solid {c['cyan']};}}")
            b.clicked.connect(lambda checked=False,i=i:self._m9_select_rev(i)); nav.addWidget(b); self._m9_rev_tabs.append(b)
        nav.addStretch(); outer.addLayout(nav); outer.addWidget(self._m9_rev_stack,1)
        root=QVBoxLayout(history); root.setContentsMargins(3,2,3,2); root.setSpacing(4)
        head=QHBoxLayout(); head.setSpacing(10); head.addWidget(self.label('Revisões recentes','text',20,True)); head.addWidget(self.label('Memória e desempenho acadêmico'),1); self.count=self.label('—'); head.addWidget(self.count); root.addLayout(head)
        metrics=QHBoxLayout(); metrics.setSpacing(5); self.metrics=[]
        for title,tone in (('Revisões filtradas','muted'),('Questões respondidas','cyan'),('Acertos · erros','jade'),('Desempenho ponderado','jade')):
            p,l=self.panel(); l.setContentsMargins(10,4,10,4); l.setSpacing(2); h=QHBoxLayout(); h.setSpacing(7); v=self.label('—',tone,23,True); self.metrics.append(v)
            if title=='Acertos · erros':
                left=QVBoxLayout(); left.setSpacing(1); left.addWidget(self.label('Acertos','jade',11)); left.addWidget(v); h.addLayout(left,1)
                right=QVBoxLayout(); right.setSpacing(1); lab=self.label('Erros','coral',11); lab.setAlignment(Qt.AlignRight); right.addWidget(lab); self.error_count=self.label('—','coral',21,True); self.error_count.setAlignment(Qt.AlignRight); right.addWidget(self.error_count); h.addLayout(right,1); l.addLayout(h); self.distribution=_M6BR1Distribution(c); l.addWidget(self.distribution)
            else:
                text=QVBoxLayout(); text.setSpacing(1); text.addWidget(self.label(title)); text.addWidget(v); h.addLayout(text,1)
                if title=='Desempenho ponderado':self.ring=_M6BR1Ring(c); h.addWidget(self.ring)
                else:h.addWidget(_M6BR2Glyph(c,'calendar' if title=='Revisões filtradas' else 'volume'))
                l.addLayout(h); l.addStretch()
            metrics.addWidget(p,1)
        root.addLayout(metrics)
        p,l=self.panel(); h=QHBoxLayout(); h.setSpacing(6); h.addWidget(self.label('Pulso de desempenho','text',14,True)); h.addWidget(self.label('Página atual · ordem cronológica'),1); self.reference_label=self.label('—','gold',11); self.reference_label.hide(); h.addWidget(self.reference_label); self.scale=self.combo([('Escala integral','full'),('Detalhamento','detail')]); self.scale.setVisible(False); h.addWidget(self.scale); self.toggle=self.button('Expandir gráfico'); self.toggle.setCheckable(True); self.toggle.setChecked(False); h.addWidget(self.toggle); l.addLayout(h); self.chart=_M6BChart(c); self.chart.hide(); l.addWidget(self.chart); self.scale.currentIndexChanged.connect(lambda *_:self.chart.mode(self.scale.currentData()=='detail')); self.toggle.toggled.connect(self.toggle_chart); root.addWidget(p)
        p,l=self.panel(); h=QHBoxLayout(); h.setSpacing(5); h.addWidget(self.label('Registro de revisões','text',14,True)); self.query=QLineEdit(); self.query.setObjectName('m6bSearch'); self.query.setPlaceholderText('Buscar disciplina, tópico ou data…'); self.query.setClearButtonEnabled(True); self.query.setMinimumWidth(160); self.query.setFixedHeight(29); h.addWidget(self.query,2); self.discipline=self.combo([('Todas as disciplinas','')]); self.discipline.setMinimumWidth(160); self.discipline.setMaximumWidth(245); h.addWidget(self.discipline,1); self.period=self.combo([('Últimas 40 revisões',0),('Últimos 7 dias',7),('Últimos 30 dias',30),('Últimos 90 dias',90)]); h.addWidget(self.period); self.order=self.combo([('Mais recentes','recent'),('Mais antigas','old'),('Maior desempenho','high'),('Menor desempenho','low'),('Mais questões','volume')]); h.addWidget(self.order); self.clear=self.button('Limpar'); h.addWidget(self.clear); l.addLayout(h)
        self.table=QTableWidget(); self.table.setObjectName('m6bTable'); self.table.setColumnCount(9); self.table.setHorizontalHeaderLabels(['Data','Disciplina','Tópico','Questões','Acertos','Erros','Resultado','Origem','Confiança']); self.table.setEditTriggers(QAbstractItemView.NoEditTriggers); self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.setSelectionMode(QAbstractItemView.SingleSelection); self.table.setSortingEnabled(False); self.table.setWordWrap(False); self.table.setShowGrid(False); self.table.setTextElideMode(Qt.ElideRight); self.table.verticalHeader().hide(); self.table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed); self.table.verticalHeader().setDefaultSectionSize(29); hd=self.table.horizontalHeader(); hd.setFixedHeight(26)
        for i,w in enumerate((82,145,0,68,62,54,112,146,87)):
            hd.setSectionResizeMode(i,QHeaderView.Interactive if w else QHeaderView.Stretch)
            if w:self.table.setColumnWidth(i,w)
            if i in (1,2):self.table.horizontalHeaderItem(i).setTextAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        self.table.setItemDelegate(_M6BDelegate(self.table,c)); self.table.cellDoubleClicked.connect(self.open_topic); l.addWidget(self.table,1); self.status=self.label('—'); l.addWidget(self.status); root.addWidget(p,1)
        pag=QHBoxLayout(); pag.addStretch(1); self._m8_prev=self.button('‹ Anterior'); self._m8_next=self.button('Próxima ›'); self._m8_page_label=self.label('—'); pag.addWidget(self._m8_prev); pag.addWidget(self._m8_page_label); pag.addWidget(self._m8_next); root.addLayout(pag)
        self._m8_prev.clicked.connect(lambda:self._m8_move(-1)); self._m8_next.clicked.connect(lambda:self._m8_move(1))
        self._m9_origin=self.combo([('Todas as origens',''),('Manual','Manual'),('Questões internas','Questões internas'),('Outras / não informadas','other')]); origin_row=QHBoxLayout(); origin_row.addWidget(self.label('Origem registrada')); origin_row.addWidget(self._m9_origin); origin_row.addStretch(); root.addLayout(origin_row); self._m9_origin.currentIndexChanged.connect(self._m8_filter_changed)
        self._m8_scope_label=self.label('Últimas 40 revisões · tópicos ativos do perfil · legados sem perfil excluídos.'); self._m8_scope_label.setWordWrap(True); root.addWidget(self._m8_scope_label)
        punctual,l=self.panel(); self._m8_punctual=self.label('Pontualidade · —'); self._m8_punctual.setWordWrap(True); l.addWidget(self._m8_punctual); self._m8_capitulos=self.label('Capítulos independentes · —'); self._m8_capitulos.setWordWrap(True); l.addWidget(self._m8_capitulos); root.addWidget(punctual)
        self._m8_punctual_key=None
        self.query.textChanged.connect(self._m8_filter_changed); self.discipline.currentIndexChanged.connect(self._m8_filter_changed); self.period.currentIndexChanged.connect(self._m8_period_changed); self.order.currentIndexChanged.connect(self._m8_filter_changed); self.clear.clicked.connect(self.reset)
    def _m9_select_rev(self,i):
        self._m9_rev_stack.setCurrentIndex(i)
        for j,b in enumerate(self._m9_rev_tabs):b.setChecked(i==j)
        if i==0:self._m9_agenda.refresh()
        else:self.sync()
    def label(self,text,tone='muted',size=12,bold=False):
        w=QLabel(str(text)); w.setObjectName('m6bLabel'); w.setTextFormat(Qt.PlainText); w.setStyleSheet(f'color:{self.c[tone]};font-size:{size}px;font-weight:{700 if bold else 400};'); return w
    def panel(self):
        p=QFrame(); p.setObjectName('m6bPanel'); l=QVBoxLayout(p); l.setContentsMargins(9,4,9,4); l.setSpacing(3); return p,l
    def button(self,text):
        w=QPushButton(text); w.setObjectName('m6bButton'); w.setFixedHeight(29); return w
    def combo(self,items):
        w=_M5AR2PeriodCombo(self,self.c); w.setObjectName('m6bCombo'); w.setFixedHeight(29)
        for text,data in items:w.addItem(text,data)
        return w
    def toggle_chart(self,checked):
        self.chart.setVisible(checked); self.scale.setVisible(checked); self.reference_label.setVisible(checked); self.toggle.setText('Recolher gráfico' if checked else 'Expandir gráfico')
    def reset(self,*_):
        for w in (self.query,self.discipline,self.period,self.order):w.blockSignals(True)
        try:self.query.clear(); self.discipline.setCurrentIndex(0); self.period.setCurrentIndex(0); self.order.setCurrentIndex(0)
        finally:
            for w in (self.query,self.discipline,self.period,self.order):w.blockSignals(False)
        self._m9_origin.setCurrentIndex(0); self._m8_page=0; self._m8_key=None; self.sync()
    def _m8_filter_changed(self,*_):
        self._m8_page=0; self.render()
    def _m8_period_changed(self,*_):
        self._m8_page=0; self._m8_key=None; self.sync()
    def _m8_move(self,direction):
        self._m8_page=max(0,self._m8_page+int(direction)); self.render()
    def sync(self):
        if self.failed or self._rendering:return
        today=_M5BDate.today()
        days=int(self.period.currentData() or 0)
        state=getattr(self.owner,'_estado_estatisticas',None)
        profile=getattr(state,'concurso_id',None)
        epoch=getattr(self.owner,'_m8_revisoes_epoch',0)
        if profile is None or (not days and getattr(self.owner,'_m8_revisoes_profile',None)!=profile):
            key=('pending',profile,today,days)
            if key!=self._m8_key:
                self._m8_key=key; self._m8_scope=None; self.rows=(); self.day=today; self._m8_page=0
                self._m8_scope_label.setText('Aguardando dados do perfil ativo.'); self._m8_punctual.setText('Pontualidade · —'); self._m8_capitulos.setText('Capítulos independentes · —'); self.render()
            return
        if self.isVisible() and self._m8_punctual_key!=(profile,epoch,today,days or 30):
            self._m8_punctual_key=(profile,epoch,today,days or 30)
            try:
                prazo=self.owner.consultar_pontualidade_estatisticas(profile,days or 30)
                total=int(prazo.get('total_com_prazo') or 0); pct=prazo.get('percentual_no_prazo'); atraso=prazo.get('atraso_medio_dias')
                pct_text='—' if pct is None else f'{float(pct):.1f}%'.replace('.',',')
                atraso_text='—' if atraso is None else f'{float(atraso):.1f} d'.replace('.',',')
                self._m8_punctual.setText(f'Pontualidade · {days or 30} dias · {pct_text} no prazo · {total} com prazo conhecido · atraso médio entre atrasadas {atraso_text} · perfil inteiro, independente dos filtros da tabela.')
            except Exception:self._m8_punctual.setText('Pontualidade · consulta indisponível')
            try:
                inicio=today-_M6BTimedelta(days=(days or 30)-1); fim=today+_M6BTimedelta(days=1)
                cap=self.owner.consultar_capitulos_estatisticas(profile,inicio.isoformat(),fim.isoformat())
                if cap is None:self._m8_capitulos.setText('Capítulos independentes · base não disponível.')
                else:
                    taxa='—' if cap['percentual'] is None else f"{cap['percentual']:.1f}%".replace('.',',')
                    self._m8_capitulos.setText(f"Capítulos independentes ativos · {days or 30} dias · {cap['revisoes']} revisões · {cap['questoes']} questões declaradas · {taxa} de acerto. Separados dos totais de tópicos; sem prazo histórico comparável.")
            except Exception:self._m8_capitulos.setText('Capítulos independentes · consulta indisponível')
        if days:
            key=(profile,epoch,today,days)
            if key==self._m8_key:return
            start=today-_M6BTimedelta(days=days-1); end=today+_M6BTimedelta(days=1)
            try: rows=self.owner.consultar_revisoes_estatisticas_periodo(profile,start.isoformat(),end.isoformat())
            except Exception:
                self.fail();return
        else:
            rows=_m6b_snapshot(self.source)
            if rows is None:return
            key=(profile,epoch,today,days,rows)
            if key==self._m8_key:return
        self._m8_key=key; self._m8_scope=profile; self.rows=rows; self.day=today; self._m8_page=0
        old=self.discipline.currentData(); self.discipline.blockSignals(True)
        try:
            self.discipline.clear(); self.discipline.addItem('Todas as disciplinas','')
            for name in sorted({r[1] for r in rows if r[1]},key=_m5b_norm):self.discipline.addItem(_m6ar3_single_line(name),name)
            self.discipline.setCurrentIndex(max(0,self.discipline.findData(old)))
        finally:self.discipline.blockSignals(False)
        self._m8_scope_label.setText((f'Intervalo completo: {days} dias · totais de todos os registros filtrados · gráfico e tabela da página.' if days else 'Últimas 40 revisões · filtros na amostra · gráfico e tabela da página.')+' Tópicos ativos do perfil; legados sem perfil excluídos. Capítulos em resumo separado.')
        self.render()
    def render(self,*_):
        if self.failed or self._rendering or self.rows is None:return
        state=getattr(self.owner,'_estado_estatisticas',None)
        if self._m8_scope is not None and self._m8_scope!=getattr(state,'concurso_id',None):
            self.sync();return
        self._rendering=True
        try:
            self.filtered=_m6b_filter(self.rows,self.query.text(),self.discipline.currentData() or '',int(self.period.currentData() or 0),self.order.currentData() or 'recent',self.day)
            self.filtered=_m9_filter_origin(self.filtered,self._m9_origin.currentData())
            n,q,a,pct,invalid=_m6b_summary(self.filtered); self.count.setText(f'{n} de {len(self.rows)} registros disponíveis')
            vals=(_m6b_fmt(n),_m6b_fmt(q) if n>invalid else '—',_m6b_fmt(a) if n>invalid else '—',f'{pct:.1f}%'.replace('.',',') if pct is not None else '—')
            for w,v in zip(self.metrics,vals):w.setText(v)
            self.error_count.setText(_m6b_fmt(q-a) if n>invalid else '—'); self.distribution.assign(q,a); self.ring.assign(pct)
            self._m8_page,self._m8_page_rows,pages=_m8_paginacao(self.filtered,self._m8_page)
            self._m8_page_label.setText(f'{self._m8_page+1}/{pages} · {n} registros' if n else '0 registros')
            self._m8_prev.setEnabled(self._m8_page>0); self._m8_next.setEnabled(self._m8_page+1<pages)
            self.chart.assign(_m6br1_chart_records(self._m8_page_rows),pct); self.reference_label.setText('– – Ponderado dos filtros: '+(f'{pct:.1f}%'.replace('.',',') if pct is not None else '—'))
            self.table.setUpdatesEnabled(False); self.table.blockSignals(True)
            try:
                self.table.clearContents(); self.table.setRowCount(len(self._m8_page_rows)); previous=None; chronological=self.order.currentData() in ('recent','old')
                for i,(idx,r) in enumerate(self._m8_page_rows):
                    counts=_m6b_counts(r); r_pct=_m6b_pct(r); err=_m6b_fmt(counts[0]-counts[1]) if counts else '—'; values=(*r[:5],err,f'{r_pct:.1f}%'.replace('.',',') if r_pct is not None else '—',*(r[7:9] if len(r)>=9 else ('Não informada','—'))); boundary=chronological and previous is not None and r[0]!=previous; previous=r[0]
                    for j,v in enumerate(values):
                        item=QTableWidgetItem(_m6ar3_single_line(v)); item.setData(Qt.UserRole,idx); item.setData(Qt.UserRole+2,boundary)
                        if j==6:item.setData(Qt.UserRole+1,r_pct)
                        self.table.setItem(i,j,item)
                self.table.scrollToTop()
            finally:self.table.blockSignals(False);self.table.setUpdatesEnabled(True)
            self.status.setText('Nenhum registro correspondente aos filtros.' if not n else f'{n} sessões · {invalid} contagens inválidas excluídas dos totais.' if invalid else f'{n} sessões · acertos ÷ questões; totais antes da paginação.')
        except Exception:self.fail()
        finally:self._rendering=False
    def open_topic(self,row,col):
        if self.failed or not 0<=row<len(self._m8_page_rows):return
        state=getattr(self.owner,'_estado_estatisticas',None)
        if self._m8_scope is None or self._m8_scope!=getattr(state,'concurso_id',None):self.sync();return
        idx,record=self._m8_page_rows[row]
        if record[6] is None:return
        if int(self.period.currentData() or 0):
            if self._m8_key!=(self._m8_scope,getattr(self.owner,'_m8_revisoes_epoch',0),_M5BDate.today(),int(self.period.currentData())):self.sync();return
            self.owner.abrir_topico_estatistica_recente_id(self._m8_scope,record[6],record[2])
        else:
            current=_m6b_snapshot(self.source)
            if current!=self.rows or current is None or not 0<=idx<len(current) or current[idx]!=record:self.sync();return
            self.owner.abrir_topico_estatistica_recente_id(self._m8_scope,record[6],record[2])
    def fail(self):
        import logging
        logging.getLogger(__name__).exception('M6 B: retorno à apresentação original'); self.failed=True
        if hasattr(self,'timer'):self.timer.stop()
        self.hide()
        for w in getattr(self,'original_widgets',()):w.show()
        if hasattr(self,'original_margins'):self.parentWidget().layout().setContentsMargins(*self.original_margins)


def _m6b_layout_widgets(layout):
    result=[]
    for i in range(layout.count()):
        item=layout.itemAt(i)
        if item.widget() is not None:result.append(item.widget())
        elif item.layout() is not None:result.extend(_m6b_layout_widgets(item.layout()))
    return result


def _m6b_install(page,tema):
    import logging
    view=None; original=[]; margins=None; aba=None
    try:
        tabs=page.findChild(QTabWidget,'statisticsTabs')
        if tabs is None:return
        aba=next((tabs.widget(i) for i in range(tabs.count()) if tabs.tabText(i)=='Revisões recentes'),None)
        if aba is None or aba.layout() is None:return
        o=page
        while o is not None and not hasattr(o,'tabela_recentes'):o=o.parentWidget()
        if o is None or not callable(getattr(o,'abrir_topico_estatistica_recente',None)):return
        source=o.tabela_recentes; expected=('Data','Disciplina','Tópico','Questões','Acertos','Resultado')
        if not isinstance(source,QTableWidget) or not aba.isAncestorOf(source) or source.columnCount()!=6 or any(source.horizontalHeaderItem(i) is None or source.horizontalHeaderItem(i).text()!=v for i,v in enumerate(expected)):return
        light=normalizar_tema(tema)=='claro'; old=getattr(aba,'_m6b_view',None)
        if old is not None:
            if old.failed or old.light==light:return
            old.timer.stop()
            try:tabs.currentChanged.disconnect(old.active)
            except (RuntimeError,TypeError):pass
            for w in old.original_widgets:w.show()
            aba.layout().setContentsMargins(*old.original_margins); aba.layout().removeWidget(old); old.hide(); old.deleteLater(); aba._m6b_view=None
        original=[w for w in _m6b_layout_widgets(aba.layout()) if not w.isHidden()]; m=aba.layout().contentsMargins(); margins=(m.left(),m.top(),m.right(),m.bottom())
        view=_M6BView(aba,o,source,light); view.hide(); view.original_widgets=original; view.original_margins=margins; view.timer=QTimer(view); view.timer.setInterval(400); aba.layout().addWidget(view,1); view.sync()
        if view.failed:raise RuntimeError('falha na sincronização inicial')
        def tick():
            if tabs.currentWidget() is aba and aba.isVisible() and not view.failed:
                try:view.sync()
                except Exception:view.fail()
        gate=_m7e2_attach(view,tabs,aba,view.timer,tick,lambda:view.failed)
        view.active=gate.active; gate.watch_table(source); aba._m6b_view=view
        for w in original:w.hide()
        aba.layout().setContentsMargins(0,0,0,0); view.show(); gate.active()
    except Exception:
        logging.getLogger(__name__).exception('M6 B: falha de integração visual')
        if view is not None:
            if hasattr(view,'timer'):view.timer.stop()
            if hasattr(view,'active'):
                try:tabs.currentChanged.disconnect(view.active)
                except (RuntimeError,TypeError):pass
            if getattr(aba,'_m6b_view',None) is view:aba._m6b_view=None
            aba.layout().removeWidget(view); view.hide(); view.deleteLater()
        for w in original:w.show()
        if margins is not None:aba.layout().setContentsMargins(*margins)


_m6b_style_original=aplicar_estilo_estatisticas_premium

def aplicar_estilo_estatisticas_premium(pagina: QWidget, tema='futurista'):
    _m6b_style_original(pagina,tema)
    QTimer.singleShot(0,lambda:_m6b_install(pagina,tema))

# M6 C — Inteligência Temporal. Snapshot from the original TEMPO M2 query.
from ui.tempo_baterias_v1 import formatar_duracao as _m6c_duration


def _m6c_totals(serie):
    if not serie or not serie.get('primeiro_registro'):return None
    rows=serie['linhas']; b=sum(r['liquido_baterias'] for r in rows); m=sum(r['liquido_manual'] for r in rows); p=sum(r['pausa'] for r in rows); g=sum(r['bruto'] for r in rows); n=serie['baterias_unicas_periodo']
    if min(b,m,p,g,n)<0 or b+m!=serie['total_segundos'] or b!=serie['total_baterias'] or m!=serie['total_manual'] or p!=serie['total_pausas']:raise ValueError('Totais de tempo incompatíveis')
    valid=all(r['bruto']==r['liquido_baterias']+r['pausa'] and min(r['bruto'],r['liquido_baterias'],r['pausa'])>=0 for r in rows)
    return b,m,p,g,n,(100*b/g if valid and g>0 else None)


def _m6c_ticks(maximum):
    # Select readable whole-second steps, 3–5 intervals, minimizing headroom.
    maximum=max(60,maximum)
    steps=(15,30,60,120,180,300,600,900,1200,1800,2700,3600,5400,7200,10800,14400,18000,21600,28800,43200,86400,172800,345600,604800,1209600,2592000,5184000,10368000)
    candidates=[(step*n,step,n) for step in steps for n in (3,4,5) if step*n>=maximum]
    if not candidates:
        step=math.ceil(maximum/(4*10368000))*10368000; return tuple(i*step for i in range(5))
    _,step,n=min(candidates,key=lambda v:(v[0],abs(v[2]-4),v[1])); return tuple(i*step for i in range(n+1))


def _m6c_axis(maximum):return _m6c_ticks(maximum)[-1]


def _m6c_percent(b,p):
    return (100*b/(b+p),100*p/(b+p)) if b>=0 and p>=0 and b+p>0 else None


def _m6c_page(rows,index,size=30):
    pages=max(1,(len(rows)+size-1)//size); index=max(0,min(index,pages-1)); start=index*size
    return rows[start:start+size],index,pages,start


def _m6c_filter(rows,hide,query,order):
    q=_m5b_norm(query); result=[r for r in rows if (not hide or r['tem_registro']) and q in _m5b_norm(r['rotulo'])]
    if order=='recent':result.reverse()
    elif order in ('liquido','pausa'):result.sort(key=lambda r:(not r['tem_registro'],-r[order]))
    return result


def _m6c_clock(sec):
    h,m=divmod(sec//60,60); s=sec%60
    return (f'{h}h {m:02d}min' if m else f'{h}h') if h else (f'{m}min' if not s else f'{m}min {s}s')


def _m6cr2_axis_margin(labels,metrics):
    # The largest label need not be the top tick (e.g. 4h 30min versus 6h).
    return max(48, max((max(metrics.horizontalAdvance(t), metrics.boundingRect(t).width()) for t in labels),default=0)+18)


class _M6CChart(QWidget):
    def __init__(self,c,efficiency=False):
        super().__init__(); self.c=c; self.efficiency=efficiency; self.percent=False; self.rows=[]; self.hit=[]; self.setMinimumHeight(105); self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding); self.setMouseTracking(True); self.tip=_M6BR1Tip(self,c)
    def assign(self,rows):
        self.rows=list(rows); self.hit=[]; self.tip.hide(); self.update()
    def mode(self,percent):
        self.percent=bool(percent); self.hit=[]; self.tip.hide(); self.update()
    def leaveEvent(self,event):self.tip.hide(); super().leaveEvent(event)
    def mouseMoveEvent(self,event):
        pos=event.position()
        for rect,r in self.hit:
            if rect.contains(pos):
                text=r['rotulo']+' · '+('Sem registro' if not r['tem_registro'] else f"Efetivo: {_m6c_duration(r['liquido'])} | Baterias: {_m6c_duration(r['liquido_baterias'])} | Manual: {_m6c_duration(r['liquido_manual'])} | Pausas: {_m6c_duration(r['pausa'])}")
                if self.efficiency and r['tem_registro']:
                    bp=_m6c_percent(r['liquido_baterias'],r['pausa']) if r['bruto']==r['liquido_baterias']+r['pausa'] else None; text=r['rotulo']+f"\nLíquido: {_m6c_duration(r['liquido_baterias'])} · Pausas: {_m6c_duration(r['pausa'])}"
                    if bp is not None:text+=f"\nProporção líquida: {bp[0]:.1f}%".replace('.',',')
                self.tip.present(text,event.globalPosition().toPoint()); return
        self.tip.hide()
    def paintEvent(self,event):
        p=QPainter(self); c=self.c; self.hit=[]
        try:
            p.setRenderHint(QPainter.Antialiasing); p.fillRect(self.rect(),QColor(c['panel'])); f=QFont(self.font()); f.setPixelSize(12); p.setFont(f); p.setPen(QColor(c['muted']))
            rows=self.rows; w=self.width(); h=self.height()
            if not rows or not any(r['tem_registro'] for r in rows):p.drawText(self.rect(),Qt.AlignCenter,'Nenhum período com registro nesta página.'); return
            percent=self.efficiency and self.percent; ticks=(0,25,50,75,100) if percent else _m6c_ticks(max((r['liquido_baterias']+r['pausa'] if self.efficiency else r['liquido'] for r in rows),default=0)); axis=ticks[-1]; fmt=lambda v:f'{v}%' if percent else _m6c_clock(v); fm=p.fontMetrics(); left=_m6cr2_axis_margin([fmt(v) for v in ticks],fm); right=w-13; top=max(13,fm.height()//2+4); bottom=h-fm.height()-12
            if right-left<50 or bottom-top<40:return
            def yy(v):return bottom-(bottom-top)*v/axis
            for val in ticks:
                y=yy(val); p.setPen(QPen(QColor(c['line']),1,Qt.DotLine)); p.drawLine(QPointF(left,y),QPointF(right,y)); p.setPen(QColor(c['muted'])); p.drawText(QRectF(4,y-fm.height()/2-1,left-12,fm.height()+2),Qt.AlignRight|Qt.AlignVCenter|Qt.TextSingleLine,fmt(val))
            slot=(right-left)/len(rows); bw=min(38,slot*.67); last_right=-1; labels=[]
            for i,r in enumerate(rows):
                cx=left+(i+.5)*slot; x=cx-bw/2; self.hit.append((QRectF(left+i*slot,top,slot,bottom-top),r)); acc=0
                values=((r['liquido_baterias'],'jade'),(r['pausa'],'purple')) if self.efficiency else ((r['liquido_baterias'],'cyan'),(r['liquido_manual'],'gold'))
                if percent:
                    bp=_m6c_percent(r['liquido_baterias'],r['pausa']) if r['tem_registro'] and r['bruto']==r['liquido_baterias']+r['pausa'] else None
                    values=tuple(zip(bp,('jade','purple'))) if bp is not None else ()
                total=sum(v for v,_ in values if v>0)
                if total>0:
                    p.save(); clip=QPainterPath(); rect=QRectF(x,yy(total),bw,bottom-yy(total)); rad=min(3,bw/2,rect.height()/2); clip.addRoundedRect(rect,rad,rad); p.setClipPath(clip,Qt.IntersectClip)
                    for value,tone in values:
                        if value>0:
                            rect=QRectF(x,yy(acc+value),bw,yy(acc)-yy(acc+value)); col=QColor(c[tone]); grad=QLinearGradient(rect.topLeft(),rect.bottomLeft()); grad.setColorAt(0,col); grad.setColorAt(1,col.darker(109) if not self.c.get('light',False) else col); p.fillRect(rect,QBrush(grad)); acc+=value
                    p.restore()
                if acc==0 and r['tem_registro'] and not percent:
                    p.setPen(QPen(QColor(c['muted']),1)); p.drawLine(QPointF(x,bottom-1),QPointF(x+bw,bottom-1))
                label=fm.elidedText(r['rotulo'],Qt.ElideRight,max(1,w-12)); lw=min(w-4,fm.horizontalAdvance(label)+8); lx=max(2,min(w-lw-2,cx-lw/2)); labels.append((lx,lw,label))
            # Reserve last label before placing interior labels. Exact group labels.
            last=labels[-1]; candidates=[0] if len(labels)==1 else list(range(len(labels)-1))+[len(labels)-1]
            for i in candidates:
                x,lw,label=labels[i]
                if i!=len(labels)-1 and (x<last_right+5 or x+lw+8>last[0]):continue
                p.setPen(QColor(c['muted'])); p.drawText(QRectF(x,bottom+4,lw,fm.height()+2),Qt.AlignCenter|Qt.TextSingleLine,label); last_right=x+lw
        finally:p.end()


class _M6CShare(QWidget):
    def __init__(self,c,origin=False):super().__init__(); self.c=c; self.value=None; self.origin=origin; self.center_text=None; size=150 if origin else 126; self.setFixedSize(size,size); self.setAccessibleName('Participação das baterias no tempo efetivo' if origin else 'Proporção líquida das baterias')
    def assign(self,value,center_text=None):self.value=value; self.center_text=center_text; self.update()
    def paintEvent(self,event):
        p=QPainter(self); c=self.c
        try:
            p.setRenderHint(QPainter.Antialiasing); p.scale(self.width()/144,self.height()/144); rect=QRectF(18,18,108,108); p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(c['track']),9)); p.drawEllipse(rect)
            for i in range(48):
                a=i*math.tau/48; cs=math.cos(a); sn=math.sin(a); p.setPen(QPen(QColor(c['line']),.8)); outer=70 if i%4==0 else 67; p.drawLine(QPointF(72+62*cs,72+62*sn),QPointF(72+outer*cs,72+outer*sn))
            p.setPen(QPen(QColor(c['line']),1)); p.drawEllipse(QRectF(29,29,86,86))
            if self.value is not None:
                p.setPen(QPen(QColor(c['gold' if self.origin else 'purple']),9)); p.drawEllipse(rect); p.setPen(QPen(QColor(c['cyan' if self.origin else 'jade']),9)); p.drawArc(rect,90*16,-round(360*16*self.value/100))
            f=QFont(self.font()); f.setPixelSize(23); f.setBold(True); p.setFont(f); p.setPen(QColor(c['jade']))
            text=(self.center_text or '—') if self.origin else ('—' if self.value is None else f'{self.value:.1f}%'.replace('.',','))
            while p.fontMetrics().horizontalAdvance(text)>84 and f.pixelSize()>12:
                f.setPixelSize(f.pixelSize()-1); p.setFont(f)
            p.drawText(QRectF(28,49,88,31),Qt.AlignCenter,p.fontMetrics().elidedText(text,Qt.ElideRight,86)); f.setBold(False); f.setPixelSize(9 if self.origin else 10); p.setFont(f); p.setPen(QColor(c['muted'])); p.drawText(QRectF(24,80,96,17),Qt.AlignCenter,'TEMPO EFETIVO' if self.origin else 'TEMPO LÍQUIDO')
        finally:p.end()


class _M6CR1Delegate(QStyledItemDelegate):
    def __init__(self,table,c):super().__init__(table); self.c=c
    def paint(self,p,opt,index):
        p.save(); r=QRectF(opt.rect); p.setClipRect(r,Qt.IntersectClip); c=self.c; col=index.column(); selected=bool(opt.state & QStyle.State_Selected); p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(r,QColor(c['selected'] if selected else c['panel'])); p.setPen(QPen(QColor(c['line']),.6)); p.drawLine(r.bottomLeft(),r.bottomRight())
        if selected and col==0:p.fillRect(QRectF(r.left(),r.top()+2,2,max(0,r.height()-4)),QColor(c['jade']))
        f=QFont(opt.font); f.setPixelSize(12); f.setBold(col==1); p.setFont(f); text=_m6ar3_single_line(index.data(Qt.DisplayRole) or ''); tone=index.data(Qt.UserRole+3) or 'muted'; p.setPen(QColor(c[tone])); inner=r.adjusted(8,0,-8,0)
        values=index.data(Qt.UserRole+4)
        if col==1 and values and inner.width()>160:
            b,m,maximum=values; tw=max(78,p.fontMetrics().horizontalAdvance(text)+5); bw=max(0,inner.width()-tw-9); y=r.center().y()-2; track=QRectF(inner.left(),y,bw,4); p.setPen(Qt.NoPen); p.setBrush(QColor(c['track'])); p.drawRoundedRect(track,2,2)
            if maximum>0:
                clip=QPainterPath(); clip.addRoundedRect(track,2,2); p.save(); p.setClipPath(clip,Qt.IntersectClip); p.fillRect(QRectF(track.left(),y,bw*b/maximum,4),QColor(c['cyan'])); p.fillRect(QRectF(track.left()+bw*b/maximum,y,bw*m/maximum,4),QColor(c['gold'])); p.restore()
            p.setPen(QColor(c[tone])); p.drawText(QRectF(inner.right()-tw,r.top(),tw,r.height()),Qt.AlignRight|Qt.AlignVCenter|Qt.TextSingleLine,text)
        else:p.drawText(inner,(Qt.AlignLeft if col==0 else Qt.AlignHCenter)|Qt.AlignVCenter|Qt.TextSingleLine,p.fontMetrics().elidedText(text,Qt.ElideRight,max(0,int(inner.width()))))
        p.restore()


class _M6CView(QWidget):
    def __init__(self,source,light):
        super().__init__(source); self.source=source; self.light=light; self.c=c=_m5a_palette(light); c['light']=light; c['purple']='#69638d' if light else '#a5a3d3'; self.failed=False; self.snapshot=object(); self.rows=[]; self.totals=None; self.page=0; self.syncing=False; self.setObjectName('m6cRoot')
        self.setStyleSheet(f'''QWidget#m6cRoot{{background:{c['bg']};}} QFrame#m6cPanel{{background:{c['panel']};border:1px solid {c['line']};border-radius:7px;}} QLabel#m6cLabel{{background:transparent;border:0;padding:0;margin:0;}} QPushButton#m6cButton,QComboBox#m6cCombo,QLineEdit#m6cSearch,QDateEdit#m6cDate{{background:{c['panel']};color:{c['text']};border:1px solid {c['line']};border-radius:5px;padding:3px 8px;font-size:12px;}} QPushButton#m6cButton:hover,QPushButton#m6cButton:checked,QComboBox#m6cCombo:focus,QLineEdit#m6cSearch:focus{{background:{c['hover']};border-color:{c['cyan']};}} QPushButton#m6cButton:disabled,QComboBox#m6cCombo:disabled{{color:{c['muted']};border-color:{c['track']};}} QComboBox#m6cCombo{{padding-right:23px;}} QComboBox#m6cCombo::drop-down{{border:0;width:20px;background:transparent;}} QComboBox#m6cCombo::down-arrow{{image:none;width:0px;height:0px;}} QTableWidget#m6cTable{{background:{c['panel']};color:{c['text']};border:0;outline:0;selection-background-color:{c['selected']};selection-color:{c['text']};}} QTableWidget#m6cTable QHeaderView::section{{background:{c['panel']};color:{c['muted']};border:0;border-bottom:1px solid {c['line']};padding:4px 8px;font-size:12px;}}''')
        self.setStyleSheet(self.styleSheet()+f''' QFrame#m6cNav{{background:{c['panel']};border:1px solid {c['line']};border-radius:7px;}} QPushButton#m6cTab{{background:transparent;border:0;border-bottom:2px solid transparent;color:{c['muted']};padding:4px 12px;font-size:12px;}} QPushButton#m6cTab:checked{{background:{c['hover']};border-bottom:2px solid {c['cyan']};color:{c['text']};}} QPushButton#m6cTab:hover{{background:{c['hover']};}} QCheckBox#m6cCheck{{color:{c['text']};background:transparent;spacing:6px;font-size:12px;}} QCheckBox#m6cCheck::indicator{{width:16px;height:16px;border:1px solid {c['muted']};border-radius:4px;background:{c['panel']};image:none;}} QCheckBox#m6cCheck::indicator:checked{{background:{c['jade']};border-color:{c['jade']};image:none;}}''')
        root=QVBoxLayout(self); root.setContentsMargins(3,2,3,2); root.setSpacing(4)
        head=QHBoxLayout(); head.addWidget(self.label('Tempo de estudo','text',20,True)); head.setSpacing(10); head.addWidget(self.label('Inteligência temporal'),1); self.scope=self.label('—'); head.addWidget(self.scope); root.addLayout(head)
        frame=QFrame(); frame.setObjectName("m6cNav"); nav=QHBoxLayout(frame); nav.setContentsMargins(2,2,2,2); nav.setSpacing(0); self.nav=[]
        for i,t in enumerate(('Panorama','Eficiência temporal','Registros')):
            b=self.button(t); b.setObjectName("m6cTab"); b.setFixedHeight(27); b.setCheckable(True); b.clicked.connect(lambda checked=False,i=i:self.select(i)); nav.addWidget(b); self.nav.append(b)
        navrow=QHBoxLayout(); navrow.addWidget(frame); navrow.addStretch(1); root.addLayout(navrow)
        panel,l=self.panel(); filters=QHBoxLayout(); filters.setSpacing(6); self.mirrors=[]
        for attr,label in (('combo_periodo','Período'),('combo_grupo','Agrupar'),('combo_escopo','Perfil'),('combo_origem','Origem')):
            src=getattr(source,attr); dst=self.combo([(src.itemText(i),i) for i in range(src.count())]); dst.setCurrentIndex(src.currentIndex()); dst.setEnabled(src.isEnabled()); dst.currentIndexChanged.connect(lambda i,s=src:self.change(s,i)); self.mirrors.append((src,dst)); filters.addWidget(self.label(label)); filters.addWidget(dst,1)
        self.consult=self.button('Consultar'); self.consult.clicked.connect(self.query_source); filters.addWidget(self.consult); l.addLayout(filters)
        self.dates=QWidget(); dl=QHBoxLayout(self.dates); dl.setContentsMargins(0,0,0,0); dl.addWidget(self.label('De / até')); self.date_mirrors=[]
        for src in (source.data_inicio,source.data_fim):
            dst=QDateEdit(src.date()); dst.setObjectName('m6cDate'); dst.setFixedHeight(29); dst.setDisplayFormat(src.displayFormat()); dst.setMinimumDate(src.minimumDate()); dst.setMaximumDate(src.maximumDate()); dst.setCalendarPopup(True); dst.dateChanged.connect(src.setDate); dl.addWidget(dst); self.date_mirrors.append((src,dst))
        dl.addStretch(); dl.addWidget(self.label('Use Consultar para aplicar as datas.')); l.addWidget(self.dates); self.dates.setVisible(source.combo_periodo.currentText()=='Personalizado'); root.addWidget(panel)
        self.stack=QStackedWidget(); root.addWidget(self.stack,1)
        pan,pl=self.page_widget(); self.metrics={}; line=QHBoxLayout(); line.setSpacing(5)
        for k,t,tone in (('mes','Este mês','jade'),('semana','Esta semana','cyan'),('media_dia_ativo','Média por dia ativo','gold'),('ano','Neste ano','muted'),('total','Total acumulado','muted'),('comparacao','Comparação mensal','muted')):
            p,l=self.panel(); r=QHBoxLayout(); col=QVBoxLayout(); col.setSpacing(1); col.addWidget(self.label(t)); v=self.label('—',tone,19,True); v.setWordWrap(True); col.addWidget(v); r.addLayout(col,1)
            if k in ('mes','semana','ano','total'):r.addWidget(_M6BR2Glyph(dict(c,muted=c[tone],cyan=c[tone]),'calendar' if k!='total' else 'volume'))
            l.addLayout(r); self.metrics[k]=v; line.addWidget(p,3 if k=='comparacao' else 2)
        pl.addLayout(line); pl.addWidget(self.label('Resumos de calendário e acumulado · independentes do intervalo consultado.'))
        p,l=self.panel(); h=QHBoxLayout(); h.addWidget(self.label('Evolução do tempo efetivo','text',14,True),1); self.page_label=self.label('—'); h.addWidget(self.page_label); self.prev=self.button('‹'); self.next=self.button('›'); h.addWidget(self.prev); h.addWidget(self.next); self.prev.clicked.connect(lambda:self.move(-1)); self.next.clicked.connect(lambda:self.move(1)); l.addLayout(h); self.chart=_M6CChart(c); l.addWidget(self.chart,1); panrow=QHBoxLayout(); panrow.setSpacing(5); panrow.addWidget(p,5); l.addWidget(self.legend((('cyan','Baterias'),('gold','Revisões manuais'))));
        p,l=self.panel(); l.addWidget(self.label('Composição do tempo efetivo','text',14,True)); self.origin_ring=_M6CShare(c,True); l.addWidget(self.origin_ring,0,Qt.AlignHCenter); h=QVBoxLayout(); h.setSpacing(2); self.interval_values={}; self.origin_labels={}
        for k,t,tone in (('total','Efetivo no intervalo','jade'),('b','Baterias','cyan'),('m','Manual','gold'),('days','Dias com registro','muted')):
            col=QHBoxLayout(); col.setSpacing(3); lab=self.label(t,tone); col.addWidget(lab,1); self.origin_labels[k]=lab; v=self.label('—',tone,16,True); col.addWidget(v); h.addLayout(col); self.interval_values[k]=v
        l.addLayout(h); self.origin_bar=_M6BR1Distribution(dict(c,coral=c['gold'],jade=c['cyan'])); self.origin_bar.setAccessibleName('Distribuição do tempo entre baterias e manual'); l.addWidget(self.origin_bar); panrow.addWidget(p,2); pl.addLayout(panrow,1); self.stack.addWidget(pan)
        eff,el=self.page_widget(); h=QHBoxLayout(); p,l=self.panel(); l.addWidget(self.label('Composição das baterias','text',14,True)); r=QHBoxLayout(); self.share=_M6CShare(c); r.addWidget(self.share); vals=QVBoxLayout(); vals.setSpacing(1); self.eff_values={}
        for k,t,tone in (('b','Tempo líquido','jade'),('p','Pausas registradas','purple'),('g','Tempo bruto','muted')):
            pair=QHBoxLayout(); pair.setSpacing(4); pair.addWidget(self.label(t,tone),1); v=self.label('—',tone,18,True); pair.addWidget(v); vals.addLayout(pair); self.eff_values[k]=v
        r.addLayout(vals,1); l.addLayout(r); h.addWidget(p,2); p,l=self.panel(); head=QHBoxLayout(); head.addWidget(self.label('Indicadores das baterias','text',14,True),1); criteria=self.button('Critérios'); criteria.clicked.connect(self.criteria); head.addWidget(criteria); l.addLayout(head); metrics=QHBoxLayout(); self.eff_count=self.label('—','cyan',23,True); self.eff_avg=self.label('—','jade',23,True)
        for title,value in (('Baterias únicas',self.eff_count),('Média líquida por bateria',self.eff_avg)):
            col=QVBoxLayout(); col.addWidget(self.label(title)); col.addWidget(value); metrics.addLayout(col,1)
        l.addLayout(metrics); ratios=QHBoxLayout(); self.eff_ratio=self.label('—','jade',13,True); self.eff_pause_ratio=self.label('—','purple',13,True); ratios.addWidget(self.eff_ratio); ratios.addStretch(); ratios.addWidget(self.eff_pause_ratio); l.addLayout(ratios); self.eff_bar=_M6BR1Distribution(dict(c,coral=c['purple'])); l.addWidget(self.eff_bar); self.eff_note=self.label('—',wrap=True); l.addWidget(self.eff_note); h.addWidget(p,2); el.addLayout(h)
        p,l=self.panel(); h=QHBoxLayout(); h.addWidget(self.label('Líquido e pausas por período','text',14,True),1); self.eff_mode=self.combo([('Duração absoluta',False),('Composição percentual',True)]); h.addWidget(self.eff_mode); self.eff_page=self.label('—'); h.addWidget(self.eff_page); self.eff_prev=self.button('‹'); self.eff_next=self.button('›'); h.addWidget(self.eff_prev); h.addWidget(self.eff_next); self.eff_prev.clicked.connect(lambda:self.move(-1)); self.eff_next.clicked.connect(lambda:self.move(1)); l.addLayout(h); self.effchart=_M6CChart(c,True); self.eff_mode.currentIndexChanged.connect(lambda *_:self.effchart.mode(self.eff_mode.currentData())); l.addWidget(self.effchart,1); l.addWidget(self.legend((('jade','Tempo líquido'),('purple','Pausas registradas')))); el.addWidget(p,1); self.stack.addWidget(eff)
        reg,rl=self.page_widget(); p,l=self.panel(); h=QHBoxLayout(); h.addWidget(self.label('Registro temporal','text',14,True)); self.search=QLineEdit(); self.search.setObjectName('m6cSearch'); self.search.setFixedHeight(29); self.search.setPlaceholderText('Buscar período…'); h.addWidget(self.search,1); self.hide_empty=_M6AR5Check('Ocultar sem registro',c); self.hide_empty.setObjectName('m6cCheck'); h.addWidget(self.hide_empty); self.order=self.combo([('Mais recentes','recent'),('Mais antigos','old'),('Maior tempo efetivo','liquido'),('Mais pausas','pausa')]); h.addWidget(self.order); l.addLayout(h); self.table=QTableWidget(0,7); self.table.setObjectName('m6cTable'); self.table.setHorizontalHeaderLabels(['Período','Tempo efetivo','Tempo baterias','Tempo manual','Pausas','Baterias','Registro']); self.table.setEditTriggers(QAbstractItemView.NoEditTriggers); self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.setSelectionMode(QAbstractItemView.SingleSelection); self.table.setWordWrap(False); self.table.setTextElideMode(Qt.ElideRight); self.table.setShowGrid(False); self.table.verticalHeader().hide(); self.table.verticalHeader().setDefaultSectionSize(29); hd=self.table.horizontalHeader(); hd.setFixedHeight(27)
        for i,width in enumerate((200,0,154,154,144,100,142)):
            hd.setSectionResizeMode(i,QHeaderView.Interactive if width else QHeaderView.Stretch)
            if width:self.table.setColumnWidth(i,width)
        self.table.setItemDelegate(_M6CR1Delegate(self.table,c)); l.addWidget(self.table,1); self.reg_note=self.label('—'); l.addWidget(self.reg_note); rl.addWidget(p,1); self.stack.addWidget(reg); self.search.textChanged.connect(self.render_table); self.hide_empty.toggled.connect(self.render_table); self.order.currentIndexChanged.connect(self.render_table)
        self.status=self.label('—',wrap=True); root.addWidget(self.status); self.select(0)
    def criteria(self):
        QMessageBox.information(self,'Critérios temporais','Apenas baterias concluídas: líquido ÷ bruto. Pausas não são automaticamente desperdício; revisões manuais não têm medição comparável de pausas. O tempo médio divide os segundos líquidos do intervalo pelas baterias distintas com registro nesse intervalo. Uma bateria que atravessa dias é contada uma vez no total; por período, pode aparecer em mais de uma linha. Sem base válida, não há percentual.')
    def legend(self,entries):
        w=QWidget(); w.setObjectName('m6cr2Legend'); w.setStyleSheet('QWidget#m6cr2Legend{background:transparent;border:0;}'); row=QHBoxLayout(w); row.setContentsMargins(0,0,0,0); row.setSpacing(12)
        for tone,text in entries:
            lab=self.label('●  '+text,tone,11); row.addWidget(lab)
        row.addStretch(); return w
    def label(self,text,tone='muted',size=12,bold=False,wrap=False):
        w=QLabel(str(text)); w.setObjectName('m6cLabel'); w.setTextFormat(Qt.PlainText); w.setWordWrap(wrap); w.setStyleSheet(f'color:{self.c[tone]};font-size:{size}px;font-weight:{700 if bold else 400};'); return w
    def panel(self):
        p=QFrame(); p.setObjectName('m6cPanel'); l=QVBoxLayout(p); l.setContentsMargins(9,5,9,5); l.setSpacing(3); return p,l
    def page_widget(self):
        w=QWidget(); l=QVBoxLayout(w); l.setContentsMargins(0,0,0,0); l.setSpacing(5); return w,l
    def button(self,t):
        w=QPushButton(t); w.setObjectName('m6cButton'); w.setFixedHeight(29); return w
    def combo(self,items):
        w=_M5AR2PeriodCombo(self,self.c); w.setObjectName('m6cCombo'); w.setFixedHeight(29)
        for t,v in items:w.addItem(t,v)
        return w
    def select(self,i):
        self.stack.setCurrentIndex(i)
        for j,b in enumerate(self.nav):b.setChecked(i==j)
    def change(self,src,i):
        if self.syncing or i<0:return
        try:src.setCurrentIndex(i); self.sync()
        except Exception:self.fail()
    def query_source(self,*_):
        try:self.source.atualizar(); self.sync()
        except Exception:self.fail()
    def move(self,delta):self.page+=delta; self.render_charts()
    def render_charts(self):
        rows,self.page,n,start=_m6c_page(self.rows,self.page); self.chart.assign(rows); self.effchart.assign([] if self.snapshot is None or self.snapshot[2]=='manual' else [dict(r,tem_registro=bool(r['baterias'])) for r in rows])
        text=f'{start+1}–{start+len(rows)} de {len(self.rows)} períodos · {self.page+1}/{n}' if rows else 'Sem períodos'; self.page_label.setText(text); self.eff_page.setText(text)
        for w in (self.prev,self.eff_prev):w.setEnabled(self.page>0); w.setVisible(n>1)
        for w in (self.next,self.eff_next):w.setEnabled(self.page+1<n); w.setVisible(n>1)
        self.page_label.setVisible(n>1); self.eff_page.setVisible(n>1)
    def render_table(self,*_):
        rows=_m6c_filter(self.rows,self.hide_empty.isChecked(),self.search.text(),self.order.currentData()); self.table.setUpdatesEnabled(False)
        try:
            maximum=max((r['liquido'] for r in self.rows if r['tem_registro']),default=0); self.table.clearContents(); self.table.setRowCount(len(rows))
            for i,r in enumerate(rows):
                vals=[r['rotulo']]+([_m6c_duration(r[k]) for k in ('liquido','liquido_baterias','liquido_manual','pausa')]+[str(r['baterias_unicas']),'Registrado'] if r['tem_registro'] else ['—']*5+['Sem registro'])
                for j,v in enumerate(vals):
                    item=QTableWidgetItem(_m6ar3_single_line(v)); item.setTextAlignment((Qt.AlignLeft if j==0 else Qt.AlignHCenter)|Qt.AlignVCenter); item.setToolTip(v if j!=5 or not r['tem_registro'] else v+' · Baterias distintas neste período; a mesma bateria pode aparecer em períodos diferentes.'); item.setData(Qt.UserRole+3,('muted','jade','cyan','gold','purple','muted','text')[j] if r['tem_registro'] else 'muted'); item.setData(Qt.UserRole+4,[r['liquido_baterias'],r['liquido_manual'],maximum] if j==1 and r['tem_registro'] else None); self.table.setItem(i,j,item)
        finally:self.table.setUpdatesEnabled(True)
        self.reg_note.setText(f'{len(rows)} de {len(self.rows)} períodos · Ciano: baterias | Dourado: manual · barras relativas ao maior tempo do intervalo; filtros locais não mudam totais.')
    def sync(self):
        if self.failed or self.syncing:return
        self.syncing=True
        try:
            s=self.source
            for src,dst in self.mirrors:
                dst.blockSignals(True); dst.setCurrentIndex(src.currentIndex()); dst.setEnabled(src.isEnabled()); dst.blockSignals(False)
            for src,dst in self.date_mirrors:
                dst.blockSignals(True); dst.setDate(src.date()); dst.blockSignals(False)
            self.dates.setVisible(s.combo_periodo.currentText()=='Personalizado')
            snap=getattr(s,'_m6c_snapshot',None)
            self.status.setText(s.status.text())
            if snap is self.snapshot:
                if snap:
                    pending=s.combo_periodo.currentText()!=snap[6][0] or (s.combo_periodo.currentText()=='Personalizado' and (s.data_inicio.date().toString('yyyy-MM-dd'),s.data_fim.date().toString('yyyy-MM-dd'))!=snap[6][1:])
                    self.scope.setText(snap[4]+' · '+snap[5]+(' · consulta pendente' if pending else ''))
                return
            self.snapshot=snap; self.rows=list(snap[1]['linhas']) if snap else []; self.totals=_m6c_totals(snap[1]) if snap else None; self.page=max(0,(len(self.rows)-1)//30)
            for k,v in self.metrics.items():v.setText(s._resumos[k].text())
            self.scope.setText((snap[4]+' · '+snap[5]) if snap else 'Consulta indisponível'); self.status.setText(s.status.text())
            t=self.totals; b,m,p,g,n,pct=t if t else (0,0,0,0,0,None); serie=snap[1] if snap else {}; ismanual=bool(snap and snap[2]=='manual'); exists=bool(t and serie.get('dias_registrados'))
            for k,v in self.interval_values.items():v.setText(str(serie['dias_registrados']) if k=='days' and t else _m6c_duration({'total':b+m,'b':b,'m':m}.get(k,0)) if exists else '—')
            self.origin_bar.assign(b+m,b); self.origin_ring.assign(100*b/(b+m) if b+m>0 else None,_m6c_duration(b+m) if exists else None); self.origin_ring.setToolTip(_m6c_duration(b+m) if exists else 'Sem registro'); self.origin_labels['b'].setText(('Baterias · '+f'{100*b/(b+m):.1f}%'.replace('.',',')) if b+m>0 else 'Baterias'); self.origin_labels['m'].setText(('Manual · '+f'{100*m/(b+m):.1f}%'.replace('.',',')) if b+m>0 else 'Manual'); self.share.assign(pct if not ismanual else None); self.eff_count.setText(str(n) if exists and not ismanual else '—'); self.eff_avg.setText(_m6c_duration(round(b/n)) if exists and not ismanual and n>0 else '—'); self.eff_bar.assign(g if pct is not None and not ismanual else 0,b); self.eff_ratio.setText(f'Líquido {pct:.1f}%'.replace('.',',') if pct is not None and not ismanual else 'Proporção indisponível'); self.eff_pause_ratio.setText(f'Pausas {100-pct:.1f}%'.replace('.',',') if pct is not None and not ismanual else '—')
            for k,v in self.eff_values.items():v.setText(_m6c_duration({'b':b,'p':p,'g':g}[k]) if exists and not ismanual and n>0 else '—')
            self.eff_note.setText('Origem manual: pausas não mensuradas.' if ismanual else 'Sem base de baterias para calcular a proporção.' if pct is None else 'Apenas baterias concluídas · exclui tempo manual. Pausas não equivalem a desperdício.')
            self.render_charts(); self.render_table()
        finally:self.syncing=False
    def fail(self):
        import logging
        logging.getLogger(__name__).exception('M6 C: retorno à apresentação original'); self.failed=True
        if hasattr(self,'timer'):self.timer.stop()
        self.hide()
        for w in getattr(self,'original',()):w.show()


def _m6c_install(page,tema):
    import logging
    view=None; original=[]; aba=None
    try:
        tabs=page.findChild(QTabWidget,'statisticsTabs')
        if tabs is None:return
        aba=next((tabs.widget(i) for i in range(tabs.count()) if tabs.tabText(i)=='Tempo de estudo'),None)
        if aba is None or aba.objectName()!='tempoEfetivoWidget' or getattr(aba,'modo',None)!='estatisticas':return
        if not all(hasattr(aba,k) for k in ('_resumos','combo_periodo','combo_grupo','combo_escopo','combo_origem','data_inicio','data_fim','status','atualizar')):return
        if tuple(aba.combo_origem.itemText(i) for i in range(aba.combo_origem.count()))!=('Todas as origens','Baterias','Manual'):return
        light=normalizar_tema(tema)=='claro'; old=getattr(aba,'_m6c_view',None)
        if old is not None:
            if old.failed or old.light==light:return
            old.timer.stop()
            try:tabs.currentChanged.disconnect(old.active)
            except (RuntimeError,TypeError):pass
            for w in old.original:w.show()
            aba.layout().removeWidget(old); old.hide(); old.deleteLater(); aba._m6c_view=None
        original=[w for w in _m6b_layout_widgets(aba.layout()) if not w.isHidden()]; view=_M6CView(aba,light); view.hide(); view.original=original; view.timer=QTimer(view); view.timer.setInterval(350); aba.layout().addWidget(view,1); view.sync()
        def tick():
            if tabs.currentWidget() is aba and not view.failed:
                try:view.sync()
                except Exception:view.fail()
        gate=_m7e2_attach(view,tabs,aba,view.timer,tick,lambda:view.failed)
        view.active=gate.active; aba._m6c_view=view
        for w in original:w.hide()
        view.show(); gate.active()
    except Exception:
        logging.getLogger(__name__).exception('M6 C: falha de integração visual')
        if view is not None:
            if hasattr(view,'timer'):view.timer.stop()
            if hasattr(view,'active'):
                try:tabs.currentChanged.disconnect(view.active)
                except (RuntimeError,TypeError):pass
            aba.layout().removeWidget(view); view.hide(); view.deleteLater(); aba._m6c_view=None
        for w in original:w.show()


_m6c_style_original=aplicar_estilo_estatisticas_premium

def aplicar_estilo_estatisticas_premium(pagina: QWidget, tema='futurista'):
    _m6c_style_original(pagina,tema)
    QTimer.singleShot(0,lambda:_m6c_install(pagina,tema))

# M9: consultas somente leitura e agregações de apresentação.
def _m9_agenda_model(rows, today, days):
    from datetime import date, timedelta
    from collections import Counter
    today = date.fromisoformat(str(today))
    end = today + timedelta(days=int(days))
    seen = set(); result = []; counts = Counter(); daily = Counter()
    for row in rows:
        ident = int(row[0])
        if not ident: continue
        day = date.fromisoformat(str(row[4])[:10])
        if day > end: continue
        key = (ident, day)
        if key in seen: continue
        seen.add(key)
        kind = 'Capítulo' if ident < 0 else 'Tópico'
        delta = (day-today).days
        state = 'Atrasada' if delta < 0 else 'Hoje' if delta == 0 else 'Futura'
        counts[(state,kind)] += 1
        if delta >= 0: daily[day.isoformat()] += 1
        result.append((ident,str(row[1]),str(row[2]).removeprefix('↳ '),day.isoformat(),kind,state,max(0,-delta)))
    result.sort(key=lambda r:(r[3],r[1].casefold(),r[2].casefold(),r[0]))
    return result, counts, daily

def _m9_error_model(pending, history):
    from collections import Counter
    queue = {int(r['questao_id']):r for r in pending}
    historical = {int(r['questao_id']):r for r in history}
    statuses = Counter(str(r.get('status','')) for r in historical.values())
    grouped = Counter((str(r.get('disciplina') or '—'),str(r.get('topico') or '—')) for r in queue.values())
    historical_groups = {}
    for status in ('Crítica','Recorrente','Recuperada'):
        counts=Counter((str(r.get('disciplina') or '—'),str(r.get('topico') or '—')) for r in historical.values() if r.get('status')==status)
        historical_groups[status]=sorted(counts.items(),key=lambda p:(-p[1],p[0]))
    return len(queue), statuses, {'Pendentes':sorted(grouped.items(),key=lambda p:(-p[1],p[0])), **historical_groups}

def _m9_pct(value):
    return '—' if value is None else (f'{float(value):.1f}%'.replace('.',','))

class _M9Insights(QWidget):
    def __init__(self,parent,owner,mode,c):
        super().__init__(parent)
        self.owner=owner; self.mode=mode; self.c=c; self._key=None; self._rows=[]; self._profile=None
        self.setObjectName('m9Insights')
        self.setStyleSheet(f'''QWidget#m9Insights{{background:{c['bg']};}} QFrame#m9Card{{background:{c['panel']};border:1px solid {c['line']};border-radius:7px;}} QLabel#m9Title{{font-size:17px;font-weight:700;color:{c['text']};}} QLabel#m9Note{{font-size:11px;color:{c['muted']};}} QLabel#m9Value{{font-size:21px;font-weight:700;color:{c['jade']};}} QTableWidget#m9Table{{background:{c['panel']};color:{c['text']};gridline-color:{c['line']};border:1px solid {c['line']};}} QHeaderView::section{{background:{c['panel']};color:{c['muted']};border:0;padding:5px;}}''')
        if mode=='agenda':
            soft=_m9r2_mix(c['panel'],c['bg'],.28); edge=_m9r2_mix(c['panel'],c['line'],.68)
            hover=_m9r2_mix(c['panel'],c['cyan'],.10)
            hint=_m9r2_mix(c['muted'],c['text'],.45)
            self.setStyleSheet(self.styleSheet()+f'''
                QLabel#m9Title,QLabel#m9Note,QLabel#m9Value,QLabel#m9r1CardTitle,QLabel#m9r1CardDetail,QLabel#m9r2ListTitle {{background:transparent;border:0;margin:0;padding:0;min-height:0px;}}
                QLabel#m9r1CardTitle {{font-size:12px;font-weight:600;color:{c['text']};}}
                QLabel#m9r1CardDetail {{font-size:11px;color:{c['muted']};}}
                QLabel#m9r2ListTitle {{font-size:12px;font-weight:600;color:{c['text']};}}
                QFrame#m9r2Toolbar {{background:{c['panel']};border:1px solid {edge};border-radius:7px;}}
                QLineEdit#m9r1Search,QComboBox#m9r1Filter,QPushButton#m9r1Button {{background:{soft};color:{c['text']};border:1px solid {edge};border-radius:6px;padding:2px 8px;margin:0;min-height:0px;font-size:12px;}}
                QLineEdit#m9r1Search {{placeholder-text-color:{hint};}}
                QLineEdit#m9r1Search:focus,QComboBox#m9r1Filter:focus,QPushButton#m9r1Button:focus {{border-color:{c['cyan']};}}
                QComboBox#m9r1Filter:hover,QPushButton#m9r1Button:hover {{background:{hover};border-color:{c['cyan']};}}
                QTableWidget#m9Table {{background:{c['panel']};alternate-background-color:{soft};border:1px solid {edge};border-radius:7px;selection-background-color:{c['selected']};selection-color:{c['text']};outline:0;font-size:12px;}}
                QTableWidget#m9Table::item {{padding:0px 5px;border:0;}}
                QTableWidget#m9Table::item:hover:!selected {{background:{hover};}}
                QTableWidget#m9Table QHeaderView::section {{background:{soft};color:{hint};border:0;border-bottom:1px solid {edge};padding:2px 6px;font-size:12px;font-weight:700;}}
            ''')
        root=QVBoxLayout(self); root.setContentsMargins(3,2 if mode=='agenda' else 3,3,2 if mode=='agenda' else 3); root.setSpacing(4 if mode=='agenda' else 6)
        header=QHBoxLayout(); header.addWidget(self.label({'agenda':'Agenda de revisões','erros':'Erros e recuperação','simulados':'Simulados · resumo'}[mode],'Title'),1)
        self.days=QComboBox()
        if mode=='agenda':
            for n in (7,30): self.days.addItem(f'Próximos {n} dias',n)
            header.addWidget(self.days); self.days.currentIndexChanged.connect(lambda *_:self.refresh(True))
        else:self.days.hide()
        refresh=QPushButton('Atualizar'); refresh.clicked.connect(lambda *_:self.refresh(True)); header.addWidget(refresh); root.addLayout(header)
        if mode=='agenda':
            self.days.setObjectName('m9r1Filter'); self.days.setFixedHeight(28)
            refresh.setObjectName('m9r1Button'); refresh.setFixedHeight(28)
            header.setSpacing(5)
        self.scope=self.label('Perfil ativo · aguardando consulta'); self.scope.setWordWrap(True); root.addWidget(self.scope)
        cards=QHBoxLayout(); self.values=[]
        titles={'agenda':('Atrasadas','Para hoje','Próximas'),'erros':('Pendentes elegíveis','Críticas','Recorrentes','Recuperadas'),'simulados':('Concluídos com respostas','Último acerto','Melhor acerto')}[mode]
        self._m9r1_breakdown=[]
        for index,title in enumerate(titles):
            f=QFrame(); f.setObjectName('m9Card'); l=QVBoxLayout(f); l.setContentsMargins(10,5,10,5); title_label=self.label(title); l.addWidget(title_label); value=self.label('—','Value'); value.setWordWrap(True); l.addWidget(value); cards.addWidget(f,1); self.values.append(value)
            if mode=='agenda':
                tone=c[('coral','gold','cyan')[index]]
                start_color=_m9r2_mix(c['panel'],tone,.095); end_color=_m9r2_mix(c['panel'],c['bg'],.12)
                edge=_m9r2_mix(c['line'],tone,.30)
                f.setStyleSheet(f"QFrame#m9Card{{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {start_color},stop:1 {end_color});border:1px solid {edge};border-radius:9px;}}")
                f.setFixedHeight(76)
                title_label.setObjectName('m9r1CardTitle'); title_label.setStyleSheet(f"color:{tone};font-weight:600;")
                value.setStyleSheet(f"color:{tone};font-size:29px;font-weight:700;background:transparent;border:0;")
                l.setContentsMargins(12,3,12,3); l.setSpacing(0)
                l.removeWidget(title_label); l.removeWidget(value)
                row=QHBoxLayout(); row.setSpacing(8)
                metrics=QVBoxLayout(); metrics.setContentsMargins(0,0,0,0); metrics.setSpacing(0)
                metrics.addWidget(title_label); metrics.addWidget(value)
                detail=self.label('—'); detail.setObjectName('m9r1CardDetail'); metrics.addWidget(detail); self._m9r1_breakdown.append(detail)
                row.addLayout(metrics,1); row.addWidget(_M9R2CardIcon(f,c,index),0,Qt.AlignVCenter); l.addLayout(row)
        root.addLayout(cards)
        self.detail=self.label('—'); self.detail.setWordWrap(True); root.addWidget(self.detail)
        if mode=='agenda':self.detail.hide() # breakdown appears inside each card
        self.chart=None
        if mode=='agenda':
            self.chart=_M9AgendaChart(self,c); root.addWidget(self.chart)
        filters=QHBoxLayout(); self.query=QLineEdit(); self.query.setPlaceholderText('Buscar disciplina ou assunto…'); self.query.setClearButtonEnabled(True); filters.addWidget(self.query,1)
        self.filter=QComboBox()
        if mode=='agenda':
            for title in ('Todos','Atrasada','Hoje','Futura'):self.filter.addItem(title)
            filters.addWidget(self.filter)
            self.query.setObjectName('m9r1Search'); self.query.setFixedHeight(28)
            # Explicit palette fallback for native Qt placeholder rendering.
            search_palette=self.query.palette()
            for group in (QPalette.Active,QPalette.Inactive):
                search_palette.setColor(group,QPalette.PlaceholderText,QColor(hint))
            self.query.setPalette(search_palette)
            self.filter.setObjectName('m9r1Filter'); self.filter.setFixedHeight(28)
            filters.setSpacing(6)
        elif mode=='erros':
            for title in ('Pendentes','Crítica','Recorrente','Recuperada'):self.filter.addItem(title)
            filters.addWidget(self.filter)
        else:self.filter.hide()
        if mode=='agenda':
            toolbar=QFrame(); toolbar.setObjectName('m9r2Toolbar')
            strip=QHBoxLayout(toolbar); strip.setContentsMargins(9,3,5,3); strip.setSpacing(10)
            list_title=self.label('Revisões programadas'); list_title.setObjectName('m9r2ListTitle')
            strip.addWidget(list_title); strip.addLayout(filters,1); root.addWidget(toolbar)
        elif mode!='simulados':root.addLayout(filters)
        else:self.query.hide()
        self.table=QTableWidget(); self.table.setObjectName('m9Table'); self.table.setEditTriggers(QAbstractItemView.NoEditTriggers); self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        columns={'agenda':['Prazo','Origem','Disciplina','Assunto','Situação','Atraso (dias)'],'erros':['Disciplina','Tópico','Pendentes'],'simulados':['Indicador','Valor']}[mode]
        self.table.setColumnCount(len(columns)); self.table.setHorizontalHeaderLabels(columns); self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3 if mode=='agenda' else 1,QHeaderView.Stretch)
        self.table.verticalHeader().hide(); root.addWidget(self.table,1)
        self.query.textChanged.connect(self.render); self.filter.currentIndexChanged.connect(self.render)
        button=QPushButton({'agenda':'Abrir calendário →','erros':'Abrir Banco de Erros →','simulados':'Abrir Simulados →'}[mode]); button.clicked.connect(lambda *_:self.open_source()); root.addWidget(button,0,Qt.AlignRight)
        if mode=='agenda':
            button.setObjectName('m9r1Button'); button.setFixedHeight(28)
            self.table.setShowGrid(False); self.table.setAlternatingRowColors(True)
            self.table.setMouseTracking(True); self.table.setItemDelegateForColumn(4,_M9R2StatusDelegate(self.table,c))
            self.table.setSelectionMode(QAbstractItemView.SingleSelection)
            self.table.setWordWrap(False); self.table.setTextElideMode(Qt.ElideRight)
            self.table.setSortingEnabled(False)
            vh=self.table.verticalHeader(); vh.setSectionResizeMode(QHeaderView.Fixed); vh.setDefaultSectionSize(26)
            hh=self.table.horizontalHeader(); hh.setFixedHeight(26); hh.setMinimumSectionSize(45)
            for j,width in ((0,100),(1,83),(2,160),(4,95),(5,94)):
                hh.setSectionResizeMode(j,QHeaderView.Interactive); self.table.setColumnWidth(j,width)
            hh.setSectionResizeMode(3,QHeaderView.Stretch)
            self.table.cellDoubleClicked.connect(self.open_revision)
    def label(self,text,kind='Note'):
        w=QLabel(str(text)); w.setObjectName('m9'+kind); w.setTextFormat(Qt.PlainText); return w
    def showEvent(self,event):
        super().showEvent(event); QTimer.singleShot(0,self.refresh)
    def clear(self):
        self._rows=[]; self._profile=None; self.table.setRowCount(0)
        for w in self.values:w.setText('—')
        for w in self._m9r1_breakdown:w.setText('—')
        self.detail.setText('—')
        if self.chart:self.chart.assign([])
        self._error_groups={}
    def refresh(self,force=False):
        if not self.isVisible():return
        from datetime import date,timedelta
        import logging
        try:
            from banco import obter_concurso_ativo
            profile=int(obter_concurso_ativo()[0])
            if profile!=getattr(self.owner._estado_estatisticas,'concurso_id',None):
                self.clear(); self._key=None; self.scope.setText('Aguardando atualização do perfil ativo.'); return
            today=date.today(); days=int(self.days.currentData() or 7)
            key=(profile,today,days,getattr(self.owner,'_m9_epoch',0))
            if not force and key==self._key:return
            self.clear(); self._key=None
            if self.mode=='agenda':
                rows=self.owner.consultar_agenda_estatisticas_m9(profile,str(today),days)
                self._rows,counts,daily=_m9_agenda_model(rows,str(today),days)
                for val,caption,state in zip(self.values,self._m9r1_breakdown,('Atrasada','Hoje','Futura')):
                    a,b=counts[(state,'Tópico')],counts[(state,'Capítulo')]
                    val.setText(f'{a+b}'); val.setToolTip(f'{a} tópicos · {b} capítulos')
                    caption.setText(f"{a} {'tópico' if a==1 else 'tópicos'} · {b} {'capítulo' if b==1 else 'capítulos'}")
                self.detail.setText(' · '.join(f'{title}: {counts[(state,"Tópico")]} tóp. / {counts[(state,"Capítulo")]} cap.' for title,state in [('Atrasadas','Atrasada'),('Hoje','Hoje'),('Futuras','Futura')]))
                parts=[((today+timedelta(days=i)).strftime('%d/%m'),daily[str(today+timedelta(days=i))]) for i in range(days+1)]
                self.chart.assign(parts)
                self.scope.setText(f'Perfil ativo · atrasadas + hoje + até {_m9r1_date_label((today+timedelta(days=days)).isoformat())} · revisões já agendadas.')
            elif self.mode=='erros':
                from banco import listar_banco_erros_pendentes,listar_caderno_erros_questoes
                n,states,grouped=_m9_error_model(listar_banco_erros_pendentes(profile),listar_caderno_erros_questoes(profile))
                for w,v in zip(self.values,(n,states['Crítica'],states['Recorrente'],states['Recuperada'])):w.setText(str(v))
                self._error_groups=grouped
                self.scope.setText('Perfil ativo · histórico acumulado do Caderno de Erros e fila atual do Banco de Erros.')
                self.detail.setText('Fila elegível e classificação histórica são universos distintos; não somar nem calcular taxa de recuperação entre eles. A tabela agrupa a categoria selecionada por tópico.')
            else:
                from banco import obter_resumo_simulados_dashboard
                d=obter_resumo_simulados_dashboard(profile)
                for w,v in zip(self.values,(str(d['realizados']),_m9_pct(d['ultimo_percentual']),_m9_pct(d['melhor_percentual']))):w.setText(v)
                self._rows=[('Último simulado',str(d['ultimo_em'] or '—')),('Tipo',str(d['ultimo_tipo'] or '—'))]
                self.scope.setText('Perfil ativo · acumulado · simulados concluídos com pelo menos uma resposta.')
                self.detail.setText('Acerto entre questões respondidas; não equivale necessariamente à nota oficial do simulado (questões em branco não entram no denominador).')
            self._profile=profile; self._key=key; self.render()
        except Exception:
            self.clear(); self._key=None; self.scope.setText('Consulta indisponível. Atualize os dados para tentar novamente.')
            logging.getLogger(__name__).exception('M9: consulta %s',self.mode)
    def render(self,*_):
        q=self.query.text().strip().casefold(); mode=self.mode; f=self.filter.currentText()
        rows=[]
        source=self._rows
        if mode=='erros':
            source=[(d,t,n) for (d,t),n in getattr(self,'_error_groups',{}).get(f,[])]
            self.table.setHorizontalHeaderLabels(['Disciplina','Tópico',f or 'Quantidade'])
        for r in source:
            if mode=='agenda':
                if f not in ('','Todos',r[5]):continue
                if q not in (r[1]+' '+r[2]).casefold():continue
                vals=(_m9r1_date_label(r[3]),r[4],r[1],r[2],r[5],str(r[6]) if r[6] else '—'); ident=r[0]
            else:
                if q not in ' '.join(map(str,r)).casefold():continue
                vals=tuple(map(str,r)); ident=None
            rows.append((vals,ident))
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(rows))
            for i,(vals,ident) in enumerate(rows):
                for j,v in enumerate(vals):
                    item=QTableWidgetItem(v)
                    if ident is not None:item.setData(Qt.UserRole,ident)
                    if mode=='agenda':
                        item.setToolTip(v)
                        if j in (0,1,4,5):item.setTextAlignment(Qt.AlignCenter)
                        if j==4 or (j==5 and vals[4]=='Atrasada'):
                            tone={'Atrasada':'coral','Hoje':'gold','Futura':'cyan'}.get(vals[4],'muted')
                            item.setForeground(QBrush(QColor(self.c[tone])))
                            font=item.font(); font.setBold(True); item.setFont(font)
                    self.table.setItem(i,j,item)
        finally:self.table.setUpdatesEnabled(True)
    def open_revision(self,r,col):
        from banco import obter_concurso_ativo
        if self.mode!='agenda' or self._profile!=int(obter_concurso_ativo()[0]):return
        item=self.table.item(r,0)
        if item is None:return
        ident=int(item.data(Qt.UserRole))
        if ident<0:self.owner.abrir_revisoes_capitulo_independente(-ident)
        else:self.owner.abrir_topico_estatistica_recente_id(self._profile,ident,self.table.item(r,3).text())
        self.refresh(True)
    def open_source(self):
        getattr(self.owner,{'agenda':'abrir_calendario','erros':'abrir_banco_erros','simulados':'abrir_simulado'}[self.mode])()

def _m9_select_parent(widget,leaf):
    parent=widget.parentWidget()
    while parent is not None:
        select=getattr(parent,'_selecionar_aba_estatisticas',None)
        if callable(select):
            select(leaf); return
        parent=parent.parentWidget()

def _m9_filter_origin(pairs,origin):
    if not origin:return pairs
    def match(row):
        kind = str(row[7] if len(row)>7 else 'Não informada').split(' · ')[0]
        return kind not in ('Manual','Questões internas') if origin=='other' else kind==origin
    return [pair for pair in pairs if match(pair[1])]

def _m9r1_date_label(iso):
    """Format only the displayed date; never touch the model's ISO value."""
    from datetime import date
    try:
        return date.fromisoformat(str(iso)).strftime('%d/%m/%Y')
    except (TypeError, ValueError):
        return str(iso) if iso else '—'


def _m9r1_chart_ticks(peak):
    """Integral, nice scale that includes the maximum count."""
    peak=max(1,int(peak))
    step=1
    while peak>3*step:
        power=10**(len(str(step))-1)
        step=2*power if step==power else 5*power if step==2*power else 10*power
    top=((peak+step-1)//step)*step
    return top,tuple(range(0,top+1,step))


class _M9AgendaChart(QWidget):
    """Agenda oficial; today is gold, future dates cyan; exact counts in tooltip."""
    def __init__(self,parent,c):
        super().__init__(parent); self.c=c; self.rows=[]; self.setFixedHeight(110)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
    def assign(self,rows):
        self.rows=list(rows)
        self.setToolTip('\n'.join(f'{d}: {v}' for d,v in self.rows))
        self.setAccessibleName('Carga por data: '+', '.join(f'{d}: {v}' for d,v in self.rows))
        self.update()
    def paintEvent(self,event):
        p=QPainter(self); c=self.c
        try:
            p.setRenderHint(QPainter.Antialiasing)
            outer=QRectF(self.rect()).adjusted(.5,.5,-.5,-.5)
            p.setPen(QPen(QColor(_m9r2_mix(c['panel'],c['line'],.68)),1))
            panel=QLinearGradient(outer.topLeft(),outer.bottomLeft())
            panel.setColorAt(0,QColor(_m9r2_mix(c['panel'],c['cyan'],.035))); panel.setColorAt(1,QColor(c['panel']))
            p.setBrush(QBrush(panel)); p.drawRoundedRect(outer,9,9)
            font=QFont(self.font()); font.setPixelSize(12); font.setBold(True); p.setFont(font)
            p.setPen(QColor(c['text'])); p.drawText(QRectF(10,4,max(1,self.width()-20),18),Qt.AlignLeft|Qt.AlignVCenter,'Carga diária de revisões agendadas')
            if self.width()>=510:
                font.setBold(False); font.setPixelSize(10); p.setFont(font)
                p.setPen(QColor(c['gold'])); p.drawText(QRectF(self.width()-164,4,65,18),Qt.AlignRight|Qt.AlignVCenter,'● Hoje')
                p.setPen(QColor(c['cyan'])); p.drawText(QRectF(self.width()-96,4,84,18),Qt.AlignRight|Qt.AlignVCenter,'● Futuras')
            if not self.rows:
                font.setBold(False); p.setFont(font); p.setPen(QColor(c['muted']))
                p.drawText(QRectF(8,25,self.width()-16,self.height()-33),Qt.AlignCenter,'Sem agenda consultada')
                return
            n=len(self.rows); peak=max(v for _,v in self.rows); axis,ticks=_m9r1_chart_ticks(peak)
            top=38; bottom=self.height()-23; left=35; right=self.width()-12
            if right<=left or bottom<=top:return
            plot_h=bottom-top; slot=(right-left)/n
            font.setBold(False); font.setPixelSize(11); p.setFont(font)
            # Soft, static day band; no animation or layout mutations during repaint.
            band=QRectF(left+2,24,max(1,slot-4),self.height()-29)
            p.setPen(Qt.NoPen); p.setBrush(QColor(_m9r2_mix(c['panel'],c['gold'],.07)))
            p.drawRoundedRect(band,6,6)
            for tick in ticks:
                y=bottom-plot_h*tick/axis
                p.setPen(QPen(QColor(_m9r2_mix(c['panel'],c['line'],.64)),.8,Qt.DashLine if tick else Qt.SolidLine))
                p.drawLine(QPointF(left,y),QPointF(right,y))
                p.setPen(QColor(c['muted'])); p.drawText(QRectF(3,y-7,27,14),Qt.AlignRight|Qt.AlignVCenter,str(tick))
            # Keep axis labels legible on 7- and 30-day windows, including narrow windows.
            stride=max(1,int(math.ceil(46/slot)))
            last_label=-stride
            for i,(day,v) in enumerate(self.rows):
                x=left+i*slot; cx=x+slot/2; h=plot_h*v/axis; tone=c['gold'] if i==0 else c['cyan']
                if v:
                    bw=min(28,max(1,slot*.43)); bar=QRectF(cx-bw/2,bottom-h,bw,h)
                    grad=QLinearGradient(bar.topLeft(),bar.bottomLeft())
                    grad.setColorAt(0,QColor(_m9r2_mix(tone,c['text'],.34)))
                    grad.setColorAt(.32,QColor(tone))
                    grad.setColorAt(1,QColor(_m9r2_mix(tone,c['panel'],.36)))
                    p.setPen(Qt.NoPen); p.setBrush(QBrush(grad)); radius=min(4,bw/3,h/2)
                    p.drawRoundedRect(bar,radius,radius)
                else:
                    p.setPen(Qt.NoPen); p.setBrush(QColor(_m9r2_mix(c['panel'],c['muted'],.58)))
                    p.drawEllipse(QRectF(cx-2,bottom-2,4,4))
                if slot>=26 and (v or n<=8):
                    p.setPen(QColor(tone if i==0 else c['text']))
                    p.drawText(QRectF(x,bottom-h-14,slot,13),Qt.AlignCenter,str(v))
                if i==0 or (i-last_label>=stride and (i==n-1 or n-1-i>=stride)):
                    last_label=i; p.setPen(QColor(tone if i==0 else c['muted']))
                    p.drawText(QRectF(cx-22,bottom+4,44,15),Qt.AlignCenter,day)
        finally:p.end()


def _m9r2_mix(base, accent, weight):
    """Blend theme tokens into an opaque surface, avoiding stacked transparency."""
    a,b=QColor(base),QColor(accent)
    w=max(0.,min(1.,float(weight)))
    return QColor.fromRgbF(a.redF()*(1-w)+b.redF()*w,
                          a.greenF()*(1-w)+b.greenF()*w,
                          a.blueF()*(1-w)+b.blueF()*w).name()


class _M9R2CardIcon(QWidget):
    """Decorative vector icon; no font dependency, animation or input capture."""
    def __init__(self,parent,c,index):
        super().__init__(parent); self.c=c; self.index=index
        self.setFixedSize(46,46); self.setAttribute(Qt.WA_TransparentForMouseEvents)
    def paintEvent(self,event):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            p.scale(self.width()/40.,self.height()/40.)
            tone=self.c[('coral','gold','cyan')[self.index]]
            p.setPen(QPen(QColor(_m9r2_mix(self.c['panel'],tone,.34)),1))
            p.setBrush(QColor(_m9r2_mix(self.c['panel'],tone,.10)))
            p.drawRoundedRect(QRectF(1,1,38,38),12,12)
            pen=QPen(QColor(tone),1.6); pen.setCapStyle(Qt.RoundCap); pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen); p.setBrush(Qt.NoBrush)
            if self.index==0:
                p.drawEllipse(QRectF(11,11,18,18))
                p.drawLine(QPointF(20,15),QPointF(20,20))
                p.drawLine(QPointF(20,20),QPointF(24,23))
            else:
                p.drawRoundedRect(QRectF(10,12,20,18),3,3)
                p.drawLine(QPointF(10,18),QPointF(30,18))
                for x in (15,25):p.drawLine(QPointF(x,9),QPointF(x,15))
                if self.index==1:
                    p.drawLine(QPointF(15,23),QPointF(19,26))
                    p.drawLine(QPointF(19,26),QPointF(25,21))
                else:
                    for x in (15,20,25):p.drawEllipse(QRectF(x-1,23,2,2))
        finally:p.end()


class _M9R2StatusDelegate(QStyledItemDelegate):
    """Paint status as a pill without replacing model data or native selection."""
    def __init__(self,parent,c):
        super().__init__(parent); self.c=c
    def paint(self,painter,option,index):
        opt=QStyleOptionViewItem(option); self.initStyleOption(opt,index)
        value=opt.text
        tone_key={'Atrasada':'coral','Hoje':'gold','Futura':'cyan'}.get(value)
        if tone_key is None or opt.rect.height()<18:
            super().paint(painter,option,index); return
        c=self.c; tone=c[tone_key]
        f=QFont(opt.font); f.setBold(True); f.setPixelSize(11)
        painter.save()
        try:
            painter.setFont(f)
            width=max(66,painter.fontMetrics().horizontalAdvance(value)+22)
            if opt.rect.width()<width+4:
                super().paint(painter,option,index); return
            painter.setClipRect(opt.rect)
            opt.text=''
            style=opt.widget.style() if opt.widget is not None else self.parent().style()
            style.drawControl(QStyle.CE_ItemViewItem,opt,painter,opt.widget)
            painter.setRenderHint(QPainter.Antialiasing); painter.setFont(f)
            r=QRectF(opt.rect); badge=QRectF(r.center().x()-width/2,r.center().y()-9,width,18)
            base=c['selected'] if opt.state & QStyle.State_Selected else c['panel']
            painter.setPen(QPen(QColor(_m9r2_mix(base,tone,.34)),1))
            painter.setBrush(QColor(_m9r2_mix(base,tone,.13)))
            painter.drawRoundedRect(badge,9,9)
            painter.setPen(Qt.NoPen); painter.setBrush(QColor(tone))
            painter.drawEllipse(QRectF(badge.left()+7,badge.center().y()-2,4,4))
            painter.setPen(QColor(tone))
            painter.drawText(badge.adjusted(12,0,-4,0),Qt.AlignCenter,value)
        finally:painter.restore()

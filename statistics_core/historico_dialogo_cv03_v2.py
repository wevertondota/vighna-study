"""Visualização adicional do Histórico V2; protótipo integrado à base CV03.

Não altera os painéis antigos. Sem funções de exclusão, exportação ou gravação.
Depende de PySide6 no Windows; os testes deste checkpoint não executam Qt.
"""
from __future__ import annotations

from datetime import date, timedelta
import re
import math

from PySide6.QtCore import Qt, QDate, QRectF, QPointF, QEvent, QSize
from PySide6.QtGui import QColor, QPainter, QPen, QFont, QPainterPath, QLinearGradient, QBrush, QIcon, QPixmap, QPalette
from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QFrame,
    QLabel, QPushButton, QComboBox, QDateEdit, QTableWidget,
    QTableWidgetItem, QHeaderView, QScrollArea, QTabWidget,
    QSizePolicy, QAbstractItemView, QApplication, QBoxLayout, QButtonGroup, QProgressBar, QToolTip, QListView, QProxyStyle, QStyle, QStyleOptionViewItem, QStyledItemDelegate,
)

from .historico_validacao_exibicao_t_v1 import validar_exibicao_historica
from .historico_integracao_cv03_v2 import (
    consultar_historico_v2, PERIODOS_TELA, linhas_fontes,
    numero, percentual, pontos_percentuais,
)


def _valor_exibido(texto):
    """Aceita percentuais e pontos percentuais formatados, inclusive p,p,."""
    raw = str(texto).strip().replace('−', '-')
    raw = re.sub(r'\s*(?:%|p[.,]\s*p[.,]?)\s*$', '', raw, flags=re.I)
    try:
        v = float(raw.replace(',', '.'))
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _variacao_formatada(texto):
    v = _valor_exibido(texto)
    return str(texto) if v is None else (f'{v:+.1f}' if v else '0.0').replace('.', ',') + ' p.p.'


def _leitura_periodo(indicadores):
    periodo = _valor_exibido(indicadores.get('periodo'))
    acumulado = _valor_exibido(indicadores.get('acumulado'))
    variacao = _valor_exibido(indicadores.get('variacao'))
    if variacao is None:
        titulo = 'Comparação do período'
    elif variacao > 0:
        titulo = 'Evolução positiva ante o período anterior'
    elif variacao < 0:
        titulo = 'Redução ante o período anterior'
    else:
        titulo = 'Sem variação ante o período anterior'
    if periodo is None or acumulado is None:
        detalhe = 'Sem dados suficientes para comparar o período ao acumulado.'
    else:
        delta = round(periodo - acumulado, 1)
        detalhe = ('Acerto do período igual ao acumulado (valores exibidos).' if not delta else
                   f'Acerto do período {abs(delta):.1f}'.replace('.', ',') + ' p.p. ' + ('acima' if delta > 0 else 'abaixo') + ' do acumulado histórico (valores exibidos).')
    return titulo, detalhe


def _fontes_principais(linhas):
    nomes = {'tentativas respondidas', 'revisões registradas', 'simulados concluídos', 'sessões com efetividade'}
    return [linha for linha in linhas if linha[0].strip().casefold() in nomes and linha[3].strip().casefold() == 'perfil do concurso']


def _icone_nav(indice):
    pix = QPixmap(20,20); pix.fill(Qt.transparent)
    p = QPainter(pix)
    try:
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor('#75c4d7'),1.5,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        if indice == 0:
            p.drawLine(QPointF(3,3),QPointF(3,17)); p.drawLine(QPointF(3,17),QPointF(17,17))
            for a,b in (((5,13),(9,8)),((9,8),(12,10)),((12,10),(17,4))):
                p.drawLine(QPointF(*a),QPointF(*b))
        else:
            p.drawEllipse(QRectF(3,3,14,14)); p.drawLine(QPointF(10,6),QPointF(10,10)); p.drawLine(QPointF(10,10),QPointF(14,12))
    finally:
        p.end()
    return QIcon(pix)


def _variacao_mensal(linhas):
    recentes = sorted(linhas,key=lambda l:l[0])[-6:]
    if len(recentes) < 2: return None
    a,b = (_valor_exibido(recentes[i][3]) for i in (0,-1))
    if a is None or b is None or not (0 <= a <= 100 and 0 <= b <= 100): return None
    return round(b-a,1)


class _IconeAcademicoM1(QWidget):
    def __init__(self, tipo, parent=None):
        super().__init__(parent)
        self.tipo = tipo
        self.setFixedSize(20, 20)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, evento):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(QPen(QColor('#75b9cd'), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            if self.tipo == 'periodo':
                p.drawEllipse(QRectF(3,3,14,14)); p.drawEllipse(QRectF(7,7,6,6))
            elif self.tipo == 'acumulado':
                p.drawRoundedRect(QRectF(4,4,12,12),2,2)
                for x,y in ((7,11),(10,8),(13,6)):
                    p.drawLine(QPointF(x,y), QPointF(x,14))
            elif self.tipo == 'variacao':
                p.drawLine(QPointF(3,14),QPointF(8,9)); p.drawLine(QPointF(8,9),QPointF(11,12)); p.drawLine(QPointF(11,12),QPointF(17,5))
                p.drawLine(QPointF(12,5),QPointF(17,5)); p.drawLine(QPointF(17,5),QPointF(17,10))
            else:
                for y in (5,10,15):
                    p.drawLine(QPointF(3,y),QPointF(5,y)); p.drawLine(QPointF(8,y),QPointF(17,y))
        finally:
            p.end()


def _altura_tabela_academica(linhas, altura_linha, limite, cabecalho=28):
    # Frame 1 px de cada lado. Uma linha vazia mantém o cabeçalho legível.
    return cabecalho + max(1, min(linhas, limite)) * altura_linha + 2


class _EstiloPeriodoAcademico(QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.SH_ComboBox_Popup:
            return 0  # Lista, não menu nativo com faixas de rolagem.
        return super().styleHint(hint, option, widget, returnData)


class _PeriodoAcademico(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('academicPeriodCombo')
        self._estilo_local = _EstiloPeriodoAcademico('Fusion')
        self._estilo_local.setParent(self)
        self.setStyle(self._estilo_local)
        vista = QListView(self)
        vista.setObjectName('academicPeriodView')
        vista.setStyle(self._estilo_local)
        vista.setFrameShape(QFrame.NoFrame)
        vista.setUniformItemSizes(True)
        vista.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        vista.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        vista.setStyleSheet("QListView#academicPeriodView { background: #102536; color: #dcebf5; border: 0; outline: 0; padding: 2px; } QListView#academicPeriodView::item { background: #102536; color: #dcebf5; padding: 5px 9px; min-height: 22px; border-radius: 3px; } QListView#academicPeriodView::item:selected, QListView#academicPeriodView::item:hover { background: #1a4a5d; color: #e5faff; }")
        self.setView(vista)
        self.setMaxVisibleItems(12)
        self.setMinimumWidth(154)
        self.setFixedHeight(36)
        self._preparar_popup()

    def _preparar_popup(self):
        vista = self.view()
        popup = vista.window()
        paleta = QPalette(vista.palette())
        for role, cor in ((QPalette.Window, '#102536'), (QPalette.Base, '#102536'),
                          (QPalette.Button, '#102536'), (QPalette.Text, '#dcebf5'),
                          (QPalette.WindowText, '#dcebf5'), (QPalette.Highlight, '#1a4a5d'),
                          (QPalette.HighlightedText, '#e5faff')):
            paleta.setColor(role, QColor(cor))
        vista.setPalette(paleta)
        if popup is not self.window() and popup is not self and popup is not vista and popup.isWindow():
            popup.setObjectName('academicPeriodPopup')
            popup.setPalette(paleta)
            popup.setStyleSheet('QFrame#academicPeriodPopup { background: #102536; border: 1px solid #42677a; border-radius: 5px; }')

    def paintEvent(self, evento):
        super().paintEvent(evento)
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(QPen(QColor('#9cbfd0' if self.isEnabled() else '#627888'), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            x, y = self.width()-11., self.height()/2.
            p.drawLine(QPointF(x-4,y-2), QPointF(x,y+2))
            p.drawLine(QPointF(x,y+2), QPointF(x+4,y-2))
        finally:
            p.end()

    def showPopup(self):
        self._preparar_popup()
        super().showPopup()


class _NavAcademico(QPushButton):
    def paintEvent(self, evento):
        super().paintEvent(evento)
        if not self.isChecked():
            return
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(Qt.NoPen); p.setBrush(QColor('#63cce4'))
            largura = min(144., max(20., self.width() * .28))
            p.drawRoundedRect(QRectF((self.width()-largura)/2, self.height()-3., largura, 2.), 1., 1.)
        finally:
            p.end()


class _BarraAcademica(QProgressBar):
    def paintEvent(self, evento):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            r = QRectF(self.rect()).adjusted(0, .5, 0, -.5)
            raio = r.height()/2
            p.setPen(Qt.NoPen); p.setBrush(QColor('#29495a')); p.drawRoundedRect(r, raio, raio)
            fracao = max(0., min(1., (self.value()-self.minimum()) / max(1, self.maximum()-self.minimum())))
            if fracao > 0:
                caminho = QPainterPath(); caminho.addRoundedRect(r, raio, raio); p.setClipPath(caminho)
                p.setBrush(QColor('#a6d6e8' if self.property('acumulado') else '#63cce4'))
                p.drawRoundedRect(QRectF(r.x(), r.y(), r.width()*fracao, r.height()), raio, raio)
        finally:
            p.end()


class _DesempenhoMensalDelegate(QStyledItemDelegate):
    def paint(self, p, option, index):
        valor = _valor_exibido(index.data(Qt.DisplayRole))
        if valor is None or not 0 <= valor <= 100 or option.rect.width() < 110:
            super().paint(p, option, index); return
        opt = QStyleOptionViewItem(option); self.initStyleOption(opt, index)
        texto = opt.text; opt.text = ''
        estilo = opt.widget.style() if opt.widget else QApplication.style()
        estilo.drawControl(QStyle.CE_ItemViewItem, opt, p, opt.widget)
        p.save()
        try:
            p.setRenderHint(QPainter.Antialiasing, True); p.setFont(opt.font)
            r = QRectF(opt.rect).adjusted(8, 0, -8, 0)
            largura_texto = max(50., float(p.fontMetrics().horizontalAdvance(texto)+8))
            barra = QRectF(r.x(), r.center().y()-2.5, max(0., r.width()-largura_texto-7), 5.)
            selecionado = bool(opt.state & QStyle.State_Selected)
            cor = opt.palette.color(QPalette.HighlightedText if selecionado else QPalette.Text)
            destaque = index.data(Qt.ForegroundRole)
            preenchimento = destaque.color() if isinstance(destaque, QBrush) else QColor('#63cce4')
            p.setPen(Qt.NoPen); p.setBrush(QColor('#29495a')); p.drawRoundedRect(barra, 2.5, 2.5)
            if valor > 0:
                p.setBrush(preenchimento); p.drawRoundedRect(QRectF(barra.x(), barra.y(), barra.width()*valor/100, 5.), 2.5, 2.5)
            p.setPen(cor); p.drawText(QRectF(r.right()-largura_texto,r.y(),largura_texto,r.height()), Qt.AlignRight|Qt.AlignVCenter,texto)
        finally:
            p.restore()


def _icone_fonte_academica(nome):
    pix = QPixmap(18,18); pix.fill(Qt.transparent); p = QPainter(pix)
    try:
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor('#82b9cc'),1.35,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin)); p.setBrush(Qt.NoBrush)
        nome = nome.strip().casefold()
        if nome == 'revisões registradas' or nome == 'sessões com efetividade':
            p.drawEllipse(QRectF(2.5,2.5,13,13)); p.drawLine(QPointF(9,5),QPointF(9,9)); p.drawLine(QPointF(9,9),QPointF(12,11))
            if nome == 'revisões registradas': p.drawLine(QPointF(2,3),QPointF(2,8)); p.drawLine(QPointF(2,8),QPointF(6,8))
        else:
            p.drawRoundedRect(QRectF(3.5,2.5,11,13),2,2)
            for y in (6,9,12): p.drawLine(QPointF(6,y),QPointF(12,y))
            if nome == 'tentativas respondidas': p.drawLine(QPointF(5,9),QPointF(7,11)); p.drawLine(QPointF(7,11),QPointF(12,5))
    finally:
        p.end()
    return QIcon(pix)


class _GraficoAcademicoM1(QWidget):
    """Somente pintura de valores já exibidos na tabela mensal; nenhuma consulta."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._pontos = []
        self.setMinimumHeight(100)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName('Gráfico de desempenho mensal, escala de zero a cem por cento')

    def definir_meses(self, linhas):
        pontos = []
        for mes, _respondidas, _acertos, desempenho in linhas:
            valor = _valor_exibido(desempenho)
            pontos.append((mes, valor if valor is not None and 0 <= valor <= 100 else None))
        self._pontos = sorted(pontos, key=lambda x: x[0])[-6:]
        self.update()

    def paintEvent(self, evento):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            w, h = self.width(), self.height()
            if w < 120 or h < 75:
                return
            if not self._pontos or not any(v is not None for _, v in self._pontos):
                p.setPen(QColor('#92afc2'))
                p.drawText(self.rect(), Qt.AlignCenter, 'Sem dados mensais disponíveis')
                return
            f = QFont(self.font()); f.setPixelSize(12); p.setFont(f)
            left, right, top, bottom = 39., float(w - 14), 22., float(h - 24)
            for v in (0, 25, 50, 75, 100):
                y = bottom - (bottom-top)*v/100
                pen = QPen(QColor('#365063'), 1); pen.setStyle(Qt.DashLine); p.setPen(pen)
                p.drawLine(QPointF(left,y), QPointF(right,y))
                p.setPen(QColor('#a3bdce')); p.drawText(QRectF(0,y-8,left-5,16), Qt.AlignRight|Qt.AlignVCenter, str(v)+'%')
            step = (right-left)/max(1,len(self._pontos))
            segmentos = []
            atual = []
            for i, (mes, v) in enumerate(self._pontos):
                x = left + step*(i+.5)
                if v is None:
                    if atual: segmentos.append(atual); atual = []
                else:
                    atual.append((x, bottom-(bottom-top)*v/100, v))
                p.setPen(QColor('#9db9cd'))
                p.drawText(QRectF(x-step/2,bottom+4,step,16), Qt.AlignCenter,
                           _mes_pt(mes))
            if atual: segmentos.append(atual)
            for seg in segmentos:
                if len(seg) > 1:
                    area = QPainterPath(QPointF(seg[0][0], bottom))
                    area.lineTo(QPointF(seg[0][0],seg[0][1]))
                    linha = QPainterPath(QPointF(seg[0][0],seg[0][1]))
                    for x,y,v in seg[1:]:
                        area.lineTo(QPointF(x,y)); linha.lineTo(QPointF(x,y))
                    area.lineTo(QPointF(seg[-1][0],bottom)); area.closeSubpath()
                    grad = QLinearGradient(0,top,0,bottom)
                    grad.setColorAt(0,QColor(99,204,228,65)); grad.setColorAt(1,QColor(99,204,228,3))
                    p.setPen(Qt.NoPen); p.setBrush(QBrush(grad)); p.drawPath(area)
                    cor = QLinearGradient(left,0,right,0)
                    cor.setColorAt(0,QColor('#46bce4')); cor.setColorAt(1,QColor('#9aefd3'))
                    p.setBrush(Qt.NoBrush); p.setPen(QPen(QBrush(cor),2.2)); p.drawPath(linha)
                for x,y,v in seg:
                    p.setPen(Qt.NoPen); p.setBrush(QColor(130,231,206,35)); p.drawEllipse(QPointF(x,y),7,7)
                    p.setBrush(QColor('#9aefd3')); p.drawEllipse(QPointF(x,y),3.6,3.6)
                    p.setPen(QColor('#d0f2ea')); p.drawText(QRectF(x-step/2,max(0,y-19),step,16),Qt.AlignCenter,f'{v:.1f}%'.replace('.',','))
        finally:
            p.end()


# M4: presentation local to the Academic History dialog. The Statistics panel
# continues to instantiate the original class, untouched.
from ui.tempo_historico_widgets_v1 import PainelTempoEfetivo as _PainelTempoOriginal
from ui.tempo_historico_dados_v1 import consultar_resumo, consultar_serie, formatar_variacao, FonteTempoIndisponivel
from ui.tempo_baterias_v1 import formatar_duracao

_MESES_PT = ('Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez')

def _mes_pt(valor):
    try:
        ano, mes = str(valor).split('-')
        if len(ano)==4 and len(mes)==2 and 1<=int(mes)<=12:
            return _MESES_PT[int(mes)-1]+'/'+ano[-2:]
    except (ValueError, TypeError):
        pass
    return str(valor)


def _tempo_linhas_visiveis(linhas, apenas_registros):
    return [r for r in linhas if not apenas_registros or r['tem_registro']]


def _tempo_composicao(serie):
    # Same integer seconds, same scope and interval as the data provider.
    b, m, t = (int(serie[k]) for k in ('total_baterias','total_manual','total_segundos'))
    if min(b,m,t)<0 or b+m!=t:
        return None
    return b,m,t


def _tempo_limite_grafico(linhas):
    """Four equal intervals, human-readable steps, no clipping of values."""
    maior = max((int(r['liquido']) for r in linhas), default=0)
    alvo = max(60, maior / 4)
    for passo in (60,120,180,300,600,900,1800,2700,3600,7200,10800,14400,18000,36000,54000,72000):
        if passo >= alvo:
            return passo * 4
    horas = alvo / 3600
    potencia = 10 ** math.floor(math.log10(horas))
    passo = next(k * potencia for k in (1,2,2.5,5,10) if k * potencia >= horas)
    return int(passo * 14400)


def _tempo_eixo_rotulo(segundos):
    h, m = divmod(int(segundos)//60, 60)
    return (f'{h}h {m:02d}min' if m else f'{h}h') if h else (f'{m}min' if m else '0h')


def _tempo_estado_periodo(linha, grupo, inicio, fim, hoje):
    """Identifies current or truncated calendar periods; display only."""
    d = date.fromisoformat(linha['inicio'])
    a, b = date.fromisoformat(inicio), date.fromisoformat(fim)
    if grupo == 'dia':
        ultimo = d
    elif grupo == 'semana':
        ultimo = d + timedelta(days=6)
    elif grupo == 'mes':
        ultimo = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    else:
        ultimo = d.replace(month=12, day=31)
    if a > d or b < min(hoje, ultimo):
        return 'Parcial'
    if d <= hoje <= ultimo and b >= hoje:
        return 'Em curso'
    if b < ultimo:
        return 'Parcial'
    return ''


def _tempo_altura_tabela(linhas, altura_disponivel):
    # Limit internal rows on ordinary screens; grow only on taller windows.
    limite = max(3, min(10, (max(0, altura_disponivel)-520)//27))
    return _altura_tabela_academica(linhas, 27, limite, 28)


def _tempo_rotulo_curto(linha, grupo):
    try:
        d=date.fromisoformat(linha['inicio'])
        if grupo=='mes': return _mes_pt(d.strftime('%Y-%m'))
        if grupo=='ano': return str(d.year)
        if grupo=='semana': return d.strftime('%d/%m')
        return d.strftime('%d/%m')
    except (ValueError,KeyError,TypeError):
        return str(linha.get('rotulo',''))[:12]


class _ComposicaoTempoM4(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent); self.valores=None; self.setMinimumSize(116,116)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
        self.setAccessibleName('Composição do tempo efetivo por origem')
    def definir(self, valores):
        self.valores=valores; self.update()
    def paintEvent(self, evento):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing,True)
            d=min(self.width()-22,self.height()-22,164); cx=self.width()/2; cy=self.height()/2
            if d<40: return
            r=QRectF(cx-d/2,cy-d/2,d,d)
            p.setBrush(Qt.NoBrush)
            for i in range(48):
                ang=math.radians(i*7.5-90); raio=d/2+9
                interno=raio-(4 if i%4==0 else 2)
                p.setPen(QPen(QColor('#527d8d' if i%4==0 else '#345064'),1))
                p.drawLine(QPointF(cx+interno*math.cos(ang),cy+interno*math.sin(ang)),QPointF(cx+raio*math.cos(ang),cy+raio*math.sin(ang)))
            p.setPen(QPen(QColor('#35566a'),.8));p.drawEllipse(r.adjusted(12,12,-12,-12))
            p.setPen(QPen(QColor('#29495a'),10)); p.drawEllipse(r)
            if self.valores is not None:
                b,m,t=self.valores
                if t:
                    span=round(5760*b/t)
                    grad=QLinearGradient(r.left(),r.bottom(),r.right(),r.top());grad.setColorAt(0,QColor('#2498b7'));grad.setColorAt(1,QColor('#83e4ef'))
                    p.setPen(QPen(QBrush(grad),10,Qt.SolidLine,Qt.FlatCap));p.drawArc(r,1440,-span)
                    ouro=QLinearGradient(r.left(),r.bottom(),r.right(),r.top());ouro.setColorAt(0,QColor('#c89b50'));ouro.setColorAt(1,QColor('#f6dfa3'))
                    p.setPen(QPen(QBrush(ouro),10,Qt.SolidLine,Qt.FlatCap));p.drawArc(r,1440-span,-(5760-span))
            f=QFont(self.font());f.setPixelSize(20);f.setBold(True);p.setFont(f);p.setPen(QColor('#e5f1f8'))
            texto=formatar_duracao(self.valores[2]) if self.valores is not None else '—'
            # Fit long durations without clipping the center.
            while p.fontMetrics().horizontalAdvance(texto)>d-13 and f.pixelSize()>10:
                f.setPixelSize(f.pixelSize()-1);p.setFont(f)
            p.drawText(QRectF(cx-d/2,cy-20,d,26),Qt.AlignCenter,texto)
            f.setPixelSize(10);f.setBold(False);p.setFont(f);p.setPen(QColor('#a3bdce'))
            p.drawText(QRectF(cx-d/2,cy+9,d,16),Qt.AlignCenter,'EFETIVO')
        finally: p.end()


class _IconeTempoM5(_IconeAcademicoM1):
    def __init__(self,tipo,parent=None):
        super().__init__(tipo,parent);self.setFixedSize(22,22)
    def paintEvent(self,evento):
        if self.tipo=='variacao':
            super().paintEvent(evento);return
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing,True);p.setPen(QPen(QColor('#83c1d1'),1.4,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin));p.setBrush(Qt.NoBrush)
            if self.tipo=='relogio':
                p.drawEllipse(QRectF(3,3,16,16));p.drawLine(QPointF(11,6),QPointF(11,11));p.drawLine(QPointF(11,11),QPointF(15,13))
            elif self.tipo=='total':
                p.drawEllipse(QRectF(3,3,16,6));p.drawLine(QPointF(3,6),QPointF(3,16));p.drawLine(QPointF(19,6),QPointF(19,16));p.drawArc(QRectF(3,8,16,6),0,-2880);p.drawArc(QRectF(3,13,16,6),0,-2880)
            else:
                p.drawRoundedRect(QRectF(3,5,16,14),2,2);p.drawLine(QPointF(3,9),QPointF(19,9))
                for x in (7,15):p.drawLine(QPointF(x,3),QPointF(x,7))
                if self.tipo=='semana':p.drawLine(QPointF(6,13),QPointF(16,13))
                elif self.tipo=='mes':
                    for x in (7,11,15):
                        for y in (12,16):p.drawPoint(QPointF(x,y))
                else:
                    for x in (7,12):
                        for y in (11,15):p.drawRect(QRectF(x,y,3,2))
        finally:p.end()


class _BarraTempoM5(_BarraAcademica):
    def paintEvent(self, evento):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing,True)
            r=QRectF(self.rect());raio=r.height()/2
            p.setPen(Qt.NoPen);p.setBrush(QColor('#29495a'));p.drawRoundedRect(r,raio,raio)
            if self.value()>0:
                caminho=QPainterPath();caminho.addRoundedRect(r,raio,raio);p.setClipPath(caminho)
                p.setBrush(QColor('#e4bb70' if self.property('manual') else '#63cce4'))
                p.drawRoundedRect(QRectF(r.left(),r.top(),r.width()*self.value()/1000,r.height()),raio,raio)
        finally:p.end()


class _GraficoTempoM4(QWidget):
    def __init__(self,parent=None):
        super().__init__(parent); self.linhas=[]; self.grupo='semana'; self.estados={}; self.setMinimumHeight(124)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
        self.setAccessibleName('Gráfico de barras empilhadas de baterias e revisões manuais')
    def definir(self, linhas, grupo='semana', estados=None):
        self.linhas=list(linhas);self.grupo=grupo;self.estados=dict(estados or {});self.update()
    def paintEvent(self,evento):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing,True)
            w,h=self.width(),self.height()
            if w<110 or h<65:return
            f=QFont(self.font());f.setPixelSize(11);p.setFont(f)
            if not self.linhas:
                p.setPen(QColor('#a3bdce'));p.drawText(self.rect(),Qt.AlignCenter,'Nenhum período disponível para exibição');return
            left,right,top,bottom=74.,w-12.,23.,h-24.
            limite=_tempo_limite_grafico(self.linhas)
            for n in range(5):
                y=bottom-(bottom-top)*n/4
                p.setPen(QPen(QColor('#365063'),1,Qt.DashLine));p.drawLine(QPointF(left,y),QPointF(right,y))
                p.setPen(QColor('#a3bdce'));p.drawText(QRectF(0,y-8,left-5,16),Qt.AlignRight|Qt.AlignVCenter,_tempo_eixo_rotulo(limite*n//4))
            step=(right-left)/len(self.linhas); bw=min(76.,step*.56); passo=max(1,math.ceil(66/max(1,step)))
            for i,r in enumerate(self.linhas):
                x=left+step*(i+.5); b=int(r['liquido_baterias']); m=int(r['liquido_manual']); t=int(r['liquido'])
                hb=(bottom-top)*b/limite;hm=(bottom-top)*m/limite
                p.setPen(Qt.NoPen)
                if hb+hm>0:
                    # Clip the whole stack, preserving the exact boundary between origins.
                    p.save()
                    caixa=QRectF(x-bw/2,bottom-hb-hm,bw,hb+hm)
                    raio=min(5.,bw/2,(hb+hm)/2)
                    caminho=QPainterPath();caminho.addRoundedRect(caixa,raio,raio)
                    caminho.addRect(QRectF(caixa.left(),caixa.top()+raio,caixa.width(),max(0.,caixa.height()-raio)))
                    caminho.setFillRule(Qt.WindingFill);p.setClipPath(caminho)
                    if b>0:
                        grad=QLinearGradient(x,bottom,x,bottom-hb);grad.setColorAt(0,QColor('#185f7d'));grad.setColorAt(1,QColor('#76dbe7'))
                        p.setBrush(QBrush(grad));p.drawRect(QRectF(x-bw/2,bottom-hb,bw,hb))
                    if m>0:
                        grad=QLinearGradient(x,bottom-hb,x,bottom-hb-hm);grad.setColorAt(0,QColor('#ba8d47'));grad.setColorAt(1,QColor('#f1d69b'))
                        p.setBrush(QBrush(grad));p.drawRect(QRectF(x-bw/2,bottom-hb-hm,bw,hm))
                    p.restore()
                if r['tem_registro'] and t==0:
                    p.setBrush(QColor('#7898aa'));p.drawRect(QRectF(x-bw/2,bottom-2,bw,2))
                if step>=70 and r['tem_registro']:
                    p.setPen(QColor('#dcebf5'));p.drawText(QRectF(x-step/2,max(0,bottom-hb-hm-19),step,16),Qt.AlignCenter,formatar_duracao(t))
                if i%passo==0 or i==len(self.linhas)-1 and (i%passo)>=passo/2:
                    estado=self.estados.get(r['inicio'],'');sufixo='*' if estado=='Em curso' else '†' if estado=='Parcial' else ''
                    p.setPen(QColor('#63cce4' if estado=='Em curso' else '#a3bdce'));p.drawText(QRectF(max(left,x-max(58.,step)/2),bottom+4,min(max(58.,step),right-max(left,x-max(58.,step)/2)),17),Qt.AlignCenter,_tempo_rotulo_curto(r,self.grupo)+sufixo)
        finally:p.end()


class _PainelTempoAcademicoM4(QWidget):
    """Presentation-only specialization; reuses original filter/date semantics."""
    _intervalo = _PainelTempoOriginal._intervalo
    _mostrar_datas = _PainelTempoOriginal._mostrar_datas
    definir_concurso = _PainelTempoOriginal.definir_concurso
    _periodo_alterado_original = _PainelTempoOriginal._periodo_alterado
    def __init__(self,caminho_banco,*,concurso_id=None,modo='historico',tema='futurista',parent=None):
        super().__init__(parent)
        self.caminho_banco=caminho_banco;self.concurso_id=int(concurso_id) if concurso_id is not None else None
        self.modo=modo;self._tema=tema;self._serie=None;self._resumo=None
        self.setObjectName('academicTimeM4')
        outer=QVBoxLayout(self);outer.setContentsMargins(0,0,0,0);outer.setSpacing(5)
        scroll=QScrollArea(self);scroll.setFrameShape(QFrame.NoFrame);scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded);outer.addWidget(scroll,1);self._scroll=scroll
        self._conteudo=QWidget(scroll);self._conteudo.setObjectName('academicTimeContent');scroll.setWidget(self._conteudo)
        raiz=QVBoxLayout(self._conteudo);raiz.setContentsMargins(4,3,4,3);raiz.setSpacing(6)
        def card(margens=(10,6,10,6)):
            w=QFrame(self._conteudo);w.setProperty('timeM4Card',True);l=QVBoxLayout(w);l.setContentsMargins(*margens);l.setSpacing(4);return w,l
        def label(texto, nome='timeM4Muted'):
            l=QLabel(texto);l.setObjectName(nome);return l
        cab,l=card();self._cab=QBoxLayout(QBoxLayout.LeftToRight);self._cab.setSpacing(9)
        titulo=QVBoxLayout();titulo.setSpacing(2);titulo.addWidget(label('Tempo efetivo de estudo','timeM4Title'))
        titulo.addWidget(label('Distribuição e evolução do tempo registrado'))
        titulo_row=QHBoxLayout();titulo_row.setSpacing(8);titulo_row.addWidget(_IconeTempoM5('relogio',cab));titulo_row.addLayout(titulo,1);self._cab.addLayout(titulo_row,1)
        self._filtros=QGridLayout();self._filtros.setHorizontalSpacing(6);self._filtros.setVerticalSpacing(3)
        self.combo_periodo=_PeriodoAcademico();self.combo_periodo.addItems(['7 dias','30 dias','90 dias','365 dias','12 meses','Completo','Personalizado']);self.combo_periodo.setCurrentText('90 dias')
        self.combo_grupo=_PeriodoAcademico();self.combo_grupo.addItems(['Dia','Semana','Mês','Ano']);self.combo_grupo.setCurrentText('Semana')
        self.combo_escopo=_PeriodoAcademico();self.combo_escopo.addItems(['Todos os perfis','Perfil atual']);self.combo_escopo.setCurrentText('Perfil atual');self.combo_escopo.setEnabled(self.concurso_id is not None)
        self.combo_origem=_PeriodoAcademico();self.combo_origem.addItems(['Todas as origens','Baterias','Manual'])
        for i,(texto,c,minw) in enumerate((('Período',self.combo_periodo,112),('Agrupar',self.combo_grupo,98),('Perfil',self.combo_escopo,136),('Origem',self.combo_origem,145))):
            c.setMinimumWidth(minw);c.setFixedHeight(32);self._filtros.addWidget(label(texto),0,i);self._filtros.addWidget(c,1,i)
        self.botao=QPushButton('Consultar');self.botao.setObjectName('timeM4Consultar');self.botao.setFixedHeight(32);self._filtros.addWidget(self.botao,1,4)
        self._cab.addLayout(self._filtros);l.addLayout(self._cab)
        datas=QHBoxLayout();self.datas_label=label('De / até');self.data_inicio=QDateEdit(QDate.currentDate().addDays(-29));self.data_fim=QDateEdit(QDate.currentDate())
        for c in (self.data_inicio,self.data_fim):c.setDisplayFormat('dd/MM/yyyy');c.setCalendarPopup(True);c.setMaximumDate(QDate.currentDate())
        self._datas=(self.datas_label,self.data_inicio,self.data_fim)
        for c in self._datas:datas.addWidget(c)
        datas.addStretch();l.addLayout(datas);raiz.addWidget(cab);self._mostrar_datas()
        self._resumos={};self._subs={};self._cards={};self._metricas=QGridLayout();self._metricas.setSpacing(6)
        self._metricas_widgets=[]
        for i,(chave,rotulo,sub,cor,icone) in enumerate((('semana','Esta semana','Semana atual','#63cce4','semana'),('mes','Este mês','Mês atual','#adf9dd','mes'),('ano','Neste ano','Ano atual','#a6d6e8','ano'),('total','Total acumulado','Histórico registrado','#63cce4','total'),('media_dia_ativo','Média por dia ativo','Dias com tempo positivo','#f1d69b','relogio'),('comparacao','Comparação mensal','Mês atual × anterior','#94afc3','variacao'))):
            w,k=card((10,7,10,7));line=QHBoxLayout();line.addWidget(label(rotulo),1);line.addWidget(_IconeTempoM5(icone,w));k.addLayout(line)
            v=label('—','timeM4Value');v.setStyleSheet('color:'+cor+';');k.addWidget(v);subw=label(sub);subw.setWordWrap(True);k.addWidget(subw)
            if chave=='mes':w.setStyleSheet('QFrame[timeM4Card="true"] { background:#155246; border:1px solid #348c76; border-radius:8px; }')
            self._resumos[chave]=v;self._subs[chave]=subw;self._cards[chave]=w;self._metricas_widgets.append(w);self._metricas.addWidget(w,0,i)
        raiz.addLayout(self._metricas)
        self._duplo=QBoxLayout(QBoxLayout.LeftToRight);self._duplo.setSpacing(6)
        comp,l=card();l.addWidget(label('Composição do tempo · intervalo','timeM4Section'))
        linha=QHBoxLayout();self.anel=_ComposicaoTempoM4(comp);linha.addWidget(self.anel,45)
        valores=QVBoxLayout();valores.setSpacing(3);valores.addStretch(1)
        self.comp_b=label('—','timeM4Source');self.comp_bp=label('—');self.comp_m=label('—','timeM4Source');self.comp_mp=label('—')
        self._comp_barras=[]
        for i,(nome,cor,valor,percentual) in enumerate((('Baterias de questões','#63cce4',self.comp_b,self.comp_bp),('Revisões manuais','#f1d69b',self.comp_m,self.comp_mp))):
            if i:
                valores.addSpacing(6);div=QFrame();div.setFixedHeight(1);div.setStyleSheet('background:#345064;border:0;');valores.addWidget(div);valores.addSpacing(5)
            t=label('● '+nome);t.setStyleSheet('color:'+cor+';');valores.addWidget(t)
            valor.setStyleSheet('color:'+cor+';');valores.addWidget(valor)
            barra=_BarraTempoM5();barra.setRange(0,1000);barra.setValue(0);barra.setTextVisible(False);barra.setFixedHeight(5);barra.setProperty('manual',bool(i));barra.setAccessibleName(nome+' · proporção');valores.addWidget(barra);self._comp_barras.append(barra)
            valores.addWidget(percentual)
        valores.addStretch(1);linha.addLayout(valores,55);l.addLayout(linha,1)
        self.comp_nota=label('Pausas não integram o tempo efetivo.');self.comp_nota.setWordWrap(True);l.addWidget(self.comp_nota);self._duplo.addWidget(comp,34)
        graph,g=card();head=QHBoxLayout();head.addWidget(label('Evolução do tempo de estudo','timeM4Section'),1)
        self.combo_exibicao=_PeriodoAcademico();self.combo_exibicao.addItems(['Com registros','Todos os períodos']);self.combo_exibicao.setMinimumWidth(142);self.combo_exibicao.setFixedHeight(29);head.addWidget(self.combo_exibicao);g.addLayout(head)
        legenda=QHBoxLayout()
        for t,c in (('■ Baterias','#63cce4'),('■ Revisões manuais','#f1d69b')):
            lb=label(t);lb.setStyleSheet('color:'+c+';');legenda.addWidget(lb)
        legenda.addStretch();g.addLayout(legenda);self.grafico=_GraficoTempoM4(graph);g.addWidget(self.grafico,1)
        self.grafico_nota=label('');self.grafico_nota.setWordWrap(True);g.addWidget(self.grafico_nota);self._duplo.addWidget(graph,66);raiz.addLayout(self._duplo,1)
        reg,rl=card();rh=QHBoxLayout();rh.addWidget(label('Registros de tempo','timeM4Section'),1);self.reg_info=label('');rh.addWidget(self.reg_info);rl.addLayout(rh)
        self.tabela=QTableWidget(0,7);self.tabela.setHorizontalHeaderLabels(['Período','Tempo efetivo','Tempo baterias','Tempo manual','Pausas','Baterias','Registro']);self.tabela.setAlternatingRowColors(True);self.tabela.setShowGrid(False);self.tabela.setEditTriggers(QAbstractItemView.NoEditTriggers);self.tabela.setSelectionBehavior(QAbstractItemView.SelectRows);self.tabela.verticalHeader().hide();self.tabela.verticalHeader().setSectionResizeMode(QHeaderView.Fixed);self.tabela.verticalHeader().setDefaultSectionSize(27);self.tabela.horizontalHeader().setFixedHeight(28)
        hdr=self.tabela.horizontalHeader();hdr.setSectionResizeMode(QHeaderView.Stretch);hdr.setSectionResizeMode(0,QHeaderView.Interactive);hdr.resizeSection(0,224);hdr.setSectionResizeMode(5,QHeaderView.Interactive);hdr.resizeSection(5,80);hdr.setSectionResizeMode(6,QHeaderView.Interactive);hdr.resizeSection(6,184);self.tabela.setFixedHeight(_tempo_altura_tabela(0,self.height()));self.tabela.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed);self.tabela.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel);rl.addWidget(self.tabela);raiz.addWidget(reg,0)
        rod,fl=card((10,4,10,4));rod.setParent(self);rod.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed);self._sintese={};r=QHBoxLayout();r.setSpacing(5)
        for k,t in (('total','Tempo do intervalo'),('dias','Dias com registro'),('baterias','Contagem de baterias*'),('primeiro','Primeiro registro no escopo')):
            w=QVBoxLayout();w.setSpacing(1);v=label('—','timeM4Source');v.setAlignment(Qt.AlignCenter);v.setStyleSheet('color:'+('#adf9dd' if k=='total' else '#63cce4')+';');w.addWidget(v);lb=label(t);lb.setAlignment(Qt.AlignCenter);lb.setWordWrap(True);w.addWidget(lb);
            if self._sintese:
                div=QFrame();div.setFixedWidth(1);div.setStyleSheet('background:#345064;border:0;');r.addWidget(div)
            r.addLayout(w,1);self._sintese[k]=v
        fl.addLayout(r);self.status=label('*Contagem original por dia; uma bateria que atravessa dias pode aparecer mais de uma vez.');self.status.setWordWrap(True);fl.addWidget(self.status);outer.addWidget(rod,0)
        for c in (self.combo_grupo,self.combo_escopo,self.combo_origem):c.currentIndexChanged.connect(self.atualizar)
        self.combo_periodo.currentTextChanged.connect(self._periodo_alterado);self.botao.clicked.connect(self.atualizar)
        self.combo_exibicao.currentIndexChanged.connect(self._renderizar_serie)
        for c in (self.data_inicio,self.data_fim):c.dateChanged.connect(self._datas_alteradas)
        self.aplicar_tema(tema);self._ajustar_tempo()

    def aplicar_tema(self,tema):
        # Academic dialog has its own dark palette, independent of the other panel.
        self._tema=tema
        self.setStyleSheet('''
          QWidget#academicTimeM4,QWidget#academicTimeContent { background:#091421; color:#e5f1f8; }
          QFrame[timeM4Card="true"] { background:#102536; border:1px solid #304b60; border-radius:8px; }
          QLabel { background:transparent; border:0; color:#dcebf5; }
          QLabel#timeM4Title { font-size:21px; font-weight:700; }
          QLabel#timeM4Section { font-size:15px; font-weight:700; }
          QLabel#timeM4Muted { font-size:11px; color:#a3bdce; }
          QLabel#timeM4Value { font-size:22px; font-weight:700; }
          QLabel#timeM4Source { font-size:17px; font-weight:700; }
          QComboBox#academicPeriodCombo,QDateEdit { background:#0e2536; color:#eff8ff; border:1px solid #34586c; border-radius:5px; padding:3px 22px 3px 7px; }
          QComboBox#academicPeriodCombo::drop-down { border:0; width:22px; background:#163648; }
          QComboBox#academicPeriodCombo::down-arrow { image:none; width:0; height:0; }
          QPushButton#timeM4Consultar { background:#176780; border:1px solid #63cce4; border-radius:5px; color:#eff8ff; font-weight:700; padding:3px 12px; }
          QPushButton#timeM4Consultar:hover { background:#1d829b; }
          QTableWidget { background:#0b1c2a; alternate-background-color:#102a3b; color:#e6f2fa; border:1px solid #304b60; border-radius:5px; selection-background-color:#174556; }
          QHeaderView::section { background:#17394d; color:#c9e8f7; border:0; padding:4px; font-weight:600; }
        ''')

    def resizeEvent(self,evento):
        super().resizeEvent(evento);self._ajustar_tempo()
    def _ajustar_tempo(self):
        if not hasattr(self,'_duplo'):return
        if hasattr(self,'tabela'):self.tabela.setFixedHeight(_tempo_altura_tabela(self.tabela.rowCount(),self.height()))
        w=self.width();cols=6 if w>=1160 else 3 if w>=640 else 2
        self._cab.setDirection(QBoxLayout.LeftToRight if w>=1160 else QBoxLayout.TopToBottom)
        self._duplo.setDirection(QBoxLayout.LeftToRight if w>=950 else QBoxLayout.TopToBottom)
        if getattr(self,'_cols',None)!=cols:
            self._cols=cols
            for widget in self._metricas_widgets:self._metricas.removeWidget(widget)
            for i,widget in enumerate(self._metricas_widgets):self._metricas.addWidget(widget,i//cols,i%cols)

    def _periodo_alterado(self,*args):
        if self.combo_periodo.currentText()=='Personalizado':
            self._mostrar_datas();self._limpar_tempo('Selecione as datas e clique em Consultar.')
        else:
            self._periodo_alterado_original(*args)

    def _datas_alteradas(self,*_):
        if self.combo_periodo.currentText()=='Personalizado':
            self._limpar_tempo('Intervalo alterado. Clique em Consultar.')

    def _renderizar_serie(self,*_):
        if self._serie is None:return
        serie=self._serie;linhas=_tempo_linhas_visiveis(serie['linhas'],self.combo_exibicao.currentIndex()==0)
        estados={r['inicio']:_tempo_estado_periodo(r,serie['agrupamento'],serie['inicio'],serie['fim'],date.today()) for r in linhas}
        self.grafico.definir(linhas[-36:],serie['agrupamento'],estados)
        visiveis={estados[r['inicio']] for r in linhas[-36:]}
        nota=('Últimos 36 períodos · ' if len(linhas)>36 else '')+('Lacunas omitidas.' if self.combo_exibicao.currentIndex()==0 else 'Ausência não equivale a zero medido.')
        if 'Em curso' in visiveis:nota+=' · * Em andamento'
        if 'Parcial' in visiveis:nota+=' · † Intervalo parcial'
        self.grafico_nota.setText(nota)
        self.reg_info.setText(f'{len(linhas)} de {len(serie["linhas"])} períodos · {self.combo_grupo.currentText()}')
        atual_inicio=next((k for k,v in estados.items() if v=='Em curso'),None)
        self.tabela.setUpdatesEnabled(False)
        try:
            self.tabela.setRowCount(len(linhas))
            for i,r in enumerate(linhas):
                presente=r['tem_registro'];rotulo=_mes_pt(r['inicio'][:7]) if serie['agrupamento']=='mes' else r['rotulo']
                estado=estados[r['inicio']];registro='Registrado' if presente else 'Sem registro'
                if estado:registro+=' · '+estado.lower()
                vals=[rotulo]+[formatar_duracao(r[k]) if presente else '—' for k in ('liquido','liquido_baterias','liquido_manual','pausa')]+[str(r['baterias']) if presente else '—',registro]
                for j,v in enumerate(vals):
                    item=QTableWidgetItem(v)
                    if j>0:item.setTextAlignment(Qt.AlignCenter)
                    cor=('#adf9dd' if j in (1,6) else '#63cce4' if j==2 else '#f1d69b' if j==3 else '#94afc3' if j==4 else '#dcebf5') if presente else '#94afc3'
                    item.setForeground(QColor('#63cce4' if j==0 and r['inicio']==atual_inicio else cor))
                    if j==0:
                        item.setData(Qt.UserRole,r['inicio'])
                        if r['inicio']==atual_inicio:
                            f=item.font();f.setBold(True);item.setFont(f)
                    if j==1 and presente:f=item.font();f.setBold(True);item.setFont(f)
                    self.tabela.setItem(i,j,item)
        finally:self.tabela.setUpdatesEnabled(True)
        self.tabela.setFixedHeight(_tempo_altura_tabela(len(linhas),self.height()))

    def _limpar_tempo(self,msg):
        self._serie=None;self._resumo=None
        self.tabela.setRowCount(0);self.tabela.setFixedHeight(_tempo_altura_tabela(0,self.height()));self.grafico.definir([]);self.anel.definir(None)
        for barra in self._comp_barras:barra.setValue(0)
        for v in list(self._resumos.values())+list(self._sintese.values())+[self.comp_b,self.comp_bp,self.comp_m,self.comp_mp]:v.setText('—')
        self._subs['comparacao'].setText('Mês atual × anterior');self._resumos['comparacao'].setStyleSheet('color:#94afc3;');self.reg_info.clear();self.grafico_nota.clear();self.comp_nota.setText('Pausas não integram o tempo efetivo.');self.status.setText(msg)

    def atualizar(self,*_):
        try:
            hoje=date.today();perfil=self.concurso_id if self.combo_escopo.currentText()=='Perfil atual' else None
            origem=('todos','baterias','manual')[self.combo_origem.currentIndex()]
            resumo=consultar_resumo(self.caminho_banco,hoje=hoje,concurso_id=perfil,origem=origem)
            inicio,fim=self._intervalo(hoje,resumo['primeiro_registro'])
            grupo={'Dia':'dia','Semana':'semana','Mês':'mes','Ano':'ano'}[self.combo_grupo.currentText()]
            serie=consultar_serie(self.caminho_banco,inicio=inicio,fim=fim,agrupamento=grupo,concurso_id=perfil,origem=origem)
            self._serie=serie;self._resumo=resumo
            for k in ('semana','mes','ano','total','media_dia_ativo'):
                self._resumos[k].setText(formatar_duracao(resumo[k]) if resumo['primeiro_registro'] else '—')
            comp=formatar_variacao(resumo['mes'],resumo['mes_anterior']) if resumo['primeiro_registro'] else 'Sem registros'
            v=_valor_exibido(comp);self._resumos['comparacao'].setText(comp if v is not None else '—');self._subs['comparacao'].setText('Mês atual × anterior' if v is not None else comp);self._resumos['comparacao'].setStyleSheet('color:'+('#9aefd3' if v is not None and v>0 else '#f0b0a4' if v is not None and v<0 else '#94afc3')+';')
            valores=_tempo_composicao(serie);medido=bool(serie['dias_registrados']);self.anel.definir(valores if medido else None)
            for barra,seg in zip(self._comp_barras,valores[:2] if valores is not None and medido else (0,0)):
                barra.setValue(round(1000*seg/valores[2]) if valores is not None and medido and valores[2]>0 else 0)
            if valores is not None and medido:
                b,m,t=valores;self.comp_b.setText(formatar_duracao(b));self.comp_m.setText(formatar_duracao(m))
                self.comp_bp.setText(f'{b*100/t:.1f}% do total'.replace('.',',') if t else 'Total medido: zero');self.comp_mp.setText(f'{m*100/t:.1f}% do total'.replace('.',',') if t else 'Total medido: zero');self.comp_nota.setText('Pausas não integram o efetivo · totais calculados em segundos.')
            else:
                for lb in (self.comp_b,self.comp_m,self.comp_bp,self.comp_mp):lb.setText('—')
                self.comp_nota.setText('Sem registro no intervalo.' if not medido else 'Composição indisponível: totais de origem divergentes.')
            self._sintese['total'].setText(formatar_duracao(serie['total_segundos']) if medido else '—');self._sintese['dias'].setText(str(serie['dias_registrados']));self._sintese['baterias'].setText(str(serie['baterias_periodo']));self._sintese['primeiro'].setText(date.fromisoformat(serie['primeiro_registro']).strftime('%d/%m/%Y') if serie['primeiro_registro'] else '—')
            self.status.setText('*Contagem original por dia; uma bateria que atravessa dias pode aparecer mais de uma vez.' if serie['primeiro_registro'] else 'Sem tempo persistido no escopo. Registros anteriores à ativação não podem ser recuperados com precisão.')
            self._renderizar_serie()
        except (FonteTempoIndisponivel,ValueError,OSError) as erro:self._limpar_tempo(str(erro))
        except Exception:self._limpar_tempo('Falha na consulta. Confira a integridade do banco em um clone antes de tentar novamente.')


class JanelaHistoricoAcademicoV2(QDialog):
    def __init__(self, caminho_banco, concurso_id: int, nome_concurso: str, parent=None):
        super().__init__(parent)
        self.caminho_banco = caminho_banco
        self.concurso_id = concurso_id
        self.setWindowTitle('Histórico acadêmico completo — VighnaStudy')
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.setMinimumSize(830, 570)
        self.setWindowState(self.windowState() | Qt.WindowMaximized)
        tela = self.screen() or QApplication.primaryScreen()
        area = tela.availableGeometry() if tela else None
        self.resize(min(1240, max(830, area.width()-24)) if area else 1200,
                    min(680, max(570, area.height()-48)) if area else 680)
        self.setObjectName('historicoAcademicoV2')
        self.setStyleSheet('''
            QDialog#historicoAcademicoV2 { background: #071b2b; color: #e6f2fa; }
            QLabel { color: #dcebf5; }
            QFrame#historicoResumoCard { background: #0d293f;
                border: 1px solid #285875; border-radius: 9px; }
            QLabel#historicoNumero { font-size: 21px; font-weight: 700; color: #e7f7ff; }
            QLabel#historicoTitulo { font-size: 18px; font-weight: 700; color: #eef8ff; }
            QLabel#historicoAviso { color: #9fbccf; }
            QTableWidget { background: #0a2235; alternate-background-color: #102b41;
                color: #e6f2fa; gridline-color: #25445a; }
            QHeaderView::section { background: #11364f; color: #c9e8f7;
                border: 0; padding: 5px; }
            QPushButton { background: #155a7b; color: white;
                border-radius: 5px; padding: 5px 12px; }
            QComboBox, QDateEdit { background: #0e3048; color: #eff8ff;
                border: 1px solid #326680; padding: 4px; }

            QDialog#historicoAcademicoV2 { background: #091421; color: #e6f2fa; }
            QTabWidget#academicTabs::pane { border: 0; background: #091421; }
            QTabWidget#academicTabs > QTabBar::tab { background: #102536; color: #a2bdce;
                padding: 8px 24px; border: 1px solid #304b60; border-radius: 6px; margin-right: 4px; }
            QTabWidget#academicTabs > QTabBar::tab:selected { background: #183b4e; color: #e4f7ff;
                border-bottom: 2px solid #63cce4; }
            QWidget#academicGeneral { background: #091421; }
            QWidget#academicGeneral QLabel { color: #dcebf5; background: transparent; border: 0; }
            QWidget#academicGeneral QFrame[academicPanel="true"] { background: #102536;
                border: 1px solid #304b60; border-radius: 9px; }
            QWidget#academicGeneral QLabel#historicoNumero { font-size: 27px; font-weight: 700; color: #63cce4; }
            QWidget#academicGeneral QLabel#historicoTitulo { font-size: 22px; font-weight: 700; color: #eef8ff; }
            QWidget#academicGeneral QLabel#academicSection { font-size: 15px; font-weight: 700; color: #e4f1f8; }
            QWidget#academicGeneral QLabel#historicoAviso { color: #a3bdce; font-size: 11px; }
            QWidget#academicGeneral QLabel#academicProfile { background: #163648; border: 1px solid #34586c;
                border-radius: 6px; padding: 6px 10px; color: #b9dce9; }
            QWidget#academicGeneral QTableWidget { background: #0b1c2a; alternate-background-color: #102a3b;
                color: #e6f2fa; border: 1px solid #304b60; border-radius: 5px; gridline-color: #25445a;
                selection-background-color: #174556; selection-color: #e4f7ff; }
            QWidget#academicGeneral QHeaderView::section { background: #17394d; color: #c9e8f7;
                border: 0; padding: 4px; font-weight: 600; }
            QWidget#academicGeneral QPushButton { background: #163b50; color: #e8f6ff;
                border: 1px solid #345b71; border-radius: 6px; padding: 5px 12px; }
            QWidget#academicGeneral QPushButton:hover { background: #20536b; }
            QWidget#academicGeneral QPushButton#academicConsultar { background: #176780; border-color: #63cce4; font-weight: 700; }
            QWidget#academicGeneral QComboBox, QWidget#academicGeneral QDateEdit { background: #0e2536; color: #eff8ff;
                border: 1px solid #34586c; border-radius: 5px; padding: 4px 8px; }
            QFrame#academicNav { background: #102536; border: 1px solid #304b60; border-radius: 7px; }
            QPushButton#academicNavButton { background: transparent; border: 0; border-radius: 4px; color: #a3bfce; padding: 2px 8px; }
            QPushButton#academicNavButton:checked { background: #18394b; color: #e5f1f8; }
            QPushButton#academicNavButton:hover { background: #17394b; }
            QPushButton#academicNavButton:focus { color: #ffffff; }
            QComboBox#academicPeriodCombo { background: #0e2536; color: #eff8ff; border: 1px solid #34586c; border-radius: 5px; padding: 4px 22px 4px 8px; }
            QComboBox#academicPeriodCombo::drop-down { border: 0; width: 22px; background: #163648; subcontrol-origin: padding; subcontrol-position: top right; }
            QComboBox#academicPeriodCombo::down-arrow { image: none; width: 0; height: 0; }
            QComboBox#academicPeriodCombo QAbstractItemView { background: #102536; color: #dcebf5; selection-background-color: #1a4a5d; border: 0; outline: 0; }
            QWidget#academicGeneral QProgressBar { background: #29495a; border: 0; border-radius: 3px; min-height: 6px; max-height: 6px; }
            QWidget#academicGeneral QProgressBar::chunk { background: #63cce4; border-radius: 3px; }
        ''')
        self._fontes_completas = []
        self._nav_buttons = []
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(12, 8, 12, 8)
        raiz.setSpacing(6)
        abas = QTabWidget(self)
        abas.setObjectName('academicTabs')
        abas.tabBar().hide()
        nav = QFrame(self); nav.setObjectName('academicNav')
        nav_lay = QHBoxLayout(nav); nav_lay.setContentsMargins(3, 3, 3, 3); nav_lay.setSpacing(4)
        grupo = QButtonGroup(self); grupo.setExclusive(True)
        for indice, texto in enumerate(('Histórico acadêmico', 'Tempo efetivo')):
            btn = _NavAcademico(texto, nav); btn.setObjectName('academicNavButton'); btn.setCheckable(True)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed); btn.setFixedHeight(30)
            btn.setIcon(_icone_nav(indice)); btn.setIconSize(QSize(18,18))
            btn.setAccessibleName(texto); grupo.addButton(btn, indice); nav_lay.addWidget(btn, 1)
            self._nav_buttons.append(btn)
        self._nav_buttons[0].setChecked(True)
        grupo.idClicked.connect(abas.setCurrentIndex)
        abas.currentChanged.connect(lambda i: self._nav_buttons[i].setChecked(True) if 0 <= i < len(self._nav_buttons) else None)
        raiz.addWidget(nav)
        raiz.addWidget(abas, 1)
        aba_geral = QWidget(abas)
        aba_geral.setObjectName('academicGeneral')
        layout_geral = QVBoxLayout(aba_geral)
        layout_geral.setContentsMargins(0, 4, 0, 0)
        layout_geral.setSpacing(6)
        scroll = QScrollArea(aba_geral)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        conteudo = QWidget(scroll)
        conteudo.setObjectName('academicGeneral')
        scroll.setWidget(conteudo)
        layout_geral.addWidget(scroll, 1)
        corpo = QVBoxLayout(conteudo)
        corpo.setContentsMargins(4, 3, 4, 3)
        corpo.setSpacing(6)

        def painel(margens=(11, 7, 11, 7)):
            card = QFrame(conteudo); card.setProperty('academicPanel', True)
            lay = QVBoxLayout(card); lay.setContentsMargins(*margens); lay.setSpacing(4)
            return card, lay

        cabecalho, cab = painel((11, 7, 11, 7))
        self._cab_layout = QBoxLayout(QBoxLayout.LeftToRight); self._cab_layout.setSpacing(12)
        texto_titulo = QVBoxLayout(); texto_titulo.setSpacing(2)
        titulo = QLabel('Histórico acadêmico'); titulo.setObjectName('historicoTitulo')
        texto_titulo.addWidget(titulo)
        self.informativo = QLabel('Desempenho e evolução do perfil'); self.informativo.setWordWrap(True)
        self.informativo.setObjectName('historicoAviso'); texto_titulo.addWidget(self.informativo)
        self._cab_layout.addLayout(texto_titulo, 1)
        filtro = QHBoxLayout(); filtro.setSpacing(6)
        filtro.addWidget(QLabel('Período'))
        self.combo = _PeriodoAcademico(); self.combo.addItems(list(PERIODOS_TELA)); self.combo.setCurrentText('30 dias')
        filtro.addWidget(self.combo)
        self.rotulo_inicio = QLabel('De'); filtro.addWidget(self.rotulo_inicio)
        self.inicio = QDateEdit(QDate.currentDate().addDays(-29)); self.inicio.setCalendarPopup(True); self.inicio.setDisplayFormat('dd/MM/yyyy')
        filtro.addWidget(self.inicio)
        self.rotulo_fim = QLabel('Até'); filtro.addWidget(self.rotulo_fim)
        self.fim = QDateEdit(QDate.currentDate()); self.fim.setCalendarPopup(True); self.fim.setDisplayFormat('dd/MM/yyyy')
        filtro.addWidget(self.fim)
        botao = QPushButton('Consultar'); botao.setObjectName('academicConsultar'); botao.setFixedHeight(36); botao.clicked.connect(self.atualizar)
        filtro.addWidget(botao)
        filtro.addStretch()
        self._cab_layout.addLayout(filtro)
        perfil_rotulo = QLabel(f'Perfil: {nome_concurso}'); perfil_rotulo.setTextFormat(Qt.PlainText)
        perfil_rotulo.setWordWrap(True); perfil_rotulo.setObjectName('academicProfile')
        self._cab_layout.addWidget(perfil_rotulo)
        cab.addLayout(self._cab_layout)
        corpo.addWidget(cabecalho)
        self.combo.currentTextChanged.connect(self._alterar_periodo)
        self._alterar_periodo(self.combo.currentText())

        resumo = QGridLayout(); resumo.setSpacing(7)
        self.indicadores = {}
        self._kpi_cards = {}; self._kpi_subs = {}; self._kpi_bars = {}
        for i, chave, nome in [
            (0, 'periodo', 'Acerto no período'),
            (1, 'acumulado', 'Acerto acumulado'),
            (2, 'variacao', 'Variação ante período anterior'),
            (3, 'respostas', 'Tentativas no período'),
        ]:
            card, lay = painel((11, 5, 11, 5))
            rot = QLabel(nome); rot.setWordWrap(True); rot.setObjectName('historicoAviso')
            val = QLabel('—'); val.setObjectName('historicoNumero')
            rot_lay = QHBoxLayout(); rot_lay.setSpacing(4)
            rot_lay.addWidget(rot, 1); rot_lay.addWidget(_IconeAcademicoM1(chave, card))
            lay.addLayout(rot_lay); lay.addWidget(val)
            self.indicadores[chave] = val; self._kpi_cards[chave] = card
            if chave in ('periodo', 'acumulado'):
                barra = _BarraAcademica(card); barra.setProperty('acumulado', chave == 'acumulado'); barra.setRange(0, 1000); barra.setTextVisible(False); barra.setFixedHeight(6)
                barra.setAccessibleName(nome); barra.hide(); lay.addWidget(barra); self._kpi_bars[chave] = barra
            sub = QLabel('—'); sub.setWordWrap(True); sub.setObjectName('historicoAviso'); lay.addWidget(sub); self._kpi_subs[chave] = sub
            resumo.addWidget(card, 0, i); resumo.setColumnStretch(i,1)
        corpo.addLayout(resumo)

        leitura, leitura_lay = painel((11, 4, 11, 4))
        linha_leitura = QHBoxLayout(); linha_leitura.setSpacing(9)
        linha_leitura.addWidget(_IconeAcademicoM1('variacao', leitura))
        leitura_textos = QBoxLayout(QBoxLayout.TopToBottom); leitura_textos.setSpacing(4); self._leitura_textos = leitura_textos
        self.titulo_leitura = QLabel('Leitura do período'); self.titulo_leitura.setObjectName('academicSection')
        leitura_textos.addWidget(self.titulo_leitura)
        self.leitura = QLabel('Aguardando consulta.'); self.leitura.setWordWrap(True)
        self.leitura.setObjectName('historicoAviso'); leitura_textos.addWidget(self.leitura, 1)
        linha_leitura.addLayout(leitura_textos, 1); leitura_lay.addLayout(linha_leitura)
        corpo.addWidget(leitura)

        def tabela_config(tabela):
            tabela.setAlternatingRowColors(True)
            tabela.setEditTriggers(QTableWidget.NoEditTriggers)
            tabela.setSelectionBehavior(QAbstractItemView.SelectRows)
            tabela.verticalHeader().setVisible(False)
            tabela.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
            tabela.verticalHeader().setDefaultSectionSize(28)
            tabela.horizontalHeader().setFixedHeight(28)
            tabela.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            tabela.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
            tabela.setShowGrid(False)
            tabela.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self._painel_duplo = QBoxLayout(QBoxLayout.LeftToRight); self._painel_duplo.setSpacing(7)
        fontes_card, fontes_lay = painel()
        fontes_titulo = QLabel('Fontes históricas · período × acumulado'); fontes_titulo.setObjectName('academicSection'); fontes_titulo.setWordWrap(True)
        fontes_lay.addWidget(fontes_titulo)
        self.tabela = QTableWidget(0, 4)
        self.tabela.setHorizontalHeaderLabels(['Indicador', 'Período', 'Acumulado', 'Escopo'])
        tabela_config(self.tabela)
        cab_tabela = self.tabela.horizontalHeader(); cab_tabela.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in (1, 2):
            cab_tabela.setSectionResizeMode(i, QHeaderView.Interactive); cab_tabela.resizeSection(i, 104)
        self.tabela.hideColumn(3)
        self.tabela.horizontalHeaderItem(0).setTextAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        self.tabela.verticalHeader().setDefaultSectionSize(44)
        self.tabela.setIconSize(QSize(22,22))
        self.tabela.setFixedHeight(_altura_tabela_academica(0,44,4))
        fontes_lay.addWidget(self.tabela)
        fontes_lay.addSpacing(4)
        fontes_lay.addStretch(1)
        fonte_info = QLabel('Indicadores do perfil ativo'); fonte_info.setObjectName('historicoAviso'); fontes_lay.addWidget(fonte_info)
        self.botao_fontes = QPushButton('Fontes complementares e escopos  ›'); self.botao_fontes.clicked.connect(self._mostrar_fontes)
        self.botao_fontes.setEnabled(False); self.botao_fontes.setFixedHeight(34); fontes_lay.addWidget(self.botao_fontes)
        self._painel_duplo.addWidget(fontes_card, 44)

        evolucao, evol_lay = painel()
        evol_titulo = QLabel('Evolução mensal · histórico completo'); evol_titulo.setObjectName('academicSection'); evol_titulo.setWordWrap(True)
        linha_evol = QHBoxLayout(); linha_evol.addWidget(evol_titulo,1)
        self.delta_mensal = QLabel(''); self.delta_mensal.setObjectName('academicSection'); linha_evol.addWidget(self.delta_mensal)
        evol_lay.addLayout(linha_evol)
        self.grafico = _GraficoAcademicoM1(conteudo); self.grafico.setMinimumHeight(126); self.grafico.setMaximumHeight(210)
        evol_lay.addWidget(self.grafico, 1)
        self.grafico_titulo = QLabel('Desempenho · até 6 meses recentes'); self.grafico_titulo.setWordWrap(True); self.grafico_titulo.setObjectName('historicoAviso')
        evol_lay.addWidget(self.grafico_titulo)
        self.mensal = QTableWidget(0, 4)
        self.mensal.setHorizontalHeaderLabels(['Mês', 'Respondidas', 'Acertos', 'Desempenho'])
        tabela_config(self.mensal); self.mensal.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.mensal.setItemDelegateForColumn(3, _DesempenhoMensalDelegate(self.mensal))
        self.mensal.setFixedHeight(_altura_tabela_academica(0,28,4)); evol_lay.addWidget(self.mensal)
        self._painel_duplo.addWidget(evolucao, 56)
        corpo.addLayout(self._painel_duplo, 1)

        metodo, metodo_lay = painel((11, 6, 11, 6))
        metodo_row = QHBoxLayout(); metodo_titulo = QLabel('Observações metodológicas e critérios de contabilização'); metodo_titulo.setWordWrap(True); metodo_titulo.setObjectName('historicoAviso')
        metodo_row.addWidget(_IconeAcademicoM1('acumulado', metodo)); metodo_row.addWidget(metodo_titulo, 1)
        self.botao_metodo = QPushButton('Consultar detalhes  ›'); self.botao_metodo.clicked.connect(self._mostrar_metodo); self.botao_metodo.setEnabled(False)
        self.botao_metodo.setFixedHeight(30); metodo_row.addWidget(self.botao_metodo, 0, Qt.AlignVCenter); metodo_lay.addLayout(metodo_row)
        self.aviso = QLabel('', metodo); self.aviso.setTextFormat(Qt.PlainText); self.aviso.hide()
        corpo.addWidget(metodo)
        rodape = QHBoxLayout(); rodape.setContentsMargins(4, 0, 4, 0)
        self.status = QLabel(''); self.status.setWordWrap(True); self.status.setObjectName('historicoAviso')
        rodape.addWidget(self.status, 1)
        fechar = QPushButton('Fechar'); fechar.setFixedHeight(34); fechar.clicked.connect(self.accept)
        rodape.addWidget(fechar)
        layout_geral.addLayout(rodape)
        abas.addTab(aba_geral, 'Histórico acadêmico geral')
        self.painel_tempo_efetivo = _PainelTempoAcademicoM4(
            self.caminho_banco, concurso_id=self.concurso_id,
            modo='historico', parent=abas,
        )
        abas.addTab(self.painel_tempo_efetivo, 'Tempo efetivo (dias, semanas e meses)')
        abas.tabBar().hide()
        abas.currentChanged.connect(
            lambda indice: self.painel_tempo_efetivo.atualizar()
            if indice == 1 else None
        )
        # Filtros modificados invalidam visualmente a consulta anterior.
        # Evita apresentar resultados de 30 dias com o seletor em 365 dias.
        self.inicio.dateChanged.connect(self._alteracao_data)
        self.fim.dateChanged.connect(self._alteracao_data)
        # Carrega após a janela ficar visível (sem acessar banco durante criação).
        from PySide6.QtCore import QTimer
        QApplication.instance().installEventFilter(self)
        self.finished.connect(lambda _: QApplication.instance().removeEventFilter(self))
        self._ajustar_layout()
        QTimer.singleShot(0, self.atualizar)

    def eventFilter(self, watched, evento):
        if self.isVisible() and evento.type() == QEvent.ToolTip and isinstance(watched, QWidget) and (watched is self or self.isAncestorOf(watched)):
            QToolTip.hideText(); evento.accept(); return True
        return super().eventFilter(watched, evento)

    def resizeEvent(self, evento):
        super().resizeEvent(evento)
        self._ajustar_layout()

    def _ajustar_layout(self):
        if not hasattr(self, '_painel_duplo'):
            return
        larga = self.width() >= 1080
        self._painel_duplo.setDirection(QBoxLayout.LeftToRight if larga else QBoxLayout.TopToBottom)
        self._leitura_textos.setDirection(QBoxLayout.LeftToRight if larga else QBoxLayout.TopToBottom)
        personalizado = self.combo.currentText() == 'Personalizado'
        # Datas personalizadas usam segunda faixa em larguras intermediárias.
        self._cab_layout.setDirection(QBoxLayout.LeftToRight if self.width() >= (1320 if personalizado else 1080) else QBoxLayout.TopToBottom)

    def _ajustar_alturas_tabelas(self):
        self.tabela.setFixedHeight(_altura_tabela_academica(self.tabela.rowCount(),44,4))
        self.mensal.setFixedHeight(_altura_tabela_academica(self.mensal.rowCount(),28,4))

    def _mostrar_fontes(self):
        janela = QDialog(self); janela.setObjectName('academicGeneral'); janela.setWindowTitle('Fontes históricas · todos os indicadores e escopos')
        janela.resize(970, 420); lay = QVBoxLayout(janela)
        tab = QTableWidget(len(self._fontes_completas), 4, janela)
        tab.setHorizontalHeaderLabels(['Indicador','Período','Acumulado','Escopo']); tab.verticalHeader().hide()
        tab.setAlternatingRowColors(True); tab.setEditTriggers(QTableWidget.NoEditTriggers)
        cab = tab.horizontalHeader(); cab.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in (1,2,3): cab.setSectionResizeMode(i,QHeaderView.ResizeToContents)
        for row, linha in enumerate(self._fontes_completas):
            for col, campo in enumerate(linha): tab.setItem(row,col,QTableWidgetItem(campo))
        lay.addWidget(tab,1); btn = QPushButton('Fechar',janela); btn.clicked.connect(janela.accept); lay.addWidget(btn,0,Qt.AlignRight)
        janela.exec()

    def _mostrar_metodo(self):
        janela = QDialog(self); janela.setObjectName('academicGeneral'); janela.setWindowTitle('Observações metodológicas')
        janela.resize(640, 220); lay = QVBoxLayout(janela)
        texto = QLabel(self.aviso.text() or 'Nenhuma observação disponível.', janela); texto.setTextFormat(Qt.PlainText); texto.setWordWrap(True)
        lay.addWidget(texto,1); btn = QPushButton('Fechar',janela); btn.clicked.connect(janela.accept); lay.addWidget(btn,0,Qt.AlignRight)
        janela.exec()

    def _limpar_resultados(self):
        """Nunca manter indicadores de um filtro anterior na tela."""
        for item in self.indicadores.values():
            item.setText('—')
            item.setStyleSheet('')
        self.leitura.setText('Aguardando consulta.'); self.titulo_leitura.setText('Leitura do período'); self.titulo_leitura.setStyleSheet('')
        for sub in self._kpi_subs.values(): sub.setText('—')
        for barra in self._kpi_bars.values(): barra.hide()
        self._kpi_cards['variacao'].setStyleSheet('')
        self._fontes_completas = []; self.botao_fontes.setEnabled(False); self.botao_metodo.setEnabled(False)
        self.grafico.definir_meses([])
        self.delta_mensal.clear(); self.delta_mensal.setStyleSheet(''); self.grafico_titulo.setText('Desempenho · até 6 meses recentes')
        self.tabela.setRowCount(0)
        self.mensal.setRowCount(0)
        self._ajustar_alturas_tabelas()
        self.aviso.setText('')

    def _marcar_consulta_pendente(self, *_):
        if not hasattr(self, 'status'):
            return  # O layout ainda pode estar em construção.
        self._limpar_resultados()
        self.status.setText('Período alterado. Clique em Consultar para atualizar.')

    def _alteracao_data(self, *_):
        """Datas ocultas nao invalidam uma consulta de janela fixa."""
        if self.combo.currentText() == 'Personalizado':
            self._marcar_consulta_pendente()

    @staticmethod
    def _preparar_exibicao(dados, *, escolha=None, concurso_id=None):
        """Confere e formata todo o retorno ANTES de alterar qualquer widget.

        Uma consulta parcialmente compativel nao pode deixar indicadores
        atualizados e tabelas antigas, ou mostrar um subconjunto enganoso.
        """
        validar_exibicao_historica(dados, escolha=escolha, concurso_id=concurso_id)
        modelo = dados['modelo']
        tent = modelo['indicadores_do_perfil']['tentativas']
        indicadores = {
            'periodo': percentual(tent['taxa_periodo_pct']),
            'acumulado': percentual(tent['taxa_acumulada_pct']),
            'variacao': pontos_percentuais(tent['variacao_pp']),
            'respostas': numero(tent['periodo']),
        }
        fontes = linhas_fontes(modelo)
        if not isinstance(fontes, (tuple, list)):
            raise TypeError('Indicadores das fontes invalidos')
        fontes = [tuple(str(c) for c in linha) for linha in fontes]
        if any(len(linha) != 4 for linha in fontes):
            raise ValueError('Numero de colunas das fontes invalido')
        meses = dados['meses']
        if not isinstance(meses, (tuple, list)):
            raise TypeError('Serie mensal invalida')
        mensal = [(
            str(item['mes']), numero(item['respondidas']),
            numero(item['acertos']), percentual(item['desempenho']),
        ) for item in meses]
        avisos = modelo.get('avisos') or []
        if not isinstance(avisos, (tuple, list)):
            raise TypeError('Avisos invalidos')
        return indicadores, fontes, mensal, '  •  '.join(str(x) for x in avisos[:3])

    def _alterar_periodo(self, texto):
        livre = texto == 'Personalizado'
        for widget in (self.inicio, self.fim, self.rotulo_inicio, self.rotulo_fim):
            widget.setVisible(livre)
        self._marcar_consulta_pendente()
        self._ajustar_layout()

    def atualizar(self):
        escolha = self.combo.currentText()
        a = self.inicio.date().toString('yyyy-MM-dd') if escolha == 'Personalizado' else None
        b = self.fim.date().toString('yyyy-MM-dd') if escolha == 'Personalizado' else None
        self._limpar_resultados()
        if escolha == 'Personalizado' and (a > b or b > date.today().isoformat()):
            self.leitura.setText('Período inválido. Verifique as datas.')
            self.status.setText('Período inválido. Verifique as datas.')
            return
        self.status.setText('Consultando histórico…')
        try:
            dados = consultar_historico_v2(
                self.caminho_banco, self.concurso_id, escolha,
                data_inicio=a, data_fim=b,
            )
            indicadores, linhas, mensal, avisos = self._preparar_exibicao(dados, escolha=escolha, concurso_id=self.concurso_id)
        except Exception:
            # Nunca exibir detalhes de SQLite/caminhos locais ao usuario.
            self.aviso.setText(
                'Nao foi possivel apresentar os dados. Verifique o diagnostico '
                'de integridade no clone antes de tentar novamente.'
            )
            self.botao_metodo.setEnabled(True)
            self.leitura.setText('Histórico indisponível. Consulta não realizada.')
            self.status.setText('Histórico indisponível. Consulta não realizada.')
            return

        self.tabela.setUpdatesEnabled(False)
        self.mensal.setUpdatesEnabled(False)
        try:
            for chave, valor in indicadores.items():
                self.indicadores[chave].setText(_variacao_formatada(valor) if chave == 'variacao' else valor)
            variacao = _valor_exibido(indicadores['variacao'])
            if variacao is not None:
                cor = '#9aefd3' if variacao > 0 else '#f0b0a4' if variacao < 0 else '#a3bdce'
                fundo = '#155246' if variacao > 0 else '#402a31' if variacao < 0 else '#102536'
                borda = '#348c76' if variacao > 0 else '#925e65' if variacao < 0 else '#304b60'
                self.indicadores['variacao'].setStyleSheet('QLabel#historicoNumero { color: '+cor+'; }')
                self._kpi_cards['variacao'].setStyleSheet('QFrame[academicPanel="true"] { background: '+fundo+'; border: 1px solid '+borda+'; border-radius: 9px; }')
                self.titulo_leitura.setStyleSheet('QLabel#academicSection { color: '+cor+'; }')
            titulo, detalhe = _leitura_periodo(indicadores)
            self.titulo_leitura.setText(titulo); self.leitura.setText(detalhe)
            periodo = _valor_exibido(indicadores['periodo']); acumulado = _valor_exibido(indicadores['acumulado'])
            for chave, valor in (('periodo',periodo),('acumulado',acumulado)):
                if valor is not None and 0 <= valor <= 100:
                    self._kpi_bars[chave].setValue(round(valor*10)); self._kpi_bars[chave].show()
            if periodo is not None and acumulado is not None:
                d = round(periodo-acumulado,1)
                self._kpi_subs['periodo'].setText((f'{abs(d):.1f}'.replace('.',',')+' p.p. '+('acima' if d > 0 else 'abaixo')+' do acumulado') if d else 'Igual ao acumulado (valores exibidos)')
            else:
                self._kpi_subs['periodo'].setText('Período selecionado')
            self._kpi_subs['acumulado'].setText('Histórico completo do perfil')
            self._kpi_subs['variacao'].setText('Em relação ao período anterior' if variacao is not None else str(indicadores['variacao']))
            if variacao is None:
                self.indicadores['variacao'].setText('—')
                self.indicadores['variacao'].setStyleSheet('QLabel#historicoNumero { color: #94afc3; }')
                self._kpi_cards['variacao'].setStyleSheet('')
                self.titulo_leitura.setStyleSheet('')
            principais = _fontes_principais(linhas)
            total = next((l[2] for l in principais if l[0].strip().casefold() == 'tentativas respondidas'), '—')
            self._kpi_subs['respostas'].setText(total + ' acumuladas' if total != '—' else 'Histórico do perfil')
            self.grafico.definir_meses(mensal)
            delta = _variacao_mensal(mensal)
            if delta is not None:
                self.delta_mensal.setText(_variacao_formatada(str(delta)) + ' · no gráfico')
                self.delta_mensal.setStyleSheet('QLabel#academicSection { color: '+('#9aefd3' if delta > 0 else '#f0b0a4' if delta < 0 else '#a3bdce')+'; }')
            self.grafico_titulo.setText('Desempenho · até 6 meses recentes' + (' · variação entre primeiro e último exibidos' if delta is not None else '') + (' · mês atual em andamento' if any(l[0] == date.today().strftime('%Y-%m') for l in mensal) else '') + (' · jade: melhor histórico' if mensal else ''))
            self._fontes_completas = list(linhas); self.botao_fontes.setEnabled(bool(linhas))
            self.tabela.setRowCount(len(principais))
            for row, dados_linha in enumerate(principais):
                for col, campo in enumerate(dados_linha):
                    item = QTableWidgetItem(campo)
                    if col in (1, 2): item.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
                    if col == 1:
                        item.setForeground(QColor('#63cce4')); fonte = item.font(); fonte.setBold(True); fonte.setPixelSize(14); item.setFont(fonte)
                    if col == 0: item.setIcon(_icone_fonte_academica(campo))
                    self.tabela.setItem(row, col, item)
            self.mensal.setRowCount(len(mensal))
            taxas = [_valor_exibido(linha[3]) for linha in mensal]
            melhor = max((v for v in taxas if v is not None and 0 <= v <= 100), default=None)
            mes_atual = date.today().strftime('%Y-%m')
            for row, dados_linha in enumerate(mensal):
                for col, campo in enumerate(dados_linha):
                    item = QTableWidgetItem(campo)
                    if col in (1, 2, 3): item.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
                    if col == 3 and melhor is not None and taxas[row] == melhor:
                        item.setForeground(QColor('#9aefd3'))
                        fonte = item.font(); fonte.setBold(True); item.setFont(fonte)
                    if col == 0:
                        item.setText(_mes_pt(campo) + (' · atual' if campo == mes_atual else ''))
                        item.setData(Qt.UserRole, campo)
                    if col == 0 and dados_linha[0] == mes_atual:
                        item.setForeground(QColor('#63cce4'))
                        fonte = item.font(); fonte.setBold(True); item.setFont(fonte)
                    self.mensal.setItem(row, col, item)
            self._ajustar_alturas_tabelas()
            self.aviso.setText(avisos); self.botao_metodo.setEnabled(bool(avisos))
        except Exception:
            self._limpar_resultados()
            self.leitura.setText('Histórico indisponível. Falha ao apresentar resultados.')
            self.status.setText('Histórico indisponível. Falha ao apresentar resultados.')
            return
        finally:
            self.tabela.setUpdatesEnabled(True)
            self.mensal.setUpdatesEnabled(True)
        self.status.setText('Somente leitura · Sem expiração aplicada pelo módulo analítico')

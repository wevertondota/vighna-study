"""Premium native session menus. No acquisition or academic state."""
from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QColor, QIcon, QPixmap, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QLabel, QMenu, QWidgetAction

PALETTES = {
    "futurista": ("#102331", "#355363", "#E5EDF3", "#8BA7B5", "#244553", "#A8E5E9", "#526976"),
    "escuro": ("#1A2632", "#435B6A", "#EDF2F6", "#9DB2C0", "#314858", "#A9DDE8", "#657783"),
    "claro": ("#F9FCFD", "#C0D3DC", "#243D4B", "#526F7E", "#E1EFF3", "#17697C", "#91A2AC"),
}

def _icon(name, color):
    pix = QPixmap(36, 36)
    pix.setDevicePixelRatio(2.0)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(color), 1.45, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    def line(x1,y1,x2,y2):
        p.drawLine(QPointF(x1,y1),QPointF(x2,y2))
    def path(*points):
        p.drawPolyline(QPolygonF([QPointF(x,y) for x,y in points]))
    def rect(x,y,w,h,r=1.5):
        p.drawRoundedRect(QRectF(x,y,w,h),r,r)
    def circle(x,y,r):
        p.drawEllipse(QPointF(x,y),r,r)
    if name == "home":
        path((2,8),(9,2),(16,8)); path((4,7),(4,16),(14,16),(14,7)); rect(7,11,4,5,0)
    elif name == "edit":
        path((3,12),(12,3),(15,6),(6,15),(2,16),(3,12)); line(10,5,13,8)
    elif name == "bookmark":
        path((5,3),(13,3),(13,16),(9,13),(5,16),(5,3))
    elif name == "book":
        path((9,5),(4,3),(2,3),(2,14),(6,14),(9,16),(12,14),(16,14),(16,3),(14,3),(9,5),(9,16))
    elif name == "navigation":
        path((3,4),(14,4),(14,7)); path((11,1),(14,4),(11,7)); path((15,14),(4,14),(4,11)); path((7,11),(4,14),(7,17))
    elif name == "star":
        path((9,2),(11,6),(16,7),(12,11),(13,16),(9,13),(5,16),(6,11),(2,7),(7,6),(9,2))
    elif name == "sound":
        path((2,7),(5,7),(9,3),(9,15),(5,11),(2,11),(2,7))
        p.drawArc(QRectF(7,5,7,8),-70*16,140*16); p.drawArc(QRectF(6,2,12,14),-70*16,140*16)
    elif name == "shield":
        path((9,2),(15,5),(15,10),(13,13),(9,16),(5,13),(3,10),(3,5),(9,2)); path((6,9),(8,11),(12,7))
    elif name == "type":
        line(3,4,15,4); line(9,4,9,15); line(6,15,12,15); line(3,4,3,6); line(15,4,15,6)
    elif name == "settings":
        line(2,5,16,5); line(2,9,16,9); line(2,13,16,13)
        for x,y in ((6,5),(12,9),(7,13)):
            p.setBrush(QColor(color)); circle(x,y,1.6); p.setBrush(Qt.NoBrush)
    p.end()
    return QIcon(pix)


def _heading(menu, before, label, muted):
    action=QWidgetAction(menu)
    widget=QLabel(label)
    widget.setAccessibleName(label)
    widget.setAttribute(Qt.WA_TransparentForMouseEvents,True)
    widget.setStyleSheet(f"QLabel {{color:{muted};font-size:10px;font-weight:700;"
                         "padding:6px 10px 3px 12px;background:transparent;border:0;}")
    action.setDefaultWidget(widget)
    action.setEnabled(False)
    if before is None:
        menu.addAction(action)
    else:
        menu.insertAction(before, action)
    return action, widget


def _all_menus(menu):
    # The original grouped and intensity menus are all QObject descendants
    # of root. Keep their native QAction associations untouched.
    return [menu, *menu.findChildren(QMenu)]


def apply_menu_style(solver, theme):
    """Only native QMenus in the options tree; no change to actions or signals."""
    bg,border,text,muted,hover,accent,disabled=PALETTES.get(theme,PALETTES["claro"])
    root=solver.menu_opcoes_topo
    reading=solver.menu_b39_leitura
    if not hasattr(solver,"_m1r2_menu_headings"):
        solver._m1r2_menu_headings=[]
        heads=(
            (root, solver.acao_menu_dashboard, "AÇÕES DA SESSÃO"),
            (root, solver.menu_b39_leitura.menuAction(), "PERSONALIZAÇÃO"),
            (reading, solver.acao_menu_tipografia_m1, "TEXTO E CONFORTO"),
            (reading, solver.acao_menu_halo_b15, "GUIAS DE LEITURA"),
        )
        for menu,before,label in heads:
            solver._m1r2_menu_headings.append(_heading(menu,before,label,muted))
        # Retain full behavior; only concise label and explicit explanatory tooltip.
        solver.acao_menu_bateria_m1_mineral.setText("Visual mineral")
        solver.acao_menu_bateria_m1_mineral.setToolTip("Desmarque para restaurar o visual cinematográfico.")
        solver.acao_menu_tipografia_m1.setToolTip("Fonte, tamanho e espaçamento dos textos da bateria.")
    # Restyle headings in new theme without recreating them.
    for _,widget in solver._m1r2_menu_headings:
        widget.setStyleSheet(f"QLabel {{color:{muted};font-size:10px;font-weight:700;"
                             "padding:6px 10px 3px 12px;background:transparent;border:0;}")
    # Real native QAction indicators and submenu arrows remain supplied by Qt.
    qss=f"""
        QMenu {{ background-color:{bg}; color:{text}; border:1px solid {border};
                 border-radius:8px; padding:5px; font-size:13px; }}
        QMenu::item {{ background:transparent; padding:7px 29px 7px 29px;
                       margin:1px 2px; border-radius:5px; min-height:17px; }}
        QMenu::item:selected {{background:{hover}; color:{text};}}
        QMenu::item:disabled {{color:{disabled};}}
        QMenu::separator {{height:1px;background:{border};margin:5px 9px;}}
        QMenu::icon {{left:7px;}}
        QMenu::indicator {{width:15px;height:15px;left:7px;}}
        QMenu::indicator:unchecked {{border:1px solid {muted};border-radius:3px;background:transparent;}}
        QMenu::right-arrow {{width:9px;height:9px;right:7px;}}
    """
    for menu in _all_menus(root):
        menu.setStyleSheet(qss)
        menu.setToolTipsVisible(True)
    root.setMinimumWidth(232)
    reading.setMinimumWidth(288)
    icons=(
        (solver.acao_menu_dashboard,"home"),
        (solver.acao_menu_editar_alternativas,"edit"),
        (solver.menu_b39_leitura.menuAction(),"book"),
        (solver.menu_b39_animacoes.menuAction(),"navigation"),
        (solver.menu_b39_constelacao.menuAction(),"star"),
        (solver.menu_b39_sons.menuAction(),"sound"),
        (solver.menu_b39_brasao.menuAction(),"shield"),
        (solver.acao_menu_tipografia_m1,"type"),
        (solver.acao_menu_ajustes_b17,"settings"),
        (solver.acao_menu_ajustar_som_b26r2,"settings"),
    )
    for action,name in icons:
        action.setIcon(_icon(name,accent))
        action.setIconVisibleInMenu(True)

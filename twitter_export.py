"""
twitter_export.py - Exporta cualquier figura Plotly de la app como PNG "Twitter friendly".

Aplica el mismo estilo que los gráficos del repo Sarasa (github.com/mau1878/Sarasa): tema Taurus oscuro
(fondo #05050f / ejes #0f0f1a), tipografía Saira Semi Condensed, leyenda horizontal arriba a la derecha,
marca de agua diagonal "MTaurus - X: @mtaurus_ok" y exportación a alta resolución con kaleido.

Uso desde app.py:
    import twitter_export as tw
    tw.reset(st)                         # al inicio de cada corrida del script
    tw.sidebar_controls(st.sidebar)      # selector de formato y tema (opcional)
    tw.export_ui(st, fig, subtitulo, fuente)   # debajo de cada st.plotly_chart

La imagen se genera SOLO cuando se aprieta el botón (renderizar un PNG tarda ~1-3 s; hacerlo para cada
gráfico en cada rerun volvería lenta la app).

Requisitos: plotly>=6.1, kaleido>=1.0 y un Chrome/Chromium instalado (en Streamlit Cloud: packages.txt con
"chromium"). Las fuentes están en ./fonts; en Linux se copian solas a ~/.local/share/fonts para que kaleido las vea.
En Windows/macOS conviene instalar una vez los .ttf de Saira Semi Condensed (doble clic > Instalar).
"""
import copy
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from datetime import date
from pathlib import Path

FONT_DIR = Path(__file__).resolve().parent / "fonts"
FONT_FAMILY = '"Saira Semi Condensed", "Saira SemiCondensed", sans-serif'
HANDLE = "MTaurus - X: @mtaurus_ok"
FUENTE_REM = "Fuente: REM (BCRA); resultados: BCRA e INDEC. Elaboración propia"
FUENTE_MACRO = "Fuente: BCRA, INDEC, FRED y otras fuentes públicas. Elaboración propia"

# nombre -> (ancho, alto) en px lógicos; se exporta con scale=2
FORMATOS = {
    "16:9 horizontal (1600×900)": (1600, 900),
    "1:1 cuadrado (1200×1200)": (1200, 1200),
    "4:5 vertical (1200×1500)": (1200, 1500),
}
SCALE = 2

# Temas: "Taurus oscuro" es el de Sarasa (mtaurus_style.py / ratio_plot.py).
TEMAS = {
    "Taurus oscuro (Sarasa)": dict(
        template="plotly_dark", paper="#05050f", plot="#0f0f1a", text="#e0e0ff", tick="#d0d0ff",
        muted="rgba(190,190,230,0.75)", grid="rgba(120,120,140,0.28)", line="rgba(180,180,200,0.35)",
        legend_bg="rgba(35,35,55,0.65)", legend_border="rgba(90,90,130,0.45)",
        watermark="rgba(140,140,180,0.14)"),
    "Claro": dict(
        template="plotly_white", paper="#f6f6fb", plot="#ffffff", text="#1a1a2e", tick="#2b2b45",
        muted="rgba(60,60,90,0.70)", grid="rgba(60,60,90,0.16)", line="rgba(60,60,90,0.35)",
        legend_bg="rgba(255,255,255,0.80)", legend_border="rgba(60,60,90,0.25)",
        watermark="rgba(60,60,90,0.10)"),
}
DEFAULT_FORMATO, DEFAULT_TEMA = next(iter(FORMATOS)), next(iter(TEMAS))

_fonts_ready = False


def fonts_available():
    """True si la carpeta ./fonts trae los TTF de Saira (si falta, el PNG sale con una fuente genérica)."""
    return bool(list(FONT_DIR.glob("SairaSemiCondensed-*.ttf")))


def _copy_fonts():
    """Copia los TTF a ~/.local/share/fonts (y refresca la caché si hay fc-cache)."""
    dest = Path.home() / ".local" / "share" / "fonts" / "mtaurus"
    dest.mkdir(parents=True, exist_ok=True)
    copied = False
    for p in sorted(FONT_DIR.glob("SairaSemiCondensed-*.ttf")):
        target = dest / p.name
        if not target.exists():
            shutil.copy2(p, target)
            copied = True
    if copied and shutil.which("fc-cache"):
        subprocess.run(["fc-cache", "-f", str(dest)], check=False, capture_output=True, timeout=60)


def _fontconfig_env():
    """Plan B que no depende de HOME ni de fc-cache: un fonts.conf propio que suma ./fonts a las fuentes del
    sistema, apuntado con FONTCONFIG_FILE (Chrome/kaleido lo hereda al arrancar)."""
    if os.environ.get("FONTCONFIG_FILE"):
        return
    base = next((c for c in ("/etc/fonts/fonts.conf", "/usr/local/etc/fonts/fonts.conf") if Path(c).exists()), None)
    cache = Path(tempfile.gettempdir()) / "mtaurus-fontconfig-cache"
    cache.mkdir(parents=True, exist_ok=True)
    conf = Path(tempfile.gettempdir()) / "mtaurus-fonts.conf"
    conf.write_text(
        '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig>'
        + (f"<include ignore_missing=\"yes\">{base}</include>" if base else "")
        + f"<dir>{FONT_DIR}</dir><cachedir>{cache}</cachedir></fontconfig>", encoding="utf-8")
    os.environ["FONTCONFIG_FILE"] = str(conf)


def install_system_fonts():
    """Linux: deja las fuentes visibles para kaleido/Chrome. Hay que correrlo ANTES de la primera exportación."""
    global _fonts_ready
    if _fonts_ready:
        return
    _fonts_ready = True
    if not sys.platform.startswith("linux") or not fonts_available():
        return
    for step in (_copy_fonts, _fontconfig_env):
        try:
            step()
        except Exception:
            pass


def twitter_fig(fig, subtitulo="", fuente=FUENTE_REM, formato=DEFAULT_FORMATO, tema=DEFAULT_TEMA):
    """Devuelve una COPIA de `fig` con el estilo Sarasa y las medidas del formato elegido."""
    th = TEMAS[tema]
    w, h = FORMATOS[formato]
    f = copy.deepcopy(fig)

    # --- título descriptivo (el de la figura) + subtítulo con variable / unidad / período
    title = re.sub(r"<br\s*/?>", " ", (f.layout.title.text or "")).strip()
    tsize = 38 if w >= 1500 else 32
    ssize = 22 if w >= 1500 else 20
    lines = textwrap.wrap(title, max(20, int((w - 100) / (tsize * 0.47)))) or [""]
    sub_lines = textwrap.wrap(subtitulo, max(20, int((w - 100) / (ssize * 0.47)))) if subtitulo else []
    head = "<b>" + "<br>".join(lines) + "</b>"
    if sub_lines:
        head += f"<br><span style='font-size:{ssize}px;color:{th['muted']}'>" + "<br>".join(sub_lines) + "</span>"
    top = int(30 + len(lines) * tsize * 1.3 + len(sub_lines) * ssize * 1.35 + 66)  # 66 px para la leyenda

    f.update_layout(
        template=th["template"], width=w, height=h, autosize=False,
        paper_bgcolor=th["paper"], plot_bgcolor=th["plot"],
        font=dict(family=FONT_FAMILY, size=22, color=th["text"]),
        title=dict(text=None),   # el título va como anotación (Plotly ancla mal los títulos multilínea)
        margin=dict(l=100, r=50, t=top, b=130),   # ver ml/mr/mb más abajo
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1, title=dict(text=""),
                    bgcolor=th["legend_bg"], bordercolor=th["legend_border"], borderwidth=1,
                    font=dict(size=20, color=th["text"])),
    )
    f.update_xaxes(gridcolor=th["grid"], linecolor=th["line"], tickcolor=th["line"],
                   tickfont=dict(size=20, color=th["tick"]), title_font=dict(size=22, color=th["tick"]))
    f.update_yaxes(gridcolor=th["grid"], zerolinecolor=th["line"],
                   tickfont=dict(size=20, color=th["tick"]), title_font=dict(size=22, color=th["tick"]))

    # --- trazos más gruesos y textos de anotaciones/celdas legibles en una pantalla de celular
    for tr in f.data:
        try:
            if tr.type == "scatter" and tr.line is not None and tr.line.width and tr.line.width > 0:
                tr.line.width = max(tr.line.width, 3.5)
            if tr.type == "heatmap" and getattr(tr, "texttemplate", None):
                tr.textfont = dict(size=18)
            if tr.type == "heatmap" and tr.colorbar is not None:
                tr.colorbar.tickfont = dict(size=18, color=th["tick"])
                if tr.colorbar.title is not None and tr.colorbar.title.text:
                    tr.colorbar.title.font = dict(size=20, color=th["tick"])
        except Exception:
            pass
    keep = []
    for a in f.layout.annotations:
        if (a.text or "").startswith("MTaurus"):      # marca de agua de la app: se reemplaza por la de Sarasa
            continue
        if a.font is not None and a.font.size is not None and a.font.size < 16:
            a.font.size = 16
        keep.append(a)
    f.layout.annotations = keep

    # --- marca de agua (como Sarasa), pie con la fuente y firma
    f.add_annotation(text=HANDLE, xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False,
                     font=dict(family=FONT_FAMILY, size=42, color=th["watermark"]), textangle=-30)
    ml, mr, mb = 100, 50, 130
    f.add_annotation(text=head, xref="paper", yref="paper", x=0, y=1, xanchor="left", yanchor="top", align="left",
                     xshift=-(ml - 14), yshift=top - 26, showarrow=False,
                     font=dict(family=FONT_FAMILY, size=tsize, color=th["text"]))   # mismos márgenes que arriba: las anotaciones no admiten xref="container"
    f.add_annotation(text=fuente, xref="paper", yref="paper", x=0, y=0, xanchor="left", yanchor="bottom",
                     xshift=-(ml - 12), yshift=-(mb - 18), showarrow=False,
                     font=dict(family=FONT_FAMILY, size=17, color=th["muted"]))
    f.add_annotation(text=f"<b>{HANDLE}</b>", xref="paper", yref="paper", x=1, y=0, xanchor="right", yanchor="bottom",
                     xshift=mr - 12, yshift=-(mb - 18), showarrow=False,
                     font=dict(family=FONT_FAMILY, size=19, color=th["tick"]))
    return f


def to_png(fig, subtitulo="", fuente=FUENTE_REM, formato=DEFAULT_FORMATO, tema=DEFAULT_TEMA):
    """PNG (bytes) a SCALE× resolución."""
    install_system_fonts()
    w, h = FORMATOS[formato]
    return twitter_fig(fig, subtitulo, fuente, formato, tema).to_image(format="png", width=w, height=h, scale=SCALE)


# ----------------------------------------------------------------------------------- Streamlit
def reset(st):
    """Llamar al inicio de cada corrida: numera los gráficos para dar claves estables a los widgets."""
    st.session_state["_tw_n"] = 0


def sidebar_controls(container):
    """Selector de formato y tema para todas las exportaciones (container = st.sidebar)."""
    container.markdown("##### Exportar para Twitter")
    container.selectbox("Formato de imagen", list(FORMATOS), key="tw_formato",
                        help="16:9 se ve completo en el timeline; 4:5 ocupa más pantalla en el celular.")
    container.selectbox("Estilo", list(TEMAS), key="tw_tema",
                        help="El oscuro replica el estilo de los gráficos del repo Sarasa.")


def _slug(text):
    s = re.sub(r"[^a-z0-9]+", "_", re.sub(r"<[^>]+>", "", text or "").lower().replace("á", "a").replace("é", "e")
               .replace("í", "i").replace("ó", "o").replace("ú", "u").replace("ñ", "n")).strip("_")
    return s[:60] or "grafico"


def export_ui(st, fig, subtitulo="", fuente=FUENTE_REM):
    """Expander con botón 'Preparar imagen' -> vista previa + descarga. Se coloca debajo de cada gráfico."""
    n = st.session_state.get("_tw_n", 0)
    st.session_state["_tw_n"] = n + 1
    key = f"tw_png_{n}"
    formato = st.session_state.get("tw_formato", DEFAULT_FORMATO)
    tema = st.session_state.get("tw_tema", DEFAULT_TEMA)
    title = (fig.layout.title.text or "") if fig.layout.title is not None else ""
    firma = (formato, tema, title, subtitulo)
    with st.expander("🐦 Exportar para Twitter"):
        if not fonts_available():
            st.warning("Falta la carpeta `fonts/` con Saira Semi Condensed: el PNG saldrá con una tipografía genérica. "
                       "Copiá `SairaSemiCondensed-*.ttf` desde el repo Sarasa.")
        if st.button("Preparar imagen", key=f"{key}_btn", help=f"{formato} · {tema}"):
            try:
                with st.spinner("Generando imagen…"):
                    st.session_state[key] = (firma, to_png(fig, subtitulo, fuente, formato, tema))
            except Exception as e:   # kaleido sin Chrome, etc.
                st.session_state.pop(key, None)
                st.error("No se pudo generar la imagen. Hace falta `kaleido>=1.0` y Chrome/Chromium instalado "
                         f"(en Streamlit Cloud: `packages.txt` con `chromium`). Detalle: {e}")
        saved = st.session_state.get(key)
        if saved and saved[0] == firma:
            st.image(saved[1], width="stretch")
            st.download_button("⬇️ Descargar PNG", saved[1], file_name=f"rem_{_slug(title)}_{date.today():%Y%m%d}.png",
                               mime="image/png", key=f"{key}_dl")
        elif saved:
            st.caption("Cambiaron los filtros o el formato: volvé a apretar «Preparar imagen».")

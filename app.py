"""
app.py - Streamlit: evolucion de las proyecciones del REM (BCRA) y desvio respecto de los resultados reales.
Lee data/rem_long.csv y data/rem_errors.csv (build_data.py / compute_errors.py) y, opcional, data/hitos.csv
(columnas: fecha, etiqueta) para marcar hitos en los graficos temporales.
"""
import html
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
from plotly.colors import sample_colorscale

import twitter_export as tw  # exportación de gráficos a PNG para Twitter (estilo Sarasa)
import macro_tab  # pestaña «Contexto macro-financiero» (usa data/macro.csv de fetch_macro.py)

DATA = Path(__file__).parent / "data"
KEY = ["relevamiento", "variable", "unidad_norm", "periodo_tipo", "fecha_objetivo"]
NIVELES = {"TC_NOMINAL", "EXPORTACIONES", "IMPORTACIONES"}
# aclaración de qué serie es exactamente (va en el subtítulo de las exportaciones de la pestaña de evolución)
VAR_DESC = {"TC_NOMINAL": "Mayorista (Com. A 3500), promedio mensual"}
MESES_ES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
APROX_TASA = {"TASA_LEBAC35", "TASA_PASE7", "TASA_LELIQ"}
TIPO_LABEL = {"mes": "Mensual", "trim": "Trimestral", "anio": "Anual (cierre/promedio del año)",
              "prox_12m": "Próximos 12 meses", "prox_24m": "Próximos 24 meses (12 a 24)"}
# rezago de publicacion (meses) para definir "ultimo dato conocido" al momento del relevamiento (benchmark ingenuo)
LAGS = {"mes": 0, "trim": 2, "anio": 2, "prox_12m": 0, "prox_24m": 0}
st.set_page_config(page_title="REM: proyecciones vs. realidad", page_icon="📈", layout="wide")

# Paleta pensada para verse bien en modo claro y oscuro: azul = REM, rojo anaranjado = real, gris = ingenuo.
REAL, REM_C, BAND = "#E8452C", "#2F80ED", "rgba(47,128,237,0.18)"
NAIVE, BAR, ACCENT = "#8B95A5", "#F2A93B", "#12A594"
REPO_URL = ""    # completar: link al repositorio (opcional)
CONTACTO = "[@MTaurus_ok en X](https://x.com/MTaurus_ok)"   # para correcciones y comentarios
WATERMARK = "MTaurus - X: MTaurus_ok"   # marca de agua en los gráficos ("" para desactivarla)
FONT_BODY, FONT_DISPLAY = "Inter, system-ui, sans-serif", "Fraunces, Georgia, serif"
SPLICE = "TASA_POLITICA_EMP"   # variable sintética: empalme de tasas de política (LEBAC 35d → Pase 7d → LELIQ)
SPLICE_REF = "TASA_REF_EMP"   # variable sintética: empalme de la tasa de interés de referencia del REM (BADLAR → TAMAR)
# variable sintética -> {variable original: (etiqueta del instrumento, prioridad: menor = gana si hay solape)}
SPLICES = {
    SPLICE: {"TASA_LELIQ": ("LELIQ", 0), "TASA_PASE7": ("Pase 7 días", 1), "TASA_LEBAC35": ("LEBAC 35 días", 2)},
    SPLICE_REF: {"TASA_TAMAR": ("TAMAR", 0), "TASA_BADLAR": ("BADLAR", 1)},
}
INSTR_COL = {"LEBAC 35 días": "#F2A93B", "Pase 7 días": "#2F80ED", "LELIQ": "#B77BFF", "BADLAR": "#F2A93B", "TAMAR": "#12A594"}
INSTR_SYM = {"LEBAC 35 días": "diamond", "Pase 7 días": "circle", "LELIQ": "square", "BADLAR": "circle", "TAMAR": "square"}
VAR_NAMES = {
    SPLICE: "Tasa de política monetaria (EMPALME)",
    SPLICE_REF: "Tasa de interés de referencia del REM (EMPALME BADLAR → TAMAR)",
    "DESOCUPACION": "Desocupación", "EXPORTACIONES": "Exportaciones", "IMPORTACIONES": "Importaciones",
    "IPC_NG_GBA": "Inflación GBA (nivel general)", "IPC_NG_NAC": "Inflación nacional (nivel general)",
    "IPC_NUCLEO_GBA": "Inflación núcleo GBA", "IPC_NUCLEO_NAC": "Inflación núcleo nacional",
    "PIB": "PIB (actividad económica)", "RESULTADO_PRIMARIO_SPNF": "Resultado primario del sector público",
    "TASA_BADLAR": "Tasa BADLAR", "TASA_LEBAC35": "Tasa LEBAC a 35 días", "TASA_LELIQ": "Tasa LELIQ",
    "TASA_PASE7": "Tasa de pases a 7 días", "TASA_TAMAR": "Tasa TAMAR", "TC_NOMINAL": "Tipo de cambio nominal",
}

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,600;9..144,700&family=Inter:wght@400;500;600&display=swap');
:root { --rem-line: rgba(127,127,127,.28); --rem-soft: rgba(127,127,127,.07); --rem-accent: #12A594;
        --rem-display: 'Fraunces', Georgia, serif; --rem-body: 'Inter', system-ui, sans-serif; }
.stApp { font-family: var(--rem-body); }
.block-container { max-width: 1240px; padding-top: 2.2rem; padding-bottom: 3rem; }
#MainMenu, footer { visibility: hidden; }
[data-testid="stHeader"] { background: transparent; }
h1, h2, h3 { font-family: var(--rem-display) !important; letter-spacing: -.01em; }
.rem-kicker { font-size: .72rem; letter-spacing: .16em; text-transform: uppercase; color: var(--rem-accent); font-weight: 600; }
.rem-title { font-family: var(--rem-display); font-size: 2.6rem; line-height: 1.1; font-weight: 700; margin: .3rem 0 .4rem; }
.rem-sub { opacity: .7; font-size: 1rem; margin-bottom: .6rem; }
.rem-warn { border-left-color: #F2A93B; }
.rem-note { font-size: .85rem; opacity: .75; margin-bottom: 1.1rem; }
[data-testid="stMetric"] { border: 1px solid var(--rem-line); background: var(--rem-soft); border-radius: 14px; padding: 14px 16px; }
[data-testid="stMetricValue"] { font-family: var(--rem-display); font-weight: 700; }
[data-testid="stMetricLabel"] p { font-size: .74rem; text-transform: uppercase; letter-spacing: .06em; opacity: .75; }
.rem-callout { border-left: 4px solid var(--rem-accent); background: var(--rem-soft); padding: .9rem 1.1rem;
               border-radius: 0 12px 12px 0; margin: .9rem 0 1.3rem; line-height: 1.6; }
button[role="tab"] { font-weight: 600; }
[data-testid="stExpander"] { border: 1px solid var(--rem-line) !important; border-radius: 14px; }
[data-testid="stSidebar"] { border-right: 1px solid var(--rem-line); }
.rem-foot { opacity: .6; font-size: .8rem; border-top: 1px solid var(--rem-line); margin-top: 2.5rem; padding-top: .8rem; }
</style>
""", unsafe_allow_html=True)


# ---------------------------------------------------------------- datos
def add_splice(df):
    """Agrega las variables sintéticas de SPLICES. Si una misma edición publicó dos instrumentos para el mismo período objetivo, gana
    el de menor prioridad numérica (el más nuevo). Guarda el instrumento original en 'instrumento'."""
    parts = [df]
    for name, members in SPLICES.items():
        x = df[df["variable"].isin(members)].copy()
        if x.empty:
            continue
        x["instrumento"] = x["variable"].map(lambda v: members[v][0])
        x["_p"] = x["variable"].map(lambda v: members[v][1])
        x = x.sort_values("_p").drop_duplicates(["relevamiento", "periodo_tipo", "fecha_objetivo"], keep="first")
        x = x.drop(columns="_p")
        x["variable"], x["unidad_norm"] = name, "TNA; %"
        parts.append(x)
    return pd.concat(parts, ignore_index=True)


@st.cache_data(show_spinner=False)
def load():
    long = pd.read_csv(DATA / "rem_long.csv", parse_dates=["fecha_objetivo"])
    err = pd.read_csv(DATA / "rem_errors.csv", parse_dates=["fecha_objetivo"])
    long["unidad_norm"] = long["unidad"].str.replace("US$", "USD", regex=False)  # igual que compute_errors.py
    long.loc[long["variable"].str.startswith("TASA_"), "unidad_norm"] = "TNA; %"
    long = long.merge(err[KEY + ["real", "comparable"]].drop_duplicates(KEY), on=KEY, how="left")
    long["comparable"] = long["comparable"].fillna(True).astype(bool)
    for d in (long, err):
        d["rel_dt"] = pd.to_datetime(d["relevamiento"] + "-01")
        d["rel_year"] = d["rel_dt"].dt.year
    return add_splice(long), add_splice(err)


@st.cache_data(show_spinner=False)
def load_hitos():
    p = DATA / "hitos.csv"
    if not p.exists():
        return pd.DataFrame(columns=["fecha", "etiqueta"])
    h = pd.read_csv(p, parse_dates=["fecha"])
    return h.dropna(subset=["fecha"])


def with_naive(e_, tipo):
    """Agrega el pronostico ingenuo (ultimo real conocido al relevamiento) y su error. Sin fuga: el dato conocido
    debe ser anterior al periodo objetivo."""
    lag = LAGS.get(tipo, 0)
    parts = []
    for sr, g in e_.groupby("serie_real"):
        rs = (ERR.loc[(ERR["serie_real"] == sr) & ERR["real"].notna(), ["fecha_objetivo", "real"]]
              .drop_duplicates("fecha_objetivo").sort_values("fecha_objetivo")
              .rename(columns={"fecha_objetivo": "f_known", "real": "naive"}))
        rs["f_known"] = rs["f_known"].astype("datetime64[ns]")
        g = g.copy()
        g["cutoff"] = (g["rel_dt"] - pd.DateOffset(months=lag)).astype("datetime64[ns]")
        m = pd.merge_asof(g.sort_values("cutoff"), rs, left_on="cutoff", right_on="f_known", direction="backward")
        m.loc[m["f_known"] >= m["fecha_objetivo"], "naive"] = np.nan
        parts.append(m)
    out = pd.concat(parts) if parts else e_.assign(naive=np.nan)
    out["naive_err"] = out["real"] - out["naive"]
    out["naive_abs"] = out["naive_err"].abs()
    return out


def metrics(x):
    """sesgo, MAE, cobertura y ratio MAE REM / MAE ingenuo (<1: el REM le gana al ingenuo)."""
    n = len(x)
    ok = x["naive_abs"].notna()
    mae_n = x.loc[ok, "naive_abs"].mean() if ok.any() else np.nan
    mae_r = x.loc[ok, "abs_error"].mean() if ok.any() else np.nan
    return dict(n=n, sesgo=x["error"].mean(), MAE=x["abs_error"].mean(),
                cobertura=x["dentro_p10_p90"].mean(), MAE_ingenuo=mae_n,
                ratio=(mae_r / mae_n) if mae_n and mae_n > 0 else np.nan)


@st.cache_data(show_spinner=False)
def summary(solo_comp, h0, h1):
    x = ERR[ERR["comparable"]] if solo_comp else ERR
    x = x[x["horizonte_meses"].between(h0, h1)]
    rows = []
    for (v, u, t), g in x.groupby(["variable", "unidad_norm", "periodo_tipo"]):
        m = metrics(with_naive(g, t))
        rows.append(dict(variable=v, unidad=u, periodo=TIPO_LABEL.get(t, t), n=m["n"], sesgo=m["sesgo"],
                         MAE=m["MAE"], cobertura=m["cobertura"], ratio_vs_ingenuo=m["ratio"]))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- helpers de graficos
def fmt_obj(ts, tipo):
    ts = pd.Timestamp(ts)
    if tipo == "anio":
        return f"{ts.year}"
    if tipo == "trim":
        return f"{ts.year}-T{(ts.month - 1) // 3 + 1}"
    return f"{ts:%Y-%m}"


def xf(s, tipo):  # anual: eje en anios enteros (no en 31-dic)
    return s.dt.year if tipo == "anio" else s


def add_hitos(fig, annual=False, desde=None, hasta=None):
    """desde/hasta (Timestamp, opcional): solo los hitos dentro de ese rango de fechas."""
    if not st.session_state.get("show_hitos", True):
        return fig
    for _, r in load_hitos().iterrows():
        if (desde is not None and r["fecha"] < desde) or (hasta is not None and r["fecha"] > hasta):
            continue
        x = int(r["fecha"].year) if annual else r["fecha"].isoformat()
        fig.add_shape(type="line", x0=x, x1=x, y0=0, y1=1, yref="paper",
                      line=dict(color="rgba(150,150,150,0.6)", dash="dot", width=1))
        fig.add_annotation(x=x, y=1, yref="paper", text=str(r.get("etiqueta", "")), showarrow=False,
                           textangle=-90, xanchor="left", yanchor="top", font=dict(size=10, color="gray"))
    return fig


def mcolors(d, default):
    """Color de marcador por instrumento (solo en el empalme de tasas)."""
    if "instrumento" in d and d["instrumento"].notna().any():
        return d["instrumento"].map(INSTR_COL).fillna(default).tolist()
    return default


def instr_legend(fig, d, symbols=False):
    """Entradas de leyenda por instrumento (solo en el empalme de tasas)."""
    if "instrumento" not in d or d["instrumento"].isna().all():
        return
    for k, c in INSTR_COL.items():
        if (d["instrumento"] == k).any():
            fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=k,
                                     marker=dict(color="#8B95A5" if symbols else c, size=9,
                                                 symbol=INSTR_SYM[k] if symbols else "circle")))


def es_date_ticks(fig):
    """Etiquetas de fecha en castellano («ene 2024») en todos los ejes X con fechas (plotly/kaleido las ponen en inglés)."""
    xs = []
    for tr in fig.data:
        if getattr(tr, "x", None) is not None and len(tr.x):
            v = pd.to_datetime(pd.Series(list(tr.x)), errors="coerce").dropna()
            if len(v) and not pd.api.types.is_numeric_dtype(pd.Series(list(tr.x))):
                xs.append(v)
    if not xs:
        return fig
    v = pd.concat(xs)
    lo, hi = v.min(), v.max()
    meses = (hi.year - lo.year) * 12 + hi.month - lo.month
    paso = 3 if meses <= 30 else 6 if meses <= 72 else 12 if meses <= 150 else 24
    ticks = [t for t in pd.date_range(lo.to_period("Y").to_timestamp(), hi + pd.DateOffset(months=1), freq="MS")
             if (t.month - 1) % paso == 0 and lo - pd.DateOffset(months=1) <= t <= hi + pd.DateOffset(months=1)]
    txt = [f"{MESES_ES[t.month - 1]} {t.year}" if paso < 12 else str(t.year) for t in ticks]
    fig.update_xaxes(tickvals=ticks, ticktext=txt)
    return fig


def esc(t):
    """Escapa HTML y '$' (st.markdown lo interpretaria como LaTeX)."""
    return html.escape(str(t)).replace("$", "&#36;")


def style(fig):
    """Estilo comun de los graficos (transparente, tipografia propia, grilla suave; funciona en claro y oscuro)."""
    line, grid = "rgba(127,127,127,.45)", "rgba(127,127,127,.18)"
    fig.update_layout(font=dict(family=FONT_BODY, size=13),
                      title=dict(x=0, xanchor="left", font=dict(family=FONT_DISPLAY, size=20)),
                      margin=dict(l=10, r=10, t=64, b=10), paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(0,0,0,0)", hoverlabel=dict(font_family=FONT_BODY))
    fig.update_xaxes(showgrid=False, zeroline=False, showline=True, linecolor=line, ticks="outside", tickcolor=line)
    fig.update_yaxes(gridcolor=grid, zeroline=False, showline=False)
    if WATERMARK:
        fig.add_annotation(text=WATERMARK, xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False,
                           font_size=34, opacity=0.16, textangle=-42)
    return fig


TW_SUB = ""   # subtítulo de las exportaciones a Twitter (variable · unidad · período); se completa tras los filtros


def show(fig, macro=False, sub=None):
    """Muestra la figura y, debajo, el expander «Exportar para Twitter». macro=True: pestañas con selectores propios.
    sub: subtítulo de la exportación (por defecto TW_SUB)."""
    st.plotly_chart(style(fig), width="stretch")
    tw.export_ui(st, fig, "" if macro else (TW_SUB if sub is None else sub), tw.FUENTE_MACRO if macro else tw.FUENTE_REM)


def show_macro(fig):
    show(fig, macro=True)


def unit_label(unidad):
    return "pp" if "%" in unidad else unidad


def frase(unidad, n, h0, h1, m):
    u = unit_label(unidad)
    hor = f"Proyectando con {h0} meses de anticipación" if h0 == h1 else f"Proyectando con entre {h0} y {h1} meses de anticipación"
    verbo = "se quedó corto (subestimó)" if m["sesgo"] > 0 else "se pasó (sobreestimó)"
    s = (f"{hor} (n = {n}), el REM se equivocó en promedio {m['MAE']:,.2f} {u}, para un lado o para el otro (MAE). "
         f"En promedio {verbo} en {abs(m['sesgo']):,.2f} {u} (sesgo).")
    if m["cobertura"] == m["cobertura"]:
        s += f" El valor real cayó dentro del rango p10–p90 en el {m['cobertura']:.0%} de los casos (lo esperable sería ~80%)."
    if m["ratio"] == m["ratio"]:
        s += (f" Comparado con simplemente repetir el último dato conocido (pronóstico ingenuo), su error es {m['ratio']:.2f} veces el de ese "
              f"ingenuo: {'el REM lo mejora' if m['ratio'] < 1 else 'el REM no lo mejora'}.")
    return s


# ---------------------------------------------------------------- carga
try:
    LONG, ERR = load()
except FileNotFoundError as ex:
    st.error(f"Falta {ex.filename}. Correr build_data.py / compute_errors.py y commitear data/.")
    st.stop()

# ---------------------------------------------------------------- sidebar (con estado en la URL)
qp = st.query_params
st.sidebar.markdown('<div class="rem-kicker">REM · Proyecciones vs. realidad</div>', unsafe_allow_html=True)
tw.reset(st)
st.sidebar.header("Filtros")
variables = sorted(LONG["variable"].unique())
if "variable" not in st.session_state and qp.get("v") in variables:
    st.session_state["variable"] = qp["v"]
variable = st.sidebar.selectbox("Variable", variables, key="variable", format_func=lambda v: VAR_NAMES.get(v, v))
sv = LONG[LONG["variable"] == variable]
unidades = sv["unidad_norm"].value_counts().index.tolist()  # la unidad con más datos primero (default)
if f"unidad|{variable}" not in st.session_state and qp.get("u") in unidades:
    st.session_state[f"unidad|{variable}"] = qp["u"]
unidad = st.sidebar.selectbox("Unidad", unidades, key=f"unidad|{variable}")
sv = sv[sv["unidad_norm"] == unidad]
tipos = [t for t in TIPO_LABEL if t in set(sv["periodo_tipo"])]
if f"tipo|{variable}|{unidad}" not in st.session_state and qp.get("t") in tipos:
    st.session_state[f"tipo|{variable}|{unidad}"] = qp["t"]
tipo = st.sidebar.selectbox("Tipo de período objetivo", tipos, format_func=TIPO_LABEL.get,
                            key=f"tipo|{variable}|{unidad}")
solo_comp = st.sidebar.checkbox("Solo períodos comparables", value=True,
                                help="Excluye IPC nacional anterior a 2017 (INDEC no publicaba nivel nacional).")
st.session_state["show_hitos"] = st.sidebar.checkbox("Mostrar hitos (data/hitos.csv)", value=True)
st.query_params.update(v=variable, u=unidad, t=tipo)

base = sv[sv["periodo_tipo"] == tipo]
if solo_comp:
    base = base[base["comparable"]]
rels = sorted(base["relevamiento"].unique())
if not rels:
    st.warning("Sin datos para esta combinación.")
    st.stop()
r0, r1 = (st.sidebar.select_slider("Relevamientos", options=rels, value=(rels[0], rels[-1]))
          if len(rels) > 1 else (rels[0], rels[0]))
view = base[(base["relevamiento"] >= r0) & (base["relevamiento"] <= r1)]

e0 = ERR[(ERR["variable"] == variable) & (ERR["unidad_norm"] == unidad) & (ERR["periodo_tipo"] == tipo)]
if solo_comp:
    e0 = e0[e0["comparable"]]
e0 = e0[(e0["relevamiento"] >= r0) & (e0["relevamiento"] <= r1)]
ctx = f"{variable}|{unidad}|{tipo}|{solo_comp}|{r0}|{r1}"

if e0.empty:
    ee, h0, h1 = e0, 0, 0
else:
    hmin, hmax = int(e0["horizonte_meses"].min()), int(e0["horizonte_meses"].max())
    if hmin < hmax:
        h0, h1 = st.sidebar.slider("Horizonte (meses) para errores", hmin, hmax, (max(hmin, 0) if max(hmin, 0) < hmax else hmin, hmax),
                                   key=f"hz|{ctx}")
    else:
        h0, h1 = hmin, hmax
    ee = e0[e0["horizonte_meses"].between(h0, h1)]
een = with_naive(ee, tipo) if not ee.empty else ee.assign(naive=np.nan, naive_err=np.nan, naive_abs=np.nan)

TW_SUB = f"{VAR_NAMES.get(variable, variable)} · {unidad} · {TIPO_LABEL.get(tipo, tipo)} · relevamientos {r0} a {r1}"
TW_SUB_SV = (f"{VAR_DESC[variable]} · " if variable in VAR_DESC else "") + f"{unidad} · {TIPO_LABEL.get(tipo, tipo)} · relevamientos {r0} a {r1}"   # sin la variable (ya va en el título)
tw.sidebar_controls(st.sidebar)

# ---------------------------------------------------------------- encabezado
st.markdown(
    f'<div class="rem-kicker">Relevamiento de Expectativas de Mercado · BCRA</div>'
    f'<div class="rem-title">{esc(VAR_NAMES.get(variable, variable))}</div>'
    f'<div class="rem-sub">{esc(unidad)} · {esc(TIPO_LABEL.get(tipo, tipo))} · relevamientos {esc(r0)} a {esc(r1)}</div>',
    unsafe_allow_html=True)
st.markdown('<div class="rem-note">Proyecto exploratorio y divulgativo de MTaurus (@MTaurus_ok), hecho con ayuda de IA; puede contener errores. '
            'Leé la pestaña «Metodología y límites» antes de sacar conclusiones.</div>', unsafe_allow_html=True)
SPLICE_NOTES = {
    SPLICE: (
        'Combina tres tasas de política de distintas épocas: <b>LEBAC a 35 días</b> (relevamientos jun–nov 2016), '
        '<b>Pase a 7 días</b> (oct-2016 a jul-2018) y <b>LELIQ</b> (ago-2018 a dic-2019). En las ediciones de oct y nov de 2016 el REM '
        'publicó LEBAC y Pase a la vez, separadas por período objetivo: se usa LEBAC para el resto de 2016 y Pase de 2017 en adelante. '
        'Son instrumentos distintos, así que sus niveles no son estrictamente comparables entre sí; el real contra el que se mide es la '
        'serie de tasa de política del BCRA, que también es un empalme. El título de la LELIQ pasa de «LELIQ 7 días» a «LELIQ» en '
        'nov-2018 y las planillas no aclaran si cambió el plazo. Según los títulos de las planillas, el REM no relevó tasa de política '
        'después de dic-2019: desde 2020 releva la BADLAR y desde dic-2024 la TAMAR. Los colores y formas indican el instrumento.'),
    SPLICE_REF: (
        'Une la tasa de interés que releva el REM: <b>BADLAR</b> (relevamientos ene-2020 a nov-2024) y <b>TAMAR</b> (dic-2024 en '
        'adelante). El cambio lo hizo el propio REM: desde dic-2024 releva la TAMAR como variable de tasa de interés y dejó de '
        'preguntar por la BADLAR. Ambas son tasas de depósitos a plazo fijo, pero miden universos de depósitos distintos, así que sus '
        'niveles pueden diferir. No es una tasa de política monetaria. Cada proyección se compara contra el real de su propia tasa '
        '(promedio mensual de BADLAR o de TAMAR), por lo que el real también queda empalmado. Los colores y formas indican la tasa.'),
}
if variable in SPLICE_NOTES:
    st.markdown('<div class="rem-callout rem-warn"><b>⚠️ Esto es un empalme armado por MTaurus, no una serie que publique el REM.</b> '
                + SPLICE_NOTES[variable] + '</div>', unsafe_allow_html=True)
if variable in APROX_TASA:
    st.caption("Ojo: el BCRA publica una sola serie de tasa de política (empalmada); es una aproximación para esta variable.")

with st.expander("Cómo leer esto (glosario para no especialistas)", expanded=True):
    st.markdown("""
**¿Qué es el REM?** Cada mes el BCRA consulta a economistas y consultoras qué esperan para la inflación, el dólar, las tasas,
el PIB, etc. La **mediana** es la proyección "del medio". El rango **p10–p90** deja afuera al 10% más optimista y al 10% más
pesimista: contiene al 80% de las proyecciones y muestra cuánta incertidumbre hay.

**¿Cómo medimos cuánto se equivocó?** Comparamos lo proyectado con lo que finalmente pasó (el **real**):
**error = real − proyectado**. Si es **positivo**, el REM *subestimó* (se quedó corto); si es **negativo**, *sobreestimó* (se pasó).
Ejemplo: proyectaron 3% de inflación mensual y fue 4% → error de +1 **pp** (punto porcentual).

**Horizonte:** con cuántos meses de anticipación se hizo la proyección. Horizonte 0 = el mismo mes; 12 = un año antes.
Cuanto más lejos, más difícil acertar.

**Sesgo (error medio):** promedia los errores *con su signo*. Si es cercano a cero, los errores se compensan (a veces arriba,
a veces abajo); si es positivo, el REM tiende a subestimar de forma sistemática. Ojo: puede dar ~0 aunque se equivoque mucho,
si los errores se cancelan.

**MAE (error absoluto medio):** promedia los errores *sin signo*, es decir, "cuánto se equivoca en promedio, para un lado o
para el otro". Un MAE de 1,2 pp significa que, típicamente, el REM se desvió unos 1,2 pp del real.
**RMSE** es parecido, pero castiga más los errores grandes.

**Cobertura p10–p90:** en qué porcentaje de los casos el real cayó dentro del rango p10–p90. Debería rondar el 80%.
Si es mucho menor (por ejemplo 40%), el REM es demasiado confiado: los analistas subestiman la incertidumbre.

**Pronóstico ingenuo y MAE ingenuo:** es la vara mínima para juzgar al REM. Consiste en suponer que la variable **se queda igual
que el último dato conocido** cuando se hizo el relevamiento (por ejemplo, si la inflación de abril fue 3%, "proyectar" 3% para
todos los meses siguientes). El **MAE ingenuo** es el error absoluto medio de ese pronóstico sin esfuerzo.
El cociente **MAE REM ÷ MAE ingenuo** dice quién gana: **menor a 1** = el REM se equivoca menos que repetir el último dato
(0,67 = errores un 33% menores); **mayor a 1** = no aporta más que el ingenuo.

**Reales y comparabilidad:** tipo de cambio y tasas se comparan contra el *promedio mensual*; IPC y demás contra el dato del período.
LEBAC/Pase/LELIQ se comparan con una única serie de tasa de política (aproximación). El PIB se revisa: se usa la última versión.
Se excluye por defecto el IPC nacional anterior a 2017 (el INDEC no publicaba nivel nacional).

**Hitos:** líneas punteadas de `data/hitos.csv` (`fecha,etiqueta`). **Link:** la URL guarda variable, unidad y tipo para compartir.
""")

# tarjetas resumen + frase
if een.empty:
    st.info("Todavía no hay resultados reales comparables para esta selección; se muestran solo las proyecciones.")
else:
    m = metrics(een)
    u = unit_label(unidad)
    c = st.columns(5)
    c[0].metric("Sesgo (error medio)", f"{m['sesgo']:+,.2f} {u}",
                help="Promedio de los errores con signo (real − proyectado). Positivo: el REM tendió a subestimar; negativo: a sobreestimar.")
    c[1].metric("Error absoluto medio (MAE)", f"{m['MAE']:,.2f} {u}",
                help="Cuánto se equivocó el REM en promedio, para un lado o para el otro (errores sin signo).")
    c[2].metric("Cobertura del rango p10–p90", f"{m['cobertura']:.0%}" if m["cobertura"] == m["cobertura"] else "s/d",
                delta="debería ser ~80%", delta_color="off",
                help="% de veces que el real cayó dentro del rango entre el 10% más bajo y el 10% más alto de las proyecciones. Si es muy inferior al 80%, el REM subestima la incertidumbre.")
    c[3].metric("Observaciones (n)", f"{m['n']:,}",
                help="Cantidad de proyecciones (relevamiento × período objetivo) con real disponible que entran en el cálculo.")
    c[4].metric("MAE REM ÷ MAE ingenuo", f"{m['ratio']:.2f}" if m["ratio"] == m["ratio"] else "s/d",
                delta=("REM mejor" if m["ratio"] < 1 else "REM peor") if m["ratio"] == m["ratio"] else None,
                delta_color="off",
                help="Compara el error del REM con el de un pronóstico sin esfuerzo: repetir el último dato conocido. Menor a 1: el REM se equivoca menos que el ingenuo. Mayor a 1: no le gana.")
    st.markdown(f'<div class="rem-callout">{esc(frase(unidad, m["n"], h0, h1, m))}</div>', unsafe_allow_html=True)

t_res, t_evo, t_hor, t_tie, t_mac, t_crx, t_tcr, t_ter, t_ten, t_met = st.tabs(["Resumen general", "Evolución de proyecciones", "Error por horizonte",
                                                    "Errores en el tiempo", "Contexto macro-financiero",
                                                    "Cruce de series macro", "Dólar y tipo de cambio real", "Termómetro cambiario",
                                                    "Tensión de mercado",
                                                    "Metodología y límites"])

# ---------------------------------------------------------------- resumen general (portada)
with t_res:
    st.caption("Todas las variables en una sola tabla (respeta «Solo períodos comparables»). Para comparar entre filas mirá la "
               "**cobertura** (debería rondar 80%) y **REM ÷ ingenuo** (menor a 1: el REM se equivoca menos que repetir el último dato). "
               "Ver el glosario arriba.")
    ph = st.slider("Horizonte (meses)", 0, 24, (0, 12), key="ph_res")
    sm = summary(solo_comp, *ph)
    if sm.empty:
        st.info("Sin datos.")
    else:
        sm["cobertura"] = sm["cobertura"] * 100
        st.dataframe(sm.round(3), width="stretch", hide_index=True, column_config={
            "cobertura": st.column_config.ProgressColumn("cobertura p10–p90", min_value=0.0, max_value=100.0,
                                                         format="%.0f%%"),
            "ratio_vs_ingenuo": st.column_config.NumberColumn("MAE REM ÷ ingenuo", format="%.2f",
                                                              help="Menor a 1: el REM le gana a repetir el último dato."),
            "sesgo": st.column_config.NumberColumn("sesgo", help="Error medio con signo (real − proyectado)."),
            "MAE": st.column_config.NumberColumn("MAE", help="Error absoluto medio."),
        })
        st.caption("El sesgo y el MAE están en las unidades propias de cada variable (pp, pesos, millones de USD…), por eso no "
                   "se pueden comparar entre filas.")

# ---------------------------------------------------------------- evolucion
with t_evo:
    modos = ["Por período objetivo", "Horizonte fijo vs. real"]
    if tipo in ("mes", "trim", "anio"):
        modos = ["Por período objetivo", "Trayectorias por relevamiento", "Horizonte fijo vs. real",
                 "Último relevamiento (fan chart)"]
    modo = st.radio("Vista", modos, horizontal=True)
    fig = go.Figure()
    vname = VAR_NAMES.get(variable, variable)   # la variable va en el título: se identifica de un vistazo
    band = lambda f, x, lo, hi: (f.add_trace(go.Scatter(x=x, y=hi, mode="lines", line=dict(width=0),
                                                        showlegend=False, hoverinfo="skip")),
                                 f.add_trace(go.Scatter(x=x, y=lo, mode="lines", line=dict(width=0), fill="tonexty",
                                                        fillcolor=BAND, name="p10–p90")))
    realr = base.dropna(subset=["real"]).drop_duplicates("fecha_objetivo").sort_values("fecha_objetivo")
    annual_axis = False

    if modo == "Por período objetivo":
        objs = sorted(view["fecha_objetivo"].unique(), reverse=True)
        con_real = sorted(view.loc[view["real"].notna(), "fecha_objetivo"].unique(), reverse=True)
        obj = st.selectbox("Período objetivo", objs, index=objs.index(con_real[0]) if con_real else 0,
                           format_func=lambda t: fmt_obj(t, tipo), key=f"obj|{ctx}")
        d = view[view["fecha_objetivo"] == obj].sort_values("rel_dt")
        if d["p10"].notna().any():
            band(fig, d["rel_dt"], d["p10"], d["p90"])
        cd = np.stack([d["p10"], d["p90"], d["real"], d["real"] - d["mediana"]], axis=-1)
        fig.add_trace(go.Scatter(x=d["rel_dt"], y=d["mediana"], mode="lines+markers", name="Mediana REM",
                                 line=dict(color=REM_C), marker=dict(color=mcolors(d, REM_C), size=8), customdata=cd,
                                 hovertemplate="Relevamiento %{x|%Y-%m}<br>Mediana: %{y:,.2f}<br>p10–p90: "
                                               "%{customdata[0]:,.2f} – %{customdata[1]:,.2f}<br>Observado: "
                                               "%{customdata[2]:,.2f}<br>Error: %{customdata[3]:+,.2f}<extra></extra>"))
        instr_legend(fig, d)
        real = d["real"].dropna()
        if not real.empty:
            fig.add_hline(y=real.iloc[0], line=dict(color=REAL, dash="dash", width=2),
                          annotation_text=f"Observado: {real.iloc[0]:,.2f}", annotation_position="top left")
        fig.update_layout(title=f"{vname}: qué proyectaba cada relevamiento para {fmt_obj(obj, tipo)}",
                          xaxis_title="Relevamiento", yaxis_title=unidad)

    elif modo == "Trayectorias por relevamiento":
        opts = sorted(view["relevamiento"].unique())
        AUTO = {"2 por año": 2, "1 por año": 1, "4 por año": 4, "Manual": 0}
        auto = st.radio("Selección automática de relevamientos", list(AUTO), horizontal=True,
                        help="Elige relevamientos representativos de cada año (el más cercano a jun/dic, etc.) "
                             "y el último disponible. Después se puede ajustar a mano.")
        k = AUTO[auto]
        if k:
            targets = {1: [12], 2: [6, 12], 4: [3, 6, 9, 12]}[k]
            by_year = {}
            for r in opts:
                by_year.setdefault(int(r[:4]), []).append((int(r[5:7]), r))
            default = sorted({min(l, key=lambda x: abs(x[0] - t))[1] for l in by_year.values() for t in targets}
                             | {opts[-1]})
        else:
            default = sorted({opts[i] for i in np.linspace(0, len(opts) - 1, min(5, len(opts))).astype(int)})
        sel = st.multiselect("Relevamientos a superponer", opts, default=default, key=f"sel|{ctx}|{auto}")
        if len(sel) > 20:
            st.warning(f"{len(sel)} series superpuestas: el gráfico puede volverse ilegible. Probá con menos.")
        annual_axis = tipo == "anio"
        if not realr.empty:
            fig.add_trace(go.Scatter(x=xf(realr["fecha_objetivo"], tipo), y=realr["real"], mode="lines+markers",
                                     name="Observado", line=dict(color=REAL, width=3.5)))
        cols = sample_colorscale("Viridis", [i / max(len(sel) - 1, 1) for i in range(len(sel))])
        for r, c_ in zip(sorted(sel), cols):  # violeta (viejos) -> amarillo (recientes)
            d = view[view["relevamiento"] == r].sort_values("fecha_objetivo")
            fig.add_trace(go.Scatter(x=xf(d["fecha_objetivo"], tipo), y=d["mediana"], mode="lines+markers",
                                     name=f"REM {r}" + (f" · {d['instrumento'].iloc[0]}" if "instrumento" in d and d["instrumento"].notna().any() else ""), line=dict(width=1.8, color=c_), marker=dict(size=5)))
        fig.update_layout(title=f"{vname}: trayectorias proyectadas (mediana) vs. observado", xaxis_title="Período objetivo",
                          yaxis_title=unidad)
        if annual_axis:
            fig.update_xaxes(dtick=1)

    elif modo == "Horizonte fijo vs. real":
        hs = sorted(view["horizonte_meses"].dropna().unique())
        hs = [int(h) for h in hs]
        hsel = st.selectbox("Horizonte (meses antes del período objetivo)", hs,
                            index=hs.index(12) if 12 in hs else len(hs) // 2, key=f"hfix|{ctx}")
        d = view[view["horizonte_meses"] == hsel].sort_values("fecha_objetivo")
        annual_axis = tipo == "anio"
        x = xf(d["fecha_objetivo"], tipo)
        err_panel = st.checkbox("Mostrar panel de error (observado − REM)", value=True, key=f"errp|{ctx}")
        if err_panel:   # 2 paneles con el eje X compartido; los trazos sin row= van al panel de arriba
            fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.68, 0.32], vertical_spacing=0.11,
                                subplot_titles=("", "Error del pronóstico: observado − REM (rojo: el REM subestimó · "
                                                    "verde: sobreestimó)"))
        if d["p10"].notna().any():
            band(fig, x, d["p10"], d["p90"])
        cd = np.stack([d["relevamiento"], d["real"], d["real"] - d["mediana"]], axis=-1)
        fig.add_trace(go.Scatter(x=x, y=d["mediana"], mode="lines+markers", name=f"Mediana REM ({hsel} meses antes)",
                                 line=dict(color=REM_C), marker=dict(color=mcolors(d, REM_C), size=8), customdata=cd,
                                 hovertemplate="Relevamiento %{customdata[0]}<br>Mediana: %{y:,.2f}<br>Observado: "
                                               "%{customdata[1]:,.2f}<br>Error: %{customdata[2]:+,.2f}<extra></extra>"))
        rng = (d["fecha_objetivo"].min(), d["fecha_objetivo"].max()) if not d.empty else (None, None)
        realh = realr if d.empty else realr[realr["fecha_objetivo"].between(*rng)]
        if not realh.empty:
            fig.add_trace(go.Scatter(x=xf(realh["fecha_objetivo"], tipo), y=realh["real"], mode="lines+markers",
                                     name="Observado", line=dict(color=REAL, width=3)))
        instr_legend(fig, d)
        fig.update_layout(title=f"{vname}: lo que el REM proyectaba {hsel} meses antes vs. lo que pasó")
        fig.update_yaxes(title_text=unidad, row=1, col=1) if err_panel else fig.update_layout(yaxis_title=unidad)
        if err_panel:
            de = d.dropna(subset=["real", "mediana"])
            pct = variable in NIVELES   # niveles (TC, expo, impo): error en % del observado, comparable en el tiempo
            err = (de["real"] - de["mediana"]) / de["real"].abs() * 100 if pct else de["real"] - de["mediana"]
            fig.add_trace(go.Bar(x=xf(de["fecha_objetivo"], tipo), y=err, name="Observado − REM", showlegend=False,
                                 marker=dict(color=np.where(err > 0, REAL, ACCENT), line=dict(width=0)),
                                 customdata=de["relevamiento"],
                                 hovertemplate="Relevamiento %{customdata}<br>Observado − REM: %{y:+,.2f}"
                                               + ("%" if pct else "") + "<extra></extra>"),
                          row=2, col=1)
            fig.add_hline(y=0, line=dict(color="rgba(127,127,127,.6)", width=1), row=2, col=1)
            # unidad del error: % del observado (niveles), pp (variables en %) o la unidad propia de la variable
            eu = "%" if pct else "pp" if "%" in str(unidad) else str(unidad)
            fig.update_yaxes(title_text=f"Observado − REM ({eu})", zeroline=False,
                             ticksuffix="%" if pct else None, row=2, col=1)
            if pct:
                fig.for_each_annotation(lambda a: a.update(text=("Error del pronóstico en % del observado: (observado − REM) / observado "
                                                  "(rojo: el REM subestimó · verde: sobreestimó)"))
                                        if (a.text or "").startswith("Error del pronóstico") else None)
            fig.update_xaxes(title_text="Período objetivo", row=2, col=1)
            fig.update_xaxes(showticklabels=True, row=1, col=1)   # fechas también bajo el panel de arriba
        else:
            fig.update_layout(xaxis_title="Período objetivo")
        if annual_axis:
            fig.update_xaxes(dtick=1)

    else:  # fan chart del ultimo relevamiento
        last = view["relevamiento"].max()
        d = view[view["relevamiento"] == last].sort_values("fecha_objetivo")
        annual_axis = tipo == "anio"
        x = xf(d["fecha_objetivo"], tipo)
        if not realr.empty:
            fig.add_trace(go.Scatter(x=xf(realr["fecha_objetivo"], tipo), y=realr["real"], mode="lines",
                                     name="Observado (histórico)", line=dict(color=REAL, width=3)))
        if d["p10"].notna().any():
            band(fig, x, d["p10"], d["p90"])
        fig.add_trace(go.Scatter(x=x, y=d["mediana"], mode="lines+markers", name=f"Mediana REM {last}",
                                 line=dict(color=REM_C), marker=dict(color=mcolors(d, REM_C), size=8)))
        instr_legend(fig, d)
        fig.update_layout(title=f"{vname}: proyecciones del último relevamiento ({last}) y observado histórico",
                          xaxis_title="Período objetivo", yaxis_title=unidad)
        if annual_axis:
            fig.update_xaxes(dtick=1)

    if modo == "Horizonte fijo vs. real":
        add_hitos(fig, annual=annual_axis, desde=rng[0], hasta=rng[1])
    elif modo != "Por período objetivo":
        add_hitos(fig, annual=annual_axis)
    else:
        add_hitos(fig, annual=False)
    fig.update_layout(hovermode="x unified" if modo != "Por período objetivo" else "closest",
                      legend=dict(orientation="h", y=-0.2),
                      height=700 if modo == "Horizonte fijo vs. real" and err_panel else 520)
    if not annual_axis:
        es_date_ticks(fig)
    show(fig, sub=TW_SUB_SV)
    st.caption({
        "Por período objetivo": "Cada punto es un relevamiento distinto que proyecta el **mismo** período; la línea roja punteada es lo que "
                                "finalmente pasó y la banda azul clara el rango p10–p90. Si la línea azul se acerca a la roja a medida que se acerca "
                                "el período, el REM fue ajustando.",
        "Trayectorias por relevamiento": "Cada línea de color es **un relevamiento** y muestra lo que proyectaba hacia adelante "
                                         "(violeta: viejos; amarillo: recientes). La línea roja gruesa es lo que pasó: cuanto más lejos "
                                         "queda una línea de color de la roja, mayor fue el error.",
        "Horizonte fijo vs. real": "Cada punto azul es lo que el REM proyectaba **N meses antes** de cada período; la línea roja es lo que "
                                   "pasó. La distancia vertical entre ambas es el error a ese horizonte; la banda muestra la incertidumbre "
                                   "que declaraban los analistas.",
        "Último relevamiento (fan chart)": "Lo que proyecta el relevamiento más reciente hacia adelante (azul), con su rango p10–p90, "
                                           "junto con el historial real (rojo). No hay error para calcular todavía: es lo que se espera hoy.",
    }[modo])

# ---------------------------------------------------------------- error por horizonte
with t_hor:
    st.caption("Error = real − proyectado (>0: el REM se quedó corto; <0: se pasó). El rango de horizontes se elige en la barra "
               "lateral. Definiciones en el glosario de arriba.")
    if een.empty:
        st.info("Sin errores calculables.")
    else:
        nmin = st.slider("n mínimo por horizonte", 1, 30, 3)
        g = een.groupby("horizonte_meses").apply(
            lambda x: pd.Series(metrics(x)), include_groups=False)
        g["RMSE"] = een.groupby("horizonte_meses")["error"].apply(lambda x: float(np.sqrt((x ** 2).mean())))
        g["error_rel_abs_pct"] = een.groupby("horizonte_meses")["error_rel_pct"].apply(lambda x: x.abs().mean())
        g = g[g["n"] >= nmin].reset_index()
        if g.empty:
            st.info("Ningún horizonte alcanza el n mínimo.")
        else:
            f1 = go.Figure()
            f1.add_trace(go.Bar(x=g["horizonte_meses"], y=g["sesgo"], name="Sesgo (error medio)", marker_color=BAR))
            f1.add_trace(go.Scatter(x=g["horizonte_meses"], y=g["MAE"], name="MAE REM", mode="lines+markers",
                                    line=dict(color=REM_C)))
            f1.add_trace(go.Scatter(x=g["horizonte_meses"], y=g["MAE_ingenuo"], name="MAE ingenuo (último dato)",
                                    mode="lines+markers", line=dict(color=NAIVE, dash="dash")))
            f1.add_hline(y=0, line=dict(color="gray", width=1))
            f1.update_layout(title="Sesgo, MAE del REM y MAE del pronóstico ingenuo por horizonte",
                             xaxis_title="Horizonte (meses)", yaxis_title=unidad, height=420,
                             legend=dict(orientation="h", y=-0.25))
            show(f1)
            st.caption("**Barras naranjas (sesgo):** hacia arriba, el REM subestimó; hacia abajo, sobreestimó. **Línea azul:** cuánto se equivocó "
                       "el REM (MAE). **Línea gris punteada:** cuánto se equivocaría alguien que solo repite el último dato conocido (MAE "
                       "ingenuo). Si la azul está **por debajo** de la gris, el REM aporta información. Es normal que el error crezca con el "
                       "horizonte. El MAE ingenuo se calcula solo donde existe un último dato conocido.")

            if g["cobertura"].notna().any():
                f2 = go.Figure(go.Scatter(x=g["horizonte_meses"], y=g["cobertura"], mode="lines+markers", line=dict(color=ACCENT)))
                f2.add_hline(y=0.8, line=dict(color="gray", dash="dash"), annotation_text="80% nominal")
                f2.update_layout(title="Cobertura p10–p90 por horizonte", xaxis_title="Horizonte (meses)",
                                 yaxis=dict(range=[0, 1], tickformat=".0%"), height=330)
                show(f2)
                st.caption("Porcentaje de veces que el real cayó dentro del rango p10–p90. Si el punto está **por debajo de la línea de 80%**, "
                           "los analistas fueron demasiado confiados (el rango era muy angosto).")

            hh = een[een["horizonte_meses"].isin(g["horizonte_meses"])]
            f3 = go.Figure(go.Box(x=hh["horizonte_meses"], y=hh["error"], boxpoints=False, marker_color=REM_C,
                                  name="error"))
            f3.add_hline(y=0, line=dict(color="gray", width=1))
            f3.update_layout(title="Distribución del error por horizonte (caja: p25–p75; bigotes: rango sin atípicos)",
                             xaxis_title="Horizonte (meses)", yaxis_title=f"error ({unidad})", height=380,
                             showlegend=False)
            show(f3)
            st.caption("Cada caja contiene al 50% central de los errores de ese horizonte; la línea interna es la mediana y los bigotes "
                       "muestran el resto (sin atípicos). **Cajas anchas:** errores muy dispersos. **Cajas alejadas de 0:** sesgo sistemático.")

            met = st.radio("Heatmap: año del relevamiento × horizonte", ["Sesgo", "MAE"], horizontal=True)
            colv = "error" if met == "Sesgo" else "abs_error"
            pv = hh.pivot_table(index="rel_year", columns="horizonte_meses", values=colv, aggfunc="mean")
            f4 = go.Figure(go.Heatmap(z=pv.values, x=pv.columns, y=[str(i) for i in pv.index],
                                      colorscale="RdBu_r" if met == "Sesgo" else "YlOrRd",
                                      zmid=0 if met == "Sesgo" else None, colorbar=dict(title=unit_label(unidad)),
                                      hovertemplate="Año relev. %{y}<br>Horizonte %{x}m<br>" + met + ": %{z:,.2f}<extra></extra>"))
            f4.update_layout(title=f"{met} por año de relevamiento y horizonte", xaxis_title="Horizonte (meses)",
                             yaxis=dict(type="category", autorange="reversed"), height=420)
            show(f4)
            st.caption("Cada celda promedia los errores de los relevamientos de ese año a ese horizonte. "
                       + ("Rojo: el REM subestimó (real > proyectado); azul: sobreestimó; blanco: sin sesgo."
                          if met == "Sesgo" else "Más oscuro = mayor error absoluto medio."))

            if variable in NIVELES:
                st.caption("Para niveles, `error_rel_abs_pct` = |error| / real, promedio (%).")
            else:
                g = g.drop(columns="error_rel_abs_pct")
            st.dataframe(g.round(3), width="stretch", hide_index=True, column_config={
                "horizonte_meses": st.column_config.NumberColumn("horizonte (meses)"),
                "sesgo": st.column_config.NumberColumn("sesgo", help="Error medio con signo (real − proyectado)."),
                "MAE": st.column_config.NumberColumn("MAE REM", help="Error absoluto medio del REM."),
                "MAE_ingenuo": st.column_config.NumberColumn("MAE ingenuo", help="Error absoluto medio de repetir el último dato conocido."),
                "ratio": st.column_config.NumberColumn("REM ÷ ingenuo", help="Menor a 1: el REM se equivoca menos que el ingenuo."),
                "cobertura": st.column_config.NumberColumn("cobertura p10–p90", format="%.2f", help="Fracción de veces que el real cayó en p10–p90 (ideal ~0,80)."),
                "RMSE": st.column_config.NumberColumn("RMSE", help="Como el MAE pero penaliza más los errores grandes."),
            })
            st.download_button("Descargar tabla (CSV)", g.to_csv(index=False).encode("utf-8"),
                               file_name=f"rem_error_horizonte_{variable}.csv", mime="text/csv")

# ---------------------------------------------------------------- errores en el tiempo
with t_tie:
    if een.empty:
        st.info("Sin errores calculables.")
    else:
        annual_axis = tipo == "anio"
        has_i = "instrumento" in een and een["instrumento"].notna().any()
        syms = een["instrumento"].map(INSTR_SYM).fillna("circle").tolist() if has_i else "circle"
        inst = een["instrumento"].fillna("") if has_i else pd.Series("", index=een.index)
        f5 = go.Figure(go.Scatter(
            x=xf(een["fecha_objetivo"], tipo), y=een["error"], mode="markers", showlegend=False,
            marker=dict(size=7, symbol=syms, color=een["horizonte_meses"], colorscale="Viridis", showscale=True,
                        colorbar=dict(title="Horizonte<br>(meses)")),
            customdata=np.stack([een["relevamiento"], een["horizonte_meses"], een["mediana"], een["real"], inst], axis=-1),
            hovertemplate="Objetivo %{x}<br>Relevamiento %{customdata[0]} (h=%{customdata[1]}m) %{customdata[4]}<br>Mediana: "
                          "%{customdata[2]:,.2f}<br>Real: %{customdata[3]:,.2f}<br>Error: %{y:+,.2f}<extra></extra>"))
        instr_legend(f5, een, symbols=True)
        f5.add_hline(y=0, line=dict(color="gray", width=1))
        f5.update_layout(title="Error (real − mediana) por período objetivo", xaxis_title="Período objetivo",
                         yaxis_title=f"error ({unidad})", height=450)
        if annual_axis:
            f5.update_xaxes(dtick=1)
        add_hitos(f5, annual=annual_axis)
        show(f5)
        st.caption("Cada punto es el error de una proyección (real − proyectado), ubicado en el período que se quería predecir. "
                   "**Sobre 0:** el REM subestimó; **bajo 0:** sobreestimó. El color indica con cuánta anticipación se proyectó: los errores "
                   "más grandes suelen ser de los horizontes largos (amarillo), sobre todo en períodos de quiebre.")

        lo, hi = float(min(een["mediana"].min(), een["real"].min())), float(max(een["mediana"].max(), een["real"].max()))
        f6 = go.Figure()
        f6.add_trace(go.Scatter(x=[lo, hi], y=[lo, hi], mode="lines", line=dict(color="gray", dash="dash"),
                                name="Proyección perfecta", hoverinfo="skip"))
        f6.add_trace(go.Scatter(
            x=een["mediana"], y=een["real"], mode="markers", name="Observaciones",
            marker=dict(size=7, symbol=syms, color=een["horizonte_meses"], colorscale="Viridis", showscale=True,
                        colorbar=dict(title="Horizonte<br>(meses)")),
            customdata=np.stack([een["relevamiento"], een["fecha_objetivo"].dt.strftime("%Y-%m"),
                                 een["horizonte_meses"], inst], axis=-1),
            hovertemplate="Proyectado: %{x:,.2f}<br>Real: %{y:,.2f}<br>Relevamiento %{customdata[0]} → "
                          "%{customdata[1]} (h=%{customdata[2]}m) %{customdata[3]}<extra></extra>"))
        instr_legend(f6, een, symbols=True)
        f6.update_layout(title="Proyectado (mediana) vs. real", xaxis_title=f"proyectado ({unidad})",
                         yaxis_title=f"real ({unidad})", height=450)
        show(f6)
        st.caption("Cada punto compara lo proyectado (eje horizontal) con lo que pasó (eje vertical). Si el REM acertara siempre, todos "
                   "estarían **sobre la diagonal**. Puntos **arriba** de la diagonal: el real fue mayor que lo proyectado (subestimó); "
                   "**abajo**: sobreestimó.")

        st.subheader("10 mayores errores absolutos")
        st.caption("Las proyecciones donde el REM más se equivocó (en unidades de la variable).")
        top = een.sort_values("abs_error", ascending=False).head(10).copy()
        top["período objetivo"] = top["fecha_objetivo"].map(lambda t: fmt_obj(t, tipo))
        cols_top = ["relevamiento", "período objetivo", "horizonte_meses", "mediana", "real", "error"]
        if variable in NIVELES:
            cols_top.append("error_rel_pct")
        st.dataframe(top[cols_top].round(2), width="stretch", hide_index=True)

# ---------------------------------------------------------------- contexto macro-financiero
with t_mac:
    macro_tab.render(ERR, DATA, VAR_NAMES, show_macro, unit_label)

# ---------------------------------------------------------------- cruce de series macro entre si
with t_crx:
    macro_tab.render_cruce(DATA, show_macro)

# ---------------------------------------------------------------- dolar y tipo de cambio real
with t_tcr:
    macro_tab.render_tcr(DATA, show_macro)

# ---------------------------------------------------------------- termometro de presion cambiaria
with t_ter:
    macro_tab.render_termometro(DATA, show_macro)

# ---------------------------------------------------------------- tension de mercado (panel de alerta)
with t_ten:
    macro_tab.render_tension(DATA, show_macro)

# ---------------------------------------------------------------- metodologia y limites
with t_met:
    st.markdown("""
### Quién hizo esto y cómo
Esto lo armé yo, **MTaurus** ([@MTaurus_ok](https://x.com/MTaurus_ok) en X). La idea y el planteo son míos, pero **el código, los
cálculos y buena parte de las explicaciones los hice con ayuda de una IA** (Claude, de Anthropic).

Y lo digo sin vueltas: **soy un ladri en estadística** (un lego, ni cerca de ser estadístico). No tengo los conocimientos como para
que todo esto me saliera de un saque yo solo, y no entiendo por mí mismo varias de las métricas que genera la herramienta (la cobertura,
el RMSE, el cociente contra el pronóstico ingenuo…) ni podría validar solo toda la metodología. Lo comparto como **curiosidad y
material exploratorio**, por si a alguien le sirve. **Puede contener errores**; conviene contrastar cualquier cifra con las
fuentes originales antes de usarla o citarla.

### Datos y fuentes
- **Proyecciones:** planillas mensuales del Relevamiento de Expectativas de Mercado (REM) del BCRA, desde junio de 2016. Se usa la
  **mediana** de los analistas y, cuando existe, el rango **p10–p90**.
- **Resultados reales:** series del BCRA (tipo de cambio mayorista, tasas, inflación) y del INDEC vía datos.gob.ar (inflación
  núcleo y GBA, PIB, desocupación, exportaciones e importaciones). Los datos se actualizan una vez por mes de forma automática.
- **Cruce de series macro:** cualquier par de series de `data/macro.csv` entre sí, con transformaciones, desfase y correlación móvil (descriptivo).
- **Dólar y tipo de cambio real:** tipo de cambio real bilateral con EE.UU. (dólar × IPC EE.UU. ÷ IPC Argentina, promedio 2016–hoy = 100), comparado por régimen, y una calculadora que da el dólar nominal compatible con cada nivel de referencia según la inflación que se suponga. El IPC de EE.UU. viene de FRED (CPIAUCSL). Es aritmética con la historia, no un pronóstico ni un «dólar de equilibrio». Más abajo suma factores de contexto: comercio exterior (INDEC), flujos de dólares en sumas móviles de 12 meses, términos de intercambio, precios de cobre, soja y petróleo (FRED) y una tabla de vencimientos de deuda en dólares cargada a mano desde notas periodísticas (verificar con fuentes oficiales).
- **Tensión de mercado:** panel de alerta con riesgo país y brechas: cuántas veces, tras una señal de tensión, hubo un salto del dólar en los meses siguientes (verificación histórica, con falsas alarmas a la vista).
- **Termómetro cambiario:** índice compuesto de presión cambiaria (promedio de z-scores con signos a priori, sin usar el dólar), validado contra el dólar elegido por correlación cruzada y prueba fuera de muestra (descriptivo).
- **Contexto macro-financiero:** reservas, compras de divisas, base monetaria, M2 y depósitos (API de estadísticas monetarias del BCRA);
  formación de activos externos y cuenta corriente cambiaria (Balance Cambiario del BCRA, vía datos.gob.ar); dólar CCL y riesgo país
  (**ArgentinaDatos, una fuente de terceros, no oficial**). La brecha es el CCL contra el mayorista oficial, promediada por mes.
- **Hitos** (líneas punteadas): fechas orientativas cargadas a mano; no son parte del análisis.

### Cómo se calcula
- **Error = real − mediana proyectada.** Positivo: el REM subestimó; negativo: sobreestimó. **Horizonte** = meses entre el
  relevamiento y el período proyectado.
- Tipo de cambio y tasas se comparan contra el **promedio mensual**; la inflación y las demás variables, contra el dato del período.
  Del PIB se usa la **última versión publicada**, no la primera estimación (el INDEC la revisa).
- **Pronóstico ingenuo:** repetir el último dato conocido al momento del relevamiento. Supuse un rezago de publicación de 0 meses
  para series mensuales y de 2 para trimestrales y anuales: **es un supuesto mío**, discutible.
- Solo se cuentan proyecciones cuyo resultado real ya fue publicado.

### Límites (leer antes de sacar conclusiones)
1. **Es descriptivo, no inferencial.** No hay tests de significancia ni intervalos de confianza: no permite afirmar que una diferencia
   sea "estadísticamente significativa".
2. **Las observaciones no son independientes.** Muchos relevamientos proyectan los mismos períodos, así que el *n* (cantidad de
   observaciones) **sobreestima la evidencia** disponible.
3. **Los promedios dependen de pocos episodios.** Años como 2018 o 2022–2024 pesan mucho; un promedio general puede esconder que en
   años tranquilos el REM acierta bastante mejor. Conviene mirar los resultados por año (heatmap y gráfico de errores en el tiempo).
4. **El REM no es un pronóstico del BCRA:** es la mediana de las respuestas de analistas privados que el BCRA recopila y publica.
   Esta herramienta no evalúa al BCRA ni a ningún analista en particular.
5. **Algunos reales son aproximados.** LEBAC 35 días, Pases a 7 días y LELIQ se comparan contra una única serie de tasa de política
   empalmada; no es exactamente la misma tasa. Tomarlas con pinzas.
6. **Hay variables con pocos datos.** Por ejemplo, el PIB trimestral interanual solo tiene proyecciones de 2016–2017 y cada
   relevamiento trae apenas 2 o 3 trimestres del PIB; algunas tasas cubren períodos cortos. Mirar siempre el *n*.
7. **El IPC nacional anterior a 2017** se excluye por defecto (el INDEC no publicaba nivel nacional).
8. **Sin auditoría independiente:** el procesamiento de datos y los cálculos no fueron verificados por un especialista.
9. **La «Tasa de política monetaria (EMPALME)» es un armado mío:** une LEBAC 35 días, Pase 7 días y LELIQ, que son instrumentos
   distintos y no siempre comparables entre sí (y no está claro si el plazo de la LELIQ cambió en nov-2018); el REM no la publica como una
   serie única. Mirar también cada tasa por separado.
10. **La «Tasa de interés de referencia del REM (EMPALME BADLAR → TAMAR)» también es un armado mío:** BADLAR y TAMAR son tasas de
   depósitos a plazo fijo de universos distintos; el REM hizo el cambio en dic-2024, pero no publica una serie única.
11. **No es asesoramiento financiero ni una opinión política.** Es una exploración de datos públicos.
12. **Las series macro tienen sus propios límites.** «Compras de divisas del BCRA» es la variación de reservas por compra de divisas que
    publica el BCRA, no un registro oficial de intervención; las series del Balance Cambiario llegan con unas semanas de rezago; el dólar CCL
    y el riesgo país vienen de una fuente de terceros que puede cambiar o fallar; y los saldos en pesos son nominales (conviene mirar variaciones).
13. **Cruzar el error del REM con una serie macro no prueba causalidad.** Son correlaciones descriptivas entre meses que no son independientes;
    con pocos meses o con unos pocos episodios de crisis, el resultado puede cambiar mucho al mover el período o el rezago.
""")
    if REPO_URL:
        st.markdown(f"Código y datos: {REPO_URL}")
    st.markdown(f"**Correcciones y comentarios:** {CONTACTO}" if CONTACTO else
                "**Correcciones y comentarios:** si encontrás un error, avisame por el mismo medio donde encontraste este link.")

st.markdown(
    f'<div class="rem-foot">Fuentes: REM y estadísticas monetarias (BCRA); INDEC y Balance Cambiario vía datos.gob.ar; CCL y riesgo país: ArgentinaDatos (no oficial). '
    f'Último relevamiento cargado: {esc(LONG["relevamiento"].max())}. Herramienta exploratoria hecha con ayuda de IA; '
    f'puede contener errores (ver «Metodología y límites»).<br>© 2026 MTaurus • @MTaurus_ok • Buenos Aires</div>', unsafe_allow_html=True)

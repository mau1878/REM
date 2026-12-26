"""
fetch_macro.py - Series macro-financieras para la pestaña «Contexto macro-financiero» de la app.

Genera data/macro.csv en formato largo (una fila por variable y mes):
    fecha (1er dia del mes), variable, valor, etiqueta, unidad, fuente, tipo, agregacion

Fuentes:
  * BCRA, API Estadisticas Monetarias v4.0 (series diarias -> se agregan a mes).
  * BCRA, API Sector Externo - Mercado de cambios v1: Balance Cambiario de los ultimos MC_MESES meses (sale antes que en
    datos.gob.ar). Si falla, queda lo de datos.gob.ar y lo ya guardado.
  * datos.gob.ar, API de Series de Tiempo (historia del Balance Cambiario y comercio exterior del INDEC, ya mensual; terminos de intercambio, trimestral).
  * ArgentinaDatos (terceros, NO oficial): dolar CCL, MEP (bolsa), blue y riesgo pais. Si falla, se conserva lo ya guardado.
  * FRED (St. Louis Fed, CSV abierto): IPC de EE.UU. (CPIAUCSL) y precios de cobre, soja y WTI. Cuenta como fuente de terceros.
  * FRED, series DIARIAS (promedio del mes): indice amplio del dolar (DTWEXBGS), real brasileño (DEXBZUS), tasa a 10 años de EE.UU. (DGS10),
    fed funds (DFF) y VIX (VIXCLS). Factores externos para el modulo dolar/.
  * data/manual/icg.csv (opcional, a mano): Indice de Confianza en el Gobierno (UTDT), columnas fecha,valor. Si no existe se omite.
  * data/actuals_monthly.csv (lo genera fetch_actuals.py antes en el workflow): IPC mensual de Argentina, que se encadena en un indice.
  * Derivadas: brechas CCL / MEP / blue contra el mayorista oficial (BCRA id 5) y tipo de cambio real bilateral con EE.UU.

Politica de errores (pensada para el workflow mensual):
  * Si falla una serie OFICIAL (BCRA / datos.gob.ar): no se escribe nada y el script termina con codigo 1
    (el Action falla y no commitea datos a medias).
  * Si falla una serie de TERCEROS (ArgentinaDatos, FRED, IPC local, comercio exterior INDEC): se conservan las filas previas de data/macro.csv y se avisa por pantalla.
  * Series oficiales con "fallback" (FAE_PRIV_EGRESOS): si la serie directa no llega se deriva de otras (egresos = ingresos - neta),
    contrastando contra lo guardado; si la derivada no replica lo guardado se conserva lo previo y se avisa (aborta solo si no hay nada previo).
  * Guardia de atraso: toda serie cuyo ultimo dato quede >= --max-atraso meses detras del dato mas reciente de su misma fuente genera un
    AVISO ATRASO (y una anotacion ::warning:: en GitHub Actions). Con --fail-on-atraso ademas el script termina con codigo 1 sin escribir.

Solo usa libreria estandar + pandas. Uso:
    python fetch_macro.py                 # actualiza data/macro.csv
    python fetch_macro.py --only COMPRAS_BCRA,RESERVAS_BRUTAS   # depuracion (no escribe, solo muestra)
    python fetch_macro.py --diagnose      # revisa todas las series de datos.gob.ar (filas, ultimo dato, metadatos, IDs candidatos); no escribe
    python fetch_macro.py --diagnose FAE_PRIV_EGRESOS,FMI_TOTAL   # idem, solo esas variables
Variable de entorno opcional BCRA_CA_BUNDLE: ruta a un bundle de certificados si el entorno no valida la cadena
de la API del BCRA (no se desactiva nunca la verificacion TLS).
"""
import argparse
import difflib
import io
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).parent / "data"
OUT = DATA / "macro.csv"
START = "2016-06-01"  # primer relevamiento del REM
UA = "rem-macro-fetch/1.0 (+https://github.com/mau1878/REM)"
BCRA = "https://api.bcra.gob.ar/estadisticas/v4.0/monetarias"
DATOS = "https://apis.datos.gob.ar/series/api/series/"
ARGDATOS = "https://api.argentinadatos.com/v1"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv"
BCRA_MC = "https://api.bcra.gob.ar/indicadorescambiarios/v1"  # mercado de cambios / balance cambiario
MC_MESES = 14  # meses recientes que se piden a BCRA_MC (cubre revisiones; la historia sale de datos.gob.ar)
# variable -> codigo de concepto del balance cambiario (USD mn)
MC_BALANCE = {
    "CC_CAMBIARIA": 1013, "CC_BIENES": 1014, "CC_SERVICIOS": 1017, "INTERESES_EGR": 1023, "RENTAS_ING": 1025, "RENTAS_EGR": 1026,
    "CK_CAMBIARIA": 2003, "CF_TOTAL": 3014, "IED_NETA": 3015, "PORTAFOLIO_NETO": 3018, "PRESTAMOS_ING": 3022,
    "PRESTAMOS_EGR": 3023, "FMI_TOTAL": 3024, "ORG_BILAT_TOTAL": 3027, "FAE_PRIV_NETA": 3030, "FAE_PRIV_INGRESOS": 3031,
    "FAE_PRIV_EGRESOS": 3032, "CANJE": 3033, "SF_FAE": 3034, "SP_FAE": 3035, "TITULOS_VALORES": 3036, "SP_OTRAS": 3037,
    "OTROS_NETOS": 3038,
}
# variable -> numero de sector del exportador (concepto 1002 de /sectores, en USD)
MC_SECTORES = {"COBROS_EXPO_TOTAL": 0, "COBROS_EXPO_GAS": 10, "COBROS_EXPO_METALES_COMUNES": 18, "COBROS_EXPO_MINERIA": 19,
               "COBROS_EXPO_AGRO": 20, "COBROS_EXPO_PETROLEO": 23}
ACTUALS = DATA / "actuals_monthly.csv"  # lo escribe fetch_actuals.py (serie IPC_MENSUAL, var. % mensual)
BLANDAS = ("argdatos", "fred", "fred_d", "manual", "local")  # fuentes cuya falla conserva lo previo en vez de abortar
ICA = "datos.gob.ar (INDEC, Intercambio Comercial Argentino)"
BALANCE_SECT = "datos.gob.ar (BCRA, Balance Cambiario: cobros y pagos por bienes, sectorial)"
MIN_MESES = 12  # una serie con menos meses que esto se considera fallida (respuesta vacia o truncada)
SEARCH = "https://apis.datos.gob.ar/series/api/search/"  # buscador de series de datos.gob.ar (solo para --diagnose)
ATRASO_MAX = 2  # meses de atraso (vs. el dato mas reciente de la misma fuente) desde los que se avisa

# tipo: stock | flujo | precio | indicador  (la pestaña lo usa para ofrecer transformaciones con sentido)
# agg: como se pasa de diario a mensual (last = ultimo dato del mes; sum; mean; none = ya es mensual)
SERIES = [
    # ---- BCRA (oficial)
    dict(var="RESERVAS_BRUTAS", src="bcra", id=1, agg="last", tipo="stock", unidad="USD mn",
         etiqueta="Reservas internacionales (fin de mes)"),
    dict(var="COMPRAS_BCRA", src="bcra", id=78, agg="sum", tipo="flujo", unidad="USD mn",
         etiqueta="Compras de divisas del BCRA (variación de reservas por compra de divisas, suma del mes)"),
    dict(var="BASE_MONETARIA", src="bcra", id=15, agg="last", tipo="stock", unidad="ARS mn",
         etiqueta="Base monetaria (fin de mes)"),
    dict(var="M2", src="bcra", id=109, agg="last", tipo="stock", unidad="ARS mn", etiqueta="M2 (fin de mes)"),
    dict(var="DEPOSITOS_USD_PRIV", src="bcra", id=108, agg="last", tipo="stock", unidad="USD mn",
         etiqueta="Depósitos en dólares del sector privado no financiero (fin de mes)"),
    dict(var="DEPOSITOS_PRIV_TOTAL", src="bcra", id=1526, agg="last", tipo="stock", unidad="ARS mn",
         etiqueta="Depósitos totales del sector privado (fin de mes)"),
    # ---- datos.gob.ar / Balance Cambiario (oficial, mensual, USD mn)
    dict(var="FAE_PRIV_NETA", src="datos", id="182.1_C_K_FINC_CINC_0_M_56", agg="none", tipo="flujo", unidad="USD mn",
         etiqueta="Formación de activos externos del sector privado no financiero (neta: ingresos − egresos; negativo = salida)"),
    dict(var="FAE_PRIV_INGRESOS", src="datos", id="182.1_C_K_FINC_CINC_0_M_57", agg="none", tipo="flujo", unidad="USD mn",
         etiqueta="Formación de activos externos del sector privado: ingresos"),
    dict(var="FAE_PRIV_EGRESOS", src="datos", id="182.1_C_K_FINC_CINC_NO_FINAN_0_M_56", agg="none", tipo="flujo",
         unidad="USD mn", fallback="ing_menos_neta",  # si la directa no llega: egresos = ingresos - neta (egresos en positivo)
         etiqueta="Formación de activos externos del sector privado: egresos"),
    # cuenta capital y financiera cambiaria: con que se financia la salida de dolares (IED, portafolio, deuda). Signo: positivo = entran dolares
    dict(var="CKF_TOTAL", src="datos", id="182.1_TOTAL_CUENRIA_0_M_41", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Total cuenta capital y financiera cambiaria"),
    dict(var="CF_TOTAL", src="datos", id="182.1_C_CAP_FINAANC_0_M_32", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Cuenta financiera cambiaria: total"),
    dict(var="CK_CAMBIARIA", src="datos", id="182.1_C_CAP_FINARIA_0_M_37", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Cuenta de capital cambiaria"),
    dict(var="IED_NETA", src="datos", id="182.1_C_K_FINANCTES_0_M_51", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Inversión directa de no residentes (total, neta)"),
    dict(var="PORTAFOLIO_NETO", src="datos", id="182.1_C_K_FINC_CTES_0_M_50", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Inversión de portafolio de no residentes (total, neta)"),
    dict(var="PRESTAMOS_ING", src="datos", id="182.1_C_K_FINC_CRED_0_M_53", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Préstamos financieros, títulos de deuda y líneas de crédito: ingresos"),
    dict(var="PRESTAMOS_EGR", src="datos", id="182.1_C_K_FINC_CRED_EGRE_0_M_52", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Préstamos financieros, títulos de deuda y líneas de crédito: egresos"),
    # desagregacion de «otros movimientos» de la cuenta financiera cambiaria
    dict(var="SP_OTRAS", src="datos", id="182.1_C_CAP_FINATO_0_M_54", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Otras operaciones del sector público (neto)"),
    dict(var="SP_FAE", src="datos", id="182.1_C_CAP_FINAICO_0_M_51", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Formación de activos externos del sector público"),
    dict(var="FMI_TOTAL", src="datos", id="182.1_C_CAP_FINAFMI_0_M_47", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Operaciones con el FMI (total)"),
    dict(var="ORG_BILAT_TOTAL", src="datos", id="182.1_C_K_FINC_CLAT_0_M_55", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Préstamos de otros organismos internacionales y bilaterales (total)"),
    dict(var="SF_FAE", src="datos", id="182.1_C_CAP_FINAGC_0_M_56", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Formación de activos externos del sector financiero (PGC)"),
    dict(var="TITULOS_VALORES", src="datos", id="182.1_C_CAP_FINARES_0_M_50", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Compra-venta de títulos valores"),
    dict(var="CANJE", src="datos", id="182.1_C_K_FINC_CEXT_0_M_43", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Operaciones de canje por transferencias con el exterior"),
    dict(var="OTROS_NETOS", src="datos", id="182.1_C_CAP_FINATOS_0_M_50", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Otros movimientos netos (Balance Cambiario)"),
    dict(var="RENTAS_ING", src="datos", id="182.1_C_CORR_INGTAS_0_M_58", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Utilidades y dividendos y otras rentas: ingresos"),
    dict(var="RENTAS_EGR", src="datos", id="182.1_C_CORR_INGTAS_DIV_0_M_57", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Utilidades y dividendos y otras rentas: egresos"),
    dict(var="INTERESES_EGR", src="datos", id="182.1_C_CORRIENTSES_0_M_46", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         etiqueta="Intereses: egresos"),
    dict(var="CC_CAMBIARIA", src="datos", id="182.1_TOTAL_CUENRIA_0_M_32", agg="none", tipo="flujo", unidad="USD mn",
         etiqueta="Total cuenta corriente cambiaria"),
    dict(var="CC_BIENES", src="datos", id="182.1_CUENTA_CORNES_0_M_39", agg="none", tipo="flujo", unidad="USD mn",
         etiqueta="Cuenta corriente cambiaria: total bienes"),
    dict(var="CC_SERVICIOS", src="datos", id="182.1_CUENTA_CORIOS_0_M_42", agg="none", tipo="flujo", unidad="USD mn",
         etiqueta="Cuenta corriente cambiaria: total servicios"),
    dict(var="DOLAR_OFICIAL", src="bcra", id=5, agg="mean", tipo="precio", unidad="ARS por USD",
         etiqueta="Dólar mayorista oficial, Com. A 3500 (promedio del mes)"),
    # ---- terceros (no oficial)
    dict(var="DOLAR_CCL", src="argdatos", id="contadoconliqui", agg="mean", tipo="precio", unidad="ARS por USD",
         etiqueta="Dólar CCL (promedio del mes, precio de venta)"),
    dict(var="DOLAR_MEP", src="argdatos", id="bolsa", agg="mean", tipo="precio", unidad="ARS por USD",
         etiqueta="Dólar MEP (promedio del mes, precio de venta; datos desde oct-2018)"),
    dict(var="DOLAR_BLUE", src="argdatos", id="blue", agg="mean", tipo="precio", unidad="ARS por USD",
         etiqueta="Dólar blue (promedio del mes, precio de venta)"),
    dict(var="IPC_EEUU", src="fred", id="CPIAUCSL", agg="none", tipo="precio", unidad="índice 1982-84=100",
         etiqueta="IPC de EE.UU., todos los ítems urbanos, desestacionalizado (índice, FRED CPIAUCSL; meses sin publicar se interpolan)"),
    dict(var="IPC_ARG", src="local", id="IPC_MENSUAL", agg="none", tipo="precio", unidad="índice (ene-2016 = 100)",
         etiqueta="IPC de Argentina: índice encadenado desde la variación mensual (BCRA / INDEC)"),
    # ---- comercio exterior (INDEC, Intercambio Comercial Argentino, via datos.gob.ar; mensual, USD mn). "soft": si falla, se conserva lo previo
    dict(var="EXPO_TOTAL", src="datos", id="74.3_IET_0_M_16", agg="none", tipo="flujo", unidad="USD mn", soft=True, fuente=ICA,
         etiqueta="Exportaciones de bienes, total (ICA)"),
    dict(var="IMPO_TOTAL", src="datos", id="74.3_IIT_0_M_25", agg="none", tipo="flujo", unidad="USD mn", soft=True, fuente=ICA,
         etiqueta="Importaciones de bienes, total (ICA)"),
    dict(var="EXPO_ENERGIA", src="datos", id="75.3_ITCE_0_M_30", agg="none", tipo="flujo", unidad="USD mn", soft=True, fuente=ICA,
         etiqueta="Exportaciones de combustibles y energía (FOB)"),
    dict(var="IMPO_COMBUSTIBLES", src="datos", id="74.3_IICL_0_M_42", agg="none", tipo="flujo", unidad="USD mn", soft=True, fuente=ICA,
         etiqueta="Importaciones de combustibles y lubricantes"),
    dict(var="EXPO_PRIMARIOS", src="datos", id="74.3_IEPP_0_M_35", agg="none", tipo="flujo", unidad="USD mn", soft=True, fuente=ICA,
         etiqueta="Exportaciones de productos primarios"),
    dict(var="EXPO_MOA", src="datos", id="74.3_IEMOA_0_M_48", agg="none", tipo="flujo", unidad="USD mn", soft=True, fuente=ICA,
         etiqueta="Exportaciones de manufacturas de origen agropecuario"),
    dict(var="EXPO_COBRE", src="datos", id="75.3_IEMCC_0_M_44", agg="none", tipo="flujo", unidad="USD mn", soft=True, fuente=ICA,
         etiqueta="Exportaciones de mineral de cobre y concentrados (FOB)"),
    dict(var="EXPO_PETROLEO", src="datos", id="75.3_IPC_0_M_18", agg="none", tipo="flujo", unidad="USD mn", soft=True, fuente=ICA,
         etiqueta="Exportaciones de petróleo crudo (FOB)"),
    dict(var="EXPO_GAS", src="datos", id="75.3_GPOH_0_M_32", agg="none", tipo="flujo", unidad="USD mn", soft=True, fuente=ICA,
         etiqueta="Exportaciones de gas de petróleo y otros hidrocarburos (FOB)"),
    dict(var="EXPO_METALES_PRECIOSOS", src="datos", id="75.3_IPMP_0_M_29", agg="none", tipo="flujo", unidad="USD mn", soft=True, fuente=ICA,
         etiqueta="Exportaciones de piedras y metales preciosos (FOB; en la práctica, sobre todo oro y plata)"),
    dict(var="EXPO_METALES_COMUNES", src="datos", id="75.3_IMCM_0_M_32", agg="none", tipo="flujo", unidad="USD mn", soft=True, fuente=ICA,
         etiqueta="Exportaciones de metales comunes y sus manufacturas (FOB; aluminio, acero, etc.)"),
    # ---- cobros de exportaciones por SECTOR del exportador (Balance Cambiario, BCRA via datos.gob.ar): la mineria incluye litio, oro, plata, cobre
    dict(var="COBROS_EXPO_MINERIA", src="datos", id="184.1_BIENES_COBRIA_0_M_21", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         fuente=BALANCE_SECT, etiqueta="Cobros de exportaciones: sector Minería"),
    dict(var="COBROS_EXPO_PETROLEO", src="datos", id="184.1_BIENES_COBLEO_0_M_22", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         fuente=BALANCE_SECT, etiqueta="Cobros de exportaciones: sector Petróleo"),
    dict(var="COBROS_EXPO_GAS", src="datos", id="184.1_BIENES_COBON_0_M_56", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         fuente=BALANCE_SECT, etiqueta="Cobros de exportaciones: sector Gas"),
    dict(var="COBROS_EXPO_METALES_COMUNES", src="datos", id="184.1_BIENES_COBION_0_M_41", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         fuente=BALANCE_SECT, etiqueta="Cobros de exportaciones: sector Metales comunes"),
    dict(var="COBROS_EXPO_AGRO", src="datos", id="184.1_BIENES_COBROS_0_M_36", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         fuente=BALANCE_SECT, etiqueta="Cobros de exportaciones: sector Oleaginosos y cerealeros"),
    dict(var="COBROS_EXPO_TOTAL", src="datos", id="184.1_BIENES_COBNES_0_M_35", agg="none", tipo="flujo", unidad="USD mn", soft=True,
         fuente=BALANCE_SECT, etiqueta="Cobros de exportaciones de bienes: total"),
    # ---- terminos de intercambio (INDEC, TRIMESTRAL: la fecha es el inicio del trimestre)
    dict(var="TERMINOS_INTERCAMBIO", src="datos", id="82.2_ITI_2004_T_27", agg="none", tipo="indicador", unidad="índice 2004=100",
         soft=True, atraso_ok=6, fuente="datos.gob.ar (INDEC, términos de intercambio)",
         etiqueta="Términos de intercambio (índice 2004=100, trimestral)"),
    # ---- precios internacionales (FRED, mensual, USD)
    dict(var="PRECIO_COBRE", src="fred", id="PCOPPUSDM", agg="none", tipo="precio", unidad="USD por tonelada",
         etiqueta="Precio internacional del cobre (FRED/FMI, promedio mensual)"),
    dict(var="PRECIO_SOJA", src="fred", id="PSOYBUSDM", agg="none", tipo="precio", unidad="USD por tonelada",
         etiqueta="Precio internacional de la soja (FRED/FMI, promedio mensual)"),
    dict(var="PRECIO_WTI", src="fred", id="MCOILWTICO", agg="none", tipo="precio", unidad="USD por barril",
         etiqueta="Petróleo WTI (FRED, promedio mensual)"),
    # ---- factores externos (FRED, series diarias -> promedio mensual) y confianza (manual)
    dict(var="DXY_AMPLIO", src="fred_d", id="DTWEXBGS", agg="mean", tipo="precio", unidad="índice ene-2006=100",
         etiqueta="Índice amplio del dólar de EE.UU. contra monedas de socios comerciales (FRED DTWEXBGS, promedio del mes)"),
    dict(var="BRL_USD", src="fred_d", id="DEXBZUS", agg="mean", tipo="precio", unidad="BRL por USD",
         etiqueta="Real brasileño por dólar (FRED DEXBZUS, promedio del mes; más alto = real más débil)"),
    dict(var="TASA_10Y_EEUU", src="fred_d", id="DGS10", agg="mean", tipo="indicador", unidad="%",
         etiqueta="Tasa del Tesoro de EE.UU. a 10 años (FRED DGS10, promedio del mes)"),
    dict(var="FED_FUNDS", src="fred_d", id="DFF", agg="mean", tipo="indicador", unidad="%",
         etiqueta="Tasa de fondos federales efectiva (FRED DFF, promedio del mes)"),
    dict(var="VIX", src="fred_d", id="VIXCLS", agg="mean", tipo="indicador", unidad="puntos",
         etiqueta="VIX, volatilidad implícita del S&P 500 (FRED VIXCLS, promedio del mes)"),
    dict(var="ICG_UTDT", src="manual", id="icg.csv", agg="none", tipo="indicador", unidad="puntos (0-5)", soft=True,
         fuente="UTDT, Índice de Confianza en el Gobierno (carga manual en data/manual/icg.csv)",
         etiqueta="Índice de Confianza en el Gobierno (UTDT; se carga a mano)"),
    dict(var="RIESGO_PAIS", src="argdatos", id="riesgo-pais", agg="last", tipo="indicador", unidad="pb",
         etiqueta="Riesgo país (fin de mes)"),
]
# derivadas: brecha contra el mayorista oficial, calculada dia a dia sobre dias habiles y luego promediada por mes
BRECHAS = [
    dict(var="BRECHA_CCL", base="DOLAR_CCL", agg="mean", tipo="indicador", unidad="%", src="derivada",
         etiqueta="Brecha entre dólar CCL y mayorista oficial (promedio del mes)"),
    dict(var="BRECHA_MEP", base="DOLAR_MEP", agg="mean", tipo="indicador", unidad="%", src="derivada",
         etiqueta="Brecha entre dólar MEP y mayorista oficial (promedio del mes)"),
    dict(var="BRECHA_BLUE", base="DOLAR_BLUE", agg="mean", tipo="indicador", unidad="%", src="derivada",
         etiqueta="Brecha entre dólar blue y mayorista oficial (promedio del mes)"),
]
# tipo de cambio real BILATERAL con EE.UU.: dolar * IPC EE.UU. / IPC Argentina, reescalado para que el promedio de todo el
# periodo comun valga 100 (100 = nivel promedio 2016-hoy; mas alto = dolar mas caro en terminos reales; mas bajo = mas barato)
TCR = [
    dict(var="TCR_OFICIAL", base="DOLAR_OFICIAL", agg="none", tipo="precio", unidad="índice (promedio del período = 100)",
         src="derivada", fuente="Calculada: mayorista (BCRA) × IPC EE.UU. (FRED) ÷ IPC Argentina (BCRA/INDEC)",
         etiqueta="Tipo de cambio real bilateral con EE.UU., dólar mayorista oficial (promedio del período = 100)"),
    dict(var="TCR_CCL", base="DOLAR_CCL", agg="none", tipo="precio", unidad="índice (promedio del período = 100)",
         src="derivada", fuente="Calculada: CCL (ArgentinaDatos) × IPC EE.UU. (FRED) ÷ IPC Argentina (BCRA/INDEC)",
         etiqueta="Tipo de cambio real bilateral con EE.UU., dólar CCL (promedio del período = 100)"),
]
OFICIAL = "DOLAR_OFICIAL"  # mayorista de referencia (insumo de las brechas)


# ---------------------------------------------------------------- HTTP
INSECURE = False  # solo con --insecure; afecta unicamente a api.bcra.gob.ar (cadena SSL incompleta)


def http_json(url, params=None, retries=4, timeout=60, texto=False):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    cafile = os.environ.get("BCRA_CA_BUNDLE")
    ctx = ssl.create_default_context(cafile=cafile) if cafile else ssl.create_default_context()
    if INSECURE and urllib.parse.urlparse(url).hostname == "api.bcra.gob.ar":
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/csv" if texto else "application/json"})
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                cuerpo = r.read().decode("utf-8")
                return cuerpo if texto else json.loads(cuerpo)
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 401, 403, 404):  # error del cliente: reintentar no ayuda
                break
        except Exception as e:  # noqa: BLE001 - red, timeout, JSON truncado
            last = e
        time.sleep(2 ** i)
    raise RuntimeError(f"{url} -> {last}")


# ---------------------------------------------------------------- descargas (devuelven pd.Series indexada por fecha)
def _to_series(pairs):
    d = {pd.Timestamp(f): float(v) for f, v in pairs if v is not None}
    if not d:  # respuesta vacia: serie vacia pero con indice de fechas (falla luego por MIN_MESES, con mensaje claro)
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    return pd.Series(d).sort_index()


def fetch_bcra(var_id, start, end):
    pairs, offset, total = [], 0, None
    for _ in range(60):  # tope de paginas: evita bucles si la API cambia
        j = http_json(f"{BCRA}/{var_id}", {"desde": start, "hasta": end, "limit": 1000, "offset": offset})
        res = j.get("results")
        det = (res[0].get("detalle") if res else j.get("detalle")) or []
        pairs += [(d["fecha"], d["valor"]) for d in det]
        total = (j.get("metadata", {}).get("resultset", {}) or {}).get("count", len(pairs))
        offset += len(det)
        if not det or offset >= total:
            break
    return _to_series(pairs)


def fetch_datos(series_id, start):
    j = http_json(DATOS, {"ids": series_id, "start_date": start[:7], "limit": 1000, "format": "json"})
    return _to_series([(r[0], r[1]) for r in j.get("data", [])])


def fetch_argdatos(kind, start):
    if kind in ("contadoconliqui", "bolsa", "blue"):
        rows = http_json(f"{ARGDATOS}/cotizaciones/dolares/{kind}")
        pairs = [(r["fecha"], r.get("venta")) for r in rows]
    else:  # riesgo pais
        rows = http_json(f"{ARGDATOS}/finanzas/indices/riesgo-pais")
        pairs = [(r["fecha"], r.get("valor")) for r in rows]
    s = _to_series(pairs)
    return s[s.index >= pd.Timestamp(start)]


def fetch_fred(series_id, start):
    """CSV abierto de FRED (sin clave). Primera columna = fecha, segunda = valor ('.' = sin dato)."""
    txt = http_json(FRED, {"id": series_id, "cosd": start}, texto=True)
    df = pd.read_csv(io.StringIO(txt))
    df = df.iloc[:, :2]
    df.columns = ["fecha", "valor"]
    df["valor"] = pd.to_numeric(df["valor"], errors="coerce")
    ser = _to_series(zip(df["fecha"], df["valor"].where(df["valor"].notna(), None)))
    if len(ser) < 2:
        return ser
    full = ser.asfreq("MS")  # meses que FRED no publico (p. ej. oct-2025, cierre del gobierno de EE.UU.) quedan NaN
    huecos = full[full.isna()].index
    if len(huecos):
        # interpolacion geometrica (tasa constante) solo entre dos datos reales y hasta 2 meses seguidos
        full = np.exp(np.log(full).interpolate(limit=2, limit_area="inside"))
        rellenados = [f"{t:%Y-%m}" for t in huecos if full.loc[t] == full.loc[t]]
        print(f"AVISO {series_id}: meses sin dato en FRED, interpolados: {', '.join(rellenados) or 'ninguno'}")
    return full.dropna()


def fetch_fred_daily(series_id, start):
    """Serie DIARIA de FRED (sin clave). Sin interpolar: los dias sin dato ('.') se descartan y to_monthly() promedia el mes."""
    txt = http_json(FRED, {"id": series_id, "cosd": start}, texto=True)
    df = pd.read_csv(io.StringIO(txt)).iloc[:, :2]
    df.columns = ["fecha", "valor"]
    df["valor"] = pd.to_numeric(df["valor"], errors="coerce")
    df = df.dropna()
    return _to_series(zip(df["fecha"], df["valor"]))


def fetch_manual(nombre, start):
    """CSV a mano en data/manual/<nombre> con columnas fecha,valor (cualquier dia del mes; se pasa a inicio de mes)."""
    path = DATA / "manual" / nombre
    if not path.exists():
        raise RuntimeError(f"no existe {path} (opcional: cargar fecha,valor mensual)")
    df = pd.read_csv(path)
    df.columns = [c.strip().lower() for c in df.columns]
    df["valor"] = pd.to_numeric(df["valor"], errors="coerce")
    df = df.dropna(subset=["valor"])
    f = pd.to_datetime(df["fecha"]).dt.to_period("M").dt.to_timestamp()
    return pd.Series(df["valor"].values, index=f).groupby(level=0).last().sort_index()


def fetch_ipc_local(_id, _start):
    """Indice de precios de Argentina: encadena la variacion mensual de data/actuals_monthly.csv (serie IPC_MENSUAL, columna 'ultimo').
    Base ene-2016 = 100. Es un indice propio (empalme BCRA/INDEC): sirve para cocientes y variaciones, no como cifra oficial de nivel."""
    if not ACTUALS.exists():
        raise RuntimeError(f"falta {ACTUALS} (correr fetch_actuals.py antes)")
    a = pd.read_csv(ACTUALS)
    a = a[a["serie"] == "IPC_MENSUAL"].copy()
    if a.empty:
        raise RuntimeError("actuals_monthly.csv no tiene la serie IPC_MENSUAL")
    a["mes"] = pd.to_datetime(a["periodo"]).dt.to_period("M").dt.to_timestamp()
    v = a.drop_duplicates("mes", keep="last").set_index("mes")["ultimo"].astype(float).sort_index()
    v = v.asfreq("MS")
    if v.isna().any():  # un hueco rompe el encadenado: mejor fallar que inventar
        raise RuntimeError("IPC_MENSUAL con meses faltantes: " + ", ".join(f"{t:%Y-%m}" for t in v[v.isna()].index[:6]))
    idx = 100.0 * (1.0 + v / 100.0).cumprod()
    return idx[idx.index >= pd.Timestamp(_start)]


def _mc_filas(o, sector=None):
    """Recorre el JSON de BCRA_MC (arbol de rubros / sectores) y devuelve (sector, codigo, monto) sin depender del envoltorio."""
    if isinstance(o, list):
        for x in o:
            yield from _mc_filas(x, sector)
    elif isinstance(o, dict):
        sector = o.get("sector", sector)
        if "codigo" in o and "monto" in o:
            try:
                yield sector, int(o["codigo"]), float(o["monto"])
            except (TypeError, ValueError):
                pass
        for x in o.values():
            if isinstance(x, (dict, list)):
                yield from _mc_filas(x, sector)


def fetch_mc(today):
    """Balance cambiario reciente desde la API del BCRA: {variable: pd.Series en USD mn}. Un mes sin publicar llega vacio o
    todo en cero y se descarta. Nunca aborta: si falla, se usa datos.gob.ar y lo ya guardado."""
    acum, errores = {}, 0
    fin = pd.Timestamp(today).to_period("M")
    for k in range(MC_MESES, 0, -1):
        per = fin - k
        p = f"{per.year}{per.month:02d}"
        try:
            bal = {c: m for _, c, m in _mc_filas(http_json(f"{BCRA_MC}/balance", {"periodo": p}, retries=2))}
            if not any(bal.values()):
                continue
            vals = {v: bal[c] for v, c in MC_BALANCE.items() if c in bal}
            if "CF_TOTAL" in vals and "CK_CAMBIARIA" in vals:
                vals["CKF_TOTAL"] = vals["CF_TOTAL"] + vals["CK_CAMBIARIA"]
        except Exception as e:  # noqa: BLE001
            print(f"AVISO BCRA_MC balance {p}: {e}")
            errores += 1
            if errores >= 3:
                break
            continue
        try:
            filas = _mc_filas(http_json(f"{BCRA_MC}/sectores", {"periodo": p, "codigoConcepto": 1002}, retries=2))
            sec = {int(s): m for s, c, m in filas if c == 1002 and s is not None}
            if sec.get(0):
                vals.update({v: sec[n] / 1e6 for v, n in MC_SECTORES.items() if n in sec})
        except Exception as e:  # noqa: BLE001
            print(f"AVISO BCRA_MC sectores {p}: {e}")
        for v, x in vals.items():
            acum.setdefault(v, {})[per.to_timestamp()] = x
    out = {v: pd.Series(d).sort_index() for v, d in acum.items()}
    if out:
        print(f"BCRA_MC: balance cambiario hasta {max(s.index.max() for s in out.values()):%Y-%m}")
    return out


def fetch_balance(sp, mc, cache):
    """Serie del balance cambiario: manda BCRA_MC, despues datos.gob.ar y por ultimo lo guardado."""
    v = sp["var"]
    try:
        datos = fetch_datos(sp["id"], START)
    except Exception:  # noqa: BLE001
        if v not in mc:
            raise
        datos = _to_series([])
    if v not in mc:
        previo = cache[cache["variable"] == v].set_index("fecha")["valor"] if len(cache) else None
        # meses que solo trajo BCRA_MC en una corrida anterior (datos.gob.ar todavia no los tiene)
        if previo is not None and len(datos) and v in MC_BALANCE.keys() | MC_SECTORES.keys() | {"CKF_TOTAL"}:
            datos = datos.combine_first(previo[previo.index > datos.index.max()])
        return datos
    s = mc[v].combine_first(datos)
    if len(cache):
        s = s.combine_first(cache[cache["variable"] == v].set_index("fecha")["valor"])
    return s.sort_index()


# ---------------------------------------------------------------- agregacion mensual
def to_monthly(s, agg, today):
    """Diario -> mensual (inicio de mes). Se descarta el mes en curso: un mes incompleto no es comparable."""
    s = s.sort_index()
    if agg != "none":
        g = s.resample("MS")
        s = {"last": g.last, "mean": g.mean}.get(agg, lambda: g.sum(min_count=1))()
    s = s.dropna()
    s.index = s.index.to_period("M").to_timestamp()  # inicio de mes (datos.gob.ar ya viene asi)
    return s[s.index < pd.Timestamp(today).to_period("M").to_timestamp()]


def brecha_mensual(ccl, tcm, today):
    d = pd.concat([ccl.rename("ccl"), tcm.rename("tcm")], axis=1, join="inner").dropna()  # solo dias con mayorista
    return to_monthly((d["ccl"] / d["tcm"] - 1.0) * 100.0, "mean", today)


# ---------------------------------------------------------------- guardia de atraso
def chequear_atraso(got, frescas, meta, max_atraso):
    """Series cuyo ultimo dato queda >= max_atraso meses detras del dato mas reciente de su misma fuente (o, si es la unica de su
    fuente, de todas las frescas). Detecta tanto series conservadas del CSV previo (la descarga fallo) como series que la API
    sigue devolviendo pero dejaron de actualizarse. Devuelve [(var, ultimo, atraso_meses, referencia, fresca)]."""
    ult = {v: pd.Timestamp(s.index.max()) for v, s in got.items() if len(s) and meta.get(v, {}).get("src") != "derivada"}
    por_src = {}
    for v in frescas:
        if v in ult:
            por_src.setdefault(meta[v]["src"], []).append(ult[v])
    if not por_src:
        return []
    ref_global = max(max(x) for x in por_src.values())
    out = []
    for v, u in sorted(ult.items()):
        m = meta[v]
        ref = max(por_src[m["src"]]) if m["src"] in por_src else ref_global
        lag = (ref.year - u.year) * 12 + (ref.month - u.month)
        if lag >= max(1, m.get("atraso_ok", max_atraso)):
            out.append((v, u, lag, ref, v in frescas))
    return out


# ---------------------------------------------------------------- diagnostico (--diagnose)
def _campo_meta(j):
    """(descripcion, is_updating, time_index_end) del bloque 'meta' de metadata=full; tolera cambios de forma de la respuesta."""
    for blk in j.get("meta") or []:
        f = blk.get("field") if isinstance(blk, dict) else None
        if f:
            return f.get("description") or f.get("title"), f.get("is_updating"), f.get("time_index_end")
    return None, None, None


def _candidatos(sp, n=6):
    """IDs parecidos segun el buscador de datos.gob.ar: primero los del mismo prefijo de dataset, luego por similitud de descripcion."""
    prefijo = sp["id"].split("_")[0].split(".")[0] + "."
    clave = " ".join(w for w in sp["etiqueta"].replace("(", " ").replace(")", " ").replace(":", " ").split() if len(w) > 3)[:120]
    vistos = {}
    for q in dict.fromkeys([sp["etiqueta"], clave]):
        try:
            j = http_json(SEARCH, {"q": q, "limit": 50})
        except Exception as e:  # noqa: BLE001
            print(f"      (busqueda fallo: {e})")
            continue
        for it in j.get("data", []):
            f = it.get("field") or {}
            if f.get("id"):
                vistos[f["id"]] = it

    def desc(it):
        f = it["field"]
        return (f.get("description") or f.get("title") or "")

    orden = sorted(vistos.values(), key=lambda it: (not it["field"]["id"].startswith(prefijo),
                                                    -difflib.SequenceMatcher(None, desc(it).lower(), sp["etiqueta"].lower()).ratio()))
    return orden[:n], vistos.get(sp["id"])


def _sonda(sp):
    """Para una serie que el catalogo da por existente pero cuyo pedido devuelve 0 filas: prueba variantes del pedido y cuenta filas.
    Sirve para distinguir un parametro conflictivo (start_date, limit...) de un problema del lado de la API."""
    base = {"ids": sp["id"], "format": "json"}
    variantes = [
        ("sin start_date, limit=1000", dict(base, limit=1000)),
        ("start_date=2016-06-01, end_date=2026-08-01", dict(base, start_date="2016-06-01", end_date="2026-08-01", limit=1000)),
        ("ultimos 5 (sort=desc)", dict(base, limit=5, sort="desc")),
        ("start_date=2020-01", dict(base, start_date="2020-01", limit=1000)),
        ("pedido original con metadata=none", dict(base, start_date=START[:7], limit=1000, metadata="none")),
    ]
    for k, (nombre, p) in enumerate(variantes):
        try:
            j = http_json(DATOS, p)
            data = j.get("data", [])
            ok = [r for r in data if len(r) > 1 and r[1] is not None]
            print(f"    sonda {nombre:<44} filas={len(data):>4} con valor={len(ok):>4} ultimo={ok[-1][0][:7] if ok else '-'}")
            if k == 0:
                print(f"          claves de la respuesta: {sorted(j)}; params eco: {json.dumps(j.get('params'))[:160]}")
        except Exception as e:  # noqa: BLE001
            print(f"    sonda {nombre:<44} ERROR {e}")
    try:
        txt = http_json(DATOS, dict(base, start_date=START[:7], limit=1000, format="csv"), texto=True)
        lineas = txt.strip().splitlines()
        print(f"    sonda format=csv                                  lineas={len(lineas)} primeras={lineas[:2]}")
    except Exception as e:  # noqa: BLE001
        print(f"    sonda format=csv                                  ERROR {e}")


def diagnose(vars_):
    """Para cada serie de datos.gob.ar: filas devueltas, filas con valor, primer/ultimo dato, metadatos de la API y, si la serie esta
    vacia o atrasada, IDs candidatos. No escribe nada."""
    sel = [sp for sp in SERIES if sp["src"] == "datos" and (vars_ is None or sp["var"] in vars_)]
    if not sel:
        print("--diagnose: ninguna variable de datos.gob.ar coincide con la lista pedida")
        return 1
    res = []
    for sp in sel:
        r = dict(sp=sp)
        try:
            j = http_json(DATOS, {"ids": sp["id"], "start_date": START[:7], "limit": 1000, "format": "json", "metadata": "full"})
            data = j.get("data", [])
            con = [(f, v) for f, v in data if v is not None]
            r.update(n=len(data), n_ok=len(con), primero=con[0][0][:7] if con else None,
                     ultimo=con[-1][0][:7] if con else None, meta=_campo_meta(j))
        except Exception as e:  # noqa: BLE001
            r["error"] = str(e)
        res.append(r)
    ref = max((r["ultimo"] for r in res if r.get("ultimo")), default=None)
    print(f"Referencia: dato mas reciente entre las series revisadas = {ref}\n")
    print(f"{'variable':<28}{'estado':<12}{'filas':>6}{'con valor':>10}  {'primero':<8}{'ultimo':<8} id")
    malas = []
    for r in res:
        sp = r["sp"]
        if "error" in r:
            estado = "ERROR"
        elif r["n"] == 0:
            estado = "SIN FILAS"
        elif r["n_ok"] == 0:
            estado = "SOLO NULOS"
        elif r["n_ok"] < MIN_MESES:
            estado = "POCOS"
        elif (pd.Period(ref, "M") - pd.Period(r["ultimo"], "M")).n >= max(1, sp.get("atraso_ok", ATRASO_MAX)):
            estado = "ATRASADA"
        else:
            estado = "OK"
        r["estado"] = estado
        print(f"{sp['var']:<28}{estado:<12}{r.get('n', '-'):>6}{r.get('n_ok', '-'):>10}  "
              f"{(r.get('primero') or '-'):<8}{(r.get('ultimo') or '-'):<8} {sp['id']}")
        if estado != "OK":
            malas.append(r)
    for r in malas:
        sp = r["sp"]
        print(f"\n=== {sp['var']} [{r['estado']}] id={sp['id']}")
        print(f"    etiqueta configurada: {sp['etiqueta']}")
        if "error" in r:
            print(f"    error: {r['error']}")
        else:
            d, upd, fin = r["meta"]
            print(f"    API dice: descripcion={d!r} is_updating={upd} time_index_end={fin}")
        print("    candidatos (mismo prefijo primero):")
        cands, propio = _candidatos(sp)
        for it in cands:
            f = it["field"]
            marca = "*" if f["id"] == sp["id"] else " "
            print(f"     {marca} {f['id']:<40} fin={f.get('time_index_end')} act={f.get('is_updating')}  {(f.get('description') or f.get('title') or '')[:90]}")
        if propio:  # URLs de la distribucion (p. ej. el CSV completo), por si hay que leer la serie de ahi
            for blk in ("distribution", "dataset"):
                for k, v in (propio.get(blk) or {}).items():
                    if isinstance(v, str) and v.startswith("http"):
                        print(f"    {blk}.{k}: {v}")
        if r.get("estado") == "SIN FILAS":
            _sonda(sp)
    print(f"\n{len(res) - len(malas)} OK, {len(malas)} con problemas")
    return 0


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="lista de variables separadas por coma (depuracion: no escribe el CSV)")
    ap.add_argument("--today", default=str(date.today()), help="fecha de referencia YYYY-MM-DD (default: hoy)")
    ap.add_argument("--insecure", action="store_true", help="no verifica SSL, solo para api.bcra.gob.ar (igual que fetch_actuals.py)")
    ap.add_argument("--diagnose", nargs="?", const="*", metavar="VARS",
                    help="revisa las series de datos.gob.ar (todas, o las indicadas separadas por coma): filas, ultimo dato, "
                         "metadatos de la API e IDs candidatos; no escribe nada")
    ap.add_argument("--max-atraso", type=int, default=ATRASO_MAX,
                    help=f"meses de atraso (vs. el dato mas reciente de la misma fuente) desde los que se avisa (default {ATRASO_MAX})")
    ap.add_argument("--fail-on-atraso", action="store_true",
                    help="si hay series atrasadas, termina con codigo 1 sin escribir data/macro.csv (default: solo avisa)")
    args = ap.parse_args(argv)
    global INSECURE
    INSECURE = args.insecure
    if args.diagnose is not None:
        return diagnose(None if args.diagnose == "*" else set(args.diagnose.split(",")))
    today, end = args.today, args.today
    only = set(args.only.split(",")) if args.only else None

    cache = pd.read_csv(OUT, parse_dates=["fecha"]) if OUT.exists() else pd.DataFrame()
    got, daily, frescas, pendientes, fuentes_extra = {}, {}, set(), [], {}
    fallos_oficiales, avisos = [], []
    mc = fetch_mc(today)

    for sp in SERIES:
        v = sp["var"]
        if only and v not in only and not any(b["var"] in only and b["base"] == v for b in BRECHAS + TCR) \
                and not (v == OFICIAL and any(b["var"] in only for b in BRECHAS + TCR)) \
                and not (v in ("IPC_EEUU", "IPC_ARG") and any(t["var"] in only for t in TCR)):
            continue
        try:
            if sp["src"] == "bcra":
                raw = fetch_bcra(sp["id"], START, end)
            elif sp["src"] == "datos":
                raw = fetch_balance(sp, mc, cache)
                if v in mc:
                    fuentes_extra[v] = "BCRA (Mercado de cambios, API); historia: datos.gob.ar"
            elif sp["src"] == "fred":
                raw = fetch_fred(sp["id"], START)
            elif sp["src"] == "fred_d":
                raw = fetch_fred_daily(sp["id"], START)
            elif sp["src"] == "manual":
                raw = fetch_manual(sp["id"], START)
            elif sp["src"] == "local":
                raw = fetch_ipc_local(sp["id"], START)
            else:
                raw = fetch_argdatos(sp["id"], START)
            daily[v] = raw
            m = to_monthly(raw, sp["agg"], today)
            # Si la fuente dejo de devolver meses que ya teniamos guardados (huecos dentro del rango), se conservan los previos:
            # un hueco nuevo en la API no debe borrar historia (datos.gob.ar devolvio series con ~50% de meses vacios).
            prev_s = cache[cache["variable"] == v].set_index("fecha")["valor"] if len(cache) else None
            if prev_s is not None and len(prev_s) and len(m):
                faltan = [t for t in prev_s.index.difference(m.index) if m.index.min() <= t <= m.index.max()]
                if faltan:
                    m = m.combine_first(prev_s.loc[faltan]).sort_index()
                    avisos.append(f"{v}: la fuente no devolvio {len(faltan)} meses ya guardados dentro del rango; se conservan los previos")
            if len(m) < MIN_MESES:
                raise RuntimeError(f"solo {len(m)} meses con datos (minimo {MIN_MESES})")
            got[v] = m
            frescas.add(v)
            print(f"OK   {v:<22} {len(m):>3} meses  {m.index.min():%Y-%m} -> {m.index.max():%Y-%m}  ult={m.iloc[-1]:,.2f}")
        except Exception as e:  # noqa: BLE001
            if sp["src"] in BLANDAS or sp.get("soft"):
                prev = cache[cache["variable"] == v] if len(cache) else pd.DataFrame()
                if len(prev):
                    got[v] = prev.set_index("fecha")["valor"]
                    avisos.append(f"{v}: fallo ({e}); se conservan {len(prev)} filas previas")
                else:
                    avisos.append(f"{v}: fallo ({e}) y no hay datos previos; se omite")
            elif sp.get("fallback"):
                pendientes.append((sp, str(e)))
            else:
                fallos_oficiales.append(f"{v}: {e}")

    # series oficiales con respaldo: si la directa no llego, se deriva de otras que si llegaron y se contrasta con lo guardado.
    # Orden de preferencia: directa -> derivada (si replica lo guardado) -> filas previas (aviso) -> abortar (no hay nada previo)
    for sp, err in pendientes:
        v = sp["var"]
        prev = cache[cache["variable"] == v] if len(cache) else pd.DataFrame()
        try:
            if sp["fallback"] != "ing_menos_neta":
                raise RuntimeError(f"respaldo desconocido: {sp['fallback']}")
            if "FAE_PRIV_INGRESOS" not in frescas or "FAE_PRIV_NETA" not in frescas:
                raise RuntimeError("ingresos/neta no llegaron frescos")
            d = (got["FAE_PRIV_INGRESOS"] - got["FAE_PRIV_NETA"]).dropna()  # egresos (positivo) = ingresos - neta
            if len(d) < MIN_MESES:
                raise RuntimeError(f"solo {len(d)} meses derivados")
            if len(prev):
                prev_s = prev.set_index("fecha")["valor"]
                comunes = d.index.intersection(prev_s.index)
                if len(comunes):
                    dif = (d.loc[comunes] - prev_s.loc[comunes]).abs().max()
                    print(f"CHEQ {v}: derivada vs guardada en {len(comunes)} meses, dif. max = {dif:,.2f} USD mn")
                    if dif > 1.0:
                        raise RuntimeError(f"la derivada no replica lo guardado (dif. max {dif:,.2f}); revisar signo o definicion")
            got[v] = d
            fuentes_extra[v] = "Calculada: ingresos - neta (datos.gob.ar, Balance Cambiario); la serie directa no devolvio datos"
            avisos.append(f"{v}: la serie directa fallo ({err}); se deriva de ingresos - neta")
            print(f"OK   {v:<22} {len(d):>3} meses  {d.index.min():%Y-%m} -> {d.index.max():%Y-%m}  ult={d.iloc[-1]:,.2f}  (derivada)")
        except Exception as e2:  # noqa: BLE001
            if len(prev):
                got[v] = prev.set_index("fecha")["valor"]
                avisos.append(f"{v}: fallo ({err}); respaldo no aplicable ({e2}); se conservan {len(prev)} filas previas")
            else:
                fallos_oficiales.append(f"{v}: {err} | respaldo: {e2}")

    # brechas contra el mayorista (si falla el dolar de terceros se conserva la brecha previa)
    for b in BRECHAS:
        bv = b["var"]
        if only and bv not in only:
            continue
        if b["base"] in daily and OFICIAL in daily:
            try:
                br = brecha_mensual(daily[b["base"]], daily[OFICIAL], today)
                if len(br) < MIN_MESES:
                    raise RuntimeError(f"solo {len(br)} meses")
                got[bv] = br
                print(f"OK   {bv:<22} {len(br):>3} meses  {br.index.min():%Y-%m} -> {br.index.max():%Y-%m}  ult={br.iloc[-1]:,.2f}")
            except Exception as e:  # noqa: BLE001
                avisos.append(f"{bv}: fallo ({e}); se omite")
        else:
            prev = cache[cache["variable"] == bv] if len(cache) else pd.DataFrame()
            if len(prev):
                got[bv] = prev.set_index("fecha")["valor"]
            avisos.append(f"{bv}: sin {b['base']} nuevo; " + ("se conserva la previa" if len(prev) else "se omite"))

    # tipo de cambio real bilateral (promedio del periodo comun = 100). Si falta algun insumo se conserva el valor previo.
    for t in TCR:
        tv = t["var"]
        if only and tv not in only:
            continue
        try:
            if not all(k in got for k in (t["base"], "IPC_EEUU", "IPC_ARG")):
                raise RuntimeError("falta algun insumo (" + ", ".join(k for k in (t["base"], "IPC_EEUU", "IPC_ARG") if k not in got) + ")")
            d = pd.concat([got[t["base"]].rename("d"), got["IPC_EEUU"].rename("us"), got["IPC_ARG"].rename("ar")],
                          axis=1, join="inner").dropna()
            if len(d) < MIN_MESES:
                raise RuntimeError(f"solo {len(d)} meses en comun")
            r = d["d"] * d["us"] / d["ar"]
            got[tv] = 100.0 * r / r.mean()
            print(f"OK   {tv:<22} {len(r):>3} meses  {r.index.min():%Y-%m} -> {r.index.max():%Y-%m}  ult={got[tv].iloc[-1]:,.1f} (prom.=100)")
        except Exception as e:  # noqa: BLE001
            prev = cache[cache["variable"] == tv] if len(cache) else pd.DataFrame()
            if len(prev):
                got[tv] = prev.set_index("fecha")["valor"]
            avisos.append(f"{tv}: {e}; " + ("se conserva la previa" if len(prev) else "se omite"))

    meta = {s["var"]: s for s in SERIES + BRECHAS + TCR}
    atrasadas = [] if only else chequear_atraso(got, frescas, meta, max(1, args.max_atraso))
    for v, u, lag, ref, fresca in atrasadas:
        msg = (f"ATRASO {v}: ultimo dato {u:%Y-%m}, {lag} meses detras de su fuente ({ref:%Y-%m}); "
               + ("la API devuelve datos pero no se actualiza" if fresca else "se conservo del CSV previo (la descarga fallo)"))
        avisos.append(msg)
        if os.environ.get("GITHUB_ACTIONS"):
            print(f"::warning title=fetch_macro atraso::{msg}")  # anotacion visible en el resumen del run
    for a in avisos:
        print("AVISO", a)
    if fallos_oficiales:
        print("\nERROR: fallaron series oficiales; NO se escribe data/macro.csv:", file=sys.stderr)
        for f in fallos_oficiales:
            print("  -", f, file=sys.stderr)
        return 1
    if atrasadas and args.fail_on_atraso:
        print(f"\nERROR: --fail-on-atraso: {len(atrasadas)} series atrasadas; NO se escribe data/macro.csv", file=sys.stderr)
        return 1
    if only:
        print("\n(--only: no se escribe el CSV)")
        return 0

    fuente = {"bcra": "BCRA", "datos": "datos.gob.ar (Balance Cambiario, BCRA)", "argdatos": "ArgentinaDatos (terceros)",
              "derivada": "Calculada: CCL (ArgentinaDatos) / mayorista (BCRA)",
              "fred": "FRED (St. Louis Fed)", "fred_d": "FRED (St. Louis Fed)", "manual": "Carga manual", "local": "BCRA (IPC mensual, encadenado)"}
    frames = []
    for v, s in got.items():
        d = pd.DataFrame({"fecha": pd.to_datetime(s.index), "variable": v, "valor": s.values})
        m = meta[v]
        d["etiqueta"], d["unidad"], d["fuente"] = m["etiqueta"], m["unidad"], fuentes_extra.get(v) or m.get("fuente") or fuente[m["src"]]
        d["tipo"], d["agregacion"] = m["tipo"], m["agg"]
        frames.append(d)
    out = pd.concat(frames, ignore_index=True).sort_values(["variable", "fecha"])
    DATA.mkdir(exist_ok=True)
    out.to_csv(OUT, index=False)
    print(f"\nEscrito {OUT} ({len(out)} filas, {out['variable'].nunique()} variables, hasta {out['fecha'].max():%Y-%m})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

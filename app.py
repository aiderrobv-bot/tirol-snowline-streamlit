"""
Tirol Ski Resort Snow-Line Exposure & Venue Density -- Streamlit companion app.

Same underlying data as the MapLibre web map (tirol_snowline_results.parquet),
built as an internal/exploratory view with filters and a data table -- the
MapLibre map is the public-facing product, this is for slicing the data.

Run with:
    streamlit run app.py
"""

import geopandas as gpd
import pandas as pd
import streamlit as st
import folium
from branca.element import Template, MacroElement
from streamlit_folium import st_folium

st.set_page_config(page_title="Tirol Snow-Line Exposure", layout="wide")

DATA_PATH = "tirol_snowline_results.parquet"
MIN_DENSITY_AREA_KM2 = 1  # matches the notebook's MIN_AREA_KM2 filter

METRIC_INFO = {
    "pct_below_1800m": {
        "heading": "Tirol Ski Resort Snow-Line Exposure",
        "description": (
            "123 official ski areas in Tirol, Austria. Snow-line exposure measures the "
            "share of mapped piste terrain below the 1800m snow-reliability threshold "
            "— use it to judge how likely a resort is to have reliable snow for your "
            "travel month. Weather varies year to year, but as a rough guide: January "
            "is snow-safe at any exposure level; February, look for under 50% exposure; "
            "March, under 25%; December and April, stick to under 10% for the safest bet."
        ),
    },
    "venue_density_per_km2": {
        "heading": "Tirol Ski Resort On-Mountain Venue Density",
        "description": (
            "123 official ski areas in Tirol, Austria. Venue density counts restaurants "
            "and bars within 100m of a mapped piste, normalized by resort area — higher "
            "density means easier access to après-ski. Pair this with the snow-line "
            "exposure view: a resort that's snow-safe for your travel month and has a "
            "high venue density is a strong pick for a lively, low-risk ski trip."
        ),
    },
}

EXPOSURE_STOPS = [
    (25, "#2b8a3e", "&lt; 25%"),
    (50, "#94b447", "25&ndash;50%"),
    (75, "#e8a33d", "50&ndash;75%"),
    (90, "#e0602f", "75&ndash;90%"),
    (float("inf"), "#a3161a", "90&ndash;100%"),
]

DENSITY_STOPS = [
    (0.5, "#ffffcc", "0&ndash;0.5"),
    (1.0, "#fed976", "0.5&ndash;1"),
    (1.5, "#feb24c", "1&ndash;1.5"),
    (2.0, "#fd8d3c", "1.5&ndash;2"),
    (2.5, "#e31a1c", "2&ndash;2.5"),
    (float("inf"), "#800026", "2.5+"),
]

NO_DATA_COLOR = "#3a4a58"


@st.cache_data
def load_data():
    gdf = gpd.read_parquet(DATA_PATH)
    gdf = gdf.rename(columns={"NAME": "name"})
    return gdf


data = load_data()

# ---------------------------------------------------------------------
# Sidebar filters
# ---------------------------------------------------------------------
st.sidebar.title("Filters")

metric = st.sidebar.radio(
    "Choropleth metric",
    options=["pct_below_1800m", "venue_density_per_km2"],
    format_func=lambda v: "Snow-line exposure (%)" if v == "pct_below_1800m" else "Venue density (per km²)",
)

has_exposure_data = data["pct_below_1800m"].notna()
has_density_data = data["area_km2"] >= MIN_DENSITY_AREA_KM2

include_no_data = st.sidebar.checkbox(
    "Include resorts with no data for this metric (shown greyed out on the map)",
    value=True,
)

min_piste_km = st.sidebar.slider(
    "Minimum total piste length (km)",
    min_value=0.0,
    max_value=float(data["total_km"].max(skipna=True) or 0),
    value=0.0,
    step=1.0,
)

min_area_km2 = st.sidebar.slider(
    "Minimum resort area (km²)",
    min_value=0.0,
    max_value=float(data["area_km2"].max()),
    value=0.0,
    step=0.5,
)

exposure_range = st.sidebar.slider(
    "Snow-line exposure range (%)",
    min_value=1,
    max_value=100,
    value=(1, 100),
    step=1,
    help="Filters resorts by % of piste below the 1800m snow-reliability threshold. "
         "Resorts with no exposure data are unaffected by this filter and follow the "
         "'include no data' checkbox above instead.",
)

# Apply filters
filtered = data[
    (data["total_km"].fillna(0) >= min_piste_km) & (data["area_km2"] >= min_area_km2)
].copy()

# Exposure range only applies to rows that actually have exposure data --
# no-data rows are governed separately by the include_no_data checkbox below.
exposure_in_range = filtered["pct_below_1800m"].between(exposure_range[0], exposure_range[1])
filtered = filtered[exposure_in_range | filtered["pct_below_1800m"].isna()]

if not include_no_data:
    if metric == "pct_below_1800m":
        filtered = filtered[has_exposure_data]
    else:
        filtered = filtered[has_density_data]

# ---------------------------------------------------------------------
# Header + summary metrics
# ---------------------------------------------------------------------
st.title(METRIC_INFO[metric]["heading"])
st.caption(METRIC_INFO[metric]["description"])

col1, col2, col3, col4 = st.columns(4)
col1.metric("Resorts shown", len(filtered))
col2.metric(
    "Mean exposure",
    f"{filtered['pct_below_1800m'].mean():.1f}%" if filtered["pct_below_1800m"].notna().any() else "—",
)
col3.metric(
    "Max exposure",
    f"{filtered['pct_below_1800m'].max():.1f}%" if filtered["pct_below_1800m"].notna().any() else "—",
)
density_subset = filtered[filtered["area_km2"] >= MIN_DENSITY_AREA_KM2]
col4.metric(
    "Mean venue density",
    f"{density_subset['venue_density_per_km2'].mean():.2f}/km²" if len(density_subset) else "—",
)

# ---------------------------------------------------------------------
# Map
# ---------------------------------------------------------------------


def get_color(row, metric):
    if metric == "pct_below_1800m":
        v = row["pct_below_1800m"]
        if pd.isna(v):
            return NO_DATA_COLOR
        for threshold, color, _ in EXPOSURE_STOPS:
            if v < threshold:
                return color
    else:
        if row["area_km2"] < MIN_DENSITY_AREA_KM2 or pd.isna(row["venue_density_per_km2"]):
            return NO_DATA_COLOR
        v = row["venue_density_per_km2"]
        for threshold, color, _ in DENSITY_STOPS:
            if v < threshold:
                return color


def add_map_overlays(fmap, metric):
    """Add the legend as an overlay inside the map (bottom-left, clear of zoom controls)."""
    stops = EXPOSURE_STOPS if metric == "pct_below_1800m" else DENSITY_STOPS
    legend_title = "Snow-line exposure" if metric == "pct_below_1800m" else "Venue density (per km&sup2;)"
    no_data_note = (
        "9 resorts have no mapped piste data."
        if metric == "pct_below_1800m"
        else "Resorts under 1 km&sup2; are excluded (density is unstable on near-zero-area polygons)."
    )

    legend_rows = "".join(
        f'<div style="display:flex;align-items:center;gap:7px;font-size:12px;'
        f'color:#cdd8e2;margin-bottom:4px;">'
        f'<span style="width:14px;height:14px;border-radius:3px;background:{color};'
        f'flex-shrink:0;display:inline-block;"></span>{label}</div>'
        for _, color, label in stops
    )
    legend_rows += (
        f'<div style="display:flex;align-items:center;gap:7px;font-size:12px;'
        f'color:#cdd8e2;margin-top:2px;">'
        f'<span style="width:14px;height:14px;border-radius:3px;background:{NO_DATA_COLOR};'
        f'flex-shrink:0;display:inline-block;"></span>No data</div>'
    )

    panel_css = (
        "background:#182634;border:1px solid #2a3d4f;border-radius:8px;"
        "box-shadow:0 4px 18px rgba(0,0,0,0.35);"
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;"
        "z-index:9999;position:absolute;"
    )

    template = f"""
    {{% macro html(this, kwargs) %}}
    <div style="{panel_css} bottom:22px; left:14px; padding:12px 14px; min-width:170px;">
      <div style="font-size:12.5px;font-weight:600;color:#e7edf3;margin-bottom:8px;">
        {legend_title}
      </div>
      {legend_rows}
      <div style="font-size:11px;color:#93a6b8;margin-top:8px;padding-top:8px;
                  border-top:1px solid #2a3d4f;max-width:190px;line-height:1.35;">
        {no_data_note}
      </div>
    </div>
    {{% endmacro %}}
    """

    overlay = MacroElement()
    overlay._template = Template(template)
    fmap.get_root().add_child(overlay)
    return fmap


m = folium.Map(location=[47.2, 11.6], zoom_start=8, tiles="cartodbpositron")

for _, row in filtered.iterrows():
    if row.geometry is None or row.geometry.is_empty:
        continue
    color = get_color(row, metric)
    exposure_txt = f"{row['pct_below_1800m']:.1f}%" if pd.notna(row["pct_below_1800m"]) else "no data"
    density_txt = (
        f"{row['venue_density_per_km2']:.2f}/km²"
        if row["area_km2"] >= MIN_DENSITY_AREA_KM2 and pd.notna(row["venue_density_per_km2"])
        else "no data"
    )
    popup_html = (
        f"<b>{row['name']}</b><br>"
        f"Area: {row['area_km2']:.2f} km²<br>"
        f"Snow-line exposure: {exposure_txt}<br>"
        f"Venue density: {density_txt}<br>"
        f"Total piste: {row['total_km'] if pd.notna(row['total_km']) else '—'} km"
    )
    folium.GeoJson(
        row.geometry,
        style_function=lambda feat, color=color: {
            "fillColor": color,
            "color": "#0f1720",
            "weight": 0.6,
            "fillOpacity": 0.75,
        },
        tooltip=row["name"],
        popup=folium.Popup(popup_html, max_width=250),
    ).add_to(m)

add_map_overlays(m, metric)

st_folium(m, use_container_width=True, height=620, returned_objects=[])

# ---------------------------------------------------------------------
# Data table
# ---------------------------------------------------------------------
st.subheader("Data table")

display_cols = [
    "name", "area_km2", "total_km", "below_1800m_km", "above_1800m_km",
    "pct_below_1800m", "venue_density_per_km2",
]
sort_col = "pct_below_1800m" if metric == "pct_below_1800m" else "venue_density_per_km2"

table = filtered[display_cols].sort_values(sort_col, ascending=False, na_position="last")
st.dataframe(table, use_container_width=True, hide_index=True)

st.caption(
    "Data: Land Tirol official ski area boundaries, OpenStreetMap piste geometry, "
    "Land Tirol digital terrain model (WCS), Overture Places (on-mountain venues)."
)

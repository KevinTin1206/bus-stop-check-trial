"""
Local Design Studio Demo - Bus Stop Infrastructure Verification Tool
本地 Design Studio 演示程序 - 公交车站设施数据核验工具

========================================================================================
[EN] Overview:
This Streamlit application serves as an interactive local demonstration tool for validating
public transit bus stop infrastructure. It compares facility attributes recorded in
OpenStreetMap (OSM) - specifically shelters, benches, lighting, and stop signs/poles -
against manual observations from street-level imagery suitable for the intended OSM use
(e.g., Mapillary, subject to the source's applicable terms).

Key Design Principles & Workflow:
1. Data Input: Supports illustrative sample data, user-uploaded files (CSV/TSV/GeoJSON/JSON),
   and live OSM Overpass API queries (Salzburg pilot area, cached for 1 hour).
2. Four-Facility Verification: Focuses on four passenger amenities (shelter, bench, lighting,
   tactile/pole).
3. Nuanced Classification: Crucially differentiates between "Missing tag in OSM" (OSM tag absent),
   "Unclear in image" (imagery blurry or obstructed), and genuine "Mismatch" (OSM says yes/no,
   imagery proves opposite).
4. Stateless / Local Persistence: Automatically saves review progress to local JSON datasets
   under `demo_data/` and exports a clean 7-column comparative Excel report.
5. Launching: Execute via `start_demo.command` or `streamlit run app.py`.

[ZH] 概述：
本 Streamlit 应用程序是用于公共交通公交车站基础设施核验的本地交互式演示工具。
它将 OpenStreetMap (OSM) 中记录的设施属性（候车亭 shelter、长椅 bench、照明 lighting、
站牌/站柱 pole）与通过适合预定OSM用途的街景影像人工记录的观察进行对比，
例如Mapillary；使用时仍需核对具体来源的适用条件。

核心设计原则与工作流程：
1. 数据输入：支持内置演示样例数据、用户自定义文件上传（CSV/TSV/GeoJSON/JSON），
   以及实时 OSM Overpass API 查询（奥地利萨尔茨堡示范区域，结果本地缓存 1 小时）。
2. 四大核心设施核验：聚焦乘客最关心的四类服务设施（候车亭、长椅、照明、站牌）。
3. 严格区分差异类型：保留“OSM标签缺失”、“影像无法判断”与实际“不匹配（Mismatch）”之间的区别，
   避免将未知状态误判为设施损坏或数据错误。
4. 本地持久化与导出：核验进度自动保存为 `demo_data/` 下的 JSON 文件，
   并支持导出符合规范的标准 7 列对比 Excel 报告。
5. 运行方式：可通过双击 `start_demo.command` 或在终端运行 `streamlit run app.py` 启动。
========================================================================================
"""

from __future__ import annotations

# Standard library imports / 标准库导入
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError

# Third-party UI framework / 第三方 Web UI 框架
import streamlit as st

# Local domain modules / 本地业务模块
from export_excel import excel_bytes
from prepare_checklist import (
    fetch_demo_osm,
    mapillary_embed_link,
    mapillary_photo_link,
    osm_embed_link,
    osm_link,
    prepare_objects,
    read_csv,
    read_csv_text,
    read_json_payload,
)
from validation import (
    FEATURES,
    OBSERVATIONS,
    compare,
    dataset_id,
    is_reviewed,
    next_pending_stop,
    osm_label,
    progress,
    read_dataset,
    restore_or_create,
    result_rows,
    save_dataset,
    saved_datasets,
    update_observations,
)

# --------------------------------------------------------------------------------------
# Global Paths & Environment Setup / 全局路径与环境配置
# --------------------------------------------------------------------------------------

# [EN] Resolve project root directory. If this script is executed from inside __pycache__,
# fall back to the parent directory to ensure assets and data paths resolve correctly.
# [ZH] 解析项目根目录路径。若脚本在 __pycache__ 目录中执行，自动回退到父目录，
# 确保 sample_input.csv 与 demo_data 等数据文件路径解析正确。
ROOT = Path(__file__).resolve().parent
if ROOT.name == "__pycache__":
    ROOT = ROOT.parent

# [EN] Storage directory for dataset JSON persistence. Defaults to `ROOT / "demo_data"`,
# but can be customized via the DESIGN_STUDIO_DATA_DIR environment variable.
# [ZH] 数据集持久化存储目录（保存核验进度 JSON 文件）。默认位于 `ROOT / "demo_data"`，
# 亦可通过环境变量 `DESIGN_STUDIO_DATA_DIR` 进行自定义配置。
STORE = Path(os.environ.get("DESIGN_STUDIO_DATA_DIR", str(ROOT / "demo_data")))

# [EN] Identifier label for illustrative mock data to differentiate from real OSM IDs.
# [ZH] 演示样例数据的标识标签，用于区分真实的 OSM 对象 ID。
SAMPLE_LABEL = "Example sample (illustrative)"
ONLINE_TRIAL = globals().get("ONLINE_TRIAL", False)

# [EN] Configure the Streamlit page metadata, browser tab title, favicon, and wide layout.
# [ZH] 配置 Streamlit 页面元数据（浏览器标签页标题、图标及宽屏布局）。
st.set_page_config(page_title="Bus Stop Check", page_icon="🚏", layout="wide")


# --------------------------------------------------------------------------------------
# Caching & Helper Functions / 缓存机制与核心辅助函数
# --------------------------------------------------------------------------------------

@st.cache_data(ttl=3600, show_spinner=False)
def get_live_rows():
    """
    [EN] Fetch live public transit stops from OpenStreetMap Overpass API for a pilot area.
    Results are cached in memory for 1 hour (3600s) to minimize Overpass API requests
    and avoid rate-limiting during UI interactions.

    [ZH] 通过 OpenStreetMap Overpass API 获取萨尔茨堡示范区域的实时公交车站数据。
    使用 Streamlit 的 cache_data 缓存 1 小时（3600秒），避免频繁请求 Overpass API
    触发速率限制，同时显著提升页面交互响应速度。
    """
    return fetch_demo_osm()


def activate(payload):
    """
    [EN] Activate and switch to a target dataset payload in Streamlit session state.

    Important Streamlit State Management:
    When switching between stops or reloading datasets, Streamlit form widgets retain their
    internal state if their widget keys persist in `st.session_state`. To prevent stale form
    inputs from overwriting newly loaded data, all session keys prefixed with 'review:'
    or 'stop:' are explicitly cleared before setting the active dataset.

    [ZH] 在 Streamlit 会话状态中激活并切换到指定的数据集有效载荷。

    Streamlit 状态管理的关键细节：
    当用户在不同站点之间切换或重新加载数据集时，如果组件 key 依然残留在 `st.session_state` 中，
    Streamlit 表单组件可能会保留上一个站点的陈旧输入内容。为防止旧组件值覆盖新载入的数据，
    此处会预先清空所有以 'review:' 或 'stop:' 开头的状态键，确保表单组件干净地读取最新数据。

    :param payload: dict containing dataset metadata ('label', 'rows', etc.)
                    包含数据集元数据（'label'、'rows' 等）的字典
    """
    # Switching/reloading a list restores saved values rather than stale form widgets.
    # 切换/重载列表时恢复已保存的真实值，而非残留的旧表单组件状态。
    for key in list(st.session_state):
        if str(key).startswith(("review:", "stop:", "viewer:")):
            del st.session_state[key]
    # A reopened list can have the same dataset ID. Give its widgets new IDs
    # so the browser discards its old selection and any unsaved form values.
    st.session_state.review_generation = st.session_state.get("review_generation", 0) + 1
    st.session_state.dataset = payload


def open_rows(source_rows, label):
    """
    [EN] Clean, filter, and load raw stop objects into the active application state.

    Processing Steps:
    1. Calls `prepare_objects` to filter for primary passenger waiting areas / platforms.
    2. Limits stops to at most 50 entries to keep the local demo lightweight and fast.
    3. Raises ValueError if no usable passenger stops with valid coordinates exist.
    4. For mock sample data, generates coordinate-based OSM links instead of non-existent node IDs.
    5. Restores any previously saved observation records for this dataset from local disk (STORE).
    6. Stores rejected/unpaired entries in session state for transparent auditing.

    [ZH] 清洗、筛选并将原始站点数据加载到当前活动状态中。

    处理步骤：
    1. 调用 `prepare_objects` 筛选主要的乘客候车区/站台（过滤非主要对象）。
    2. 将站点数量限制为最多 50 个，确保本地 Demo 运行流畅轻便。
    3. 若数据中不存在具有有效经纬度坐标的可用站点，抛出 ValueError 提示。
    4. 若为演示样例数据，自动构建基于经纬度的 OSM 坐标链接（因为样例 ID 并非真实 OSM 编号）。
    5. 尝试从本地存储（STORE）中恢复该数据集此前已保存的核验记录。
    6. 将未被采纳/无法配对的对象明细存入会话状态，供用户在界面展开查看审计。

    :param source_rows: Raw stop dictionaries or parsed GeoJSON/CSV features.
                        原始站点字典列表或已解析的 GeoJSON/CSV 要素。
    :param label: Identifier name of the data source (e.g., filename or sample label).
                  数据源标识名称（如文件名或样例名称）。
    """
    rows, rejected = prepare_objects(source_rows, label, primary_only=True)
    rows = rows[:50]
    if not rows:
        raise ValueError("No passenger stops with usable coordinates were found in this data.")
    if label == SAMPLE_LABEL:
        # Example IDs are not real OSM identifiers. Open their locations instead.
        # 样例数据的 ID 并非真实的 OSM 编号，因此生成定位到对应经纬度坐标的地图链接。
        for row in rows:
            row["osm_link"] = osm_link("node", "", float(row["latitude"]), float(row["longitude"]))
    if ONLINE_TRIAL:
        activate({"label": label, "rows": rows})
        st.session_state.import_details = rejected
        return
    activate(restore_or_create(rows, label, STORE))
    st.session_state.import_details = rejected
    st.session_state.notice = f"Loaded {len(rows)} stops. Saved observations are restored when available."


def load_trial_sample():
    snapshot = json.loads((ROOT / "trial_stops.json").read_text(encoding="utf-8"))
    stops = snapshot["stops"]
    open_rows(stops, "Public trial stops")
    data = st.session_state.dataset
    order = {(stop["osm_type"], stop["osm_id"]): index for index, stop in enumerate(stops)}
    data["rows"].sort(key=lambda row: order[(row["osm_type"], row["osm_object_id"])])
    data["snapshot_date"] = snapshot["snapshot_date"]


# --------------------------------------------------------------------------------------
# Session State Initialization / 初始会话状态检测与恢复
# --------------------------------------------------------------------------------------
# [EN] When the app launches or page reloads, attempt to automatically reopen the most
# recently saved dataset from local storage (`STORE`) so user progress is not lost.
# [ZH] 应用首次启动或页面重新加载时，尝试自动恢复本地存储（`STORE`）中最近保存的数据集，
# 确保用户的核验进度不会因刷新页面而丢失。
if "dataset" not in st.session_state:
    if ONLINE_TRIAL:
        load_trial_sample()
    else:
        st.session_state.dataset = None
        available = saved_datasets(STORE)
        if available:
            try:
                activate(read_dataset(available[0]))
            except (OSError, ValueError) as exc:
                st.session_state.load_error = f"Could not reopen saved progress: {exc}"


# ======================================================================================
# Sidebar: Data Source Selection & Progress Management
# 侧边栏：数据源选择与历史进度管理
# ======================================================================================
if ONLINE_TRIAL:
    with st.sidebar:
        st.header("1. Sample data")
        st.write("Two public stops are ready to try.")
        st.caption("Observations stay in this browser session.")
        if st.button("Reset sample", width="stretch"):
            load_trial_sample()
            st.rerun()
else:
    with st.sidebar:
        st.header("1. Choose data")

        # ----------------------------------------------------------------------------------
        # Option A: Built-in Illustrative Sample Data / 选项 A：内置演示样例数据
        # ----------------------------------------------------------------------------------
        # [EN] Provides 3 pre-configured mock stops to quickly test the workflow without downloads.
        # [ZH] 提供 3 个预配置的演示站点，无需网络下载即可快速体验完整的核验工作流程。
        if st.button("Use sample data", type="primary", width="stretch"):
            try:
                open_rows(read_csv(ROOT / "sample_input.csv"), SAMPLE_LABEL)
                st.rerun()
            except (OSError, ValueError, RuntimeError) as exc:
                st.error(str(exc))
        st.caption("The sample is illustrative. It does not represent a real OSM snapshot.")

        st.divider()

        # ----------------------------------------------------------------------------------
        # Option B: Custom File Upload / 选项 B：上传自定义站点数据文件
        # ----------------------------------------------------------------------------------
        # [EN] Allows uploading CSV, TSV, GeoJSON, or JSON files up to 10 MB.
        # Decodes UTF-8 with BOM support and parses tabular or GeoJSON payloads.
        # [ZH] 允许上传小于 10MB 的 CSV、TSV、GeoJSON 或 JSON 文件。
        # 支持 UTF-8-sig 编码（自动处理 Excel 导出的 BOM 标记），自动解析表格与地理数据。
        uploaded = st.file_uploader("Import stop data", type=["csv", "tsv", "geojson", "json"], key="data_upload")
        if st.button("Load uploaded file", disabled=uploaded is None, width="stretch"):
            try:
                if uploaded.size > 10 * 1024 * 1024:
                    raise ValueError("Please use a file smaller than 10 MB for this Demo.")
                text = uploaded.getvalue().decode("utf-8-sig")
                source = read_csv_text(text) if Path(uploaded.name).suffix.lower() in {".csv", ".tsv"} else read_json_payload(json.loads(text))
                open_rows(source, uploaded.name)
                st.rerun()
            except (OSError, UnicodeError, ValueError, RuntimeError, TypeError, AttributeError) as exc:
                st.error(f"Could not load this file: {exc}")

        st.divider()

        # ----------------------------------------------------------------------------------
        # Option C: Live OpenStreetMap Overpass Query / 选项 C：实时拉取 OSM 数据
        # ----------------------------------------------------------------------------------
        # [EN] Fetches live transit stops in a small bounding box within Salzburg, Austria.
        # Caches results for 1 hour to prevent Overpass API throttling.
        # [ZH] 实时查询奥地利萨尔茨堡示范小区的公交站点（最多 50 个）。
        # 成功请求本地缓存 1 小时，附带详细的异常捕获与折叠面板详情展示。
        st.subheader("Get OSM data")
        st.caption("One small Salzburg area. Up to 50 passenger stops. Successful requests are cached for one hour.")
        if st.button("Load Salzburg area", width="stretch"):
            try:
                with st.spinner("Getting OSM stops…"):
                    open_rows(get_live_rows(), "OSM · small Salzburg area")
                st.rerun()
            except (HTTPError, URLError, TimeoutError, OSError, ValueError, RuntimeError) as exc:
                st.error("OSM data could not be loaded. Try later, or use a file or the sample.")
                with st.expander("Request details"):
                    st.write(str(exc))

        # ----------------------------------------------------------------------------------
        # Option D: Reopen Previously Saved Datasets / 选项 D：重开已保存的核验进度
        # ----------------------------------------------------------------------------------
        # [EN] Lists JSON files in `demo_data/` so users can resume review sessions across restarts.
        # [ZH] 列出 `demo_data/` 目录中已持久化的 JSON 文件，供用户重启后无缝恢复核验进度。
        available = saved_datasets(STORE)
        if available:
            st.divider()
            labels = {}
            for saved in available:
                try:
                    payload = read_dataset(saved)
                    labels[saved] = f"{payload['label']} · {len(payload['rows'])} stops"
                except (OSError, ValueError):
                    labels[saved] = "Saved list could not be read"
            selected_save = st.selectbox("Saved lists", available, format_func=lambda item: labels[item], key="saved_list")
            if st.button("Reopen saved list", width="stretch"):
                try:
                    activate(read_dataset(selected_save))
                    st.session_state.import_details = []
                    st.session_state.notice = "Reopened saved observations."
                    st.rerun()
                except (OSError, ValueError) as exc:
                    st.error(str(exc))


# ======================================================================================
# Main Page: Header, Notifications & Dataset Status
# 主页面：头部标题、通知消息与数据集状态
# ======================================================================================
st.title("Bus Stop Check")
st.caption("Compare OSM facility tags with what you see in street images.")
if ONLINE_TRIAL:
    st.info(
        "Two-minute trial. Check one facility, choose an observation, then select "
        "**Save observations** to see the comparison. The stop sign is a good place to start."
    )

# [EN] Pop and display transient flash messages from session state (success notices or errors).
# [ZH] 弹出并展示会话状态中的一次性通知或错误信息，展示后立即从 session_state 中移除。
if message := st.session_state.pop("notice", None):
    st.success(message)
if error := st.session_state.pop("load_error", None):
    st.error(error)

# [EN] Guard: If no dataset has been chosen or loaded, prompt the user and halt execution.
# [ZH] 守卫检测：若尚未加载任何数据集，向用户展示提示引导并中断后续界面渲染。
data = st.session_state.dataset
if data is None:
    st.info("Choose “Use sample data” on the left to try the Demo without a data download.")
    st.stop()


# --------------------------------------------------------------------------------------
# Dataset Overview & Progress Dashboard / 数据集概览与统计进度面板
# --------------------------------------------------------------------------------------
rows = data["rows"]
identifier = dataset_id(rows)
widget_scope = f"{identifier}:{st.session_state.review_generation}"
if ONLINE_TRIAL:
    st.caption(
        f"OSM snapshot taken {data['snapshot_date']}. "
        "[© OpenStreetMap contributors](https://www.openstreetmap.org/copyright) "
        "under the [Open Database License](https://opendatacommons.org/licenses/odbl/1-0/)."
    )
else:
    st.write(f"**Current list:** {data['label']}")
    if data["label"] == SAMPLE_LABEL:
        st.info("Example data and IDs. Use this list to practise the workflow; enter observations yourself.")

# [EN] Collapsible expander detailing any stops/elements omitted during data preparation.
# [ZH] 可折叠面板：展示在数据清洗过程中被排除的站点或要素列表（如缺少站台标签的孤立杆件）。
details = st.session_state.get("import_details", [])
if details:
    with st.expander(f"{len(details)} entries were not included in the waiting-area list"):
        st.dataframe(details, hide_index=True, width="stretch")

# [EN] Metric cards: Total stops, reviewed count, pending count, and detected facility mismatches.
# [ZH] 四项关键指标卡片：总站点数、已核验站点数、待核验站点数、设施不匹配总数。
def show_progress(summary):
    for column, label, value in zip(
        st.columns(4),
        ("Stops", "Reviewed stops", "Pending stops", "Facility mismatches"),
        (summary["total"], summary["reviewed"], summary["pending"], summary["results"]["Mismatch"]),
    ):
        column.metric(label, value)

    st.progress(
        summary["reviewed"] / summary["total"],
        text="A stop is reviewed after all four observations have been recorded.",
    )


summary = progress(rows)
if not ONLINE_TRIAL:
    show_progress(summary)


# ======================================================================================
# Section 2: Stop Inspection and Observation Entry
# 第二部分：站点逐一核验与街景观察录入
# ======================================================================================
st.subheader("2. Check a stop")

# [EN] Filter stops between 'All stops' and 'Pending stops' (stops with < 4 observations).
# [ZH] 视图筛选单选框：支持在“全部站点”与“待核验站点”（未填满 4 项观察值的站点）之间切换。
view = "All stops"
if not ONLINE_TRIAL:
    view = st.radio("Show", ["All stops", "Pending stops"], horizontal=True, key=f"stop:filter:{widget_scope}")
choices = [row for row in rows if view == "All stops" or not is_reviewed(row)]

if not choices:
    st.success("All stops have been reviewed. You can view and export the results below.")
else:
    by_id = {row["stop_id"]: row for row in choices}

    # [EN] Format label for selectbox dropdown showing stop name, OSM type/ID, and review progress (e.g., 2/4).
    # [ZH] 下拉框格式化函数：展示站点名称、OSM 类型/编号以及当前已核验设施项数（如 2/4）。
    def stop_label(stop_id):
        row = by_id[stop_id]
        answered = sum(bool(row.get(img)) for _, _, _, img in FEATURES)
        return f"{row.get('name') or 'Unnamed stop'} · {row['osm_type']}/{row.get('osm_object_id') or stop_id} · {answered}/4"

    selection_key = f"stop:selection:{widget_scope}:{view}"
    # Apply saved navigation before creating this run's selector.
    # 保存成功后才在下一次渲染应用跳转，避免改写已创建的控件状态。
    next_selection = st.session_state.pop("viewer:next-stop", None)
    if next_selection and next_selection["dataset_id"] == identifier and next_selection["stop_id"] in by_id:
        st.session_state[selection_key] = next_selection["stop_id"]
    selected = st.selectbox("Stop", list(by_id), format_func=stop_label, key=selection_key)
    row = by_id[selected]

    with st.container(border=True):
        if ONLINE_TRIAL:
            st.caption(f"Coordinates: {row['latitude']}, {row['longitude']}")
            st.link_button("Open OSM map", row["osm_link"])
        else:
            st.write(f"**{row.get('name') or 'Unnamed stop'}**")
            st.caption(f"Location: {row['latitude']}, {row['longitude']}")

        if row["object_type"] == "platform" and row["osm_type"] != "node":
            st.caption("The map position represents the centre of this mapped object. Confirm the waiting area in the image.")

        prefix = f"review:{widget_scope}:{selected}"
        preview_key = f"viewer:{identifier}:{selected}"
        active_stop = (identifier, selected)
        if st.session_state.get("viewer:active-stop") != active_stop:
            # Hidden form widgets are reset by Streamlit; reset the preview with them.
            # 返回某站时一并恢复已保存影像和字段，不能只保留未保存的预览。
            st.session_state.pop(preview_key, None)
            st.session_state["viewer:active-stop"] = active_stop
        # Preview and observation values belong to one dataset and one stop.
        # 预览按数据集和站点隔离；旧来源在用户主动选图前保持原样。
        prefill = st.session_state.pop("viewer:prefill", None)
        if prefill and prefill["prefix"] == prefix:
            st.session_state[f"{prefix}:image"] = prefill["link"]
            st.session_state[f"{prefix}:source"] = "Mapillary"
            if prefill["clear_date"]:
                st.session_state[f"{prefix}:date"] = ""
        saved_preview = ""
        try:
            saved_preview = mapillary_photo_link(row.get("image_url", ""))
        except ValueError:
            pass  # Historical and non-Mapillary links remain available in the form.
        preview_link = st.session_state.get(preview_key, saved_preview)

        with st.form(prefix):
            image_column, observation_column = st.columns([1.25, 1], gap="large")
            with image_column:
                st.markdown("#### Street images")
                image_url = st.text_input(
                    "Image link (optional)",
                    value=None if f"{prefix}:image" in st.session_state else row.get("image_url", ""),
                    placeholder="https://www.mapillary.com/app/?pKey=…",
                    help="Paste a Mapillary capture link or its numeric image ID. Other source links can still be saved.",
                    key=f"{prefix}:image",
                ) or ""
                preview_requested = st.form_submit_button("Show Mapillary image")
                if preview_link:
                    st.iframe(mapillary_embed_link(preview_link), width="stretch", height=470,
                              alt="Mapillary street image for this stop")
                    st.link_button("Open selected image", preview_link)
                else:
                    st.info("Find a nearby Mapillary image, paste its link above, then choose Show Mapillary image.")
                st.link_button("Find nearby imagery", row["mapillary_link"])
                st.caption("Confirm the waiting area and image date. If the image is unclear or unavailable, record uncertainty.")
                st.caption("Navigating inside the viewer does not update the saved link or date. Confirm both for the view you use.")
                st.caption("Save your observations before selecting another stop.")
                with st.expander("Stop location map", expanded=not bool(preview_link)):
                    try:
                        st.iframe(osm_embed_link(row["latitude"], row["longitude"]),
                                  width="stretch", height=260, alt="OpenStreetMap stop location")
                    except (ValueError, TypeError, KeyError):
                        st.info("A location map is unavailable for these coordinates.")
                    if not ONLINE_TRIAL:
                        st.link_button("Open OSM map", row["osm_link"])

            with observation_column:
                st.markdown("#### Record observations")
                observations = {}
                for index, (key, title, osm_field, img_field) in enumerate(FEATURES):
                    if index % 2 == 0:
                        observation_columns = st.columns(2)
                    with observation_columns[index % 2]:
                        st.write(f"**{title}**")
                        st.caption(f"OSM: {osm_label(row.get(osm_field))}")
                        values = list(OBSERVATIONS)
                        stored = str(row.get(img_field, "") or "").strip().lower()
                        observations[key] = st.selectbox(
                            "Observed", values, index=values.index(stored) if stored in values else 0,
                            format_func=lambda value: OBSERVATIONS[value], key=f"{prefix}:{key}",
                        )
                sources = ["", "Mapillary", "other", "no imagery"]
                source = row.get("image_source", "")
                saved_source_only = bool(source and source not in sources)
                if saved_source_only:
                    sources.append(source)
                image_source = st.selectbox(
                    "Image source", sources,
                    index=None if f"{prefix}:source" in st.session_state else sources.index(source) if source in sources else 0,
                    format_func=lambda value: (
                        f"{value} (saved source)" if saved_source_only and value == source
                        else value.title() if value else "Not recorded"
                    ), key=f"{prefix}:source",
                ) or ""
                image_date = st.text_input(
                    "Image date or year",
                    value=None if f"{prefix}:date" in st.session_state else row.get("image_date_or_year", ""),
                    help="Use the capture date shown for the image, not today's date.", key=f"{prefix}:date",
                ) or ""
                if image_source.casefold().startswith("google"):
                    st.info("Original source retained for this saved record. Recheck with an OSM-suitable source before reusing these observations.")
                notes = st.text_area("Notes (optional)", value=row.get("notes", ""), key=f"{prefix}:notes")
                if ONLINE_TRIAL:
                    submitted = st.form_submit_button("Save observations", type="primary", width="stretch")
                    save_next = False
                else:
                    save_columns = st.columns(2)
                    submitted = save_columns[0].form_submit_button("Save observations", type="primary", width="stretch")
                    save_next = save_columns[1].form_submit_button("Save & next pending", width="stretch")

        if preview_requested:
            try:
                chosen_link = mapillary_photo_link(image_url)
                # Do not carry a previous capture's date into a new capture.
                # 仅更改未保存表单；预览不会改写原有进度文件。
                old_link = preview_link or str(row.get("image_url", "") or "").strip()
                old_evidence = old_link or row.get("image_source") or row.get("image_date_or_year")
                clear_date = bool(old_evidence and chosen_link != old_link
                                  and image_date == row.get("image_date_or_year", ""))
                st.session_state[preview_key] = chosen_link
                st.session_state["viewer:prefill"] = {
                    "prefix": prefix, "link": chosen_link, "clear_date": clear_date,
                }
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))

        if submitted or save_next:
            try:
                if preview_link and image_source == "Mapillary" and image_url:
                    if mapillary_photo_link(image_url) != preview_link:
                        raise ValueError("The image link has changed. Choose Show Mapillary image before saving this capture.")
                updated = update_observations(
                    row,
                    observations,
                    image_source=image_source,
                    image_date=image_date,
                    image_url=image_url,
                    notes=notes,
                )
                if image_source == source:
                    # Unchanged historical provenance must survive input normalization.
                    updated["image_source"] = source
                new_rows = [updated if item["stop_id"] == selected else item for item in rows]
                if ONLINE_TRIAL:
                    st.session_state.notice = "Observations saved for this session. Check the comparison below."
                else:
                    save_dataset(new_rows, data["label"], STORE)
                    st.session_state.notice = "Observations saved. They will be available after reopening the Demo."
                st.session_state.dataset = {**data, "rows": new_rows}
                if save_next:
                    next_id = next_pending_stop(new_rows, selected)
                    if next_id:
                        st.session_state["viewer:next-stop"] = {"dataset_id": identifier, "stop_id": next_id}
                        st.session_state.notice = "Observations saved. Showing the next pending stop."
                    else:
                        st.session_state.notice = "Observations saved. No other pending stops remain."
                st.rerun()
            except (OSError, ValueError) as exc:
                st.error(f"Could not save observations: {exc}")

        # [EN] Live comparative summary table for the current stop across the 4 facilities.
        # Differentiates Match, Mismatch, Missing tag in OSM, Unclear in image, and No imagery.
        # [ZH] 当前站点 4 项设施的实时对比明细表。
        # 清晰区分匹配（Match）、不匹配（Mismatch）、OSM标签缺失、影像无法判断及无街景影像。
        st.dataframe([
            {
                "Facility": title,
                "OSM record": osm_label(row.get(osm)),
                "Saved observation": OBSERVATIONS.get(str(row.get(img, "") or "").lower(), "Unclear"),
                "Result": compare(row.get(osm), row.get(img)),
            }
            for _, title, osm, img in FEATURES
        ], hide_index=True, width="stretch")


# ======================================================================================
# Section 3: Aggregate Results & Excel Export
# 第三部分：结果统计汇总与标准 7 列 Excel 导出
# ======================================================================================
st.subheader("3. Results & export")
st.caption("Each row compares one facility. Missing OSM tags and unclear images are kept separate from mismatches.")
if ONLINE_TRIAL:
    show_progress(summary)

# [EN] Bar chart breaking down validation outcomes across all evaluated facilities.
# Uses project primary dark green color `#35745E` for clean visual consistency.
# [ZH] 柱状图：展示所有已核验设施项的核验结果分布。
# 使用项目墨绿主题色 `#35745E`，保持优雅一致的视觉风格。
st.bar_chart(
    [{"Result": result, "Checks": count} for result, count in summary["results"].items()],
    x="Result",
    y="Checks",
    color="#35745E",
    height=220,
)

# [EN] Full comparative data table displaying each facility check as a single row.
# [ZH] 全量对比数据表格：每一行对应一个站点的某一项设施比对结果。
results = result_rows(rows)
st.dataframe(results, hide_index=True, width="stretch")

if ONLINE_TRIAL:
    issues = {"Mismatch": [], "OSM not recorded": []}
    for record in results:
        if record["Result"] in issues:
            issues[record["Result"]].append(f"{record['Stop name']} — {record['Facility']}")
    mismatches = issues["Mismatch"]
    missing = issues["OSM not recorded"]
    demo_feedback_url = (
        "https://docs.google.com/forms/d/e/"
        "1FAIpQLSdXLX-ibbMhP2AD2OqETMA-qclKkaiZNZcT8J54Syw3-P-e-w/viewform"
    )
    forum_url = (
        "https://community.openstreetmap.org/t/"
        "studentisches-projekt-feedback-zu-einem-werkzeug-fur-bushaltestellen/149099"
    )
    demo_feedback, data_feedback = st.columns(2, gap="large")
    with demo_feedback:
        st.link_button("Give feedback on the demo", demo_feedback_url, type="primary")
        st.caption("Leave a short comment in Google Forms. No sign-in required.")
    with data_feedback:
        st.link_button("Report a sample data issue", forum_url, disabled=not (mismatches or missing))
        if missing:
            st.caption(f"OSM record missing for {', '.join(missing)}.")
        if mismatches:
            st.caption(f"Mismatch found for {', '.join(mismatches)}.")
        if not (mismatches or missing):
            st.caption("Available after saving a missing OSM record or a mismatch.")
        else:
            st.caption("Name the stop and facility in your reply. The map record and image may be from different dates.")

# [EN] Excel export button: Generates a single-sheet Excel workbook with 7 standard columns
# (Stop ID, Stop Name, Facility, OSM Record, Observation, Result, Notes).
# [ZH] Excel 导出下载按钮：生成符合项目约定的单 Sheet、7 列标准对比 Excel 工作簿
# （站点编号、站点名称、设施类型、OSM记录、街景观察值、对比结论、备注说明）。
st.download_button(
    "Download Excel",
    data=excel_bytes(rows),
    file_name="bus_stop_demo_results.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    type="secondary" if ONLINE_TRIAL else "primary",
)
st.caption("One Results sheet. The export contains saved observations; save your form before downloading.")

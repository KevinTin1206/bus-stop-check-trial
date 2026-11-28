"""Two-minute browser trial using one simulated bus stop."""

import streamlit as st

from validation import FEATURES, OBSERVATIONS, compare, osm_label


FORUM_URL = (
    "https://community.openstreetmap.org/t/"
    "studentisches-projekt-feedback-zu-einem-werkzeug-fur-bushaltestellen/149099"
)
SAMPLE_OSM_VALUES = {
    "osm_shelter": "no",
    "osm_bench": "",
    "osm_lit": "no",
    "osm_stop_sign": "",
}
SAMPLE_SCENES = {
    "Shelter": "There is no shelter in the practice scene.",
    "Bench": "A bench is visible next to the waiting area.",
    "Lighting": "A lamp is visible next to the waiting area.",
    "Stop sign": "A tree blocks the view of the stop sign.",
}
OSM_FIELD_BY_FACILITY = {name: osm_field for _, name, osm_field, _ in FEATURES}
RESULT_DETAILS = {
    "Match": "The OSM value and your observation agree.",
    "Mismatch": "The OSM value and your observation differ.",
    "OSM not recorded": "OSM has no value for this facility in the sample.",
    "Cannot judge": "The observation does not settle whether the facility is present.",
}


def clear_observation():
    st.session_state.observation = None


def main():
    st.set_page_config(page_title="Bus Stop Check | Sample trial", layout="centered")
    st.title("Bus Stop Check")
    st.caption("Two-minute trial · One simulated stop")
    st.subheader("Border Stop Example")
    st.write("Choose a facility and record what you see in the practice scene.")

    facilities = list(OSM_FIELD_BY_FACILITY)
    facility = st.selectbox(
        "Facility", facilities, index=facilities.index("Lighting"),
        key="facility", on_change=clear_observation,
    )
    osm_value = SAMPLE_OSM_VALUES[OSM_FIELD_BY_FACILITY[facility]]
    st.markdown(f"**OSM record:** {osm_label(osm_value)}")
    st.info(SAMPLE_SCENES[facility])
    observation = st.selectbox(
        "Your observation", ("yes", "no", "unclear"), index=None,
        placeholder="Choose an observation", format_func=OBSERVATIONS.__getitem__,
        key="observation",
    )
    if observation:
        result = compare(osm_value, observation)
        st.success(f"Result: {result}")
        st.write(RESULT_DETAILS[result])
        st.divider()
        st.write("What should be improved? One short reply in the original thread is enough.")
        st.link_button("Give feedback in the OSM forum", FORUM_URL)


if __name__ == "__main__":
    main()

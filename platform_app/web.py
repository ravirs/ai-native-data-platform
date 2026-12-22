"""Question page. Run with `gdp web`."""
import pandas as pd
import streamlit as st

from platform_app import identity
from platform_app.ask import ask
from platform_app.catalog import Catalog
from platform_app.errors import PlatformError
from platform_app.metrics import TIME
from platform_app.planner import default_planner
from platform_app.service import QueryService

st.set_page_config(page_title="Governed metrics", layout="centered")


@st.cache_resource
def _service():
    return QueryService()


@st.cache_resource
def _planner():
    return default_planner()


service = _service()


def sign_in():
    st.title("Governed metrics")
    with st.form("sign-in"):
        token = st.text_input("Access token", type="password", help="Create one with `gdp tokens`.")
        if st.form_submit_button("Sign in", type="primary"):
            if identity.who(token, service.policy):
                st.session_state.token = token
                st.rerun()
            st.error("That token is not valid.")


def number_format(unit):
    return {"percent": "percent", "currency": "%,.2f"}.get(unit, "%,d")


def show_answer(a):
    if a.status != "answered":
        st.warning(a.text) if a.status in ("declined", "denied") else st.error(a.text)
        return
    r = a.result
    st.subheader(a.text)
    for note in r.notes:
        st.caption(note)
    if len(r.rows) > 1:
        df = pd.DataFrame(r.rows, columns=r.columns)
        first, unit = r.request.metrics[0], r.definitions[0]["unit"]
        groups = r.request.group_by
        if len(groups) == 1 and len(df) <= 60 and df[first].notna().any():
            chart = df.set_index(groups[0])[[first]].rename(columns={first: r.definitions[0]["label"]})
            if groups[0].startswith(TIME):
                st.line_chart(chart, x_label=service.label(groups[0]), y_label=r.definitions[0]["label"])
            else:
                st.bar_chart(chart, horizontal=True, sort=False, x_label="", y_label=r.definitions[0]["label"])
        names = {g: service.label(g) for g in groups} | {d["name"]: d["label"] for d in r.definitions}
        st.dataframe(df.rename(columns=names), hide_index=True, column_config={
            d["label"]: st.column_config.NumberColumn(format=number_format(d["unit"])) for d in r.definitions})
    with st.expander("How this was worked out"):
        for d in r.definitions:
            st.markdown(f"**{d['label']}**: {d['description']} Owner: {d['owner']}.")
        st.markdown(f"Data through {r.data_through}, updated {r.built_at[:16].replace('T', ' ')} UTC. Audit record `{r.audit_id}`.")
        st.code(r.sql, language="sql")


def question_page(user):
    st.title("Ask about the business")
    with st.form("ask"):
        q = st.text_input("Question", placeholder="Net revenue by store region last month", max_chars=500)
        go = st.form_submit_button("Ask", type="primary")
    if go and q.strip():
        with st.spinner("Working it out"):
            st.session_state.answer = ask(service, _planner(), user, q)
    if answer := st.session_state.get("answer"):
        show_answer(answer)
    else:
        st.caption("You can ask about: " + ", ".join(m["label"].lower() for m in service.metrics_for(user).values()) + ".")
    st.caption(f"Questions are read by: {_planner().name}")


def catalog_page(user):
    catalog = Catalog(service)
    st.title("Catalog")
    found = catalog.search(user, st.text_input("Search metrics, tables and columns"))
    st.caption(f"{len(found)} results")
    if found:
        st.dataframe(pd.DataFrame(found)[["kind", "label", "description", "detail", "owner"]], hide_index=True)
    if not service.policy.can(user, "approve_descriptions"):
        return
    st.subheader("Draft descriptions")
    if (n := len(catalog.missing(user))) and st.button(f"Draft descriptions for {n} columns"):
        catalog.draft(user)
        st.rerun()
    drafts = catalog.drafts(user)
    if not drafts:
        st.caption("No drafts are waiting.")
    for d in drafts[:10]:
        text = st.text_input(d["object"], d["text"], key=f"text{d['id']}")
        left, right, _ = st.columns([1, 1, 4])
        if left.button("Approve", key=f"yes{d['id']}"):
            catalog.decide(user, d["id"], True, text)
            st.rerun()
        if right.button("Reject", key=f"no{d['id']}"):
            catalog.decide(user, d["id"], False)
            st.rerun()
    if len(drafts) > 10:
        st.caption(f"{len(drafts) - 10} more drafts after these.")


def audit_page(user):
    st.title("Audit log")
    left, right = st.columns(2)
    text = left.text_input("Search questions, metrics and SQL")
    status = right.selectbox("Status", ["", "answered", "declined", "denied", "error"])
    rows = service.audit.read(200, status=status or None, text=text or None)
    if rows:
        st.dataframe(pd.DataFrame(rows)[["at", "user", "role", "client", "status", "question", "metrics", "reason",
                                         "row_count", "duration_ms", "rules", "sql", "release"]], hide_index=True)
    else:
        st.caption("Nothing matches.")


try:
    user = identity.who(st.session_state.get("token"), service.policy)
    if user is None:
        sign_in()
    else:
        pages = [st.Page(lambda: question_page(user), title="Ask", url_path="ask", default=True),
                 st.Page(lambda: catalog_page(user), title="Catalog", url_path="catalog")]
        if service.policy.can(user, "read_audit"):
            pages.append(st.Page(lambda: audit_page(user), title="Audit log", url_path="audit"))
        page = st.navigation(pages)
        st.sidebar.markdown(f"Signed in as **{user.name}**, {user.role.replace('_', ' ')}")
        if st.sidebar.button("Sign out"):
            st.session_state.clear()
            st.rerun()
        page.run()
except PlatformError as e:
    st.error(str(e))

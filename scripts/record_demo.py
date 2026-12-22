"""Record real answers for the demo page. Run `gdp build` first, then `python scripts/record_demo.py`."""
import json
import re
from pathlib import Path

from platform_app.ask import ask, show
from platform_app.planner import KeywordPlanner
from platform_app.service import QueryService

USERS = [("ana", "Analyst", "All regions. No costs, profit or personal data."),
         ("farid", "Finance", "All regions, with costs and profit. No personal data."),
         ("rosa", "Regional manager", "The North region only, with profit and customer names."),
         ("dara", "Data steward", "Everything, plus the audit log.")]
QUESTIONS = ["Net revenue by store region in 2026", "What is our gross margin?", "Top 3 customers by revenue",
             "Net revenue in the South region last quarter", "Monthly net revenue in 2026",
             "Why did revenue fall in September?"]


def main():
    service, planner = QueryService(), KeywordPlanner()
    out = {"users": [dict(zip(("id", "role", "sees"), u)) for u in USERS], "data_through": service.info["data_through"],
           "questions": []}
    for q in QUESTIONS:
        answers = []
        for name, *_ in USERS:
            a = ask(service, planner, service.policy.user(name), q, "demo")
            e = service.audit.read(1)[0]
            item = {"status": a.status, "text": a.text, "ms": e["duration_ms"]}
            if r := a.result:
                units = {d["name"]: d["unit"] for d in r.definitions}
                m = r.request.metrics[0]
                item |= {"notes": r.notes, "rules": json.loads(e["rules"]),
                         "sql": re.sub(r"/\*.*?\*/\s*", "", r.sql, flags=re.S),
                         "definitions": [f"{d['label']}: {d['description']} Owner: {d['owner']}." for d in r.definitions],
                         "rows": [{"label": " ".join(str(v) for v in row[:len(r.request.group_by)]),
                                   "value": row[r.columns.index(m)], "shown": show(row[r.columns.index(m)], units[m])}
                                  for row in r.rows]}
            answers.append(item)
        out["questions"].append({"q": q, "answers": answers})
    page = Path(__file__).parent.parent / "docs" / "index.html"
    data = json.dumps(out, separators=(",", ":")).replace("<", "\\u003c")
    text, n = re.subn(r'(<script id="demo" type="application/json">).*?(</script>)',
                      lambda m: m.group(1) + data + m.group(2), page.read_text(), flags=re.S)
    assert n == 1
    page.write_text(text)
    for q in out["questions"]:
        print(q["q"], [a["text"] for a in q["answers"]])


if __name__ == "__main__":
    main()

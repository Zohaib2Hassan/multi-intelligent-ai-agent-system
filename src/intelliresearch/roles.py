"""Who the report is for. A role changes which checked claims come first, never which claims pass."""
from __future__ import annotations

ROLES = {
    "analyst": {
        "label": "Analyst",
        "focus": "figures, changes over time, comparisons, and the conditions or definitions attached to each figure",
        "headings": ["Key figures", "What changed", "Conditions and limits"],
        "questions": ["Which numbers changed, and by how much?", "Where do these documents disagree?",
                      "What conditions or limits apply to the main figures?"]},
    "marketer": {
        "label": "Marketer",
        "focus": "who the product or service is for, what it does for them, the proof behind each benefit, and the limits "
                 "that must be mentioned with it",
        "headings": ["What you can say", "Who it is for", "Limits to mention"],
        "questions": ["Which benefits can we claim, and what is the proof?", "Who is this for, and what problem does it solve?",
                      "What limits must we mention when we promote this?"]},
    "pm": {
        "label": "Product manager",
        "focus": "user needs and problems, what is done and what is only planned, dates, dependencies and risks",
        "headings": ["Problems and needs", "Status and dates", "Risks and dependencies"],
        "questions": ["What is done, and what is only planned?", "What problems do users report?",
                      "Which dates, dependencies and risks are mentioned?"]},
    "creator": {
        "label": "Creator",
        "focus": "the most surprising or useful facts first, in short plain sentences that work in a script or a post",
        "headings": ["Start with this", "The story", "Good to know"],
        "questions": ["What are the most surprising facts here?", "How would you explain this to a beginner?",
                      "What happened, in order?"]},
    "researcher": {
        "label": "Researcher",
        "focus": "methods, findings, sample sizes, stated limitations, and where the sources disagree",
        "headings": ["Findings", "Methods and scope", "Limitations and disagreements"],
        "questions": ["What was studied, how, and what was found?", "What limitations do the authors state?",
                      "Where do the sources agree and disagree?"]},
}


def check_role(role) -> str:
    if role in (None, ""):
        return ""
    if not isinstance(role, str) or role not in ROLES:
        raise ValueError("Please choose one of the listed roles.")
    return role


def for_reader(question: str, role: str, headings: bool = False) -> str:
    """The question as the planner and writer see it. Without a role it is unchanged."""
    if not role:
        return question
    use = f" Use these headings, and leave out any that no claim fits: {'; '.join(ROLES[role]['headings'])}." if headings else ""
    return (f"{question}\nReader: {ROLES[role]['label'].lower()}. Of the points that answer the question, put these first: "
            f"{ROLES[role]['focus']}. Do not add advice, opinions or anything else the sources do not say.{use}")

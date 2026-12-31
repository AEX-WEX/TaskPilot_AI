"""Rank resume evidence for an application and check numeric claims before review."""
import re

NUMBER = re.compile(r"\d+(?:[.,]\d+)*(?:%|\+)?")
ACTION = re.compile(r"^(built|led|developed|created|designed|improved|cut|reduced|deployed|achieved|implemented|delivered|re-architected|scaled|automated|increased|optimized|trained|launched|managed|engineered|analyzed)\b", re.I)
BULLET = re.compile(r"^[•●▪–—*-]\s*")
STOP = set("the for with and from you your this our that will are has have work team experience role using".split())


TOPICS = [
    ("Model evaluation", r"backtest|held-out|exact-match|evaluation"),
    ("Forecasting", r"forecast|nowcast|MAE|RMSE"),
    ("Production AI", r"speech-to|inference|LLM pipeline"),
    ("Retrieval", r"RAG\b|retrieval|BM25"),
    ("Engineering leadership", r"team of|led a team"),
    ("Reliability", r"resilien|uptime|failure"),
]


def terms(text):
    return set(re.findall(r"[a-z]{3,}", text.lower())) - STOP


def clean_spacing(text):
    text = re.sub(r"\b([B-HJ-Z]) ([a-z]{3,})", r"\1\2", text)
    text = re.sub(r"(?<=[a-z])(?=\d)|(?<=[%+)])(?=[a-z])|(?<=\d)(?=[a-z]{3,})", " ", text)
    text = re.sub(r"(?<=[a-z])(?=\()|(?<=\d)(?=\()|(?<=;)(?=\d)", " ", text)
    text = re.sub(r"\b(Ran|Developed|Traced|Built|Led)(?=[a-z])", r"\1 ", text)
    text = re.sub(r"\b(with|from|using|to|under|in|on|a)(?=table-aware|deterministic|local|progressive|under|team\b)", r"\1 ", text)
    text = re.sub(r"\b(error|chunking|level)(and)\b", r"\1 \2", text)
    text = re.sub(r"\b(MAE|set|summarization|deployment|system|doctors|min|features)(than|with|as|that|across|for|to)\b", r"\1 \2", text)
    text = re.sub(r"\b(production|from|processing|hyperlocal|forecasting|avoidance|adding|and|drive|including)(speech|sequential|to|solar|systems|for|volatility|DSM|T)\b", r"\1 \2", text)
    text = text.replace("processingtoprogressive", "processing to progressive").replace("includingT ata", "including Tata")
    text = text.replace("it\u2019sused", "it\u2019s used").replace(" ,", ",")
    return text


def evidence(resume, posting):
    keywords = terms(posting)
    points = []
    current = ""
    for line in [*resume.splitlines(), ""]:
        line = clean_spacing(line.strip())
        if current and line and not BULLET.match(line) and not ACTION.match(line) and not current.endswith((".", "!", "?")):
            if len(current) + len(line) < 650 and not re.search(r"@|https?://|\b20\d\d\b", line):
                current += " " + line
                continue
        if current and (ACTION.match(current) or NUMBER.search(current)) and not re.search(r"@|https?://|\d{8,}", current):
            points.append(current)
        current = ""
        if BULLET.match(line) or ACTION.match(line):
            current = BULLET.sub("", line).strip()
    def rank(point):
        measured = bool(re.search(r"%|\d\+|\d+ (?:seconds?|minutes?|hours?|users?|doctors?|ms|s)\b", point))
        return len(terms(point) & keywords) * 2 + 3 * measured + bool(NUMBER.search(point))
    return sorted(dict.fromkeys(points), key=rank, reverse=True)


def application_body(facts):
    company = facts.get("company") or "your company"
    role = facts.get("role") or "the open position"
    name = facts.get("recruiter_name") or "Hiring Team"
    sender = facts.get("sender_name") or "Applicant"
    resume = facts.get("resume_excerpt") or ""
    posting = role + " " + (facts.get("job_description_excerpt") or "")
    parts = [f"Hi {name},", f"I came across the opening for {role} at {company} and would like to apply."]
    degree = ""
    if re.search(r"B\.?\s*Tech|Bachelor of Technology", resume, re.I) and re.search(r"IIT Bombay|Indian Institute of Technology Bombay", resume, re.I):
        degree = "\nB.Tech, IIT Bombay"
        parts.append("I hold a B.Tech from IIT Bombay.")
    points = facts.get("resume_highlights") or evidence(resume, posting)
    if points:
        parts.append("A few relevant contributions:")
        seen = set()
        for point in points:
            topic = next((label for label, pattern in TOPICS if re.search(pattern, point, re.I)), "Project impact")
            if topic in seen and topic != "Project impact":
                continue
            seen.add(topic)
            parts.append(f"\u2022 **{topic}:** " + NUMBER.sub(r"**\g<0>**", point))
            if sum(line.startswith("\u2022") for line in parts) == 4:
                break
    parts.append(f"I would welcome the opportunity to discuss how I could contribute to the {role} position at {company}.")
    if facts.get("resume_filename"):
        parts.append("Please find my resume attached for your consideration.")
    parts.extend(["Regards,", sender + degree])
    return "\n\n".join(parts)


def supported(body, facts):
    highlights = facts.get("resume_highlights") or []
    source = (facts.get("resume_excerpt") or "") + " " + " ".join(highlights)
    for field in ("role", "company", "recruiter_name", "sender_name"):
        source += " " + (facts.get(field) or "")
    if set(NUMBER.findall(body)) - set(NUMBER.findall(source)):
        return False
    if highlights:
        bullets = [line for line in body.splitlines() if line.strip().startswith("•")]
        if not bullets:
            return False
        metrics = set(NUMBER.findall(" ".join(highlights)))
        if metrics and not metrics.intersection(NUMBER.findall(" ".join(bullets))):
            return False
    return True

"""Rank resume evidence for an application and check numeric claims before review.

Uses only text rules, no AI model. app/services/email.py calls ``evidence`` to pick the resume points
given to the model. app/agents/pipeline.py calls ``supported`` to check the model's email, and
``application_body`` to write one when there is no usable AI reply. The user reviews every draft.
"""
import re

# A number as written in a resume: 12, 1,200, 3.5, 40%, 10+.
NUMBER = re.compile(r"\d+(?:[.,]\d+)*(?:%|\+)?")
# Resume points usually start with one of these verbs, even when the PDF lost its bullet symbols.
ACTION = re.compile(r"^(built|led|developed|created|designed|improved|cut|reduced|deployed|achieved|implemented|delivered|re-architected|scaled|automated|increased|optimized|trained|launched|managed|engineered|analyzed)\b", re.I)
BULLET = re.compile(r"^[•●▪–—*-]\s*")
# Common words that say nothing about how well a point fits the job.
STOP = set("the for with and from you your this our that will are has have work team experience role using".split())


# Bold label for each bullet in the email. The first matching pattern wins, so order matters.
TOPICS = [
    ("Model evaluation", r"backtest|held-out|exact-match|evaluation"),
    ("Forecasting", r"forecast|nowcast|MAE|RMSE"),
    ("Production AI", r"speech-to|inference|LLM pipeline"),
    ("Retrieval", r"RAG\b|retrieval|BM25"),
    ("Engineering leadership", r"team of|led a team"),
    ("Reliability", r"resilien|uptime|failure"),
]


# Set of meaningful lowercase words, used to compare a resume point with the job posting.
def terms(text):
    return set(re.findall(r"[a-z]{3,}", text.lower())) - STOP


# Text taken from a PDF often has missing or extra spaces ("Builta", "T eam"). These rules repair the
# patterns seen in resumes. Several target exact words, so they do nothing for most other text.
def clean_spacing(text):
    # Join a capital split from its word. A and I are left out because they are real words.
    text = re.sub(r"\b([B-HJ-Z]) ([a-z]{3,})", r"\1\2", text)
    # Add the space missing between words, numbers and brackets.
    text = re.sub(r"(?<=[a-z])(?=\d)|(?<=[%+)])(?=[a-z])|(?<=\d)(?=[a-z]{3,})", " ", text)
    text = re.sub(r"(?<=[a-z])(?=\()|(?<=\d)(?=\()|(?<=;)(?=\d)", " ", text)
    # Split known words that got glued together.
    text = re.sub(r"\b(Ran|Developed|Traced|Built|Led)(?=[a-z])", r"\1 ", text)
    text = re.sub(r"\b(with|from|using|to|under|in|on|a)(?=table-aware|deterministic|local|progressive|under|team\b)", r"\1 ", text)
    text = re.sub(r"\b(error|chunking|level)(and)\b", r"\1 \2", text)
    text = re.sub(r"\b(MAE|set|summarization|deployment|system|doctors|min|features)(than|with|as|that|across|for|to)\b", r"\1 \2", text)
    text = re.sub(r"\b(production|from|processing|hyperlocal|forecasting|avoidance|adding|and|drive|including)(speech|sequential|to|solar|systems|for|volatility|DSM|T)\b", r"\1 \2", text)
    text = text.replace("processingtoprogressive", "processing to progressive").replace("includingT ata", "including Tata")
    text = text.replace("it\u2019sused", "it\u2019s used").replace(" ,", ",")
    return text


# Returns the resume's achievement lines, best match for the posting first, without duplicates.
def evidence(resume, posting):
    keywords = terms(posting)
    points = []
    current = ""
    # The extra empty line at the end makes the loop save the last point.
    for line in [*resume.splitlines(), ""]:
        line = clean_spacing(line.strip())
        # A point can wrap over several lines. Join the next line unless a new point starts, or the line
        # looks like contact details or a dated heading. The length limit stops runaway joining.
        if current and line and not BULLET.match(line) and not ACTION.match(line) and not current.endswith((".", "!", "?")):
            if len(current) + len(line) < 650 and not re.search(r"@|https?://|\b20\d\d\b", line):
                current += " " + line
                continue
        # Keep only lines that show an action or a number, and never contact details (email, link, phone).
        if current and (ACTION.match(current) or NUMBER.search(current)) and not re.search(r"@|https?://|\d{8,}", current):
            points.append(current)
        current = ""
        if BULLET.match(line) or ACTION.match(line):
            current = BULLET.sub("", line).strip()
    # Shared words with the posting count most, then a measured result, then any number at all.
    def rank(point):
        measured = bool(re.search(r"%|\d\+|\d+ (?:seconds?|minutes?|hours?|users?|doctors?|ms|s)\b", point))
        return len(terms(point) & keywords) * 2 + 3 * measured + bool(NUMBER.search(point))
    return sorted(dict.fromkeys(points), key=rank, reverse=True)


# Ready-to-review application email in simple markdown, built only from the given facts.
def application_body(facts):
    company = facts.get("company") or "your company"
    role = facts.get("role") or "the open position"
    name = facts.get("recruiter_name") or "Hiring Team"
    sender = facts.get("sender_name") or "Applicant"
    resume = facts.get("resume_excerpt") or ""
    posting = role + " " + (facts.get("job_description_excerpt") or "")
    parts = [f"Hi {name},", f"I came across the opening for {role} at {company} and would like to apply."]
    degree = ""
    # The degree is mentioned only when the resume really states it.
    if re.search(r"B\.?\s*Tech|Bachelor of Technology", resume, re.I) and re.search(r"IIT Bombay|Indian Institute of Technology Bombay", resume, re.I):
        degree = "\nB.Tech, IIT Bombay"
        parts.append("I hold a B.Tech from IIT Bombay.")
    points = facts.get("resume_highlights") or evidence(resume, posting)
    if points:
        parts.append("A few relevant contributions:")
        # At most 4 bullets, one per topic, so the email shows a range of work. The general
        # "Project impact" label may repeat.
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


# Safety check on an AI-written application: False means it must not be used.
# It checks numbers only. An invented claim without a number is not caught here.
def supported(body, facts):
    highlights = facts.get("resume_highlights") or []
    source = (facts.get("resume_excerpt") or "") + " " + " ".join(highlights)
    for field in ("role", "company", "recruiter_name", "sender_name"):
        source += " " + (facts.get(field) or "")
    # Every number in the email must also appear in the resume or the other known facts.
    if set(NUMBER.findall(body)) - set(NUMBER.findall(source)):
        return False
    # The email must have bullets, and use at least one measured result when the resume has any.
    if highlights:
        bullets = [line for line in body.splitlines() if line.strip().startswith("•")]
        if not bullets:
            return False
        metrics = set(NUMBER.findall(" ".join(highlights)))
        if metrics and not metrics.intersection(NUMBER.findall(" ".join(bullets))):
            return False
    return True

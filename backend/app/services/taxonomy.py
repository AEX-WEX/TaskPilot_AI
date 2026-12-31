"""The built-in task categories, and creating them for a new user.

Each user gets their own copy, which they can edit, so changes to this list only reach new users.
``keywords`` drive the rule-based classifier (``services.classification``) and ``base_weight`` gives
the starting "impact" points in the priority engine (``services.priority``).
"""
from __future__ import annotations

import re
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.task import Category

# The order here is the display order. "other" is the fallback when no keyword matches, so it has none.
SYSTEM_CATEGORIES: list[dict] = [
    {
        "slug": "job-applications",
        "name": "Job Applications",
        "color": "#D9482B",
        "base_weight": 11,
        "description": "Applications, resumes and outreach to recruiters.",
        "keywords": [
            "resume", "cv", "cover letter", "job application", "apply for", "apply to", "job posting",
            "recruiter", "hiring manager", "career portal", "linkedin", "portfolio", "referral",
            "application", "job description", "send my resume", "submit resume", "job",
        ],
    },
    {
        "slug": "emails-communication",
        "name": "Emails and Communication",
        "color": "#3F6A8A",
        "base_weight": 4,
        "description": "Email replies, messages and other correspondence.",
        "keywords": [
            "email", "e-mail", "reply", "respond", "inbox", "message", "send mail", "mail back",
            "contact", "draft email", "newsletter", "respond to", "text back",
        ],
    },
    {
        "slug": "follow-ups",
        "name": "Follow-ups",
        "color": "#C08A2E",
        "base_weight": 7,
        "description": "Checking back in with people or chasing open threads.",
        "keywords": [
            "follow up", "follow-up", "followup", "check in", "chase", "ping", "get back to",
            "touch base", "circle back",
        ],
    },
    {
        "slug": "interviews",
        "name": "Interviews",
        "color": "#2F6F62",
        "base_weight": 14,
        "description": "Interview preparation and interview-day logistics.",
        "keywords": [
            "interview", "mock interview", "technical round", "hr round", "onsite", "phone screen",
            "recruiter call", "system design", "behavioral questions", "leetcode", "coding round",
            "hiring round",
        ],
    },
    {
        "slug": "professional-work",
        "name": "Professional Work",
        "color": "#44506B",
        "base_weight": 8,
        "description": "Reports, presentations, stakeholders and deliverables.",
        "keywords": [
            "report", "presentation", "deck", "stakeholder", "client", "proposal", "quarterly", "okr",
            "status update", "deliverable", "slides", "performance review", "strategy",
        ],
    },
    {
        "slug": "development-coding",
        "name": "Development and Coding",
        "color": "#4F7A3A",
        "base_weight": 6,
        "description": "Building, fixing and shipping software.",
        "keywords": [
            "code", "coding", "bug", "fix the", "implement", "refactor", "deploy", "api", "feature",
            "pull request", "debug", "database", "backend", "frontend", "repository", "git", "docker",
            "python", "react", "typescript", "project", "rag", "llm", "software", "test suite",
        ],
    },
    {
        "slug": "learning-research",
        "name": "Learning and Research",
        "color": "#6B7F9E",
        "base_weight": 4,
        "description": "Courses, papers, reading and deliberate practice.",
        "keywords": [
            "learn", "study", "research", "course", "tutorial", "read paper", "paper", "documentation",
            "explore", "investigate", "literature", "lecture", "revise", "notes on", "understand",
        ],
    },
    {
        "slug": "personal",
        "name": "Personal",
        "color": "#B06A6A",
        "base_weight": 3,
        "description": "Errands, home and everything outside work.",
        "keywords": [
            "buy", "groceries", "clean", "laundry", "birthday", "gift", "errand", "home", "cook",
            "call mom", "call dad", "family", "vacation", "trip", "pack", "shopping", "renew passport",
        ],
    },
    {
        "slug": "finance",
        "name": "Finance",
        "color": "#8A6A2F",
        "base_weight": 9,
        "description": "Bills, taxes, invoices and money admin.",
        "keywords": [
            "pay", "bill", "invoice", "tax", "budget", "bank", "rent", "insurance", "subscription",
            "expense", "salary", "receipt", "reimburse", "loan", "emi", "credit card", "invest",
        ],
    },
    {
        "slug": "meetings",
        "name": "Meetings",
        "color": "#9A5B45",
        "base_weight": 6,
        "description": "Calls, syncs and scheduled conversations.",
        "keywords": [
            "meeting", "call with", "sync", "standup", "stand-up", "1:1", "one on one",
            "catch up with", "zoom", "calendar invite", "schedule meeting", "agenda",
        ],
    },
    {
        "slug": "health",
        "name": "Health",
        "color": "#4C8A6A",
        "base_weight": 6,
        "description": "Medical appointments, exercise and wellbeing.",
        "keywords": [
            "doctor", "dentist", "gym", "workout", "run", "exercise", "medicine", "prescription",
            "therapy", "sleep", "diet", "yoga", "medical", "checkup", "refill", "meditate", "stretch",
        ],
    },
    {
        "slug": "other",
        "name": "Other",
        "color": "#7A756B",
        "base_weight": 2,
        "description": "Anything that does not fit elsewhere yet.",
        "keywords": [],
    },
]

SYSTEM_SLUGS = [c["slug"] for c in SYSTEM_CATEGORIES]


def slugify(name: str) -> str:
    """Lowercase URL slug, or "" when the name has no letters or digits at all."""
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return slug[:80].strip("-")


async def seed_categories(db: AsyncSession, user_id: uuid.UUID) -> list[Category]:
    """Give a user the built-in categories if they have none yet. Flushes but does not commit."""
    existing = (await db.execute(select(Category).where(Category.user_id == user_id))).scalars().all()
    if existing:
        return list(existing)
    cats: list[Category] = []
    for i, spec in enumerate(SYSTEM_CATEGORIES):
        cat = Category(
            user_id=user_id,
            name=spec["name"],
            slug=spec["slug"],
            description=spec["description"],
            color=spec["color"],
            keywords=list(spec["keywords"]),
            is_system=True,
            base_weight=spec["base_weight"],
            sort_order=i,
        )
        db.add(cat)
        cats.append(cat)
    await db.flush()
    return cats

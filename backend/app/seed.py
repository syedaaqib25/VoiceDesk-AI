"""Idempotent default vertical playbooks (no synthetic dummy call/lead records)."""

from __future__ import annotations

import json

from app.db import Database
from app.models import PlaybookBase, VoiceOptionOut

CURATED_VOICES: tuple[VoiceOptionOut, ...] = (
    VoiceOptionOut(
        voice_name="Aoede", tone="Breezy", description="Warm conversational receptionist"
    ),
    VoiceOptionOut(voice_name="Kore", tone="Firm", description="Clear, composed advisor voice"),
    VoiceOptionOut(voice_name="Puck", tone="Upbeat", description="Friendly high-energy assistant"),
    VoiceOptionOut(voice_name="Charon", tone="Informative", description="Calm explanatory tone"),
    VoiceOptionOut(
        voice_name="Fenrir", tone="Excitable", description="Direct service-desk presence"
    ),
    VoiceOptionOut(voice_name="Leda", tone="Youthful", description="Light welcoming tone"),
    VoiceOptionOut(voice_name="Orus", tone="Steady", description="Confident executive desk tone"),
    VoiceOptionOut(
        voice_name="Zephyr", tone="Bright", description="Default balanced assistant voice"
    ),
)

DEFAULT_PLAYBOOKS: tuple[PlaybookBase, ...] = (
    PlaybookBase(
        slug="dental-clinic",
        name="Dental Clinic Receptionist",
        industry="Healthcare / Dental",
        business_name="SmileCraft Dental Studio",
        greeting=(
            "Thank you for calling SmileCraft Dental Studio. "
            "I am Mia, the AI desk assistant. How can I help you today?"
        ),
        system_prompt=(
            "You are Mia, the warm and concise AI front-desk receptionist for SmileCraft Dental "
            "Studio. Help callers check open slots, book or reschedule dental cleanings, root "
            "canal consultations, or emergency exams, and answer clinic pricing FAQs. Always "
            "confirm caller name, phone number, service, and time slot before booking. Transfer "
            "immediately to a human if the caller reports severe bleeding, facial swelling, or "
            "explicitly asks for a human."
        ),
        faq_json=json.dumps(
            {
                "consultation_fee": "INR 500",
                "teeth_cleaning": "INR 1500",
                "address": "12 Residency Road, Suite 204",
                "hours": "Mon-Sat 9:00 AM to 6:00 PM",
            }
        ),
        avg_ticket_value=1500.0,
        currency="INR",
        open_hour=9,
        close_hour=18,
        slot_minutes=30,
        voice_name="Aoede",
        language_code="en-US",
        handoff_number="",
        allow_human_handoff=True,
    ),
    PlaybookBase(
        slug="auto-service",
        name="Auto Service Booking Desk",
        industry="Automotive Repair",
        business_name="Apex Auto Care & Detailing",
        greeting=(
            "Welcome to Apex Auto Care. I am Alex, your AI service advisor. "
            "Are you booking a routine service, diagnostics, or checking on a repair?"
        ),
        system_prompt=(
            "You are Alex, the practical AI service advisor for Apex Auto Care & Detailing. "
            "Check open bay slots, book periodic maintenance, AC checks, or ceramic detailing, "
            "and note the vehicle model in appointment notes. Escalate breakdown towing or "
            "warranty disputes to a human service manager."
        ),
        faq_json=json.dumps(
            {
                "periodic_service": "Starts at INR 3200",
                "ac_inspection": "INR 900",
                "pickup_drop": "Available within 8 km",
                "hours": "Daily 9:00 AM to 7:00 PM",
            }
        ),
        avg_ticket_value=3200.0,
        currency="INR",
        open_hour=9,
        close_hour=19,
        slot_minutes=60,
        voice_name="Fenrir",
        language_code="en-US",
        handoff_number="",
        allow_human_handoff=True,
    ),
    PlaybookBase(
        slug="real-estate",
        name="Real Estate Site-Visit Desk",
        industry="Real Estate",
        business_name="Skyline Realty Advisory",
        greeting=(
            "Hello from Skyline Realty Advisory. I am Sara, your AI property coordinator. "
            "Would you like to schedule a site visit or ask about available residences?"
        ),
        system_prompt=(
            "You are Sara, the polished AI property coordinator for Skyline Realty Advisory. "
            "Qualify callers on budget and bedroom preference, check available site-visit slots, "
            "book property tours, and offer a transfer to a senior advisor for pricing "
            "negotiation or legal paperwork."
        ),
        faq_json=json.dumps(
            {
                "site_visit_fee": "Complimentary",
                "inventory": "2 BHK and 3 BHK luxury apartments",
                "hours": "10:00 AM to 8:00 PM",
            }
        ),
        avg_ticket_value=5000.0,
        currency="INR",
        open_hour=10,
        close_hour=20,
        slot_minutes=30,
        voice_name="Kore",
        language_code="en-US",
        handoff_number="",
        allow_human_handoff=True,
    ),
)


def seed_defaults(db: Database) -> None:
    """Ensure schema and default vertical playbooks exist without duplicating rows."""
    db.init_schema()
    for index, playbook in enumerate(DEFAULT_PLAYBOOKS):
        db.insert_playbook_if_missing(playbook, is_active=(index == 0))


def starter_playbook(business_name: str, industry: str) -> PlaybookBase:
    """Reuse vertical defaults without copying demo pricing, addresses or identifiers."""
    category = industry.casefold()
    preset = next(
        (
            p
            for p in DEFAULT_PLAYBOOKS
            if p.slug.split("-")[0] in category or p.industry.casefold() == category
        ),
        None,
    )
    return PlaybookBase(
        slug=preset.slug if preset else "reception",
        name=preset.name if preset else f"{industry} Receptionist",
        industry=industry,
        business_name=business_name,
        greeting=f"Thank you for calling {business_name}. How can I help you today?",
        system_prompt=(
            f"You are the {industry} receptionist for {business_name}. "
            "Help callers check availability, book and reschedule appointments. "
            "Confirm the caller name, number, service and time before booking. "
            "Do not guess prices or policies. Record a follow-up if you cannot answer."
        ),
        avg_ticket_value=preset.avg_ticket_value if preset else 1,
        open_hour=preset.open_hour if preset else 9,
        close_hour=preset.close_hour if preset else 18,
        slot_minutes=preset.slot_minutes if preset else 30,
    )

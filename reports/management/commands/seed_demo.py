"""Management command to seed reproducible Trackify demonstration data."""

import secrets
from datetime import timedelta
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.utils import timezone
from PIL import Image, ImageDraw

from reports.models import Report
from reports.services.workflow import submit_report

User = get_user_model()


def _make_demo_phone_image(filename: str, variant: int = 0) -> ContentFile:
    """Create a synthetic smartphone JPEG image using Pillow for demonstration."""
    img = Image.new("RGB", (320, 480), color=(24, 28, 36))
    draw = ImageDraw.Draw(img)
    # Phone body
    draw.rectangle([50, 30, 270, 450], fill=(38, 42, 52), outline=(90, 100, 120), width=4)
    # Screen
    draw.rectangle([66, 55, 254, 410], fill=(15, 23, 42))
    # Blue sticker accent
    offset = variant * 4
    draw.ellipse([130 + offset, 330 + offset, 185 + offset, 385 + offset], fill=(37, 99, 235))
    buffer = BytesIO()
    img.save(buffer, format="JPEG", quality=90)
    return ContentFile(buffer.getvalue(), name=filename)


def _make_demo_fraud_image(filename: str) -> ContentFile:
    """Create a synthetic distinct JPEG image for the fraud reuse scenario."""
    img = Image.new("RGB", (240, 240), color=(180, 45, 45))
    draw = ImageDraw.Draw(img)
    draw.rectangle([40, 40, 200, 200], fill=(245, 158, 11))
    buffer = BytesIO()
    img.save(buffer, format="JPEG", quality=90)
    return ContentFile(buffer.getvalue(), name=filename)


class Command(BaseCommand):
    help = "Seed reproducible demonstration users and lost/found scenarios through real services."

    def handle(self, *args, **options):
        now = timezone.now()

        owner_password = secrets.token_urlsafe(12)
        finder_password = secrets.token_urlsafe(12)

        owner, _ = User.objects.get_or_create(
            username="demo_owner",
            defaults={"email": "demo_owner@university.edu"},
        )
        owner.email = "demo_owner@university.edu"
        owner.set_password(owner_password)
        owner.save()

        finder, _ = User.objects.get_or_create(
            username="demo_finder",
            defaults={"email": "demo_finder@university.edu"},
        )
        finder.email = "demo_finder@university.edu"
        finder.set_password(finder_password)
        finder.save()

        created_count = 0
        matched_count = 0

        def ensure_report(reporter, report_type, title, **kwargs) -> Report:
            nonlocal created_count, matched_count
            existing = Report.objects.filter(
                reporter=reporter,
                report_type=report_type,
                title=title,
            ).first()
            if existing:
                return existing

            report = Report(
                reporter=reporter,
                report_type=report_type,
                title=title,
                **kwargs,
            )
            saved_report, matches, _ = submit_report(report)
            created_count += 1
            matched_count += len(matches)
            return saved_report

        # 1. Strong smartphone match with similar photographs.
        ensure_report(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Black Samsung Galaxy S23 Smartphone",
            description="Lost my black Samsung smartphone with a matte case and a small blue sticker near the library reading tables.",
            category=Report.Category.ELECTRONICS,
            brand_model="Samsung Galaxy S23",
            color="Black",
            distinctive_features="Small blue circular sticker on back, hairline scratch near charging port",
            location="University Main Library 2nd Floor",
            event_datetime=now - timedelta(days=3),
            image=_make_demo_phone_image("ali_lost_phone.jpg", variant=0),
            show_image_in_feed=True,
        )
        ensure_report(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Black Samsung Smartphone",
            description="Found a black Samsung mobile phone with a matte cover and small blue sticker at the main lib desk.",
            category=Report.Category.ELECTRONICS,
            brand_model="Samsung Galaxy S23",
            color="Black",
            distinctive_features="Small blue circular sticker on the back case",
            location="University Library 2nd Floor",
            event_datetime=now - timedelta(days=1),
            image=_make_demo_phone_image("sara_found_phone.jpg", variant=1),
            verification_question="What color sticker or mark is attached to the back of the phone case?",
        )

        # 2. Weaker text-only match (POSSIBLE / REVIEW range).
        ensure_report(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Navy Dell Laptop Backpack",
            description="Lost a dark blue notebook backpack in the CS dept hallway with a silver zipper pull.",
            category=Report.Category.BAGS,
            brand_model="Dell",
            color="Navy Blue",
            distinctive_features="Silver keychain zipper pull",
            location="CS Dept Ground Floor",
            event_datetime=now - timedelta(days=4),
        )
        ensure_report(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Blue Notebook Backpack",
            description="Found a blue laptop bag near Computer Science Department corridor with a broken front clip.",
            category=Report.Category.BAGS,
            brand_model="",
            color="Blue",
            distinctive_features="",
            location="Computer Science Department",
            event_datetime=now - timedelta(days=2),
            verification_question="What item was zipped inside the small top pocket?",
        )

        # 3. Different-category pair (must NOT match).
        ensure_report(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Silver Locker Keys with Red Tag",
            description="Lost a set of two silver locker keys with a red plastic tag near the gym.",
            category=Report.Category.KEYS,
            color="Silver",
            location="Sports Complex",
            event_datetime=now - timedelta(days=2),
        )
        ensure_report(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Silver Tag Student ID Card",
            description="Found a student ID card with a red lanyard near the sports complex.",
            category=Report.Category.DOCUMENTS,
            item_subcategory="Student ID",
            color="Silver",
            location="Sports Complex",
            event_datetime=now - timedelta(days=1),
            verification_question="What department name or lanyard charm is attached to the ID holder?",
        )

        # 6. Universal belongings examples (Wallet/Purse alias + custom OTHER category).
        ensure_report(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Brown Bi-Fold Leather Purse",
            description="Lost a dark brown leather wallet near the Student Union coffee counter.",
            category=Report.Category.WALLETS,
            item_subcategory="Purse",
            brand_model="Fossil",
            color="Brown",
            material="Leather",
            distinctive_features="Brass snap button and small coffee stain on inner flap",
            location="Student Union Coffee Counter",
            event_datetime=now - timedelta(days=2),
        )
        ensure_report(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Brown Fossil Leather Wallet",
            description="Found a brown leather wallet with brass snap button at the Student Union.",
            category=Report.Category.WALLETS,
            item_subcategory="Wallet",
            brand_model="Fossil",
            color="Brown",
            material="Leather",
            distinctive_features="Brass snap button on inner flap",
            location="Student Union",
            event_datetime=now - timedelta(hours=10),
            verification_question="What non-sensitive keepsake or receipt is tucked inside the side pocket?",
        )

        # 7. Additional universal Lost Items Feed examples (Cards, Jewelry, Documents, Cash, Other).
        ensure_report(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Blue University Bank Debit Card in Sleeve",
            description="Lost a blue debit card inside a clear plastic sleeve near the campus ATM booth.",
            category=Report.Category.PAYMENT_CARDS,
            item_subcategory="Debit Card",
            brand_model="University Bank",
            color="Blue",
            location="Campus ATM Booth",
            event_datetime=now - timedelta(days=1),
        )
        ensure_report(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Silver Crescent Pendant Necklace",
            description="Lost a thin silver pendant chain near the Arts Auditorium entrance.",
            category=Report.Category.JEWELRY,
            item_subcategory="Necklace",
            color="Silver",
            material="Metal",
            distinctive_features="Crescent moon pendant charm",
            location="Arts Auditorium",
            event_datetime=now - timedelta(days=1),
        )
        ensure_report(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="White Envelope with Currency Notes",
            description="Lost a sealed white paper envelope containing currency notes near the registrar desk.",
            category=Report.Category.CASH,
            item_subcategory="Cash Envelope",
            color="White",
            material="Paper",
            location="Registrar Office",
            event_datetime=now - timedelta(hours=18),
        )
        ensure_report(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Black Aluminum Camera Tripod",
            description="Lost a folding black aluminum camera tripod in a black zip pouch.",
            category=Report.Category.OTHER,
            custom_category="Camera Tripod",
            item_subcategory="Folding Tripod",
            color="Black",
            material="Aluminum",
            distinctive_features="Orange quick-release mounting plate",
            location="Media Studio",
            event_datetime=now - timedelta(hours=14),
        )

        # 4. Found event earlier than lost event (must be excluded).
        ensure_report(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Casio FX-991EX Scientific Calculator",
            description="Lost my black Casio FX-991EX scientific calculator after the calculus exam.",
            category=Report.Category.ELECTRONICS,
            brand_model="Casio FX-991EX",
            color="Black",
            location="Lecture Hall B",
            event_datetime=now - timedelta(days=1),
        )
        ensure_report(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Casio FX-991EX Scientific Calculator",
            description="Found a black Casio FX-991EX scientific calculator inside Lecture Hall B.",
            category=Report.Category.ELECTRONICS,
            brand_model="Casio FX-991EX",
            color="Black",
            location="Lecture Hall B",
            event_datetime=now - timedelta(days=5),
            verification_question="What initials are scratched onto the sliding cover?",
        )

        # 5. Copied-photo scenario triggering fraud rules (cross-user same-type photo + contact bait).
        ensure_report(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Red Wireless Earbuds Case",
            description="Found red wireless earbuds case in cafeteria.",
            category=Report.Category.ACCESSORIES,
            color="Red",
            location="Student Cafeteria",
            event_datetime=now - timedelta(hours=12),
            image=_make_demo_fraud_image("shared_suspicious_photo_1.jpg"),
            verification_question="Which brand logo is printed inside the lid?",
        )
        flagged_report = ensure_report(
            reporter=owner,
            report_type=Report.ReportType.FOUND,
            title="Red Earbuds Charging Case (Suspicious)",
            description="Found red earbuds case! Contact me on WhatsApp 03001234567 or https://example.com",
            category=Report.Category.ACCESSORIES,
            color="Red",
            location="Student Cafeteria",
            event_datetime=now - timedelta(hours=6),
            image=_make_demo_fraud_image("shared_suspicious_photo_2.jpg"),
            verification_question="What sticker is on the bottom?",
        )

        self.stdout.write(self.style.SUCCESS("Trackify demo data seeded successfully."))
        self.stdout.write(f"New reports created: {created_count} | New matches generated: {matched_count}")
        self.stdout.write(
            f"Fraud scenario report #{flagged_report.pk}: level={flagged_report.fraud_level}, "
            f"score={flagged_report.fraud_score}, reasons={flagged_report.fraud_reasons}"
        )
        self.stdout.write("")
        self.stdout.write("Generated demo credentials (save these for this session):")
        self.stdout.write(f"  demo_owner  | password: {owner_password}")
        self.stdout.write(f"  demo_finder | password: {finder_password}")

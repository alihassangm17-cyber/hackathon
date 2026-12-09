"""Reproducible matching algorithm benchmark management command."""

from __future__ import annotations

import time
from datetime import timedelta
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageDraw

from reports.models import Report
from reports.services.images import populate_report_image_metadata
from reports.services.matching import evaluate_report_pair, rank_candidates

User = get_user_model()


def _make_benchmark_photo(name: str, variant: int = 0) -> ContentFile:
    img = Image.new("RGB", (180, 240), color=(22, 28, 38))
    draw = ImageDraw.Draw(img)
    offset = variant * 5
    draw.rectangle([30, 25, 150, 215], fill=(35, 42, 55))
    draw.ellipse([65 + offset, 150 + offset, 115 + offset, 200 + offset], fill=(37, 99, 235))
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return ContentFile(buf.getvalue(), name=name)


class Command(BaseCommand):
    help = "Run reproducible benchmark of Trackify 2.0 matching quality (rolled back safely)."

    def handle(self, *args, **options):
        now = timezone.now()

        with transaction.atomic():
            owner = User.objects.create_user(
                username="bench_owner",
                email="bench_owner@university.edu",
                password="BenchPassword!123",
            )
            finder = User.objects.create_user(
                username="bench_finder",
                email="bench_finder@university.edu",
                password="BenchPassword!123",
            )

            def add_report(reporter, rtype, title, **kwargs) -> Report:
                image_file = kwargs.pop("image_file", None)
                report = Report(
                    reporter=reporter,
                    report_type=rtype,
                    title=title,
                    **kwargs,
                )
                if image_file is not None:
                    report.image = image_file
                    populate_report_image_metadata(report)
                report.save()
                return report

            # Positive queries + true found targets
            positives: list[tuple[Report, Report, str]] = []

            # 1. Smartphone with photo & aliases
            positives.append(
                (
                    add_report(
                        owner,
                        Report.ReportType.LOST,
                        "Black Samsung Galaxy S23 Mobile",
                        description="Lost black Samsung mobile phone with blue sticker in main lib.",
                        category=Report.Category.ELECTRONICS,
                        item_subcategory="Smartphone",
                        brand_model="Samsung Galaxy S23",
                        color="Black",
                        material="Glass",
                        distinctive_features="Small blue circular sticker on back",
                        location="Main Lib 2nd Floor",
                        event_datetime=now - timedelta(days=3),
                        image_file=_make_benchmark_photo("b_lost_phone.jpg", 0),
                    ),
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Black Samsung Smartphone",
                        description="Found black Samsung smartphone with blue sticker at university library.",
                        category=Report.Category.ELECTRONICS,
                        item_subcategory="Smartphone",
                        brand_model="Samsung Galaxy S23",
                        color="Black",
                        material="Glass",
                        distinctive_features="Blue circular sticker on back",
                        location="University Library 2nd Floor",
                        event_datetime=now - timedelta(days=1),
                        verification_question="What color sticker is on the back?",
                        image_file=_make_benchmark_photo("b_found_phone.jpg", 1),
                    ),
                    "Phone with photo + aliases",
                )
            )

            # 2. Wallet / Purse alias
            positives.append(
                (
                    add_report(
                        owner,
                        Report.ReportType.LOST,
                        "Brown Leather Purse",
                        description="Lost brown leather purse with brass snap clasp in cafeteria.",
                        category=Report.Category.WALLETS,
                        item_subcategory="Purse",
                        brand_model="Fossil",
                        color="Brown",
                        material="Leather",
                        distinctive_features="Brass snap clasp on front",
                        location="Student Cafeteria",
                        event_datetime=now - timedelta(days=2),
                    ),
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Brown Fossil Wallet",
                        description="Found brown leather wallet with brass snap clasp at student cafeteria.",
                        category=Report.Category.WALLETS,
                        item_subcategory="Wallet",
                        brand_model="Fossil",
                        color="Brown",
                        material="Leather",
                        distinctive_features="Brass snap clasp on front",
                        location="Cafeteria",
                        event_datetime=now - timedelta(hours=8),
                        verification_question="What keepsake is inside?",
                    ),
                    "Wallet / Purse alias",
                )
            )

            # 3. Bags (School bag / Backpack)
            positives.append(
                (
                    add_report(
                        owner,
                        Report.ReportType.LOST,
                        "Navy School Bag",
                        description="Lost dark blue school bag in CS dept corridor with broken zipper.",
                        category=Report.Category.BAGS,
                        item_subcategory="School Bag",
                        brand_model="JanSport",
                        color="Navy",
                        material="Canvas",
                        distinctive_features="Silver keychain on side pocket",
                        location="CS Dept Corridor",
                        event_datetime=now - timedelta(days=4),
                    ),
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Navy JanSport Backpack",
                        description="Found navy backpack in Computer Science Department corridor.",
                        category=Report.Category.BAGS,
                        item_subcategory="Backpack",
                        brand_model="JanSport",
                        color="Blue",
                        material="Canvas",
                        distinctive_features="Silver keychain attached to side pocket",
                        location="Computer Science Department",
                        event_datetime=now - timedelta(days=1),
                        verification_question="What notebook subject is inside?",
                    ),
                    "Backpack / School Bag + CS Dept alias",
                )
            )

            # 4. Eyewear (Spectacles / Eyeglasses)
            positives.append(
                (
                    add_report(
                        owner,
                        Report.ReportType.LOST,
                        "Black Frame Spectacles",
                        description="Lost black prescription spectacles in hard case in lecture hall.",
                        category=Report.Category.EYEWEAR,
                        item_subcategory="Spectacles",
                        brand_model="Ray-Ban",
                        color="Black",
                        material="Acetate",
                        distinctive_features="Hard black shell case",
                        location="Lecture Hall A",
                        event_datetime=now - timedelta(days=2),
                    ),
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Black Ray-Ban Eyeglasses",
                        description="Found black eyeglasses inside hard black case in Lecture Hall A.",
                        category=Report.Category.EYEWEAR,
                        item_subcategory="Eyeglasses",
                        brand_model="Ray-Ban",
                        color="Black",
                        material="Acetate",
                        distinctive_features="Hard black case",
                        location="Lecture Hall A",
                        event_datetime=now - timedelta(hours=10),
                        verification_question="What color is the cleaning cloth inside?",
                    ),
                    "Spectacles / Eyeglasses alias",
                )
            )

            # 5. Jewelry (Chain / Necklace)
            positives.append(
                (
                    add_report(
                        owner,
                        Report.ReportType.LOST,
                        "Silver Pendant Chain",
                        description="Lost thin silver chain with crescent pendant near gym.",
                        category=Report.Category.JEWELRY,
                        item_subcategory="Chain",
                        color="Silver",
                        material="Metal",
                        distinctive_features="Crescent pendant charm",
                        location="Sports Complex",
                        event_datetime=now - timedelta(days=2),
                    ),
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Silver Crescent Necklace",
                        description="Found silver necklace with crescent pendant near sports complex.",
                        category=Report.Category.JEWELRY,
                        item_subcategory="Necklace",
                        color="Silver",
                        material="Metal",
                        distinctive_features="Small crescent pendant charm",
                        location="Sports Complex",
                        event_datetime=now - timedelta(hours=12),
                        verification_question="What clasp style does it have?",
                    ),
                    "Chain / Necklace alias",
                )
            )

            # 6. OTHER compatible custom category
            positives.append(
                (
                    add_report(
                        owner,
                        Report.ReportType.LOST,
                        "Black Aluminum Camera Tripod",
                        description="Lost folding aluminum camera tripod in media studio.",
                        category=Report.Category.OTHER,
                        custom_category="Camera Tripod",
                        item_subcategory="Folding Tripod",
                        color="Black",
                        material="Aluminum",
                        distinctive_features="Orange quick-release plate",
                        location="Media Studio",
                        event_datetime=now - timedelta(days=2),
                    ),
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Camera Tripod Stand",
                        description="Found black aluminum camera tripod stand with orange plate in media studio.",
                        category=Report.Category.OTHER,
                        custom_category="Camera Tripod Stand",
                        item_subcategory="Tripod",
                        color="Black",
                        material="Aluminum",
                        distinctive_features="Orange quick-release plate",
                        location="Media Studio",
                        event_datetime=now - timedelta(hours=5),
                        verification_question="What brand is printed on the leg lock?",
                    ),
                    "OTHER compatible custom category",
                )
            )

            # 7. Evidence Gate #2: short description but strong brand + color/features
            positives.append(
                (
                    add_report(
                        owner,
                        Report.ReportType.LOST,
                        "Calculator",
                        description="Lost FX-991EX.",
                        category=Report.Category.STATIONERY,
                        item_subcategory="Calculator",
                        brand_model="Casio FX-991EX",
                        color="Black",
                        distinctive_features="Initials AK scratched on cover",
                        location="Exam Hall B",
                        event_datetime=now - timedelta(days=2),
                    ),
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Scientific Tool",
                        description="Found Casio unit on desk.",
                        category=Report.Category.STATIONERY,
                        item_subcategory="Calculator",
                        brand_model="Casio FX-991EX",
                        color="Black",
                        distinctive_features="Initials AK scratched on sliding cover",
                        location="Exam Hall B",
                        event_datetime=now - timedelta(hours=6),
                        verification_question="What initials are scratched on the cover?",
                    ),
                    "Short description rescued by brand+features gate",
                )
            )

            # Hard negatives (must NOT match their corresponding query LOST item)
            hard_negatives: list[tuple[Report, Report, str]] = [
                # 1. Same category, different item (ELECTRONICS)
                (
                    positives[0][0],
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "White Anker Power Bank 10000mAh",
                        description="Found white Anker portable USB-C power bank in library.",
                        category=Report.Category.ELECTRONICS,
                        item_subcategory="Power Bank",
                        brand_model="Anker",
                        color="White",
                        distinctive_features="Dual USB-A ports, braided short cable",
                        location="University Library",
                        event_datetime=now - timedelta(hours=4),
                        verification_question="What capacity is printed on the bottom?",
                    ),
                    "Same category different item (Phone vs Power Bank)",
                ),
                # 2. Same color, different brand/model (WATCHES)
                (
                    add_report(
                        owner,
                        Report.ReportType.LOST,
                        "Black Casio G-Shock Watch",
                        description="Lost black Casio G-Shock digital sports watch.",
                        category=Report.Category.WATCHES,
                        item_subcategory="Wristwatch",
                        brand_model="Casio G-Shock",
                        color="Black",
                        material="Resin",
                        distinctive_features="Red minute markers",
                        location="Gym",
                        event_datetime=now - timedelta(days=2),
                    ),
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Black Apple Watch Series 8",
                        description="Found black Apple Watch smartwatch with silicone band.",
                        category=Report.Category.WATCHES,
                        item_subcategory="Smartwatch",
                        brand_model="Apple Watch",
                        color="Black",
                        material="Aluminum",
                        distinctive_features="Cracked side button",
                        location="Gym",
                        event_datetime=now - timedelta(hours=4),
                        verification_question="What watch face is shown?",
                    ),
                    "Same color different brand/model (Casio vs Apple Watch)",
                ),
                # 3. Same description keywords, incompatible distinctive features & brand
                (
                    positives[2][0],
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Red Nike Sports Backpack",
                        description="Found red Nike sports backpack in corridor without keychain.",
                        category=Report.Category.BAGS,
                        item_subcategory="Backpack",
                        brand_model="Nike",
                        color="Red",
                        material="Polyester",
                        distinctive_features="No keychain, intact front mesh",
                        location="Cafeteria",
                        event_datetime=now - timedelta(hours=6),
                        verification_question="What patch is sewn on the strap?",
                    ),
                    "Incompatible brand, color & negated distinctive feature",
                ),
                # 4. Similar location, unrelated item (DOCUMENT vs KEYS)
                (
                    add_report(
                        owner,
                        Report.ReportType.LOST,
                        "University Student ID Card",
                        description="Lost laminated student ID card in blue holder at main library.",
                        category=Report.Category.DOCUMENTS,
                        item_subcategory="Student ID",
                        color="Blue",
                        location="Main Library",
                        event_datetime=now - timedelta(days=2),
                    ),
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Blue Lanyard Dorm Keys",
                        description="Found two brass locker keys on blue lanyard at main library.",
                        category=Report.Category.KEYS,
                        item_subcategory="Keychain",
                        color="Blue",
                        location="Main Library",
                        event_datetime=now - timedelta(hours=6),
                        verification_question="How many keys are on the ring?",
                    ),
                    "Similar location unrelated category (Document vs Keys)",
                ),
                # 5. Very short descriptions
                (
                    add_report(
                        owner,
                        Report.ReportType.LOST,
                        "Item",
                        description="Blue box.",
                        category=Report.Category.HOUSEHOLD_ITEMS,
                        color="Blue",
                        location="North Hall",
                        event_datetime=now - timedelta(days=2),
                    ),
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Thing",
                        description="Red mug.",
                        category=Report.Category.HOUSEHOLD_ITEMS,
                        color="Red",
                        location="South Hall",
                        event_datetime=now - timedelta(hours=3),
                        verification_question="What pattern is printed?",
                    ),
                    "Very short unrelated descriptions",
                ),
                # 6. Different item types within OTHER
                (
                    positives[5][0],
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Black Aluminum Bicycle Air Pump",
                        description="Found black aluminum bicycle pump near media studio.",
                        category=Report.Category.OTHER,
                        custom_category="Bicycle Equipment",
                        item_subcategory="Air Pump",
                        color="Black",
                        material="Aluminum",
                        location="Media Studio",
                        event_datetime=now - timedelta(hours=5),
                        verification_question="What valve type does it fit?",
                    ),
                    "Different custom types inside OTHER",
                ),
                # 7. Found event before lost event
                (
                    positives[1][0],
                    add_report(
                        finder,
                        Report.ReportType.FOUND,
                        "Brown Fossil Wallet",
                        description="Found brown leather wallet with brass snap clasp at cafeteria.",
                        category=Report.Category.WALLETS,
                        item_subcategory="Wallet",
                        brand_model="Fossil",
                        color="Brown",
                        material="Leather",
                        distinctive_features="Brass snap clasp on front",
                        location="Cafeteria",
                        event_datetime=now - timedelta(days=10),
                        verification_question="What keepsake is inside?",
                    ),
                    "Found event precedes lost event",
                ),
            ]

            all_found_pool = [found for _, found, _ in positives] + [
                neg_found for _, neg_found, _ in hard_negatives
            ]
            # Deduplicate found pool preserving order
            seen_ids: set[int] = set()
            unique_found_pool: list[Report] = []
            for f in all_found_pool:
                if f.pk not in seen_ids:
                    seen_ids.add(f.pk)
                    unique_found_pool.append(f)

            total_evals = 0
            total_elapsed_s = 0.0
            p1_hits = 0
            p3_hits = 0
            p3_slots = 0
            recall10_hits = 0

            for lost_q, true_found, label in positives:
                candidates_for_q: list[dict] = []
                for f_cand in unique_found_pool:
                    start = time.perf_counter()
                    res = evaluate_report_pair(lost_q, f_cand, check_existing_match=False)
                    total_elapsed_s += time.perf_counter() - start
                    total_evals += 1
                    if res is not None:
                        res["tie_breaker"] = f_cand.created_at
                        candidates_for_q.append(res)

                ranked = rank_candidates(candidates_for_q)
                ranked_ids = [item["found_report"].pk for item in ranked]

                if ranked_ids and ranked_ids[0] == true_found.pk:
                    p1_hits += 1
                top3 = ranked_ids[:3]
                if top3:
                    p3_slots += len(top3)
                    if true_found.pk in top3:
                        p3_hits += 1
                if true_found.pk in ranked_ids[:10]:
                    recall10_hits += 1

                top_score = ranked[0]["score"] if ranked else "NONE"
                self.stdout.write(
                    f"  [POS] {label}: ranked={len(ranked_ids)}, top_id={ranked_ids[0] if ranked_ids else None}, "
                    f"expected={true_found.pk}, top_score={top_score}"
                )

            fp_count = 0
            for lost_neg, found_neg, label in hard_negatives:
                start = time.perf_counter()
                res = evaluate_report_pair(lost_neg, found_neg, check_existing_match=False)
                total_elapsed_s += time.perf_counter() - start
                total_evals += 1
                is_fp = res is not None
                if is_fp:
                    fp_count += 1
                self.stdout.write(
                    f"  [NEG] {label}: matched={is_fp}"
                    + (f" (score={res['score']})" if res else "")
                )

            num_queries = len(positives)
            num_negatives = len(hard_negatives)
            precision_at_1 = (p1_hits / num_queries) * 100.0
            precision_at_3 = (p3_hits / p3_slots) * 100.0 if p3_slots else 0.0
            recall_at_10 = (recall10_hits / num_queries) * 100.0
            false_positive_rate = (fp_count / num_negatives) * 100.0
            avg_time_ms = (total_elapsed_s / total_evals) * 1000.0 if total_evals else 0.0

            self.stdout.write("")
            self.stdout.write(self.style.SUCCESS("Trackify 2.0 Matching Benchmark Summary (Prototype Dataset)"))
            self.stdout.write(f"  Positive queries:              {num_queries}")
            self.stdout.write(f"  Hard-negative pairs:           {num_negatives}")
            self.stdout.write(f"  Total candidate evaluations:   {total_evals}")
            self.stdout.write(f"  Precision@1:                   {precision_at_1:.2f}% ({p1_hits}/{num_queries})")
            self.stdout.write(f"  Precision@3:                   {precision_at_3:.2f}% ({p3_hits}/{p3_slots})")
            self.stdout.write(f"  Recall@10:                     {recall_at_10:.2f}% ({recall10_hits}/{num_queries})")
            self.stdout.write(f"  Hard-Negative False-Pos Rate:  {false_positive_rate:.2f}% ({fp_count}/{num_negatives})")
            self.stdout.write(f"  Avg candidate processing time: {avg_time_ms:.3f} ms")
            transaction.set_rollback(True)

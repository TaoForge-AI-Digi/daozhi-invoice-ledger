"""Invoice processing service."""

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, Tuple
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete

from app.models.invoice import Invoice, OcrResult, LlmResult, ParsingDiff, InvoiceStatus
from app.services.ocr_service import get_ocr_service, get_field_extractor
from app.services.amount_words import find_upper_amount
from app.services.llm_service import get_llm_service
from app.services.jev_service import get_jev_service
from app.config import get_settings
from invoice_core.parsers.pdf_text import extract_pdf_field_bboxes, render_pdf_pages
from invoice_core.reconcile import (
    COMPARABLE_FIELDS,
    NUMERIC_FIELDS,
    _compare_and_resolve,
    _normalize_value,
    _values_are_equal,
)

logger = logging.getLogger(__name__)
settings = get_settings()

# Separate thread pools for OCR and LLM to maximize throughput
# OCR is CPU-bound (image processing), LLM is I/O-bound (API calls)
# Using separate pools prevents one from blocking the other
_ocr_executor = ThreadPoolExecutor(max_workers=settings.ocr_max_workers)
_llm_executor = ThreadPoolExecutor(max_workers=settings.llm_max_workers)
logger.info(f"Initialized thread pools: OCR={settings.ocr_max_workers}, LLM={settings.llm_max_workers}")


def _reset_extracted_fields(invoice: Invoice) -> None:
    """Reset extracted fields to avoid stale values on reprocess."""
    for field_name in COMPARABLE_FIELDS:
        setattr(invoice, field_name, None)


def _run_ocr(
    file_data: bytes, file_type: str
) -> Tuple[str, float, Dict[str, Any], str, list]:
    """Run local recognition in a separate thread.

    ``process_file`` picks the engine (PDF text layer / MiniCPM-OCR 1.0 /
    PaddleOCR) and may return structured fields directly from the local model.
    The engine name is persisted so the UI and the verification report can
    prove that a local MiniCPM model actually participated in recognition.

    Returns:
        Tuple of (raw_text, confidence, extracted_fields, engine_name, lines).
        ``lines`` carries PaddleOCR character boxes when that engine ran; the
        vision-model path returns none and needs a separate geometry pass.
    """
    result = get_ocr_service().process_file(file_data, file_type)
    if result.fields_override is not None:
        ocr_fields = {key: value for key, value in result.fields_override.items() if value}
    else:
        ocr_fields = get_field_extractor().extract_fields(result.raw_text, result.lines)
    return result.raw_text, result.confidence, ocr_fields, result.engine, result.lines or []


# ---------------------------------------------------------------------------
# Spatial anchors for scanned / photographed invoices
# ---------------------------------------------------------------------------

# Extra keywords that usually sit on the same visual line as the value. They
# only add a scoring bonus, so an invoice with a different wording still
# matches on the value itself.
_BBOX_LINE_HINTS: Dict[str, Tuple[str, ...]] = {
    'invoice_number': ('发票号码', '号码', 'no'),
    'issue_date': ('开票日期', '日期'),
    'buyer_name': ('购方', '购买方', '买方'),
    'buyer_tax_id': ('购方', '纳税人识别号', '识别号'),
    'seller_name': ('销方', '销售方', '卖方'),
    'seller_tax_id': ('销方', '纳税人识别号', '识别号'),
    'item_name': ('货物', '劳务', '服务名称', '项目'),
    'amount': ('合计', '金额'),
    'tax_amount': ('税额',),
    'total_with_tax': ('价税合计', '小写'),
}

_AMOUNTISH_FIELDS = {'amount', 'tax_amount', 'total_with_tax', 'reimbursable_amount'}


def _squash(text: Any) -> str:
    """Lowercase and drop separators so OCR text can be compared loosely."""
    raw = str(text if text is not None else '')
    for ch in ('¥', '￥', ',', '，', ' ', '\u3000', ':', '：'):
        raw = raw.replace(ch, '')
    return raw.strip().lower()


def _bbox_needles(field_name: str, value: Any) -> list:
    """Candidate strings to look for in an OCR line, longest first."""
    needle = _squash(value)
    if len(needle) < 2:
        return []
    needles = {needle}
    if field_name in _AMOUNTISH_FIELDS:
        try:
            from decimal import Decimal

            amount = Decimal(str(value).replace(',', '').replace('¥', '').strip())
            needles.add(f'{amount:.2f}')
            needles.add(format(amount.normalize(), 'f'))
        except Exception:  # noqa: BLE001
            pass
    return sorted(needles, key=len, reverse=True)


def _match_fields_to_lines(
    lines: list, page_width: float, page_height: float, fields: Dict[str, Any]
) -> Dict[str, list]:
    """Map extracted field values onto OCR line boxes as normalized coordinates.

    Only fields whose value is actually found on page 1 get a box; callers must
    treat a partial map as authoritative rather than padding it with guesses.
    """
    if not lines or page_width <= 0 or page_height <= 0:
        return {}

    squashed_lines = []
    for line in lines:
        text = _squash(line.get('text'))
        if not text:
            continue
        # Lines from later pages share no coordinate space with the preview.
        if float(line.get('max_y') or 0) > page_height:
            continue
        squashed_lines.append((text, line))

    boxes: Dict[str, list] = {}
    for field_name, value in fields.items():
        needles = _bbox_needles(field_name, value)
        if not needles:
            continue
        hints = _BBOX_LINE_HINTS.get(field_name, ())
        best_score = 0.0
        best_line = None
        for text, line in squashed_lines:
            hit = next((needle for needle in needles if needle in text), None)
            if hit is None:
                continue
            # Tighter lines win; a known label on the same line breaks ties.
            score = 1.0 + len(hit) / max(1, len(text))
            if any(hint in text for hint in hints):
                score += 0.75
            if score > best_score:
                best_score = score
                best_line = line
        if best_line is None:
            continue

        x0 = float(best_line['min_x']) / page_width
        x1 = float(best_line['max_x']) / page_width
        y0 = float(best_line['min_y']) / page_height
        y1 = float(best_line['max_y']) / page_height
        boxes[field_name] = [
            round(max(0.0, x0 - 0.004), 4),
            round(max(0.0, y0 - 0.008), 4),
            round(min(1.0, x1 + 0.004), 4),
            round(min(1.0, y1 + 0.008), 4),
        ]
    return boxes


def _geometry_pass(
    file_data: bytes, file_type: str, fields: Dict[str, Any], known_lines: list
) -> Tuple[Dict[str, list], list, Tuple[int, int]]:
    """Geometry pass for invoices whose engine reported no coordinates.

    Returns the matched boxes together with the character lines they were matched
    against, so the caller can re-match a corrected value without paying for a
    second OCR run.
    """
    from io import BytesIO

    from PIL import Image

    if file_type == 'pdf':
        pages = render_pdf_pages(file_data, dpi=180, first_page=1, last_page=1)
        if not pages:
            return {}, [], (0, 0)
        page = pages[0]
        lines, (width, height) = known_lines, page.size
        if not lines:
            lines, (width, height) = get_ocr_service().detect_line_boxes(file_data, file_type)
    else:
        width, height = Image.open(BytesIO(file_data)).size
        lines = known_lines or get_ocr_service().detect_line_boxes(file_data, file_type)[0]

    return _match_fields_to_lines(lines, width, height, fields), lines, (width, height)


def _run_llm_vision(file_data: bytes, file_type: str) -> Dict[str, Any]:
    """Run LLM vision parsing in a separate thread.

    Args:
        file_data: Raw file bytes
        file_type: File type (pdf, jpg, png, etc.)

    Returns:
        Dictionary of extracted fields
    """
    llm_service = get_llm_service()

    if not llm_service.is_available or not llm_service.supports_vision():
        return {}

    # Determine MIME type
    mime_map = {
        'pdf': 'application/pdf',
        'jpg': 'image/jpeg',
        'jpeg': 'image/jpeg',
        'png': 'image/png',
    }
    mime_type = mime_map.get(file_type, 'image/png')

    # For PDF, we need to convert first page to image
    if file_type == 'pdf':
        try:
            from io import BytesIO

            # Use higher DPI (300) for better text recognition in PDFs
            # Some PDFs have text rendered as graphics which need higher resolution
            images = render_pdf_pages(file_data, dpi=300, first_page=1, last_page=1)
            if images:
                # Convert PIL Image to bytes with high quality
                buffer = BytesIO()
                images[0].save(buffer, format='PNG', optimize=False)
                file_data = buffer.getvalue()
                mime_type = 'image/png'
                logger.info(f"PDF converted to image: {images[0].size[0]}x{images[0].size[1]} pixels, {len(file_data)} bytes")
            else:
                logger.warning("Failed to convert PDF to image for LLM vision")
                return {}
        except Exception as e:
            logger.error(f"PDF to image conversion failed: {e}")
            return {}

    return llm_service.parse_invoice_from_image(file_data, mime_type)


def _has_meaningful_fields(fields: Dict[str, Any]) -> bool:
    """Check if parsed fields contain any meaningful values."""
    if not fields:
        return False
    for value in fields.values():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return True
    return False


def _parse_tax_rate(value: Any) -> Any:
    """Parse '17%' / '0.17' / '17' into a Decimal fraction, else None."""
    from decimal import Decimal

    if value is None:
        return None
    text = str(value).strip()
    if not text or "免" in text:
        return None
    try:
        if text.endswith("%"):
            return Decimal(text[:-1].strip()) / Decimal(100)
        number = Decimal(text)
        return number / Decimal(100) if number > 1 else number
    except Exception:  # noqa: BLE001 - unparseable rate is simply skipped
        return None


_AMOUNT_TOLERANCE = "0.02"


def _repair_amount_consistency(fields: Dict[str, Any], invoice_id: int) -> None:
    """Reconcile 金额 / 税额 / 价税合计 without inventing numbers.

    On column-style VAT invoices the model reads the 金额 and 税额 columns
    reliably but often copies 税额 into 价税合计. Deriving the two components
    from that wrong total would replace two *correct* reads with two invented
    ones -- and the fabricated triple then adds up, so every downstream check
    (including the Jev gate) confirms it. The direction of the repair therefore
    matters more than the arithmetic:

      * both components present and their implied rate matches 税率
        -> the total is the outlier; rebuild it as 金额 + 税额.
      * total is a verbatim copy of the 税额 column
        -> same conclusion, even when 税率 was not read.
      * a component is genuinely missing
        -> derive only that one, never the pair.

    Anything ambiguous is left untouched and logged: an inconsistent triple is
    visible downstream, a fabricated one is not.
    """
    from decimal import Decimal, ROUND_HALF_UP

    def _dec(value):
        if value is None or value == "":
            return None
        try:
            return Decimal(str(value))
        except Exception:  # noqa: BLE001
            return None

    def _money(value: Decimal) -> str:
        return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    tolerance = Decimal(_AMOUNT_TOLERANCE)
    rate = _parse_tax_rate(fields.get("tax_rate"))
    rate_known = rate is not None and Decimal("0") < rate < Decimal("1")

    total = _dec(fields.get("total_with_tax"))
    amount = _dec(fields.get("amount"))
    tax = _dec(fields.get("tax_amount"))

    # Already consistent -- nothing to reconcile.
    if total is not None and amount is not None and tax is not None:
        if abs(amount + tax - total) <= tolerance:
            return

    has_pair = amount is not None and tax is not None and amount >= 0 and tax >= 0

    if has_pair:
        pair_total = (amount + tax).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if pair_total <= 0:
            return

        # Does the printed tax rate corroborate the two column reads?
        # Compare against the *rounded* product rather than the implied ratio:
        # when the total was copied into 金额, tax/amount lands within absolute
        # tolerance of the rate and a ratio test would wrongly "confirm" it.
        rate_confirms = False
        if rate_known and amount > 0:
            expected_tax = (amount * rate).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            rate_confirms = abs(expected_tax - tax) <= Decimal("0.01")

        # A total that merely repeats the 税额 column is the known copy bug.
        total_is_tax_copy = total is not None and abs(total - tax) <= tolerance and amount > tax

        if rate_confirms or total_is_tax_copy:
            if total is None or abs(pair_total - total) > tolerance:
                logger.warning(
                    "Invoice %s total repaired: %s -> %s (amount=%s + tax=%s, "
                    "rate=%s confirmed=%s)",
                    invoice_id,
                    total,
                    pair_total,
                    amount,
                    tax,
                    rate,
                    rate_confirms,
                )
                fields["total_with_tax"] = _money(pair_total)
            return

        # Components disagree with the printed rate: leave them alone so the
        # anomaly checks can surface it instead of hiding it behind a fix.
        logger.warning(
            "Invoice %s amount triple left as-is (unsafe to repair): "
            "amount=%s tax=%s total=%s rate=%s",
            invoice_id,
            amount,
            tax,
            total,
            rate,
        )
        return

    if not rate_known:
        return

    # One component missing: derive that one only, then rebuild the total.
    if amount is None and tax is not None and tax >= 0:
        derived_amount = (tax / rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if derived_amount <= 0:
            return
        logger.warning(
            "Invoice %s amount derived from tax/rate: %s = %s / %s",
            invoice_id,
            derived_amount,
            tax,
            rate,
        )
        fields["amount"] = _money(derived_amount)
        fields["total_with_tax"] = _money(derived_amount + tax)
        return

    if tax is None and amount is not None and amount > 0:
        derived_tax = (amount * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        logger.warning(
            "Invoice %s tax derived from amount*rate: %s = %s * %s",
            invoice_id,
            derived_tax,
            amount,
            rate,
        )
        fields["tax_amount"] = _money(derived_tax)
        fields["total_with_tax"] = _money(amount + derived_tax)
        return

    # Both missing: the total is all we have left to split.
    if total is None or total <= 0:
        return
    new_amount = (total / (Decimal("1") + rate)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    new_tax = (total - new_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if new_amount <= 0 or new_tax < 0:
        return
    logger.warning(
        "Invoice %s amount/tax derived from total: %s/%s (total=%s, rate=%s)",
        invoice_id,
        new_amount,
        new_tax,
        total,
        rate,
    )
    fields["amount"] = _money(new_amount)
    fields["tax_amount"] = _money(new_tax)


def _cross_check_upper_amount(
    fields: Dict[str, Any], text: str, diffs: list, invoice_id: int
) -> bool:
    """Verify 价税合计 against the amount spelled out in Chinese uppercase.

    The uppercase form is written by the issuer, so it is independent of the
    digit columns -- the one witness that cannot be confused with 税额 the way a
    numeral can. It is read from OCR *text* (PaddleOCR transcribes it faithfully)
    rather than from the vision model, which rewrites the words into its own
    spelling and gets them wrong.

    The check corroborates, it never overrules on its own:
      * agrees with 金额 + 税额 -> the total is the outlier, rebuild it;
      * agrees with the total   -> nothing to do;
      * agrees with neither     -> the page is genuinely ambiguous, so record a
        review row instead of silently committing one of the candidates.

    Returns True when ``fields`` was modified.
    """
    from decimal import Decimal

    upper = find_upper_amount(text)
    if upper is None:
        return False

    def _dec(value):
        if value is None or value == "":
            return None
        try:
            return Decimal(str(value))
        except Exception:  # noqa: BLE001
            return None

    tolerance = Decimal(_AMOUNT_TOLERANCE)
    total = _dec(fields.get("total_with_tax"))
    amount = _dec(fields.get("amount"))
    tax = _dec(fields.get("tax_amount"))
    pair = amount + tax if amount is not None and tax is not None else None

    logger.info(
        "Invoice %s 大写 witness: %s (total=%s amount+tax=%s)",
        invoice_id,
        upper,
        total,
        pair,
    )

    if pair is not None and abs(upper - pair) <= tolerance:
        if total is not None and abs(total - upper) <= tolerance:
            return False
        logger.warning(
            "Invoice %s total aligned to 大写: %s -> %s (amount+tax agrees)",
            invoice_id,
            total,
            upper,
        )
        fields["total_with_tax"] = str(upper)
        diffs.append(
            {
                "field_name": "total_with_tax",
                "ocr_value": str(total) if total is not None else None,
                "llm_value": str(upper),
                "final_value": str(upper),
                "source": "upper_amount",
                "needs_review": False,
            }
        )
        return True

    if total is not None and abs(upper - total) <= tolerance:
        return False

    if total is None and pair is None:
        # Nothing numeric survived, but the document still states its own total.
        logger.warning("Invoice %s total taken from 大写: %s", invoice_id, upper)
        fields["total_with_tax"] = str(upper)
        diffs.append(
            {
                "field_name": "total_with_tax",
                "ocr_value": None,
                "llm_value": str(upper),
                "final_value": str(upper),
                "source": "upper_amount",
                "needs_review": False,
            }
        )
        return True

    logger.warning(
        "Invoice %s 大写 disagrees with both candidates: upper=%s total=%s pair=%s",
        invoice_id,
        upper,
        total,
        pair,
    )
    diffs.append(
        {
            "field_name": "total_with_tax",
            "ocr_value": str(total) if total is not None else None,
            "llm_value": str(upper),
            "final_value": str(total) if total is not None else None,
            "source": "upper_conflict",
            "needs_review": True,
        }
    )
    return False


# ---------------------------------------------------------------------------
# Local MiniCPM-OCR-Jev GGUF quality gate
# ---------------------------------------------------------------------------


def _jev_page_image(file_data: bytes, file_type: str):
    """Produce one PNG page for the local Jev scorer (None on failure)."""
    from io import BytesIO

    try:
        if file_type == 'pdf':
            images = render_pdf_pages(file_data, dpi=180, first_page=1, last_page=1)
            if not images:
                return None
            buffer = BytesIO()
            images[0].convert('RGB').save(buffer, format='PNG')
            return buffer.getvalue()
        # Jev accepts PNG/JPEG base64 bodies without a data-URI prefix
        return file_data
    except Exception as exc:  # noqa: BLE001
        logger.warning("Jev page image preparation failed: %s", exc)
        return None


def _crop_normalized_region(image_bytes: bytes, bbox):
    """Crop a field region from a page image using normalized or pixel bbox coords."""
    from io import BytesIO

    from PIL import Image

    if not isinstance(bbox, (list, tuple)) or len(bbox) < 4:
        return None
    try:
        x0, y0, x1, y1 = [float(v) for v in bbox[:4]]
        image = Image.open(BytesIO(image_bytes)).convert('RGB')
        width, height = image.size
        if max(abs(x0), abs(y0), abs(x1), abs(y1)) <= 1.5:
            left, top = int(x0 * width), int(y0 * height)
            right, bottom = int(x1 * width), int(y1 * height)
        else:
            left, top, right, bottom = int(x0), int(y0), int(x1), int(y1)
        pad_x, pad_y = max(8, int(width * 0.02)), max(6, int(height * 0.01))
        left, top = max(0, left - pad_x), max(0, top - pad_y)
        right, bottom = min(width, right + pad_x), min(height, bottom + pad_y)
        if right <= left or bottom <= top:
            return None
        buffer = BytesIO()
        image.crop((left, top, right, bottom)).save(buffer, format='PNG')
        return buffer.getvalue()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Jev region crop failed: %s", exc)
        return None


def _run_jev_gate(page_image, raw_text: str, conflicts: Dict[str, Any], bboxes) -> Dict[str, Any]:
    """Score the OCR result locally and arbitrate dual-engine conflicts.

    This is the contest-critical step: MiniCPM-OCR-Jev's numeric output decides
    whether a field is auto-resolved and whether the invoice may be delivered.
    """
    service = get_jev_service()
    if not service.is_enabled() or not page_image:
        return {"enabled": False}

    threshold = float(service.config()["threshold"])
    try:
        document = service.score(page_image, raw_text or "", "text")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Jev document scoring failed: %s", exc)
        return {
            "enabled": True,
            "verdict": "unavailable",
            "score": None,
            "threshold": threshold,
            "resolved": {},
        }

    resolved: Dict[str, Any] = {}
    for field_name, (ocr_value, llm_value) in conflicts.items():
        region = None
        if bboxes and field_name in bboxes:
            region = _crop_normalized_region(page_image, bboxes[field_name])
        best, scores = service.score_best(region or page_image, [ocr_value, llm_value], "text")
        if 0 <= best <= 1 and best < len(scores) and scores[best].usable:
            chosen = (ocr_value, llm_value)[best]
            if chosen:
                resolved[field_name] = {
                    "value": chosen,
                    "score": scores[best].score,
                    "source": "jev",
                    "region": bool(region),
                }

    return {
        "enabled": True,
        "verdict": document.verdict,
        "score": document.score,
        "detail": document.detail,
        "threshold": threshold,
        "resolved": resolved,
    }


async def process_invoice(invoice_id: int, db: AsyncSession) -> bool:
    """Process an invoice: run OCR and LLM vision in parallel, then compare results.

    This function runs OCR and LLM vision parsing in parallel for better performance
    and more accurate results. The LLM analyzes the image directly instead of
    relying on OCR text.

    Args:
        invoice_id: ID of the invoice to process
        db: Database session

    Returns:
        True if processing succeeded, False otherwise
    """
    try:
        # Get invoice
        query = select(Invoice).where(Invoice.id == invoice_id)
        result = await db.execute(query)
        invoice = result.scalar_one_or_none()

        if not invoice:
            logger.error(f"Invoice {invoice_id} not found")
            return False

        # Delete existing OCR, LLM, and diff results for reprocessing
        await db.execute(delete(ParsingDiff).where(ParsingDiff.invoice_id == invoice_id))
        await db.execute(delete(LlmResult).where(LlmResult.invoice_id == invoice_id))
        await db.execute(delete(OcrResult).where(OcrResult.invoice_id == invoice_id))
        logger.info(f"Cleared existing processing results for invoice {invoice_id}")
        # Reset the local Jev verdict and engine provenance so a reprocess
        # never keeps a stale score / stale claim about which engine ran.
        invoice.jev_score = None
        invoice.jev_verdict = None
        invoice.ocr_engine = None

        # Run OCR and LLM vision in PARALLEL using separate thread pools
        loop = asyncio.get_running_loop()

        # Create tasks for parallel execution
        # OCR uses CPU-bound pool, LLM uses I/O-bound pool
        ocr_task = loop.run_in_executor(
            _ocr_executor, _run_ocr, invoice.file_data, invoice.file_type
        )
        llm_task = loop.run_in_executor(
            _llm_executor, _run_llm_vision, invoice.file_data, invoice.file_type
        )

        # Wait for both tasks to complete
        logger.info(f"Running OCR and LLM vision in parallel for invoice {invoice_id}")
        ocr_result_data, llm_fields = await asyncio.gather(ocr_task, llm_task)

        # Unpack OCR results (engine name records which local model ran)
        raw_text, confidence, ocr_fields, ocr_engine, ocr_lines = ocr_result_data
        has_llm = _has_meaningful_fields(llm_fields)

        logger.info(
            f"OCR completed via {ocr_engine}: {len(ocr_fields)} fields extracted"
        )
        logger.info(f"LLM vision completed: {len(llm_fields)} fields extracted (has_llm={has_llm})")

        # Save OCR result
        ocr_result = OcrResult(
            invoice_id=invoice_id,
            raw_text=raw_text,
            invoice_number=ocr_fields.get('invoice_number'),
            issue_date=ocr_fields.get('issue_date'),
            buyer_name=ocr_fields.get('buyer_name'),
            buyer_tax_id=ocr_fields.get('buyer_tax_id'),
            seller_name=ocr_fields.get('seller_name'),
            seller_tax_id=ocr_fields.get('seller_tax_id'),
            item_name=ocr_fields.get('item_name'),
            total_with_tax=ocr_fields.get('total_with_tax'),
            amount=ocr_fields.get('amount'),
            tax_amount=ocr_fields.get('tax_amount'),
            tax_rate=ocr_fields.get('tax_rate'),
        )
        db.add(ocr_result)

        # Save LLM result if available
        if has_llm:
            llm_result = LlmResult(
                invoice_id=invoice_id,
                invoice_number=llm_fields.get('invoice_number'),
                issue_date=llm_fields.get('issue_date'),
                buyer_name=llm_fields.get('buyer_name'),
                buyer_tax_id=llm_fields.get('buyer_tax_id'),
                seller_name=llm_fields.get('seller_name'),
                seller_tax_id=llm_fields.get('seller_tax_id'),
                item_name=llm_fields.get('item_name'),
                total_with_tax=llm_fields.get('total_with_tax'),
                amount=llm_fields.get('amount'),
                tax_amount=llm_fields.get('tax_amount'),
                tax_rate=llm_fields.get('tax_rate'),
            )
            db.add(llm_result)
        else:
            logger.info(f"LLM vision not available - invoice {invoice_id} using OCR-only flow")

        # Compare OCR and LLM results, create diffs
        final_fields, diffs = _compare_and_resolve(ocr_fields, llm_fields, has_llm)

        # Spatial bboxes are computed up front: they double as field-region crops
        # for the local Jev scorer (whole-page vs. matched text is a poor signal).
        bboxes = None
        if invoice.file_type == 'pdf' and invoice.file_data:
            try:
                bboxes = await loop.run_in_executor(
                    _ocr_executor,
                    extract_pdf_field_bboxes,
                    invoice.file_data,
                    final_fields,
                )
            except Exception as bbox_err:  # noqa: BLE001
                logger.debug(f"Skipping bbox extraction for invoice {invoice_id}: {bbox_err}")

        # Local MiniCPM-OCR-Jev GGUF quality gate (no-op when JEV_ENABLED=false)
        jev: Dict[str, Any] = {"enabled": False}
        if get_jev_service().is_enabled():
            page_image = await loop.run_in_executor(
                _ocr_executor, _jev_page_image, invoice.file_data, invoice.file_type
            )
            conflicts = {
                d['field_name']: (d['ocr_value'], d['llm_value'])
                for d in diffs
                if d['needs_review'] and d['ocr_value'] and d['llm_value']
            }
            jev = await loop.run_in_executor(
                _llm_executor, _run_jev_gate, page_image, raw_text, conflicts, bboxes
            )
            logger.info(
                "Local Jev gate for invoice %s: verdict=%s score=%s arbitrated=%d",
                invoice_id,
                jev.get('verdict'),
                jev.get('score'),
                len(jev.get('resolved', {})),
            )

            # Jev's output drives the next action: auto-arbitrate conflicting
            # fields instead of always sending them to manual review.
            for diff in diffs:
                decision = jev.get('resolved', {}).get(diff['field_name'])
                if not decision:
                    continue
                diff['final_value'] = decision['value']
                diff['source'] = 'jev'
                diff['needs_review'] = False
                final_fields[diff['field_name']] = decision['value']

        # Jev's output also drives the completion judgement and is persisted.
        if jev.get('enabled'):
            from decimal import Decimal

            invoice.jev_verdict = str(jev.get('verdict') or 'unavailable')[:32]
            if jev.get('score') is not None:
                try:
                    invoice.jev_score = Decimal(str(round(float(jev['score']), 4)))
                except (TypeError, ValueError):
                    pass

        # Business-rule safety net: when amount + tax != total but the tax rate
        # is known, recompute the ex-tax amount and tax. Applied to the ledger
        # values only; the model's raw answer stays in ocr_results for audit.
        _repair_amount_consistency(final_fields, invoice_id)

        # Clear extracted fields so missing values don't keep stale data
        _reset_extracted_fields(invoice)

        # Save parsing diffs
        for diff in diffs:
            parsing_diff = ParsingDiff(
                invoice_id=invoice_id,
                field_name=diff['field_name'],
                ocr_value=diff['ocr_value'],
                llm_value=diff['llm_value'],
                final_value=diff['final_value'],
                source=diff['source'],
                resolved=0 if diff['needs_review'] else 1,
            )
            db.add(parsing_diff)

        # Update invoice with final data
        _update_invoice_from_fields(invoice, final_fields)
        # Provenance: pdf_text_layer | minicpm_ocr_1_0(_sdk) | paddleocr(_3_subprocess)
        invoice.ocr_engine = ocr_engine

        # Scanned PDFs and photos have no text layer; MiniCPM-OCR answers with
        # fields but no coordinates. Without real anchors the preview can only
        # guess where a field sits, so run a geometry pass and keep only what was
        # actually located. It runs after Jev arbitration and the amount repair
        # because matching happens against the values that are really stored.
        geometry_lines: list = []
        page_size: Tuple[int, int] = (0, 0)
        if not bboxes and invoice.file_data and settings.spatial_bbox_enabled:
            try:
                anchor_started = time.monotonic()
                bboxes, geometry_lines, page_size = await loop.run_in_executor(
                    _ocr_executor,
                    _geometry_pass,
                    invoice.file_data,
                    invoice.file_type,
                    final_fields,
                    ocr_lines,
                )
                logger.info(
                    "Spatial anchors for invoice %s: %d/%d fields located in %.1fs",
                    invoice_id,
                    len(bboxes or {}),
                    len([value for value in final_fields.values() if value]),
                    time.monotonic() - anchor_started,
                )
            except Exception as bbox_err:  # noqa: BLE001
                logger.warning("Geometry pass failed for invoice %s: %s", invoice_id, bbox_err)
                bboxes = None
                geometry_lines, page_size = [], (0, 0)

        # Independent witness for 价税合计: the amount spelled out in Chinese
        # uppercase. Only OCR *text* is consulted -- the vision model rewrites
        # the words into its own spelling (measured wrong on 1 of 3 invoices),
        # while PaddleOCR transcribes them faithfully.
        witness_text = "\n".join(
            str(line.get("text") or "") for line in (geometry_lines or ocr_lines or [])
        )
        if not witness_text.strip():
            witness_text = raw_text or ""
        if _cross_check_upper_amount(final_fields, witness_text, diffs, invoice_id):
            # The total moved, so the stored ledger row and the box matched
            # against the old digits both have to follow.
            _update_invoice_from_fields(invoice, final_fields)
            if geometry_lines and page_size[0] and page_size[1]:
                bboxes = _match_fields_to_lines(
                    geometry_lines, page_size[0], page_size[1], final_fields
                )

        # Persist normalized field bounding boxes computed before the Jev gate.
        # Always assign so a reprocess that locates nothing does not keep stale
        # coordinates from the previous run.
        invoice.field_bboxes = bboxes or None

        # Set status based on whether review is needed
        # Check for conflicts in diffs
        has_conflicts = any(d['needs_review'] for d in diffs)

        # Check for missing critical fields (these require review)
        critical_fields = [
            'invoice_number',
            'issue_date',
            'total_with_tax',
            'buyer_name',
            'buyer_tax_id',
            'seller_name',
            'seller_tax_id',
            'item_name',
        ]
        missing_fields = [f for f in critical_fields if not final_fields.get(f)]
        missing_critical = bool(missing_fields)
        if missing_critical:
            logger.warning(f"Invoice {invoice_id} missing critical fields: {missing_fields}")

        # Local Jev score below threshold means the OCR result is not trustworthy:
        # request human confirmation instead of silently delivering the ledger.
        # systemone scores are relative-only, so the absolute floor is skipped
        # there (conflict arbitration above still uses Jev).
        jev_service = get_jev_service()
        jev_low_quality = bool(
            jev.get('enabled')
            and jev_service.absolute_gate_enabled()
            and jev.get('verdict') == 'scored'
            and jev.get('score') is not None
            and float(jev['score']) < float(jev.get('threshold', 0.5))
        )
        if jev_low_quality:
            logger.warning(
                "Invoice %s held for confirmation by local Jev: %.4f < %.2f",
                invoice_id,
                float(jev['score']),
                float(jev.get('threshold', 0.5)),
            )

        needs_review = has_conflicts or missing_critical or jev_low_quality
        if needs_review:
            invoice.status = InvoiceStatus.REVIEWING
        else:
            invoice.status = InvoiceStatus.CONFIRMED

        await db.commit()
        logger.info(f"Invoice {invoice_id} processed successfully (needs_review={needs_review})")
        return True

    except Exception as e:
        logger.error(f"Failed to process invoice {invoice_id}: {e}")
        await db.rollback()
        return False


def _update_invoice_from_fields(invoice: Invoice, fields: dict) -> None:
    """Update invoice fields from extracted data."""
    from datetime import datetime
    from decimal import Decimal

    if fields.get('invoice_number'):
        invoice.invoice_number = fields['invoice_number']

    if fields.get('issue_date'):
        try:
            invoice.issue_date = datetime.strptime(fields['issue_date'], '%Y-%m-%d').date()
        except ValueError:
            pass

    if fields.get('buyer_name'):
        invoice.buyer_name = fields['buyer_name']

    if fields.get('buyer_tax_id'):
        invoice.buyer_tax_id = fields['buyer_tax_id']

    if fields.get('seller_name'):
        invoice.seller_name = fields['seller_name']

    if fields.get('seller_tax_id'):
        invoice.seller_tax_id = fields['seller_tax_id']

    if fields.get('item_name'):
        invoice.item_name = fields['item_name']

    if fields.get('total_with_tax'):
        try:
            invoice.total_with_tax = Decimal(fields['total_with_tax'])
        except (ValueError, TypeError):
            pass

    if fields.get('amount'):
        try:
            invoice.amount = Decimal(fields['amount'])
        except (ValueError, TypeError):
            pass

    if fields.get('tax_amount'):
        try:
            invoice.tax_amount = Decimal(fields['tax_amount'])
        except (ValueError, TypeError):
            pass

    if fields.get('tax_rate'):
        invoice.tax_rate = fields['tax_rate']


def check_llm_available() -> bool:
    """Check if LLM service is available."""
    return get_llm_service().is_available

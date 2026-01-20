import logging
import json
import re
import httpx
import time
import os
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from typing import List

# Configure logging for audit trails
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/")
async def read_index():
    return FileResponse("index.html")

@app.get("/api/debug")
async def debug_endpoint():
    """Debug endpoint to test response serialization"""
    test_data = {
        "Header": {
            "Instrument_Date": "<Empty>",
            "Instrument_Number": "<Empty>",
            "Purpose_Code": "CASH",
            "Total_Remittance_Amount": "100000000.00",
            "Remittance_Amount_in_Words": "RUPEES 100000000.0 ONLY",
            "Request_Letter_Date": "30.11.2018"
        },
        "Line_Items": [{
            "Transaction_Serial_No": 1,
            "Payment_type": "RTGS",
            "Client_Name": "COWTOWN INFOTECH SERVICES PRIVATE LIMITED",
            "Client_account_No": "0911603888",
            "Beneficiary_Name": "SHREENIWAS COTTON MILLS LTD",
            "Beneficiry_Account_No": "09582560006821",
            "IFSC_Code": "Empty",
            "Remittance_Amount": "100000000.00"
        }]
    }
    validated = FinalOutput(**test_data)
    encoded = jsonable_encoder(validated)
    logger.info(f"[DEBUG] Test endpoint - Line_Items count: {len(encoded.get('Line_Items', []))}")
    return encoded

@app.get("/api/ground-truth/{filename}")
async def get_ground_truth(filename: str):
    """Load ground truth JSON file from layout_samples directory"""
    gt_path = f"/Users/venkatanathandwarakanathan/Desktop/layout_samples/GT/{filename}"
    if not os.path.exists(gt_path):
        raise HTTPException(status_code=404, detail=f"Ground truth file not found: {filename}")
    try:
        with open(gt_path, 'r', encoding='utf-8') as f:
            gt_data = json.load(f)
        return gt_data
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error reading ground truth: {str(e)}")

@app.get("/api/pdf/{filename}")
async def get_pdf(filename: str):
    """Serve PDF file from layout_samples/PDF directory"""
    pdf_path = f"/Users/venkatanathandwarakanathan/Desktop/layout_samples/PDF/{filename}"
    if not os.path.exists(pdf_path):
        raise HTTPException(status_code=404, detail=f"PDF file not found: {filename}")
    return FileResponse(pdf_path, media_type='application/pdf')

# --- SCHEMA ENFORCEMENT ---
# This matches your required final reconstructed JSON format exactly.
class HeaderItem(BaseModel):
    Instrument_Date: str = Field(default="<Empty>")
    Instrument_Number: str = Field(default="<Empty>")
    Purpose_Code: str = Field(default="CASH")
    Total_Remittance_Amount: str = "0.00"
    Remittance_Amount_in_Words: str = ""
    Request_Letter_Date: str = Field(default="<Empty>")

class LineItem(BaseModel):
    Transaction_Serial_No: int
    Payment_type: str
    Client_Name: str
    Client_account_No: str
    Beneficiary_Name: str
    Beneficiry_Account_No: str
    IFSC_Code: str
    Remittance_Amount: str

class FinalOutput(BaseModel):
    Header: HeaderItem
    Line_Items: List[LineItem]
    Execution_Time: float = Field(default=0.0)
    Model_Called: str = Field(default="Not called")

# --- PRODUCTION EXTRACTION ENGINE ---
class ProductionExtractor:
    @staticmethod
    def clean_numeric(text: str) -> float:
        """Removes commas/noise and ensures float compatibility."""
        if not text: return 0.0
        cleaned = re.sub(r'[^\d.]', '', text.replace(',', ''))
        try:
            return float(cleaned)
        except:
            return 0.0

    @staticmethod
    def get_payment_type(ifsc: str, amount: float) -> str:
        """Deterministic payment routing logic."""
        if ifsc.upper().startswith("KKBK"):
            return "IFT"
        return "RTGS" if amount > 200000 else "NEFT"

    @staticmethod
    def number_to_words(amount: float) -> str:
        """Convert number to words in Indian numbering system."""
        def convert_to_words(n):
            ones = ['', 'ONE', 'TWO', 'THREE', 'FOUR', 'FIVE', 'SIX', 'SEVEN', 'EIGHT', 'NINE', 'TEN',
                   'ELEVEN', 'TWELVE', 'THIRTEEN', 'FOURTEEN', 'FIFTEEN', 'SIXTEEN', 'SEVENTEEN', 
                   'EIGHTEEN', 'NINETEEN']
            tens = ['', '', 'TWENTY', 'THIRTY', 'FORTY', 'FIFTY', 'SIXTY', 'SEVENTY', 'EIGHTY', 'NINETY']
            
            if n == 0:
                return ''
            if n < 20:
                return ones[n]
            if n < 100:
                return tens[n // 10] + (' ' + ones[n % 10] if n % 10 else '')
            if n < 1000:
                result = ones[n // 100] + ' HUNDRED'
                remainder = n % 100
                if remainder > 0:
                    result += ' ' + convert_to_words(remainder)
                return result
            if n < 100000:  # Thousands (not lakhs yet!)
                thousands = n // 1000
                remainder = n % 1000
                result = convert_to_words(thousands) + ' THOUSAND'
                if remainder > 0:
                    result += ' ' + convert_to_words(remainder)
                return result
            if n < 10000000:  # Lakhs
                lakhs = n // 100000
                remainder = n % 100000
                result = convert_to_words(lakhs) + ' LAKH'
                if remainder > 0:
                    result += ' ' + convert_to_words(remainder)
                return result
            # Crores
            crores = n // 10000000
            remainder = n % 10000000
            result = convert_to_words(crores) + ' CRORE'
            if remainder > 0:
                result += ' ' + convert_to_words(remainder)
            return result
        
        # Split into integer and decimal parts
        int_part = int(amount)
        decimal_part = int(round((amount - int_part) * 100))
        
        words = convert_to_words(int_part).strip()
        if not words:
            words = 'ZERO'
        result = f"RUPEES {words}"
        
        if decimal_part > 0:
            paise_words = convert_to_words(decimal_part).strip()
            if paise_words:
                result += f" AND {paise_words} PAISE"
        
        return result + " ONLY" 

    @staticmethod
    def extract_letter_structure(text: str) -> List[dict]:
        """Fallback extraction for Narrative/Letter format.
        
        HANDLES: PATTERN 1 - Single request running letter, one client and one beneficiary
        Extracts beneficiary details from prose/narrative text format.
        """
        items = []
        
        # 1. Extract Amount - multiple patterns
        amount_patterns = [
            re.compile(r'amount\s+of\s+Rs\.?\s*([\d,]+(?:\.\d{1,2})?)', re.IGNORECASE),
            re.compile(r'Rs\.?\s*([\d,]+(?:\.\d{1,2})?)\s*(?:/-|only)', re.IGNORECASE),
            re.compile(r'transfer\s+(?:an\s+)?amount\s+of\s+Rs\.?\s*([\d,]+(?:\.\d{1,2})?)', re.IGNORECASE),
        ]
        
        clean_amt = 0.0
        for pattern in amount_patterns:
            amt_match = pattern.search(text)
            if amt_match:
                raw_amt = amt_match.group(1)
                clean_amt = ProductionExtractor.clean_numeric(raw_amt)
                if clean_amt > 0:
                    break
        
        # 2. Extract Beneficiary (Account & Name) - improved patterns with better stopping
        # Pattern: "to A/c no.09582560006821 in the name of SHREENIWAS COTTON MILLS LTD"
        ben_patterns = [
            re.compile(r'to\s+A/c\s+(?:no\.?)?[\s:]*(\d{9,18})\s+in\s+the\s+name\s+of\s+([A-Z\s\.\-\&]+?(?:\s+(?:LTD|LIMITED|PVT|PRIVATE|COMPANY)))(?=\s|$|\n|Thanking|Yours)', re.IGNORECASE | re.DOTALL),
            re.compile(r'A/c\s+(?:no\.?)?[\s:]*(\d{9,18})\s+in\s+the\s+name\s+of\s+([A-Z\s\.\-\&]+?(?:\s+(?:LTD|LIMITED|PVT|PRIVATE|COMPANY)))(?=\s|$|\n|Thanking|Yours)', re.IGNORECASE | re.DOTALL),
            re.compile(r'account\s+(?:no\.?)?[\s:]*(\d{9,18})\s+(?:in\s+the\s+name\s+of|belonging\s+to)\s+([A-Z\s\.\-\&]+?(?:\s+(?:LTD|LIMITED|PVT|PRIVATE|COMPANY)))(?=\s|$|\n|Thanking|Yours)', re.IGNORECASE | re.DOTALL),
        ]
        
        ben_match = None
        for pattern in ben_patterns:
            ben_match = pattern.search(text)
            if ben_match:
                break
        
        # 3. Extract Client Account
        client_acc_patterns = [
            re.compile(r'(?:Ref|Current|Our)\s*(?:A/c|Account)\s*(?:No|Number)[:\s]*(\d{9,18})', re.IGNORECASE),
            re.compile(r'From\s+our\s+(?:above\s+)?(?:A/c|account)\s*(?:no\.?)?[\s:]*(\d{9,18})', re.IGNORECASE),
            re.compile(r'debit\s+our\s+account\s*(?:no\.?)?[\s:]*(\d{9,18})', re.IGNORECASE),
        ]
        
        client_acc = None
        for pattern in client_acc_patterns:
            match = pattern.search(text)
            if match:
                client_acc = match.group(1)
                break
        
        # 4. Extract IFSC
        ifsc_match = re.search(r'([A-Z]{4}0[A-Z0-9]{6})', text)
        ifsc_code = ifsc_match.group(1) if ifsc_match else "Empty"
        
        if clean_amt > 0:
            ben_name = "Empty"
            ben_acc = "Empty"
            if ben_match:
                ben_acc = ben_match.group(1)
                ben_name = ben_match.group(2).strip()
                # Clean up the name - remove extra whitespace and stop at common endings
                ben_name = re.sub(r'\s+', ' ', ben_name)  # Normalize whitespace
                # Remove trailing text but keep LTD/LIMITED
                ben_name = re.sub(r'\s*(Thanking|Yours|Regd|Tel|Fax|CIN).*$', '', ben_name, flags=re.IGNORECASE)
                ben_name = ben_name.strip()
                logger.info(f"[BENEFICIARY] Extracted name: '{ben_name}'")
            
            items.append({
                "Transaction_Serial_No": 1,
                "Payment_type": ProductionExtractor.get_payment_type(ifsc_code, clean_amt), 
                "Client_Name": "Empty",  # Will be filled from header extraction
                "Client_account_No": client_acc if client_acc else "Empty",
                "Beneficiary_Name": ben_name,
                "Beneficiry_Account_No": ben_acc,
                "IFSC_Code": ifsc_code,
                "Remittance_Amount": "{:.2f}".format(clean_amt)
            })
            
        return items 

    @staticmethod
    async def extract_with_llm_fallback(text: str) -> dict:
        """Full-document extraction using the specialized kotak_extractor model."""
        payload = {
            "model": "kotak_extractor",
            "prompt": text,
            "stream": False,
            "options": {"temperature": 0.0}
        }
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post("http://localhost:11434/api/generate", json=payload, timeout=30.0)
                result_json = response.json().get("response", "{}")
                clean_json = result_json.replace("```json", "").replace("```", "").strip()
                return json.loads(clean_json)
        except Exception as e:
            logger.error(f"LLM Full Extraction failed: {e}")
            return {}

    @staticmethod
    async def refine_name_with_llm(raw_name: str) -> str:
        """Surgical LLM call to clean OCR typos."""
        payload = {
            "model": "qwen2.5:3b",
            "prompt": f"Fix OCR typos in this name, return ONLY the cleaned name: {raw_name}",
            "stream": False,
            "options": {"temperature": 0.0}
        }
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post("http://localhost:11434/api/generate", json=payload, timeout=5.0)
                return response.json().get("response", raw_name).strip()
        except Exception as e:
            logger.warning(f"LLM Refinement failed: {e}")
            return raw_name

    @staticmethod
    async def extract_all(ocr_text: str) -> dict:
        """
        Main extraction function that handles 5 distinct document layout patterns:
        See LINE ITEM EXTRACTION section (Pattern 1-5) for detailed pattern documentation.
        
        Pattern 1: Single request running letter, one client and one beneficiary (narrative)
        Pattern 2: Single request running letter, one client one beneficiary in table form
        Pattern 3: Single request running letter, one client multi beneficiary in table form
        Pattern 4: Single request standard form, one client and one beneficiary
        Pattern 5: Single request letter - Multiple clients and One Beneficiary in table form
        """
        start_time = time.time()
        logger.info(f"--- Processing Input Text ---\n{ocr_text}\n-----------------------------")
        
        # Initialize model_called status
        model_called = "Not called"
        
        # 1. ANCHOR DETECTION: Total Amount
        total_match = re.search(r'Total\b.*?([\d,]+\.\d{2})', ocr_text, re.IGNORECASE)
        anchor_total = ProductionExtractor.clean_numeric(total_match.group(1)) if total_match else 0.0

        # 2. HEADER ANCHORS
        req_date_match = re.search(r'(?:Date|Dated)[:\-]?\s*(\d{2}[./-]\d{2}[./-]\d{4})', ocr_text, re.IGNORECASE)
        if not req_date_match:
            # Fallback for standalone date like "21/01/2019" on its own line (typically in first 500 chars)
            # Look for dates on their own line in the header section
            header_section = ocr_text[:500] if len(ocr_text) > 500 else ocr_text
            req_date_match = re.search(r'^\s*(\d{2}[./-]\d{2}[./-]\d{4})\s*$', header_section, re.MULTILINE)
        if not req_date_match:
            # Fallback for month-name date like "October 31, 2018"
            month_map = {
                "JANUARY": "01", "FEBRUARY": "02", "MARCH": "03", "APRIL": "04", "MAY": "05", "JUNE": "06",
                "JULY": "07", "AUGUST": "08", "SEPTEMBER": "09", "OCTOBER": "10", "NOVEMBER": "11", "DECEMBER": "12"
            }
            month_pattern = r'(JANUARY|FEBRUARY|MARCH|APRIL|MAY|JUNE|JULY|AUGUST|SEPTEMBER|OCTOBER|NOVEMBER|DECEMBER)\s+(\d{1,2}),\s*(\d{4})'
            month_date_match = re.search(month_pattern, ocr_text, re.IGNORECASE)
            if month_date_match:
                month_name = month_date_match.group(1).upper()
                day = month_date_match.group(2)
                year = month_date_match.group(3)
                # Create a mock match object with the converted date format
                class MockMatch:
                    def __init__(self, date_str):
                        self._date = date_str
                    def group(self, i):
                        return self._date if i == 1 else None
                req_date_match = MockMatch(f"{day.zfill(2)}.{month_map[month_name]}.{year}")
        # Improved client account extraction
        client_acc_match = re.search(r'(?:Debit|From|A/c|Account)\s*(?:No\.?|Number)[:\s]*(\d{10,18})', ocr_text, re.IGNORECASE)
        if not client_acc_match:
            client_acc_match = re.search(r'(?:Debit|From)\s+A/c\s*(\d{10,18})', ocr_text, re.IGNORECASE)
        # Improved client name extraction - look for company name at start or after "For"
        client_name_extracted = "Empty"
        # First try: Company name at the start of document (handle underscore prefix)
        # Match from start, allow underscore, capture full company name with PVT/PRIVATE/LTD/LIMITED
        client_name_match = re.search(r'^_?([A-Z][A-Z\s\.\-\&]+?(?:\s+(?:PVT|PRIVATE)\s+(?:LTD|LIMITED)|(?:\s+(?:LTD|LIMITED|COMPANY|CORP))))', ocr_text, re.MULTILINE)
        if client_name_match:
            client_name_extracted = client_name_match.group(1).strip().lstrip('_')
        else:
            # Second try: After "For" keyword at end of document
            client_name_match = re.search(r'For\s+([A-Z][A-Z\s\.\-\&]+?(?:\s+(?:PVT|PRIVATE)\s+(?:LTD|LIMITED)|(?:\s+(?:LTD|LIMITED|COMPANY|CORP))))', ocr_text, re.IGNORECASE)
            if client_name_match:
                client_name_extracted = client_name_match.group(1).strip()
            else:
                # Third try: Any company name pattern with PVT/LTD
                client_name_match = re.search(r'([A-Z][A-Z\s\.\-\&]{8,}?(?:\s+(?:PVT|PRIVATE)\s+(?:LTD|LIMITED)|(?:\s+(?:LTD|LIMITED|COMPANY|CORP))))', ocr_text)
                if client_name_match:
                    client_name_extracted = client_name_match.group(1).strip()
            # Fourth try: After "Sub : Fund Transfer from"
            if client_name_extracted == "Empty":
                sub_client_name_match = re.search(r'Sub\s*:\s*Fund\s+Transfer\s+from\s+([A-Z][A-Z\s\.\-\&]+?(?:\s+(?:PVT|PRIVATE)\s+(?:LTD|LIMITED)|(?:\s+(?:LTD|LIMITED|COMPANY|CORP))))\s+A/c', ocr_text, re.IGNORECASE)
                if sub_client_name_match:
                    client_name_extracted = sub_client_name_match.group(1).strip()
        
        # Clean up the extracted name
        if client_name_extracted != "Empty":
            client_name_extracted = re.sub(r'[^\w\s\.\-\&]+$', '', client_name_extracted).strip()
            # Normalize whitespace
            client_name_extracted = re.sub(r'\s+', ' ', client_name_extracted)
        
        logger.info(f"[CLIENT NAME] Extracted: '{client_name_extracted}'")
        
        # 3. LINE ITEM EXTRACTION
        # ====================================================================================
        # DOCUMENT PATTERNS: The system handles 5 distinct document layout patterns:
        # ====================================================================================
        # PATTERN 1: Single request running letter, one client and one beneficiary
        #   - Narrative/letter format with beneficiary details in prose
        #   - Example: "Kindly transfer Rs. 50,000 to A/c no. 1234567890 in the name of ABC Ltd"
        #   - Handled by: extract_letter_structure() fallback
        #
        # PATTERN 2: Single request running letter, one client one beneficiary in a table form
        #   - Table with headers: "Beneficiary Name | Bank Name | IFSC Code | Account No. | Amount"
        #   - Single row of beneficiary data
        #   - Handled by: Pattern 1 (table format with pipes/separators)
        #
        # PATTERN 3: Single request running letter, one client multi beneficiary in a table form
        #   - Table with headers: "Sr. No. / Account No. / Account Name / Amount"
        #   - Multiple rows of beneficiary data (vertical table format)
        #   - Example: Kotak Mahindra Capital Company Limited letter with 5 beneficiaries
        #   - Handled by: Pattern 2 (Sr. No. table format)
        #
        # PATTERN 4: Single request standard form, one client and one beneficiary
        #   - Standardized form layout with structured fields
        #   - Handled by: Pattern 3 (traditional row format) or extract_letter_structure()
        #
        # PATTERN 5: Single request letter - Multiple clients and One Beneficiary in table form
        #   - Table format: SR.NO. | NAME | A/C NO. | AMOUNT | BANK NAME | BRANCH
        #   - Multiple client accounts are DEBITED (each row = different client account)
        #   - All funds transferred to ONE beneficiary account (CREDITED)
        #   - Beneficiary details mentioned in prose: "Transfer Funds to [BENEFICIARY] A/CNO.[ACCOUNT]"
        #   - Each table row creates a separate line item: Client (debit) -> Beneficiary (credit)
        #   - Handled by: Pattern 2a (Multi-client table format)
        # ====================================================================================
        
        line_items = []
        calculated_sum = 0.0
        
        # Pattern 1: Table format with pipes/separators: Beneficiary Name | Bank Name | IFSC Code | Account No. | Amount
        # HANDLES: PATTERN 2 (one client, one beneficiary in table form)
        # Handle multi-line beneficiary names and various separators
        # Look for table header first, then extract rows below it
        table_header_match = re.search(r'Beneficiary\s+Name.*?IFSC\s+Code.*?Account.*?Amount', ocr_text, re.IGNORECASE | re.DOTALL)
        table_matches = []
        if table_header_match:
            # Extract table section after header
            table_section_start = table_header_match.end()
            table_section = ocr_text[table_section_start:table_section_start + 2000]  # Look ahead 2000 chars
            
            # Pattern for table row: Name (can span lines) | Bank | IFSC | Account | Amount
            # More flexible pattern that handles line breaks and various separators
            table_row_pattern = re.compile(
                r'([A-Z][A-Z\s\.\-\&\n]+?(?:(?:LTD|LIMITED|PVT|PRIVATE|COMPANY|Ltd|Limited))?)\s*[|\|]\s*'  # Beneficiary Name (can have newlines)
                r'([A-Z\s\.\-\&]+?)\s*[|\|]\s*'  # Bank Name
                r'([A-Z]{4}[0O][A-Z0-9]{6})\s*[|\|]?\s*'  # IFSC Code (handle O vs 0)
                r'(\d{9,18})\s*[|\|]?\s*'  # Account Number
                r'([\d,]+(?:\.\d{1,2})?)',  # Amount
                re.IGNORECASE | re.MULTILINE | re.DOTALL
            )
            table_matches = table_row_pattern.findall(table_section)
        
        # Pattern 2a: Multiple Clients, One Beneficiary table format
        # HANDLES: PATTERN 5 (multiple clients, one beneficiary in table form)
        # Table format: SR.NO. | NAME | A/C NO. | AMOUNT | BANK NAME | BRANCH
        # Multiple client accounts are DEBITED, funds transferred to ONE beneficiary account (CREDITED)
        # Beneficiary is mentioned in prose before table: "Transfer the Funds to [BENEFICIARY] A/CNO.[ACCOUNT]"
        # More flexible pattern that handles newlines between header words
        # Header can be: "SR.NO.\nNAME\nA/C NO.\nAMOUNT\nBANK NAME\nBRANCH" or inline
        # Pattern matches: SR.NO. (or SR. NO. or SR NO) followed by NAME, A/C NO., AMOUNT, etc.
        # Key difference from Pattern 2: This has "NAME" and "A/C NO." (client info), not "Account No." and "Account Name" (beneficiary info)
        # CRITICAL: Pattern 5 has "NAME" and "A/C NO" - these are CLIENT fields (accounts to DEBIT)
        # Pattern 2 has "Account No." and "Account Name" - these are BENEFICIARY fields (accounts to CREDIT)
        
        # CRITICAL CHECK: Pattern 5 has "NAME" and "A/C NO" (client fields)
        # Pattern 2/3 has "Account No" and "Account Name" (beneficiary fields)
        # Pattern 5: "SR.NO. NAME A/C NO. AMOUNT" - standalone "NAME" followed by "A/C NO"
        # Pattern 2/3: "Sr. No. Account No. Account Name Amount" - "Account Name" (not standalone "NAME")
        # Must check for standalone "NAME" (word boundary) followed by "A/C NO", NOT "Account Name"
        has_name_and_ac_no = bool(re.search(r'\bNAME\b\s+.*?A/C\s+NO', ocr_text, re.IGNORECASE | re.DOTALL))
        has_account_no_and_name = bool(re.search(r'Account\s+No\.?\s+.*?Account\s+Name', ocr_text, re.IGNORECASE | re.DOTALL))
        
        # Additional check: Make sure "NAME" is not part of "Account Name"
        if has_name_and_ac_no:
            # Verify that "NAME" appears as a standalone header, not in "Account Name"
            name_match = re.search(r'\bNAME\b', ocr_text, re.IGNORECASE)
            if name_match:
                # Check if it's preceded by "Account" (if so, it's Pattern 2/3, not Pattern 5)
                before_name = ocr_text[max(0, name_match.start()-20):name_match.start()]
                if re.search(r'Account\s+Name', before_name + 'NAME', re.IGNORECASE):
                    has_name_and_ac_no = False  # This is "Account Name", not standalone "NAME"
                    logger.info(f"[PATTERN5] 'NAME' found but it's part of 'Account Name' - this is Pattern 2/3, not Pattern 5")
        
        # Try multiple patterns, from most specific to most general
        multi_client_table_header_match = None
        
        if has_name_and_ac_no and not has_account_no_and_name:
            # Definitely Pattern 5 - try to find the exact header position
            logger.info(f"[PATTERN5] Key indicators found: NAME + A/C NO detected, this is Pattern 5")
            
            # Pattern 1: Exact match for "SR.NO." format with newlines: "SR.NO.\nNAME\nA/C NO.\nAMOUNT"
            multi_client_table_header_match = re.search(r'SR\.\s*NO\.\s*\n\s*NAME\s*\n\s*A/C\s*NO\.\s*\n\s*AMOUNT', ocr_text, re.IGNORECASE | re.DOTALL)
            if not multi_client_table_header_match:
                # Pattern 2: "SR.NO" (no trailing dot) with newlines
                multi_client_table_header_match = re.search(r'SR\.\s*NO\s*\n\s*NAME\s*\n\s*A/C\s*NO\.?\s*\n\s*AMOUNT', ocr_text, re.IGNORECASE | re.DOTALL)
            if not multi_client_table_header_match:
                # Pattern 3: Flexible newlines: "SR.NO.\n?NAME\n?A/C NO.\n?AMOUNT"
                multi_client_table_header_match = re.search(r'SR\.?\s*NO\.?\s*\n?\s*NAME\s*\n?\s*A/C\s*NO\.?\s*\n?\s*AMOUNT', ocr_text, re.IGNORECASE | re.DOTALL)
            if not multi_client_table_header_match:
                # Pattern 4: Inline with spaces: "SR NO NAME A/C NO AMOUNT"
                multi_client_table_header_match = re.search(r'SR\.?\s*NO\.?\s+NAME\s+A/C\s+NO\.?\s+AMOUNT', ocr_text, re.IGNORECASE | re.DOTALL)
            if not multi_client_table_header_match:
                # Pattern 5: Most flexible - just check for sequence "SR" + "NO" + "NAME" + "A/C" + "NO"
                multi_client_table_header_match = re.search(r'SR\.?\s*NO\.?\s+.*?NAME\s+.*?A/C\s+NO\.?\s+.*?AMOUNT', ocr_text, re.IGNORECASE | re.DOTALL)
            if not multi_client_table_header_match:
                # Pattern 6: Ultra-simple - just check for "SR" + "NO" + "NAME" + "A/C" in sequence (most permissive)
                multi_client_table_header_match = re.search(r'SR\s*\.?\s*NO\s*\.?\s*.*?NAME\s+.*?A/C\s+NO', ocr_text, re.IGNORECASE | re.DOTALL)
            
            # If still no match but we have the key indicators, create a synthetic match
            if not multi_client_table_header_match:
                # Find position of "NAME" and "A/C NO" to create header match
                name_match = re.search(r'\bNAME\b', ocr_text, re.IGNORECASE)
                ac_no_match = re.search(r'A/C\s+NO', ocr_text, re.IGNORECASE)
                if name_match and ac_no_match:
                    # Create a match object pointing to the start of the header section
                    header_start = min(name_match.start(), ac_no_match.start()) - 50  # Go back a bit to include SR.NO
                    if header_start < 0:
                        header_start = 0
                    # Find SR.NO before NAME
                    sr_no_before = ocr_text[max(0, header_start):name_match.start()]
                    sr_no_match = re.search(r'SR\.?\s*NO', sr_no_before, re.IGNORECASE)
                    if sr_no_match:
                        actual_start = header_start + sr_no_match.start()
                        # Create a mock match object
                        class MockMatch:
                            def __init__(self, start_pos):
                                self._start = start_pos
                            def start(self):
                                return self._start
                            def end(self):
                                return self._start + 100  # Approximate header length
                            def group(self):
                                return ocr_text[self._start:self._start+100]
                        multi_client_table_header_match = MockMatch(actual_start)
                        logger.info(f"[PATTERN5] Created synthetic header match at position {actual_start}")
        
        if multi_client_table_header_match:
            matched_text = multi_client_table_header_match.group()
            logger.info(f"[PATTERN5] ✓ Table header detected at position {multi_client_table_header_match.start()}, match: '{matched_text[:100]}...'")
        else:
            # Debug: Check if key words exist in text
            has_sr_no = bool(re.search(r'SR\s*\.?\s*NO', ocr_text, re.IGNORECASE))
            has_name = bool(re.search(r'\bNAME\b', ocr_text, re.IGNORECASE))
            has_ac_no = bool(re.search(r'A/C\s+NO', ocr_text, re.IGNORECASE))
            logger.warning(f"[PATTERN5] ✗ Table header NOT detected. Debug: has_SR_NO={has_sr_no}, has_NAME={has_name}, has_A/C_NO={has_ac_no}")
        multi_client_matches = []
        beneficiary_name_pattern5 = "Empty"
        beneficiary_acc_pattern5 = "Empty"
        
        if multi_client_table_header_match:
            # Extract beneficiary from prose before table
            # Pattern: "Transfer the Funds to [BENEFICIARY] A/CNO.[ACCOUNT]" or similar
            # Handles both inline and multi-line formats
            ben_patterns = [
                # Inline format: "Transfer Funds to VRISE SECURITIES PVT. LTD. A/CNO.9312485949"
                re.compile(r'Transfer\s+(?:the\s+)?Funds?\s+to\s+([A-Z][A-Z\s\.\-\&]+?(?:PVT|PRIVATE|LTD|LIMITED|COMPANY))\s*A/C\s*NO\.?\s*(\d{9,18})', re.IGNORECASE | re.DOTALL),
                re.compile(r'Transfer\s+(?:the\s+)?Funds?\s+to\s+([A-Z][A-Z\s\.\-\&]+?(?:PVT|PRIVATE|LTD|LIMITED|COMPANY))\s*A/CNO\.?\s*(\d{9,18})', re.IGNORECASE | re.DOTALL),
                # Multi-line format: "Transfer Funds to VRISE SECURITIES PVT. LTD.\nA/CNO.9312485949"
                re.compile(r'Transfer\s+(?:the\s+)?Funds?\s+to\s+([A-Z][A-Z\s\.\-\&]+?(?:PVT|PRIVATE|LTD|LIMITED|COMPANY))\s*\n\s*A/CNO\.?\s*(\d{9,18})', re.IGNORECASE | re.DOTALL),
                re.compile(r'Transfer\s+(?:the\s+)?Funds?\s+to\s+([A-Z][A-Z\s\.\-\&]+?(?:PVT|PRIVATE|LTD|LIMITED|COMPANY))\s*\n\s*A/C\s*NO\.?\s*(\d{9,18})', re.IGNORECASE | re.DOTALL),
                # Fallback: "to [BENEFICIARY] A/CNO.[ACCOUNT]"
                re.compile(r'to\s+([A-Z][A-Z\s\.\-\&]+?(?:PVT|PRIVATE|LTD|LIMITED|COMPANY))\s*A/C\s*NO\.?\s*(\d{9,18})', re.IGNORECASE | re.DOTALL),
                re.compile(r'to\s+([A-Z][A-Z\s\.\-\&]+?(?:PVT|PRIVATE|LTD|LIMITED|COMPANY))\s*\n\s*A/CNO\.?\s*(\d{9,18})', re.IGNORECASE | re.DOTALL),
            ]
            
            prose_section = ocr_text[:multi_client_table_header_match.start()]
            logger.info(f"[PATTERN5] Searching for beneficiary in prose section (length: {len(prose_section)} chars)")
            for idx, ben_pattern in enumerate(ben_patterns):
                ben_match = ben_pattern.search(prose_section)
                if ben_match:
                    beneficiary_name_pattern5 = ben_match.group(1).strip()
                    beneficiary_acc_pattern5 = ben_match.group(2).strip()
                    logger.info(f"[PATTERN5] Extracted beneficiary using pattern {idx+1}: {beneficiary_name_pattern5}, Account: {beneficiary_acc_pattern5}")
                    break
            if beneficiary_name_pattern5 == "Empty":
                logger.warning(f"[PATTERN5] Could not extract beneficiary from prose. Prose section preview: {prose_section[-200:]}")
            
            # Extract table section
            table_section_start = multi_client_table_header_match.end()
            table_section = ocr_text[table_section_start:]
            # Stop at "Thanking" or "Yours" or end of reasonable section
            stop_match = re.search(r'\b(Thanking|Yours|Regards)\b', table_section, re.IGNORECASE)
            if stop_match:
                table_section = table_section[:stop_match.start()]
            
            # Pattern to match rows: Serial | Name | Account | Amount | Bank | Branch
            # Example (vertical format):
            #   1
            #   VARSHA BIMALKUMAR TANK
            #   2012118841
            #   303792
            #   KOTAK BANK
            #   MITTAL COURT
            # Handles both inline and multi-line formats
            # CRITICAL: Each row represents a CLIENT account to DEBIT
            multi_client_row_pattern = re.compile(
                r'(?:^|\n)\s*(\d+)[\.\s]*\s*\n\s*'  # Serial number (1. or 1) followed by newline
                r'([A-Z][A-Za-z\s\.\-\&]+?)\s*\n\s*'  # Client Name (ends with newline)
                r'(\d{9,18})\s*\n\s*'  # Client Account No. (ends with newline)
                r'([\d,]+(?:\.\d{1,2})?)\s*\n\s*'  # Amount (ends with newline)
                r'(?:([A-Z\s\.\-\&]+?)\s*\n\s*)?'  # Bank Name (optional, ends with newline)
                r'(?:([A-Z\s\.\-\&]+?)\s*\n)?',  # Branch (optional, ends with newline or end)
                re.IGNORECASE | re.MULTILINE
            )
            multi_client_matches = multi_client_row_pattern.findall(table_section)
            
            # If no matches with strict newline pattern, try more flexible pattern
            if not multi_client_matches:
                logger.info(f"[PATTERN5] Strict pattern found no matches, trying flexible pattern")
                multi_client_row_pattern_flexible = re.compile(
                    r'(?:^|\n)\s*(\d+)[\.\s]*\s*\n?\s*'  # Serial number
                    r'([A-Z][A-Za-z\s\.\-\&]+?)\s*\n?\s*'  # Client Name
                    r'(\d{9,18})\s*\n?\s*'  # Client Account No.
                    r'([\d,]+(?:\.\d{1,2})?)\s*(?=\n\s*\d+[\.\s]|$|\n\s*Thanking|\n\s*Yours)',  # Amount (stop before next serial or end)
                    re.IGNORECASE | re.MULTILINE
                )
                matches_flexible = multi_client_row_pattern_flexible.findall(table_section)
                # Add empty bank and branch for flexible matches
                multi_client_matches = [(sr, name, acc, amt, "", "") for sr, name, acc, amt in matches_flexible]
            
            logger.info(f"[PATTERN5] Found {len(multi_client_matches)} client rows in multi-client table")
            if multi_client_matches:
                logger.info(f"[PATTERN5] First row sample: Serial={multi_client_matches[0][0]}, Name={multi_client_matches[0][1]}, Acc={multi_client_matches[0][2]}, Amt={multi_client_matches[0][3]}")
        
        # Pattern 2: Sr. No. / Account No. / Account Name / Amount table (vertical format)
        # HANDLES: PATTERN 3 (one client, multi beneficiary in table form)
        # Skip if Pattern 5 header already detected OR Pattern 5 indicators are present (different table structure)
        sr_no_table_header_match = None
        sr_no_matches = []
        # Block Pattern 2 if Pattern 5 indicators are present (NAME + A/C NO, not Account No + Account Name)
        if not multi_client_table_header_match and not (has_name_and_ac_no and not has_account_no_and_name):
            sr_no_table_header_match = re.search(r'Sr\.\s*No\.\s*Account\s+No\.\s*Account\s+Name\s*Amount', ocr_text, re.IGNORECASE | re.DOTALL)
        if sr_no_table_header_match:
            table_section_start = sr_no_table_header_match.end()
            # Look ahead to find the table data (stop at "Total" or end of reasonable section)
            table_section = ocr_text[table_section_start:]
            total_match = re.search(r'\bTotal\b', table_section, re.IGNORECASE)
            if total_match:
                table_section = table_section[:total_match.start()]
            
            # Pattern to match rows in this format (vertical table):
            #   1.
            #   9612396778
            #   Pratap Chowdhury
            #   60,000.00
            # Handle vertical format where each field is on a separate line
            # CRITICAL: Serial number should be small (1-2 digits), not part of account number
            # More strict pattern for vertical layout
            sr_no_row_pattern = re.compile(
                r'(?:^|\n)\s*(\d{1,2})[\.\s]*\s*\n\s*'  # Serial number (1-2 digits, 1. or 1) followed by newline
                r'(\d{9,18})\s*\n\s*'  # Account number (9-18 digits) followed by newline
                r'([A-Z][A-Za-z\s\.\-\&]+?)\s*\n\s*'  # Account name followed by newline
                r'([\d,]+(?:\.\d{1,2})?)\s*(?=\n\s*\d{1,2}[\.\s]|$|\n\s*Total|\n\s*Thanking)',  # Amount (stop before next serial or end)
                re.IGNORECASE | re.MULTILINE
            )
            sr_no_matches = sr_no_row_pattern.findall(table_section)
            
            # If strict pattern doesn't match, try flexible pattern
            if not sr_no_matches:
                sr_no_row_pattern_flexible = re.compile(
                    r'(?:^|\n)\s*(\d{1,2})[\.\s]*\s*\n?\s*'  # Serial number (1-2 digits only)
                    r'(\d{9,18})\s*\n?\s*'  # Account number (9-18 digits)
                    r'([A-Z][A-Za-z\s\.\-\&]+?)\s*\n?\s*'  # Account name (stop before amount)
                    r'([\d,]+(?:\.\d{1,2})?)\s*(?=\n\s*\d{1,2}[\.\s]|$|\n\s*Total|\n\s*Thanking)',  # Amount
                    re.IGNORECASE | re.MULTILINE
                )
                sr_no_matches = sr_no_row_pattern_flexible.findall(table_section)
            
            # Also try to match rows WITHOUT serial numbers (first row might not have "1.")
            # This handles cases where first row starts directly with account number
            # Pattern: Account number -> Name -> Amount (all on separate lines)
            sr_no_row_pattern_no_sr = re.compile(
                r'(?:^|\n)\s*(\d{9,18})\s*\n\s*'  # Account number (9-18 digits) followed by newline
                r'([A-Z][A-Za-z\s\.\-\&]+?)\s*\n\s*'  # Account name followed by newline
                r'([\d,]+(?:\.\d{1,2})?)\s*(?=\n\s*\d{1,2}[\.\s]|\n\s*\d{9,18}\s*\n|$|\n\s*Total|\n\s*Thanking)',  # Amount (stop before next serial, account, or end)
                re.IGNORECASE | re.MULTILINE
            )
            matches_no_sr = sr_no_row_pattern_no_sr.findall(table_section)
            logger.info(f"[SR_NO_TABLE] Rows with serial numbers: {len(sr_no_matches)}, Rows without serial numbers: {len(matches_no_sr)}")
            
            # Merge matches: rows with serial numbers + rows without serial numbers
            # For rows without serial numbers, assign serial numbers based on position
            if matches_no_sr:
                # Check if we already have matches with serial numbers
                if sr_no_matches:
                    # Find which account numbers we already have
                    existing_accounts = {acc for _, acc, _, _ in sr_no_matches}
                    # Get existing serial numbers
                    existing_serials = {int(sr) for sr, _, _, _ in sr_no_matches}
                    
                    # Check if serial number 1 is missing - if so, assign it to first unmatched row
                    unmatched_rows = [(acc, name, amt) for acc, name, amt in matches_no_sr if acc not in existing_accounts]
                    
                    if unmatched_rows:
                        if 1 not in existing_serials:
                            # Serial number 1 is missing - assign it to first unmatched row
                            acc, name, amt = unmatched_rows[0]
                            sr_no_matches.append(("1", acc, name, amt))
                            existing_accounts.add(acc)
                            existing_serials.add(1)
                            unmatched_rows = unmatched_rows[1:]  # Remove the first one
                            logger.info(f"[SR_NO_TABLE] Assigned serial number 1 to unmatched row: {name} ({acc})")
                        
                        # Assign remaining unmatched rows to next available serial numbers
                        if unmatched_rows:
                            # Find next available serial number
                            next_serial = max(existing_serials, default=0) + 1
                            for acc, name, amt in unmatched_rows:
                                if acc not in existing_accounts:
                                    sr_no_matches.append((str(next_serial), acc, name, amt))
                                    next_serial += 1
                else:
                    # No matches with serial numbers, use all rows without serial numbers
                    sr_no_matches = [(str(i+1), acc, name, amt) for i, (acc, name, amt) in enumerate(matches_no_sr)]
            
            # Sort by serial number to ensure correct order
            if sr_no_matches:
                try:
                    sr_no_matches.sort(key=lambda x: int(x[0]))
                except ValueError:
                    pass  # If serial numbers aren't numeric, keep original order
                logger.info(f"[SR_NO_TABLE] After merging: Found {len(sr_no_matches)} total matches. Serial numbers: {[sr for sr, _, _, _ in sr_no_matches]}")
            else:
                logger.warning(f"[SR_NO_TABLE] No matches found. Table section preview: {table_section[:500]}")
        
        # Pattern 3: Traditional row format: Serial Number + Name + Account + Amount
        # HANDLES: PATTERN 4 (standard form, one client, one beneficiary)
        row_pattern = re.compile(r'(\d+)[\.\s]*\s+([A-Z\s\.\-\&]+?)\s+(\d{9,18})\s+([\d,]+(?:\.\d{1,2})?)', re.IGNORECASE)
        matches = row_pattern.findall(ocr_text)
        
        # Process Pattern 5 (Multiple Clients, One Beneficiary) first (most specific)
        # PATTERN 5 LOGIC: Multiple client accounts are DEBITED, funds transferred to ONE beneficiary account
        # Each table row represents a different client account that gets debited
        # All rows share the same beneficiary account that receives the funds
        if multi_client_matches:
            # If beneficiary wasn't extracted initially, try again with more aggressive patterns
            if beneficiary_name_pattern5 == "Empty":
                logger.warning(f"[PATTERN5] Beneficiary not extracted initially, trying fallback extraction...")
                # Try to find beneficiary in the entire text before table
                prose_section = ocr_text[:multi_client_table_header_match.start()] if multi_client_table_header_match else ocr_text[:1000]
                # More aggressive patterns
                fallback_patterns = [
                    re.compile(r'Transfer\s+(?:the\s+)?Funds?\s+to\s+([A-Z][A-Z\s\.\-\&]+?(?:PVT|PRIVATE|LTD|LIMITED|COMPANY|PVT\.?\s*LTD))', re.IGNORECASE | re.DOTALL),
                    re.compile(r'to\s+([A-Z][A-Z\s\.\-\&]{10,}?(?:PVT|PRIVATE|LTD|LIMITED|COMPANY))', re.IGNORECASE | re.DOTALL),
                ]
                for pattern in fallback_patterns:
                    match = pattern.search(prose_section)
                    if match:
                        beneficiary_name_pattern5 = match.group(1).strip()
                        # Try to find account number near the name
                        name_end = match.end()
                        account_match = re.search(r'A/CNO\.?\s*(\d{9,18})', prose_section[name_end:name_end+100], re.IGNORECASE)
                        if account_match:
                            beneficiary_acc_pattern5 = account_match.group(1).strip()
                        logger.info(f"[PATTERN5] Fallback extracted beneficiary: {beneficiary_name_pattern5}, Account: {beneficiary_acc_pattern5}")
                        break
            
            # Process if we have matches (even if beneficiary extraction failed, we'll use "Empty")
            if beneficiary_name_pattern5 != "Empty":
                logger.info(f"[PATTERN5] Processing {len(multi_client_matches)} client rows with shared beneficiary: {beneficiary_name_pattern5}")
            else:
                logger.warning(f"[PATTERN5] Processing {len(multi_client_matches)} client rows but beneficiary extraction failed - will use Empty")
            
            for sr, client_name, client_acc, amt, bank_name, branch in multi_client_matches:
                clean_amt = ProductionExtractor.clean_numeric(amt)
                if clean_amt > 0:
                    # Clean client name
                    client_name = re.sub(r'\s+', ' ', client_name).strip()
                    client_name = re.sub(r'\n', ' ', client_name).strip()
                    
                    # IFSC is typically not in this format, so set to Empty
                    ifsc_code = "Empty"
                    
                    calculated_sum += clean_amt
                    # Create line item: Client account (DEBITED) -> Beneficiary account (CREDITED)
                    line_items.append({
                        "Transaction_Serial_No": int(sr),
                        "Payment_type": ProductionExtractor.get_payment_type(ifsc_code, clean_amt),
                        "Client_Name": client_name,  # Client whose account gets debited
                        "Client_account_No": client_acc,  # Account that gets DEBITED (from table row)
                        "Beneficiary_Name": beneficiary_name_pattern5 if beneficiary_name_pattern5 != "Empty" else "Empty",  # Shared beneficiary
                        "Beneficiry_Account_No": beneficiary_acc_pattern5 if beneficiary_acc_pattern5 != "Empty" else "Empty",  # Account that gets CREDITED (shared)
                        "IFSC_Code": ifsc_code,
                        "Remittance_Amount": "{:.2f}".format(clean_amt)
                    })
                    logger.info(f"[PATTERN5] ✓ Extracted Line Item {sr}: Client={client_name} (Debit:{client_acc}), Ben={beneficiary_name_pattern5} (Credit:{beneficiary_acc_pattern5}), Amt={clean_amt}")
        elif multi_client_table_header_match:
            # Pattern 5 header was detected but no matches found
            logger.warning(f"[PATTERN5] Header detected but no row matches found. Beneficiary: {beneficiary_name_pattern5}")
        
        # Process Sr. No. table format matches (Pattern 3)
        # IMPORTANT: Only process if Pattern 5 header was NOT detected (different table structure)
        elif sr_no_matches and not multi_client_table_header_match:
            logger.info(f"[SR_NO_TABLE] Found {len(sr_no_matches)} matches in Sr. No. table.")
            logger.info(f"[SR_NO_TABLE] Client name extracted: '{client_name_extracted}', Client account: {client_acc_match.group(1) if client_acc_match else 'None'}")
            for idx, (sr, acc, ben_name, amt) in enumerate(sr_no_matches):
                logger.info(f"[SR_NO_TABLE] Raw match {idx+1}: Serial='{sr}', Account='{acc}', Name='{ben_name}', Amount='{amt}'")
                clean_amt = ProductionExtractor.clean_numeric(amt)
                if clean_amt > 0:
                    # Clean beneficiary name (remove extra whitespace, handle line breaks)
                    ben_name = re.sub(r'\s+', ' ', ben_name).strip()
                    ben_name = re.sub(r'\n', ' ', ben_name).strip()
                    
                    # IFSC is typically not in this format, so set to Empty
                    ifsc_code = "Empty"
                    
                    calculated_sum += clean_amt
                    line_items.append({
                        "Transaction_Serial_No": int(sr),
                        "Payment_type": ProductionExtractor.get_payment_type(ifsc_code, clean_amt),
                        "Client_Name": client_name_extracted if client_name_extracted != "Empty" else "Empty",
                        "Client_account_No": client_acc_match.group(1) if client_acc_match else "Empty",
                        "Beneficiary_Name": ben_name,
                        "Beneficiry_Account_No": acc,
                        "IFSC_Code": ifsc_code,
                        "Remittance_Amount": "{:.2f}".format(clean_amt)
                    })
                    logger.info(f"[SR_NO_TABLE] ✓ Extracted Line Item {sr}: Client='{client_name_extracted}', ClientAcc={client_acc_match.group(1) if client_acc_match else 'Empty'}, Ben='{ben_name}', BenAcc={acc}, Amt={clean_amt}")
        
        # Process table format matches (pipes/separators)
        elif table_matches:
            for ben_name, bank_name, ifsc, acc, amt in table_matches:
                clean_amt = ProductionExtractor.clean_numeric(amt)
                if clean_amt > 0:
                    # Clean beneficiary name (remove extra whitespace, handle line breaks)
                    ben_name = re.sub(r'\s+', ' ', ben_name).strip()
                    ben_name = re.sub(r'\n', ' ', ben_name).strip()
                    
                    # Clean IFSC (handle O vs 0)
                    ifsc_clean = ifsc.upper().replace('O', '0')
                    
                    calculated_sum += clean_amt
                    line_items.append({
                        "Transaction_Serial_No": len(line_items) + 1,
                        "Payment_type": ProductionExtractor.get_payment_type(ifsc_clean, clean_amt),
                        "Client_Name": client_name_extracted if client_name_extracted != "Empty" else "Empty",
                        "Client_account_No": client_acc_match.group(1) if client_acc_match else "Empty",
                        "Beneficiary_Name": ben_name,
                        "Beneficiry_Account_No": acc,
                        "IFSC_Code": ifsc_clean if len(ifsc_clean) == 11 else "Empty",
                        "Remittance_Amount": "{:.2f}".format(clean_amt)
                    })
                    logger.info(f"[TABLE] Extracted: {ben_name}, Acc: {acc}, IFSC: {ifsc_clean}, Amt: {clean_amt}")
        
        # Process traditional row format matches
        elif matches:
            for sr, name, acc, amt in matches:
                clean_amt = ProductionExtractor.clean_numeric(amt)
                calculated_sum += clean_amt
                
                # Try to find IFSC near the account number or beneficiary details
                # Search in a window around the account number
                acc_pos = ocr_text.find(acc)
                search_window = ocr_text[max(0, acc_pos - 200):min(len(ocr_text), acc_pos + 200)]
                ifsc_match = re.search(r'([A-Z]{4}0[A-Z0-9]{6})', search_window)
                if not ifsc_match:
                    # Try alternative IFSC patterns
                    ifsc_match = re.search(r'IFSC[:\s]+([A-Z]{4}0[A-Z0-9]{6})', search_window, re.IGNORECASE)
                if not ifsc_match:
                    # Fallback to full text search
                    ifsc_match = re.search(r'([A-Z]{4}0[A-Z0-9]{6})', ocr_text)
                ifsc = ifsc_match.group(1) if ifsc_match else "Empty"
                
                refined_name = await ProductionExtractor.refine_name_with_llm(name)
                
                # Get client name and account, with fallback to regex extraction
                client_name = client_name_extracted if client_name_extracted != "Empty" else "Empty"
                client_acc = client_acc_match.group(1) if client_acc_match else "Empty"
                
                line_items.append({
                    "Transaction_Serial_No": int(sr),
                    "Payment_type": ProductionExtractor.get_payment_type(ifsc, clean_amt),
                    "Client_Name": client_name,
                    "Client_account_No": client_acc,
                    "Beneficiary_Name": refined_name,
                    "Beneficiry_Account_No": acc,
                    "IFSC_Code": ifsc,
                    "Remittance_Amount": "{:.2f}".format(clean_amt)
                })
        
        # --- FALLBACK: LETTER MODE ---
        # HANDLES: PATTERN 1 (one client, one beneficiary in narrative/letter format)
        if not multi_client_matches and not sr_no_matches and not table_matches and not matches:
             letter_items = ProductionExtractor.extract_letter_structure(ocr_text)
             if letter_items:
                 # Populate client details from header extraction
                 client_name = client_name_extracted if client_name_extracted != "Empty" else "Empty"
                 client_acc = client_acc_match.group(1) if client_acc_match else "Empty"
                 
                 for item in letter_items:
                     # Update client details if they're empty
                     if item.get("Client_Name") == "Empty" and client_name != "Empty":
                         item["Client_Name"] = client_name
                     if item.get("Client_account_No") == "Empty" and client_acc != "Empty":
                         item["Client_account_No"] = client_acc
                     
                     line_items.append(item)
                     calculated_sum += float(item['Remittance_Amount'])

        # --- FALLBACK: LLM MODE ---
        # Also trigger if we have header amount but no line items
        # BUT: Skip LLM if Pattern 5 indicators are present (Pattern 5 should handle it, even if processing failed)
        skip_llm_for_pattern5 = (has_name_and_ac_no and not has_account_no_and_name) or multi_client_table_header_match or len(multi_client_matches) > 0
        if (calculated_sum == 0 or len(line_items) == 0 or (anchor_total > 0 and len(line_items) == 0)) and not skip_llm_for_pattern5:
            logger.info("Regex extraction failed or no line items found. Attempting LLM Fallback...")
            llm_data = await ProductionExtractor.extract_with_llm_fallback(ocr_text)
            logger.info(f"LLM Raw Data: {json.dumps(llm_data)}")

            if llm_data:
                model_called = "kotak_extractor"
                try:
                    logger.info(f"[v2] Checking LLM Data Type: {type(llm_data)}")

                    if isinstance(llm_data, dict):
                        logger.info(f"[v2] LLM Keys: {list(llm_data.keys())}")

                        llm_client_name = llm_data.get("Client_Name", "")
                        llm_client_acc = llm_data.get("Client_account_No", "")

                        if (not llm_client_name or llm_client_name == "Empty" or llm_client_name == "<Empty>") and client_name_extracted != "Empty":
                            llm_client_name = client_name_extracted
                        if (not llm_client_acc or llm_client_acc == "Empty" or llm_client_acc == "<Empty>") and client_acc_match:
                            llm_client_acc = client_acc_match.group(1)

                        if "Line_Items" in llm_data and isinstance(llm_data["Line_Items"], list):
                            logger.info(f"[v2] Found Line_Items array with {len(llm_data['Line_Items'])} items")
                            for idx, item in enumerate(llm_data["Line_Items"]):
                                if isinstance(item, dict):
                                    ifsc_from_text = item.get("IFSC_Code", "Empty")
                                    if ifsc_from_text == "Empty" or not ifsc_from_text or ifsc_from_text == "<Empty>":
                                        ben_acc = item.get("Beneficiry_Account_No", "")
                                        if ben_acc and ben_acc != "Empty":
                                            acc_pos = ocr_text.find(ben_acc)
                                            if acc_pos >= 0:
                                                search_window = ocr_text[max(0, acc_pos - 200):min(len(ocr_text), acc_pos + 200)]
                                                ifsc_match = re.search(r'([A-Z]{4}[0O][A-Z0-9]{6})', search_window)
                                                if not ifsc_match:
                                                    ifsc_match = re.search(r'IFSC[:\s]+([A-Z]{4}[0O][A-Z0-9]{6})', search_window, re.IGNORECASE)
                                                if ifsc_match:
                                                    ifsc_from_text = ifsc_match.group(1).upper().replace('O', '0')

                                    if ifsc_from_text == "Empty" or not ifsc_from_text:
                                        ifsc_match = re.search(r'([A-Z]{4}[0O][A-Z0-9]{6})', ocr_text)
                                        if not ifsc_match:
                                            ifsc_match = re.search(r'IFSC[:\s]+([A-Z]{4}[0O][A-Z0-9]{6})', ocr_text, re.IGNORECASE)
                                        if ifsc_match:
                                            ifsc_from_text = ifsc_match.group(1).upper().replace('O', '0')

                                    ifsc_code = ifsc_from_text if ifsc_from_text and ifsc_from_text != "<Empty>" else "Empty"
                                    ifsc_clean = ifsc_code.upper().replace('O', '0') if ifsc_code != "Empty" else "Empty"

                                    remittance_amt = item.get("Remittance_Amount", "0")
                                    clean_amt = ProductionExtractor.clean_numeric(remittance_amt)

                                    if clean_amt > 0:
                                        calculated_sum += clean_amt

                                        item_client_name = item.get("Client_Name", "")
                                        item_client_acc = item.get("Client_account_No", "")

                                        if not item_client_name or item_client_name == "Empty" or item_client_name == "<Empty>":
                                            item_client_name = llm_client_name if llm_client_name else "Empty"
                                        if not item_client_acc or item_client_acc == "Empty" or item_client_acc == "<Empty>":
                                            item_client_acc = llm_client_acc if llm_client_acc else "Empty"

                                        payment_type = ProductionExtractor.get_payment_type(ifsc_clean, clean_amt)
                                        logger.info(f"[PAYMENT TYPE] IFSC: {ifsc_clean}, Amount: {clean_amt}, Payment Type: {payment_type}")

                                        new_item = {
                                            "Transaction_Serial_No": item.get("Transaction_Serial_No", idx + 1),
                                            "Payment_type": payment_type,
                                            "Client_Name": item_client_name,
                                            "Client_account_No": item_client_acc,
                                            "Beneficiary_Name": item.get("Beneficiary_Name", "Empty"),
                                            "Beneficiry_Account_No": item.get("Beneficiry_Account_No", "Empty"),
                                            "IFSC_Code": ifsc_clean,
                                            "Remittance_Amount": "{:.2f}".format(clean_amt)
                                        }
                                        logger.info(f"[v2] Appending Line Item: {new_item}")
                                        line_items.append(new_item)
                                    else:
                                        logger.error("[v2] LLM returned 0 amount, skipping line item creation.")
                        else:
                            logger.error(f"[v2] LLM Data is not a dict: {type(llm_data)}")
                except Exception as e:
                    logger.error(f"[v2] Parsing LLM response failed: {e}")
                    import traceback
                    logger.error(traceback.format_exc())

        # --- FINAL FALLBACK: Create line item from header amount if still empty ---
        # Also check if LLM provided amount but no line items
        llm_amount = 0.0
        if 'llm_data' in locals() and llm_data:
            llm_total_str = str(llm_data.get("Total_Remittance_Amount", "0"))
            llm_amount = ProductionExtractor.clean_numeric(llm_total_str)
        
        if len(line_items) == 0 and (anchor_total > 0 or calculated_sum > 0 or llm_amount > 0):
            logger.info("[FINAL FALLBACK] Creating line item from header amount")
            # Use anchor_total if available, otherwise calculated_sum, otherwise llm_amount
            final_amount = anchor_total if anchor_total > 0 else (calculated_sum if calculated_sum > 0 else llm_amount)
            
            # Try to extract beneficiary details from text
            ben_name = "Empty"
            ben_acc = "Empty"
            ifsc_code = "Empty"
            
            # Extract beneficiary account and name
            ben_pattern = re.compile(r'to\s+A/c\s+(?:no\.?)?[\s:]*(\d{9,18})\s+in\s+the\s+name\s+of\s+([A-Z\s\.\-\&]+(?:LTD|LIMITED|PVT|PRIVATE|COMPANY)?)', re.IGNORECASE | re.DOTALL)
            ben_match = ben_pattern.search(ocr_text)
            if ben_match:
                ben_acc = ben_match.group(1)
                ben_name = ben_match.group(2).strip().replace('\n', ' ')
            
            # Extract IFSC
            ifsc_match = re.search(r'([A-Z]{4}0[A-Z0-9]{6})', ocr_text)
            if not ifsc_match:
                ifsc_match = re.search(r'IFSC[:\s]+([A-Z]{4}0[A-Z0-9]{6})', ocr_text, re.IGNORECASE)
            if ifsc_match:
                ifsc_code = ifsc_match.group(1)
            
            # Get client details
            client_name = client_name_extracted if client_name_extracted != "Empty" else "Empty"
            client_acc = client_acc_match.group(1) if client_acc_match else "Empty"
            
            # Try to get from LLM data if available
            if 'llm_data' in locals() and llm_data:
                if ben_name == "Empty":
                    ben_name = llm_data.get("Beneficiary_Name", "Empty")
                if ben_acc == "Empty":
                    ben_acc = llm_data.get("Beneficiry_Account_No", "Empty")
                if client_name == "Empty":
                    client_name = llm_data.get("Client_Name", "Empty")
                if client_acc == "Empty":
                    client_acc = llm_data.get("Client_account_No", "Empty")
            
            line_items.append({
                "Transaction_Serial_No": 1,
                "Payment_type": ProductionExtractor.get_payment_type(ifsc_code, final_amount),
                "Client_Name": client_name,
                "Client_account_No": client_acc,
                "Beneficiary_Name": ben_name,
                "Beneficiry_Account_No": ben_acc,
                "IFSC_Code": ifsc_code,
                "Remittance_Amount": "{:.2f}".format(final_amount)
            })
            calculated_sum = final_amount
            logger.info(f"[FINAL FALLBACK] Created line item with amount: {final_amount}")
        
        # 4. CHECKSUM GATE (Hard Validation)
        verdict = "ACCEPTED"
        if anchor_total > 0 and abs(calculated_sum - anchor_total) > 0.01:
            verdict = "REJECTED"
            logger.error(f"CHECKSUM FAIL: Anchor {anchor_total} vs Calculated {calculated_sum}")
            
        final_letter_date = req_date_match.group(1) if req_date_match else "<Empty>"
        # Normalize date format to DD.MM.YYYY
        if final_letter_date != "<Empty>" and final_letter_date:
            # Replace slashes and dashes with dots
            final_letter_date = re.sub(r'[/-]', '.', final_letter_date)
        if final_letter_date == "<Empty>" and calculated_sum > 0 and 'llm_data' in locals():
            final_letter_date = llm_data.get("Request_Letter_Date", "<Empty>")
            
        # --- CRITICAL: Ensure line items exist if header amount exists ---
        # Check if we have header amount from LLM but no line items
        header_amount_from_llm = 0.0
        if 'llm_data' in locals() and llm_data:
            llm_total = llm_data.get("Total_Remittance_Amount", "0")
            header_amount_from_llm = ProductionExtractor.clean_numeric(str(llm_total))
        
        # If we have a header amount (from any source) but no line items, create one
        if len(line_items) == 0:
            # Try to get amount from various sources
            final_amount = 0.0
            if anchor_total > 0:
                final_amount = anchor_total
            elif calculated_sum > 0:
                final_amount = calculated_sum
            elif header_amount_from_llm > 0:
                final_amount = header_amount_from_llm
            else:
                # Last resort: try to extract amount from text directly
                amount_patterns = [
                    r'Total\b.*?([\d,]+\.\d{2})',
                    r'amount\s+of\s+Rs\.?\s*([\d,]+(?:\.\d{1,2})?)',
                    r'Rs\.?\s*([\d,]+(?:\.\d{1,2})?)\s*(?:/-|only)',
                    r'([\d,]+\.\d{2})\s*(?:Total|Amount)',
                ]
                for pattern in amount_patterns:
                    match = re.search(pattern, ocr_text, re.IGNORECASE)
                    if match:
                        final_amount = ProductionExtractor.clean_numeric(match.group(1))
                        if final_amount > 0:
                            break
            
            if final_amount > 0:
                logger.info(f"[CRITICAL FALLBACK] Creating line item with amount: {final_amount}")
                # Extract beneficiary details
                ben_name = "Empty"
                ben_acc = "Empty"
                ifsc_code = "Empty"
                
                # Try multiple beneficiary patterns
                ben_patterns = [
                    re.compile(r'to\s+A/c\s+(?:no\.?)?[\s:]*(\d{9,18})\s+in\s+the\s+name\s+of\s+([A-Z\s\.\-\&]+(?:LTD|LIMITED|PVT|PRIVATE|COMPANY)?)', re.IGNORECASE | re.DOTALL),
                    re.compile(r'A/c\s+(?:no\.?)?[\s:]*(\d{9,18})\s+in\s+the\s+name\s+of\s+([A-Z\s\.\-\&]+(?:LTD|LIMITED|PVT|PRIVATE|COMPANY)?)', re.IGNORECASE | re.DOTALL),
                    re.compile(r'account\s+(?:no\.?)?[\s:]*(\d{9,18})\s+(?:in\s+the\s+name\s+of|belonging\s+to)\s+([A-Z\s\.\-\&]+(?:LTD|LIMITED|PVT|PRIVATE|COMPANY)?)', re.IGNORECASE | re.DOTALL),
                ]
                
                for pattern in ben_patterns:
                    ben_match = pattern.search(ocr_text)
                    if ben_match:
                        ben_acc = ben_match.group(1)
                        ben_name = ben_match.group(2).strip().replace('\n', ' ')
                        break
                
                # Extract IFSC
                ifsc_match = re.search(r'([A-Z]{4}0[A-Z0-9]{6})', ocr_text)
                if not ifsc_match:
                    ifsc_match = re.search(r'IFSC[:\s]+([A-Z]{4}0[A-Z0-9]{6})', ocr_text, re.IGNORECASE)
                if ifsc_match:
                    ifsc_code = ifsc_match.group(1)
                
                # Get client details
                client_name = client_name_match.group(1).strip() if client_name_match else "Empty"
                client_acc = client_acc_match.group(1) if client_acc_match else "Empty"
                
                # Try to get from LLM data if available
                if 'llm_data' in locals() and llm_data:
                    if ben_name == "Empty":
                        ben_name = llm_data.get("Beneficiary_Name", "Empty")
                    if ben_acc == "Empty":
                        ben_acc = llm_data.get("Beneficiry_Account_No", "Empty")
                    if client_name == "Empty":
                        client_name = llm_data.get("Client_Name", "Empty")
                    if client_acc == "Empty":
                        client_acc = llm_data.get("Client_account_No", "Empty")
                
                line_items.append({
                    "Transaction_Serial_No": 1,
                    "Payment_type": ProductionExtractor.get_payment_type(ifsc_code, final_amount),
                    "Client_Name": client_name,
                    "Client_account_No": client_acc,
                    "Beneficiary_Name": ben_name,
                    "Beneficiry_Account_No": ben_acc,
                    "IFSC_Code": ifsc_code,
                    "Remittance_Amount": "{:.2f}".format(final_amount)
                })
                calculated_sum = final_amount
                logger.info(f"[CRITICAL FALLBACK] Created line item with amount: {final_amount}")

        # --- ABSOLUTE FINAL CHECK: If we have amount but no line items, create one ---
        if len(line_items) == 0 and calculated_sum > 0:
            logger.error("[ABSOLUTE FINAL CHECK] Line items still empty with calculated_sum > 0, creating default line item")
            line_items.append({
                "Transaction_Serial_No": 1,
                "Payment_type": ProductionExtractor.get_payment_type("Empty", calculated_sum),
                "Client_Name": client_name_extracted if client_name_extracted != "Empty" else "Empty",
                "Client_account_No": client_acc_match.group(1) if client_acc_match else "Empty",
                "Beneficiary_Name": "Empty",
                "Beneficiry_Account_No": "Empty",
                "IFSC_Code": "Empty",
                "Remittance_Amount": "{:.2f}".format(calculated_sum)
            })
        
        # If still empty but we have LLM data, try one more time
        if len(line_items) == 0 and 'llm_data' in locals() and llm_data:
            llm_total_str = str(llm_data.get("Total_Remittance_Amount", "0"))
            llm_amount = ProductionExtractor.clean_numeric(llm_total_str)
            if llm_amount > 0:
                logger.error("[ABSOLUTE FINAL CHECK] Using LLM amount to create line item")
                calculated_sum = llm_amount
                line_items.append({
                    "Transaction_Serial_No": 1,
                    "Payment_type": llm_data.get("Payment_type", ProductionExtractor.get_payment_type("Empty", llm_amount)),
                    "Client_Name": llm_data.get("Client_Name", client_name_match.group(1).strip() if client_name_match else "Empty"),
                    "Client_account_No": llm_data.get("Client_account_No", client_acc_match.group(1) if client_acc_match else "Empty"),
                    "Beneficiary_Name": llm_data.get("Beneficiary_Name", "Empty"),
                    "Beneficiry_Account_No": llm_data.get("Beneficiry_Account_No", "Empty"),
                    "IFSC_Code": llm_data.get("IFSC_Code", "Empty"),
                    "Remittance_Amount": "{:.2f}".format(llm_amount)
                })

        # --- LAST RESORT: If header amount exists but no line items, extract from header amount directly ---
        # ALWAYS run this check if line_items is empty, regardless of calculated_sum
        logger.info(f"[DEBUG] Before last resort: line_items count={len(line_items)}, calculated_sum={calculated_sum}, anchor_total={anchor_total}")
        
        if len(line_items) == 0:
            logger.error("[LAST RESORT] Line items is EMPTY - forcing extraction")
            # Try to extract amount from various patterns in the text
            amount_patterns = [
                (r'Total\b.*?([\d,]+\.\d{2})', 'Total pattern'),
                (r'amount\s+of\s+Rs\.?\s*([\d,]+(?:\.\d{1,2})?)', 'amount of Rs pattern'),
                (r'Rs\.?\s*([\d,]+(?:\.\d{1,2})?)\s*(?:/-|only)', 'Rs pattern'),
                (r'([\d,]+\.\d{2})\s*(?:Total|Amount)', 'amount with Total'),
                (r'(\d{1,3}(?:,\d{2,3})*(?:\.\d{2})?)', 'comma-separated number'),
            ]
            
            extracted_amount = 0.0
            for pattern, desc in amount_patterns:
                matches = re.findall(pattern, ocr_text, re.IGNORECASE)
                for match in matches:
                    if isinstance(match, tuple):
                        match = match[0] if match else ""
                    amt = ProductionExtractor.clean_numeric(str(match))
                    if amt > extracted_amount:  # Take the largest amount found
                        extracted_amount = amt
            
            # Use the maximum of calculated_sum, anchor_total, llm_amount, or extracted_amount
            final_header_amount = max(calculated_sum, anchor_total, extracted_amount)
            if 'llm_data' in locals() and llm_data:
                llm_total_str = str(llm_data.get("Total_Remittance_Amount", "0"))
                llm_amount = ProductionExtractor.clean_numeric(llm_total_str)
                final_header_amount = max(final_header_amount, llm_amount)
            
            if final_header_amount > 0:
                logger.error(f"[LAST RESORT] Creating line item with extracted amount: {final_header_amount}")
                calculated_sum = final_header_amount
                
                # Extract all possible details
                ben_name = "Empty"
                ben_acc = "Empty"
                ifsc_code = "Empty"
                
                # Try beneficiary patterns
                ben_patterns = [
                    re.compile(r'to\s+A/c\s+(?:no\.?)?[\s:]*(\d{9,18})\s+in\s+the\s+name\s+of\s+([A-Z\s\.\-\&]+(?:LTD|LIMITED|PVT|PRIVATE|COMPANY)?)', re.IGNORECASE | re.DOTALL),
                    re.compile(r'A/c\s+(?:no\.?)?[\s:]*(\d{9,18})\s+in\s+the\s+name\s+of\s+([A-Z\s\.\-\&]+(?:LTD|LIMITED|PVT|PRIVATE|COMPANY)?)', re.IGNORECASE | re.DOTALL),
                ]
                
                for pattern in ben_patterns:
                    ben_match = pattern.search(ocr_text)
                    if ben_match:
                        ben_acc = ben_match.group(1)
                        ben_name = ben_match.group(2).strip().replace('\n', ' ')
                        break
                
                # Extract IFSC
                ifsc_match = re.search(r'([A-Z]{4}0[A-Z0-9]{6})', ocr_text)
                if ifsc_match:
                    ifsc_code = ifsc_match.group(1)
                
                # Get client details
                client_name = client_name_match.group(1).strip() if client_name_match else "Empty"
                client_acc = client_acc_match.group(1) if client_acc_match else "Empty"
                
                # Try LLM data
                if 'llm_data' in locals() and llm_data:
                    if ben_name == "Empty":
                        ben_name = llm_data.get("Beneficiary_Name", "Empty")
                    if ben_acc == "Empty":
                        ben_acc = llm_data.get("Beneficiry_Account_No", "Empty")
                    if client_name == "Empty":
                        client_name = llm_data.get("Client_Name", "Empty")
                    if client_acc == "Empty":
                        client_acc = llm_data.get("Client_account_No", "Empty")
                    if ifsc_code == "Empty":
                        ifsc_code = llm_data.get("IFSC_Code", "Empty")
                
                line_items.append({
                    "Transaction_Serial_No": 1,
                    "Payment_type": ProductionExtractor.get_payment_type(ifsc_code, final_header_amount),
                    "Client_Name": client_name,
                    "Client_account_No": client_acc,
                    "Beneficiary_Name": ben_name,
                    "Beneficiry_Account_No": ben_acc,
                    "IFSC_Code": ifsc_code,
                    "Remittance_Amount": "{:.2f}".format(final_header_amount)
                })

        # Always use our own calculation for amount in words (Indian numbering system)
        # Don't trust LLM as it may use Western numbering
        final_amt_words = ProductionExtractor.number_to_words(calculated_sum)

        # --- FINAL VALIDATION: Ensure line items exist if amount exists ---
        # This is the ABSOLUTE last check - if we have ANY amount and no line items, create one
        if len(line_items) == 0:
            # Try to get amount from any source
            final_check_amount = calculated_sum
            if final_check_amount == 0:
                final_check_amount = anchor_total
            if final_check_amount == 0 and 'llm_data' in locals() and llm_data:
                llm_total_str = str(llm_data.get("Total_Remittance_Amount", "0"))
                final_check_amount = ProductionExtractor.clean_numeric(llm_total_str)
            
            # If we still have no amount, try to extract from text one final time
            if final_check_amount == 0:
                total_match = re.search(r'Total\b.*?([\d,]+\.\d{2})', ocr_text, re.IGNORECASE)
                if total_match:
                    final_check_amount = ProductionExtractor.clean_numeric(total_match.group(1))
            
            if final_check_amount > 0:
                logger.error(f"[FINAL VALIDATION] Force creating line item with amount: {final_check_amount}")
                calculated_sum = final_check_amount
                line_items.append({
                    "Transaction_Serial_No": 1,
                    "Payment_type": ProductionExtractor.get_payment_type("Empty", final_check_amount),
                    "Client_Name": client_name_extracted if client_name_extracted != "Empty" else "Empty",
                    "Client_account_No": client_acc_match.group(1) if client_acc_match else "Empty",
                    "Beneficiary_Name": "Empty",
                    "Beneficiry_Account_No": "Empty",
                    "IFSC_Code": "Empty",
                    "Remittance_Amount": "{:.2f}".format(final_check_amount)
                })
            else:
                logger.error("[FINAL VALIDATION] No amount found anywhere - line items will be empty")

        # Build the response
        response_data = {
            "Header": {
                "Instrument_Date": "<Empty>",
                "Instrument_Number": "<Empty>",
                "Purpose_Code": "CASH",
                "Total_Remittance_Amount": "{:.2f}".format(calculated_sum),
                "Remittance_Amount_in_Words": final_amt_words,
                "Request_Letter_Date": final_letter_date
            },
            "Line_Items": line_items,
            "Model_Called": model_called
        }
        
        # --- ABSOLUTE FINAL CHECK: If header has amount but line items empty, create one ---
        try:
            header_amount_str = response_data["Header"]["Total_Remittance_Amount"]
            header_amount = float(header_amount_str) if header_amount_str else 0.0
            line_items_count = len(response_data.get("Line_Items", []))
            
            logger.info(f"[ABSOLUTE FINAL] Checking: header_amount={header_amount}, line_items_count={line_items_count}")
            
            if header_amount > 0 and line_items_count == 0:
                logger.error(f"[ABSOLUTE FINAL] Header amount {header_amount} exists but Line_Items empty - FORCING creation")
                new_line_item = {
                    "Transaction_Serial_No": 1,
                    "Payment_type": ProductionExtractor.get_payment_type("Empty", header_amount),
                    "Client_Name": "Empty",
                    "Client_account_No": "Empty",
                    "Beneficiary_Name": "Empty",
                    "Beneficiry_Account_No": "Empty",
                    "IFSC_Code": "Empty",
                    "Remittance_Amount": "{:.2f}".format(header_amount)
                }
                response_data["Line_Items"].append(new_line_item)
                logger.error(f"[ABSOLUTE FINAL] Created line item. Count now: {len(response_data['Line_Items'])}")
                logger.error(f"[ABSOLUTE FINAL] Line item data: {new_line_item}")
            else:
                logger.info(f"[ABSOLUTE FINAL] No action needed: header_amount={header_amount}, line_items_count={line_items_count}")
        except Exception as e:
            logger.error(f"[ABSOLUTE FINAL] Exception in final check: {e}")
            import traceback
            logger.error(traceback.format_exc())
            # Still try to create a line item if we have calculated_sum
            if calculated_sum > 0:
                logger.error(f"[ABSOLUTE FINAL] Exception fallback: Creating line item with calculated_sum={calculated_sum}")
                response_data["Line_Items"] = [{
                    "Transaction_Serial_No": 1,
                    "Payment_type": ProductionExtractor.get_payment_type("Empty", calculated_sum),
                    "Client_Name": "Empty",
                    "Client_account_No": "Empty",
                    "Beneficiary_Name": "Empty",
                    "Beneficiry_Account_No": "Empty",
                    "IFSC_Code": "Empty",
                    "Remittance_Amount": "{:.2f}".format(calculated_sum)
                }]
        
        # Calculate execution time
        end_time = time.time()
        execution_time = end_time - start_time
        
        logger.info(f"[ABSOLUTE FINAL] Final response - Line_Items count: {len(response_data.get('Line_Items', []))}")
        logger.info(f"[EXECUTION TIME] Total time: {execution_time:.4f} seconds")
        
        # Add execution time to response
        response_data["Execution_Time"] = round(execution_time, 4)
        
        return response_data

# --- API ENDPOINT ---
@app.post("/api/process")
async def process_ocr(payload: dict):
    ocr_text = payload.get("ocr_text", "")
    if not ocr_text:
        raise HTTPException(status_code=400, detail="No OCR text provided")
    
    result = await ProductionExtractor.extract_all(ocr_text)
    
    # --- ENDPOINT LEVEL CHECK: Ensure line items exist if header amount exists ---
    try:
        header_amount_str = result.get("Header", {}).get("Total_Remittance_Amount", "0.00")
        header_amount = float(header_amount_str) if header_amount_str else 0.0
        line_items = result.get("Line_Items", [])
        line_items_count = len(line_items) if isinstance(line_items, list) else 0
        
        logger.info(f"[ENDPOINT CHECK] header_amount={header_amount}, line_items_count={line_items_count}")
        
        if header_amount > 0 and line_items_count == 0:
            logger.error(f"[ENDPOINT CHECK] Header amount {header_amount} but Line_Items empty - FORCING creation")
            # Extract basic info from result if available
            new_line_item = {
                "Transaction_Serial_No": 1,
                "Payment_type": ProductionExtractor.get_payment_type("Empty", header_amount),
                "Client_Name": "Empty",
                "Client_account_No": "Empty",
                "Beneficiary_Name": "Empty",
                "Beneficiry_Account_No": "Empty",
                "IFSC_Code": "Empty",
                "Remittance_Amount": "{:.2f}".format(header_amount)
            }
            result["Line_Items"] = [new_line_item]
            logger.error(f"[ENDPOINT CHECK] Created line item. Count now: {len(result['Line_Items'])}")
            logger.error(f"[ENDPOINT CHECK] Line item: {new_line_item}")
        else:
            logger.info(f"[ENDPOINT CHECK] No action needed")
    except Exception as e:
        logger.error(f"[ENDPOINT CHECK] Exception: {e}")
        import traceback
        logger.error(traceback.format_exc())
        # Force create if we can
        if "Header" in result:
            header_amt_str = result["Header"].get("Total_Remittance_Amount", "0.00")
            try:
                header_amt = float(header_amt_str)
                if header_amt > 0:
                    result["Line_Items"] = [{
                        "Transaction_Serial_No": 1,
                        "Payment_type": ProductionExtractor.get_payment_type("Empty", header_amt),
                        "Client_Name": "Empty",
                        "Client_account_No": "Empty",
                        "Beneficiary_Name": "Empty",
                        "Beneficiry_Account_No": "Empty",
                        "IFSC_Code": "Empty",
                        "Remittance_Amount": "{:.2f}".format(header_amt)
                    }]
            except:
                pass
    
    logger.info(f"[ENDPOINT CHECK] Final result - Line_Items count: {len(result.get('Line_Items', []))}")
    
    # --- VALIDATE LINE ITEMS BEFORE RETURNING ---
    line_items_final = result.get("Line_Items", [])
    if line_items_final:
        logger.info(f"[VALIDATION] Validating {len(line_items_final)} line items")
        validated_items = []
        for idx, item in enumerate(line_items_final):
            try:
                # Ensure all required fields exist
                validated_item = {
                    "Transaction_Serial_No": int(item.get("Transaction_Serial_No", idx + 1)),
                    "Payment_type": str(item.get("Payment_type", "NEFT")),
                    "Client_Name": str(item.get("Client_Name", "Empty")),
                    "Client_account_No": str(item.get("Client_account_No", "Empty")),
                    "Beneficiary_Name": str(item.get("Beneficiary_Name", "Empty")),
                    "Beneficiry_Account_No": str(item.get("Beneficiry_Account_No", "Empty")),
                    "IFSC_Code": str(item.get("IFSC_Code", "Empty")),
                    "Remittance_Amount": str(item.get("Remittance_Amount", "0.00"))
                }
                validated_items.append(validated_item)
                logger.info(f"[VALIDATION] Item {idx+1} validated: {validated_item}")
            except Exception as e:
                logger.error(f"[VALIDATION] Error validating item {idx+1}: {e}")
                logger.error(f"[VALIDATION] Item data: {item}")
        
        result["Line_Items"] = validated_items
        logger.info(f"[VALIDATION] Final validated Line_Items count: {len(validated_items)}")
    else:
        logger.error("[VALIDATION] Line_Items is empty after all checks!")
        # Last resort - create from header
        header_amt = float(result.get("Header", {}).get("Total_Remittance_Amount", "0.00"))
        if header_amt > 0:
            logger.error(f"[VALIDATION] Creating line item from header amount: {header_amt}")
            result["Line_Items"] = [{
                "Transaction_Serial_No": 1,
                "Payment_type": ProductionExtractor.get_payment_type("Empty", header_amt),
                "Client_Name": "Empty",
                "Client_account_No": "Empty",
                "Beneficiary_Name": "Empty",
                "Beneficiry_Account_No": "Empty",
                "IFSC_Code": "Empty",
                "Remittance_Amount": "{:.2f}".format(header_amt)
            }]
    
    # Log final structure
    logger.info(f"[FINAL] Returning result with Line_Items count: {len(result.get('Line_Items', []))}")
    logger.info(f"[FINAL] Line_Items structure: {result.get('Line_Items', [])}")
    
    # Ensure Line_Items exists and is a list
    if "Line_Items" not in result:
        result["Line_Items"] = []
    if not isinstance(result["Line_Items"], list):
        result["Line_Items"] = list(result["Line_Items"]) if result["Line_Items"] else []
    
    # Validate with Pydantic and catch any errors
    try:
        validated_output = FinalOutput(**result)
        logger.info(f"[FINAL] Pydantic validation passed. Line_Items count: {len(validated_output.Line_Items)}")
        # Log each line item to verify they're valid
        for idx, item in enumerate(validated_output.Line_Items):
            logger.info(f"[FINAL] Line_Item {idx+1}: {item.model_dump()}")
        
        # Return the Pydantic model directly - FastAPI will serialize it correctly
        logger.info(f"[FINAL] Returning Pydantic model with {len(validated_output.Line_Items)} line items")
        # Also log the serialized version to verify
        serialized = validated_output.model_dump(mode='json')
        logger.info(f"[FINAL] Serialized version Line_Items count: {len(serialized.get('Line_Items', []))}")
        logger.info(f"[FINAL] Serialized Line_Items: {json.dumps(serialized.get('Line_Items', []))}")
        
        # Use jsonable_encoder to ensure proper serialization
        encoded = jsonable_encoder(validated_output)
        logger.info(f"[FINAL] Encoded Line_Items count: {len(encoded.get('Line_Items', []))}")
        logger.info(f"[FINAL] Encoded Line_Items: {json.dumps(encoded.get('Line_Items', []))}")
        
        # Double-check Line_Items exists and is a list
        if "Line_Items" not in encoded:
            logger.error("[FINAL] Line_Items missing from encoded!")
            encoded["Line_Items"] = [item.model_dump() for item in validated_output.Line_Items]
        elif not isinstance(encoded["Line_Items"], list):
            logger.error(f"[FINAL] Line_Items is not a list! Type: {type(encoded['Line_Items'])}")
            encoded["Line_Items"] = [item.model_dump() for item in validated_output.Line_Items]
        
        # Log the full response before returning
        logger.info(f"[FINAL] Final encoded - Line_Items count: {len(encoded.get('Line_Items', []))}")
        logger.info(f"[FINAL] Full encoded response: {json.dumps(encoded, indent=2)}")
        
        # CRITICAL: Ensure Line_Items is definitely a list before returning
        if "Line_Items" not in encoded:
            logger.error("[FINAL] CRITICAL: Line_Items missing from encoded dict!")
            encoded["Line_Items"] = [item.model_dump() for item in validated_output.Line_Items]
        elif not isinstance(encoded["Line_Items"], list):
            logger.error(f"[FINAL] CRITICAL: Line_Items is not a list! Type: {type(encoded['Line_Items'])}")
            encoded["Line_Items"] = [item.model_dump() for item in validated_output.Line_Items]
        elif len(encoded["Line_Items"]) == 0:
            logger.error("[FINAL] CRITICAL: Line_Items is empty list!")
            encoded["Line_Items"] = [item.model_dump() for item in validated_output.Line_Items]
        
        # Final verification
        logger.info(f"[FINAL] VERIFICATION - Line_Items count before return: {len(encoded.get('Line_Items', []))}")
        logger.info(f"[FINAL] VERIFICATION - Line_Items content: {json.dumps(encoded.get('Line_Items', []))}")
        
        # CRITICAL: Ensure Line_Items is definitely present and is a list
        if "Line_Items" not in encoded or not isinstance(encoded["Line_Items"], list) or len(encoded["Line_Items"]) == 0:
            logger.error("[FINAL] CRITICAL: Line_Items issue detected, rebuilding from validated_output")
            encoded["Line_Items"] = [item.model_dump() for item in validated_output.Line_Items]
            logger.info(f"[FINAL] Rebuilt Line_Items count: {len(encoded['Line_Items'])}")
        
        # Return as JSONResponse with explicit content
        logger.info(f"[FINAL] Returning JSONResponse with {len(encoded.get('Line_Items', []))} line items")
        # Log the actual JSON that will be sent
        response_json_str = json.dumps(encoded, ensure_ascii=False, indent=2)
        logger.info(f"[FINAL] JSON Response Body:\n{response_json_str}")
        return JSONResponse(content=encoded)
    except Exception as e:
        logger.error(f"[FINAL] Pydantic validation failed: {e}")
        logger.error(f"[FINAL] Result structure: {result}")
        import traceback
        logger.error(traceback.format_exc())
        # Ensure Line_Items is a list
        if "Line_Items" not in result or not isinstance(result["Line_Items"], list):
            result["Line_Items"] = []
        # Try to create FinalOutput without validation errors
        try:
            # Manually validate each line item
            validated_line_items = []
            for item in result.get("Line_Items", []):
                try:
                    validated_line_items.append(LineItem(**item))
                except Exception as item_err:
                    logger.error(f"[FINAL] Line item validation failed: {item_err}")
                    logger.error(f"[FINAL] Item data: {item}")
            result["Line_Items"] = [item.model_dump() for item in validated_line_items]
            return FinalOutput(**result)
        except:
            # Last resort - return raw dict
            return result

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
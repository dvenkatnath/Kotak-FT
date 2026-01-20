import re

text = """--- Page 1 ---
_COWTOWN INFOTECH SERVICES PRIVATE LIMITED

(Formerly known as Cowtown Land Development Private Limited)
Lodha Excelus, N.M Joshi Marg, Mahalaxmi, Mumbai 400 01 1 India

Date: 30.11.2018

To,

The Manager,

Kotak Mahindra Bank,
Nariman Point,
Mumbai — 400021.

Dear Sir,

Ref : Current A/c No : 0911603888

We Hereby request you to transfer an amount of Rs 10,00,00,000/- (Rupees Ten Crores
Only) From our above to A/c no.09582560006821 in the name of SHREENIWAS COTTON
MILLS LTD

Thanking You,

Your's Truly,
"""

print("--- Testing Letter Format Regex ---")

# 1. Amount Extraction
# Matches: "amount of Rs 10,00,00,000" or "10,00,00,000/-"
amount_pattern = re.compile(r'amount\s+of\s+Rs\.?\s*([\d,]+(?:\.\d{1,2})?)', re.IGNORECASE)
amount_match = amount_pattern.search(text)
print(f"Amount Match: {amount_match.group(1) if amount_match else 'None'}")

# 2. Beneficiary Account & Name Extraction
# Pattern: "to A/c no.09582560006821 in the name of SHREENIWAS COTTON MILLS LTD"
# Note: Name is greedy at the end until newline or end of sentence
beneficiary_pattern = re.compile(r'to\s+A/c\s+(?:no\.?)?[\s:]*(\d+)\s+in\s+the\s+name\s+of\s+([A-Z\s\.]+(?:LTD|LIMITED|PVT|PRIVATE)?)', re.IGNORECASE | re.DOTALL)
ben_match = beneficiary_pattern.search(text)

if ben_match:
    print(f"Ben Account: {ben_match.group(1)}")
    print(f"Ben Name: {ben_match.group(2).strip()}")
else:
    print("Beneficiary Match: None")

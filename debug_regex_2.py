import re

text_with_decimals = "1 John Doe 1234567890 5000.00"
text_no_decimals = "2 Jane Doe 0987654321 5000"
text_commas = "3 Bob Smith 1122334455 1,500.50"

# Current Regex (with IGNORECASE)
pattern = re.compile(r'(\d+)\s+([A-Z\s\.]+?)\s+(\d{9,16})\s+([\d,]+\.\d{2})', re.IGNORECASE)

print(f"--- Testing Current Regex ---")
print(f"With Decimals: {pattern.findall(text_with_decimals)}")
print(f"No Decimals:   {pattern.findall(text_no_decimals)}")
print(f"With Commas:   {pattern.findall(text_commas)}")

# Proposed Relaxed Regex
# Changed last group to ([\d,]+(?:\.\d{1,2})?) to make decimals optional
pattern_relaxed = re.compile(r'(\d+)\s+([A-Z\s\.]+?)\s+(\d{9,16})\s+([\d,]+(?:\.\d{1,2})?)', re.IGNORECASE)

print(f"\n--- Testing Relaxed Regex ---")
print(f"With Decimals: {pattern_relaxed.findall(text_with_decimals)}")
print(f"No Decimals:   {pattern_relaxed.findall(text_no_decimals)}")
print(f"With Commas:   {pattern_relaxed.findall(text_commas)}")

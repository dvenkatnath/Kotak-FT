import re

text = "1 John Doe 1234567890 5000.00"
pattern_current = re.compile(r'(\d+)\s+([A-Z\s\.]+?)\s+(\d{9,16})\s+([\d,]+\.\d{2})')
pattern_ignorecase = re.compile(r'(\d+)\s+([A-Z\s\.]+?)\s+(\d{9,16})\s+([\d,]+\.\d{2})', re.IGNORECASE)

print(f"Text: '{text}'")
print(f"Current Regex Match: {pattern_current.findall(text)}")
print(f"IgnoreCase Regex Match: {pattern_ignorecase.findall(text)}")

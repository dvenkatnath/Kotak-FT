import httpx
import asyncio
import json

text = """--- Page 1 ---
WALWHAN WIND RJ LIMITED
(Formerly known as Walwhan Wind RJ Private Limited)
(Formerly known as Welspun Energy Rajasthan Private Limited)

08/10/2018

To,

The Manager,

Kotak Mahindra Bank,
Bakhtawar Building,

229, Nariman Point,
Mumbai-400 021

Dear Sir,
Ref: Account No: 6911955507

Kindly arrange to debit our account no. 6911955507 with you and send the following payment through
NEFT/Fund Transfer.

Beneficiary Name Bank Name IFSC Code | AccountNo. | Amount |

Walwhan Renewable
Energy Limited Kotak Mahindra Bank | KKBK0001365 9411742950 31,410.00

We authorize you to make the above payment through NEFT/Fund Transfer.

Kindly do the needful and oblige.

Thanking you,

Yours faithfully,
For Walwhan Wind RJ Limited

Meee th ee

(Authorized Signatories)
"""

async def test_llm():
    payload = {
        "model": "kotak_extractor",
        "prompt": text,
        "stream": False,
        "options": {"temperature": 0.0}
    }
    print(f"Sending request to 'kotak_extractor'...")
    try:
        async with httpx.AsyncClient() as client:
            response = await client.post("http://localhost:11434/api/generate", json=payload, timeout=60.0)
            result = response.json()
            raw_response = result.get("response", "")
            print("\n--- RAW RESPONSE ---")
            print(raw_response)
            
            clean_json = raw_response.replace("```json", "").replace("```", "").strip()
            try:
                data = json.loads(clean_json)
                print("\n--- PARSED JSON ---")
                print(json.dumps(data, indent=2))
                
                # Verify keys availability
                print("\n--- KEY CHECK ---")
                keys = ["Total_Remittance_Amount", "Client_Name", "Client_account_No", "Beneficiary_Name", "Beneficiry_Account_No"]
                for k in keys:
                    print(f"{k}: {data.get(k, 'MISSING')}")
                    
            except Exception as e:
                print(f"\nJSON Parsing Failed: {e}")
                
    except Exception as e:
        print(f"Request failed: {e}")

if __name__ == "__main__":
    asyncio.run(test_llm())

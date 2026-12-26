"""What not to do. Kept so the simulator has something to fail.

This handler parses every Message as JSON. The SNS handshake's Message is
prose, so the handshake is logged as unparseable and acknowledged, and the
subscription stays pending.
"""

import json


def handler(event, context):
    processed = 0
    for record in event.get("Records", []):
        try:
            message = json.loads(record["Sns"]["Message"])
        except json.JSONDecodeError:
            print("unparseable message")
            continue
        print(f"would sync {message.get('customer-identifier')}")
        processed += 1
    return {"processed": processed}

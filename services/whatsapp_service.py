import os
import httpx


# =========================================
# WHATSAPP CONFIGURATION
# =========================================

WHATSAPP_ACCESS_TOKEN = os.getenv(
    "WHATSAPP_ACCESS_TOKEN"
)

WHATSAPP_PHONE_NUMBER_ID = os.getenv(
    "WHATSAPP_PHONE_NUMBER_ID"
)

WHATSAPP_API_VERSION = os.getenv(
    "WHATSAPP_API_VERSION",
    "v26.0"
)


# =========================================
# SEND WHATSAPP TEMPLATE
# =========================================

def send_whatsapp_template(
    phone_number,
    template_name,
    language_code="en_US",
    components=None,
):

    if not WHATSAPP_ACCESS_TOKEN:
        raise RuntimeError(
            "WHATSAPP_ACCESS_TOKEN is not configured."
        )

    if not WHATSAPP_PHONE_NUMBER_ID:
        raise RuntimeError(
            "WHATSAPP_PHONE_NUMBER_ID is not configured."
        )

    url = (
        f"https://graph.facebook.com/"
        f"{WHATSAPP_API_VERSION}/"
        f"{WHATSAPP_PHONE_NUMBER_ID}/messages"
    )

    payload = {
        "messaging_product": "whatsapp",
        "to": phone_number,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {
                "code": language_code
            }
        }
    }

    if components:
        payload["template"]["components"] = components

    headers = {
        "Authorization": (
            f"Bearer {WHATSAPP_ACCESS_TOKEN}"
        ),
        "Content-Type": "application/json"
    }

    with httpx.Client(timeout=20) as client:

        response = client.post(
            url,
            json=payload,
            headers=headers
        )

        if response.status_code >= 400:

            try:
                error_data = response.json()
                meta_error = error_data.get("error", {})

                error_code = meta_error.get("code")
                error_subcode = meta_error.get("error_subcode")
                error_message = meta_error.get("message")

            except (ValueError, AttributeError):

                error_code = None
                error_subcode = None
                error_message = "Unable to parse Meta error response."

            raise RuntimeError(
                f"WhatsApp API error "
                f"(HTTP {response.status_code}, "
                f"code={error_code}, "
                f"subcode={error_subcode}): "
                f"{error_message}"
            )

        return response.json()

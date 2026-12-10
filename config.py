# PRIME VPS HUB - private configuration
# Fill these values before deployment. Keep this file private.
BOT_TOKEN = "9298730710:AAGJdDjDyyq-i6imgUgo_BnUuofmis7csBg"
ADMIN_ID = 8750144020  # Your Telegram numeric user ID

BOT_NAME = "PRIME VPS HUB"
SUPPORT_USERNAME = "@HASAN_BHAI_HB"
FORCE_JOIN_CHANNEL = ""  # Example: "@your_channel"; leave "" to disable

REFERRAL_REWARD_BDT = 2
CURRENCY = "৳"
API_BASE_URL = "https://api.reseller.wabsite.top/v1"

# Add your manual payment numbers here. Admin can also manage them in /admin.
# Example: [{"method": "bKash", "number": "01XXXXXXXXX", "account_type": "Personal"}]
DEFAULT_PAYMENT_METHODS = []

# How long to poll after provider accepts a VPS create request.
VPS_POLL_INTERVAL_SECONDS = 12
VPS_POLL_MAX_ATTEMPTS = 40

# JSON storage directory. Render's temporary filesystem can lose data after
# redeploy/restart unless you attach a persistent disk.
DATA_DIR = "data"

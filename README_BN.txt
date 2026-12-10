PRIME VPS HUB — Telegram Bot Only (Render Free Web Service build)

১) ZIP Extract করে ফাইলগুলো GitHub-এর PRIVATE repository-তে upload করুন।
২) config.py-তে BOT_TOKEN এবং ADMIN_ID বসান।
৩) Render Dashboard > New > Web Service > Private GitHub repo select করুন।
৪) Runtime Python, Build Command: pip install -r requirements.txt
   Start Command: python main.py
   অথবা render.yaml ব্যবহার করে Blueprint deploy করুন।
৫) Bot-এ /start দিন। Admin account থেকে /admin > API Key সেট করুন।
৬) /admin > API Test এবং Sync Packages চালান।
৭) Payment Methods-এ bKash/Nagad/Rocket নম্বর যোগ করুন।
৮) প্রতিটি package-এর Selling Price admin-কে সেট করতে হবে।

গুরুত্বপূর্ণ:
- Bot Telegram long polling ব্যবহার করে; Telegram webhook/secret নেই।
- এই build একই process-এ /health HTTP endpoint চালায়, তাই Render Web Service হিসেবে deploy করা যাবে।
- Render Free Web Service idle থাকলে spin down/sleep করতে পারে। তাই ২৪/৭ VPS auto-delivery-এর নিশ্চয়তা Free plan-এ নেই।
- Render-এর PORT variable web server-এর জন্য platform থেকে আসে।
- API key, bot token public repository-তে দেবেন না। config.py-তে token থাকায় repository PRIVATE রাখুন।
- Free filesystem ephemeral; restart/redeploy-এ JSON database হারাতে পারে। Persistent storage বা external database ছাড়া production orders/payment records রাখবেন না।
- API key admin-এর private /admin flow দিয়ে সেট করুন।
- Payment approve হলে provider API-তে VPS create হয়; Idempotency-Key duplicate create ঠেকায়।
- বাস্তব API credentials দিয়ে deployment ও VPS provisioning end-to-end পরীক্ষা করা হয়নি।

Admin:
 /admin — Admin menu
 /start — User menu

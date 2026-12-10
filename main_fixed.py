import asyncio
import json
import logging
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone

import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton
)

import config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("prime-vps-hub")

if not config.BOT_TOKEN or config.BOT_TOKEN.startswith("PASTE_"):
    raise RuntimeError("config.py-তে BOT_TOKEN বসান।")
if not isinstance(config.ADMIN_ID, int) or config.ADMIN_ID <= 0:
    raise RuntimeError("config.py-তে সঠিক numeric ADMIN_ID বসান।")

os.makedirs(config.DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(config.DATA_DIR, "database.json")
DEFAULT_DB = {
    "api_key": "",
    "packages": {},
    "payment_methods": list(config.DEFAULT_PAYMENT_METHODS),
    "orders": {},
    "users": {},
    "settings": {"delivery_enabled": True, "force_join": config.FORCE_JOIN_CHANNEL},
    "referrals_paid": []
}

def load_db():
    if not os.path.exists(DB_PATH):
        save_db(DEFAULT_DB)
    try:
        with open(DB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        for key, value in DEFAULT_DB.items():
            if key not in data:
                data[key] = value
        return data
    except Exception:
        log.exception("Database read failed; using defaults")
        return json.loads(json.dumps(DEFAULT_DB))

def save_db(data):
    os.makedirs(config.DATA_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="db_", suffix=".tmp", dir=config.DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, DB_PATH)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)

db = load_db()
def persist():
    save_db(db)

def now():
    return datetime.now(timezone.utc).isoformat()

def is_admin(uid):
    return uid == config.ADMIN_ID

def main_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛒 Buy VPS", callback_data="buy")],
        [InlineKeyboardButton(text="📦 My Orders", callback_data="myorders"),
         InlineKeyboardButton(text="💳 Payment Methods", callback_data="payments")],
        [InlineKeyboardButton(text="🤝 Refer & Earn", callback_data="refer"),
         InlineKeyboardButton(text="🆘 Support", callback_data="support")]
    ])

def admin_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔑 Set API Key", callback_data="adm_apikey"),
         InlineKeyboardButton(text="🧪 API Test", callback_data="adm_test")],
        [InlineKeyboardButton(text="💰 API Balance", callback_data="adm_balance"),
         InlineKeyboardButton(text="🔄 Sync Packages", callback_data="adm_sync")],
        [InlineKeyboardButton(text="🏷 Set Selling Prices", callback_data="adm_prices"),
         InlineKeyboardButton(text="💳 Payment Methods", callback_data="adm_payments")],
        [InlineKeyboardButton(text="📋 Pending Orders", callback_data="adm_pending"),
         InlineKeyboardButton(text="📊 Statistics", callback_data="adm_stats")],
        [InlineKeyboardButton(text="📢 Force Join", callback_data="adm_force"),
         InlineKeyboardButton(text="🚦 Delivery On/Off", callback_data="adm_delivery")],
    ])

class Flow(StatesGroup):
    vps_name = State()
    domain = State()
    contact = State()
    transaction = State()
    api_key = State()
    selling_price = State()
    payment_add = State()
    force_join = State()

def money(v):
    try:
        return f"{config.CURRENCY}{float(v):.0f}"
    except Exception:
        return f"{config.CURRENCY}{v}"

def api_headers(idempotency=None):
    headers = {"Authorization": f"Bearer {db.get('api_key','')}", "Accept": "application/json"}
    if idempotency:
        headers["Idempotency-Key"] = idempotency
    return headers

async def api_request(method, path, payload=None, idempotency=None):
    if not db.get("api_key"):
        raise RuntimeError("Admin এখনো API Key সেট করেননি। /admin থেকে সেট করুন।")
    url = config.API_BASE_URL.rstrip("/") + "/" + path.lstrip("/")
    timeout = aiohttp.ClientTimeout(total=35)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.request(method, url, headers=api_headers(idempotency),
                                   json=payload if payload is not None else None) as resp:
            raw = await resp.text()
            try:
                data = json.loads(raw)
            except Exception:
                data = {"ok": False, "error": raw[:500]}
            if resp.status >= 400 or data.get("ok") is False:
                raise RuntimeError(f"API {resp.status}: {data.get('error') or data.get('message') or raw[:300]}")
            return data

def find_list(data, *keys):
    for key in keys:
        value = data.get(key)
        if isinstance(value, list):
            return value
    inner = data.get("data")
    if isinstance(inner, dict):
        for key in keys:
            if isinstance(inner.get(key), list):
                return inner[key]
    if isinstance(inner, list):
        return inner
    return []

async def force_join_ok(bot, uid):
    channel = db.get("settings", {}).get("force_join", "")
    if not channel:
        return True
    try:
        member = await bot.get_chat_member(channel, uid)
        return member.status in ("creator", "administrator", "member")
    except Exception:
        return False

async def ask_join(message, bot):
    channel = db.get("settings", {}).get("force_join", "")
    if channel:
        await message.answer(
            f"বট ব্যবহার করতে আগে channel join করুন: {channel}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="📢 Join Channel", url=f"https://t.me/{channel.lstrip('@')}")],
                [InlineKeyboardButton(text="✅ Joined — Check", callback_data="check_join")]
            ])
        )

async def send_home(message):
    await message.answer(
        f"👋 স্বাগতম <b>{config.BOT_NAME}</b>!\nআপনার VPS অর্ডার ও পেমেন্ট এখানে পরিচালনা করুন।",
        reply_markup=main_keyboard()
    )

async def notify_admin(bot, text, markup=None):
    try:
        await bot.send_message(config.ADMIN_ID, text, reply_markup=markup)
    except Exception:
        log.exception("Could not notify admin")

bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    args = (message.text or "").split(maxsplit=1)
    ref = None
    if len(args) > 1 and args[1].startswith("ref_"):
        try: ref = int(args[1][4:])
        except ValueError: pass
    user = db["users"].setdefault(str(uid), {
        "id": uid, "name": message.from_user.full_name, "joined": now(),
        "referrer": ref if ref and ref != uid else None
    })
    user["name"] = message.from_user.full_name
    persist()
    if not await force_join_ok(bot, uid):
        await ask_join(message, bot)
        return
    await send_home(message)

@dp.message(Command("admin"))
async def admin_cmd(message: Message):
    if not is_admin(message.from_user.id):
        return
    await message.answer("⚙️ <b>PRIME VPS HUB Admin</b>\nনিচের বাটন থেকে পরিচালনা করুন।", reply_markup=admin_keyboard())

@dp.callback_query(F.data == "check_join")
async def check_join(call: CallbackQuery):
    if await force_join_ok(bot, call.from_user.id):
        await call.message.edit_text("✅ Join verified. /start দিন।")
    else:
        await call.answer("আগে channel join করুন।", show_alert=True)

@dp.callback_query(F.data == "buy")
async def buy(call: CallbackQuery):
    if not await force_join_ok(bot, call.from_user.id):
        await call.answer("আগে force-join channel join করুন।", show_alert=True); return
    if not db["settings"].get("delivery_enabled", True):
        await call.answer("VPS delivery সাময়িক বন্ধ।", show_alert=True); return
    packages = db.get("packages", {})
    available = [(k, v) for k, v in packages.items() if v.get("enabled", True) and v.get("sell_price") is not None]
    if not available:
        await call.message.answer("এখনো package প্রস্তুত নয়। Admin-কে /admin > Sync Packages এবং Selling Price সেট করতে বলুন।")
        await call.answer(); return
    rows = []
    for name, p in available:
        rows.append([InlineKeyboardButton(
            text=f"{p.get('label', name)} — {money(p.get('sell_price'))}",
            callback_data=f"pkg:{name}"
        )])
    await call.message.answer("আপনার VPS package বেছে নিন:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await call.answer()

@dp.callback_query(F.data.startswith("pkg:"))
async def choose_package(call: CallbackQuery, state: FSMContext):
    name = call.data[4:]
    p = db.get("packages", {}).get(name)
    if not p or not p.get("enabled", True):
        await call.answer("Package পাওয়া যায়নি।", show_alert=True); return
    await state.update_data(package=name)
    await state.set_state(Flow.vps_name)
    await call.message.answer("আপনার VPS-এর জন্য একটি unique name দিন (যেমন: client01)। শুধু English letter/number এবং - ব্যবহার করুন।")
    await call.answer()

@dp.message(Flow.vps_name)
async def get_vps_name(message: Message, state: FSMContext):
    name = (message.text or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{2,30}", name):
        await message.answer("নাম ৩–৩১ অক্ষরের হতে হবে; English letter, number বা hyphen দিন।")
        return
    await state.update_data(name=name)
    await state.set_state(Flow.domain)
    await message.answer("Domain/hostname দিতে চাইলে লিখুন। না থাকলে <code>-</code> পাঠান।")

@dp.message(Flow.domain)
async def get_domain(message: Message, state: FSMContext):
    domain = (message.text or "").strip()
    if domain != "-" and (len(domain) > 190 or not re.fullmatch(r"[A-Za-z0-9.-]+", domain)):
        await message.answer("সঠিক domain দিন অথবা না থাকলে - পাঠান।"); return
    await state.update_data(domain="" if domain == "-" else domain)
    await state.set_state(Flow.contact)
    await message.answer("Contact number (optional) দিন, না থাকলে - পাঠান।")

@dp.message(Flow.contact)
async def get_contact(message: Message, state: FSMContext):
    contact = (message.text or "").strip()
    if contact != "-" and not re.fullmatch(r"[+0-9 ()-]{7,22}", contact):
        await message.answer("সঠিক contact number দিন অথবা - পাঠান।"); return
    data = await state.get_data()
    package = data["package"]
    p = db["packages"][package]
    order_id = uuid.uuid4().hex[:10].upper()
    order = {
        "id": order_id, "user_id": message.from_user.id,
        "username": message.from_user.username or "",
        "package": package, "package_label": p.get("label", package),
        "sell_price": float(p["sell_price"]), "name": data["name"],
        "domain": data.get("domain", ""), "contact": "" if contact == "-" else contact,
        "status": "awaiting_payment", "created": now(), "transaction": "",
        "referrer": db["users"].get(str(message.from_user.id), {}).get("referrer")
    }
    db["orders"][order_id] = order
    persist()
    await state.clear()
    methods = db.get("payment_methods", [])
    if not methods:
        await message.answer("Payment method এখনো যোগ করা হয়নি। Admin-কে জানান।")
        return
    lines = [f"🧾 <b>Order #{order_id}</b>", f"Package: {order['package_label']}",
             f"VPS Name: <code>{order['name']}</code>", f"Price: <b>{money(order['sell_price'])}</b>"]
    for m in methods:
        lines.append(f"\n<b>{m.get('method','Payment')}</b> — <code>{m.get('number','')}</code> ({m.get('account_type','')})")
    lines.append("\nপেমেন্ট করার পর Sender Number এবং Transaction ID একসাথে লিখুন। উদাহরণ:\n<code>017XXXXXXXX TXN123456</code>")
    await message.answer("\n".join(lines))
    await state.update_data(order_id=order_id)
    await state.set_state(Flow.transaction)

@dp.message(Flow.transaction)
async def get_transaction(message: Message, state: FSMContext):
    value = (message.text or "").strip()
    parts = value.split()
    if len(parts) < 2 or len(value) > 180:
        await message.answer("Sender number এবং Transaction ID একসাথে দিন।\nউদাহরণ: <code>017XXXXXXXX TXN123456</code>")
        return
    data = await state.get_data()
    oid = data.get("order_id")
    order = db["orders"].get(oid)
    if not order or order["status"] != "awaiting_payment":
        await state.clear(); await message.answer("Order পাওয়া যায়নি বা ইতিমধ্যে update হয়েছে। /start দিন।"); return
    order["transaction"] = value
    order["status"] = "payment_review"
    order["payment_submitted"] = now()
    persist()
    markup = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Approve & Create VPS", callback_data=f"approve:{oid}"),
        InlineKeyboardButton(text="❌ Reject", callback_data=f"reject:{oid}")
    ]])
    await notify_admin(bot,
        f"💳 <b>Payment Review — #{oid}</b>\nUser: <code>{order['user_id']}</code> @{order['username']}\n"
        f"Package: {order['package_label']} | {money(order['sell_price'])}\n"
        f"VPS Name: <code>{order['name']}</code>\nSender/TXN: <code>{value}</code>",
        markup)
    await state.clear()
    await message.answer("✅ Payment details Admin-এর কাছে পাঠানো হয়েছে। যাচাই শেষে VPS তৈরি হবে।")

@dp.callback_query(F.data == "payments")
async def payments(call: CallbackQuery):
    methods = db.get("payment_methods", [])
    if not methods:
        await call.message.answer("Payment method এখনো যোগ করা হয়নি।")
    else:
        lines = ["💳 <b>Payment Methods</b>"]
        for m in methods:
            lines.append(f"\n<b>{m.get('method')}</b>: <code>{m.get('number')}</code> ({m.get('account_type','')})")
        await call.message.answer("\n".join(lines))
    await call.answer()

@dp.callback_query(F.data == "myorders")
async def myorders(call: CallbackQuery):
    items = [o for o in db["orders"].values() if o["user_id"] == call.from_user.id]
    if not items:
        await call.message.answer("আপনার কোনো order নেই।"); await call.answer(); return
    items.sort(key=lambda x: x.get("created",""), reverse=True)
    for o in items[:15]:
        await call.message.answer(
            f"📦 <b>#{o['id']}</b>\nPackage: {o['package_label']}\nName: <code>{o['name']}</code>\n"
            f"Price: {money(o['sell_price'])}\nStatus: <b>{o['status']}</b>"
        )
    await call.answer()

@dp.callback_query(F.data == "refer")
async def refer(call: CallbackQuery):
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=ref_{call.from_user.id}"
    await call.message.answer(f"🤝 আপনার referral link:\n<code>{link}</code>\nসফল referred order delivery হলে {money(config.REFERRAL_REWARD_BDT)} reward পাবেন।")
    await call.answer()

@dp.callback_query(F.data == "support")
async def support(call: CallbackQuery):
    await call.message.answer(f"🆘 Support: {config.SUPPORT_USERNAME}")
    await call.answer()

# ---------------- ADMIN ----------------
@dp.callback_query(F.data.startswith("adm_"))
async def admin_actions(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Not allowed", show_alert=True); return
    action = call.data[4:]
    if action == "apikey":
        await state.set_state(Flow.api_key)
        await call.message.answer("নতুন KidsVPS API Key পাঠান। এটি সংরক্ষণ করে বট message delete করার চেষ্টা করবে; key কখনো reply-তে দেখাবে না।")
    elif action == "test":
        try:
            data = await api_request("GET", "/me")
            await call.message.answer("✅ API connection OK.\n" + json.dumps(data, ensure_ascii=False)[:1200])
        except Exception as e: await call.message.answer(f"❌ API test failed: {e}")
    elif action == "balance":
        try:
            data = await api_request("GET", "/balance")
            await call.message.answer("💰 API Balance:\n" + json.dumps(data, ensure_ascii=False)[:1500])
        except Exception as e: await call.message.answer(f"❌ {e}")
    elif action == "sync":
        try:
            data = await api_request("GET", "/packages")
            rows = find_list(data, "packages", "items")
            if not rows:
                await call.message.answer("API response-এ package list পাওয়া যায়নি:\n" + json.dumps(data, ensure_ascii=False)[:1200])
            else:
                updated = []
                for item in rows:
                    if not isinstance(item, dict): continue
                    name = str(item.get("name") or item.get("package") or item.get("id") or "").strip()
                    if not name: continue
                    old = db["packages"].get(name, {})
                    cost = item.get("your_price", item.get("price", old.get("cost")))
                    db["packages"][name] = {
                        "label": str(item.get("label") or item.get("title") or name),
                        "cost": cost,
                        "sell_price": old.get("sell_price"),
                        "enabled": old.get("enabled", True)
                    }
                    updated.append(name)
                persist()
                await call.message.answer("✅ Packages synced: " + (", ".join(updated) if updated else "কোনো valid package পাওয়া যায়নি") +
                    "\n\nএখন Set Selling Prices থেকে প্রতিটি package-এর customer price দিন।")
        except Exception as e: await call.message.answer(f"❌ Package sync failed: {e}")
    elif action == "prices":
        packages = db.get("packages", {})
        if not packages:
            await call.message.answer("আগে Sync Packages করুন।")
        else:
            rows = [[InlineKeyboardButton(text=f"{n} — sell: {p.get('sell_price') or 'Not set'} / cost: {p.get('cost')}", callback_data=f"price:{n}")]
                    for n,p in packages.items()]
            await call.message.answer("যে package-এর selling price সেট করবেন:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    elif action == "payments":
        rows = [[InlineKeyboardButton(text=f"➕ Add payment method", callback_data="pay_add")]]
        for i,m in enumerate(db.get("payment_methods", [])):
            rows.append([InlineKeyboardButton(text=f"🗑 {m.get('method')} {m.get('number')}", callback_data=f"pay_del:{i}")])
        await call.message.answer("Payment method পরিচালনা:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    elif action == "pending":
        pending = [o for o in db["orders"].values() if o["status"] == "payment_review"]
        if not pending: await call.message.answer("Pending payment নেই।")
        for o in pending[:20]:
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Approve", callback_data=f"approve:{o['id']}"),
                InlineKeyboardButton(text="❌ Reject", callback_data=f"reject:{o['id']}")
            ]])
            await call.message.answer(f"#{o['id']} | {o['package_label']} | {money(o['sell_price'])}\nUser {o['user_id']} | {o['name']}\nTXN: {o.get('transaction')}", reply_markup=kb)
    elif action == "stats":
        orders = list(db["orders"].values())
        delivered = [o for o in orders if o["status"] == "delivered"]
        await call.message.answer(f"📊 Users: {len(db['users'])}\nOrders: {len(orders)}\nDelivered: {len(delivered)}\nPending payment: {sum(o['status']=='payment_review' for o in orders)}\nRevenue recorded: {money(sum(o['sell_price'] for o in delivered))}")
    elif action == "force":
        await state.set_state(Flow.force_join)
        await call.message.answer("Force-join channel username দিন (যেমন @mychannel)। বন্ধ করতে OFF লিখুন।")
    elif action == "delivery":
        db["settings"]["delivery_enabled"] = not db["settings"].get("delivery_enabled", True)
        persist()
        await call.message.answer("VPS delivery এখন " + ("ON" if db["settings"]["delivery_enabled"] else "OFF"))
    await call.answer()

@dp.message(Flow.api_key)
async def save_api_key(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    key = (message.text or "").strip()
    if len(key) < 15:
        await message.answer("Key খুব ছোট মনে হচ্ছে। সঠিক API key পাঠান।"); return
    db["api_key"] = key
    persist()
    await state.clear()
    try: await message.delete()
    except Exception: pass
    await bot.send_message(config.ADMIN_ID, "🔐 API Key সংরক্ষণ হয়েছে। এখন API Test চালান।")

@dp.callback_query(F.data.startswith("price:"))
async def price_choose(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    name = call.data[6:]
    if name not in db["packages"]: await call.answer("Package missing", show_alert=True); return
    await state.update_data(price_package=name)
    await state.set_state(Flow.selling_price)
    await call.message.answer(f"{name}-এর customer selling price (BDT) লিখুন। শুধু সংখ্যা দিন।")
    await call.answer()

@dp.message(Flow.selling_price)
async def set_price(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    try: value = float((message.text or "").strip())
    except ValueError:
        await message.answer("শুধু সংখ্যায় price দিন।"); return
    if value <= 0 or value > 1000000:
        await message.answer("সঠিক price দিন।"); return
    data = await state.get_data()
    name = data["price_package"]
    db["packages"][name]["sell_price"] = value
    persist(); await state.clear()
    await message.answer(f"✅ {name} selling price set: {money(value)}")

@dp.callback_query(F.data == "pay_add")
async def pay_add(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    await state.set_state(Flow.payment_add)
    await call.message.answer("এক লাইনে লিখুন: Method | Number | Account Type\nউদাহরণ: bKash | 01XXXXXXXXX | Personal")
    await call.answer()

@dp.message(Flow.payment_add)
async def payment_add_save(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    parts = [x.strip() for x in (message.text or "").split("|")]
    if len(parts) != 3 or not all(parts):
        await message.answer("Format: bKash | 01XXXXXXXXX | Personal"); return
    db["payment_methods"].append({"method": parts[0], "number": parts[1], "account_type": parts[2]})
    persist(); await state.clear()
    await message.answer("✅ Payment method যোগ হয়েছে।")

@dp.callback_query(F.data.startswith("pay_del:"))
async def payment_delete(call: CallbackQuery):
    if not is_admin(call.from_user.id): return
    try:
        idx = int(call.data.split(":")[1])
        db["payment_methods"].pop(idx); persist()
        await call.message.answer("✅ Payment method delete হয়েছে।")
    except Exception: await call.answer("Method পাওয়া যায়নি।", show_alert=True)
    await call.answer()

@dp.message(Flow.force_join)
async def set_force_join(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    value = (message.text or "").strip()
    db["settings"]["force_join"] = "" if value.upper() == "OFF" else value
    persist(); await state.clear()
    await message.answer("✅ Force join updated: " + (db["settings"]["force_join"] or "OFF"))

async def provision_order(oid):
    order = db["orders"].get(oid)
    if not order or order["status"] != "approved":
        return
    if not db["settings"].get("delivery_enabled", True):
        order["status"] = "approved_waiting_delivery"; persist()
        await notify_admin(bot, f"⚠️ Order #{oid} approved but delivery is OFF. Turn delivery ON and review.")
        return
    order["status"] = "creating"
    order["create_started"] = now()
    persist()
    payload = {"package": order["package"], "name": order["name"]}
    if order.get("contact"): payload["contact"] = order["contact"]
    if order.get("domain"): payload["domain"] = order["domain"]
    try:
        created = await api_request("POST", "/vps", payload, idempotency=f"prime-vps-order-{oid}")
        vps = created.get("vps") or created.get("data", {}).get("vps") or {}
        order["provider_create"] = created
        order["status"] = "provisioning"
        persist()
        await notify_admin(bot, f"⏳ Order #{oid}: VPS creation accepted. Status polling শুরু হয়েছে।")
        for _ in range(config.VPS_POLL_MAX_ATTEMPTS):
            await asyncio.sleep(config.VPS_POLL_INTERVAL_SECONDS)
            try:
                details = await api_request("GET", f"/vps/{order['name']}")
                vps_data = details.get("vps") or details.get("data", {}).get("vps") or details.get("data") or details
                status = str(vps_data.get("status", "")).lower()
                if status in ("running", "active", "ready"):
                    order["vps_details"] = vps_data
                    order["status"] = "delivered"
                    order["delivered"] = now()
                    persist()
                    await deliver_vps(order)
                    await pay_referral(order)
                    return
                if status in ("failed", "error", "cancelled"):
                    order["status"] = "provision_failed"; order["provider_error"] = json.dumps(details)[:1000]
                    persist()
                    await notify_admin(bot, f"❌ Order #{oid} provisioning failed:\n{json.dumps(details, ensure_ascii=False)[:1200]}")
                    return
            except Exception as e:
                log.warning("poll error for %s: %s", oid, e)
        order["status"] = "provisioning_timeout"
        persist()
        await notify_admin(bot, f"⚠️ Order #{oid}: provider response not yet running after polling. Check /vps/{order['name']} in API; do not approve again (Idempotency-Key already used).")
    except Exception as e:
        order["status"] = "create_failed"
        order["provider_error"] = str(e)[:1000]
        persist()
        await notify_admin(bot, f"❌ VPS create failed for order #{oid}:\n{e}")

async def deliver_vps(order):
    v = order.get("vps_details", {})
    # Accept either nested or flat API responses.
    fields = [
        ("VPS Name", v.get("name") or order["name"]),
        ("Status", v.get("status") or "running"),
        ("IP Address", v.get("ip") or v.get("ip_address") or v.get("ipv4")),
        ("Root Username", v.get("root_username") or v.get("username") or "root"),
        ("Root Password", v.get("root_password") or v.get("password")),
        ("Panel URL", v.get("panel_url")),
        ("Domain", v.get("domain") or order.get("domain")),
        ("Package", v.get("package") or order["package"]),
        ("Expiry", v.get("expires_at") or v.get("expiry")),
        ("SSH Port", v.get("ssh_port") or v.get("port")),
        ("Web Port", v.get("web_port")),
    ]
    lines = [f"🎉 <b>আপনার VPS ready! Order #{order['id']}</b>"]
    for label, value in fields:
        if value not in (None, ""):
            lines.append(f"<b>{label}:</b> <code>{value}</code>" if label in ("VPS Name","IP Address","Root Username","Root Password","Panel URL","SSH Port","Web Port") else f"<b>{label}:</b> {value}")
    lines.append("\n🔐 Login details নিরাপদে রাখুন।")
    try:
        await bot.send_message(order["user_id"], "\n".join(lines))
    except Exception as e:
        await notify_admin(bot, f"⚠️ VPS #{order['id']} ready, কিন্তু user-কে message পাঠানো যায়নি: {e}")

async def pay_referral(order):
    ref = order.get("referrer")
    if not ref or str(order["id"]) in db["referrals_paid"]:
        return
    user = db["users"].get(str(ref))
    if not user: return
    user["referral_reward"] = float(user.get("referral_reward", 0)) + config.REFERRAL_REWARD_BDT
    db["referrals_paid"].append(str(order["id"]))
    persist()
    await bot.send_message(ref, f"🎉 Referral reward যোগ হয়েছে: {money(config.REFERRAL_REWARD_BDT)} (Order #{order['id']})")

@dp.callback_query(F.data.startswith("approve:"))
async def approve(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Not allowed", show_alert=True); return
    oid = call.data.split(":",1)[1]
    order = db["orders"].get(oid)
    if not order or order["status"] != "payment_review":
        await call.answer("Order already processed or missing.", show_alert=True); return
    order["status"] = "approved"
    order["approved_at"] = now()
    persist()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(f"✅ Payment approved for #{oid}. VPS create শুরু হচ্ছে।")
    await bot.send_message(order["user_id"], f"✅ Order #{oid}-এর payment approved. VPS তৈরি হচ্ছে; ready হলে details পাঠানো হবে।")
    await call.answer("Approved")
    asyncio.create_task(provision_order(oid))

@dp.callback_query(F.data.startswith("reject:"))
async def reject(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Not allowed", show_alert=True); return
    oid = call.data.split(":",1)[1]
    order = db["orders"].get(oid)
    if not order or order["status"] != "payment_review":
        await call.answer("Order already processed.", show_alert=True); return
    order["status"] = "rejected"; order["rejected_at"] = now(); persist()
    await call.message.edit_reply_markup(reply_markup=None)
    await bot.send_message(order["user_id"], f"❌ Order #{oid}-এর payment approve হয়নি। Support-এর সাথে যোগাযোগ করুন: {config.SUPPORT_USERNAME}")
    await call.message.answer(f"Order #{oid} rejected.")
    await call.answer("Rejected")

async def health(request):
    # Render Web Service health check endpoint.
    return web.json_response({"ok": True, "service": "prime-vps-hub-bot"})

async def run_health_server():
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    log.info("Health server listening on port %s", port)
    return runner

async def main():
    log.info("Starting PRIME VPS HUB polling bot + Render health server")
    runner = await run_health_server()
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await runner.cleanup()
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())

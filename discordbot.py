import discord
from discord.ext import commands
from discord import app_commands
import psycopg2
from psycopg2.extras import RealDictCursor
import random
from datetime import datetime, timedelta
import requests
import os

# 환경변수에서 토큰 불러오기
DISCORD_TOKEN = os.getenv("TOKEN_DISCORD")
DB_HOST = os.getenv("DB_HOST")
DB_USER = os.getenv("DB_USER")
DB_PW = os.getenv("DB_PW")
DB_DBNAME = os.getenv("DB_DBNAME")

# ------------------------------
# PostgreSQL 연결
# ------------------------------
conn = psycopg2.connect(
    host=DB_HOST,       # PostgreSQL 서버 주소
    user=DB_USER,       # DB 사용자
    password=DB_PW,
    dbname=DB_DBNAME
)
c = conn.cursor(cursor_factory=RealDictCursor)

# ------------------------------
# 테이블 생성 (최초 1회만 실행)
# ------------------------------
c.execute("""
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    discord_id TEXT UNIQUE,
    username TEXT,
    balance REAL DEFAULT 1000,
    debt REAL DEFAULT 0,
    credit_score INTEGER DEFAULT 500,
    btc_balance REAL DEFAULT 0
);
""")

c.execute("""
CREATE TABLE IF NOT EXISTS p2p_debt (
    id SERIAL PRIMARY KEY,
    lender_id INTEGER REFERENCES users(id),
    borrower_id INTEGER REFERENCES users(id),
    amount REAL,
    due_date TIMESTAMP,
    repaid REAL DEFAULT 0
);
""")

c.execute("""
CREATE TABLE IF NOT EXISTS bank_loans (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id),
    bank_tier INTEGER,
    amount REAL,
    interest_rate REAL,
    due_date TIMESTAMP,
    repaid REAL DEFAULT 0
);
""")
conn.commit()

# ------------------------------
# Discord Bot 세팅
# ------------------------------
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="/", intents=intents)

# ------------------------------
# 헬퍼 함수
# ------------------------------
def get_user(discord_id):
    c.execute("SELECT * FROM users WHERE discord_id=%s", (str(discord_id),))
    return c.fetchone()

def add_user(discord_id, username):
    try:
        c.execute("INSERT INTO users(discord_id, username) VALUES (%s,%s)", (str(discord_id), username))
        conn.commit()
        return True
    except:
        return False

def update_user(user_data):
    c.execute("""UPDATE users SET balance=%s, debt=%s, credit_score=%s, btc_balance=%s WHERE discord_id=%s""",
              (user_data['balance'], user_data['debt'], user_data['credit_score'], user_data['btc_balance'], user_data['discord_id']))
    conn.commit()

def get_btc_price():
    try:
        url = "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd"
        res = requests.get(url).json()
        return res["bitcoin"]["usd"]
    except:
        return None

# ------------------------------
# 유저 등록
# ------------------------------
@bot.tree.command(name="add", description="유저 등록")
@app_commands.describe(username="유저 이름")
async def add(ctx: discord.Interaction, username: str):
    if add_user(ctx.user.id, username):
        await ctx.response.send_message(f"{username} 등록 완료!")
    else:
        await ctx.response.send_message("이미 등록된 유저입니다.")

# ------------------------------
# 계좌 확인
# ------------------------------
@bot.tree.command(name="balance", description="계좌 확인")
async def balance(ctx: discord.Interaction):
    user = get_user(ctx.user.id)
    if not user:
        await ctx.response.send_message("등록되지 않은 유저입니다.")
        return
    await ctx.response.send_message(
        f"잔액: {user['balance']}\n채무: {user['debt']}\n신용점수: {user['credit_score']}\nBTC 보유: {user['btc_balance']}"
    )

# ------------------------------
# 도박 시스템
# ------------------------------
@bot.tree.command(name="gamble", description="50% 확률 도박")
@app_commands.describe(bet="걸 금액")
async def gamble(ctx: discord.Interaction, bet: float):
    user = get_user(ctx.user.id)
    if bet > user['balance']:
        await ctx.response.send_message("잔액 부족!")
        return
    new_balance = user['balance'] - bet
    if random.random() < 0.5:
        new_balance += bet*2
        result = f"승리! +{bet}"
    else:
        result = f"실패! -{bet}"
    c.execute("UPDATE users SET balance=%s WHERE discord_id=%s", (new_balance, user['discord_id']))
    conn.commit()
    await ctx.response.send_message(result)

@bot.tree.command(name="rps", description="봇과 가위바위보")
@app_commands.describe(bet="걸 금액", choice="rock, paper, scissors")
async def rps(ctx: discord.Interaction, bet: float, choice: str):
    user = get_user(ctx.user.id)
    if bet > user['balance']:
        await ctx.response.send_message("잔액 부족!")
        return
    choice = choice.lower()
    if choice not in ["rock","paper","scissors"]:
        await ctx.response.send_message("rock, paper, scissors 중 선택하세요.")
        return
    bot_choice = random.choice(["rock","paper","scissors"])
    if choice == bot_choice:
        result_text = f"무승부! 봇:{bot_choice}"
    elif (choice=="rock" and bot_choice=="scissors") or \
         (choice=="paper" and bot_choice=="rock") or \
         (choice=="scissors" and bot_choice=="paper"):
        new_balance = user['balance'] + bet
        result_text = f"승리! 봇:{bot_choice} +{bet}"
    else:
        new_balance = user['balance'] - bet
        result_text = f"패배... 봇:{bot_choice} -{bet}"
    c.execute("UPDATE users SET balance=%s WHERE discord_id=%s", (new_balance, user['discord_id']))
    conn.commit()
    await ctx.response.send_message(result_text)

# ------------------------------
# 유저간 채무
# ------------------------------
@bot.tree.command(name="borrow", description="유저에게 돈 빌리기")
@app_commands.describe(user="돈을 빌릴 사람", amount="금액", days="기간")
async def borrow(ctx: discord.Interaction, user: discord.Member, amount: float, days: int):
    borrower = get_user(ctx.user.id)
    lender = get_user(user.id)
    if not lender:
        await ctx.response.send_message("상대 유저가 등록되지 않았습니다.")
        return
    lender_new = lender['balance'] - amount
    borrower_new = borrower['balance'] + amount
    due = (datetime.now() + timedelta(days=days))
    c.execute("INSERT INTO p2p_debt(lender_id, borrower_id, amount, due_date) VALUES (%s,%s,%s,%s)",
              (lender['id'], borrower['id'], amount, due))
    c.execute("UPDATE users SET balance=%s WHERE discord_id=%s", (lender_new, lender['discord_id']))
    c.execute("UPDATE users SET balance=%s WHERE discord_id=%s", (borrower_new, borrower['discord_id']))
    conn.commit()
    await ctx.response.send_message(f"{amount} 코인 빌림 완료! 상환기한: {days}일")

# ------------------------------
# 은행 대출
# ------------------------------
BANK_TIERS = {1:(800,0.05), 2:(600,0.1), 3:(400,0.2)}

@bot.tree.command(name="bank_borrow", description="은행 대출")
@app_commands.describe(amount="금액", days="기간", tier="금융권 (1,2,3)")
async def bank_borrow(ctx: discord.Interaction, amount: float, days: int, tier: int):
    user = get_user(ctx.user.id)
    if tier not in BANK_TIERS:
        await ctx.response.send_message("금융권은 1,2,3만 가능합니다.")
        return
    min_score, rate = BANK_TIERS[tier]
    if user['credit_score'] < min_score:
        await ctx.response.send_message(f"신용점수 부족! 최소 {min_score} 필요")
        return
    new_balance = user['balance'] + amount
    new_debt = user['debt'] + amount*(1+rate)
    due = (datetime.now() + timedelta(days=days))
    c.execute("INSERT INTO bank_loans(user_id, bank_tier, amount, interest_rate, due_date) VALUES (%s,%s,%s,%s,%s)",
              (user['id'], tier, amount, rate, due))
    c.execute("UPDATE users SET balance=%s, debt=%s WHERE discord_id=%s", (new_balance, new_debt, user['discord_id']))
    conn.commit()
    await ctx.response.send_message(f"은행 대출 완료! 금액: {amount}, 이율: {rate*100}%, 기간: {days}일")

# ------------------------------
# BTC 거래
# ------------------------------
@bot.tree.command(name="btc_buy", description="BTC 구매")
@app_commands.describe(amount="사용할 코인")
async def btc_buy(ctx: discord.Interaction, amount: float):
    user = get_user(ctx.user.id)
    if amount > user['balance']:
        await ctx.response.send_message("잔액 부족!")
        return
    price = get_btc_price()
    if not price:
        await ctx.response.send_message("BTC 가격 조회 실패")
        return
    btc_amount = amount / price
    new_balance = user['balance'] - amount
    new_btc = user['btc_balance'] + btc_amount
    c.execute("UPDATE users SET balance=%s, btc_balance=%s WHERE discord_id=%s", (new_balance, new_btc, user['discord_id']))
    conn.commit()
    await ctx.response.send_message(f"{btc_amount:.6f} BTC 구매 완료! 현재 BTC 가격: ${price}")

@bot.tree.command(name="btc_sell", description="BTC 매도")
@app_commands.describe(btc_amount="매도 BTC 수량")
async def btc_sell(ctx: discord.Interaction, btc_amount: float):
    user = get_user(ctx.user.id)
    if btc_amount > user['btc_balance']:
        await ctx.response.send_message("BTC 부족!")
        return
    price = get_btc_price()
    if not price:
        await ctx.response.send_message("BTC 가격 조회 실패")
        return
    new_btc = user['btc_balance'] - btc_amount
    new_balance = user['balance'] + btc_amount * price
    c.execute("UPDATE users SET balance=%s, btc_balance=%s WHERE discord_id=%s", (new_balance, new_btc, user['discord_id']))
    conn.commit()
    await ctx.response.send_message(f"{btc_amount:.6f} BTC 매도 완료! 현재 포인트: {new_balance}")

# ------------------------------
# 봇 실행
# ------------------------------
@bot.event
async def on_ready():
    await bot.tree.sync()
    print(f"Logged in as {bot.user}")

bot.run(DISCORD_TOKEN)

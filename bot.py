import json
import os
import random
import re
import time
from datetime import timedelta
from pathlib import Path

import discord
from discord.ext import commands, tasks

TOKEN = os.getenv("DISCORD_TOKEN")
VERIFY_URL = os.getenv("BASE_URL", "")  # địa chỉ web xác minh
GUILD_ID = 1503922700408586240         # bot chỉ hoạt động ở server này
VERIFY_ROLE_ID = 1515041455805304953
WELCOME_CHANNEL_ID = 1551854057818169354
VERIFY_CHANNEL_ID = 1551856314861490197
DATA_FILE = Path(__file__).with_name("data.json")

# Lời chào: bot chọn ngẫu nhiên 1 câu. Sửa hoặc thêm tùy ý.
# {user} = người mới, {server} = tên server, {count} = số thành viên
WELCOME_MESSAGES = [
    "Chào {user} đến với **{server}**! Bạn là thành viên thứ {count}.",
    "{user} vừa ghé **{server}**. Chúc bạn chơi vui!",
    "Cả nhà ơi, chào đón {user} nào! Thành viên thứ {count} đã tới.",
]
DM_MESSAGES = [
    "Chào {user}! Cảm ơn bạn đã vào **{server}**.\nHãy xác minh để xem các kênh nhé.",
    "Hi {user}, chào mừng bạn đến **{server}**!\nXác minh xong là vào chơi được ngay.",
]

# ID các kênh thống kê
STAT_CHANNELS = {
    "all": 1571860097758527488,
    "member": 1571860099469803530,
    "bot": 1571860100916707339,
    "online": 1571860102149836802,
    "boost": 1571860103928225942,
}


# ---------- Lưu dữ liệu ----------
def load_data():
    if DATA_FILE.exists():
        return json.loads(DATA_FILE.read_text(encoding="utf-8"))
    return {"afk": {}}


def save_data():
    DATA_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


data = load_data()


# ---------- Quyền ----------
def hierarchy_error(ctx: commands.Context, member: discord.Member):
    """Trả về lý do nếu không được phép xử lý thành viên này."""
    guild, actor = ctx.guild, ctx.author
    if member.id in (actor.id, guild.owner_id, guild.me.id):
        return "Không thể dùng lệnh lên người này."
    if member.top_role >= guild.me.top_role:
        return "Role của bot đang thấp hơn hoặc bằng người này."
    if member.top_role >= actor.top_role and actor.id != guild.owner_id:
        return "Role của bạn đang thấp hơn hoặc bằng người này."
    return None


# ---------- Emoji và embed ----------
# Bot tìm emoji của server theo tên, từ trái sang phải.
# Muốn chọn đúng 1 emoji thì ghi tên của nó vào đầu danh sách.
# Mỗi dòng: (các tên cần tìm, emoji dự phòng, màu)
STYLES = {
    "verify":  (["verify", "verified", "tick", "check"], "✅", discord.Color.green()),
    "welcome": (["welcome", "hello", "wave", "hi"], "👋", discord.Color.gold()),
    "mute":    (["mute", "muted", "timeout"], "🔇", discord.Color.orange()),
    "unmute":  (["unmute", "unmuted", "speaker"], "🔊", discord.Color.green()),
    "ban":     (["ban", "banned", "hammer"], "🔨", discord.Color.red()),
    "unban":   (["unban", "unbanned", "unlock"], "🔓", discord.Color.green()),
    "av":      (["avatar", "av", "camera"], "🖼️", discord.Color.blurple()),
    "afk":     (["afk", "sleep", "zzz"], "💤", discord.Color.dark_grey()),
    "back":    (["back", "online", "wave"], "👋", discord.Color.green()),
    "error":   (["error", "wrong", "cross", "warning"], "❌", discord.Color.red()),
}


def pick_emoji(guild: discord.Guild, key: str):
    keywords, fallback, _ = STYLES[key]
    emojis = [e for e in guild.emojis if e.is_usable()]
    for word in keywords:  # trùng cả tên
        for e in emojis:
            if e.name.lower() == word:
                return e
    for word in keywords:  # trùng một phần tên, vd: pepe_ban, banned123
        for e in emojis:
            name = e.name.lower()
            if word in re.split(r"[^a-z]+", name) or (len(word) >= 4 and name.startswith(word)):
                return e
    return fallback


TITLES = {
    "verify": "Xác minh thành viên",
    "welcome": "Chào mừng thành viên mới",
    "mute": "Đã cấm chat",
    "unmute": "Đã gỡ cấm chat",
    "ban": "Đã cấm khỏi server",
    "unban": "Đã gỡ cấm",
    "av": "Ảnh đại diện",
    "afk": "Đang vắng mặt",
    "back": "Chào mừng trở lại",
    "error": "Không thực hiện được",
}


def make_embed(guild: discord.Guild, key: str, text: str = "", *,
               fields=(), thumbnail=None) -> discord.Embed:
    """Mẫu chung cho mọi embed. fields = [(tên, giá trị, cùng_hàng), ...]"""
    embed = discord.Embed(title=f"{pick_emoji(guild, key)}  {TITLES[key]}",
                          description=text, color=STYLES[key][2],
                          timestamp=discord.utils.utcnow())
    for name, value, inline in fields:
        embed.add_field(name=name, value=value, inline=inline)
    if thumbnail:
        embed.set_thumbnail(url=thumbnail.display_avatar.url)
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)
    return embed


# ---------- Thống kê ----------
def replace_number(name: str, value: int) -> str:
    """Chỉ thay số cuối cùng trong tên kênh, giữ nguyên chữ và emoji."""
    new_name, count = re.subn(r"\d+(?:[.,]\d+)*(?=\D*$)", str(value), name)
    return new_name if count else f"{name} {value}"


rename_times: dict[int, list[float]] = {}  # các lần đổi tên gần đây của mỗi kênh


@tasks.loop(minutes=1)
async def update_stats():
    for key, channel_id in STAT_CHANNELS.items():
        channel = bot.get_channel(channel_id)
        if channel is None:
            print(f"Không tìm thấy kênh {key}: {channel_id}")
            continue
        guild = channel.guild
        bots = sum(m.bot for m in guild.members)
        values = {
            "all": guild.member_count,
            "member": guild.member_count - bots,
            "bot": bots,
            "online": sum(not m.bot and m.status != discord.Status.offline
                          for m in guild.members),
            "boost": guild.premium_subscription_count,
        }
        new_name = replace_number(channel.name, values[key])
        if new_name == channel.name:
            continue
        # Discord chỉ cho đổi tên 2 lần / 10 phút mỗi kênh
        now = time.monotonic()
        recent = [t for t in rename_times.get(channel_id, []) if now - t < 600]
        rename_times[channel_id] = recent
        if len(recent) >= 2:
            continue  # để lượt sau
        recent.append(now)
        try:
            await channel.edit(name=new_name, reason="Cập nhật thống kê")
        except discord.HTTPException as e:
            print(f"Không đổi được kênh {key}: {e}")


# ---------- Bot ----------
DELETE_AFTER = 30  # số giây trước khi embed của lệnh tự xóa


class AutoDeleteContext(commands.Context):
    async def send(self, *args, **kwargs):
        kwargs.setdefault("delete_after", DELETE_AFTER)
        return await super().send(*args, **kwargs)


class Bot(commands.Bot):
    async def get_context(self, origin, *, cls=AutoDeleteContext):
        return await super().get_context(origin, cls=cls)

    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True          # welcome và thống kê
        intents.presences = True        # đếm Online
        intents.message_content = True  # đọc lệnh !
        super().__init__(command_prefix="!", intents=intents, help_command=None,
                         allowed_mentions=discord.AllowedMentions.none())
        self.panel_checked = False

    async def setup_hook(self):
        update_stats.start()
        # Xóa các lệnh slash cũ
        await self.tree.sync()
        await self.tree.sync(guild=discord.Object(id=GUILD_ID))


bot = Bot()


@bot.check
async def only_my_guild(ctx: commands.Context):
    return ctx.guild is not None and ctx.guild.id == GUILD_ID


async def send_verify_panel():
    """Gửi bảng xác minh, hoặc cập nhật bảng cũ."""
    channel = bot.get_channel(VERIFY_CHANNEL_ID)
    if channel is None:
        print("Không tìm thấy kênh verify")
        return
    if not VERIFY_URL.startswith("http"):
        print("Thiếu biến BASE_URL, chưa gửi bảng verify")
        return
    guild = channel.guild
    embed = make_embed(
        guild, "verify",
        f"Chào mừng bạn đến với **{guild.name}**!\nXác minh để mở khóa các kênh trong server.",
        fields=[("Cách làm", "**1.** Bấm nút bên dưới\n**2.** Đăng nhập Discord\n**3.** Quay lại server", False)])
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    view = discord.ui.View()
    view.add_item(discord.ui.Button(label="Xác minh trên web", url=VERIFY_URL,
                                    emoji=pick_emoji(guild, "verify")))
    async for message in channel.history(limit=50):
        if message.author == bot.user and message.components:
            await message.edit(embed=embed, view=view)
            return
    await channel.send(embed=embed, view=view)


@update_stats.before_loop
async def before_update_stats():
    await bot.wait_until_ready()


@bot.event
async def on_ready():
    print(f"Đã đăng nhập: {bot.user}")
    guild = bot.get_guild(GUILD_ID)
    if guild:  # xem bot đã chọn emoji nào
        for key in STYLES:
            print(f"{key}: {pick_emoji(guild, key)}")
    if not bot.panel_checked:
        bot.panel_checked = True
        try:
            await send_verify_panel()
        except discord.HTTPException as e:
            print(f"Không gửi được bảng verify: {e}")


@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError):
    if isinstance(error, commands.CommandNotFound):
        return
    if ctx.guild is None or ctx.guild.id != GUILD_ID:
        return
    if isinstance(error, commands.MissingPermissions):
        text = "Bạn không có quyền dùng lệnh này."
    elif isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument,
                            commands.BadUnionArgument, commands.RangeError)):
        text = f"Sai cú pháp. Cách dùng: `!{ctx.command.name} {ctx.command.usage}`"
    else:
        text = "Có lỗi xảy ra, hãy kiểm tra quyền của bot."
        print(repr(error))
    await ctx.send(embed=make_embed(ctx.guild, "error", text))


# ---------- Welcome ----------
@bot.event
async def on_member_join(member: discord.Member):
    guild = member.guild
    if guild.id != GUILD_ID or member.bot:
        return
    values = {"user": member.mention, "server": guild.name, "count": guild.member_count}

    # 1. Nhắn riêng cho người mới
    dm = make_embed(guild, "welcome", random.choice(DM_MESSAGES).format(**values),
                    thumbnail=member)
    view = discord.ui.View()
    if VERIFY_URL.startswith("http"):
        view.add_item(discord.ui.Button(label="Xác minh ngay", url=VERIFY_URL))
    try:
        await member.send(embed=dm, view=view)
    except discord.HTTPException:
        print(f"Không DM được cho {member} (có thể họ đã tắt tin nhắn riêng)")

    # 2. Chào trong kênh welcome
    channel = guild.get_channel(WELCOME_CHANNEL_ID)
    if channel is None:
        return
    embed = make_embed(
        guild, "welcome", random.choice(WELCOME_MESSAGES).format(**values),
        fields=[("Thành viên thứ", f"**#{guild.member_count}**", True),
                ("Tạo tài khoản", discord.utils.format_dt(member.created_at, "R"), True)],
        thumbnail=member)
    await channel.send(content=member.mention, embed=embed,
                       allowed_mentions=discord.AllowedMentions(users=True))


# ---------- Mute / Unmute ----------
@bot.command(usage="@người số_phút [lý do]")
@commands.has_permissions(moderate_members=True)
async def mute(ctx, member: discord.Member, minutes: commands.Range[int, 1, 40320], *,
               reason: str = "Không có lý do"):
    error = hierarchy_error(ctx, member)
    if error:
        return await ctx.send(embed=make_embed(ctx.guild, "error", error))
    await member.timeout(timedelta(minutes=minutes), reason=f"{ctx.author}: {reason}"[:512])
    await ctx.send(embed=make_embed(
        ctx.guild, "mute", thumbnail=member,
        fields=[("Thành viên", f"{member.mention}\n`{member.id}`", True),
                ("Người thực hiện", ctx.author.mention, True),
                ("Thời hạn", f"{minutes} phút\nHết hạn " + discord.utils.format_dt(
                    discord.utils.utcnow() + timedelta(minutes=minutes), "R"), True),
                ("Lý do", reason[:1000], False)]))


@bot.command(usage="@người")
@commands.has_permissions(moderate_members=True)
async def unmute(ctx, member: discord.Member):
    error = hierarchy_error(ctx, member)
    if error:
        return await ctx.send(embed=make_embed(ctx.guild, "error", error))
    await member.timeout(None, reason=f"Gỡ bởi {ctx.author}")
    await ctx.send(embed=make_embed(
        ctx.guild, "unmute", thumbnail=member,
        fields=[("Thành viên", f"{member.mention}\n`{member.id}`", True),
                ("Người thực hiện", ctx.author.mention, True),
]))


# ---------- Ban / Unban ----------
@bot.command(usage="@người [lý do]")
@commands.has_permissions(ban_members=True)
async def ban(ctx, member: discord.Member, *, reason: str = "Không có lý do"):
    error = hierarchy_error(ctx, member)
    if error:
        return await ctx.send(embed=make_embed(ctx.guild, "error", error))
    await member.ban(reason=f"{ctx.author}: {reason}"[:512], delete_message_seconds=0)
    await ctx.send(embed=make_embed(
        ctx.guild, "ban", thumbnail=member,
        fields=[("Thành viên", f"{member.mention}\n`{member.id}`", True),
                ("Người thực hiện", ctx.author.mention, True),
                ("Lý do", reason[:1000], False)]))


@bot.command(usage="ID_người_dùng")
@commands.has_permissions(ban_members=True)
async def unban(ctx, user_id: int):
    try:
        await ctx.guild.unban(discord.Object(id=user_id))
    except discord.NotFound:
        return await ctx.send(embed=make_embed(ctx.guild, "error", "ID sai hoặc người này không bị ban."))
    await ctx.send(embed=make_embed(
        ctx.guild, "unban",
        fields=[("ID người dùng", f"`{user_id}`", True),
                ("Người thực hiện", ctx.author.mention, True)]))


# ---------- Avatar ----------
@bot.command(usage="[@người]")
async def av(ctx, user: discord.Member | discord.User = None):
    user = user or ctx.author
    url = user.display_avatar.url
    links = " • ".join(
        f"[{ext.upper()}]({user.display_avatar.replace(format=ext, size=1024).url})"
        for ext in ("png", "jpg", "webp"))
    embed = make_embed(ctx.guild, "av", f"**{user.mention}**\nTải ảnh: {links}")
    embed.set_image(url=url)
    await ctx.send(embed=embed)


# ---------- AFK ----------
@bot.command(usage="[lý do]")
async def afk(ctx, *, reason: str = "AFK"):
    key = f"{ctx.guild.id}:{ctx.author.id}"
    data["afk"][key] = {"reason": reason[:200], "since": int(discord.utils.utcnow().timestamp())}
    save_data()
    await ctx.send(embed=make_embed(
        ctx.guild, "afk", f"{ctx.author.mention} đã bật AFK.",
        fields=[("Lý do", reason[:200], False)], thumbnail=ctx.author))


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or message.guild is None or message.guild.id != GUILD_ID:
        return

    # Nhắn tin lại thì tự hết AFK
    if data["afk"].pop(f"{message.guild.id}:{message.author.id}", None):
        save_data()
        await message.channel.send(embed=make_embed(
            message.guild, "back",
            f"Chào mừng {message.author.mention} quay lại, đã tắt AFK."), delete_after=DELETE_AFTER)

    # Báo khi tag người đang AFK
    for user in set(message.mentions):
        info = data["afk"].get(f"{message.guild.id}:{user.id}")
        if info and not message.content.startswith("!"):
            await message.channel.send(embed=make_embed(
                message.guild, "afk",
                f"{user.display_name} đang AFK: {info['reason']} (<t:{info['since']}:R>)"),
                delete_after=DELETE_AFTER)

    await bot.process_commands(message)


if not TOKEN:
    raise SystemExit("Thiếu biến môi trường DISCORD_TOKEN")
bot.run(TOKEN)
